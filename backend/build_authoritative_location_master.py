"""
Build Authoritative Zero-Duplicate All-India Location Master (testpostgrey + optional CHA sync)
=================================================================================================
1. Applies sql/008_location_governance_master.sql in testpostgrey.
2. Mirrors CHA locations (294,233), location_migration_map (294,233), states, cities, areas.
3. Populates ref_cha.india_state_aliases & ref_cha.india_city_aliases (cleaning \r\n, 523 state-suffixed cities,
   and mapping Gurgaon/Gurugram, Bangalore/Bengaluru, Kalaburagi, Kota, etc. strictly scoped by state_id).
4. Ingests authoritative India Post data (indiapins 165,627 records / 19,586 PINs + pypinindia taluk +
   GeoNames IN fallback coords) into ref_cha.india_post_pincodes.
5. Builds zero-duplicate ref_cha.location_master_canonical across all 36 States/UTs, 755+ Districts,
   14,185+ Cities, and 300k+ unique Areas/Localities.
6. Imports Shuchi's 1,893-row QA CSV into gold_mart.location_audit_issues.
7. Optionally (--sync-cha-locations) syncs missing clean districts, areas, and All-India PINs to CHA_URL.
"""

import argparse
import bz2
import csv
import io
import json
import os
import re
import sys
import time
import urllib.request
import zipfile
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
from services.location_governance_service import (
    CANONICAL_CITY_SYNONYMS,
    CANONICAL_STATE_DATA,
    clean_location_token,
    clean_pincode,
    clean_post_office_area,
    normalize_state,
    slugify_segment,
    strip_state_suffix,
)

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

CHA_URL = (
    os.getenv("CHA_URL")
    or "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
).replace("postgresql+psycopg2://", "postgresql://", 1)

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("DATABASE_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
).replace("postgresql+psycopg2://", "postgresql://", 1)

CACHE_DIR = os.path.join(os.path.dirname(__file__), "data_cache", "india_geo")
DEFAULT_QA_CSV = r"c:\Users\HoneyBeeDigital\Downloads\City_State_Area_Mismatch_All_Rows_QA_Refined.csv"

INDIAPINS_URL = "https://files.pythonhosted.org/packages/00/fe/6a5333b0f6b90e851e428d18cf1d29726eaec6815387658985ab4d669d78/indiapins-1.1.0-py3-none-any.whl"
PYPININDIA_URL = "https://files.pythonhosted.org/packages/9c/96/89668481c88afbbc8943240af6fdd37cee1ef7ce350b9a755aea1b58c747/pypinindia-0.1.15-py3-none-any.whl"
GEONAMES_IN_URL = "https://download.geonames.org/export/zip/IN.zip"


def ensure_cached_file(filename: str, url: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    # Reuse scratch downloads if already present to save bandwidth
    scratch_alt = os.path.join(
        r"C:\Users\HoneyBeeDigital\.gemini\antigravity\brain\d2312ff9-92ed-48db-a4ed-e529f6392a5e\scratch",
        filename,
    )
    target = os.path.join(CACHE_DIR, filename)
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target
    if os.path.exists(scratch_alt) and os.path.getsize(scratch_alt) > 0:
        with open(scratch_alt, "rb") as src, open(target, "wb") as dst:
            dst.write(src.read())
        return target
    print(f"[CACHE] Downloading {url} -> {target}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as resp, open(target, "wb") as out:
        out.write(resp.read())
    return target


def bulk_copy_rows(cur, table: str, columns: List[str], rows: List[Tuple[Any, ...]]) -> int:
    """Fast single-roundtrip PostgreSQL COPY FROM STDIN (CSV) — handles 300k+ rows in < 2s over SSH tunnel."""
    if not rows:
        return 0
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for r in rows:
        writer.writerow(["__PG_NULL__" if v is None else v for v in r])
    buf.seek(0)
    col_list = ", ".join(columns)
    cur.copy_expert(f"COPY {table} ({col_list}) FROM STDIN WITH (FORMAT CSV, NULL '__PG_NULL__')", buf)
    return len(rows)


def run_schema_migration(dash_cur) -> None:
    sql_path = os.path.join(os.path.dirname(__file__), "sql", "008_location_governance_master.sql")
    with open(sql_path, "r", encoding="utf-8") as f:
        dash_cur.execute(f.read())


def mirror_cha_locations(cha_cur, dash_cur) -> Tuple[dict, dict, dict, dict]:
    """Mirror live CHA states, cities, areas, locations, and migration_map into testpostgrey ref_cha."""
    t0 = time.time()

    # 1. States
    cha_cur.execute("SELECT id, country_id, state_name FROM public.states ORDER BY id;")
    states_rows = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.states;")
    bulk_copy_rows(dash_cur, "ref_cha.states", ["id", "country_id", "state_name"], states_rows)

    # 2. Cities
    cha_cur.execute("SELECT id, state_id, city_name, city_slug FROM public.cities ORDER BY id;")
    cities_rows = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.cities;")
    bulk_copy_rows(dash_cur, "ref_cha.cities", ["id", "state_id", "city_name", "city_slug"], cities_rows)

    # 3. Areas
    cha_cur.execute("SELECT id, city_id, area_name, area_slug FROM public.areas ORDER BY id;")
    areas_rows = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.areas;")
    bulk_copy_rows(dash_cur, "ref_cha.areas", ["id", "city_id", "area_name", "area_slug"], areas_rows)

    # 4. Unified locations
    cha_cur.execute("""
        SELECT id, parent_id, location_type, name, short_name, slug, postal_code, latitude, longitude, status
        FROM public.locations ORDER BY id;
    """)
    loc_rows = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.locations;")
    bulk_copy_rows(
        dash_cur,
        "ref_cha.locations",
        ["id", "parent_id", "location_type", "name", "short_name", "slug", "postal_code", "latitude", "longitude", "status"],
        loc_rows,
    )

    # 5. Migration map
    cha_cur.execute("SELECT id, source_table, source_id, location_id FROM public.location_migration_map ORDER BY id;")
    mig_rows = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.location_migration_map;")
    bulk_copy_rows(
        dash_cur,
        "ref_cha.location_migration_map",
        ["id", "source_table", "source_id", "location_id"],
        mig_rows,
    )

    print(
        f"[1/6] Mirrored CHA hierarchy: states={len(states_rows)}, cities={len(cities_rows):,}, "
        f"areas={len(areas_rows):,}, locations={len(loc_rows):,}, mig_map={len(mig_rows):,} ({time.time()-t0:.1f}s)",
        flush=True,
    )
    state_by_id = {r[0]: r[2] for r in states_rows}
    area_mig_map = {r[2]: r[3] for r in mig_rows if r[1] == "areas"}
    return state_by_id, {r[0]: (r[1], r[2], r[3]) for r in cities_rows}, areas_rows, area_mig_map


def populate_aliases(dash_cur, state_by_id: dict, city_by_id: dict) -> Dict[Tuple[int, str], Tuple[int, str]]:
    """Populate ref_cha.india_state_aliases and ref_cha.india_city_aliases, returning (state_id, alias_city_key) -> (cha_city_id, clean_city_name)."""
    # States
    state_rows = []
    for canon, code, cha_id, is_ut, aliases in CANONICAL_STATE_DATA:
        for a in aliases:
            state_rows.append((a.lower().strip(), canon, code, cha_id, is_ut))
        state_rows.append((canon.lower().strip(), canon, code, cha_id, is_ut))
    dash_cur.execute("TRUNCATE TABLE ref_cha.india_state_aliases;")
    execute_values(
        dash_cur,
        """INSERT INTO ref_cha.india_state_aliases (alias_key, canonical_state, state_code, cha_state_id, is_ut)
           VALUES %s ON CONFLICT (alias_key) DO NOTHING""",
        list({r[0]: r for r in state_rows}.values()),
    )

    # Cities: index by (cha_state_id, clean_city_lower) -> best (cha_city_id, canonical_city_name)
    city_map: Dict[Tuple[int, str], Tuple[int, str]] = {}
    alias_inserts: Dict[Tuple[int, str], Tuple[int, str, str, int, str]] = {}

    # Track Chandigarh/Ladakh special city re-parenting metadata for lookup fallback
    sorted_cities = sorted(city_by_id.items(), key=lambda kv: kv[0])
    # First register exact cleaned CHA cities (excluding numeric/2-char noise or trailing \r\n artifacts)
    for cid, (st_id, raw_cname, _slug) in sorted_cities:
        cleaned = clean_location_token(raw_cname, max_len=200)
        if not cleaned or len(cleaned) <= 2 or cleaned.isdigit():
            continue
        st_name = state_by_id.get(st_id, "")
        stripped = strip_state_suffix(cleaned, st_name)
        c_low = cleaned.lower()
        s_low = stripped.lower()

        if (st_id, c_low) not in city_map:
            city_map[(st_id, c_low)] = (cid, stripped)
        alias_inserts.setdefault((st_id, c_low), (st_id, c_low, stripped, cid, "CHA_EXACT"))

        if s_low and s_low != c_low:
            if (st_id, s_low) not in city_map:
                city_map[(st_id, s_low)] = (cid, stripped)
            alias_inserts.setdefault((st_id, s_low), (st_id, s_low, stripped, cid, "CHA_STRIP_STATE_SUFFIX"))

    # Add historical <-> modern Indian city synonyms scoped to matching state_id where present
    for (st_id, c_low), (cid, cname) in list(city_map.items()):
        canon = CANONICAL_CITY_SYNONYMS.get(c_low)
        if canon:
            canon_l = canon.lower()
            if (st_id, canon_l) not in city_map:
                city_map[(st_id, canon_l)] = (cid, canon)
            alias_inserts.setdefault((st_id, canon_l), (st_id, canon_l, canon, cid, "MODERN_ALIAS"))

    # Reverse synonyms (e.g., if DB only has Gurugraon, map Gurugram -> Gurgaon id)
    for alias_k, canon_name in CANONICAL_CITY_SYNONYMS.items():
        canon_l = canon_name.lower()
        # Scan matching state entries
        for (st_id, existing_k), (cid, _) in list(city_map.items()):
            if existing_k == canon_l or existing_k == alias_k:
                for target_k in (alias_k, canon_l):
                    if (st_id, target_k) not in city_map:
                        city_map[(st_id, target_k)] = (cid, canon_name)
                    alias_inserts.setdefault((st_id, target_k), (st_id, target_k, canon_name, cid, "BIDIRECTIONAL_SYNONYM"))

    # Special UT correction: Ladakh Leh (4237) / Kargil (4276) / Ladakh (4164) are under J&K(10) in CHA;
    # alias them under Ladakh state_id=36 too so Ladakh queries resolve cleanly!
    ladakh_links = [(10, "leh"), (10, "kargil"), (10, "ladakh")]
    for old_st, ckey in ladakh_links:
        if (old_st, ckey) in city_map:
            cid, cname = city_map[(old_st, ckey)]
            city_map[(36, ckey)] = (cid, cname)
            alias_inserts[(36, ckey)] = (36, ckey, cname, cid, "LADAKH_UT_REMAP")

    dash_cur.execute("TRUNCATE TABLE ref_cha.india_city_aliases RESTART IDENTITY;")
    bulk_copy_rows(
        dash_cur,
        "ref_cha.india_city_aliases",
        ["cha_state_id", "alias_city_key", "canonical_city_name", "cha_city_id", "source_reason"],
        list(alias_inserts.values()),
    )
    print(f"[2/6] Built state aliases={len(state_rows)} and city aliases={len(alias_inserts):,}", flush=True)
    return city_map


def ingest_india_post_pincodes(dash_cur, city_map: dict) -> int:
    """Load indiapins (165,627, 2026) + pypinindia taluk + GeoNames IN lat/lng into ref_cha.india_post_pincodes."""
    t0 = time.time()
    ip_whl = ensure_cached_file("indiapins-1.1.0-py3-none-any.whl", INDIAPINS_URL)
    py_whl = ensure_cached_file("pypinindia-0.1.15-py3-none-any.whl", PYPININDIA_URL)
    geo_zip = ensure_cached_file("GeoNames_IN.zip", GEONAMES_IN_URL)

    # Index taluk & coords from pypinindia and GeoNames
    taluk_by_pin_office: Dict[Tuple[str, str], str] = {}
    with zipfile.ZipFile(py_whl) as z:
        with z.open("pypinindia/All_India_pincode_data.csv") as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace"))
            for r in reader:
                pin = clean_pincode(r.get("pincode"))
                off = clean_post_office_area(r.get("officename"))
                tlk = clean_location_token(r.get("taluk"))
                if pin and off and tlk and tlk.lower() not in ("na", "n.a."):
                    taluk_by_pin_office[(pin, off.lower())] = tlk

    geo_coords_by_pin: Dict[str, Tuple[float, float]] = {}
    with zipfile.ZipFile(geo_zip) as z:
        for line in z.read("IN.txt").decode("utf-8", errors="replace").splitlines():
            p = line.split("\t")
            if len(p) >= 11:
                pin = clean_pincode(p[1])
                try:
                    lat, lng = float(p[9]), float(p[10])
                    if pin and -90 <= lat <= 90 and -180 <= lng <= 180:
                        geo_coords_by_pin.setdefault(pin, (round(lat, 7), round(lng, 7)))
                except (TypeError, ValueError):
                    pass

    # Parse primary indiapins (Feb 2026, 165,627 records)
    records_dedup: Dict[Tuple[str, str, str, str], Tuple] = {}
    with zipfile.ZipFile(ip_whl) as z:
        raw_bz = z.read("indiapins/pins.json.bz2")
        for line in bz2.decompress(raw_bz).decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            pin = clean_pincode(r.get("Pincode"))
            off = clean_location_token(r.get("Name"), max_len=255)
            dist = clean_location_token(r.get("District"), max_len=150)
            st_info = normalize_state(r.get("State"))
            if not pin or not off or not dist or not st_info:
                continue
            canon_state, _, cha_state_id, _ = st_info
            area_clean = clean_post_office_area(off) or off
            tlk = taluk_by_pin_office.get((pin, area_clean.lower()))
            # Match CHA city via district or taluk under cha_state_id
            cha_city_id = None
            for cand in (dist.lower(), (tlk or "").lower()):
                if cand and (cha_state_id, cand) in city_map:
                    cha_city_id = city_map[(cha_state_id, cand)][0]
                    break
            lat = r.get("Latitude")
            lng = r.get("Longitude")
            try:
                lat_f = round(float(lat), 7) if lat not in (None, "", "NA") else None
                lng_f = round(float(lng), 7) if lng not in (None, "", "NA") else None
                if lat_f is not None and not (5.0 <= lat_f <= 38.5 and 67.0 <= (lng_f or 0) <= 98.0):
                    # Reject out-of-India outlier coordinates inside bundled file (like Leh 37.8/122.4!)
                    lat_f, lng_f = None, None
            except (TypeError, ValueError):
                lat_f, lng_f = None, None
            if (lat_f is None or lng_f is None) and pin in geo_coords_by_pin:
                lat_f, lng_f = geo_coords_by_pin[pin]

            k = (pin, off, dist.title(), canon_state)
            if k not in records_dedup:
                records_dedup[k] = (
                    pin,
                    off,
                    area_clean,
                    clean_location_token(r.get("BranchType"), 40),
                    clean_location_token(r.get("DeliveryStatus"), 40),
                    tlk,
                    dist.title(),
                    canon_state,
                    cha_state_id,
                    cha_city_id,
                    lat_f,
                    lng_f,
                    "indiapins_2026_02",
                )

    dash_cur.execute("TRUNCATE TABLE ref_cha.india_post_pincodes RESTART IDENTITY;")
    rows_to_insert = list(records_dedup.values())
    bulk_copy_rows(
        dash_cur,
        "ref_cha.india_post_pincodes",
        [
            "pincode", "office_name", "area_clean", "branch_type", "delivery_status",
            "taluk", "district", "state_name", "cha_state_id", "cha_city_id",
            "latitude", "longitude", "source_name",
        ],
        rows_to_insert,
    )
    print(f"[3/6] Ingested All-India Post PIN directory: {len(rows_to_insert):,} unique office-PIN rows in {time.time()-t0:.1f}s", flush=True)
    return len(rows_to_insert)


def build_canonical_location_master(dash_cur, state_by_id: dict, city_by_id: dict, areas_rows: list, area_mig_map: dict, city_map: dict) -> int:
    """
    Assemble zero-duplicate ref_cha.location_master_canonical uniting:
      1) CHA public.areas + cities + states + locations (highest provenance)
      2) Clean deduplicated Location_Master_India (adding areas not in CHA)
      3) Official India Post localities + missing districts (filling zero-area cities & Ladakh)
    Enforces STRICT uniqueness on (LOWER(state_name), LOWER(city_name), LOWER(area_name)).
    """
    t0 = time.time()

    # Pre-index unambiguous (cha_state_id, lower_area) -> pincode & coords from India Post
    dash_cur.execute("""
        SELECT
            cha_state_id,
            LOWER(area_clean) AS akey,
            MIN(pincode) AS pin,
            COUNT(DISTINCT pincode) AS pin_cnt,
            AVG(latitude)::numeric(10,7) AS lat,
            AVG(longitude)::numeric(10,7) AS lng
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL
        GROUP BY 1, 2;
    """)
    pin_by_state_area: Dict[Tuple[int, str], Tuple[Optional[str], Any, Any]] = {}
    for st_id, akey, pin, pcnt, lat, lng in dash_cur.fetchall():
        # Only attach PIN to an area automatically if all offices with that (state, area_name) share 1 unique PIN
        pin_by_state_area[(st_id, akey)] = (pin if pcnt == 1 else None, lat, lng)

    canonical: Dict[Tuple[str, str, str], Tuple] = {}

    # 1. CHA areas (deduped)
    for aid, cid, raw_aname, _aslug in areas_rows:
        if cid not in city_by_id:
            continue
        st_id, raw_cname, _cslug = city_by_id[cid]
        # Remap Leh/Kargil to Ladakh(36) in canonical master cleanly
        cname_clean = strip_state_suffix(clean_location_token(raw_cname, 200) or "", state_by_id.get(st_id, ""))
        if not cname_clean or len(cname_clean) <= 2 or cname_clean.isdigit():
            continue
        eff_st_id = 36 if (st_id == 10 and cname_clean.lower() in ("leh", "kargil", "ladakh")) else st_id
        st_info = normalize_state(state_by_id.get(eff_st_id))
        if not st_info:
            continue
        canon_state, st_code, _, _ = st_info
        aname = clean_location_token(raw_aname, 255)
        if not aname or len(aname) <= 1:
            continue

        k = (canon_state.lower(), cname_clean.lower(), aname.lower())
        if k in canonical:
            continue
        loc_id = area_mig_map.get(aid)
        pin_val, lat_val, lng_val = pin_by_state_area.get((eff_st_id, aname.lower()), (None, None, None))
        canonical[k] = (
            101, "India", eff_st_id, canon_state, st_code, cid, cname_clean, cname_clean,
            aid, loc_id, aname, pin_val, lat_val, lng_val, "CHA_AREAS_HIERARCHY", True
        )

    # 2. Deduplicated HBD Location_Master_India (clean OD/DN/Orissa/Pondicherry, remove 2,672 duplicates)
    dash_cur.execute('SELECT area_id, area_name, city_name, state_full_name FROM public."Location_Master_India";')
    for lmi_aid, raw_aname, raw_cname, raw_sname in dash_cur.fetchall():
        st_info = normalize_state(raw_sname)
        aname = clean_location_token(raw_aname, 255)
        cname = clean_location_token(raw_cname, 200)
        if not st_info or not aname or not cname:
            continue
        canon_state, st_code, st_id, _ = st_info
        cname_clean = strip_state_suffix(cname, canon_state)
        k = (canon_state.lower(), cname_clean.lower(), aname.lower())
        if k in canonical:
            continue
        cid_pair = city_map.get((st_id, cname_clean.lower()))
        cid = cid_pair[0] if cid_pair else None
        pin_val, lat_val, lng_val = pin_by_state_area.get((st_id, aname.lower()), (None, None, None))
        canonical[k] = (
            101, "India", st_id, canon_state, st_code, cid, cname_clean, cname_clean,
            None, None, aname, pin_val, lat_val, lng_val, "HBD_LMI_DEDUP", False
        )

    # 3. India Post PIN localities (adds Ladakh + 95 missing districts + post-office areas for 4,347 zero-area cities)
    dash_cur.execute("""
        SELECT DISTINCT ON (LOWER(state_name), LOWER(district), LOWER(area_clean))
            cha_state_id, state_name, district, cha_city_id, area_clean, pincode, latitude, longitude
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL
        ORDER BY LOWER(state_name), LOWER(district), LOWER(area_clean), pincode ASC;
    """)
    for st_id, st_name, dist_name, cha_cid, area_clean, pin, lat_val, lng_val in dash_cur.fetchall():
        st_info = normalize_state(st_name)
        if not st_info:
            continue
        canon_state, st_code, _, _ = st_info
        cname_clean = CANONICAL_CITY_SYNONYMS.get(dist_name.lower(), dist_name)
        k = (canon_state.lower(), cname_clean.lower(), area_clean.lower())
        if k in canonical:
            continue
        if not cha_cid:
            cid_pair = city_map.get((st_id, cname_clean.lower())) or city_map.get((st_id, dist_name.lower()))
            cha_cid = cid_pair[0] if cid_pair else None
        canonical[k] = (
            101, "India", st_id, canon_state, st_code, cha_cid, cname_clean, dist_name,
            None, None, area_clean, pin, lat_val, lng_val, "INDIA_POST_2026", False
        )

    # Also resolve final case-insensitive duplicates across differing capitalization if any
    final_rows: Dict[Tuple[str, str, str], Tuple] = {}
    for row in canonical.values():
        key = (row[3].lower(), row[6].lower(), row[10].lower())
        if key not in final_rows:
            final_rows[key] = row

    dash_cur.execute("TRUNCATE TABLE ref_cha.location_master_canonical RESTART IDENTITY;")
    bulk_copy_rows(
        dash_cur,
        "ref_cha.location_master_canonical",
        [
            "country_id", "country_name", "cha_state_id", "state_name", "state_code",
            "cha_city_id", "city_name", "district_name", "cha_area_id", "cha_location_id",
            "area_name", "verified_pincode", "latitude", "longitude", "source_provenance", "is_cha_backed",
        ],
        list(final_rows.values()),
    )
    print(f"[4/6] Built zero-duplicate location_master_canonical: {len(final_rows):,} rows in {time.time()-t0:.1f}s", flush=True)
    return len(final_rows)


def import_shuchi_qa_csv(dash_cur, csv_path: str, city_map: dict) -> int:
    """Import Shuchi's 1,893 mismatch QA clusters cleanly into gold_mart.location_audit_issues."""
    if not os.path.exists(csv_path):
        print(f"[5/6] QA CSV not found at {csv_path}, skipping import")
        return 0

    with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))

    inserts = []
    for r in rows:
        try:
            ext_id = int(float(r.get("source_row_id"))) if r.get("source_row_id") else None
        except ValueError:
            ext_id = None
        try:
            rec_cnt = int(float(r.get("record_count") or 1))
        except ValueError:
            rec_cnt = 1

        v_state = clean_location_token(r.get("verified_state"), 120)
        v_city = clean_location_token(r.get("verified_city"), 200)
        v_area = clean_location_token(r.get("verified_area"), 255)
        v_status = clean_location_token(r.get("verification_status"), 60) or ""
        m_type = clean_location_token(r.get("mismatch_type"), 60) or "UNKNOWN"

        unresolved = (
            (v_area and "UNVERIFIED" in v_area.upper())
            or (v_city and "UNVERIFIED" in v_city.upper())
            or (v_state and "UNVERIFIED" in v_state.upper())
            or v_status.upper() == "PARTIAL"
        )

        st_info = normalize_state(v_state) if v_state and "UNVERIFIED" not in v_state.upper() else None
        sug_st_id = st_info[2] if st_info else None
        sug_st_name = st_info[0] if st_info else None
        sug_cid = None
        if sug_st_id and v_city and "UNVERIFIED" not in v_city.upper():
            c_pair = city_map.get((sug_st_id, v_city.lower()))
            sug_cid = c_pair[0] if c_pair else None

        if m_type == "VALID" and not unresolved:
            res_status = "VALID_VERIFIED"
        elif unresolved:
            res_status = "REQUIRES_ADDRESS_EVIDENCE"
        else:
            res_status = "PENDING_REVIEW"

        inserts.append((
            ext_id,
            clean_location_token(r.get("source_db"), 40) or "Dashboard",
            clean_location_token(r.get("source_table"), 80) or "public.item_data",
            r.get("raw_area"),
            r.get("raw_city"),
            r.get("raw_state"),
            clean_location_token(r.get("pincode_normalized") or r.get("pincode"), 30),
            r.get("sample_listing_name"),
            rec_cnt,
            m_type,
            r.get("flagged_reason"),
            sug_st_name,
            None if (v_city and "UNVERIFIED" in v_city.upper()) else v_city,
            None if (v_area and "UNVERIFIED" in v_area.upper()) else v_area,
            clean_pincode(r.get("pincode_normalized") or r.get("pincode")),
            sug_st_id,
            sug_cid,
            v_status,
            r.get("verification_reference"),
            r.get("verification_notes"),
            clean_location_token(r.get("pincode_review"), 60),
            r.get("reviewer_note"),
            res_status,
        ))

    dash_cur.execute("DELETE FROM gold_mart.location_audit_issues WHERE external_source_row_id IS NOT NULL;")
    execute_values(
        dash_cur,
        """INSERT INTO gold_mart.location_audit_issues (
            external_source_row_id, source_db, source_table, raw_area, raw_city, raw_state,
            raw_pincode, sample_listing_name, record_count, mismatch_type, flagged_reason,
            suggested_state, suggested_city, suggested_area, suggested_pincode,
            suggested_cha_state_id, suggested_cha_city_id, verification_status,
            verification_reference, verification_notes, pincode_review, reviewer_note, resolution_status
        ) VALUES %s""",
        inserts,
        page_size=500,
    )
    print(f"[5/6] Imported Shuchi QA audit clusters into gold_mart.location_audit_issues: {len(inserts):,} rows")
    return len(inserts)


def sync_missing_locations_to_cha(dash_cur, cha_conn) -> dict:
    """Safely fix CHA newlines/Ladakh/missing India Post districts/pincode_master/missing areas & sync unified locations."""
    cha_cur = cha_conn.cursor()

    # 1. Clean trailing \r\n on CHA.public.cities ('Greater Noida\r\n' -> 'Greater Noida') & public.locations
    cha_cur.execute("""
        UPDATE public.cities
        SET city_name = TRIM(REGEXP_REPLACE(city_name, '[\r\n\t]+', '', 'g')),
            updated_at = NOW()
        WHERE city_name ~ '[\r\n\t]';
    """)
    cleaned_nl = cha_cur.rowcount
    cha_cur.execute("""
        UPDATE public.locations
        SET name = TRIM(REGEXP_REPLACE(name, '[\r\n\t]+', '', 'g')),
            updated_at = NOW()
        WHERE name ~ '[\r\n\t]';
    """)

    # 2. Re-parent Leh (4237), Kargil (4276), Ladakh (4164) from Jammu & Kashmir (10) -> Ladakh (36)
    cha_cur.execute("""
        UPDATE public.cities
        SET state_id = 36, city_state = 'Ladakh', updated_at = NOW()
        WHERE id IN (4237, 4276, 4164) AND state_id = 10;
    """)
    ladakh_reparented = cha_cur.rowcount
    cha_cur.execute("""
        UPDATE public.pages SET state_id = 36, updated_at = NOW()
        WHERE city_id IN (4237, 4276, 4164) AND state_id = 10;
    """)
    # Update parent_id in unified locations for Ladakh cities if mapped
    cha_cur.execute("""
        SELECT location_id FROM public.location_migration_map WHERE source_table = 'states' AND source_id = 36;
    """)
    ladakh_loc_row = cha_cur.fetchone()
    if ladakh_loc_row:
        cha_cur.execute("""
            UPDATE public.locations l
            SET parent_id = %s, updated_at = NOW()
            FROM public.location_migration_map mm
            WHERE mm.source_table = 'cities' AND mm.source_id IN (4237, 4276, 4164) AND l.id = mm.location_id;
        """, (ladakh_loc_row[0],))

    # 3. Populate CHA.public.pincode_master from ref_cha.india_post_pincodes (All India 164k+ records)
    dash_cur.execute("""
        SELECT pincode, LEFT(office_name, 250), LEFT(district, 150), LEFT(state_name, 120), cha_state_id, cha_city_id
        FROM ref_cha.india_post_pincodes
        ORDER BY pincode, id;
    """)
    all_pins = dash_cur.fetchall()

    cha_cur.execute("SELECT TRIM(pincode), COALESCE(locality,'') FROM public.pincode_master;")
    existing_pm = {(r[0], r[1].lower()) for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT setval('public.pincode_master_id_seq', COALESCE((SELECT MAX(id) FROM public.pincode_master), 0) + 1, false);")

    pm_dedup = {}
    for pin, off, dist, st_name, st_id, c_id in all_pins:
        key = (pin.strip(), off.strip().lower())
        if key not in existing_pm and key not in pm_dedup:
            pm_dedup[key] = (pin.strip(), off.strip(), dist, st_name, st_id, c_id, "indiapins_2026_02")

    pm_inserts = list(pm_dedup.values())
    if pm_inserts:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        for r in pm_inserts:
            w.writerow(["__PG_NULL__" if v is None else v for v in r])
        buf.seek(0)
        cha_cur.execute("""
            CREATE TEMP TABLE _tmp_pm_load (
                pincode VARCHAR, locality VARCHAR, district VARCHAR, state_name VARCHAR,
                state_id BIGINT, city_id BIGINT, source VARCHAR
            ) ON COMMIT DROP;
        """)
        cha_cur.copy_expert("COPY _tmp_pm_load FROM STDIN WITH (FORMAT CSV, NULL '__PG_NULL__')", buf)
        cha_cur.execute("""
            INSERT INTO public.pincode_master
                (pincode, locality, district, state_name, state_id, city_id, source, usage_count, created_at, updated_at)
            SELECT pincode, locality, district, state_name, state_id, city_id, source, 0, NOW(), NOW()
            FROM _tmp_pm_load
            ON CONFLICT (pincode, locality) DO NOTHING;
        """)
    pm_inserted_count = len(pm_inserts)

    # Preload location_migration_map + advance sequences
    cha_cur.execute("SELECT source_table, source_id, location_id FROM public.location_migration_map;")
    mig_map = {(r[0], r[1]): r[2] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT setval('public.cities_id_seq', COALESCE((SELECT MAX(id) FROM public.cities), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.areas_id_seq', COALESCE((SELECT MAX(id) FROM public.areas), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.locations_id_seq', COALESCE((SELECT MAX(id) FROM public.locations), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.location_migration_map_id_seq', COALESCE((SELECT MAX(id) FROM public.location_migration_map), 0) + 1, false);")

    # 4. Insert missing canonical India Post districts/cities into CHA.public.cities + public.locations + mig_map
    cha_cur.execute("SELECT state_id, LOWER(TRIM(city_name)), id FROM public.cities;")
    cha_city_keys = {(r[0], r[1]): r[2] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id, state_name FROM public.states;")
    valid_states = {r[0]: r[1] for r in cha_cur.fetchall()}

    dash_cur.execute("""
        SELECT DISTINCT cha_state_id, district, LOWER(district)
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL AND cha_city_id IS NULL;
    """)
    missing_dists = dash_cur.fetchall()
    added_cities = 0
    for st_id, dist_name, dist_low in missing_dists:
        if st_id not in valid_states or (st_id, dist_low) in cha_city_keys:
            continue
        pretty = dist_name.title()
        cslug = slugify_segment(pretty, 100) or f"city-{st_id}"
        cha_cur.execute("""
            INSERT INTO public.cities (state_id, city_name, city_slug, city_state, created_at, updated_at, is_approved)
            VALUES (%s, %s, %s, %s, NOW(), NOW(), 'Y')
            RETURNING id;
        """, (st_id, pretty, cslug, valid_states[st_id]))
        new_cid = cha_cur.fetchone()[0]
        cha_city_keys[(st_id, dist_low)] = new_cid

        st_loc_id = mig_map.get(("states", st_id))
        cha_cur.execute("""
            INSERT INTO public.locations (parent_id, location_type, name, short_name, slug, status, is_searchable, is_serviceable, created_at, updated_at)
            VALUES (%s, 'city', %s, %s, %s, 'Active', true, true, NOW(), NOW())
            RETURNING id;
        """, (st_loc_id, pretty, pretty, cslug))
        new_loc_id = cha_cur.fetchone()[0]
        cha_cur.execute("""
            INSERT INTO public.location_migration_map (source_table, source_id, location_id, created_at)
            VALUES ('cities', %s, %s, NOW());
        """, (new_cid, new_loc_id))
        mig_map[("cities", new_cid)] = new_loc_id
        added_cities += 1

    # 5. Backfill India Post localities for zero-area cities AND verified high-impact HBD urban localities missing in CHA
    cha_cur.execute("SELECT city_id, LOWER(TRIM(area_name)) FROM public.areas;")
    existing_cha_areas = {(r[0], r[1]) for r in cha_cur.fetchall()}

    cha_cur.execute("""
        SELECT c.id, c.state_id, LOWER(TRIM(c.city_name))
        FROM public.cities c
        LEFT JOIN public.areas a ON a.city_id = c.id
        WHERE a.id IS NULL;
    """)
    zero_area_cities = cha_cur.fetchall()
    dash_cur.execute("""
        SELECT DISTINCT cha_state_id, LOWER(district), area_clean
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL;
    """)
    areas_by_sd: Dict[Tuple[int, str], Set[str]] = defaultdict(set)
    for st_id, dlow, aclean in dash_cur.fetchall():
        if aclean and len(aclean) >= 2:
            areas_by_sd[(st_id, dlow)].add(aclean)

    areas_to_add: List[Tuple[int, str, str]] = []
    seen_new_areas: Set[Tuple[int, str]] = set()
    for cid, st_id, clow in zero_area_cities:
        for aname in sorted(areas_by_sd.get((st_id, clow), ())):
            alow = aname.strip().lower()
            if (cid, alow) not in existing_cha_areas and (cid, alow) not in seen_new_areas:
                seen_new_areas.add((cid, alow))
                areas_to_add.append((cid, aname[:200], slugify_segment(aname, 120) or "area"))

    # Also add missing urban localities present in Location_Master_India & actively referenced by >=3 HBD listings
    dash_cur.execute("""
        SELECT lm.cha_city_id, MIN(TRIM(lm.area)) AS area_clean
        FROM gold_mart.listing_master lm
        WHERE lm.location_status = 'LOC_MISSING_AREA'
          AND lm.cha_city_id IS NOT NULL
          AND lm.area IS NOT NULL
          AND LENGTH(TRIM(lm.area)) BETWEEN 3 AND 120
          AND lm.area !~* '(road|street|sector|marg|gali|lane|[0-9]{6})'
          AND EXISTS (
              SELECT 1 FROM ref_cha.location_master_canonical lmc
              WHERE lmc.cha_state_id = lm.cha_state_id
                AND LOWER(lmc.city_name) = LOWER(lm.city)
                AND LOWER(lmc.area_name) = LOWER(TRIM(lm.area))
          )
        GROUP BY lm.cha_city_id, LOWER(TRIM(lm.area))
        HAVING COUNT(*) >= 3;
    """)
    for cid, aname in dash_cur.fetchall():
        alow = aname.strip().lower()
        if (cid, alow) not in existing_cha_areas and (cid, alow) not in seen_new_areas:
            seen_new_areas.add((cid, alow))
            areas_to_add.append((cid, aname[:200], slugify_segment(aname, 120) or "area"))

    added_areas = 0
    if areas_to_add:
        buf_a = io.StringIO()
        wa = csv.writer(buf_a, lineterminator="\n")
        for cid, aname, aslug in areas_to_add:
            wa.writerow([cid, aname, aslug, mig_map.get(("cities", cid)) or "__PG_NULL__"])
        buf_a.seek(0)
        cha_cur.execute("""
            CREATE TEMP TABLE _tmp_areas_add (
                city_id BIGINT, area_name VARCHAR, area_slug VARCHAR, city_loc_id BIGINT
            ) ON COMMIT DROP;
        """)
        cha_cur.copy_expert("COPY _tmp_areas_add FROM STDIN WITH (FORMAT CSV, NULL '__PG_NULL__')", buf_a)
        cha_cur.execute("""
            WITH ins_area AS (
                INSERT INTO public.areas (city_id, area_name, area_slug, created_at, updated_at, is_approved)
                SELECT city_id, area_name, area_slug, NOW(), NOW(), 'Y'
                FROM _tmp_areas_add
                RETURNING id, city_id, area_name, area_slug
            ),
            ins_loc AS (
                INSERT INTO public.locations (parent_id, location_type, name, short_name, slug, status, is_searchable, is_serviceable, created_at, updated_at)
                SELECT
                    COALESCE((SELECT t.city_loc_id FROM _tmp_areas_add t WHERE t.city_id = ia.city_id AND t.area_name = ia.area_name LIMIT 1), NULL),
                    'area', ia.area_name, ia.area_name, ia.area_slug, 'Active', true, true, NOW(), NOW()
                FROM ins_area ia
                ORDER BY ia.id ASC
                RETURNING id, name, parent_id
            ),
            area_rank AS (
                SELECT id AS area_id, area_name, ROW_NUMBER() OVER (ORDER BY id) AS rn FROM ins_area
            ),
            loc_rank AS (
                SELECT id AS location_id, ROW_NUMBER() OVER (ORDER BY id) AS rn FROM ins_loc
            )
            INSERT INTO public.location_migration_map (source_table, source_id, location_id, created_at)
            SELECT 'areas', a.area_id, l.location_id, NOW()
            FROM area_rank a
            JOIN loc_rank l ON a.rn = l.rn;
        """)
        added_areas = len(areas_to_add)

    cha_conn.commit()
    summary = {
        "cleaned_city_newlines": cleaned_nl,
        "ladakh_cities_reparented": ladakh_reparented,
        "pincode_master_inserted": pm_inserted_count,
        "missing_districts_added_to_cities": added_cities,
        "new_areas_added_with_locations": added_areas,
    }
    print("[CHA SYNC]", summary, flush=True)
    return summary


def incremental_sync_ref_cha_delta(cha_cur, dash_cur) -> None:
    """Fast incremental refresh of changed/new CHA cities, areas, locations, and migration_map into ref_cha."""
    # Update Greater Noida & Ladakh cities cleanly in ref_cha.cities
    cha_cur.execute("""
        SELECT id, state_id, city_name, city_slug FROM public.cities
        WHERE id > COALESCE((SELECT 0), 0)
        ORDER BY id;
    """)
    all_cities = cha_cur.fetchall()
    dash_cur.execute("TRUNCATE TABLE ref_cha.cities;")
    bulk_copy_rows(dash_cur, "ref_cha.cities", ["id", "state_id", "city_name", "city_slug"], all_cities)

    # Incremental areas (> max ref_cha.areas.id)
    dash_cur.execute("SELECT COALESCE(MAX(id), 0) FROM ref_cha.areas;")
    max_aid = dash_cur.fetchone()[0]
    cha_cur.execute("SELECT id, city_id, area_name, area_slug FROM public.areas WHERE id > %s ORDER BY id;", (max_aid,))
    new_areas = cha_cur.fetchall()
    if new_areas:
        bulk_copy_rows(dash_cur, "ref_cha.areas", ["id", "city_id", "area_name", "area_slug"], new_areas)

    # Incremental locations (> max ref_cha.locations.id)
    dash_cur.execute("SELECT COALESCE(MAX(id), 0) FROM ref_cha.locations;")
    max_lid = dash_cur.fetchone()[0]
    cha_cur.execute("""
        SELECT id, parent_id, location_type, name, short_name, slug, postal_code, latitude, longitude, status
        FROM public.locations WHERE id > %s ORDER BY id;
    """, (max_lid,))
    new_locs = cha_cur.fetchall()
    if new_locs:
        bulk_copy_rows(
            dash_cur,
            "ref_cha.locations",
            ["id", "parent_id", "location_type", "name", "short_name", "slug", "postal_code", "latitude", "longitude", "status"],
            new_locs,
        )

    # Incremental location_migration_map (> max ref_cha.location_migration_map.id)
    dash_cur.execute("SELECT COALESCE(MAX(id), 0) FROM ref_cha.location_migration_map;")
    max_mid = dash_cur.fetchone()[0]
    cha_cur.execute("SELECT id, source_table, source_id, location_id FROM public.location_migration_map WHERE id > %s ORDER BY id;", (max_mid,))
    new_migs = cha_cur.fetchall()
    if new_migs:
        bulk_copy_rows(dash_cur, "ref_cha.location_migration_map", ["id", "source_table", "source_id", "location_id"], new_migs)

    print(f"[DELTA MIRROR] cities={len(all_cities):,}, new_areas={len(new_areas):,}, new_locs={len(new_locs):,}, new_migs={len(new_migs):,}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Build zero-duplicate All-India Location Master")
    parser.add_argument("--qa-csv", default=DEFAULT_QA_CSV, help="Path to Shuchi's QA Refined CSV")
    parser.add_argument("--sync-cha-locations", action="store_true", help="Also backfill missing states/cities/PINs/areas into cityhangaround DB")
    parser.add_argument("--sync-cha-only", action="store_true", help="Skip full local rebuild and run CHA backfill + fast delta mirror + alias rebuild")
    args = parser.parse_args()

    dash_conn = psycopg2.connect(DASH_URL)
    cha_conn = psycopg2.connect(CHA_URL)
    dash_cur = dash_conn.cursor()
    cha_cur = cha_conn.cursor()

    try:
        if not args.sync_cha_only:
            run_schema_migration(dash_cur)
            dash_conn.commit()

            state_by_id, city_by_id, areas_rows, area_mig_map = mirror_cha_locations(cha_cur, dash_cur)
            dash_conn.commit()

            city_map = populate_aliases(dash_cur, state_by_id, city_by_id)
            dash_conn.commit()

            ingest_india_post_pincodes(dash_cur, city_map)
            dash_conn.commit()

            build_canonical_location_master(dash_cur, state_by_id, city_by_id, areas_rows, area_mig_map, city_map)
            dash_conn.commit()

            import_shuchi_qa_csv(dash_cur, args.qa_csv, city_map)
            dash_conn.commit()

        if args.sync_cha_locations or args.sync_cha_only:
            sync_missing_locations_to_cha(dash_cur, cha_conn)
            incremental_sync_ref_cha_delta(cha_cur, dash_cur)
            dash_conn.commit()

            # Rebuild aliases cleanly with updated cities/areas
            dash_cur.execute("SELECT id, state_name FROM ref_cha.states;")
            state_by_id = dict(dash_cur.fetchall())
            dash_cur.execute("SELECT id, state_id, city_name, city_slug FROM ref_cha.cities;")
            city_by_id = {r[0]: (r[1], r[2], r[3]) for r in dash_cur.fetchall()}
            populate_aliases(dash_cur, state_by_id, city_by_id)
            dash_conn.commit()

        # Verify summary metrics
        dash_cur.execute("""
            SELECT
                COUNT(*),
                COUNT(DISTINCT state_name),
                COUNT(DISTINCT (state_name, city_name)),
                COUNT(*) FILTER (WHERE verified_pincode IS NOT NULL)
            FROM ref_cha.location_master_canonical;
        """)
        print("[6/6] Final ref_cha.location_master_canonical stats (total_rows, states, state_cities, with_pin):", dash_cur.fetchone())
    finally:
        cha_conn.close()
        dash_conn.close()


if __name__ == "__main__":
    main()
