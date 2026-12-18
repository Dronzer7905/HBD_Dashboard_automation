import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import two_way_sync


class TestListingTwoWaySync(unittest.TestCase):
    def test_checksum_normalizes_na_placeholders(self):
        rec_clean = {
            "title": "Apollo Pharmacy",
            "address": "12 MG Road",
            "pincode": "",
            "primary_phone": "9876543210",
            "email": "",
            "website": "",
            "description": "",
            "open_hours": "",
            "category_id": "1362",
        }
        rec_with_na = {
            "title": "  Apollo Pharmacy ",
            "address": "12 MG Road",
            "pincode": "NA",
            "primary_phone": "9876543210",
            "email": "n/a",
            "website": "null",
            "description": "-",
            "open_hours": None,
            "category_id": "1362",
        }
        self.assertEqual(
            two_way_sync.compute_listing_checksum(rec_clean),
            two_way_sync.compute_listing_checksum(rec_with_na),
        )

    @patch.object(two_way_sync, "setup_two_way_sync_tables")
    @patch.object(two_way_sync.psycopg2, "connect")
    def test_push_forward_sync_batch_isolates_errors_and_inserts_category_mappings(self, mock_connect, _mock_setup):
        dash_conn = MagicMock()
        cha_conn = MagicMock()
        mock_connect.side_effect = [dash_conn, cha_conn]

        dash_cur = MagicMock()
        cha_cur = MagicMock()
        dash_conn.cursor.return_value = dash_cur
        cha_conn.cursor.return_value = cha_cur

        # Candidates: 1 invalid (bad city FK), 1 valid
        dash_cur.fetchall.return_value = [
            {
                "source_id": 1001,
                "title": "Bad City Store",
                "city": "Nowhere",
                "state": "Gujarat",
                "area": "Somewhere",
                "cha_category_id": 1362,
                "cha_category_name": "Pharmacy",
                "city_id": 999999,  # not in valid_cha_cities
                "state_id": 7,
                "area_id": 52944,
                "location_id": 90001,
                "city_slug": "nowhere",
                "address": "10 Main St",
                "primary_phone": "9876543210",
                "email": "NA",
                "pincode": "N/A",
                "website": None,
                "description": None,
            },
            {
                "source_id": 1002,
                "title": "Good Pharmacy",
                "city": "Ahmedabad",
                "state": "Gujarat",
                "area": "CG Road",
                "cha_category_id": 1362,
                "cha_category_name": "Pharmacy",
                "city_id": 2969,
                "state_id": 7,
                "area_id": 52944,
                "location_id": 90001,
                "city_slug": "ahmedabad",
                "address": "42 CG Road",
                "primary_phone": "9876543210",
                "email": "good@pharma.in",
                "pincode": "380009",
                "website": "https://pharma.in",
                "description": "24x7 chemist",
            },
        ]
        dash_cur.fetchone.return_value = {"batch_id": 42}

        cha_cur.fetchall.side_effect = [
            [{"id": 2969}],  # valid_cha_cities
            [{"id": 7}],     # valid_cha_states
            [{"id": 52944}], # valid_cha_areas
            [{"id": 1362}],  # valid_cha_categories
            [],              # existing item_slug values
        ]
        cha_cur.fetchone.side_effect = [
            {"id": 888},     # user_id check
            {"id": 247900},  # INSERT public.pages RETURNING id
        ]

        res = two_way_sync.push_forward_sync_batch(limit=10, user_id=888, item_status=2)
        self.assertEqual(res["synced"], 1)
        self.assertEqual(res["failed"], 1)

        # Verify page_category_mapping & page_category inserts happened for cha_page_id=247900 and clean slug used
        cha_sqls = [c[0][0] for c in cha_cur.execute.call_args_list]
        self.assertTrue(any("INSERT INTO public.pages" in s for s in cha_sqls))
        insert_page_args = next(c[0][1] for c in cha_cur.execute.call_args_list if "INSERT INTO public.pages" in c[0][0])
        self.assertEqual(insert_page_args[3], "good-pharmacy")
        self.assertEqual(insert_page_args[7], 52944)
        self.assertEqual(insert_page_args[8], 90001)
        self.assertTrue(any("INSERT INTO public.page_category_mapping" in s for s in cha_sqls))
        self.assertTrue(any("INSERT INTO public.page_category" in s for s in cha_sqls))


if __name__ == "__main__":
    unittest.main()
