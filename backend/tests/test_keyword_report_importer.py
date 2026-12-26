
import csv
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from backend.services.keyword_report_importer import (
    KeywordReportImportError,
    calculate_keyword_ranks,
    import_keyword_report,
)


class KeywordReportImporterTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

    def write_csv(self, name, headers, rows):
        path = self.root / name

        with path.open(
            "w",
            newline="",
            encoding="utf-8"
        ) as file:
            writer = csv.writer(file)
            writer.writerow(headers)
            writer.writerows(rows)

        return path

    def test_csv_import(self):
        path = self.write_csv(
            "keywords.csv",
            ["keyword", "search_volume"],
            [
                ["alpha", 100],
                ["beta", 200],
                ["gamma", 300],
                ["delta", 400],
                ["epsilon", 500],
            ],
        )

        result = import_keyword_report(path)

        self.assertEqual(len(result), 5)
        self.assertTrue(
            all(1 <= row["keyword_rank"] <= 5 for row in result)
        )

    def test_equal_volumes_receive_same_rank(self):
        records = [
            {"keyword": "a", "search_volume": 100},
            {"keyword": "b", "search_volume": 100},
            {"keyword": "c", "search_volume": 200},
            {"keyword": "d", "search_volume": 300},
            {"keyword": "e", "search_volume": 400},
        ]

        result = calculate_keyword_ranks(records)

        ranks = {
            row["keyword"]: row["keyword_rank"]
            for row in result
        }

        self.assertEqual(ranks["a"], ranks["b"])

    def test_two_distinct_values_use_end_bands(self):
        records = [
            {"keyword": "low", "search_volume": 10},
            {"keyword": "high", "search_volume": 100},
        ]

        result = calculate_keyword_ranks(records)

        self.assertEqual(result[0]["keyword_rank"], 5)
        self.assertEqual(result[1]["keyword_rank"], 1)

    def test_single_distinct_value_is_neutral(self):
        records = [
            {"keyword": "a", "search_volume": 10},
            {"keyword": "b", "search_volume": 10},
        ]

        result = calculate_keyword_ranks(records)

        self.assertEqual(
            {row["keyword_rank"] for row in result},
            {3}
        )

    def test_lower_is_better_is_configurable(self):
        records = [
            {"keyword": "small", "search_volume": 10},
            {"keyword": "large", "search_volume": 100},
        ]

        result = calculate_keyword_ranks(
            records,
            higher_is_better=False
        )

        self.assertEqual(result[0]["keyword_rank"], 1)
        self.assertEqual(result[1]["keyword_rank"], 5)

    def test_xlsx_import(self):
        path = self.root / "keywords.xlsx"

        workbook = Workbook()
        sheet = workbook.active

        sheet.append(["keyword", "search_volume"])
        sheet.append(["alpha", 100])
        sheet.append(["beta", 200])

        workbook.save(path)

        result = import_keyword_report(path)

        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["keyword_rank"], 5)
        self.assertEqual(result[1]["keyword_rank"], 1)

    def test_missing_required_column(self):
        path = self.write_csv(
            "bad.csv",
            ["keyword"],
            [["alpha"]]
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)

    def test_duplicate_keyword_rejected(self):
        path = self.write_csv(
            "duplicate.csv",
            ["keyword", "search_volume"],
            [
                ["Dentist", 100],
                [" dentist ", 200],
            ]
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)

    def test_negative_volume_rejected(self):
        path = self.write_csv(
            "negative.csv",
            ["keyword", "search_volume"],
            [["alpha", -1]]
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)

    def test_missing_keyword_rejected(self):
        path = self.write_csv(
            "missing.csv",
            ["keyword", "search_volume"],
            [["", 100]]
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)

    def test_unsupported_extension_rejected(self):
        path = self.root / "keywords.txt"

        path.write_text(
            "keyword,search_volume\nalpha,100\n",
            encoding="utf-8"
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)

    def test_non_finite_volume_rejected(self):
        path = self.write_csv(
            "nan.csv",
            ["keyword", "search_volume"],
            [["alpha", "NaN"]]
        )

        with self.assertRaises(KeywordReportImportError):
            import_keyword_report(path)


if __name__ == "__main__":
    unittest.main()
