import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import routes.readiness_matrix_routes as rmr


class TestReadinessMatrixRoutes(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(rmr.readiness_matrix_bp, url_prefix="/api/readiness-matrix")
        self.client = self.app.test_client()

    def test_safe_int_clamping(self):
        self.assertEqual(rmr._safe_int("bad", 25, 1, 200), 25)
        self.assertEqual(rmr._safe_int("999999", 25, 1, 200), 200)
        self.assertEqual(rmr._safe_int("-5", 25, 1, 200), 1)

    @patch.object(rmr, "db")
    def test_overview_returns_snapshot(self, mock_db):
        payload = {
            "sync_to_cha_executed": False,
            "listing_summary": {"canonical_listing_master": 100, "master_clean_contacts": 75, "master_missing_contacts": 25},
            "listing_matrix_cells": [],
            "product_summary": {"total_products": 50, "sync_ready_full": 40},
            "product_marketplace_matrix": [],
        }
        mock_db.session.execute.return_value.fetchone.return_value = (1, None, True, payload)
        resp = self.client.get("/api/readiness-matrix/overview")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        self.assertFalse(body["data"]["sync_to_cha_executed"])
        self.assertEqual(body["data"]["listing_summary"]["canonical_listing_master"], 100)

    @patch.object(rmr, "db")
    def test_listings_filter_and_export_csv(self, mock_db):
        sample_row = (
            1, "Gupta Kirana", "9876543210", None, None, "12 MG Road", "400001", "Mumbai", "Maharashtra",
            10, False, "Kirana", 316, "Supermarkets", "RETAIL_COMMERCE", True, "both", 2,
            "CLEAN_FULL_CONTACT", "CHA_MAPPED", "SYNC_READY_FULL",
        )
        exec_res = SimpleNamespace(
            scalar=lambda: 1,
            fetchall=lambda: [sample_row],
        )
        mock_db.session.execute.return_value = exec_res
        resp = self.client.get("/api/readiness-matrix/listings?pool=clean&page=1&limit=10")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["pool"], "clean")
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["contact_segment"], "CLEAN_FULL_CONTACT")

        export_row = (
            1, "Gupta Kirana", "9876543210", "12 MG Road", "Mumbai", "Maharashtra", "400001",
            "Kirana", 316, "Supermarkets", "both", 2, "CLEAN_FULL_CONTACT", "CHA_MAPPED", "SYNC_READY_FULL",
        )
        mock_db.session.execute.return_value = SimpleNamespace(fetchall=lambda: [export_row])
        csv_resp = self.client.get("/api/readiness-matrix/listings/export?pool=clean&limit=10")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp.content_type)
        self.assertIn("Gupta Kirana", csv_resp.get_data(as_text=True))

    @patch.object(rmr, "db")
    def test_products_endpoint_returns_paginated_items(self, mock_db):
        prod_row = (
            99, "Amazon", "B001", "Basmati Rice", "India Gate", 299.0, "https://img/a.jpg",
            10, "Grocery > Rice", 23894, "Grocery and Gourmet Foods", "CONVERTED",
            "CLEAN_COMPLETE", "CHA_MAPPED", "SYNC_READY_FULL",
        )
        mock_db.session.execute.return_value = SimpleNamespace(scalar=lambda: 1, fetchall=lambda: [prod_row])
        resp = self.client.get("/api/readiness-matrix/products?marketplace=Amazon&readiness_status=SYNC_READY_FULL")
        self.assertEqual(resp.status_code, 200)
        items = resp.get_json()["data"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["readiness_status"], "SYNC_READY_FULL")


if __name__ == "__main__":
    unittest.main()
