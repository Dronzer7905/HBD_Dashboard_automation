import hashlib
import json
import os
import re
import time
import psycopg2
from psycopg2.extras import execute_batch

from services.location_governance_service import (
    PLACEHOLDER_TOKENS,
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
    is_placeholder as gov_is_placeholder,
)

DST_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DST_URL.startswith("postgresql+psycopg2://"):
    DST_URL = DST_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

def _is_placeholder(val) -> bool:
    """Return True if value is a literal NA/N/A/null/unknown/placeholder string."""
    if val is None:
        return False
    return str(val).strip().lower() in PLACEHOLDER_TOKENS


def _clean_field(val, max_len=None):
    """Strip whitespace/control chars and reject placeholder tokens by returning None."""
    return clean_location_token(val, max_len=max_len or 500)


def _is_valid_phone(phone) -> bool:
    """Validate that a cleaned phone string has 7-15 digits."""
    if not phone:
        return False
    digits = re.sub(r"\D", "", str(phone))
    return 7 <= len(digits) <= 15


def _clean_lat_lng(lat, lng):
    """Validate latitude (-90..90) and longitude (-180..180); return (None, None) if invalid."""
    if _is_placeholder(lat) or _is_placeholder(lng) or lat is None or lng is None:
        return None, None
    try:
        lat_f = float(str(lat).strip())
        lng_f = float(str(lng).strip())
        if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0 and not (lat_f == 0.0 and lng_f == 0.0):
            return str(lat_f), str(lng_f)
    except (TypeError, ValueError):
        pass
    return None, None


def slugify(text):
    if not text:
        return "store"
    text = re.sub(r"[^\w\s-]", "", str(text).lower()).strip()
    return re.sub(r"[-\s]+", "-", text)[:150] or "store"


def run_dry_run_validation(sample_size=10000):
    start_time = time.time()
    print("[1/5] Connecting to testpostgrey and loading memory caches...")
    conn = psycopg2.connect(DST_URL)
    conn.autocommit = True
    cur = conn.cursor()

    # In-memory city lookup
    cur.execute("SELECT id, state_id, LOWER(city_name), city_slug FROM ref_cha.cities;")
    city_cache = {}
    for cid, sid, cname, cslug in cur.fetchall():
        if cname:
            city_cache[cname.strip()] = (cid, sid, cslug)
        if cslug:
            city_cache[cslug.strip()] = (cid, sid, cslug)

    # In-memory category crosswalk lookup
    cur.execute("""
        SELECT raw_category_string, cha_category_id, cha_category_name, confidence_score
        FROM ref_cha.category_crosswalk;
    """)
    cat_cache = {}
    for raw, cid, cname, score in cur.fetchall():
        if raw:
            cat_cache[raw.strip()] = (cid, cname, score)

    # In-memory existing pages lookup (by db_primary_id)
    cur.execute("SELECT db_primary_id FROM ref_cha.existing_pages WHERE db_primary_id IS NOT NULL;")
    existing_pages_cache = set(str(r[0]).strip() for r in cur.fetchall())

    print(f"      Loaded {len(city_cache):,} cities, {len(cat_cache):,} category mappings, {len(existing_pages_cache):,} existing page IDs.")

    print(f"[2/5] Sampling {sample_size:,} records from item_data...")
    cur.execute(f"""
        SELECT "ID", name, category, city, state, area, address, phone_no_1, pincode, email, facebook_url, latitude, longitude
        FROM public.item_data
        WHERE name IS NOT NULL AND name != ''
        ORDER BY "ID"
        LIMIT {int(sample_size)};
    """)
    records = cur.fetchall()

    print("[3/5] Validating records against CityHangaround constraints...")
    staged_rows = []
    summary = {
        "total_processed": len(records),
        "valid_ready_to_sync": 0,
        "already_exists_in_cha": 0,
        "placeholder_na_detected": 0,
        "missing_required_field": 0,
        "category_unresolved": 0,
        "city_unresolved": 0,
    }

    # Reset staged_pages for fresh sample
    cur.execute("TRUNCATE TABLE gold_mart.staged_pages;")

    for row in records:
        (
            raw_id, raw_name, raw_cat, raw_city, raw_state, raw_area,
            raw_addr, raw_phone, raw_pin, raw_email, raw_fb, raw_lat, raw_lng
        ) = row
        str_id = str(raw_id).strip()

        # Detect literal NA/placeholder on mandatory fields before cleaning
        na_required_fields = []
        for fname, rval in (
            ("title", raw_name),
            ("phone", raw_phone),
            ("address", raw_addr),
            ("category", raw_cat),
            ("city", raw_city),
        ):
            if rval is not None and str(rval).strip() != "" and _is_placeholder(rval):
                na_required_fields.append(fname)

        title = _clean_field(raw_name, 250)
        clean_addr = _clean_field(raw_addr, 500)
        clean_phone = _clean_field(raw_phone, 100)
        clean_pin = _clean_field(raw_pin, 20)
        clean_email = _clean_field(raw_email, 250)
        clean_website = _clean_field(raw_fb, 250)
        lat_clean, lng_clean = _clean_lat_lng(raw_lat, raw_lng)

        # Resolve category
        cat_info = cat_cache.get(str(raw_cat).strip()) if raw_cat and not _is_placeholder(raw_cat) else None
        if not cat_info or not cat_info[0] or (cat_info[2] or 0) < 80:
            cid = None
            cname = None
        else:
            cid = cat_info[0]
            cname = cat_info[1]

        # Resolve city
        city_norm = str(raw_city).strip().lower() if raw_city and not _is_placeholder(raw_city) else ""
        city_info = city_cache.get(city_norm)
        if not city_info:
            city_id = None
            state_id = None
            city_slug = "india"
        else:
            city_id = city_info[0]
            state_id = city_info[1]
            city_slug = city_info[2] or "india"

        # Validation precedence
        missing_req = []
        if not title:
            missing_req.append("title")
        if not _is_valid_phone(clean_phone):
            missing_req.append("phone_no_1")
        if not clean_addr:
            missing_req.append("address")

        if str_id in existing_pages_cache:
            summary["already_exists_in_cha"] += 1
            val_status = "ALREADY_IN_CHA"
            val_note = "Record already exists in CityHangaround database"
        elif na_required_fields:
            summary["placeholder_na_detected"] += 1
            val_status = "PLACEHOLDER_NA_DETECTED"
            val_note = f"Literal placeholder/NA detected in required field(s): {', '.join(na_required_fields)}"
        elif missing_req:
            summary["missing_required_field"] += 1
            val_status = "MISSING_REQUIRED_FIELD"
            val_note = f"Missing or invalid required field(s): {', '.join(missing_req)}"
        elif cid is None:
            summary["category_unresolved"] += 1
            val_status = "CATEGORY_UNRESOLVED"
            val_note = f"Category '{raw_cat}' has no high-confidence mapping in CityHangaround"
        elif city_id is None or state_id is None:
            summary["city_unresolved"] += 1
            val_status = "CITY_UNRESOLVED"
            val_note = f"City '{raw_city}' not found in CityHangaround cities"
        else:
            val_status = "VALID"
            val_note = "Passed pre-flight validation"
            summary["valid_ready_to_sync"] += 1

        hash_suffix = hashlib.md5(str_id.encode()).hexdigest()[:6]
        item_slug = f"{slugify(title or 'store')}-{city_slug}-{hash_suffix}"

        staged_rows.append((
            str_id,
            str_id,
            title or "Untitled",
            None,
            item_slug,
            "business",
            cid,
            cname,
            101,
            state_id,
            city_id,
            None,
            clean_addr,
            clean_pin,
            clean_phone,
            clean_email,
            clean_website,
            lat_clean,
            lng_clean,
            2,  # item_status = Published (matches CityHangaround public.pages)
            val_status,
            val_note,
            "PENDING",
        ))

    print(f"[4/5] Staging {len(staged_rows):,} rows into gold_mart.staged_pages...")
    insert_sql = """
        INSERT INTO gold_mart.staged_pages (
            source_id, db_primary_id, title, subtitle, item_slug, page_type,
            category_id, category_name, country_id, state_id, city_id, area_id,
            address, postal_code, phone_number, email, website, lat, lng,
            item_status, validation_status, validation_notes, sync_status
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        );
    """
    execute_batch(cur, insert_sql, staged_rows, page_size=1000)

    cur.execute("""
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, finished_at, summary_json
        ) VALUES (
            'PRE_FLIGHT_DRY_RUN_SAMPLE', 'pages', %s, %s, 0, 0, 'VALIDATED_DRY_RUN', NOW(), %s
        );
    """, (summary["total_processed"], summary["valid_ready_to_sync"], json.dumps(summary)))

    elapsed = round(time.time() - start_time, 2)
    print("\n" + "=" * 50)
    print(" PRE-FLIGHT DRY-RUN VALIDATION REPORT")
    print("=" * 50)
    print(f"Total Listings Processed:        {summary['total_processed']:,}")
    print(f"100% Valid & Ready to Sync:      {summary['valid_ready_to_sync']:,}")
    print(f"Already in CityHangaround:       {summary['already_exists_in_cha']:,}")
    print(f"Quarantined - NA Placeholders:   {summary['placeholder_na_detected']:,}")
    print(f"Quarantined - Missing Required:  {summary['missing_required_field']:,}")
    print(f"Quarantined - City Unresolved:   {summary['city_unresolved']:,}")
    print(f"Quarantined - Category Pending:  {summary['category_unresolved']:,}")
    print(f"Execution Duration:              {elapsed}s")
    print("Zero writes were performed on CityHangaround DB.")
    print("=" * 50)

    conn.close()
    return summary


def stage_verified_gold_queue(sample_size=10000):
    """Rebuild gold_mart.staged_pages from current SYNC_READY_FULL & LOC_VERIFIED_COMPLETE listings."""
    start_time = time.time()
    conn = psycopg2.connect(DST_URL)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("SELECT LOWER(item_slug) FROM ref_cha.existing_pages WHERE item_slug IS NOT NULL;")
    used_slugs = {str(r[0]).strip() for r in cur.fetchall() if r[0]}
    cur.execute("SELECT LOWER(item_slug) FROM gold_mart.synced_pages WHERE item_slug IS NOT NULL;")
    used_slugs.update(str(r[0]).strip() for r in cur.fetchall() if r[0])

    cur.execute("""
        SELECT
            lm.primary_source_id,
            lm.business_name,
            lm.cha_category_id,
            lm.cha_category_name,
            lm.cha_state_id,
            lm.cha_city_id,
            lm.cha_area_id,
            lm.area,
            lm.city,
            lm.state,
            lm.cleaned_address,
            lm.pincode,
            lm.cleaned_phone,
            lm.email,
            lm.website_url,
            lm.latitude,
            lm.longitude
        FROM gold_mart.listing_master lm
        LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
        LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text
        WHERE lm.readiness_status = 'SYNC_READY_FULL'
          AND lm.location_status = 'LOC_VERIFIED_COMPLETE'
          AND lm.cha_location_id IS NOT NULL
          AND lm.cha_area_id IS NOT NULL
          AND lm.cha_city_id IS NOT NULL
          AND lm.cha_state_id IS NOT NULL
          AND lm.cha_category_id IS NOT NULL
          AND sp.source_id IS NULL
          AND ep.db_primary_id IS NULL
        ORDER BY lm.has_valid_geo DESC, (lm.pin_status = 'PIN_VERIFIED') DESC, lm.master_listing_id ASC
        LIMIT %s;
    """, (int(sample_size),))
    records = cur.fetchall()

    cur.execute("TRUNCATE TABLE gold_mart.staged_pages;")
    staged_rows = []
    for row in records:
        (
            src_id, bname, cat_id, cat_name, st_id, ct_id, ar_id,
            area_name, city_name, state_name, addr, pin, phone, email, web, lat, lng
        ) = row
        title = _clean_field(bname, 250)
        clean_addr = _clean_field(addr, 500)
        clean_phone = _clean_field(phone, 100)
        clean_pin = clean_pincode(pin)
        clean_email = _clean_field(email, 250)
        clean_website = _clean_field(web, 250)
        lat_clean, lng_clean = _clean_lat_lng(lat, lng)
        if not title or not clean_addr or not _is_valid_phone(clean_phone):
            continue
        item_slug = build_clean_listing_slug(title, area_name, city_name, state_name, used_slugs)
        staged_rows.append((
            str(src_id),
            str(src_id),
            title,
            None,
            item_slug,
            "business",
            cat_id,
            cat_name,
            101,
            st_id,
            ct_id,
            ar_id,
            clean_addr,
            clean_pin,
            clean_phone,
            clean_email,
            clean_website,
            lat_clean,
            lng_clean,
            2,
            "VALID",
            "Verified Gold SYNC_READY_FULL & LOC_VERIFIED_COMPLETE",
            "PENDING",
        ))

    insert_sql = """
        INSERT INTO gold_mart.staged_pages (
            source_id, db_primary_id, title, subtitle, item_slug, page_type,
            category_id, category_name, country_id, state_id, city_id, area_id,
            address, postal_code, phone_number, email, website, lat, lng,
            item_status, validation_status, validation_notes, sync_status
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        );
    """
    if staged_rows:
        execute_batch(cur, insert_sql, staged_rows, page_size=1000)

    summary = {
        "total_processed": len(records),
        "valid_ready_to_sync": len(staged_rows),
        "placeholder_na_detected": 0,
        "missing_required_field": 0,
        "duration_seconds": round(time.time() - start_time, 2),
    }
    conn.close()
    print(f"[STAGED QUEUE] Rebuilt gold_mart.staged_pages from Gold: {len(staged_rows):,} clean rows in {summary['duration_seconds']}s")
    return summary


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["gold", "item_data"], default="gold")
    parser.add_argument("--limit", type=int, default=10000)
    args = parser.parse_args()
    if args.source == "item_data":
        run_dry_run_validation(args.limit)
    else:
        stage_verified_gold_queue(args.limit)
