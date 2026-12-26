import re
import csv
import logging
from pathlib import Path
from datetime import datetime, timezone
from difflib import SequenceMatcher
from math import radians, sin, cos, sqrt, atan2

from sqlalchemy import text


STATE_ALIASES = {
    "andaman nicobar": "andaman and nicobar islands",
    "andaman and nicobar": "andaman and nicobar islands",
    "jammu kashmir": "jammu and kashmir",
    "od": "odisha",
    "orissa": "odisha",
    "pondicherry": "puducherry",
    "uttaranchal": "uttarakhand",
    "nct of delhi": "delhi",
    # Same city, two spellings (Dashboard has both as separate cities).
    "gurgaon": "gurugram",
}

# Fuzzy matches can no longer be auto-fixed (no coordinates/PIN to verify
# them), so the slow fuzzy search is skipped. Set True to re-enable it.
ENABLE_FUZZY_MATCHING = False

GENERIC_LOCATION_NAMES = {
    "new",
    "fort",
    "one town",
}


def normalize_location_name(value):
    if value is None:
        return ""

    name = str(value).lower()
    name = re.sub(r"[\r\n]+", " ", name)
    name = name.strip().strip("()").strip()

    name = re.sub(r"""[\[\]'".,()\-_/&]+""", " ", name)
    name = re.sub(r"\s+", " ", name).strip()

    return STATE_ALIASES.get(name, name)


def requires_manual_location_review(name):
    normalized = normalize_location_name(name)

    if not normalized:
        return True

    return (
        len(normalized) <= 3
        or normalized in GENERIC_LOCATION_NAMES
    )


def similarity_score(first, second):
    first = normalize_location_name(first)
    second = normalize_location_name(second)

    if not first or not second:
        return 0.0

    return SequenceMatcher(None, first, second).ratio()


def build_name_ngram_index(names, n=2):
    """Build a character-bigram inverted index."""
    index = {}

    for name in set(names):
        if len(name) < n:
            index.setdefault(name, set()).add(name)
            continue

        grams = {
            name[i:i + n]
            for i in range(len(name) - n + 1)
        }

        for gram in grams:
            index.setdefault(gram, set()).add(name)

    return index


def get_ngram_candidates(name, index, n=2):
    """Return only names sharing character n-grams."""
    if len(name) < n:
        return set(index.get(name, set()))

    candidates = set()

    for i in range(len(name) - n + 1):
        candidates.update(index.get(name[i:i + n], set()))

    return candidates


def find_best_location_match(name, candidates, min_confidence=0.90):
    if not name or not candidates:
        return None

    normalized_name = normalize_location_name(name)
    best_match = None
    best_score = 0.0

    for candidate in candidates:
        score = similarity_score(normalized_name, candidate)

        if score > best_score:
            best_score = score
            best_match = candidate

    if best_score >= min_confidence:
        return {
            "match": best_match,
            "confidence": round(best_score, 4),
            "status": "matched",
        }

    return {
        "match": None,
        "confidence": round(best_score, 4),
        "status": "manual_review",
    }


def find_hierarchy_match(row, candidate_index, min_confidence=0.90):
    level_map = {
        2: "state",
        3: "city",
        4: "area",
        "2": "state",
        "3": "city",
        "4": "area",
    }

    level = level_map.get(row.get("level"), row.get("level"))

    key = (
        level,
        normalize_location_name(row.get("parent_name")),
        normalize_location_name(row.get("grandparent_name")),
    )

    return find_best_location_match(
        row.get("name"),
        candidate_index.get(key, []),
        min_confidence,
    )


def build_hierarchy_candidate_index(rows):
    level_map = {
        2: "state",
        3: "city",
        4: "area",
        "2": "state",
        "3": "city",
        "4": "area",
    }

    index = {}

    for row in rows:
        level = level_map.get(row.get("level"), row.get("level"))

        key = (
            level,
            normalize_location_name(row.get("parent_name")),
            normalize_location_name(row.get("grandparent_name")),
        )

        if row.get("name"):
            index.setdefault(key, []).append(row["name"])

    return index


def validate_pincode(value):
    if value is None:
        return False

    return bool(re.fullmatch(r"[1-9][0-9]{5}", str(value).strip()))


def validate_coordinates(latitude, longitude):
    if latitude is None or longitude is None:
        return False

    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        return False

    return -90 <= latitude <= 90 and -180 <= longitude <= 180


def classify_confidence(score):
    if score >= 0.90:
        return "high"
    if score >= 0.75:
        return "medium"
    return "low"


def audit_dashboard_hierarchy(engine):
    queries = {
        "total_records": """
            SELECT COUNT(*) FROM public.location_master
        """,
        "orphan_records": """
            SELECT COUNT(*)
            FROM public.location_master child
            LEFT JOIN public.location_master parent
                ON parent.id = child.parent_id
            WHERE child.location_level > 1
              AND parent.id IS NULL
        """,
        "invalid_city_parent": """
            SELECT COUNT(*)
            FROM public.location_master city
            JOIN public.location_master parent
                ON parent.id = city.parent_id
            WHERE city.location_level = 3
              AND parent.location_level != 2
        """,
        "invalid_area_parent": """
            SELECT COUNT(*)
            FROM public.location_master area
            JOIN public.location_master parent
                ON parent.id = area.parent_id
            WHERE area.location_level = 4
              AND parent.location_level != 3
        """,
    }

    with engine.connect() as conn:
        return {
            key: conn.execute(text(query)).scalar_one()
            for key, query in queries.items()
        }


def audit_cha_hierarchy(engine):
    queries = {
        "total_records": """
            SELECT COUNT(*) FROM public.locations
        """,
        "orphan_records": """
            SELECT COUNT(*)
            FROM public.locations child
            LEFT JOIN public.locations parent
                ON parent.id = child.parent_id
            WHERE child.location_type != 'country'
              AND parent.id IS NULL
        """,
        "invalid_city_parent": """
            SELECT COUNT(*)
            FROM public.locations city
            JOIN public.locations parent
                ON parent.id = city.parent_id
            WHERE city.location_type = 'city'
              AND parent.location_type != 'state'
        """,
        "invalid_area_parent": """
            SELECT COUNT(*)
            FROM public.locations area
            JOIN public.locations parent
                ON parent.id = area.parent_id
            WHERE area.location_type = 'area'
              AND parent.location_type != 'city'
        """,
    }

    with engine.connect() as conn:
        return {
            key: conn.execute(text(query)).scalar_one()
            for key, query in queries.items()
        }


def audit_location_hierarchies(dashboard_engine, cha_engine):
    return {
        "dashboard": audit_dashboard_hierarchy(dashboard_engine),
        "cha": audit_cha_hierarchy(cha_engine),
    }


def _fetch_location_batch(conn, source, last_id, batch_size):
    if source == "dashboard":
        query = text("""
            SELECT
                child.id,
                child.location_level AS level,
                child.name,
                parent.name AS parent_name,
                grandparent.name AS grandparent_name,
                child.postal_code,
                child.latitude,
                child.longitude
            FROM public.location_master child
            LEFT JOIN public.location_master parent
                ON parent.id = child.parent_id
            LEFT JOIN public.location_master grandparent
                ON grandparent.id = parent.parent_id
            WHERE child.location_level BETWEEN 2 AND 4
              AND child.id > :last_id
            ORDER BY child.id
            LIMIT :batch_size
        """)

    elif source == "cha":
        query = text("""
            SELECT
                child.id,
                child.location_type AS level,
                child.name,
                parent.name AS parent_name,
                grandparent.name AS grandparent_name,
                child.postal_code,
                child.latitude,
                child.longitude
            FROM public.locations child
            LEFT JOIN public.locations parent
                ON parent.id = child.parent_id
            LEFT JOIN public.locations grandparent
                ON grandparent.id = parent.parent_id
            WHERE child.location_type IN ('state', 'city', 'area')
              AND child.id > :last_id
            ORDER BY child.id
            LIMIT :batch_size
        """)

    else:
        raise ValueError("source must be dashboard or cha")

    return conn.execute(
        query,
        {
            "last_id": last_id,
            "batch_size": batch_size,
        },
    ).mappings().all()


def _location_match_key(row, source):
    level = row["level"]

    if source == "dashboard":
        level = {
            2: "state",
            3: "city",
            4: "area",
        }.get(level)

    if level not in ("state", "city", "area"):
        return None

    return (
        level,
        normalize_location_name(row["name"]),
        normalize_location_name(row["parent_name"]),
        normalize_location_name(row["grandparent_name"]),
    )


def audit_cross_database_locations(
    dashboard_engine,
    cha_engine,
    batch_size=10000,
    dashboard_after_id=0,
):
    """
    Compare Dashboard and CHA hierarchy records using
    short-lived, ID-paginated database connections.
    """

    if not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")

    if not isinstance(dashboard_after_id, int) or dashboard_after_id < 0:
        raise ValueError("dashboard_after_id must be non-negative")

    cha_index = {}
    cha_processed = 0

    print("Loading CHA reference records...", flush=True)

    last_id = 0

    while True:
        with cha_engine.connect() as conn:
            rows = _fetch_location_batch(
                conn,
                "cha",
                last_id,
                batch_size,
            )

        if not rows:
            break

        for row in rows:
            key = _location_match_key(row, "cha")

            if key:
                cha_index.setdefault(key, []).append(row["id"])

        cha_processed += len(rows)
        last_id = rows[-1]["id"]

        print(
            f"CHA records loaded: {cha_processed:,}",
            flush=True,
        )

    matched = 0
    unmatched = 0
    processed = 0
    unmatched_samples = []
    last_dashboard_id = dashboard_after_id

    print("Comparing Dashboard records...", flush=True)

    while True:
        with dashboard_engine.connect() as conn:
            rows = _fetch_location_batch(
                conn,
                "dashboard",
                last_dashboard_id,
                batch_size,
            )

        if not rows:
            break

        for row in rows:
            processed += 1
            last_dashboard_id = row["id"]

            key = _location_match_key(row, "dashboard")

            if key and key in cha_index:
                matched += 1
            else:
                unmatched += 1

                if len(unmatched_samples) < 25:
                    unmatched_samples.append({
                        "dashboard_id": row["id"],
                        "level": row["level"],
                        "name": row["name"],
                        "parent_name": row["parent_name"],
                        "grandparent_name": row["grandparent_name"],
                    })

        print(
            f"Dashboard processed: {processed:,} | "
            f"Matched: {matched:,} | Unmatched: {unmatched:,}",
            flush=True,
        )

    return {
        "cha_records_loaded": cha_processed,
        "cha_reference_keys": len(cha_index),
        "dashboard_records_processed": processed,
        "matched": matched,
        "unmatched": unmatched,
        "unmatched_samples": unmatched_samples,
        "last_dashboard_id": last_dashboard_id,
    }


def auto_fix_location_mismatches(
    dashboard_engine,
    cha_engine,
    dry_run=True,
    min_confidence=0.90,
    batch_size=5000,
    after_id=0,
):
    """
    Detect City-State and Area-City parent mismatches.

    Only Dashboard parent_id is eligible for update.
    Dry-run is enabled by default.
    All large reads use ID-based pagination.

    A fix is proposed only for an exact name match whose name is unique
    in the Dashboard. City->State changes additionally need PIN or
    coordinate verification; area->city changes need the same state.
    """

    logger = logging.getLogger(__name__)

    if not 0 < min_confidence <= 1:
        raise ValueError("min_confidence must be between 0 and 1")

    if not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")

    if not isinstance(after_id, int) or after_id < 0:
        raise ValueError("after_id must be a non-negative integer")

    def norm(value):
        return normalize_location_name(value)

    def valid_point(row):
        lat = row.get("latitude")
        lon = row.get("longitude")

        if lat is None or lon is None:
            return None

        if not validate_coordinates(lat, lon):
            return False

        return float(lat), float(lon)

    def distance_km(point_a, point_b):
        lat1, lon1 = map(radians, point_a)
        lat2, lon2 = map(radians, point_b)

        dlat = lat2 - lat1
        dlon = lon2 - lon1

        a = (
            sin(dlat / 2) ** 2
            + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
        )

        return 6371 * 2 * atan2(
            sqrt(a),
            sqrt(max(0.0, 1 - a)),
        )

    def pin_prefix(value):
        if not validate_pincode(value):
            return None

        return str(value).strip()[:3]

    def stream_id_batches(engine, query, start_after_id=0):
        last_id = start_after_id

        while True:
            with engine.connect() as conn:
                rows = conn.execute(
                    query,
                    {"after_id": last_id, "batch_size": batch_size},
                ).mappings().all()

            if not rows:
                break

            batch = [dict(row) for row in rows]
            new_last_id = batch[-1]["id"]

            if new_last_id <= last_id:
                raise RuntimeError(
                    f"Pagination not advancing: last_id={last_id}, "
                    f"got {new_last_id}. Check id uniqueness/ORDER BY."
                )

            yield batch
            last_id = new_last_id

    # ---------------------------------------------------------
    # 1. Load CHA reference data.
    # ---------------------------------------------------------

    cha_query = text("""
        SELECT
            child.id,
            child.location_type AS level,
            child.name,
            child.parent_id,
            parent.name AS parent_name,
            parent.latitude AS parent_latitude,
            parent.longitude AS parent_longitude,
            grandparent.name AS grandparent_name,
            child.postal_code,
            child.latitude,
            child.longitude
        FROM public.locations child
        LEFT JOIN public.locations parent
            ON parent.id = child.parent_id
        LEFT JOIN public.locations grandparent
            ON grandparent.id = parent.parent_id
        WHERE child.location_type IN ('city', 'area')
          AND child.id > :after_id
        ORDER BY child.id
        LIMIT :batch_size
    """)

    cha_index = {}
    cha_records_loaded = 0
    seen_cha_ids = set()

    print("Loading CHA reference records...", flush=True)

    for batch in stream_id_batches(cha_engine, cha_query):
        for row in batch:
            if row["id"] in seen_cha_ids:
                continue
            seen_cha_ids.add(row["id"])
            cha_records_loaded += 1

            name_key = norm(row["name"])
            level = row["level"]

            if name_key:
                cha_index.setdefault(
                    (level, name_key),
                    [],
                ).append(row)

        print(
            f"CHA records loaded: {cha_records_loaded:,}",
            flush=True,
        )

    # Build fuzzy indexes once.
    cha_name_keys = {
        level: sorted({
            name
            for record_level, name in cha_index
            if record_level == level
        })
        for level in ("city", "area")
    }

    cha_ngram_indexes = {
        level: build_name_ngram_index(names, n=2)
        for level, names in cha_name_keys.items()
    }

    print(
        "CHA fuzzy indexes ready: "
        f"cities={len(cha_name_keys['city']):,}, "
        f"areas={len(cha_name_keys['area']):,}",
        flush=True,
    )

    # ---------------------------------------------------------
    # 2. Load Dashboard state IDs.
    # ---------------------------------------------------------

    state_query = text("""
        SELECT id, name
        FROM public.location_master
        WHERE location_level = 2
          AND id > :after_id
        ORDER BY id
        LIMIT :batch_size
    """)

    state_index = {}

    for batch in stream_id_batches(
        dashboard_engine,
        state_query,
    ):
        for state in batch:
            state_index.setdefault(
                norm(state["name"]),
                [],
            ).append(state["id"])

    print(
        f"Dashboard states indexed: {len(state_index):,}",
        flush=True,
    )

    # ---------------------------------------------------------
    # 3. Load Dashboard city IDs.
    # ---------------------------------------------------------

    dashboard_city_query = text("""
        SELECT
            child.id,
            child.name,
            parent.name AS parent_name
        FROM public.location_master child
        LEFT JOIN public.location_master parent
            ON parent.id = child.parent_id
        WHERE child.location_level = 3
          AND child.id > :after_id
        ORDER BY child.id
        LIMIT :batch_size
    """)

    city_index = {}

    for batch in stream_id_batches(
        dashboard_engine,
        dashboard_city_query,
    ):
        for row in batch:
            key = (
                norm(row["name"]),
                norm(row["parent_name"]),
            )

            city_index.setdefault(key, []).append(row["id"])

    print(
        f"Dashboard city combinations indexed: {len(city_index):,}",
        flush=True,
    )

    # Name counts are collected during the single Dashboard pass below.
    # A name that appears many times (e.g. "Gandhi park") cannot be
    # auto-fixed safely when no coordinates/PIN exist to tell them apart.
    dashboard_name_counts = {}
    proposal_keys = []

    # ---------------------------------------------------------
    # 4. Process Dashboard city and area records.
    # ---------------------------------------------------------

    dashboard_query = text("""
        SELECT
            child.id,
            child.location_level AS level,
            child.name,
            child.parent_id,
            parent.name AS parent_name,
            grandparent.name AS grandparent_name,
            child.postal_code,
            child.latitude,
            child.longitude
        FROM public.location_master child
        LEFT JOIN public.location_master parent
            ON parent.id = child.parent_id
        LEFT JOIN public.location_master grandparent
            ON grandparent.id = parent.parent_id
        WHERE child.location_level IN (3, 4)
          AND child.id > :after_id
        ORDER BY child.id
        LIMIT :batch_size
    """)

    proposals = []
    manual_review = []
    skipped = 0
    updated = 0
    checked = 0
    last_dashboard_id = after_id

    print("Processing Dashboard records...", flush=True)

    for batch in stream_id_batches(
        dashboard_engine,
        dashboard_query,
        after_id,
    ):
        for row in batch:
            checked += 1
            last_dashboard_id = row["id"]

            level = row["level"]
            cha_level = "city" if level == 3 else "area"
            dashboard_name = norm(row["name"])

            if dashboard_name:
                count_key = (level, dashboard_name)
                dashboard_name_counts[count_key] = (
                    dashboard_name_counts.get(count_key, 0) + 1
                )

            try:
                if not dashboard_name:
                    skipped += 1
                    continue

                # Exact match first.
                best_candidates = cha_index.get(
                    (cha_level, dashboard_name),
                    [],
                )

                best_score = 1.0 if best_candidates else 0.0

                # Indexed fuzzy matching only when exact match is absent.
                if not best_candidates:
                    if ENABLE_FUZZY_MATCHING:
                        candidate_names = get_ngram_candidates(
                            dashboard_name,
                            cha_ngram_indexes[cha_level],
                            n=2,
                        )
                    else:
                        candidate_names = set()

                    scored_names = []

                    for candidate_name in candidate_names:
                        max_length_difference = max(
                            1,
                            int(
                                max(
                                    len(dashboard_name),
                                    len(candidate_name),
                                ) * (1 - min_confidence)
                            ),
                        )

                        if abs(
                            len(dashboard_name) - len(candidate_name)
                        ) > max_length_difference:
                            continue

                        score = SequenceMatcher(
                            None,
                            dashboard_name,
                            candidate_name,
                        ).ratio()

                        if score >= min_confidence:
                            scored_names.append(
                                (score, candidate_name)
                            )

                    if scored_names:
                        best_score = max(
                            score for score, _ in scored_names
                        )

                        best_names = {
                            name
                            for score, name in scored_names
                            if score == best_score
                        }

                        best_candidates = [
                            candidate
                            for name in best_names
                            for candidate in cha_index[
                                (cha_level, name)
                            ]
                        ]

                    if not best_candidates:
                        skipped += 1

                        manual_review.append({
                            "dashboard_id": row["id"],
                            "name": row["name"],
                            "confidence": round(best_score, 4),
                            "reason": "No matching CHA reference found",
                        })

                        continue

                if best_score < min_confidence:
                    skipped += 1

                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": "Low-confidence location match",
                    })

                    continue

                if len(best_candidates) > 1:
                    if level == 3:
                        expected_parent = norm(row["parent_name"])
                        parent_matches = [
                            candidate for candidate in best_candidates
                            if norm(candidate["parent_name"]) == expected_parent
                        ]
                    else:
                        expected_city = norm(row["parent_name"])
                        expected_state = norm(row["grandparent_name"])

                        parent_matches = [
                            candidate for candidate in best_candidates
                            if norm(candidate["parent_name"]) == expected_city
                            and norm(candidate["grandparent_name"]) == expected_state
                        ]

                    # Collapse duplicate CHA rows that resolve to the same parent.
                    unique_parents = {
                        candidate["parent_id"]: candidate
                        for candidate in parent_matches
                    }

                    if len(unique_parents) == 1:
                        best_candidates = list(unique_parents.values())


                if len(best_candidates) != 1:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": None,
                        "reason": "Multiple CHA reference records match",
                    })

                    continue

                # Generic or very short names require manual review.
                if requires_manual_location_review(dashboard_name):
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": (
                            "Generic or short location name "
                            "requires manual review"
                        ),
                    })

                    continue

                best = best_candidates[0]

                # No coordinates/PIN in the data, so only exact names
                # are safe enough to auto-fix. Fuzzy goes to review.
                if best_score < 1.0:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": "Fuzzy match needs manual review",
                    })

                    continue

                # Area fixes only within the same state.
                if level == 4 and (
                    norm(row["grandparent_name"])
                    != norm(best["grandparent_name"])
                ):
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": "Area state differs from CHA state",
                    })

                    continue

                verified_by = []

                # Validate PIN prefixes when both are available.
                dashboard_pin = pin_prefix(row["postal_code"])
                cha_pin = pin_prefix(best["postal_code"])

                if dashboard_pin and cha_pin:
                    if dashboard_pin != cha_pin:
                        manual_review.append({
                            "dashboard_id": row["id"],
                            "name": row["name"],
                            "confidence": round(best_score, 4),
                            "reason": "PIN prefix mismatch",
                        })

                        continue

                    verified_by.append("pin_prefix_validated")

                # Coordinate verification.
                dashboard_point = valid_point(row)
                cha_point = valid_point(best)

                if dashboard_point is False:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": "Invalid Dashboard coordinates",
                    })

                    continue

                if cha_point is False:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": "Invalid CHA coordinates",
                    })

                    continue

                # Coordinates are optional: verify only if both exist.
                if dashboard_point and cha_point:
                    distance = distance_km(dashboard_point, cha_point)
                    threshold = 25 if level == 3 else 5

                    if distance > threshold:
                        manual_review.append({
                            "dashboard_id": row["id"],
                            "name": row["name"],
                            "confidence": round(best_score, 4),
                            "distance_km": round(distance, 2),
                            "reason": (
                                "Dashboard and CHA coordinates "
                                "too far apart"
                            ),
                        })

                        continue

                    verified_by.append("coordinate_proximity_validated")

                # Resolve the CHA parent to a Dashboard parent ID.
                if level == 3:
                    parent_candidates = state_index.get(
                        norm(best["parent_name"]),
                        [],
                    )
                else:
                    parent_key = (
                        norm(best["parent_name"]),
                        norm(best["grandparent_name"]),
                    )

                    parent_candidates = city_index.get(
                        parent_key,
                        [],
                    )

                if len(parent_candidates) != 1:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": (
                            "CHA parent could not be uniquely resolved"
                        ),
                    })

                    continue

                new_parent_id = parent_candidates[0]
                old_parent_id = row["parent_id"]
                # Hold senior-flagged records for manual review.
                if row["id"] in {158864, 175134}:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": None,
                        "reason": "Held for senior review",
                    })
                    continue

                if old_parent_id == new_parent_id:
                    continue

                # Moving a city to another state is too risky on a
                # name match alone (e.g. Aurangabad exists in several
                # states): require PIN or coordinate proof.
                if level == 3 and not verified_by:
                    manual_review.append({
                        "dashboard_id": row["id"],
                        "name": row["name"],
                        "confidence": round(best_score, 4),
                        "reason": (
                            "City state change needs PIN or "
                            "coordinate verification"
                        ),
                    })

                    continue

                rule_parts = [
                    "exact_name_match",
                    "dashboard_unique_name",
                    "cha_parent_resolution",
                ]

                if level == 4:
                    rule_parts.append("same_state")

                rule_parts.extend(verified_by)

                proposals.append({
                    "dashboard_id": row["id"],
                    "name": row["name"],
                    "old_parent_id": old_parent_id,
                    "new_parent_id": new_parent_id,
                    "cha_reference_id": best["id"],
                    "confidence": round(best_score, 4),
                    "rule": "+".join(rule_parts),
                })
                proposal_keys.append((level, dashboard_name))

            finally:
                if checked % 10000 == 0:
                    print(
                        f"[PROGRESS] Checked: {checked:,} "
                        f"| Proposed fixes: {len(proposals):,} "
                        f"| Manual review: {len(manual_review):,} "
                        f"| Skipped: {skipped:,} "
                        f"| Last ID: {last_dashboard_id}",
                        flush=True,
                    )

        print(
            f"[BATCH COMPLETE] Checked: {checked:,} "
            f"| Proposed fixes: {len(proposals):,} "
            f"| Manual review: {len(manual_review):,} "
            f"| Skipped: {skipped:,} "
            f"| Last ID: {last_dashboard_id}",
            flush=True,
        )

    # Uniqueness check, using counts collected during the pass above.
    unique_proposals = []

    for item, key in zip(proposals, proposal_keys):
        if dashboard_name_counts.get(key, 0) != 1:
            manual_review.append({
                "dashboard_id": item["dashboard_id"],
                "name": item["name"],
                "confidence": item["confidence"],
                "reason": "Name not unique in Dashboard",
            })
        else:
            unique_proposals.append(item)

    proposals = unique_proposals

    # ---------------------------------------------------------
    # 5. Save fix history.
    # ---------------------------------------------------------

    log_path = (
        Path(__file__).resolve().parents[1]
        / "logs"
        / "location_hierarchy_fix_history.csv"
    )

    log_path.parent.mkdir(parents=True, exist_ok=True)

    history_rows = []

    if dry_run:
        for item in proposals:
            history_rows.append({
                **item,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "dry_run",
            })

    elif proposals:
        update_query = text("""
            UPDATE public.location_master
            SET parent_id = :new_parent_id
            WHERE id = :dashboard_id
              AND parent_id IS NOT DISTINCT FROM :old_parent_id
        """)

        with dashboard_engine.begin() as conn:
            for item in proposals:
                result = conn.execute(
                    update_query,
                    {
                        "new_parent_id": item["new_parent_id"],
                        "dashboard_id": item["dashboard_id"],
                        "old_parent_id": item["old_parent_id"],
                    },
                )

                status = (
                    "applied" if result.rowcount == 1 else "conflict"
                )

                if status == "applied":
                    updated += 1

                history_rows.append({
                    **item,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "status": status,
                })

    if history_rows:
        file_exists = log_path.exists()

        with log_path.open(
            "a",
            newline="",
            encoding="utf-8",
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=[
                    "timestamp",
                    "dashboard_id",
                    "name",
                    "old_parent_id",
                    "new_parent_id",
                    "cha_reference_id",
                    "confidence",
                    "rule",
                    "status",
                ],
            )

            if not file_exists:
                writer.writeheader()

            writer.writerows(history_rows)

    # ---------------------------------------------------------
    # 6. Save manual-review records.
    # ---------------------------------------------------------

    if manual_review:
        review_path = (
            Path(__file__).resolve().parents[1]
            / "logs"
            / "location_hierarchy_manual_review.csv"
        )

        review_path.parent.mkdir(parents=True, exist_ok=True)
        review_exists = review_path.exists()

        review_fields = [
            "timestamp",
            "dashboard_id",
            "name",
            "confidence",
            "distance_km",
            "reason",
        ]

        with review_path.open(
            "a",
            newline="",
            encoding="utf-8",
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=review_fields,
                extrasaction="ignore",
            )

            if not review_exists:
                writer.writeheader()

            for item in manual_review:
                writer.writerow({
                    **item,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })

    # ---------------------------------------------------------
    # 7. Final summary.
    # ---------------------------------------------------------

    print(
        "\n========== LOCATION AUDIT SUMMARY ==========",
        flush=True,
    )

    print(f"Dry run: {dry_run}", flush=True)
    print(f"CHA reference records: {cha_records_loaded:,}", flush=True)
    print(f"Dashboard records checked: {checked:,}", flush=True)
    print(f"Proposed fixes: {len(proposals):,}", flush=True)
    print(f"Manual review: {len(manual_review):,}", flush=True)
    print(f"Skipped: {skipped:,}", flush=True)
    print(f"Updated: {updated:,}", flush=True)
    print(f"Last Dashboard ID: {last_dashboard_id}", flush=True)
    print("============================================", flush=True)

    logger.info(
        "Location audit completed: checked=%s proposals=%s "
        "manual_review=%s last_id=%s",
        checked,
        len(proposals),
        len(manual_review),
        last_dashboard_id,
    )

    return {
        "dry_run": dry_run,
        "after_id": after_id,
        "last_dashboard_id": last_dashboard_id,
        "next_after_id": last_dashboard_id,
        "dashboard_records_checked": checked,
        "cha_reference_records": cha_records_loaded,
        "proposed_fixes": len(proposals),
        "updated": updated,
        "manual_review": len(manual_review),
        "skipped": skipped,
        "proposals": proposals[:100],
        "manual_review_samples": manual_review[:100],
    }