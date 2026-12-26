
"""
CPU-only category auto-mapper using TF-IDF and cosine similarity.

Read-only service:
- Uses existing mapped platform categories as labelled examples.
- Suggests the top 3 master categories for pending mappings.
- Evaluates using category-aware holdout evaluation.
- Does not update database records or mapping history.
"""

import random
import re
from collections import defaultdict

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity



def _clean_text(value):
    """Normalize category text for vectorization."""
    if not value:
        return ""

    value = str(value).lower().strip()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()

    return value



def _mapping_text(mapping):
    """Build searchable text using category and subcategory only."""
    parts = [
        getattr(mapping, "platform_category_raw", ""),
        getattr(mapping, "platform_subcategory_raw", ""),
    ]

    return " ".join(
        text for text in (_clean_text(part) for part in parts) if text
    )


def _master_category_details(master_categories):
    """Build lookup for master category IDs and display information."""
    details = {}

    for category in master_categories:
        details[category.id] = {
            "master_category_id": category.id,
            "master_category_name": category.name,
            "master_category_path": getattr(category, "path", None),
        }

    return details


def _build_vectorizer():
    """Create a lightweight CPU-friendly TF-IDF vectorizer."""
    return TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=(2, 5),
        min_df=1,
        sublinear_tf=True,
        dtype=np.float32,
    )


def _fit_training_data(training_rows):
    """Fit TF-IDF on labelled category mappings."""
    valid_rows = [
        row for row in training_rows
        if row.get("text") and row.get("master_category_id") is not None
    ]

    if not valid_rows:
        return None, None, []

    vectorizer = _build_vectorizer()

    matrix = vectorizer.fit_transform(
        [row["text"] for row in valid_rows]
    )

    return vectorizer, matrix, valid_rows


def _rank_categories(
    query_text,
    vectorizer,
    training_matrix,
    training_rows,
    category_details,
    top_k=3,
):
    """Return top category suggestions ranked by cosine similarity."""
    query_text = _clean_text(query_text)

    if not query_text or vectorizer is None or training_matrix is None:
        return []

    query_matrix = vectorizer.transform([query_text])

    similarities = cosine_similarity(
        query_matrix,
        training_matrix,
    ).ravel()

    # Keep the highest similarity for each master category.
    category_scores = {}

    for index, score in enumerate(similarities):
        category_id = training_rows[index]["master_category_id"]

        if (
            category_id not in category_scores
            or score > category_scores[category_id]
        ):
            category_scores[category_id] = float(score)

    ranked = sorted(
        category_scores.items(),
        key=lambda item: item[1],
        reverse=True,
    )[:top_k]

    suggestions = []

    for category_id, score in ranked:
        details = category_details.get(category_id, {})

        suggestions.append({
            "master_category_id": category_id,
            "master_category_name": details.get("master_category_name"),
            "master_category_path": details.get("master_category_path"),
            "confidence_score": round(score, 4),
        })

    return suggestions


def _load_mapped_records():
    """Load active mapped records and active master categories."""
    from model.master_category import MasterCategory
    from model.platform_category_mapping import PlatformCategoryMapping

    mapped_rows = PlatformCategoryMapping.query.filter(
        PlatformCategoryMapping.is_active.is_(True),
        PlatformCategoryMapping.master_category_id.isnot(None),
        PlatformCategoryMapping.mapping_status.in_(
            ["AUTO_MAPPED", "MANUALLY_MAPPED"]
        ),
    ).all()

    master_categories = MasterCategory.query.filter_by(
        is_active=True
    ).all()

    category_details = _master_category_details(master_categories)

    records = [
        {
            "text": _mapping_text(mapping),
            "master_category_id": mapping.master_category_id,
        }
        for mapping in mapped_rows
        if (
            _mapping_text(mapping)
            and mapping.master_category_id in category_details
        )
    ]

    return records, category_details


def get_category_suggestions(top_k=3):
    """
    Generate suggestions for active PENDING platform mappings.

    Database access is read-only.
    """
    from model.platform_category_mapping import PlatformCategoryMapping

    if not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer.")

    mapped_rows, category_details = _load_mapped_records()

    pending_rows = PlatformCategoryMapping.query.filter_by(
        mapping_status="PENDING",
        is_active=True,
    ).all()

    vectorizer, training_matrix, training_rows = _fit_training_data(
        mapped_rows
    )

    results = []

    for mapping in pending_rows:
        suggestions = _rank_categories(
            query_text=_mapping_text(mapping),
            vectorizer=vectorizer,
            training_matrix=training_matrix,
            training_rows=training_rows,
            category_details=category_details,
            top_k=top_k,
        )

        results.append({
            "mapping_id": mapping.id,
            "platform_name": mapping.platform_name,
            "platform_category_raw": mapping.platform_category_raw,
            "platform_subcategory_raw": (
                mapping.platform_subcategory_raw or ""
            ),
            "suggestions": suggestions,
        })

    return {
        "training_examples": len(training_rows),
        "pending_count": len(pending_rows),
        "suggestion_count": sum(
            bool(item["suggestions"]) for item in results
        ),
        "results": results,
    }


def evaluate_category_mapper(random_state=42):
    """
    Evaluate using one held-out record per eligible master category.

    A category is eligible when it has at least two mapped examples.
    One example is held out for testing; the remaining examples are
    retained for training.

    Categories with only one example are reported as excluded.
    No test record is included in its own training examples.
    """
    records, category_details = _load_mapped_records()

    if not records:
        return {
            "training_examples": 0,
            "evaluation_samples": 0,
            "eligible_categories": 0,
            "excluded_single_example_categories": 0,
            "excluded_single_example_records": 0,
            "precision_at_1": 0.0,
            "precision_at_3": 0.0,
            "message": "No valid mapped records available.",
        }

    records_by_category = defaultdict(list)

    for record in records:
        records_by_category[record["master_category_id"]].append(record)

    eligible_groups = {
        category_id: rows
        for category_id, rows in records_by_category.items()
        if len(rows) >= 2
    }

    excluded_groups = {
        category_id: rows
        for category_id, rows in records_by_category.items()
        if len(rows) == 1
    }

    if not eligible_groups:
        return {
            "training_examples": 0,
            "evaluation_samples": 0,
            "eligible_categories": 0,
            "excluded_single_example_categories": len(excluded_groups),
            "excluded_single_example_records": len(excluded_groups),
            "precision_at_1": 0.0,
            "precision_at_3": 0.0,
            "message": "No categories have enough examples for evaluation.",
        }

    # Select one reproducible test example per eligible category.
    rng = random.Random(random_state)

    training_records = []
    test_records = []

    for category_id in sorted(eligible_groups):
        category_records = list(eligible_groups[category_id])
        rng.shuffle(category_records)

        test_records.append(category_records.pop())
        training_records.extend(category_records)

    vectorizer, training_matrix, training_records = _fit_training_data(
        training_records
    )

    if vectorizer is None:
        return {
            "training_examples": 0,
            "evaluation_samples": 0,
            "eligible_categories": len(eligible_groups),
            "excluded_single_example_categories": len(excluded_groups),
            "excluded_single_example_records": len(excluded_groups),
            "precision_at_1": 0.0,
            "precision_at_3": 0.0,
            "message": "No valid training examples.",
        }

    correct_at_1 = 0
    correct_at_3 = 0
    evaluated = 0

    for test_record in test_records:
        actual_id = test_record["master_category_id"]

        suggestions = _rank_categories(
            query_text=test_record["text"],
            vectorizer=vectorizer,
            training_matrix=training_matrix,
            training_rows=training_records,
            category_details=category_details,
            top_k=3,
        )

        if not suggestions:
            continue

        predicted_ids = [
            item["master_category_id"]
            for item in suggestions
        ]

        evaluated += 1

        if predicted_ids[0] == actual_id:
            correct_at_1 += 1

        correct_at_3 += sum(
             1 for predicted_id in predicted_ids[:3]
            if predicted_id == actual_id
            ) / 3
    return {
        "training_examples": len(training_records),
        "evaluation_samples": evaluated,
        "eligible_categories": len(eligible_groups),
        "excluded_single_example_categories": len(excluded_groups),
        "excluded_single_example_records": len(excluded_groups),
        "precision_at_1": round(
            correct_at_1 / evaluated, 4
        ) if evaluated else 0.0,
        "precision_at_3": round(
            correct_at_3 / evaluated, 4
        ) if evaluated else 0.0,
        "message": (
            "Category-aware evaluation completed."
            if evaluated
            else "No eligible held-out samples."
        ),
    }
