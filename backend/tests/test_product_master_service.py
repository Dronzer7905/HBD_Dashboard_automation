import sys
import unittest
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
        "master_categories",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, default=True),
    )
    sa.Table(
        "product_master",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("marketplace_name", sa.String(100)),
        sa.Column("asin", sa.String(255)),
        sa.Column("product_name", sa.String(500)),
        sa.Column("brand", sa.String(255)),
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
        self.app.config.update(
            TESTING=True,
            SQLALCHEMY_DATABASE_URI="sqlite://",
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
                self.metadata.tables["master_categories"].insert(),
                {
                    "id": 1,
                    "name": "Dairy",
                    "path": "Food > Dairy",
                    "is_active": True,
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
        self.assertEqual(milk_500["category_path"], "Food > Dairy")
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


if __name__ == "__main__":
    unittest.main()
