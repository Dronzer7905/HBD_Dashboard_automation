import tempfile
import threading
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sqlalchemy as sa
from flask import Flask
from flask_jwt_extended import create_access_token
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extensions import db, jwt
from routes.product_master_route import product_master_bp
from services.product_master_service import accept_offer, backfill_legacy_rows


def fixture_metadata():
    metadata = sa.MetaData()
    sa.Table(
        "product_category_master",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("marketplace_name", sa.String(100), nullable=False),
        sa.Column("category_name", sa.String(255), nullable=False),
        sa.Column("category_path", sa.String(512), nullable=False),
    )
    sa.Table(
        "product_master",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("marketplace_name", sa.String(100)),
        sa.Column("asin", sa.String(255)),
        sa.Column("source_id", sa.String(255)),
        sa.Column("product_name", sa.String(500)),
        sa.Column("brand", sa.String(255)),
        sa.Column("manufacturer", sa.String(255)),
        sa.Column("model", sa.String(255)),
        sa.Column("size", sa.String(100)),
        sa.Column("pack_count", sa.String(50)),
        sa.Column("color", sa.String(100)),
        sa.Column("barcode", sa.String(14)),
        sa.Column("gtin", sa.String(14)),
        sa.Column("ean", sa.String(14)),
        sa.Column("upc", sa.String(14)),
        sa.Column("variants", sa.Text),
        sa.Column("product_category_id", sa.Integer),
        sa.Column("product_url", sa.String(1000)),
        sa.Column("img_url", sa.String(1000)),
        sa.Column("price", sa.Numeric(14, 2)),
        sa.Column("list_price", sa.Numeric(14, 2)),
        sa.Column("availability", sa.String(255)),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
    )
    sa.Table(
        "product_identity_master",
        metadata,
        sa.Column("master_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("product_name", sa.Text),
        sa.Column("brand", sa.String(255)),
        sa.Column("model", sa.String(255)),
        sa.Column("size", sa.String(100)),
        sa.Column("pack_count", sa.String(50)),
        sa.Column("color", sa.String(100)),
        sa.Column("barcode", sa.String(14)),
        sa.Column("identity_key", sa.String(72), unique=True),
        sa.Column("product_category_id", sa.Integer),
        sa.Column("representative_offer_id", sa.Integer),
        sa.Column(
            "representative_reason",
            sa.Text,
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
    )
    sa.Table(
        "product_master_offer",
        metadata,
        sa.Column("offer_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("master_id", sa.Integer, nullable=False),
        sa.Column("platform", sa.String(100), nullable=False),
        sa.Column("platform_name", sa.String(100), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=False),
        sa.Column("source_product_id", sa.String(255)),
        sa.Column("source_row_id", sa.Integer, unique=True),
        sa.Column("title", sa.Text),
        sa.Column("brand", sa.String(255)),
        sa.Column("model", sa.String(255)),
        sa.Column("size", sa.String(100)),
        sa.Column("pack_count", sa.String(50)),
        sa.Column("color", sa.String(100)),
        sa.Column("barcode", sa.String(14)),
        sa.Column("source_url", sa.Text),
        sa.Column("image_url", sa.Text),
        sa.Column("price", sa.Numeric(14, 2)),
        sa.Column("list_price", sa.Numeric(14, 2)),
        sa.Column("availability", sa.String(255)),
        sa.Column("last_seen_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
        sa.UniqueConstraint("platform", "source_id"),
    )
    review = sa.Table(
        "product_match_review",
        metadata,
        sa.Column("review_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("platform", sa.String(100), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=False),
        sa.Column("source_row_id", sa.Integer),
        sa.Column("proposed_master_id", sa.Integer),
        sa.Column("resolved_master_id", sa.Integer),
        sa.Column("reason", sa.String(512), nullable=False),
        sa.Column("source_payload", sa.JSON, nullable=False),
        sa.Column("candidates", sa.JSON, nullable=False, default=list),
        sa.Column("status", sa.String(20), nullable=False, default="PENDING"),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
        sa.Column("resolved_at", sa.DateTime),
    )
    sa.Index(
        "uq_product_review_pending_source",
        review.c.platform,
        review.c.source_id,
        unique=True,
        sqlite_where=review.c.status == "PENDING",
    )
    return metadata


class ProductMasterServiceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = (Path(self.temp_dir.name) / "product-master-tests.sqlite").as_posix()
        self.app.config.update(
            TESTING=True,
            SQLALCHEMY_DATABASE_URI=f"sqlite:///{database_path}",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
            JWT_SECRET_KEY="local-product-master-tests-secret-key",
            JWT_TOKEN_LOCATION=["headers"],
        )
        db.init_app(self.app)
        jwt.init_app(self.app)
        self.app.register_blueprint(
            product_master_bp, url_prefix="/api/product-master"
        )
        self.context = self.app.app_context()
        self.context.push()
        self.engine = db.engine
        self.metadata = fixture_metadata()
        self.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(
                self.metadata.tables["product_category_master"].insert(),
                {
                    "id": 1,
                    "marketplace_name": "Amazon",
                    "category_name": "Dairy",
                    "category_path": "Grocery > Food > Dairy",
                },
            )
        self.client = self.app.test_client()
        token = create_access_token(identity="product-master-test")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.addCleanup(self.dispose)

    def dispose(self):
        db.session.remove()
        self.engine.dispose()
        self.context.pop()
        self.temp_dir.cleanup()

    @staticmethod
    def offer(platform, source_id, title, size, price):
        return {
            "platform": platform,
            "source_id": source_id,
            "product_name": title,
            "brand": "Acme",
            "variant": {"size": size},
            "product_category_id": 1,
            "price": price,
            "list_price": price + 1,
            "availability": "In Stock",
            "source_url": f"https://{platform.lower()}.example/{source_id}",
            "image_url": f"https://images.example/{source_id}.jpg",
        }

    def test_variant_matching_backfill_retry_and_offer_details(self):
        records = [
            self.offer("Amazon", "a-500", "Acme Milk 500 g", "500 g", 4.99),
            self.offer("Flipkart", "f-500", "Acme Milk 0.5 kg", "0.5 kg", 5.19),
            self.offer("Zepto", "z-500", "Acme Milk 500g", "500g", 4.79),
            self.offer("Amazon", "a-1k", "Acme Milk 1 kg", "1 kg", 8.99),
        ]
        results = [accept_offer(record) for record in records]
        self.assertEqual(results[0]["action"], "created")
        self.assertEqual(
            [result["master_id"] for result in results[:3]],
            [results[0]["master_id"]] * 3,
        )
        self.assertNotEqual(results[0]["master_id"], results[3]["master_id"])

        updated = self.offer("Amazon", "a-500", "Acme Milk 500 g", "500 g", 5.49)
        retry = accept_offer(updated)
        self.assertEqual(retry["master_id"], results[0]["master_id"])
        self.assertEqual(retry["action"], "existing_source_link")
        offer_count = db.session.execute(
            text(
                "SELECT COUNT(*) FROM product_master_offer "
                "WHERE master_id = :master_id"
            ),
            {"master_id": results[0]["master_id"]},
        ).scalar_one()
        self.assertEqual(offer_count, 3)

        listing = self.client.get(
            "/api/product-master/variants?platform=Amazon"
        )
        self.assertEqual(listing.status_code, 200, listing.json)
        self.assertEqual(listing.json["total_count"], 2)
        milk_500 = next(
            row
            for row in listing.json["data"]
            if row["master_id"] == results[0]["master_id"]
        )
        self.assertEqual(milk_500["offer_count"], 3)
        self.assertEqual(milk_500["category_path"], "Grocery > Food > Dairy")
        details = self.client.get(
            f"/api/product-master/variants/{results[0]['master_id']}"
        )
        self.assertEqual(details.status_code, 200, details.json)
        self.assertEqual(len(details.json["data"]["offers"]), 3)

    def test_missing_variant_goes_to_review_then_accepts_with_evidence(self):
        result = accept_offer(
            {
                "platform": "Amazon",
                "source_id": "review-1",
                "product_name": "Acme Oats",
                "brand": "Acme",
            }
        )
        self.assertEqual(result["action"], "review")

        accepted = self.client.post(
            f"/api/product-master/reviews/{result['review_id']}/accept",
            json={"variant": {"size": "750 g"}},
            headers=self.headers,
        )
        self.assertEqual(accepted.status_code, 200, accepted.json)
        self.assertEqual(accepted.json["data"]["action"], "created")
        status = db.session.execute(
            text(
                "SELECT status FROM product_match_review WHERE review_id = :id"
            ),
            {"id": result["review_id"]},
        ).scalar_one()
        self.assertEqual(status, "ACCEPTED")

    def test_category_api_uses_product_category_master_id_and_path(self):
        response = self.client.get("/api/product-master/categories")
        self.assertEqual(response.status_code, 200, response.json)
        category = response.json["data"][0]
        self.assertEqual(category["id"], 1)
        self.assertEqual(category["marketplace_name"], "Amazon")
        self.assertEqual(category["category_path"], "Grocery > Food > Dairy")

    def test_all_eight_platforms_reuse_variant_and_preserve_source_ids(self):
        expected_platforms = [
            "Amazon", "JioMart", "IndiaMART", "BigBasket",
            "Flipkart", "DMart", "Blinkit", "Zepto",
        ]
        results = []
        for platform in expected_platforms:
            record = self.offer(
                platform,
                f"real-id-{platform.lower()}",
                "Acme Blue Bottle Model X5 500 ml",
                "500 ml",
                9.99,
            )
            record["source_product_id"] = f"sku-{platform.lower()}"
            record["variant"] = {
                "model": "X5", "size": "500 ml", "pack_count": "1", "color": "Blue"
            }
            results.append(accept_offer(record))

        master_ids = {result["master_id"] for result in results}
        self.assertEqual(len(master_ids), 1)
        master_id = master_ids.pop()
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_master_offer WHERE master_id = :id"),
                {"id": master_id},
            ).scalar_one(),
            8,
        )
        source_ids = db.session.execute(
            text("SELECT source_id FROM product_master_offer WHERE master_id = :id ORDER BY platform"),
            {"id": master_id},
        ).scalars().all()
        self.assertEqual(len(source_ids), 8)
        detail = self.client.get(f"/api/product-master/variants/{master_id}")
        self.assertEqual(detail.status_code, 200, detail.json)
        self.assertEqual(len(detail.json["data"]["offers"]), 8)
        self.assertTrue(all(offer["model"] == "x5" for offer in detail.json["data"]["offers"]))

    def test_existing_source_with_conflicting_variant_is_queued_not_overwritten(self):
        original = self.offer("Amazon", "stable-asin-500", "Acme Milk 500 g", "500 g", 5.0)
        accepted = accept_offer(original)
        changed = self.offer("Amazon", "stable-asin-500", "Acme Milk 1 kg", "1 kg", 8.0)
        result = accept_offer(changed)
        self.assertEqual(result["action"], "review")
        saved_size = db.session.execute(
            text("SELECT size FROM product_master_offer WHERE platform='Amazon' AND source_id='stable-asin-500'")
        ).scalar_one()
        self.assertEqual(saved_size, "500g")
        self.assertNotEqual(accepted["master_id"], result.get("master_id"))

    def test_source_id_upgrade_reuses_existing_pending_review_by_source_row(self):
        original = {
            "platform": "Amazon",
            "source_id": "legacy-row:92",
            "source_row_id": 92,
            "product_name": "Mystery product",
        }
        first = accept_offer(original)
        revised = {**original, "source_id": "real-amazon-asin-92"}
        second = accept_offer(revised)
        self.assertEqual(first["review_id"], second["review_id"])
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_match_review WHERE source_row_id=92 AND status='PENDING'")
            ).scalar_one(),
            1,
        )
        self.assertEqual(
            db.session.execute(
                text("SELECT source_id FROM product_match_review WHERE review_id=:id"),
                {"id": first["review_id"]},
            ).scalar_one(),
            "real-amazon-asin-92",
        )

    def test_concurrent_cross_platform_imports_reuse_one_master(self):
        barrier = threading.Barrier(2)

        def submit(platform, source_id):
            with self.app.app_context():
                barrier.wait(timeout=5)
                return accept_offer(
                    self.offer(platform, source_id, "Acme Oats 750 g", "750 g", 3.5)
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda args: submit(*args),
                [("Amazon", "parallel-a"), ("Zepto", "parallel-z")],
            ))
        self.assertEqual(results[0]["master_id"], results[1]["master_id"])
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_identity_master WHERE product_name='Acme Oats 750 g'")
            ).scalar_one(),
            1,
        )

    def test_concurrent_acceptance_of_one_review_creates_one_master_and_offer(self):
        queued = accept_offer({
            "platform": "Amazon",
            "source_id": "review-accept-race",
            "product_name": "Acme Herbal Tea",
        })
        self.assertEqual(queued["action"], "review")
        barrier = threading.Barrier(2)

        def accept_review():
            with self.app.test_client() as client:
                barrier.wait(timeout=5)
                response = client.post(
                    f"/api/product-master/reviews/{queued['review_id']}/accept",
                    json={
                        "brand": "Acme",
                        "product_category_id": 1,
                        "variant": {"size": "250 g"},
                    },
                    headers=self.headers,
                )
                return response.status_code, response.json

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: accept_review(), range(2)))
        successes = [body for status, body in outcomes if status == 200]
        self.assertGreaterEqual(len(successes), 1)
        self.assertTrue(all(status in {200, 404} for status, _ in outcomes))
        master_ids = {body["data"]["master_id"] for body in successes}
        self.assertEqual(len(master_ids), 1)
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_master_offer WHERE platform='Amazon' AND source_id='review-accept-race'")
            ).scalar_one(),
            1,
        )

    def test_confident_import_merges_preexisting_variant_masters(self):
        offers = self.metadata.tables["product_master_offer"]
        with self.engine.begin() as connection:
            first_id = connection.execute(
                text("""
                    INSERT INTO product_identity_master
                        (product_name,brand,size,identity_key,product_category_id,representative_reason)
                    VALUES ('Kissan Mixed Fruit Jam','Kissan','700g',NULL,1,'')
                    RETURNING master_id
                """)
            ).scalar_one()
            second_id = connection.execute(
                text("""
                    INSERT INTO product_identity_master
                        (product_name,brand,identity_key,product_category_id,representative_reason)
                    VALUES ('Kissan Mixed Fruit Jam : 700 g','Kissan',NULL,1,'')
                    RETURNING master_id
                """)
            ).scalar_one()
            connection.execute(offers.insert(), [
                {
                    "master_id": first_id, "platform": "Blinkit", "platform_name": "Blinkit",
                    "source_id": "old-blinkit", "source_row_id": 701,
                    "title": "Kissan Mixed Fruit Jam", "brand": "Kissan", "size": "700g",
                },
                {
                    "master_id": second_id, "platform": "DMart", "platform_name": "DMart",
                    "source_id": "old-dmart", "source_row_id": 702,
                    "title": "Kissan Mixed Fruit Jam : 700 g", "brand": "Kissan", "size": None,
                },
            ])
        accepted = accept_offer({
            "platform": "JioMart",
            "source_id": "jiomart-700",
            "source_product_id": "490957857",
            "product_name": "Kissan Mixed Fruit Jam 700 g",
            "brand": "kissan",
            "variant": {"size": "700 g"},
            "product_category_id": 1,
            "source_url": "https://jiomart.example/jam",
        })
        self.assertEqual(accepted["master_id"], first_id)
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_identity_master WHERE product_name LIKE 'Kissan Mixed Fruit Jam%'")
            ).scalar_one(),
            1,
        )
        self.assertEqual(
            db.session.execute(
                text("SELECT COUNT(*) FROM product_master_offer WHERE master_id=:id"),
                {"id": first_id},
            ).scalar_one(),
            3,
        )

    def test_backfill_pages_merge_confident_variants_and_retries_keep_ids(self):
        source = self.metadata.tables["product_master"]
        rows = [
            {
                "id": 1,
                "marketplace_name": "Amazon",
                "asin": "a-500",
                "product_name": "Acme Milk 500 g",
                "brand": "Acme",
                "product_category_id": 1,
                "product_url": "https://amazon.example/a-500",
                "img_url": "https://images.example/a-500.jpg",
                "price": 4.99,
                "list_price": 5.99,
                "availability": "In Stock",
            },
            {
                "id": 2,
                "marketplace_name": "Flipkart",
                "asin": "f-500",
                "product_name": "Acme Milk 0.5 kg",
                "brand": "Acme",
                "product_category_id": 1,
                "product_url": "https://flipkart.example/f-500",
                "img_url": "https://images.example/f-500.jpg",
                "price": 5.19,
                "list_price": 6.19,
                "availability": "In Stock",
            },
            {
                "id": 3,
                "marketplace_name": "Amazon",
                "asin": "a-1000",
                "product_name": "Acme Milk 1 kg",
                "brand": "Acme",
                "product_category_id": 1,
                "product_url": "https://amazon.example/a-1000",
                "img_url": "https://images.example/a-1000.jpg",
                "price": 8.99,
                "list_price": 9.99,
                "availability": "In Stock",
            },
        ]
        with self.engine.begin() as connection:
            connection.execute(source.insert(), rows)

        first_page = backfill_legacy_rows(batch_size=2, after_id=0)
        self.assertEqual(first_page["counts"]["created"], 1)
        self.assertEqual(first_page["counts"]["linked"], 1)
        self.assertTrue(first_page["has_more"])
        second_page = backfill_legacy_rows(
            batch_size=2, after_id=first_page["next_after_id"]
        )
        self.assertEqual(second_page["counts"]["created"], 1)
        self.assertFalse(second_page["has_more"])

        master_ids = db.session.execute(
            text("SELECT master_id FROM product_identity_master ORDER BY master_id")
        ).scalars().all()
        self.assertEqual(len(master_ids), 2)
        self.assertEqual(
            db.session.execute(text("SELECT COUNT(*) FROM product_master_offer")).scalar(),
            3,
        )

        retry = backfill_legacy_rows(batch_size=3, after_id=0)
        self.assertEqual(retry["counts"]["skipped"], 3)
        self.assertEqual(
            db.session.execute(
                text("SELECT master_id FROM product_identity_master ORDER BY master_id")
            ).scalars().all(),
            master_ids,
        )

    def test_backfill_preserves_real_source_id_and_feed_variant_payload(self):
        source = self.metadata.tables["product_master"]
        with self.engine.begin() as connection:
            connection.execute(source.insert(), {
                "id": 91,
                "marketplace_name": "JioMart",
                "asin": "jiomart-sku-91",
                "product_name": "Acme Bottle Model B12 Green 750 ml",
                "brand": "Acme",
                "product_category_id": 1,
                "variants": '{"model":"B12","quantity":"750 ml","pack_count":"2","color":"Green"}',
            })
        result = backfill_legacy_rows(batch_size=10, after_id=0)
        self.assertEqual(result["counts"]["created"], 1)
        offer = db.session.execute(
            text("""
                SELECT source_id, source_product_id, model, size, pack_count, color
                FROM product_master_offer WHERE source_row_id=91
            """)
        ).mappings().one()
        self.assertEqual(offer["source_id"], "jiomart-sku-91")
        self.assertEqual(offer["source_product_id"], "jiomart-sku-91")
        self.assertEqual(offer["model"], "b12")
        self.assertEqual(offer["size"], "750ml")
        self.assertEqual(offer["pack_count"], "2")
        self.assertEqual(offer["color"], "green")


if __name__ == "__main__":
    unittest.main()
