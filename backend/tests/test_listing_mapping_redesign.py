import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import services.business_product_mapping_service as bpm


class TestListingMappingRedesign(unittest.TestCase):
    def test_contains_keyword_uses_word_boundaries(self):
        self.assertTrue(bpm._contains_keyword("Local ATM Locations", "atm"))
        self.assertFalse(bpm._contains_keyword("Medical Treatment Center", "atm"))
        self.assertFalse(bpm._contains_keyword("Departmental Store", "men"))
        self.assertTrue(bpm._contains_keyword("Men's Clothing Store", "men"))

    def test_classify_business_domain_prevents_blind_retail_fallback(self):
        # Non-retail services & utilities must never default to grocery retail
        for cat, sub, name in [
            ("Services", "", "Fast Courier"),
            ("Post Office", "", "India Post"),
            ("Restaurants", "Casual Dining", "Spice Garden"),
            ("Doctor", "", "Dr Sharma Clinic"),
            ("Manufacturing Services", "", "Apex Steel Works"),
            ("Completely Unknown Category", "", "XYZ Enterprise"),
        ]:
            info = bpm.classify_business_domain(cat, sub, name)
            self.assertFalse(info["is_retail"], f"Expected non-retail for {cat}/{name}, got {info}")

    def test_classify_business_domain_uses_business_name_for_generic_shopping(self):
        pharma = bpm.classify_business_domain("Shopping", "", "Apollo Pharmacy")
        self.assertTrue(pharma["is_retail"])
        self.assertEqual(pharma["domain"], "RETAIL_PHARMA")

        shoes = bpm.classify_business_domain("Shopping", "", "Woodland Footwear Store")
        self.assertTrue(shoes["is_retail"])
        self.assertEqual(shoes["domain"], "RETAIL_FOOTWEAR")

        hosp = bpm.classify_business_domain("Retail", "", "Marengo Asia Hospital")
        self.assertFalse(hosp["is_retail"])
        self.assertEqual(hosp["domain"], "HEALTHCARE_SERVICES")

    def test_match_approved_bridge_ignores_empty_subcategory_and_respects_rejected(self):
        approved = [
            SimpleNamespace(
                business_category_id=1,
                business_subcategory_id=2,
                b_cat_name="Apparel, Clothing & Garments",
                b_sub_name="Men's Clothing",
                p_cat_id=101,
                marketplace_name="Amazon",
                category_path="Clothing & Accessories > Men",
                category_name="Clothing & Accessories",
                category_level=1,
            ),
            SimpleNamespace(
                business_category_id=3,
                business_subcategory_id=4,
                b_cat_name="Vegetables, Fruits, Grains, Dairy & FMCG / Grocery",
                b_sub_name="Grains & Pulses",
                p_cat_id=202,
                marketplace_name="DMart",
                category_path="Grocery > Flours & Grains",
                category_name="Grocery",
                category_level=1,
            ),
        ]
        # Empty b_sub must NOT match Men's Clothing or Grains & Pulses
        domain_grocery = bpm.classify_business_domain("Grocery Stores", "", "Fresh Mart")
        matched = bpm._match_approved_bridge_for_listing(
            "Grocery Stores", "", "Fresh Mart", domain_grocery, approved, rejected_cat_ids=set()
        )
        self.assertEqual([m["id"] for m in matched], [202])

        # Rejected category ID must be excluded
        matched_after_reject = bpm._match_approved_bridge_for_listing(
            "Grocery Stores", "", "Fresh Mart", domain_grocery, approved, rejected_cat_ids={202}
        )
        self.assertEqual(matched_after_reject, [])

    @patch.object(bpm, "db")
    @patch.object(bpm, "_load_listing_overrides")
    def test_non_retail_listing_returns_zero_products(self, mock_overrides, mock_db):
        mock_overrides.return_value = {}
        mock_db.session.execute.return_value.fetchone.return_value = SimpleNamespace(
            id=999,
            business_name="City Dental Clinic",
            business_category="Doctor",
            business_subcategory="Dental",
            city="Ahmedabad",
            state="Gujarat",
            address="CG Road",
            primary_phone="9999999999",
            ratings=4.5,
            stars="4.5",
            website_url="",
            data_source="Google Maps",
        )
        res = bpm.get_listing_details_and_products(999)
        self.assertFalse(res["is_retail"])
        self.assertEqual(res["products"], [])
        self.assertEqual(res["total_products_available"], 0)


if __name__ == "__main__":
    unittest.main()
