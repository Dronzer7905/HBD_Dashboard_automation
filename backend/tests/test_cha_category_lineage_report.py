"""Unit tests for read-only CHA Category Source & Mapping Provenance Report (GH #76)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.cha_category_lineage_report import (
    build_category_lineage_report,
    classify_alignment_status,
    summarize_lineage_rows,
)


class _FakeCursor:
    def __init__(self, responses):
        self._responses = list(responses)
        self._idx = 0
        self.executed_sql = []

    def execute(self, sql, params=None):
        self.executed_sql.append(" ".join(str(sql).split()))

    def fetchall(self):
        res = self._responses[self._idx]
        self._idx += 1
        return res

    def fetchone(self):
        res = self._responses[self._idx]
        self._idx += 1
        return res

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeConn:
    def __init__(self, responses):
        self.cursor_obj = _FakeCursor(responses)
        self.committed = False

    def cursor(self, cursor_factory=None):
        return self.cursor_obj

    def commit(self):
        self.committed = True

    def close(self):
        pass


class TestChaCategoryLineageReport(unittest.TestCase):
    def test_classify_alignment_status(self):
        self.assertEqual(
            classify_alignment_status("matched", "EXACT_LEAF", "Ethnic Wear", "Ethnic Wear", 32521),
            "matched",
        )
        self.assertEqual(
            classify_alignment_status("matched", "PARENT_EXACT", "Sarees", "Ethnic Wear", 32521),
            "picked_cha",
        )
        self.assertEqual(
            classify_alignment_status("matched", "ALIGNMENT_TABLE", "Clothing & Accessories", "Clothing and Accessories", 23887),
            "matched",
        )
        self.assertEqual(
            classify_alignment_status("unmapped", None, "Unknown", None, None),
            "unmapped",
        )

    def test_summarize_lineage_rows_groups_and_counts(self):
        crosswalk_rows = [
            {
                "pcm_id": 3,
                "pcm_leaf_name": "Ethnic Wear",
                "cha_product_category_id": 32521,
                "cha_product_category_name": "Ethnic Wear",
                "match_type": "EXACT_LEAF",
                "ppc_name": "Ethnic Wear",
                "ppc_parent_id": 24313,
                "ppc_slug": "ethnic-wear",
            },
            {
                "pcm_id": 4,
                "pcm_leaf_name": "Sarees",
                "cha_product_category_id": 32521,
                "cha_product_category_name": "Ethnic Wear",
                "match_type": "PARENT_EXACT",
                "ppc_name": "Ethnic Wear",
                "ppc_parent_id": 24313,
                "ppc_slug": "ethnic-wear",
            },
            {
                "pcm_id": 999,
                "pcm_leaf_name": "Unmapped Leaf",
                "cha_product_category_id": None,
                "cha_product_category_name": None,
                "match_type": None,
                "ppc_name": None,
                "ppc_parent_id": None,
                "ppc_slug": None,
            },
        ]
        alignment_rows = [
            {
                "hbd_product_category_id": 3,
                "cha_product_category_id": 32521,
                "alignment_status": "matched",
                "match_type": "auto",
            }
        ]
        summary = summarize_lineage_rows(
            crosswalk_rows=crosswalk_rows,
            alignment_rows=alignment_rows,
            synced_counts_by_cat={32521: 42},
        )
        self.assertEqual(summary["total_hbd_categories"], 3)
        self.assertEqual(summary["distinct_cha_categories_used"], 1)
        self.assertEqual(summary["status_counts"], {"matched": 1, "picked_cha": 1, "unmapped": 1})
        self.assertEqual(summary["total_synced_affiliate_products"], 42)
        top = summary["categories"][0]
        self.assertEqual(top["cha_product_category_id"], 32521)
        self.assertEqual(top["synced_affiliate_count"], 42)
        self.assertEqual(top["hbd_categories_mapped"], 2)
        self.assertEqual(top["alignment_status"], "picked_cha")

    def test_build_category_lineage_report_is_read_only_and_exports(self):
        fake_conn = _FakeConn(
            responses=[
                [
                    {
                        "pcm_id": 1,
                        "marketplace_name": "Amazon",
                        "pcm_leaf_name": "Electronics",
                        "pcm_category_path": "Electronics",
                        "cha_product_category_id": 23876,
                        "cha_product_category_name": "Electronics",
                        "cha_root_category_id": 23876,
                        "cha_subcategory_id": None,
                        "confidence_score": 100,
                        "match_type": "EXACT_LEAF",
                        "ppc_name": "Electronics",
                        "ppc_parent_id": 0,
                        "ppc_slug": "electronics",
                    }
                ],
                [
                    {
                        "hbd_product_category_id": 1,
                        "cha_product_category_id": 23876,
                        "alignment_status": "matched",
                        "match_type": "auto",
                        "confidence_score": 100,
                        "reviewed_by": "auto-mapper",
                        "notes": "Exact match",
                    }
                ],
                [{"product_category_id": 23876, "cnt": 15}],
                {
                    "ref_cha_page_product_categories": 23878,
                    "ref_cha_pagecategories": 24357,
                    "hbd_product_category_master": 4898,
                    "ref_cha_crosswalk": 4898,
                    "hbd_cha_alignment": 4434,
                    "synced_affiliate_products": 15,
                },
            ]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            report = build_category_lineage_report(dash_conn=fake_conn, export_dir=tmpdir)
            self.assertTrue(report["read_only"])
            self.assertFalse(fake_conn.committed)
            for sql in fake_conn.cursor_obj.executed_sql:
                self.assertTrue(sql.upper().startswith("SELECT"))
            self.assertTrue(os.path.exists(report["exports"]["json_path"]))
            self.assertTrue(os.path.exists(report["exports"]["csv_path"]))


if __name__ == "__main__":
    unittest.main()
