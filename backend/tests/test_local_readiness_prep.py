import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import prepare_local_readiness as plr


class TestLocalReadinessPrep(unittest.TestCase):
    def test_clean_token_and_brackets(self):
        self.assertEqual(plr.clean_token("  ['Electrical Accessories'] "), "Electrical Accessories")
        self.assertIsNone(plr.clean_token("NA"))
        self.assertIsNone(plr.clean_token("  n/a  "))
        self.assertIsNone(plr.clean_token("[]"))
        self.assertEqual(plr.clean_token("  Apollo   Pharmacy "), "Apollo Pharmacy")

    def test_clean_phone_validation(self):
        self.assertEqual(plr.clean_phone("+91 98765-43210"), "919876543210")
        self.assertIsNone(plr.clean_phone("0000000000"))
        self.assertIsNone(plr.clean_phone("12345"))
        self.assertIsNone(plr.clean_phone("NA"))

    def test_contact_and_listing_readiness_classification(self):
        c_full = plr.classify_contact_segment("9876543210", "12 MG Road, Camp")
        self.assertEqual(c_full, "CLEAN_FULL_CONTACT")
        c_phone_only = plr.classify_contact_segment("9876543210", None)
        self.assertEqual(c_phone_only, "PHONE_ONLY_MISSING_ADDR")
        c_addr_only = plr.classify_contact_segment(None, "12 MG Road, Camp")
        self.assertEqual(c_addr_only, "ADDR_ONLY_MISSING_PHONE")
        c_none = plr.classify_contact_segment(None, None)
        self.assertEqual(c_none, "MISSING_BOTH")

        self.assertEqual(plr.classify_category_status(328, "Electrical Accessories", "CURATED_SYNONYM"), "CHA_MAPPED")
        self.assertEqual(plr.classify_category_status(None, "1 Star", "NOISE_TAG"), "MISSING_OR_NOISE")
        self.assertEqual(plr.classify_category_status(None, "Custom Boutique", "UNMAPPED"), "UNMAPPED_VALID_CAT")

        self.assertEqual(plr.classify_listing_readiness("CLEAN_FULL_CONTACT", "CHA_MAPPED"), "SYNC_READY_FULL")
        self.assertEqual(plr.classify_listing_readiness("ADDR_ONLY_MISSING_PHONE", "CHA_MAPPED"), "ENRICH_CONTACTS_NEEDED")
        self.assertEqual(plr.classify_listing_readiness("CLEAN_FULL_CONTACT", "UNMAPPED_VALID_CAT"), "MAP_CATEGORY_NEEDED")
        self.assertEqual(plr.classify_listing_readiness("MISSING_BOTH", "MISSING_OR_NOISE"), "NOISE_SKIP")

    def test_product_quality_and_readiness(self):
        self.assertEqual(plr.classify_product_quality(299.0, "https://img.example/a.jpg"), "CLEAN_COMPLETE")
        self.assertEqual(plr.classify_product_quality(299.0, None), "MISSING_IMAGE_ONLY")
        self.assertEqual(plr.classify_product_quality(0, "https://img.example/a.jpg"), "MISSING_OR_ZERO_PRICE")
        self.assertEqual(plr.classify_product_quality(None, "NA"), "MISSING_MULTIPLE")

        self.assertEqual(plr.classify_product_readiness("CLEAN_COMPLETE", "CHA_MAPPED"), "SYNC_READY_FULL")
        self.assertEqual(plr.classify_product_readiness("MISSING_IMAGE_ONLY", "CHA_MAPPED"), "READY_NO_IMAGE")
        self.assertEqual(plr.classify_product_readiness("CLEAN_COMPLETE", "PCM_ONLY"), "MAP_CATEGORY_NEEDED")
        self.assertEqual(plr.classify_product_readiness("MISSING_OR_ZERO_PRICE", "CHA_MAPPED"), "FIX_PRICE_OR_DATA")


if __name__ == "__main__":
    unittest.main()
