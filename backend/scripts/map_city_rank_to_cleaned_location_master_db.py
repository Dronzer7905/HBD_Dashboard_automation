
#!/usr/bin/env python3
"""Map Top_cities_rank into cleaned_location_master through PostgreSQL.

Reads the Location Master and Top_cities_rank tables, maps City records
using state + city, and lets Area records inherit the mapped parent City rank.
Numeric state_name values are treated as Location Master IDs only when the
explicit --numeric-state-is-location-id option is supplied.

Default behavior is dry-run only. PostgreSQL writes require explicit flags
and interactive confirmation.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Verified overrides
# ---------------------------------------------------------------------------

# Each entry:
# source_id: (
#     target_location_id,
#     expected_source_city,
#     expected_target_name,
#     expected_location_level,
#     expected_master_state,
#     mapping_method,
# )
#
# 1213: Atmakur source -> master City 44.
# 1277: Amli source -> master Area 66011.
# 1539: Silvassa source -> master Area 66044.
#
# These are record-specific verified exceptions, not fuzzy matching rules.

VERIFIED_OVERRIDES = {
    1213: (
        44,
        "Atmakur",
        "Atmakur Andhra Pradesh",
        3,
        "Andhra Pradesh",
        "VERIFIED_CITY_ALIAS",
    ),
    1277: (
        66011,
        "Amli",
        "Amli",
        4,
        "Dadra & Nagar Haveli and Daman & Diu",
        "VERIFIED_DIRECT_AREA_MATCH",
    ),
    1539: (
        66044,
        "Silvassa",
        "Silvassa",
        4,
        "Dadra & Nagar Haveli and Daman & Diu",
        "VERIFIED_DIRECT_AREA_MATCH",
    ),
}


class MappingError(Exception):
    """Raised when mapping input or conditions are unsafe."""


# ---------------------------------------------------------------------------
# Normalization and validation
# ---------------------------------------------------------------------------

def compact(value: Any) -> str:
    """Normalize a value for case/spacing/punctuation-insensitive comparison."""
    text = unicodedata.normalize(
        "NFKD",
        str(value or ""),
    ).casefold().strip()

    return "".join(
        character
        for character in text
        if character.isalnum()
    )


def state_key(value: Any) -> str:
    """Normalize known state-name aliases."""
    token = compact(value)

    aliases = {
        "jammuandkashmir": "jammukashmir",
        "jammukashmir": "jammukashmir",
        "andamanandnicobar": "andamannicobar",
        "andamannicobar": "andamannicobar",
        "andamannicobarislands": "andamannicobar",
        "dadranagarhavelianddamananddiu":
            "dadranagarhavelianddamananddiu",
        "dadraandnagarhavelianddamananddiu":
            "dadranagarhavelianddamananddiu",
        "dadraandnagarhaveli":
            "dadranagarhavelianddamananddiu",
        "damananddiu":
            "dadranagarhavelianddamananddiu",
        "orissa": "odisha",
        "newdelhi": "delhi",
        "pondicherry": "puducherry",
    }

    return aliases.get(token, token)


def parse_level(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_rank(value: Any) -> Optional[int]:
    if value is None:
        return None

    if str(value).strip().casefold() in {
        "",
        "null",
        "none",
        "nan",
    }:
        return None

    try:
        rank = int(str(value).strip())
    except (TypeError, ValueError):
        return None

    return rank if rank > 0 else None


def is_city(row: Dict[str, Any]) -> bool:
    return (
        parse_level(row.get("location_level")) == 3
        and str(row.get("location_type") or "").strip().casefold()
        == "city"
    )


def is_area(row: Dict[str, Any]) -> bool:
    return (
        parse_level(row.get("location_level")) == 4
        and str(row.get("location_type") or "").strip().casefold()
        == "area"
    )


def non_null_rank_updates(
    rank_updates: Dict[int, Optional[int]],
) -> Dict[int, int]:
    """Return only valid rank proposals for cleaned-master updates.

    NULL proposals remain available in audit/mapping outputs, but they must
    never erase existing city_rank values in the cleaned master.
    """
    return {
        location_id: rank
        for location_id, rank in rank_updates.items()
        if rank is not None
    }


# ---------------------------------------------------------------------------
# CSV output
# ---------------------------------------------------------------------------

def write_csv(
    path: Path,
    headers: Sequence[str],
    rows: Iterable[Dict[str, Any]],
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with path.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(headers),
            extrasaction="ignore",
            lineterminator="\n",
        )

        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# Database connection and input
# ---------------------------------------------------------------------------

def connect_db(args):
    try:
        import psycopg
    except ImportError as exc:
        raise MappingError(
            'Install dependency: py -m pip install "psycopg[binary]>=3.2,<4"'
        ) from exc

    password = os.getenv("PGPASSWORD")

    if password is None:
        password = getpass.getpass(
            f"Password for PostgreSQL user {args.user}: "
        )

    return psycopg.connect(
        host=args.host,
        port=args.port,
        dbname=args.database,
        user=args.user,
        password=password,
        connect_timeout=args.connect_timeout,
        application_name="cleaned_location_city_rank_mapping",
    )


def read_tables(
    conn,
    schema: str,
    locations_table: str,
    ranks_table: str,
):
    for identifier in (
        schema,
        locations_table,
        ranks_table,
    ):
        if not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*",
            identifier,
        ):
            raise MappingError(
                f"Unsupported SQL identifier: {identifier!r}"
            )

    with conn.cursor() as cur:
        cur.execute(
            f'SELECT * FROM "{schema}"."{locations_table}" ORDER BY id'
        )

        location_headers = [
            column.name
            for column in cur.description
        ]

        locations = [
            dict(zip(location_headers, row))
            for row in cur.fetchall()
        ]

        cur.execute(
            f'SELECT id, state_name, city_name, city_rank '
            f'FROM "{schema}"."{ranks_table}" ORDER BY id'
        )

        rank_headers = [
            column.name
            for column in cur.description
        ]

        rank_rows = [
            dict(zip(rank_headers, row))
            for row in cur.fetchall()
        ]

    required_location_columns = {
        "id",
        "uuid",
        "parent_id",
        "location_level",
        "location_type",
        "name",
        "city_rank",
    }

    required_rank_columns = {
        "id",
        "state_name",
        "city_name",
        "city_rank",
    }

    missing_location = (
        required_location_columns - set(location_headers)
    )

    missing_rank = (
        required_rank_columns - set(rank_headers)
    )

    if missing_location:
        raise MappingError(
            "Location table missing columns: "
            f"{sorted(missing_location)}"
        )

    if missing_rank:
        raise MappingError(
            "Ranking table missing columns: "
            f"{sorted(missing_rank)}"
        )

    if not locations or not rank_rows:
        raise MappingError(
            "One or both source tables contain no records."
        )

    return locations, rank_rows


# ---------------------------------------------------------------------------
# Source state resolution
# ---------------------------------------------------------------------------

def resolve_source_state(
    raw_state: str,
    locations_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
    numeric_state_is_location_id: bool = False,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve a source state name, or an explicitly enabled Level 2 ID."""
    value = (raw_state or "").strip()

    if value.isdigit():
        if not numeric_state_is_location_id:
            return None, "NUMERIC_STATE_REQUIRES_EXPLICIT_ID_MODE"

        state_row = (locations_by_id or {}).get(value)
        if (
            not state_row
            or parse_level(state_row.get("location_level")) != 2
        ):
            return None, "INVALID_OR_NON_STATE_LOCATION_ID"

        value = str(state_row.get("name") or "").strip()
        if not value:
            return None, "INVALID_OR_NON_STATE_LOCATION_ID"

    if not value:
        return None, "MISSING_SOURCE_STATE"

    return state_key(value), None


# ---------------------------------------------------------------------------
# Core mapping
# ---------------------------------------------------------------------------

def map_records(
    locations: List[Dict[str, Any]],
    rank_rows: List[Dict[str, Any]],
    verified_overrides: Optional[
        Dict[int, Tuple[int, str, str, int, str, str]]
    ] = None,
    numeric_state_is_location_id: bool = False,
):
    """Map source City ranks to City/Area records.

    verified_overrides=None:
        Use the production VERIFIED_OVERRIDES dictionary.

    verified_overrides={}:
        Disable production exceptions, useful for isolated unit tests.

    numeric_state_is_location_id=False:
        Numeric source states are rejected unless explicitly enabled.
        When enabled, each numeric value must identify a Level 2 row in
        the supplied Location Master data.

    Unmatched and ambiguous records retain NULL proposals in the audit
    outputs. NULL proposals are filtered before cleaned-master updates.
    """

    if verified_overrides is None:
        verified_overrides = VERIFIED_OVERRIDES

    # Build unique Location Master ID index.
    by_id: Dict[str, Dict[str, Any]] = {}

    for row in locations:
        key = str(row.get("id") or "").strip()

        if not key:
            raise MappingError(
                "Location Master contains a blank ID."
            )

        if key in by_id:
            raise MappingError(
                f"Duplicate Location Master ID: {key}"
            )

        by_id[key] = row

    # Validate source identifiers.
    source_by_id: Dict[int, Dict[str, Any]] = {}

    for row in rank_rows:
        try:
            source_id = int(row["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MappingError(
                f"Invalid Top_cities_rank source ID: {row.get('id')!r}"
            ) from exc

        if source_id in source_by_id:
            raise MappingError(
                f"Duplicate Top_cities_rank source ID: {source_id}"
            )

        source_by_id[source_id] = row

    # Validate and index source records.
    source_index: Dict[
        Tuple[str, str],
        List[Dict[str, Any]],
    ] = defaultdict(list)

    source_review: List[Dict[str, Any]] = []

    used_source_ids = set()

    for src in rank_rows:
        source_id = int(src["id"])

        city_name = str(
            src.get("city_name") or ""
        ).strip()

        raw_state = str(
            src.get("state_name") or ""
        ).strip()

        rank = parse_rank(
            src.get("city_rank")
        )

        normalized_state, state_error = resolve_source_state(
            raw_state,
            by_id,
            numeric_state_is_location_id,
        )

        # Preserve the resolved state name in audit and preview output when
        # numeric-state ID mode is explicitly enabled.
        if (
            raw_state.isdigit()
            and numeric_state_is_location_id
            and state_error is None
        ):
            raw_state = str(by_id[raw_state].get("name") or "").strip()

        if not city_name or rank is None or state_error or not normalized_state:
            if state_error:
                status = state_error
            elif not city_name:
                status = "MISSING_CITY"
            else:
                status = "MISSING_OR_INVALID_RANK"

            source_review.append({
                "source_id": source_id,
                "state_name": raw_state,
                "city_name": city_name,
                "city_rank": src.get("city_rank"),
                "status": status,
            })

            continue

        source_item = {
            "source_id": source_id,
            "state_name": raw_state,
            "city_name": city_name,
            "city_rank": rank,
        }

        source_index[
            (
                normalized_state,
                compact(city_name),
            )
        ].append(source_item)

    # Validate record-level overrides.
    override_by_location: Dict[str, Dict[str, Any]] = {}

    override_audit: List[Dict[str, Any]] = []

    for source_id, override in verified_overrides.items():
        (
            target_id,
            expected_source_city,
            expected_target_name,
            expected_level,
            expected_state,
            method,
        ) = override

        source = source_by_id.get(source_id)
        target = by_id.get(str(target_id))

        if not source or not target:
            raise MappingError(
                f"Verified override {source_id}->{target_id} "
                "could not find its source or target row."
            )

        if (
            compact(source.get("city_name"))
            != compact(expected_source_city)
            or compact(target.get("name"))
            != compact(expected_target_name)
        ):
            raise MappingError(
                f"Verified override {source_id}->{target_id} "
                "failed city-name validation."
            )

        if (
            parse_level(target.get("location_level"))
            != expected_level
        ):
            raise MappingError(
                f"Verified override {source_id}->{target_id} "
                "failed location-level validation."
            )

        # Verify the target's state hierarchy.
        if expected_level == 3:
            state_row = by_id.get(
                str(target.get("parent_id") or "")
            )

        elif expected_level == 4:
            parent_city = by_id.get(
                str(target.get("parent_id") or "")
            )

            if not parent_city or not is_city(parent_city):
                raise MappingError(
                    f"Verified override {source_id}->{target_id} "
                    "does not have a valid City parent."
                )

            state_row = by_id.get(
                str(parent_city.get("parent_id") or "")
            )

        else:
            raise MappingError(
                f"Unsupported override location level: {expected_level}"
            )

        if (
            not state_row
            or parse_level(state_row.get("location_level")) != 2
            or state_key(state_row.get("name"))
            != state_key(expected_state)
        ):
            raise MappingError(
                f"Verified override {source_id}->{target_id} "
                "failed state-hierarchy validation."
            )

        source_state, source_state_error = resolve_source_state(
            str(source.get("state_name") or ""),
            by_id,
            numeric_state_is_location_id,
        )

        if (
            source_state_error
            or source_state != state_key(expected_state)
        ):
            raise MappingError(
                f"Verified override {source_id}->{target_id} "
                "failed source-state validation."
            )

        source_rank = parse_rank(
            source.get("city_rank")
        )

        if source_rank is None:
            raise MappingError(
                f"Verified override source row {source_id} "
                "has an invalid rank."
            )

        target_key = str(target_id)

        if target_key in override_by_location:
            raise MappingError(
                f"Multiple verified overrides target Location ID {target_id}."
            )

        override_by_location[target_key] = {
            "source_id": source_id,
            "city_rank": source_rank,
            "method": method,
            "source_city": str(
                source.get("city_name") or ""
            ),
            "source_state": str(
                source.get("state_name") or ""
            ),
        }

        used_source_ids.add(source_id)

        override_audit.append({
            "source_id": source_id,
            "location_id": target_id,
            "status": "OVERRIDE_VALIDATED",
        })

    # Detect duplicate City keys in the master.
    master_city_key_counts = Counter()

    for location in locations:
        if not is_city(location):
            continue

        parent = by_id.get(
            str(location.get("parent_id") or "")
        )

        if (
            parent
            and parse_level(parent.get("location_level")) == 2
        ):
            key = (
                state_key(parent.get("name")),
                compact(location.get("name")),
            )

            master_city_key_counts[key] += 1

    # City mapping.
    city_rank_by_id: Dict[str, int] = {}

    city_audit: List[Dict[str, Any]] = []

    mapping_rows: List[Dict[str, Any]] = []

    rank_updates: Dict[int, Optional[int]] = {}

    status_counts = Counter()

    override_city_locations = {
        location_id
        for location_id, override in override_by_location.items()
        if override["method"] == "VERIFIED_CITY_ALIAS"
    }

    for location in locations:
        if not is_city(location):
            continue

        location_id = str(location["id"])

        city_name = str(
            location.get("name") or ""
        ).strip()

        state_row = by_id.get(
            str(location.get("parent_id") or "")
        )

        state_name = (
            str(state_row.get("name") or "")
            if state_row
            else ""
        )

        location_rank = None
        source_meta = None
        matches = []

        if (
            location_id in override_by_location
            and location_id in override_city_locations
        ):
            override = override_by_location[location_id]

            location_rank = override["city_rank"]

            source_meta = {
                "source_id": override["source_id"],
                "city_name": override["source_city"],
                "state_name": override["source_state"],
                "city_rank": location_rank,
            }

            method = override["method"]
            status = "MAPPED_VERIFIED_CITY_ALIAS"

            used_source_ids.add(
                override["source_id"]
            )

        elif (
            not state_row
            or parse_level(state_row.get("location_level")) != 2
        ):
            method = "NOT_ATTEMPTED"
            status = "INVALID_OR_MISSING_STATE_PARENT"

        else:
            key = (
                state_key(state_name),
                compact(city_name),
            )

            matches = source_index.get(key, [])

            method = "EXACT_OR_NORMALIZED_STATE_CITY"

            if master_city_key_counts[key] > 1:
                status = "DUPLICATE_MASTER_STATE_CITY_REVIEW"

            elif len(matches) == 1:
                location_rank = int(matches[0]["city_rank"])
                source_meta = matches[0]

                status = "MAPPED_STATE_CITY"

                used_source_ids.add(
                    int(matches[0]["source_id"])
                )

            elif len(matches) > 1:
                status = "DUPLICATE_SOURCE_CITY_STATE_REVIEW"

            else:
                status = "NO_STATE_CITY_MATCH"

        if location_rank is not None:
            city_rank_by_id[location_id] = location_rank

        # Keep all proposals, including None, for audit purposes.
        rank_updates[int(location["id"])] = location_rank

        source_rows = (
            1 if source_meta else len(matches)
        )

        source_rank_values = (
            str(source_meta["city_rank"])
            if source_meta
            else ";".join(
                sorted({
                    str(match["city_rank"])
                    for match in matches
                })
            )
        )

        city_audit.append({
            "location_id": location["id"],
            "state": state_name,
            "city": city_name,
            "city_rank": location_rank,
            "source_rows": source_rows,
            "source_rank_values": source_rank_values,
            "match_method": method,
            "status": status,
        })

        mapping_rows.append({
            "location_id": int(location["id"]),
            "location_uuid": location.get("uuid"),
            "location_level": 3,
            "location_type": location.get("location_type"),
            "state_name": state_name or None,
            "location_name": city_name,
            "city_rank": location_rank,
            "source_id": (
                source_meta.get("source_id")
                if source_meta
                else None
            ),
            "source_state_name": (
                source_meta.get("state_name")
                if source_meta
                else None
            ),
            "source_city_name": (
                source_meta.get("city_name")
                if source_meta
                else None
            ),
            "source_rank": (
                source_meta.get("city_rank")
                if source_meta
                else None
            ),
            "source_row_count": source_rows,
            "match_method": method,
            "mapping_status": status,
        })

        status_counts[status] += 1

    # Area mapping.
    # Normal Areas inherit only from their valid, successfully mapped
    # parent City. Explicitly verified direct-area overrides are exceptions.
    area_audit: List[Dict[str, Any]] = []

    area_count = 0
    inherited_count = 0
    direct_area_count = 0
    invalid_area_parent_count = 0

    for location in locations:
        if not is_area(location):
            continue

        area_count += 1

        location_id = str(location["id"])

        parent_city = by_id.get(
            str(location.get("parent_id") or "")
        )

        location_rank = None
        source_meta = None

        if (
            location_id in override_by_location
            and override_by_location[location_id]["method"]
            == "VERIFIED_DIRECT_AREA_MATCH"
        ):
            override = override_by_location[location_id]

            location_rank = override["city_rank"]

            source_meta = {
                "source_id": override["source_id"],
                "city_name": override["source_city"],
                "state_name": override["source_state"],
                "city_rank": location_rank,
            }

            method = override["method"]
            status = "MAPPED_VERIFIED_DIRECT_AREA"

            direct_area_count += 1

        elif not parent_city or not is_city(parent_city):
            method = "NOT_ATTEMPTED"
            status = "INVALID_OR_NON_CITY_PARENT"

            invalid_area_parent_count += 1

        else:
            inherited = city_rank_by_id.get(
                str(parent_city["id"])
            )

            if inherited is not None:
                location_rank = inherited

                method = "INHERITED_FROM_PARENT_CITY"
                status = "INHERITED_FROM_PARENT_CITY"

                inherited_count += 1

            else:
                method = "INHERITED_FROM_PARENT_CITY"
                status = "PARENT_CITY_HAS_NO_RANK"

        rank_updates[int(location["id"])] = location_rank

        state_row = (
            by_id.get(str(parent_city.get("parent_id") or ""))
            if parent_city
            else None
        )

        state_name = (
            str(state_row.get("name") or "")
            if state_row
            else ""
        )

        area_name = str(
            location.get("name") or ""
        )

        area_audit.append({
            "area_id": location["id"],
            "area_name": area_name,
            "parent_id": (
                parent_city.get("id")
                if parent_city
                else location.get("parent_id")
            ),
            "parent_name": (
                parent_city.get("name")
                if parent_city
                else ""
            ),
            "state_name": state_name,
            "city_rank": location_rank,
            "status": status,
        })

        mapping_rows.append({
            "location_id": int(location["id"]),
            "location_uuid": location.get("uuid"),
            "location_level": 4,
            "location_type": location.get("location_type"),
            "state_name": state_name or None,
            "location_name": area_name,
            "city_rank": location_rank,
            "source_id": (
                source_meta.get("source_id")
                if source_meta
                else None
            ),
            "source_state_name": (
                source_meta.get("state_name")
                if source_meta
                else None
            ),
            "source_city_name": (
                source_meta.get("city_name")
                if source_meta
                else (
                    parent_city.get("name")
                    if location_rank is not None and parent_city
                    else None
                )
            ),
            "source_rank": (
                source_meta.get("city_rank")
                if source_meta
                else (
                    location_rank
                    if status == "INHERITED_FROM_PARENT_CITY"
                    else None
                )
            ),
            "source_row_count": (
                1 if source_meta
                else (
                    1 if status == "INHERITED_FROM_PARENT_CITY"
                    else 0
                )
            ),
            "match_method": method,
            "mapping_status": status,
        })

    # Track source rows not used in unambiguous mappings.
    source_unused = []

    for source in rank_rows:
        source_id = int(source["id"])

        if source_id not in used_source_ids:
            source_unused.append({
                "source_id": source_id,
                "state_name": str(
                    source.get("state_name") or ""
                ),
                "city_name": source.get("city_name"),
                "city_rank": source.get("city_rank"),
                "status": "NOT_USED_BY_UNAMBIGUOUS_MAPPING",
            })

    return {
        "city_audit": city_audit,
        "area_audit": area_audit,
        "source_review": source_review,
        "source_unused": source_unused,
        "override_audit": override_audit,
        "mapping_rows": mapping_rows,
        "rank_updates": rank_updates,
        "city_status_counts": status_counts,
        "mapped_city_count": sum(
            1
            for row in city_audit
            if str(row["status"]).startswith("MAPPED_")
        ),
        "area_count": area_count,
        "inherited_count": inherited_count,
        "direct_area_count": direct_area_count,
        "invalid_area_parent_count": invalid_area_parent_count,
    }


# ---------------------------------------------------------------------------
# Audit output
# ---------------------------------------------------------------------------

def write_outputs(
    outdir: Path,
    result: Dict[str, Any],
    location_count: int,
    rank_count: int,
) -> None:
    outdir.mkdir(
        parents=True,
        exist_ok=True,
    )

    write_csv(
        outdir / "city_rank_mapping_audit.csv",
        [
            "location_id",
            "state",
            "city",
            "city_rank",
            "source_rows",
            "source_rank_values",
            "match_method",
            "status",
        ],
        result["city_audit"],
    )

    write_csv(
        outdir / "area_parent_mapping_audit.csv",
        [
            "area_id",
            "area_name",
            "parent_id",
            "parent_name",
            "state_name",
            "city_rank",
            "status",
        ],
        result["area_audit"],
    )

    write_csv(
        outdir / "top_city_state_key_review.csv",
        [
            "source_id",
            "state_name",
            "city_name",
            "city_rank",
            "status",
        ],
        result["source_review"],
    )

    write_csv(
        outdir / "top_city_source_unused.csv",
        [
            "source_id",
            "state_name",
            "city_name",
            "city_rank",
            "status",
        ],
        result["source_unused"],
    )

    write_csv(
        outdir / "verified_overrides_audit.csv",
        [
            "source_id",
            "location_id",
            "status",
        ],
        result["override_audit"],
    )

    write_csv(
        outdir / "mapped_city_ranks_preview.csv",
        [
            "location_id",
            "location_uuid",
            "location_level",
            "location_type",
            "state_name",
            "location_name",
            "city_rank",
            "source_id",
            "source_state_name",
            "source_city_name",
            "source_rank",
            "source_row_count",
            "match_method",
            "mapping_status",
        ],
        result["mapping_rows"],
    )

    summary = [
        "# City rank mapping result",
        "",
        f"- Location Master rows read: {location_count:,}",
        f"- Top_cities_rank rows read: {rank_count:,}",
        f"- City records mapped: {result['mapped_city_count']:,}",
        f"- City status counts: {dict(result['city_status_counts'])}",
        f"- Area records checked: {result['area_count']:,}",
        f"- Areas inheriting a City rank: {result['inherited_count']:,}",
        f"- Direct verified Area matches: {result['direct_area_count']:,}",
        f"- Areas with invalid/non-City parents: {result['invalid_area_parent_count']:,}",
        f"- Source rows requiring review: {len(result['source_review']):,}",
        f"- Source rows not used by an unambiguous mapping: {len(result['source_unused']):,}",
        f"- Verified override checks passed: {sum(1 for row in result['override_audit'] if row['status'] == 'OVERRIDE_VALIDATED'):,}",
        f"- Preview rows (Level 3 City + Level 4 Area): {len(result['mapping_rows']):,}",
        "",
        "Numeric source-state values require the "
        "--numeric-state-is-location-id option and a valid Level 2 "
        "Location Master ID.",
        "",
        "VERIFIED_OVERRIDES entries document source ID, target Location ID, "
        "expected source/target names, target level, expected state, "
        "and mapping method.",
        "",
        "Atmakur, Amli, and Silvassa overrides are validated against "
        "source/target records and state hierarchy before use.",
        "",
        "NULL proposals remain in audit/mapping output but are excluded "
        "from cleaned-master updates. Unmatched or ambiguous records "
        "must not clear existing master ranks.",
        "",
        "This run does not modify PostgreSQL unless "
        "--write-mapping-table and/or --update-master are supplied.",
    ]

    (
        outdir / "city_rank_mapping_summary.md"
    ).write_text(
        "\n".join(summary) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Database writes
# ---------------------------------------------------------------------------

def write_database(
    conn,
    result: Dict[str, Any],
    schema: str,
    mapping_table: str,
    update_master: bool,
    master_table: str,
) -> Tuple[int, int]:

    for identifier in (
        schema,
        mapping_table,
        master_table,
    ):
        if not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*",
            identifier,
        ):
            raise MappingError(
                f"Unsupported SQL identifier: {identifier!r}"
            )

    columns = (
        "location_id",
        "location_uuid",
        "location_level",
        "location_type",
        "state_name",
        "location_name",
        "city_rank",
        "source_id",
        "source_state_name",
        "source_city_name",
        "source_rank",
        "source_row_count",
        "match_method",
        "mapping_status",
    )

    updated = 0

    with conn.transaction():
        with conn.cursor() as cur:

            cur.execute(
                f'CREATE TABLE IF NOT EXISTS "{schema}"."{mapping_table}" ('
                "location_id BIGINT PRIMARY KEY, "
                "location_uuid TEXT, "
                "location_level SMALLINT NOT NULL, "
                "location_type TEXT, "
                "state_name TEXT, "
                "location_name TEXT NOT NULL, "
                "city_rank INTEGER, "
                "source_id BIGINT, "
                "source_state_name TEXT, "
                "source_city_name TEXT, "
                "source_rank INTEGER, "
                "source_row_count INTEGER NOT NULL DEFAULT 0, "
                "match_method TEXT, "
                "mapping_status TEXT NOT NULL, "
                "mapped_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )

            cur.execute(
                f'TRUNCATE TABLE "{schema}"."{mapping_table}"'
            )

            copy_sql = (
                f'COPY "{schema}"."{mapping_table}" '
                f'({", ".join(columns)}) FROM STDIN'
            )

            with cur.copy(copy_sql) as copy:
                for row in result["mapping_rows"]:
                    copy.write_row(
                        tuple(
                            row.get(column)
                            for column in columns
                        )
                    )

            if update_master:
                cur.execute(
                    "CREATE TEMP TABLE city_rank_update_stage ("
                    "location_id BIGINT PRIMARY KEY, "
                    "city_rank INTEGER"
                    ") ON COMMIT DROP"
                )

                safe_updates = non_null_rank_updates(
                    result["rank_updates"]
                )

                with cur.copy(
                    "COPY city_rank_update_stage "
                    "(location_id, city_rank) FROM STDIN"
                ) as copy:
                    for location_id, rank in safe_updates.items():
                        copy.write_row(
                            (location_id, rank)
                        )

                cur.execute(
                    f'UPDATE "{schema}"."{master_table}" '
                    "m SET city_rank = s.city_rank "
                    "FROM city_rank_update_stage s "
                    "WHERE m.id = s.location_id "
                    "AND s.city_rank IS NOT NULL "
                    "AND m.city_rank IS DISTINCT FROM s.city_rank"
                )

                updated = cur.rowcount

    return updated, len(result["mapping_rows"])


# ---------------------------------------------------------------------------
# Command-line interface
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--host",
        default=os.getenv("PGHOST", "127.0.0.1"),
    )

    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("PGPORT", "15432")),
    )

    parser.add_argument(
        "--database",
        default=os.getenv("PGDATABASE", "testpostgrey"),
    )

    parser.add_argument(
        "--user",
        default=os.getenv("PGUSER", "team_dev"),
    )

    parser.add_argument(
        "--schema",
        default="public",
    )

    parser.add_argument(
        "--locations-table",
        default="cleaned_location_master",
    )

    parser.add_argument(
        "--ranks-table",
        default="Top_cities_rank",
    )

    parser.add_argument(
        "--mapping-table",
        default="mapped_city_ranks",
    )

    parser.add_argument(
        "--connect-timeout",
        type=int,
        default=20,
    )

    parser.add_argument(
        "--output-dir",
        default="outputs/city_rank_mapping_db",
    )

    parser.add_argument(
        "--numeric-state-is-location-id",
        action="store_true",
        help=(
            "Treat numeric state_name values as Level 2 Location Master IDs; "
            "only use this option when verified."
        ),
    )

    parser.add_argument(
        "--write-mapping-table",
        action="store_true",
        help="Create/refresh the separate mapped_city_ranks table.",
    )

    parser.add_argument(
        "--update-master",
        action="store_true",
        help=(
            "Also update city_rank on Level 3 City and Level 4 Area "
            "rows. Requires --write-mapping-table."
        ),
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.update_master and not args.write_mapping_table:
        print(
            "ERROR: --update-master requires --write-mapping-table.",
            file=sys.stderr,
        )
        return 2

    try:
        conn = connect_db(args)

        try:
            print(
                f"Connected to {args.database} as {args.user} "
                f"via {args.host}:{args.port}."
            )

            locations, rank_rows = read_tables(
                conn,
                args.schema,
                args.locations_table,
                args.ranks_table,
            )

            conn.commit()

            result = map_records(
                locations,
                rank_rows,
                numeric_state_is_location_id=args.numeric_state_is_location_id,
            )

            output_dir = Path(
                args.output_dir
            ).resolve()

            write_outputs(
                output_dir,
                result,
                len(locations),
                len(rank_rows),
            )

            print("\nDRY-RUN MAPPING SUMMARY")
            print(f"  Locations read: {len(locations):,}")
            print(f"  Ranking rows read: {len(rank_rows):,}")
            print(f"  Cities mapped: {result['mapped_city_count']:,}")
            print(
                f"  City statuses: {dict(result['city_status_counts'])}"
            )
            print(
                f"  Areas inherited: {result['inherited_count']:,} / "
                f"{result['area_count']:,}"
            )
            print(
                f"  Direct verified Area matches: "
                f"{result['direct_area_count']:,}"
            )
            print(
                f"  Invalid Area parents: "
                f"{result['invalid_area_parent_count']:,}"
            )
            print(
                f"  Source rows requiring review: "
                f"{len(result['source_review']):,}"
            )
            print(f"  Output folder: {output_dir}")

            if not args.write_mapping_table:
                print(
                    "\nDRY RUN ONLY: PostgreSQL was not modified."
                )
                return 0

            action = (
                "UPDATE"
                if args.update_master
                else "WRITE"
            )

            if args.update_master:
                message = (
                    "This will refresh the mapping table and update "
                    "city_rank in the cleaned master."
                )
            else:
                message = (
                    "This will create/refresh only the separate "
                    "mapped_city_ranks table; the cleaned master "
                    "remains unchanged."
                )

            print("\n" + message)

            typed = input(
                f"Type {action} to continue: "
            ).strip()

            if typed != action:
                print(
                    "Cancelled. PostgreSQL was not modified."
                )
                return 0

            updated, mapping_count = write_database(
                conn,
                result,
                args.schema,
                args.mapping_table,
                args.update_master,
                args.locations_table,
            )

            print(
                f"\nMapping table {args.schema}.{args.mapping_table}: "
                f"{mapping_count:,} rows written."
            )

            if args.update_master:
                print(
                    f"cleaned master city_rank rows updated: "
                    f"{updated:,}."
                )
            else:
                print(
                    "The cleaned master table was not updated."
                )

            return 0

        finally:
            conn.close()

    except Exception as exc:
        print(
            f"ERROR: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
