import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from verify_cha_db_integrity import (
    detect_page_issues,
    format_markdown_report,
    is_placeholder_value,
    parse_category_tokens,
)


class TestChaDbVerification(unittest.TestCase):
    def test_parse_category_tokens_handles_multi_and_invalid(self):
        self.assertEqual(parse_category_tokens("35,1352,19828"), [35, 1352, 19828])
        self.assertEqual(parse_category_tokens(" 35, 35 , abc , 0, 10 "), [35, 10])
        self.assertEqual(parse_category_tokens(None), [])
        self.assertEqual(parse_category_tokens(""), [])

    def test_is_placeholder_value(self):
        for bad in ("NA", "n/a", "N/A", "null", "None", "nan", "-", "--", "  na  "):
            self.assertTrue(is_placeholder_value(bad), f"Expected placeholder for {bad!r}")
        for good in (None, "", "123 Main St", "info@example.com", 0):
            self.assertFalse(is_placeholder_value(good), f"Unexpected placeholder for {good!r}")

    def test_detect_page_issues_clean_row(self):
        row = {
            "id": 1,
            "user_id": 888,
            "title": "Test Store",
            "item_slug": "test-store",
            "category_id": "28318",
            "city_id": 100,
            "state_id": 10,
            "address": "12 MG Road",
            "primary_phone": "9876543210",
            "email": "",
            "website": None,
        }
        issues = detect_page_issues(row)
        self.assertEqual(issues["na_fields"], [])
        self.assertEqual(issues["missing_fields"], [])

    def test_detect_page_issues_catches_na_and_missing_required(self):
        row = {
            "id": 2,
            "user_id": 888,
            "title": "Broken Biz",
            "item_slug": "broken-biz",
            "category_id": None,
            "city_id": 100,
            "state_id": None,
            "address": "N/A",
            "primary_phone": "",
            "item_phone": None,
            "email": "null",
        }
        issues = detect_page_issues(row)
        self.assertEqual(issues["na_fields"], ["address", "email"])
        self.assertEqual(issues["missing_fields"], ["category_id", "state_id", "phone"])

    def test_format_markdown_report(self):
        sample_report = {
            "global_pages": {
                "total_pages": 247585,
                "max_page_id": 247673,
                "dup_slugs": 0,
                "dup_db_primary_id": 180,
                "null_category_pages_count": 0,
                "null_category_pages": [],
                "missing_pcm_pages_count": 0,
                "missing_pcm_pages": [],
                "pcm_orphan_page_id": 0,
                "pcm_orphan_category_id": 0,
                "orphan_fks": {
                    "city_id": 0, "state_id": 0, "area_id": 0,
                    "user_id": 0, "null_city_id": 0, "null_state_id": 0,
                },
                "literal_na_rows": 0,
            },
            "recent_synced_pages": {
                "inspected_count": 20,
                "invalid_category_tokens": [],
                "na_issues": [],
                "missing_required_fields": [],
                "near_duplicates": [],
            },
            "catalog_and_bridge": {
                "catalog_items_orphan_category_id": 0,
                "bridge_orphan_links": 0,
            },
            "hbd_sync_drift": {
                "dash_synced_pages_count": 12,
                "synced_pages_missing_in_cha_count": 0,
                "synced_pages_missing_in_cha": [],
                "ref_cha_existing_pages_count": 247585,
                "ref_cha_delta": 0,
            },
        }
        md = format_markdown_report(sample_report)
        self.assertIn("247,585", md)
        self.assertIn("missing in CHA: 0", md)


if __name__ == "__main__":
    unittest.main()
