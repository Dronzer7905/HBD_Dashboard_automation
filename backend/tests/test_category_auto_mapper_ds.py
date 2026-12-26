
import unittest

from services.category_auto_mapper_ds import (
    _clean_text,
    _fit_training_data,
    _rank_categories,
)


class TestCategoryAutoMapperDS(unittest.TestCase):

    def setUp(self):
        self.training_rows = [
            {
                "text": "mobile phone smartphones electronics",
                "master_category_id": 1,
            },
            {
                "text": "smartphone mobile accessories electronics",
                "master_category_id": 1,
            },
            {
                "text": "face cream skin care beauty",
                "master_category_id": 2,
            },
            {
                "text": "moisturizer lotion skin care beauty",
                "master_category_id": 2,
            },
            {
                "text": "rice wheat flour grocery food",
                "master_category_id": 3,
            },
            {
                "text": "pulses grains grocery food",
                "master_category_id": 3,
            },
        ]

        self.category_details = {
            1: {
                "master_category_id": 1,
                "master_category_name": "Electronics",
                "master_category_path": "Electronics",
            },
            2: {
                "master_category_id": 2,
                "master_category_name": "Beauty",
                "master_category_path": "Beauty",
            },
            3: {
                "master_category_id": 3,
                "master_category_name": "Groceries",
                "master_category_path": "Groceries",
            },
        }

        (
            self.vectorizer,
            self.training_matrix,
            self.valid_rows,
        ) = _fit_training_data(self.training_rows)

    def test_clean_text_normalizes_input(self):
        result = _clean_text("  Skin-Care & BEAUTY!  ")
        self.assertEqual(result, "skin care beauty")

    def test_clean_text_handles_empty_input(self):
        self.assertEqual(_clean_text(""), "")
        self.assertEqual(_clean_text(None), "")

    def test_training_data_fits_successfully(self):
        self.assertIsNotNone(self.vectorizer)
        self.assertIsNotNone(self.training_matrix)
        self.assertEqual(len(self.valid_rows), 6)

    def test_empty_training_data_returns_empty_result(self):
        vectorizer, matrix, rows = _fit_training_data([])

        self.assertIsNone(vectorizer)
        self.assertIsNone(matrix)
        self.assertEqual(rows, [])

    def test_rank_categories_returns_top_three(self):
        suggestions = _rank_categories(
            query_text="mobile smartphone electronics",
            vectorizer=self.vectorizer,
            training_matrix=self.training_matrix,
            training_rows=self.valid_rows,
            category_details=self.category_details,
            top_k=3,
        )

        self.assertEqual(len(suggestions), 3)

        returned_ids = [
            item["master_category_id"] for item in suggestions
        ]

        self.assertEqual(len(returned_ids), len(set(returned_ids)))

    def test_matching_category_ranks_first(self):
        suggestions = _rank_categories(
            query_text="mobile phone smartphone electronics",
            vectorizer=self.vectorizer,
            training_matrix=self.training_matrix,
            training_rows=self.valid_rows,
            category_details=self.category_details,
            top_k=3,
        )

        self.assertTrue(suggestions)
        self.assertEqual(
            suggestions[0]["master_category_id"],
            1,
        )

    def test_suggestions_have_confidence_scores(self):
        suggestions = _rank_categories(
            query_text="face cream skin care",
            vectorizer=self.vectorizer,
            training_matrix=self.training_matrix,
            training_rows=self.valid_rows,
            category_details=self.category_details,
            top_k=3,
        )

        self.assertTrue(suggestions)

        for suggestion in suggestions:
            self.assertIn("confidence_score", suggestion)
            self.assertGreaterEqual(
                suggestion["confidence_score"], 0
            )
            self.assertLessEqual(
                suggestion["confidence_score"], 1
            )

    def test_empty_query_returns_no_suggestions(self):
        suggestions = _rank_categories(
            query_text="",
            vectorizer=self.vectorizer,
            training_matrix=self.training_matrix,
            training_rows=self.valid_rows,
            category_details=self.category_details,
            top_k=3,
        )

        self.assertEqual(suggestions, [])

    def test_missing_vectorizer_returns_no_suggestions(self):
        suggestions = _rank_categories(
            query_text="mobile phone",
            vectorizer=None,
            training_matrix=None,
            training_rows=[],
            category_details=self.category_details,
            top_k=3,
        )

        self.assertEqual(suggestions, [])


if __name__ == "__main__":
    unittest.main()
