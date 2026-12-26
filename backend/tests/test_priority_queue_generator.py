
"""Unit tests for the database-independent scraping priority queue generator."""

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

MODULE_PATH = (
    ROOT
    / "backend"
    / "services"
    / "priority_queue_generator.py"
)

spec = importlib.util.spec_from_file_location(
    "priority_queue_generator",
    MODULE_PATH,
)

if spec is None or spec.loader is None:
    raise ImportError(
        f"Could not load priority queue generator: {MODULE_PATH}"
    )

generator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = generator
spec.loader.exec_module(generator)


class PriorityQueueGeneratorTests(unittest.TestCase):

    def setUp(self):
        self.locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 2,
                "state_rank": 1,
                "master_table_count": 100,
                "location_mapped": True,
            },
            {
                "state_name": "Maharashtra",
                "city_name": "Mumbai",
                "city_rank": 1,
                "state_rank": 2,
                "master_table_count": 200,
                "location_mapped": True,
            },
        ]

        self.keywords = [
            {
                "keyword": "dentist",
                "keyword_key": "dentist",
                "keyword_rank": 1,
                "is_active": True,
            },
            {
                "keyword": "dental clinic",
                "keyword_key": "dental clinic",
                "keyword_rank": 3,
                "is_active": True,
            },
        ]

    def test_generates_location_keyword_combinations(self):
        result = generator.generate_priority_queue(
            self.locations,
            self.keywords,
        )

        self.assertEqual(len(result), 4)

    def test_priority_score_uses_city_rank_times_keyword_rank(self):
        result = generator.generate_priority_queue(
            self.locations,
            self.keywords,
        )

        scores = [
            row["priority_score"]
            for row in result
        ]

        self.assertEqual(
            scores,
            [1, 2, 3, 6],
        )

    def test_lower_priority_score_appears_first(self):
        result = generator.generate_priority_queue(
            self.locations,
            self.keywords,
        )

        self.assertEqual(
            result[0]["city_name"],
            "Mumbai",
        )

        self.assertEqual(
            result[0]["keyword"],
            "dentist",
        )

    def test_inactive_keywords_are_excluded(self):
        keywords = self.keywords + [
            {
                "keyword": "inactive keyword",
                "keyword_key": "inactive keyword",
                "keyword_rank": 1,
                "is_active": False,
            },
        ]

        result = generator.generate_priority_queue(
            self.locations,
            keywords,
        )

        self.assertEqual(len(result), 4)

        self.assertNotIn(
            "inactive keyword",
            {row["keyword"] for row in result},
        )

    def test_unranked_locations_remain_in_queue(self):
        locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Unranked City",
                "city_rank": None,
            },
        ]

        result = generator.generate_priority_queue(
            locations,
            self.keywords,
        )

        self.assertEqual(len(result), 2)

        for row in result:
            self.assertIsNone(row["priority_score"])

    def test_unranked_locations_are_sorted_last(self):
        locations = self.locations + [
            {
                "state_name": "Rajasthan",
                "city_name": "Unknown City",
                "city_rank": None,
            },
        ]

        result = generator.generate_priority_queue(
            locations,
            self.keywords,
        )

        self.assertTrue(
            all(
                row["priority_score"] is None
                for row in result[-2:]
            )
        )

    def test_duplicate_locations_are_aggregated(self):
        locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 2,
                "master_table_count": 1,
                "location_mapped": False,
            },
            {
                "state_name": "GUJARAT",
                "city_name": "SURAT",
                "city_rank": 2,
                "master_table_count": 2,
                "location_mapped": True,
            },
        ]

        result = generator.generate_priority_queue(
            locations,
            self.keywords,
        )

        self.assertEqual(len(result), 2)

        for row in result:
            self.assertEqual(row["master_table_count"], 3)
            self.assertTrue(row["location_mapped"])

    def test_conflicting_duplicate_city_ranks_are_rejected(self):
        locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 2,
            },
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 3,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                locations,
                self.keywords,
            )

    def test_conflicting_duplicate_state_ranks_are_rejected(self):
        locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 2,
                "state_rank": 1,
            },
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": 2,
                "state_rank": 3,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                locations,
                self.keywords,
            )

    def test_duplicate_keywords_with_same_rank_are_deduplicated(self):
        keywords = [
            {
                "keyword": "dentist",
                "keyword_rank": 1,
                "is_active": True,
            },
            {
                "keyword": "DENTIST",
                "keyword_rank": 1,
                "is_active": True,
            },
        ]

        result = generator.generate_priority_queue(
            self.locations[:1],
            keywords,
        )

        self.assertEqual(len(result), 1)

    def test_conflicting_duplicate_keyword_ranks_are_rejected(self):
        keywords = [
            {
                "keyword": "dentist",
                "keyword_rank": 1,
                "is_active": True,
            },
            {
                "keyword": "DENTIST",
                "keyword_rank": 2,
                "is_active": True,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                self.locations,
                keywords,
            )

    def test_keyword_key_must_match_keyword(self):
        keywords = [
            {
                "keyword": "dentist",
                "keyword_key": "medical",
                "keyword_rank": 1,
                "is_active": True,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                self.locations,
                keywords,
            )

    def test_active_keyword_requires_valid_rank(self):
        keywords = [
            {
                "keyword": "dentist",
                "keyword_rank": None,
                "is_active": True,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                self.locations,
                keywords,
            )

    def test_inactive_keyword_does_not_require_rank(self):
        keywords = [
            {
                "keyword": "inactive",
                "is_active": False,
            },
        ]

        result = generator.generate_priority_queue(
            self.locations,
            keywords,
        )

        self.assertEqual(result, [])

    def test_missing_location_state_is_rejected(self):
        locations = [
            {
                "state_name": "",
                "city_name": "Surat",
                "city_rank": 1,
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                locations,
                self.keywords,
            )

    def test_invalid_city_rank_is_rejected(self):
        locations = [
            {
                "state_name": "Gujarat",
                "city_name": "Surat",
                "city_rank": "invalid",
            },
        ]

        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                locations,
                self.keywords,
            )

    def test_queue_size_limit_is_enforced(self):
        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                self.locations,
                self.keywords,
                max_rows=3,
            )

    def test_invalid_queue_size_limit_is_rejected(self):
        with self.assertRaises(
            generator.PriorityQueueGenerationError
        ):
            generator.generate_priority_queue(
                self.locations,
                self.keywords,
                max_rows=0,
            )

    def test_empty_keyword_list_returns_empty_queue(self):
        result = generator.generate_priority_queue(
            self.locations,
            [],
        )

        self.assertEqual(result, [])

    def test_queue_generation_does_not_modify_input_records(self):
        locations = [
            dict(record)
            for record in self.locations
        ]

        keywords = [
            dict(record)
            for record in self.keywords
        ]

        original_locations = [
            dict(record)
            for record in locations
        ]

        original_keywords = [
            dict(record)
            for record in keywords
        ]

        generator.generate_priority_queue(
            locations,
            keywords,
        )

        self.assertEqual(locations, original_locations)
        self.assertEqual(keywords, original_keywords)


if __name__ == "__main__":
    unittest.main()
