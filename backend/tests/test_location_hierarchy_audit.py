
import unittest
import csv
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from services.location_hierarchy_audit import (
    auto_fix_location_mismatches,
    normalize_location_name,
    requires_manual_location_review,
    similarity_score,
    validate_pincode,
    validate_coordinates,
    classify_confidence,
    find_best_location_match,
    find_hierarchy_match,
    build_hierarchy_candidate_index,
)


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def partitions(self, batch_size):
        for i in range(0, len(self.rows), batch_size):
            yield self.rows[i:i + batch_size]

    def all(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows_by_query, updates):
        self.rows_by_query = rows_by_query
        self.updates = updates

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execution_options(self, **kwargs):
        return self

    @staticmethod
    def _paginate(rows, params):
        after_id = params.get("after_id", 0)
        limit = params.get("batch_size", len(rows))
        page = sorted(
            (r for r in rows if r["id"] > after_id),
            key=lambda r: r["id"],
        )
        return FakeResult(page[:limit])

    def execute(self, query, params=None):
        sql = str(query)
        params = params or {}

        if "UPDATE public.location_master" in sql:
            self.updates.append(params)
            return Mock(rowcount=1)

        if "FROM public.locations child" in sql:
            return self._paginate(self.rows_by_query["cha"], params)

        if "location_level = 2" in sql:
            return self._paginate(self.rows_by_query["states"], params)

        if "FROM public.location_master child" in sql:
            return self._paginate(self.rows_by_query["dashboard"], params)

        return FakeResult([])

class FakeEngine:
    def __init__(self, rows_by_query, updates):
        self.rows_by_query = rows_by_query
        self.updates = updates

    def connect(self):
        return FakeConnection(self.rows_by_query, self.updates)

    def begin(self):
        return FakeConnection(self.rows_by_query, self.updates)


class TestLocationHierarchyHelpers(unittest.TestCase):

    def test_auto_fixer_rejects_invalid_confidence(self):
        with self.assertRaises(ValueError):
            auto_fix_location_mismatches(
                dashboard_engine=Mock(),
                cha_engine=Mock(),
                min_confidence=1.5,
            )

    def test_auto_fixer_rejects_invalid_batch_size(self):
        with self.assertRaises(ValueError):
            auto_fix_location_mismatches(
                dashboard_engine=Mock(),
                cha_engine=Mock(),
                batch_size=0,
            )

    def test_auto_fixer_defaults_to_dry_run(self):
        import inspect

        params = inspect.signature(
            auto_fix_location_mismatches
        ).parameters

        self.assertTrue(params["dry_run"].default)

    def test_normalize_location_name(self):
        self.assertEqual(
            normalize_location_name("Pondicherry"),
            "puducherry"
        )

    def test_normalize_spaces_and_punctuation(self):
        self.assertEqual(
            normalize_location_name("New-Delhi"),
            "new delhi"
        )

    def test_similarity_score(self):
        self.assertEqual(similarity_score("Delhi", "Delhi"), 1.0)
        self.assertGreater(
            similarity_score("Puducherry", "Pondicherry"),
            0.0
        )

    def test_empty_similarity(self):
        self.assertEqual(similarity_score(None, "Delhi"), 0.0)

    def test_valid_pincode(self):
        self.assertTrue(validate_pincode("110001"))

    def test_invalid_pincode(self):
        self.assertFalse(validate_pincode("000000"))
        self.assertFalse(validate_pincode("12345"))
        self.assertFalse(validate_pincode("ABCDEF"))
        self.assertFalse(validate_pincode(None))

    def test_valid_coordinates(self):
        self.assertTrue(validate_coordinates(28.6139, 77.2090))

    def test_invalid_coordinates(self):
        self.assertFalse(validate_coordinates(91, 77))
        self.assertFalse(validate_coordinates(28, 181))
        self.assertFalse(validate_coordinates(None, 77))
        self.assertFalse(validate_coordinates("invalid", 77))

    def test_confidence_classification(self):
        self.assertEqual(classify_confidence(0.95), "high")
        self.assertEqual(classify_confidence(0.80), "medium")
        self.assertEqual(classify_confidence(0.50), "low")

    def test_andaman_state_alias(self):
        self.assertEqual(
            normalize_location_name("Andaman & Nicobar"),
            normalize_location_name("Andaman and Nicobar Islands")
        )

    def test_jammu_kashmir_state_alias(self):
        self.assertEqual(
            normalize_location_name("Jammu & Kashmir"),
            normalize_location_name("Jammu and Kashmir")
        )

    def test_odisha_state_alias(self):
        self.assertEqual(
            normalize_location_name("OD"),
            normalize_location_name("Odisha")
        )

    def test_west_bengal_punctuation(self):
        self.assertEqual(
            normalize_location_name("West Bengal,"),
            normalize_location_name("West Bengal")
        )

    def test_fuzzy_match_high_confidence(self):
        result = find_best_location_match(
            "Gurugramm",
            ["Gurugram", "Faridabad", "Panipat"],
            min_confidence=0.90,
        )

        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["match"], "Gurugram")

    def test_fuzzy_match_manual_review(self):
        result = find_best_location_match(
            "Unknown City",
            ["Mumbai", "Delhi", "Chennai"],
            min_confidence=0.90,
        )

        self.assertEqual(result["status"], "manual_review")
        self.assertIsNone(result["match"])

    # Generic-name protection tests

    def test_generic_location_names_require_manual_review(self):
        for name in [
            "New",
            "D",
            "A",
            "Fort",
            "One Town",
            "ITO",
            "JNU",
        ]:
            with self.subTest(name=name):
                self.assertTrue(
                    requires_manual_location_review(name)
                )

    def test_specific_location_names_are_not_generic(self):
        for name in [
            "Gurugram",
            "Pune",
            "Jaipur",
            "Bengaluru",
        ]:
            with self.subTest(name=name):
                self.assertFalse(
                    requires_manual_location_review(name)
                )

    def _get_fake_data(self):
        cha = [{
            "id": 101,
            "level": "city",
            "name": "Gurugram",
            "parent_id": 10,
            "parent_name": "Haryana",
            "parent_latitude": 29.0,
            "parent_longitude": 76.0,
            "grandparent_name": "India",
            "postal_code": "122001",
            "latitude": 28.45,
            "longitude": 77.02,
        }]

        dashboard = [{
            "id": 201,
            "level": 3,
            "name": "Gurugram",
            "parent_id": 999,
            "parent_name": "Wrong State",
            "grandparent_name": "India",
            "postal_code": "122001",
            "latitude": 28.45,
            "longitude": 77.02,
        }]

        states = [{"id": 10, "name": "Haryana"}]

        return {
            "cha": cha,
            "dashboard": dashboard,
            "states": states,
        }

    def test_auto_fixer_dry_run_does_not_update_database(self):
        updates = []
        rows = self._get_fake_data()

        dashboard_engine = FakeEngine(rows, updates)
        cha_engine = FakeEngine(rows, updates)

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_file = (
                Path(temp_dir) / "services" /
                "location_hierarchy_audit.py"
            )
            fake_file.parent.mkdir(parents=True)

            with patch(
                "services.location_hierarchy_audit.__file__",
                str(fake_file),
            ):
                result = auto_fix_location_mismatches(
                    dashboard_engine,
                    cha_engine,
                    dry_run=True,
                )

            self.assertEqual(result["proposed_fixes"], 1)
            self.assertEqual(result["updated"], 0)
            self.assertEqual(updates, [])

            log_file = (
                Path(temp_dir) / "logs" /
                "location_hierarchy_fix_history.csv"
            )

            self.assertTrue(log_file.exists())

            with log_file.open(
                newline="", encoding="utf-8"
            ) as file:
                history = list(csv.DictReader(file))

            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["status"], "dry_run")

    def test_auto_fixer_logs_manual_review_to_csv(self):
        updates = []
        rows = self._get_fake_data()

        rows["dashboard"][0]["name"] = "Unknown City"
        rows["dashboard"][0]["postal_code"] = None
        rows["dashboard"][0]["latitude"] = None
        rows["dashboard"][0]["longitude"] = None

        dashboard_engine = FakeEngine(rows, updates)
        cha_engine = FakeEngine(rows, updates)

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_file = (
                Path(temp_dir) / "services" /
                "location_hierarchy_audit.py"
            )
            fake_file.parent.mkdir(parents=True)

            with patch(
                "services.location_hierarchy_audit.__file__",
                str(fake_file),
            ):
                result = auto_fix_location_mismatches(
                    dashboard_engine,
                    cha_engine,
                    dry_run=True,
                )

            review_file = (
                Path(temp_dir) / "logs" /
                "location_hierarchy_manual_review.csv"
            )

            self.assertEqual(result["manual_review"], 1)
            self.assertTrue(review_file.exists())

            with review_file.open(
                newline="", encoding="utf-8"
            ) as file:
                history = list(csv.DictReader(file))

            self.assertEqual(len(history), 1)
            self.assertEqual(
                history[0]["reason"],
                "No matching CHA reference found",
            )

    def test_auto_fixer_applies_update_and_logs_history(self):
        updates = []
        rows = self._get_fake_data()

        dashboard_engine = FakeEngine(rows, updates)
        cha_engine = FakeEngine(rows, updates)

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_file = (
                Path(temp_dir) / "services" /
                "location_hierarchy_audit.py"
            )
            fake_file.parent.mkdir(parents=True)

            with patch(
                "services.location_hierarchy_audit.__file__",
                str(fake_file),
            ):
                result = auto_fix_location_mismatches(
                    dashboard_engine,
                    cha_engine,
                    dry_run=False,
                )

            self.assertEqual(result["proposed_fixes"], 1)
            self.assertEqual(result["updated"], 1)
            self.assertEqual(len(updates), 1)
            self.assertEqual(updates[0]["new_parent_id"], 10)

            log_file = (
                Path(temp_dir) / "logs" /
                "location_hierarchy_fix_history.csv"
            )

            self.assertTrue(log_file.exists())

            with log_file.open(
                newline="", encoding="utf-8"
            ) as file:
                history = list(csv.DictReader(file))

            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["status"], "applied")

    def test_hierarchy_match_respects_parent(self):
        candidates = [
            {
                "level": "city",
                "name": "Gurugram",
                "parent_name": "Haryana",
                "grandparent_name": "India",
            },
            {
                "level": "city",
                "name": "Gurugram",
                "parent_name": "Other State",
                "grandparent_name": "India",
            },
        ]

        index = build_hierarchy_candidate_index(candidates)

        result = find_hierarchy_match(
            {
                "level": 3,
                "name": "Gurugramm",
                "parent_name": "Haryana",
                "grandparent_name": "India",
            },
            index,
        )

        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["match"], "Gurugram")

    def test_auto_fixer_resumes_after_dashboard_id(self):
        updates = []
        rows = self._get_fake_data()

        dashboard_engine = FakeEngine(rows, updates)
        cha_engine = FakeEngine(rows, updates)

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_file = (
                Path(temp_dir) / "services" /
                "location_hierarchy_audit.py"
            )
            fake_file.parent.mkdir(parents=True)

            with patch(
                "services.location_hierarchy_audit.__file__",
                str(fake_file),
            ):
                result = auto_fix_location_mismatches(
                    dashboard_engine,
                    cha_engine,
                    dry_run=True,
                    after_id=201,
                    batch_size=1,
                )

        self.assertEqual(result["after_id"], 201)
        self.assertEqual(result["dashboard_records_checked"], 0)
        self.assertEqual(result["next_after_id"], 201)
        self.assertEqual(updates, [])

    def test_auto_fixer_processes_multiple_dashboard_batches(self):
        updates = []
        rows = self._get_fake_data()

        rows["dashboard"].append({
            "id": 202,
            "level": 3,
            "name": "",
            "parent_id": 999,
            "parent_name": "Wrong State",
            "grandparent_name": "India",
            "postal_code": None,
            "latitude": None,
            "longitude": None,
        })

        dashboard_engine = FakeEngine(rows, updates)
        cha_engine = FakeEngine(rows, updates)

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_file = (
                Path(temp_dir) / "services" /
                "location_hierarchy_audit.py"
            )
            fake_file.parent.mkdir(parents=True)

            with patch(
                "services.location_hierarchy_audit.__file__",
                str(fake_file),
            ):
                result = auto_fix_location_mismatches(
                    dashboard_engine,
                    cha_engine,
                    dry_run=True,
                    batch_size=1,
                )

        self.assertEqual(result["dashboard_records_checked"], 2)
        self.assertEqual(result["proposed_fixes"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(updates, [])


if __name__ == "__main__":
    unittest.main()
