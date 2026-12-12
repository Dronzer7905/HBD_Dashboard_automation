import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import dry_run_preflight_validator as preflight


class TestListingPreflight(unittest.TestCase):
    def test_placeholder_detection_and_cleaning(self):
        for bad in ("NA", "n/a", "N/A", "null", "None", "nan", "nat", "-", "--", "nil"):
            self.assertTrue(preflight._is_placeholder(bad))
            self.assertIsNone(preflight._clean_field(bad))
        self.assertFalse(preflight._is_placeholder("12 MG Road"))
        self.assertEqual(preflight._clean_field("  12 MG Road  ", 5), "12 MG")
        self.assertIsNone(preflight._clean_field(None))

    def test_phone_and_geo_validation(self):
        self.assertTrue(preflight._is_valid_phone("+91-9876543210"))
        self.assertFalse(preflight._is_valid_phone("12345"))
        self.assertFalse(preflight._is_valid_phone(None))

        self.assertEqual(preflight._clean_lat_lng("23.0225", "72.5714"), ("23.0225", "72.5714"))
        self.assertEqual(preflight._clean_lat_lng("0", "0"), (None, None))
        self.assertEqual(preflight._clean_lat_lng("190.0", "72.5"), (None, None))
        self.assertEqual(preflight._clean_lat_lng("NA", "72.5"), (None, None))

    @patch.object(preflight, "execute_batch")
    @patch.object(preflight.psycopg2, "connect")
    def test_run_dry_run_validation_blocks_na_and_missing_required(self, mock_connect, mock_batch):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_connect.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cur

        # Sequence of fetchall calls: cities, crosswalk, existing_pages, sample item_data
        mock_cur.fetchall.side_effect = [
            [(10, 1, "ahmedabad", "ahmedabad")],                 # ref_cha.cities
            [("Pharmacy", 1362, "Pharmacy", 100)],               # ref_cha.category_crosswalk
            [("1",)],                                            # ref_cha.existing_pages
            [
                # 1. Already in CHA
                (1, "Existing Store", "Pharmacy", "Ahmedabad", "Gujarat", "", "12 Main Rd", "9876543210", "380001", "a@b.com", "", "23.02", "72.57"),
                # 2. Literal NA in address -> PLACEHOLDER_NA_DETECTED
                (2, "NA Store", "Pharmacy", "Ahmedabad", "Gujarat", "", "NA", "9876543210", "N/A", "null", "-", "23.02", "72.57"),
                # 3. Missing phone/address -> MISSING_REQUIRED_FIELD
                (3, "No Phone Store", "Pharmacy", "Ahmedabad", "Gujarat", "", "", "123", "", "", "", None, None),
                # 4. Valid clean listing
                (4, "Clean Pharmacy", "Pharmacy", "Ahmedabad", "Gujarat", "", "45 CG Road", "9876543210", "380009", "clean@pharma.in", "", "23.0225", "72.5714"),
            ],
        ]

        summary = preflight.run_dry_run_validation(sample_size=4)
        self.assertEqual(summary["total_processed"], 4)
        self.assertEqual(summary["already_exists_in_cha"], 1)
        self.assertEqual(summary["placeholder_na_detected"], 1)
        self.assertEqual(summary["missing_required_field"], 1)
        self.assertEqual(summary["valid_ready_to_sync"], 1)

        # Ensure zero literal 'NA' or 'N/A' or 'null' strings were staged
        staged_rows = mock_batch.call_args[0][2]
        for sr in staged_rows:
            for idx in (2, 12, 13, 14, 15, 16):  # title, address, postal_code, phone, email, website
                self.assertNotIn(str(sr[idx] or "").strip().lower(), {"na", "n/a", "null", "-"})


if __name__ == "__main__":
    unittest.main()
