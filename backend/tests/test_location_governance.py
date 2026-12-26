import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.location_governance_service import (
    RANDOM_HEX_SLUG_RE,
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
    clean_post_office_area,
    extract_pincode_from_address,
    is_placeholder,
    normalize_state,
    strip_state_suffix,
)
from dry_run_preflight_validator import _is_placeholder


class TestLocationGovernance(unittest.TestCase):
    def test_placeholder_detection_across_variants(self):
        for bad in ("NA", "na", "N/A", "null", "NONE", "Unknown", "Not Available", "-", "--", "City", "State", ""):
            self.assertTrue(is_placeholder(bad), f"Expected placeholder for {bad!r}")
            self.assertIsNone(clean_location_token(bad))
            self.assertTrue(_is_placeholder(bad))
        self.assertEqual(clean_location_token("  Greater Noida\r\n "), "Greater Noida")

    def test_pincode_cleaning_and_extraction(self):
        self.assertEqual(clean_pincode("313001.0"), "313001")
        self.assertIsNone(clean_pincode("0"))
        self.assertIsNone(clean_pincode("000000"))
        self.assertIsNone(clean_pincode("NA"))
        self.assertEqual(extract_pincode_from_address("Shop 4, Andheri West, Mumbai - 400058"), "400058")
        self.assertIsNone(extract_pincode_from_address("No pin address here"))

    def test_state_and_city_suffix_normalization(self):
        self.assertEqual(normalize_state("OD")[:3], ("Odisha", "OD", 20))
        self.assertEqual(normalize_state("Orissa")[:3], ("Odisha", "OD", 20))
        self.assertEqual(normalize_state("Pondicherry")[:3], ("Puducherry", "PY", 35))
        self.assertEqual(normalize_state("LADAKH")[:3], ("Ladakh", "LA", 36))
        self.assertEqual(strip_state_suffix("Kota Rajasthan", "Rajasthan"), "Kota")
        self.assertEqual(strip_state_suffix("Kanpur Uttar Pradesh", "Uttar Pradesh"), "Kanpur")
        self.assertEqual(clean_post_office_area("Balicha B.O"), "Balicha")

    def test_clean_listing_slug_never_appends_random_hex(self):
        used = {"atm-cars"}
        # Uses area when title already taken — never random hex, never duplicate city/state
        slug1 = build_clean_listing_slug("ATM Cars", "Santacruz West", "Mumbai", "Maharashtra", used)
        self.assertEqual(slug1, "atm-cars-santacruz-west")
        self.assertIsNone(RANDOM_HEX_SLUG_RE.search(slug1))

        # Suppresses duplicated city name already present inside title ('Mangalore')
        slug2 = build_clean_listing_slug("Sulthan Watches, Mangalore", None, "Mangalore", "Karnataka", used)
        self.assertEqual(slug2, "sulthan-watches-mangalore")

        # Strips state suffix from city before building slug
        slug3 = build_clean_listing_slug("Sangam Auto Centre", None, "Kanpur Uttar Pradesh", "Uttar Pradesh", used)
        self.assertEqual(slug3, "sangam-auto-centre")

        # Colliding completely -> numeric -2, never md5 hex
        slug4 = build_clean_listing_slug("Sangam Auto Centre", None, "Kanpur Uttar Pradesh", "Uttar Pradesh", used)
        self.assertEqual(slug4, "sangam-auto-centre-kanpur")
        slug5 = build_clean_listing_slug("Sangam Auto Centre", None, "Kanpur Uttar Pradesh", "Uttar Pradesh", used)
        self.assertEqual(slug5, "sangam-auto-centre-kanpur-2")
        self.assertIsNone(RANDOM_HEX_SLUG_RE.search(slug5))

        # Placeholder N/A area never emits '-na' in URL slug
        slug_na = build_clean_listing_slug("Apex Bakery", "N/A", "Mumbai", "Maharashtra", used)
        self.assertEqual(slug_na, "apex-bakery")
        self.assertFalse(slug_na.endswith("-na"))

    def test_product_slug_never_appends_random_hex_or_na(self):
        from sync_approved_batch import make_product_slug
        used = {"haldi-powder"}
        s1 = make_product_slug("Haldi Powder", used, brand="DMart", cat_name="Spices")
        self.assertEqual(s1, "haldi-powder-dmart")
        self.assertIsNone(RANDOM_HEX_SLUG_RE.search(s1))

        s2 = make_product_slug("Haldi Powder", used, brand="DMart", cat_name="Spices")
        self.assertEqual(s2, "haldi-powder-spices")
        self.assertIsNone(RANDOM_HEX_SLUG_RE.search(s2))

        s3 = make_product_slug("Haldi Powder", used, brand="NA", cat_name="n/a")
        self.assertIsNone(RANDOM_HEX_SLUG_RE.search(s3))
        self.assertFalse(s3.endswith("-na"))


class TestLocationAuditRoutes(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("FLASK_ENV", "development")
        from app import app
        self.client = app.test_client()

    def test_location_audit_overview_endpoint_returns_json(self):
        with patch("routes.location_audit_routes.db.session.execute") as mock_exec:
            mock_exec.side_effect = [
                type("R", (), {"fetchone": lambda self: (368846, 38, 10298, 281085, 262369)})(),
                type("R", (), {"fetchone": lambda self: (164902, 19586)})(),
                type("R", (), {"scalar": lambda self: 164902})(),
                type("R", (), {"fetchone": lambda self: (1, None, "POST_SCRUB", 0, {})})(),
                type("R", (), {"fetchone": lambda self: (2167279, 1650000, 140265, 1200, 375814, 900000, 1266079, 1200, 0)})(),
                type("R", (), {"fetchall": lambda self: [("VALID_VERIFIED", "VALID", 1159, 120000)]})(),
            ]
            with patch("routes.location_audit_routes._cha_metrics_snapshot", return_value={"total_pages": 247787, "pages_missing_area_id": 0, "random_hex_slugs": 0}):
                resp = self.client.get("/api/location-audit/overview")
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()["data"]
                self.assertEqual(data["canonical_master"]["india_post_unique_pincodes"], 19586)
                self.assertEqual(data["na_shield"]["listing_master_na_leaks"], 0)


if __name__ == "__main__":
    unittest.main()
