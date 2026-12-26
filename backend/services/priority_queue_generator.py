
"""Database-independent generator for location × keyword scraping priorities.

Priority contract:
    - City rank 1 is the highest priority.
    - Keyword rank 1 is the highest priority.
    - Lower priority scores are processed first.
    - priority_score = city_rank * keyword_rank.
    - Unranked locations remain in the queue with a NULL score and
      are sorted after ranked locations.

This module does not read from or write to a database.
"""

from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Mapping, Optional
import unicodedata


DEFAULT_MAX_QUEUE_ROWS = 1_000_000


class PriorityQueueGenerationError(ValueError):
    """Raised when priority queue input is invalid or unsafe."""


def normalize_key(value: Any) -> str:
    """Normalize text keys consistently for locations and keywords."""
    if value is None:
        return ""

    text = unicodedata.normalize(
        "NFKC",
        str(value),
    )

    return " ".join(text.strip().split()).casefold()


def _optional_positive_int(
    value: Any,
    field_name: str,
) -> Optional[int]:
    """Parse a positive integer, allowing blank values as None."""
    if value is None or str(value).strip().casefold() in {
        "",
        "null",
        "none",
        "nan",
    }:
        return None

    if isinstance(value, bool):
        raise PriorityQueueGenerationError(
            f"{field_name} must be a positive integer."
        )

    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise PriorityQueueGenerationError(
            f"Invalid {field_name}: {value!r}"
        ) from None

    if parsed <= 0:
        raise PriorityQueueGenerationError(
            f"{field_name} must be greater than zero."
        )

    return parsed


def _required_non_negative_int(
    value: Any,
    field_name: str,
) -> int:
    """Parse a non-negative integer."""
    if isinstance(value, bool):
        raise PriorityQueueGenerationError(
            f"{field_name} must be a non-negative integer."
        )

    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise PriorityQueueGenerationError(
            f"Invalid {field_name}: {value!r}"
        ) from None

    if parsed < 0:
        raise PriorityQueueGenerationError(
            f"{field_name} cannot be negative."
        )

    return parsed


def _parse_boolean(
    value: Any,
    field_name: str,
    default: bool,
) -> bool:
    """Parse common boolean representations without guessing."""
    if value is None:
        return default

    if isinstance(value, bool):
        return value

    if isinstance(value, int) and value in (0, 1):
        return bool(value)

    if isinstance(value, str):
        token = value.strip().casefold()

        if token in {"true", "1", "yes", "active"}:
            return True

        if token in {"false", "0", "no", "inactive"}:
            return False

    raise PriorityQueueGenerationError(
        f"Invalid {field_name}: {value!r}"
    )


def calculate_priority_score(
    city_rank: Optional[int],
    keyword_rank: int,
) -> Optional[int]:
    """Calculate the existing city-rank × keyword-rank score.

    An unranked city receives None so it can remain in the queue
    without being assigned an invented priority.
    """
    if city_rank is None:
        return None

    if city_rank <= 0 or keyword_rank <= 0:
        raise PriorityQueueGenerationError(
            "City rank and keyword rank must be positive integers."
        )

    return city_rank * keyword_rank


def _merge_optional_rank(
    existing: Optional[int],
    incoming: Optional[int],
    field_name: str,
    location_key: str,
) -> Optional[int]:
    """Merge duplicate location ranks without hiding conflicts."""
    if existing is None:
        return incoming

    if incoming is None:
        return existing

    if existing != incoming:
        raise PriorityQueueGenerationError(
            f"Conflicting {field_name} values for location "
            f"{location_key!r}: {existing} and {incoming}."
        )

    return existing


def _prepare_locations(
    location_records: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Normalize and aggregate records by state and city."""
    locations = OrderedDict()

    for index, record in enumerate(location_records, start=1):
        if not isinstance(record, Mapping):
            raise PriorityQueueGenerationError(
                f"Location row {index} must be a mapping."
            )

        state_name = str(
            record.get("state_name") or record.get("state") or ""
        ).strip()

        city_name = str(
            record.get("city_name") or record.get("city") or ""
        ).strip()

        state_key = normalize_key(state_name)
        city_key = normalize_key(city_name)

        if not state_key or not city_key:
            raise PriorityQueueGenerationError(
                f"Location row {index} has a missing state or city."
            )

        location_key = (state_key, city_key)

        state_rank = _optional_positive_int(
            record.get("state_rank"),
            "state_rank",
        )

        city_rank = _optional_positive_int(
            record.get("city_rank"),
            "city_rank",
        )

        master_table_count = _required_non_negative_int(
            record.get("master_table_count", 1),
            "master_table_count",
        )

        location_mapped = _parse_boolean(
            record.get("location_mapped"),
            "location_mapped",
            default=False,
        )

        if location_key not in locations:
            locations[location_key] = {
                "state_name": state_name,
                "state_key": state_key,
                "city_name": city_name,
                "city_key": city_key,
                "state_rank": state_rank,
                "city_rank": city_rank,
                "master_table_count": master_table_count,
                "location_mapped": location_mapped,
            }

            continue

        existing = locations[location_key]

        existing["state_rank"] = _merge_optional_rank(
            existing["state_rank"],
            state_rank,
            "state_rank",
            f"{state_name}/{city_name}",
        )

        existing["city_rank"] = _merge_optional_rank(
            existing["city_rank"],
            city_rank,
            "city_rank",
            f"{state_name}/{city_name}",
        )

        existing["master_table_count"] += master_table_count

        existing["location_mapped"] = (
            existing["location_mapped"] or location_mapped
        )

    return sorted(
        locations.values(),
        key=lambda row: (
            row["state_key"],
            row["city_key"],
        ),
    )


def _prepare_keywords(
    keyword_records: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Keep active, valid and unique keyword records."""
    keywords = {}

    for index, record in enumerate(keyword_records, start=1):
        if not isinstance(record, Mapping):
            raise PriorityQueueGenerationError(
                f"Keyword row {index} must be a mapping."
            )

        is_active = _parse_boolean(
            record.get("is_active"),
            "is_active",
            default=True,
        )

        if not is_active:
            continue

        keyword = str(
            record.get("keyword") or ""
        ).strip()

        keyword_key = normalize_key(
            record.get("keyword_key") or keyword
        )

        if not keyword or not keyword_key:
            raise PriorityQueueGenerationError(
                f"Active keyword row {index} has a missing keyword."
            )

        if keyword_key != normalize_key(keyword):
            raise PriorityQueueGenerationError(
                f"Keyword key does not match keyword at row {index}: "
                f"{keyword!r}"
            )

        keyword_rank = _optional_positive_int(
            record.get("keyword_rank"),
            "keyword_rank",
        )

        if keyword_rank is None:
            raise PriorityQueueGenerationError(
                f"Active keyword {keyword!r} has no valid keyword_rank."
            )

        if keyword_key in keywords:
            existing = keywords[keyword_key]

            if existing["keyword_rank"] != keyword_rank:
                raise PriorityQueueGenerationError(
                    f"Conflicting keyword ranks for {keyword!r}."
                )

            continue

        keywords[keyword_key] = {
            "keyword": keyword,
            "keyword_key": keyword_key,
            "keyword_rank": keyword_rank,
        }

    return sorted(
        keywords.values(),
        key=lambda row: row["keyword_key"],
    )


def generate_priority_queue(
    location_records: Iterable[Mapping[str, Any]],
    keyword_records: Iterable[Mapping[str, Any]],
    max_rows: int = DEFAULT_MAX_QUEUE_ROWS,
) -> List[Dict[str, Any]]:
    """Generate deterministic location × active-keyword queue rows.

    Inputs:
        location_records:
            Dictionaries containing state_name, city_name and optional
            state_rank, city_rank, master_table_count, location_mapped.

        keyword_records:
            Dictionaries containing keyword, keyword_rank and optional
            keyword_key and is_active.

    Output:
        A list of queue dictionaries compatible with the intended
        ScrapingPriorityQueue data structure.

    Safety:
        Generation is rejected when the location × keyword count exceeds
        max_rows. This function does not perform database operations.
    """
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or max_rows <= 0
    ):
        raise PriorityQueueGenerationError(
            "max_rows must be a positive integer."
        )

    locations = _prepare_locations(location_records)
    keywords = _prepare_keywords(keyword_records)

    estimated_rows = len(locations) * len(keywords)

    if estimated_rows > max_rows:
        raise PriorityQueueGenerationError(
            f"Priority queue would contain {estimated_rows:,} rows; "
            f"the safety limit is {max_rows:,}."
        )

    queue_rows = []

    for location in locations:
        for keyword in keywords:
            priority_score = calculate_priority_score(
                location["city_rank"],
                keyword["keyword_rank"],
            )

            queue_rows.append({
                "state_name": location["state_name"],
                "state_key": location["state_key"],
                "city_name": location["city_name"],
                "city_key": location["city_key"],
                "keyword": keyword["keyword"],
                "keyword_key": keyword["keyword_key"],
                "state_rank": location["state_rank"],
                "city_rank": location["city_rank"],
                "keyword_rank": keyword["keyword_rank"],
                "priority_score": priority_score,
                "master_table_count": location["master_table_count"],
                "location_mapped": location["location_mapped"],
            })

    # Ranked locations appear first; NULL scores remain at the bottom.
    queue_rows.sort(
        key=lambda row: (
            row["priority_score"] is None,
            (
                row["priority_score"]
                if row["priority_score"] is not None
                else 0
            ),
            row["state_key"],
            row["city_key"],
            row["keyword_key"],
        )
    )

    return queue_rows
