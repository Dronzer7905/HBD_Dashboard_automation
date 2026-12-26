"""Unit tests for Track E2 (GH #43) affiliate two-way sync to CityHangaround."""

import unittest

from services.affiliate_cha_sync import (
    compute_affiliate_checksum,
    get_affiliate_sync_progress,
    pull_affiliate_reverse_sync,
    push_affiliate_products_to_cha,
    validate_candidate_row,
)


def _valid_row(**overrides):
    row = {
        "offer_id": 101,
        "master_id": 5001,
        "source_product_id": "B0TEST1234",
        "title": "Sample Echo Dot",
        "brand": "Amazon",
        "source_url": "https://www.amazon.in/dp/B0TEST1234",
        "image_url": "https://images.example.com/echo.jpg",
        "price": 2999.0,
        "list_price": 4499.0,
        "availability": "In Stock",
        "affiliate_status": "CONVERTED",
        "affiliate_tag": "gadgetrevi0cc-21",
        "affiliate_url": "https://www.amazon.in/dp/B0TEST1234?tag=gadgetrevi0cc-21",
        "cha_catalog_item_id": 42,
        "product_category_id": 23887,
        "category_name": "Electronics",
        "is_manually_edited": False,
        "cha_affiliate_id": None,
        "previous_checksum": None,
    }
    row.update(overrides)
    return row


class FakeCursor:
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
        return FakeCursor(self.handler)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class TestAffiliateChaSyncValidation(unittest.TestCase):
    def test_valid_candidate_passes(self):
        ok, reason = validate_candidate_row(_valid_row())
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_blocks_pending_or_untagged_url(self):
        ok, reason = validate_candidate_row(_valid_row(affiliate_status="PENDING"))
        self.assertFalse(ok)
        self.assertEqual(reason, "NOT_CONVERTED")

        ok2, reason2 = validate_candidate_row(
            _valid_row(affiliate_url="https://www.amazon.in/dp/B0TEST1234")
        )
        self.assertFalse(ok2)
        self.assertEqual(reason2, "MISSING_AFFILIATE_TAG")

    def test_allows_missing_catalog_item_but_blocks_missing_category(self):
        ok, reason = validate_candidate_row(_valid_row(cha_catalog_item_id=None))
        self.assertTrue(ok)
        self.assertIsNone(reason)

        ok2, reason2 = validate_candidate_row(_valid_row(product_category_id=None))
        self.assertFalse(ok2)
        self.assertEqual(reason2, "MISSING_CHA_CATEGORY")

        ok3, reason3 = validate_candidate_row(_valid_row(category_name=""))
        self.assertFalse(ok3)
        self.assertEqual(reason3, "MISSING_CHA_CATEGORY")

    def test_blocks_manually_edited_rows(self):
        ok, reason = validate_candidate_row(_valid_row(is_manually_edited=True))
        self.assertFalse(ok)
        self.assertEqual(reason, "LOCKED_MANUAL_EDIT")

    def test_blocks_generic_placeholder_categories(self):
        for bad_cat in ("Others", "Other", "misc", "Unknown", "NA"):
            ok, reason = validate_candidate_row(_valid_row(category_name=bad_cat))
            self.assertFalse(ok)
            self.assertEqual(reason, "MISSING_CHA_CATEGORY")

    def test_unicode_titles_do_not_collapse_to_same_name_key(self):
        from services.affiliate_cha_sync import _name_key_catalog
        k1 = _name_key_catalog("प्रीमियम राखी कॉम्बो गिफ्ट")
        k2 = _name_key_catalog("जीसी बिल्ली वसूली सूट")
        self.assertNotEqual(k1, "product")
        self.assertNotEqual(k1, k2)

    def test_fetch_candidate_rows_avoids_id_collision_and_prioritizes_crosswalk(self):
        from services.affiliate_cha_sync import _fetch_candidate_rows
        captured = []

        def dash_handler(sql, params):
            captured.append(sql)
            return []

        _fetch_candidate_rows(FakeCursor(dash_handler), limit=10)
        self.assertEqual(len(captured), 1)
        sql = captured[0]
        self.assertNotIn("sci.source_product_id = pmo.master_id", sql)
        self.assertIn("sci.name_key", sql)
        self.assertIn("COALESCE(pcc.cha_product_category_id, sp.cha_category_id, sci.category_id)", sql)


class TestAffiliateChaSyncExecution(unittest.TestCase):
    def test_dry_run_makes_zero_writes(self):
        rows = [_valid_row(), _valid_row(offer_id=102, affiliate_status="PENDING")]
        dash_conn = FakeConn(lambda sql, params: rows if "FROM public.product_master_offer" in sql else [])
        res = push_affiliate_products_to_cha(limit=10, dry_run=True, dash_conn=dash_conn)

        self.assertTrue(res["dry_run"])
        self.assertEqual(res["scanned"], 2)
        self.assertEqual(res["eligible"], 1)
        self.assertEqual(res["rejected_count"], 1)
        self.assertEqual(res["synced"], 0)
        self.assertEqual(dash_conn.commits, 0)

    def test_live_push_inserts_without_on_conflict_and_tracks_ledger(self):
        rows = [_valid_row()]
        dash_sqls = []
        cha_sqls = []

        def dash_handler(sql, params):
            dash_sqls.append(sql)
            if "FROM public.product_master_offer" in sql:
                return rows
            return []

        def cha_handler(sql, params):
            cha_sqls.append(sql)
            if "SELECT id" in sql and "FROM public.affiliate_products" in sql:
                return []
            if "INSERT INTO public.affiliate_products" in sql:
                return [{"id": 9001}]
            return []

        dash_conn = FakeConn(dash_handler)
        cha_conn = FakeConn(cha_handler)

        res = push_affiliate_products_to_cha(
            limit=10, dry_run=False, dash_conn=dash_conn, cha_conn=cha_conn
        )

        self.assertFalse(res["dry_run"])
        self.assertEqual(res["synced"], 1)
        self.assertEqual(res["failed"], 0)
        self.assertEqual(dash_conn.commits, 1)
        self.assertEqual(cha_conn.commits, 1)
        self.assertTrue(any("INSERT INTO gold_mart.sync_ledger" in s for s in dash_sqls))
        self.assertFalse(any("ON CONFLICT" in s for s in cha_sqls))

    def test_auto_promotes_missing_catalog_item_then_syncs_affiliate(self):
        rows = [_valid_row(cha_catalog_item_id=None)]
        dash_sqls = []
        cha_sqls = []

        def dash_handler(sql, params):
            dash_sqls.append(sql)
            if "FROM public.product_master_offer" in sql:
                return rows
            return []

        def cha_handler(sql, params):
            cha_sqls.append(sql)
            if "FROM public.catalog_items" in sql and "SELECT id" in sql:
                return []
            if "INSERT INTO public.catalog_items" in sql:
                return [{"id": 7777}]
            if "FROM public.affiliate_products" in sql and "SELECT id" in sql:
                return []
            if "INSERT INTO public.affiliate_products" in sql:
                return [{"id": 9999}]
            return []

        res = push_affiliate_products_to_cha(
            limit=5, dry_run=False, dash_conn=FakeConn(dash_handler), cha_conn=FakeConn(cha_handler)
        )
        self.assertEqual(res["catalog_promoted"], 1)
        self.assertEqual(res["synced"], 1)
        self.assertTrue(any("INSERT INTO public.catalog_items" in s for s in cha_sqls))
        self.assertTrue(any("INSERT INTO gold_mart.synced_catalog_items" in s for s in dash_sqls))

    def test_reverse_sync_detects_manual_edit_and_locks(self):
        original = _valid_row(offer_price=2999.0, mrp=4499.0)
        old_cs = compute_affiliate_checksum(original)
        updates = []

        def dash_handler(sql, params):
            if "FROM gold_mart.synced_affiliate_products" in sql:
                return [
                    {
                        "sync_id": 1,
                        "offer_id": 101,
                        "master_id": 5001,
                        "source_product_id": "B0TEST1234",
                        "cha_affiliate_id": 9001,
                        "detail_checksum": old_cs,
                    }
                ]
            if "UPDATE gold_mart.synced_affiliate_products" in sql:
                updates.append(params)
            return []

        def cha_handler(sql, params):
            return [
                {
                    "id": 9001,
                    "affiliate_url": original["affiliate_url"],
                    "status": "Inactive",
                    "offer_price": 2999.0,
                    "mrp": 4499.0,
                    "product_category_id": 23887,
                }
            ]

        res = pull_affiliate_reverse_sync(
            limit=10,
            dry_run=False,
            dash_conn=FakeConn(dash_handler),
            cha_conn=FakeConn(cha_handler),
        )
        self.assertEqual(res["checked"], 1)
        self.assertEqual(res["modified_detected"], 1)
        self.assertEqual(res["locked"], 1)
        self.assertEqual(len(updates), 1)

    def test_progress_summary_returns_stage_and_cha_counts(self):
        def dash_handler(sql, params):
            if "FILTER" in sql:
                return [{"converted_offers": 1602485, "pending_offers": 0}]
            if "eligible_with_catalog_item" in sql:
                return [{"eligible_with_catalog_item": 25}]
            if "GROUP BY stage" in sql:
                return [{"stage": "SYNCED", "cnt": 10}, {"stage": "FAILED", "cnt": 1}]
            if "FROM gold_mart.sync_ledger" in sql:
                return []
            return []

        def cha_handler(sql, params):
            if "LOWER(source)" in sql:
                return [(10,)]
            return [(17,)]

        progress = get_affiliate_sync_progress(
            dash_conn=FakeConn(dash_handler),
            cha_conn=FakeConn(cha_handler),
        )
        self.assertEqual(progress["converted_offers"], 1602485)
        self.assertEqual(progress["eligible_with_catalog_item"], 25)
        self.assertEqual(progress["total_sent_tracked"], 10)
        self.assertEqual(progress["cha_live_total_affiliate_products"], 17)
        self.assertEqual(progress["cha_live_amazon_affiliate_products"], 10)


if __name__ == "__main__":
    unittest.main()
