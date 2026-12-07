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
from services.product_catalogue_sync_service import sync_product_master_to_catalogue


class ProductCatalogueSyncTests(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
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
                        master_id INTEGER PRIMARY KEY,
                        product_name TEXT,
                        brand TEXT,
                        product_category_id INTEGER,
                        representative_offer_id INTEGER
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_master_offer (
                        offer_id INTEGER PRIMARY KEY,
                        master_id INTEGER,
                        title TEXT,
                        image_url TEXT,
                        price NUMERIC,
                        list_price NUMERIC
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
                        type TEXT,
                        name TEXT,
                        slug TEXT,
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
                    INSERT INTO product_master_offer (offer_id, master_id, title, image_url, price, list_price)
                    VALUES
                        (10, 1, 'Tata Salt 1 kg', 'https://example.com/salt.jpg', 25.00, 28.00),
                        (20, 2, 'Unaligned Item', 'https://example.com/item.jpg', 10.00, 12.00)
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

    def test_live_sync_writes_only_ready_and_respects_manual_lock(self):
        with self.app.app_context():
            res = sync_product_master_to_catalogue(limit=50, dry_run=False)
            self.assertFalse(res["dry_run"])
            self.assertEqual(res["synced_count"], 1)
            row = db.session.execute(text("SELECT name, category_id FROM product_catalogue")).mappings().first()
            self.assertEqual(row["name"], "Tata Salt 1 kg")
            self.assertEqual(row["category_id"], 24044)

            # Lock manually edited row and update price; re-sync must skip it
            db.session.execute(text("UPDATE synced_products SET is_manually_edited = 1 WHERE master_id = 1"))
            db.session.execute(text("UPDATE product_master_offer SET price = 30.00 WHERE offer_id = 10"))
            db.session.commit()
            res2 = sync_product_master_to_catalogue(limit=50, dry_run=False)
            self.assertEqual(res2["synced_count"], 0)
            self.assertEqual(res2["skipped_locked"], 1)


if __name__ == "__main__":
    unittest.main()
