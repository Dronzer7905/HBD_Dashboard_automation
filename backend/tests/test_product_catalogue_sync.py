import os
import tempfile
import unittest
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from flask import Flask
from sqlalchemy import text

from extensions import db
from services.product_catalogue_sync_service import (
    capture_cha_catalogue_changes,
    sync_product_master_to_catalogue,
)


class ProductCatalogueSyncTests(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.environ.pop("CHA_URL", None)
        self.app = Flask(__name__)
        self.app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{self.db_path}"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["TESTING"] = True
        db.init_app(self.app)

        with self.app.app_context():
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_identity_master (
                        master_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        product_name TEXT,
                        brand TEXT,
                        model TEXT,
                        size TEXT,
                        pack_count TEXT,
                        color TEXT,
                        barcode TEXT,
                        identity_key TEXT UNIQUE,
                        product_category_id INTEGER,
                        representative_offer_id INTEGER,
                        representative_reason TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_master_offer (
                        offer_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        master_id INTEGER NOT NULL,
                        platform TEXT NOT NULL,
                        platform_name TEXT NOT NULL DEFAULT '',
                        source_id TEXT NOT NULL,
                        source_product_id TEXT,
                        source_row_id INTEGER,
                        title TEXT,
                        brand TEXT,
                        model TEXT,
                        size TEXT,
                        pack_count TEXT,
                        color TEXT,
                        barcode TEXT,
                        source_url TEXT,
                        image_url TEXT,
                        price NUMERIC,
                        list_price NUMERIC,
                        availability TEXT,
                        last_seen_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (platform, source_id)
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_match_review (
                        review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        platform TEXT NOT NULL,
                        source_id TEXT NOT NULL,
                        source_row_id INTEGER,
                        proposed_master_id INTEGER,
                        resolved_master_id INTEGER,
                        reason TEXT NOT NULL,
                        source_payload TEXT NOT NULL,
                        candidates TEXT NOT NULL DEFAULT '[]',
                        status TEXT NOT NULL DEFAULT 'PENDING',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        resolved_at TIMESTAMP
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE master_categories (
                        id INTEGER PRIMARY KEY,
                        name TEXT,
                        path TEXT,
                        is_active INTEGER DEFAULT 1
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_category_master (
                        id INTEGER PRIMARY KEY,
                        marketplace_name TEXT,
                        category_name TEXT,
                        category_path TEXT
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE page_product_categories (
                        id INTEGER PRIMARY KEY,
                        parent_id INTEGER,
                        name TEXT,
                        slug TEXT
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE hbd_cha_category_alignment (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        hbd_product_category_id INTEGER UNIQUE,
                        cha_product_category_id INTEGER,
                        alignment_status TEXT
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_catalogue (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        page_id INTEGER,
                        type TEXT,
                        name TEXT,
                        slug TEXT UNIQUE,
                        category_id INTEGER,
                        brand TEXT,
                        thumbnail_image TEXT,
                        mrp NUMERIC,
                        offer_price NUMERIC,
                        status TEXT,
                        created_at TIMESTAMP,
                        updated_at TIMESTAMP
                    )
                    """
                )
            )
            db.session.execute(
                text("INSERT INTO product_category_master (id, marketplace_name, category_name, category_path) VALUES (700, 'Amazon', 'Grocery & Staples', 'Grocery & Staples')")
            )
            db.session.execute(
                text("INSERT INTO page_product_categories (id, parent_id, name, slug) VALUES (24044, NULL, 'Grocery & Staples', 'grocery-and-staples')")
            )
            db.session.execute(
                text("INSERT INTO hbd_cha_category_alignment (hbd_product_category_id, cha_product_category_id, alignment_status) VALUES (700, 24044, 'matched')")
            )
            db.session.execute(
                text(
                    """
                    INSERT INTO product_identity_master (master_id, product_name, brand, product_category_id, representative_offer_id)
                    VALUES
                        (1, 'Tata Salt 1 kg', 'Tata', 700, 10),
                        (2, 'Unaligned Item', 'Acme', 999, 20)
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    INSERT INTO product_master_offer (offer_id, master_id, platform, platform_name, source_id, source_row_id, title, image_url, price, list_price)
                    VALUES
                        (10, 1, 'Amazon', 'Amazon', 'amz-1', 501, 'Tata Salt 1 kg', 'https://example.com/salt.jpg', 25.00, 28.00),
                        (20, 2, 'Amazon', 'Amazon', 'amz-2', 502, 'Unaligned Item', 'https://example.com/item.jpg', 10.00, 12.00)
                    """
                )
            )
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_dry_run_never_writes_and_blocks_unaligned_categories(self):
        with self.app.app_context():
            result = sync_product_master_to_catalogue(limit=50, dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["ready_count"], 1)
            self.assertEqual(result["blocked_count"], 1)
            self.assertEqual(result["blocked_sample"][0]["reason"], "category_not_aligned")
            count = db.session.execute(text("SELECT COUNT(*) FROM product_catalogue")).scalar()
            self.assertEqual(count, 0)

    def test_live_sync_uses_capitalized_status_updates_existing_and_respects_lock(self):
        with self.app.app_context():
            # Pre-seed existing product_catalogue row matching legacy slug '501'
            db.session.execute(
                text(
                    """
                    INSERT INTO product_catalogue (id, type, name, slug, category_id, brand, thumbnail_image, mrp, offer_price, status)
                    VALUES (900, 'Product', 'Tata Salt 1 kg', '501', NULL, 'Tata', 'old.jpg', 28.00, 25.00, 'Active')
                    """
                )
            )
            db.session.commit()

            res = sync_product_master_to_catalogue(limit=50, dry_run=False)
            self.assertFalse(res["dry_run"])
            self.assertEqual(res["synced_count"], 1)
            self.assertEqual(res["updated_existing_count"], 1)
            rows = db.session.execute(text("SELECT id, type, status, category_id FROM product_catalogue")).mappings().all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], 900)
            self.assertEqual(rows[0]["type"], "Product")
            self.assertEqual(rows[0]["status"], "Active")
            self.assertEqual(rows[0]["category_id"], 24044)

            # Lock manually edited row and update price; re-sync must skip it
            db.session.execute(text("UPDATE synced_products SET is_manually_edited = 1 WHERE master_id = 1"))
            db.session.execute(text("UPDATE product_master_offer SET price = 30.00 WHERE offer_id = 10"))
            db.session.commit()
            res2 = sync_product_master_to_catalogue(limit=50, dry_run=False)
            self.assertEqual(res2["synced_count"], 0)
            self.assertEqual(res2["skipped_locked"], 1)

    def test_inbound_capture_of_offline_vendor_product_and_reverse_category(self):
        with self.app.app_context():
            # Offline/vendor product added directly to CityHangaround product_catalogue
            db.session.execute(
                text(
                    """
                    INSERT INTO product_catalogue (id, page_id, type, name, slug, category_id, brand, thumbnail_image, mrp, offer_price, status)
                    VALUES (950, 77, 'Product', 'Organic Honey 500 g', 'organic-honey-500g', 24044, 'ForestPure', 'https://cha.example/honey.jpg', 350.00, 320.00, 'Active')
                    """
                )
            )
            db.session.commit()

            preview = capture_cha_catalogue_changes(limit=50, dry_run=True)
            self.assertTrue(preview["dry_run"])
            self.assertEqual(preview["new_count"], 1)
            self.assertEqual(preview["new_sample"][0]["mapped_hbd_category_id"], 700)
            self.assertEqual(preview["new_sample"][0]["source_kind"], "offline_or_vendor")

            applied = capture_cha_catalogue_changes(limit=50, dry_run=False)
            self.assertEqual(applied["captured_count"], 1)
            offer = db.session.execute(
                text("SELECT platform, source_id, master_id FROM product_master_offer WHERE source_id = 'cha-cat:950'")
            ).mappings().first()
            self.assertIsNotNone(offer)
            self.assertEqual(offer["platform"], "CityHangaround")


if __name__ == "__main__":
    unittest.main()
