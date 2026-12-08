import os
import tempfile
import unittest
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy import text

from extensions import db
from routes.hbd_cha_alignment_routes import hbd_cha_alignment_bp
from services.hbd_cha_alignment_service import (
    build_and_validate_tree,
    suggest_candidates,
)


class HbdChaAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.environ.pop("CHA_URL", None)

        self.app = Flask(__name__)
        self.app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{self.db_path}"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["JWT_SECRET_KEY"] = "test-secret"
        self.app.config["TESTING"] = True

        db.init_app(self.app)
        JWTManager(self.app)
        self.app.register_blueprint(
            hbd_cha_alignment_bp, url_prefix="/api/hbd-cha-alignment"
        )

        with self.app.app_context():
            db.session.execute(
                text(
                    """
                    CREATE TABLE product_category_master (
                        id INTEGER PRIMARY KEY,
                        marketplace_name TEXT NOT NULL,
                        category_name TEXT NOT NULL,
                        subcategory_name TEXT,
                        child_category_name TEXT,
                        parent_id INTEGER,
                        category_level INTEGER NOT NULL,
                        category_path TEXT NOT NULL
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
                        name TEXT NOT NULL,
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
                        hbd_product_category_id INTEGER NOT NULL UNIQUE,
                        cha_product_category_id INTEGER,
                        alignment_status TEXT NOT NULL DEFAULT 'pending',
                        match_type TEXT,
                        confidence_score REAL,
                        reviewed_by TEXT,
                        reviewed_at TIMESTAMP,
                        notes TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            db.session.execute(
                text(
                    """
                    CREATE TABLE hbd_cha_category_alignment_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        alignment_id INTEGER NOT NULL,
                        hbd_product_category_id INTEGER NOT NULL,
                        old_cha_category_id INTEGER,
                        new_cha_category_id INTEGER,
                        action TEXT NOT NULL,
                        match_type TEXT,
                        confidence_score REAL,
                        changed_by TEXT,
                        notes TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            # HBD tree: Electronics > Accessories, Fashion > Accessories, and orphan Accessories
            db.session.execute(
                text(
                    """
                    INSERT INTO product_category_master
                        (id, marketplace_name, category_name, subcategory_name, parent_id, category_level, category_path)
                    VALUES
                        (10, 'Amazon', 'Electronics', NULL, NULL, 1, 'Electronics'),
                        (11, 'Amazon', 'Electronics', 'Accessories', 10, 2, 'Electronics > Accessories'),
                        (20, 'Flipkart', 'Fashion', NULL, NULL, 1, 'Fashion'),
                        (21, 'Flipkart', 'Fashion', 'Accessories', 20, 2, 'Fashion > Accessories'),
                        (30, 'Zepto', 'Accessories', NULL, NULL, 1, 'Accessories')
                    """
                )
            )
            # CHA tree: Electronics > Accessories, Fashion > Accessories, and Electronics > Audio
            db.session.execute(
                text(
                    """
                    INSERT INTO page_product_categories (id, parent_id, name, slug) VALUES
                        (100, NULL, 'Electronics', 'electronics'),
                        (101, 100, 'Accessories', 'electronics-accessories'),
                        (102, 100, 'Audio', 'audio'),
                        (200, NULL, 'Fashion', 'fashion'),
                        (201, 200, 'Accessories', 'fashion-accessories')
                    """
                )
            )
            db.session.commit()
            self.token = create_access_token(identity="chirag")

        self.client = self.app.test_client()
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_repeated_leaf_names_resolve_to_distinct_targets_and_lookup(self):
        res1 = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 11,
                "cha_product_category_id": 101,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(res1.status_code, 200)

        res2 = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 21,
                "cha_product_category_id": 201,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(res2.status_code, 200)

        lookup1 = self.client.get("/api/hbd-cha-alignment/lookup/11").get_json()
        lookup2 = self.client.get("/api/hbd-cha-alignment/lookup/21").get_json()
        self.assertEqual(lookup1["cha_product_category_id"], 101)
        self.assertEqual(lookup1["cha_category_path"], "Electronics > Accessories")
        self.assertEqual(lookup2["cha_product_category_id"], 201)
        self.assertEqual(lookup2["cha_category_path"], "Fashion > Accessories")

    def test_ambiguous_leaf_stays_in_review_and_branch_conflict_is_surfaced(self):
        # Ambiguous leaf 'Accessories' without reliable parent
        suggest_res = self.client.get("/api/hbd-cha-alignment/suggest/30")
        self.assertEqual(suggest_res.status_code, 200)
        suggest_body = suggest_res.get_json()
        self.assertTrue(suggest_body["needs_review"])
        self.assertEqual(len(suggest_body["candidates"]), 2)

        # Approve parent HBD 10 (Electronics) -> CHA 100 (Electronics)
        parent_res = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 10,
                "cha_product_category_id": 100,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(parent_res.status_code, 200)

        # Try mapping child HBD 11 (Electronics > Accessories) to CHA 201 (Fashion > Accessories)
        conflict_res = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 11,
                "cha_product_category_id": 201,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(conflict_res.status_code, 409)
        self.assertIn("conflict", conflict_res.get_json())

    def test_approval_retry_and_correction_preserves_history(self):
        # Initial approval
        r1 = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 11,
                "cha_product_category_id": 101,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["action"], "created")

        # Repeat identical approval -> idempotent, action is None
        r2 = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 11,
                "cha_product_category_id": 101,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIsNone(r2.get_json()["action"])

        # Correct target to 102 (Electronics > Audio)
        r3 = self.client.post(
            "/api/hbd-cha-alignment/",
            json={
                "hbd_product_category_id": 11,
                "cha_product_category_id": 102,
                "alignment_status": "matched",
                "reviewed_by": "chirag",
            },
            headers=self.headers,
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.get_json()["action"], "remapped")

        lookup = self.client.get("/api/hbd-cha-alignment/lookup/11").get_json()
        self.assertEqual(lookup["cha_product_category_id"], 102)
        self.assertEqual(lookup["cha_category_path"], "Electronics > Audio")

        history = self.client.get("/api/hbd-cha-alignment/history/11").get_json()["data"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["action"], "remapped")
        self.assertEqual(history[1]["action"], "created")

    def test_tree_validation_detects_missing_parent(self):
        nodes, issues = build_and_validate_tree(
            [{"id": 1, "parent_id": 999, "name": "Orphan"}],
            id_key="id",
            parent_key="parent_id",
            name_key="name",
        )
        self.assertIn(1, nodes)
        self.assertEqual(issues[0]["issue"], "missing_parent")

    def test_bg111_plural_synonym_and_fuzzy_tiers(self):
        cha_nodes, _ = build_and_validate_tree(
            [
                {"id": 100, "parent_id": None, "name": "Electronics"},
                {"id": 102, "parent_id": 100, "name": "Headphones"},
                {"id": 200, "parent_id": None, "name": "Soft Drinks"},
            ],
            id_key="id",
            parent_key="parent_id",
            name_key="name",
        )
        # Plural match under parent
        hbd_nodes, _ = build_and_validate_tree(
            [
                {"id": 1, "parent_id": None, "category_name": "Electronics", "category_level": 1, "category_path": "Electronics"},
                {"id": 2, "parent_id": 1, "category_name": "Electronics", "subcategory_name": "Headphone", "category_level": 2, "category_path": "Electronics > Headphone"},
                {"id": 3, "parent_id": 1, "category_name": "Electronics", "subcategory_name": "Aerated Drinks", "category_level": 2, "category_path": "Electronics > Aerated Drinks"},
                {"id": 4, "parent_id": 1, "category_name": "Electronics", "subcategory_name": "Headphons", "category_level": 2, "category_path": "Electronics > Headphons"},
            ],
            id_key="id",
            parent_key="parent_id",
            name_key="name",
            level_key="category_level",
            stored_path_key="category_path",
        )
        res_plural = suggest_candidates(hbd_nodes[2], cha_nodes, {1: 100})
        self.assertEqual(res_plural["candidates"][0]["cha_product_category_id"], 102)
        self.assertFalse(res_plural["needs_review"])

        res_syn = suggest_candidates(
            hbd_nodes[3], cha_nodes, {}, synonyms={"aerated drinks": "soft drinks"}
        )
        self.assertEqual(res_syn["candidates"][0]["cha_product_category_id"], 200)
        self.assertFalse(res_syn["needs_review"])

        res_fuzzy = suggest_candidates(hbd_nodes[4], cha_nodes, {})
        self.assertEqual(res_fuzzy["candidates"][0]["cha_product_category_id"], 102)
        self.assertTrue(res_fuzzy["needs_review"])


if __name__ == "__main__":
    unittest.main()
