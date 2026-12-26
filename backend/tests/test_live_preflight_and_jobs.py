"""Unit & route tests for live CHA preflight, DSN target identification, JWT gates, and async jobs."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.affiliate_cha_sync import _ensure_cha_catalog_item
from services.db_dsn import describe_target, sanitize_dsn


class FakeCur:
    def __init__(self, handler):
        self.handler = handler
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self._rows = self.handler(sql, params) or []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeConn:
    def __init__(self, handler):
        self.handler = handler
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, cursor_factory=None):
        return FakeCur(self.handler)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class TestDsnAndTargetMetadata(unittest.TestCase):
    def test_sanitize_dsn_and_describe_target(self):
        cleaned = sanitize_dsn("postgresql+psycopg2://team:p@ss@10.20.30.40:5432/cityhangaround")
        self.assertEqual(cleaned, "postgresql://team:p%40ss@10.20.30.40:5432/cityhangaround")

        meta_live = describe_target(cleaned)
        self.assertEqual(meta_live["env_tier"], "LIVE")
        self.assertEqual(meta_live["host"], "10.20.30.40")
        self.assertEqual(meta_live["db_name"], "cityhangaround")
        self.assertNotIn("p@ss", str(meta_live))
        self.assertNotIn("p%40ss", str(meta_live))

        meta_local = describe_target("postgresql://u:pw@127.0.0.1:15433/cityhangaround")
        self.assertEqual(meta_local["env_tier"], "LOCAL_TUNNEL")
        self.assertNotEqual(meta_live["target_signature"], meta_local["target_signature"])


class TestAffiliateStaleCatalogProtection(unittest.TestCase):
    def test_verify_target_catalog_promotes_when_staging_id_missing_on_live(self):
        cha_sqls = []
        dash_sqls = []

        def cha_handler(sql, params):
            cha_sqls.append(sql)
            if "WHERE id = %s AND LOWER(name_key)" in sql:
                return []  # Staging ID 999 absent on Live CHA
            if "WHERE type = 'Product' AND LOWER(name_key)" in sql:
                return []
            if "INSERT INTO public.catalog_items" in sql:
                return [(501,)]
            return []

        def dash_handler(sql, params):
            dash_sqls.append(sql)
            return []

        cid, promoted = _ensure_cha_catalog_item(
            FakeCur(cha_handler),
            FakeCur(dash_handler),
            {
                "master_id": 88,
                "title": "Sample Mixer Grinder",
                "cha_catalog_item_id": 999,
                "product_category_id": 23887,
                "price": 1999,
                "list_price": 2999,
                "brand": "Bajaj",
                "image_url": "https://img.example.com/mixer.jpg",
            },
            verify_target_catalog=True,
        )
        self.assertTrue(promoted)
        self.assertEqual(cid, 501)
        self.assertTrue(any("INSERT INTO public.catalog_items" in s for s in cha_sqls))
        self.assertTrue(any("INSERT INTO gold_mart.synced_catalog_items" in s for s in dash_sqls))


class TestPreflightGapDetection(unittest.TestCase):
    @patch("services.cha_live_preflight_service.connect_dash")
    @patch("services.cha_live_preflight_service.connect_cha")
    def test_preflight_flags_missing_locations_bridges_and_zero_affiliates(self, mock_cha, mock_dash):
        from services.cha_live_preflight_service import run_cha_preflight

        def cha_handler(sql, params):
            if "FROM public.users" in sql:
                return [(1, "cityhangaround@gmail.com")]
            if "COUNT(*) FROM public.pages WHERE category_id IS NULL" in sql:
                return [(0,)]
            if "COUNT(*) FROM public.pages WHERE area_id IS NULL" in sql:
                return [(0,)]
            if "FROM public.pages\n            WHERE item_slug ~" in sql:
                return [(0,)]
            if "COUNT(*) FROM public.pages" in sql:
                return [(247000,)]
            if "COUNT(*) FROM public.catalog_items WHERE category_id IS NULL" in sql:
                return [(0,)]
            if "FROM public.catalog_items WHERE slug ~" in sql:
                return []
            if "COUNT(*) FROM public.catalog_items" in sql:
                return [(2000,)]
            if "COUNT(*) FROM public.affiliate_products" in sql:
                return [(0,)]  # Live DB has 0 affiliate products
            if "FROM public.cities c" in sql and "location_migration_map" in sql:
                return [(2,)]  # 2 missing cities
            if "FROM public.areas a" in sql and "location_migration_map" in sql:
                return [(15,)]  # 15 missing areas
            if "COUNT(*) FROM public.cities" in sql:
                return [(500,)]
            if "COUNT(*) FROM public.areas" in sql:
                return [(280000,)]
            if "COUNT(*) FROM public.locations" in sql:
                return [(280000,)]
            if "COUNT(*) FROM public.page_category_product_category" in sql:
                return [(10,)]
            if "SELECT id FROM public.cities" in sql:
                return [(10,)]
            if "SELECT id FROM public.areas" in sql:
                return [(20,)]
            if "SELECT id FROM public.locations" in sql:
                return [(30,)]
            if "SELECT id FROM public.page_categories" in sql:
                return [(4,)]
            if "SELECT id FROM public.page_product_categories" in sql:
                return [(23887,)]
            if "SELECT page_category_id, product_category_id FROM public.page_category_product_category" in sql:
                return []  # missing bridge!
            if "SELECT id, db_primary_id FROM public.pages" in sql:
                return []
            if "SELECT id, LOWER(type), LOWER(name_key) FROM public.catalog_items" in sql:
                return []
            if "SELECT id, LOWER(source), source_product_id FROM public.affiliate_products" in sql:
                return []
            return []

        def dash_handler(sql, params):
            if "to_regclass('gold_mart.sync_jobs')" in sql:
                return [(True,)]
            if "FROM gold_mart.listing_master" in sql:
                return [(10, 20, 30, 4)]
            if "FROM gold_mart.product_master_prep" in sql:
                return [(23887,)]
            if "FROM ref_cha.cha_biz_product_bridge" in sql:
                return [(4, 23887)]
            if "COUNT(*), COUNT(*) FILTER" in sql:
                return [(5, 5)]
            if "FROM gold_mart.synced_pages" in sql:
                return [(1, 999)]  # stale
            if "COUNT(*) FROM gold_mart.synced_catalog_items" in sql:
                return [(2,)]
            if "FROM gold_mart.synced_catalog_items" in sql:
                return [(888, "product", "x")]
            if "COUNT(*) FILTER (WHERE stage = 'SYNCED')" in sql:
                return [(1001,)]
            if "FROM gold_mart.synced_affiliate_products" in sql:
                return [(777, "amazon", "B0X")]
            if "FROM ref_cha.existing_pages" in sql:
                return [(248003,)]
            return []

        mock_cha.return_value = FakeConn(cha_handler)
        mock_dash.return_value = FakeConn(dash_handler)

        rep = run_cha_preflight()
        self.assertFalse(rep["preflight_passed"])
        self.assertTrue(rep["repair_required"])
        self.assertEqual(rep["live_counts"]["affiliate_products"], 0)
        self.assertEqual(rep["location_gaps"]["cities_missing_loc_map"], 2)
        self.assertEqual(rep["location_gaps"]["areas_missing_loc_map"], 15)
        self.assertEqual(rep["bridge_and_category_gaps"]["missing_bridge_pairs"], 1)
        self.assertEqual(rep["tracking_drift"]["stale_synced_affiliate_products"], 1)


class TestSyncControlRoutesSecurityAndJobs(unittest.TestCase):
    def test_post_sync_routes_require_jwt_when_not_testing(self):
        from app import app

        prev_testing = app.config.get("TESTING", False)
        prev_bypass = os.environ.pop("SYNC_ALLOW_LOCAL_BYPASS", None)
        app.config["TESTING"] = False
        try:
            client = app.test_client()
            resp = client.post("/api/sync-control/preflight", json={})
            self.assertEqual(resp.status_code, 401)
            resp2 = client.post("/api/sync-control/jobs/start", json={"job_type": "LISTINGS"})
            self.assertEqual(resp2.status_code, 401)
        finally:
            app.config["TESTING"] = prev_testing
            if prev_bypass is not None:
                os.environ["SYNC_ALLOW_LOCAL_BYPASS"] = prev_bypass

    @patch("routes.sync_control_routes.dispatch_sync_job", return_value="celery")
    @patch("routes.sync_control_routes.create_sync_job", return_value="job-uuid-1234")
    @patch("routes.sync_control_routes.get_target_gate_state")
    @patch("routes.sync_control_routes.get_dash_conn")
    def test_jobs_start_enforces_preflight_then_queues(
        self, mock_conn, mock_gate, mock_create, mock_dispatch
    ):
        from flask_jwt_extended import create_access_token
        from app import app

        mock_conn.return_value = MagicMock()
        prev_testing = app.config.get("TESTING", False)
        app.config["TESTING"] = False
        try:
            with app.app_context():
                token = create_access_token(identity="1")
            headers = {"Authorization": f"Bearer {token}"}
            client = app.test_client()

            mock_gate.return_value = {
                "preflight_passed": False,
                "target_label": "LIVE (x:5432/cha)",
                "report": {"blocking_reasons": ["Missing areas"]},
            }
            blocked = client.post(
                "/api/sync-control/jobs/start",
                json={"job_type": "LISTINGS", "limit": 200, "confirm_text": "APPROVE_SYNC_BATCH"},
                headers=headers,
            )
            self.assertEqual(blocked.status_code, 409)

            mock_gate.return_value = {"preflight_passed": True, "target_label": "LIVE (x:5432/cha)"}
            ok = client.post(
                "/api/sync-control/jobs/start",
                json={"job_type": "AFFILIATE_PRODUCTS", "limit": 100, "confirm_text": "APPROVE_SYNC_BATCH"},
                headers=headers,
            )
            self.assertEqual(ok.status_code, 202)
            self.assertEqual(ok.get_json()["data"]["job_id"], "job-uuid-1234")
            mock_dispatch.assert_called_once_with("job-uuid-1234")
        finally:
            app.config["TESTING"] = prev_testing


if __name__ == "__main__":
    unittest.main()
