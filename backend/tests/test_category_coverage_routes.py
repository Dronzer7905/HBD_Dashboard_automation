import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from flask import Flask

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import routes.category_coverage_routes as coverage_mod


class _FakeResult:
    def __init__(self, row=None, rows=None, scalar_val=None):
        self._row = row
        self._rows = rows if rows is not None else []
        self._scalar = scalar_val

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows

    def scalar(self):
        return self._scalar


class TestCategoryCoverageRoutes(unittest.TestCase):
    def setUp(self):
        coverage_mod._COVERAGE_CACHE.clear()
        self.app = Flask(__name__)
        self.app.register_blueprint(coverage_mod.category_coverage_bp, url_prefix="/api/category-coverage")
        self.client = self.app.test_client()

    @patch.object(coverage_mod, "db")
    def test_products_endpoint_returns_summary_and_items(self, mock_db):
        mock_db.session.execute.side_effect = [
            _FakeResult(row=(1000, 900, 100, 750)),  # summary_sql
            _FakeResult(scalar_val=12),              # total_categories
            _FakeResult(rows=[("Flipkart", 100)]),   # unmapped_by_marketplace
            _FakeResult(scalar_val=2),               # count_sql
            _FakeResult(rows=[
                (101, "Amazon", "Grocery", "Snacks", "", 2, "Grocery > Snacks", 24424, "Snack Foods", 500),
                (102, "DMart", "Dairy", "", "", 1, "Dairy", None, None, 400),
            ]),
        ]

        res = self.client.get("/api/category-coverage/products?limit=20&sort_by=product_count&sort_dir=desc")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["status"], "success")
        data = body["data"]
        self.assertEqual(data["summary"]["total_products"], 1000)
        self.assertEqual(data["summary"]["mapped_products"], 900)
        self.assertEqual(data["summary"]["unmapped_products"], 100)
        self.assertEqual(data["summary"]["coverage_percent"], 90.0)
        self.assertEqual(data["summary"]["cha_coverage_percent"], 75.0)
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(data["items"][0]["status"], "CHA_MAPPED")
        self.assertEqual(data["items"][1]["status"], "CHA_UNMAPPED")

    @patch.object(coverage_mod, "db")
    def test_products_unmapped_filter_surfaces_unmapped_marketplaces(self, mock_db):
        mock_db.session.execute.side_effect = [
            _FakeResult(row=(500, 420, 80, 300)),
            _FakeResult(scalar_val=5),
            _FakeResult(rows=[("JioMart", 50), ("DMart", 30)]),
        ]

        res = self.client.get("/api/category-coverage/products?status=unmapped&search=jio")
        self.assertEqual(res.status_code, 200)
        items = res.get_json()["data"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["marketplace_name"], "JioMart")
        self.assertEqual(items[0]["product_count"], 50)
        self.assertEqual(items[0]["status"], "UNMAPPED")

    @patch.object(coverage_mod, "db")
    def test_listings_endpoint_returns_summary_and_unmapped_rows(self, mock_db):
        mock_db.session.execute.side_effect = [
            _FakeResult(row=(1000, 800, 200, 650, 25)),  # summary
            _FakeResult(scalar_val=2),                     # count_sql
            _FakeResult(rows=[
                ("['Pharmacy']", "", "Pharmacy", 1362, "Pharmacy", "EXACT_NAME", 100, 500),
                ("UNMAPPED", "", None, None, None, None, None, 200),
            ]),
        ]

        res = self.client.get("/api/category-coverage/listings?source=item_data&group_by=category&sort_by=category_name&sort_dir=asc")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertEqual(data["summary"]["total_listings"], 1000)
        self.assertEqual(data["summary"]["unmapped_listings"], 200)
        self.assertEqual(data["summary"]["cha_mapped_listings"], 650)
        self.assertEqual(data["items"][0]["status"], "CHA_MAPPED")
        self.assertEqual(data["items"][1]["status"], "UNMAPPED")
        self.assertEqual(data["items"][1]["listing_count"], 200)

    @patch.object(coverage_mod, "db")
    def test_listings_canonical_master_default(self, mock_db):
        mock_db.session.execute.side_effect = [
            _FakeResult(row=(2167279, 1923885, 243394, 1712532, 3147, 211353)),
            _FakeResult(scalar_val=2),
            _FakeResult(rows=[
                ("Pharmacy", "", "Pharmacy", 1362, "Pharmacy", "CHA_MAPPED", 52620),
                ("MISSING_OR_NOISE", "", "MISSING_OR_NOISE", None, None, "MISSING_OR_NOISE", 221333),
            ]),
        ]
        res = self.client.get("/api/category-coverage/listings?refresh=true")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertEqual(data["source"], "listing_master")
        self.assertEqual(data["summary"]["total_listings"], 2167279)
        self.assertEqual(data["items"][0]["status"], "CHA_MAPPED")
        self.assertEqual(data["items"][1]["status"], "MISSING_OR_NOISE")

    def test_safe_int_bounds(self):
        self.assertEqual(coverage_mod._safe_int("9999", 50, 1, 200), 200)
        self.assertEqual(coverage_mod._safe_int("-5", 50, 1, 200), 1)
        self.assertEqual(coverage_mod._safe_int("abc", 50, 1, 200), 50)


if __name__ == "__main__":
    unittest.main()
