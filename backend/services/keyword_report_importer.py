
"""Database-independent keyword report importer and scorer.

Required input columns:
    keyword
    search_volume

Output:
    keyword
    keyword_key
    search_volume
    keyword_rank
    is_active

Scoring:
    Rank 1 = highest priority.
    By default, higher search volume receives a better rank.
    Equal search volumes always receive equal ranks.
"""

from pathlib import Path
import csv
import math

from openpyxl import load_workbook


class KeywordReportImportError(ValueError):
    """Raised when a keyword report cannot be parsed or validated."""


def _normalise_keyword(value):
    if value is None:
        return ""

    return " ".join(str(value).strip().split())


def _parse_search_volume(value, row_number):
    try:
        volume = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        raise KeywordReportImportError(
            f"Invalid search_volume at row {row_number}: {value!r}"
        ) from None

    if not math.isfinite(volume) or volume < 0:
        raise KeywordReportImportError(
            f"search_volume must be a finite, non-negative "
            f"number at row {row_number}"
        )

    return volume


def _read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        if not reader.fieldnames:
            raise KeywordReportImportError(
                "CSV file is empty or has no header."
            )

        return reader.fieldnames, list(reader)


def _read_xlsx(path):
    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True
    )

    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)

        headers = next(rows, None)

        if not headers:
            raise KeywordReportImportError(
                "XLSX file is empty or has no header."
            )

        headers = [
            str(value).strip() if value is not None else ""
            for value in headers
        ]

        records = [
            dict(zip(headers, row))
            for row in rows
            if any(value is not None for value in row)
        ]

        return headers, records

    finally:
        workbook.close()


def calculate_keyword_ranks(records, higher_is_better=True):
    """Assign tie-safe integer ranks from 1 to 5.

    Higher search volume gets rank 1 by default.
    Set higher_is_better=False to reverse the ranking.

    Equal values always receive the same rank.
    A single distinct value receives neutral rank 3.
    """

    if not records:
        return []

    if not isinstance(higher_is_better, bool):
        raise TypeError("higher_is_better must be a boolean.")

    volumes = [
        float(record["search_volume"])
        for record in records
    ]

    if any(
        not math.isfinite(volume) or volume < 0
        for volume in volumes
    ):
        raise KeywordReportImportError(
            "Search volumes must be finite, non-negative numbers."
        )

    ordered_values = sorted(
        set(volumes),
        reverse=higher_is_better
    )

    if len(ordered_values) == 1:
        value_to_rank = {
            ordered_values[0]: 3
        }

    else:
        positions = {
            value: []
            for value in ordered_values
        }

        ordered_records = sorted(
            volumes,
            reverse=higher_is_better
        )

        for position, value in enumerate(ordered_records):
            positions[value].append(position)

        total = len(volumes)
        value_to_rank = {}

        for value, indexes in positions.items():

            # Midrank ensures tied values stay together.
            midpoint = (
                indexes[0] + indexes[-1]
            ) / 2

            percentile = midpoint / (total - 1)

            # Convert percentile into one of five integer bands.
            rank = 1 + math.floor(
                percentile * 4 + 0.5
            )

            value_to_rank[value] = max(
                1,
                min(5, rank)
            )

    result = []

    for record in records:
        scored_record = dict(record)

        scored_record["keyword_rank"] = (
            value_to_rank[
                float(record["search_volume"])
            ]
        )

        result.append(scored_record)

    return result


def import_keyword_report(
    path,
    higher_is_better=True
):
    """Read, validate, deduplicate, and score CSV/XLSX reports."""

    path = Path(path)

    if not path.is_file():
        raise KeywordReportImportError(
            f"File not found: {path}"
        )

    suffix = path.suffix.lower()

    if suffix == ".csv":
        headers, rows = _read_csv(path)

    elif suffix == ".xlsx":
        headers, rows = _read_xlsx(path)

    else:
        raise KeywordReportImportError(
            "Unsupported file format. Use CSV or XLSX."
        )

    header_map = {
        str(header).strip().lower(): header
        for header in headers
        if header is not None
    }

    if (
        "keyword" not in header_map
        or "search_volume" not in header_map
    ):
        raise KeywordReportImportError(
            "Required columns are: keyword, search_volume."
        )

    keyword_column = header_map["keyword"]
    volume_column = header_map["search_volume"]

    unique_records = {}

    for row_number, row in enumerate(rows, start=2):

        keyword = _normalise_keyword(
            row.get(keyword_column)
        )

        if not keyword:
            raise KeywordReportImportError(
                f"Missing keyword at row {row_number}."
            )

        volume = _parse_search_volume(
            row.get(volume_column),
            row_number
        )

        keyword_key = keyword.casefold()

        if keyword_key in unique_records:
            raise KeywordReportImportError(
                f"Duplicate keyword at row {row_number}: "
                f"{keyword!r}"
            )

        unique_records[keyword_key] = {
            "keyword": keyword,
            "keyword_key": keyword_key,
            "search_volume": volume,
            "keyword_rank": None,
            "is_active": True
        }

    return calculate_keyword_ranks(
        list(unique_records.values()),
        higher_is_better=higher_is_better
    )
