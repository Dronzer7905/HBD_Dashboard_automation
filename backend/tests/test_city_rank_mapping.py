
"""Unit tests for city-rank mapping, collisions, overrides, and NULL safety."""

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

MAPPER_PATH = (
    ROOT
    / "backend"
    / "scripts"
    / "map_city_rank_to_cleaned_location_master_db.py"
)

spec = importlib.util.spec_from_file_location(
    "map_city_rank_to_cleaned_location_master_db",
    MAPPER_PATH,
)

if spec is None or spec.loader is None:
    raise ImportError(
        f"Could not load mapping script: {MAPPER_PATH}"
    )

mapper = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mapper
spec.loader.exec_module(mapper)


def location(
    location_id,
    name,
    level,
    parent_id="",
    location_type="",
    rank=None,
):
    return {
        "id": str(location_id),
        "uuid": f"uuid-{location_id}",
        "parent_id": str(parent_id),
        "location_level": str(level),
        "location_type": location_type,
        "name": name,
        "city_rank": rank,
    }


def source(
    source_id,
    state_name,
    city_name,
    city_rank,
):
    return {
        "id": source_id,
        "state_name": state_name,
        "city_name": city_name,
        "city_rank": city_rank,
    }


class CityRankMappingTests(unittest.TestCase):

    def setUp(self):
        self.locations = [
            location(1, "Chhattisgarh", 2),
            location(2, "Himachal Pradesh", 2),
            location(3, "Kerala", 2),
            location(4, "Odisha", 2),
            location(
                5,
                "Dadra & Nagar Haveli and Daman & Diu",
                2,
            ),

            location(10, "Bilaspur", 3, 1, "City"),
            location(20, "Bilaspur", 3, 2, "City"),
            location(30, "Kochi", 3, 3, "City"),
            location(40, "Bhubaneswar", 3, 4, "City"),
            location(50, "Diu", 3, 5, "City"),
            location(60, "Unmatched City", 3, 1, "City"),

            location(70, "Market Road", 4, 10, "Area"),
            location(80, "Unmatched Area", 4, 60, "Area"),
        ]

        self.ranks = [
            source(
                1001,
                "CHHATTISGARH",
                "Bilaspur",
                "4",
            ),
            source(
                1002,
                "Himachal Pradesh",
                "Bilaspur",
                "2",
            ),
            source(
                1003,
                "KERALA",
                "Kochi",
                "3",
            ),
            source(
                1004,
                "Orissa",
                "Bhubaneswar",
                "1",
            ),
            source(
                1005,
                "6",
                "Diu",
                "5",
            ),
        ]

    def test_same_city_name_in_different_states_gets_own_rank(self):
        result = mapper.map_records(
            self.locations,
            self.ranks,
            verified_overrides={},
        )

        self.assertEqual(
            result["rank_updates"][10],
            4,
        )

        self.assertEqual(
            result["rank_updates"][20],
            2,
        )

        city_statuses = {
            row["location_id"]: row["status"]
            for row in result["city_audit"]
        }

        self.assertEqual(
            city_statuses["10"],
            "MAPPED_STATE_CITY",
        )

        self.assertEqual(
            city_statuses["20"],
            "MAPPED_STATE_CITY",
        )

    def test_city_does_not_receive_rank_from_another_state(self):
        ranks = [
            source(
                2001,
                "Himachal Pradesh",
                "Bilaspur",
                "2",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        self.assertIsNone(
            result["rank_updates"][10]
        )

        self.assertEqual(
            result["rank_updates"][20],
            2,
        )

        city_statuses = {
            row["location_id"]: row["status"]
            for row in result["city_audit"]
        }

        self.assertEqual(
            city_statuses["10"],
            "NO_STATE_CITY_MATCH",
        )

    def test_conflicting_duplicate_source_ranks_are_ambiguous(self):
        ranks = [
            source(
                3001,
                "Chhattisgarh",
                "Bilaspur",
                "2",
            ),
            source(
                3002,
                "CHHATTISGARH",
                "BILASPUR",
                "4",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        city_row = next(
            row
            for row in result["city_audit"]
            if row["location_id"] == "10"
        )

        self.assertIsNone(
            result["rank_updates"][10]
        )

        self.assertEqual(
            city_row["status"],
            "DUPLICATE_SOURCE_CITY_STATE_REVIEW",
        )

        self.assertEqual(
            city_row["source_rank_values"],
            "2;4",
        )

    def test_missing_source_state_is_not_matched_by_city_alone(self):
        ranks = [
            source(
                4001,
                "",
                "Bilaspur",
                "1",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        self.assertIsNone(
            result["rank_updates"][10]
        )

        self.assertIsNone(
            result["rank_updates"][20]
        )

        self.assertEqual(
            result["source_review"][0]["status"],
            "MISSING_SOURCE_STATE",
        )

    def test_state_name_case_normalization_matches(self):
        ranks = [
            source(
                5001,
                "KERALA",
                "Kochi",
                "3",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        self.assertEqual(
            result["rank_updates"][30],
            3,
        )

    def test_qa_spelling_variant_is_not_automatically_matched(self):
        # Based on Shuchi QA CSV row 912:
        # Source spelling: Kasargod
        # Verified spelling: Kasaragod
        #
        # Kerala is used on both sides to isolate the city spelling
        # difference. The QA row belongs to public.item_data, not
        # Top_cities_rank, so this source ID is synthetic.
        locations = [
            location(3, "Kerala", 2),
            location(91, "Kasaragod", 3, 3, "City"),
        ]

        ranks = [
            source(
                9012,
                "Kerala",
                "Kasargod",
                "7",
            ),
        ]

        result = mapper.map_records(
            locations,
            ranks,
            verified_overrides={},
        )

        self.assertIsNone(
            result["rank_updates"][91]
        )

        city_row = next(
            row
            for row in result["city_audit"]
            if row["location_id"] == "91"
        )

        self.assertEqual(
            city_row["status"],
            "NO_STATE_CITY_MATCH",
        )

    def test_known_state_alias_orissa_matches_odisha(self):
        ranks = [
            source(
                6001,
                "Orissa",
                "Bhubaneswar",
                "1",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        self.assertEqual(
            result["rank_updates"][40],
            1,
        )

    def test_numeric_state_requires_explicit_id_mode(self):
        ranks = [
            source(
                7001,
                "123",
                "Bilaspur",
                "1",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
        )

        self.assertIsNone(
            result["rank_updates"][10]
        )

        self.assertIsNone(
            result["rank_updates"][20]
        )

        self.assertEqual(
            result["source_review"][0]["status"],
            "NUMERIC_STATE_REQUIRES_EXPLICIT_ID_MODE",
        )

    def test_numeric_state_location_id_maps_when_explicit_mode_enabled(self):
        ranks = [
            source(
                7002,
                "5",
                "Diu",
                "5",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
            numeric_state_is_location_id=True,
        )

        self.assertEqual(
            result["rank_updates"][50],
            5,
        )

        city_row = next(
            row
            for row in result["city_audit"]
            if row["location_id"] == "50"
        )

        self.assertEqual(
            city_row["status"],
            "MAPPED_STATE_CITY",
        )

    def test_invalid_numeric_state_location_id_is_sent_for_review(self):
        ranks = [
            source(
                8001,
                "999",
                "Diu",
                "5",
            ),
        ]

        result = mapper.map_records(
            self.locations,
            ranks,
            verified_overrides={},
            numeric_state_is_location_id=True,
        )

        self.assertIsNone(
            result["rank_updates"][50]
        )

        self.assertEqual(
            result["source_review"][0]["status"],
            "INVALID_OR_NON_STATE_LOCATION_ID",
        )

    def test_unmatched_city_remains_unranked(self):
        result = mapper.map_records(
            self.locations,
            self.ranks,
            verified_overrides={},
        )

        self.assertIsNone(
            result["rank_updates"][60]
        )

    def test_area_inherits_only_its_parent_city_rank(self):
        result = mapper.map_records(
            self.locations,
            self.ranks,
            verified_overrides={},
        )

        self.assertEqual(
            result["rank_updates"][70],
            4,
        )

        self.assertIsNone(
            result["rank_updates"][80]
        )

        area_statuses = {
            row["area_id"]: row["status"]
            for row in result["area_audit"]
        }

        self.assertEqual(
            area_statuses["70"],
            "INHERITED_FROM_PARENT_CITY",
        )

        self.assertEqual(
            area_statuses["80"],
            "PARENT_CITY_HAS_NO_RANK",
        )

    def test_null_proposals_are_excluded_from_master_updates(self):
        proposed_updates = {
            10: 4,
            20: None,
            30: 3,
            40: None,
        }

        safe_updates = mapper.non_null_rank_updates(
            proposed_updates
        )

        self.assertEqual(
            safe_updates,
            {
                10: 4,
                30: 3,
            },
        )

    def test_null_proposals_remain_available_for_audit(self):
        result = mapper.map_records(
            self.locations,
            self.ranks,
            verified_overrides={},
        )

        self.assertIn(
            60,
            result["rank_updates"],
        )

        self.assertIsNone(
            result["rank_updates"][60]
        )

        safe_updates = mapper.non_null_rank_updates(
            result["rank_updates"]
        )

        self.assertNotIn(
            60,
            safe_updates,
        )

    def test_verified_city_override_is_validated_and_applied(self):
        locations = [
            location(
                1,
                "Andhra Pradesh",
                2,
            ),
            location(
                44,
                "Atmakur Andhra Pradesh",
                3,
                1,
                "City",
            ),
        ]

        ranks = [
            source(
                1213,
                "Andhra Pradesh",
                "Atmakur",
                "3",
            ),
        ]

        overrides = {
            1213: (
                44,
                "Atmakur",
                "Atmakur Andhra Pradesh",
                3,
                "Andhra Pradesh",
                "VERIFIED_CITY_ALIAS",
            ),
        }

        result = mapper.map_records(
            locations,
            ranks,
            verified_overrides=overrides,
        )

        self.assertEqual(
            result["rank_updates"][44],
            3,
        )

        self.assertEqual(
            result["override_audit"][0]["status"],
            "OVERRIDE_VALIDATED",
        )

    def test_invalid_verified_override_is_rejected(self):
        locations = [
            location(
                1,
                "Andhra Pradesh",
                2,
            ),
            location(
                44,
                "Different City Name",
                3,
                1,
                "City",
            ),
        ]

        ranks = [
            source(
                1213,
                "Andhra Pradesh",
                "Atmakur",
                "3",
            ),
        ]

        overrides = {
            1213: (
                44,
                "Atmakur",
                "Atmakur Andhra Pradesh",
                3,
                "Andhra Pradesh",
                "VERIFIED_CITY_ALIAS",
            ),
        }

        with self.assertRaises(mapper.MappingError):
            mapper.map_records(
                locations,
                ranks,
                verified_overrides=overrides,
            )

    def test_duplicate_master_city_state_key_is_reviewed(self):
        locations = [
            location(1, "Chhattisgarh", 2),
            location(10, "Bilaspur", 3, 1, "City"),
            location(11, "BILASPUR", 3, 1, "City"),
        ]

        ranks = [
            source(
                9001,
                "Chhattisgarh",
                "Bilaspur",
                "4",
            ),
        ]

        result = mapper.map_records(
            locations,
            ranks,
            verified_overrides={},
        )

        for row in result["city_audit"]:
            self.assertEqual(
                row["status"],
                "DUPLICATE_MASTER_STATE_CITY_REVIEW",
            )

        self.assertIsNone(
            result["rank_updates"][10]
        )

        self.assertIsNone(
            result["rank_updates"][11]
        )


if __name__ == "__main__":
    unittest.main()
