import psycopg2
from psycopg2.extras import execute_batch
import re
import hashlib
import time

import os
DST_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")

def slugify(text):
    if not text:
        return "store"
    text = re.sub(r'[^\w\s-]', '', str(text).lower()).strip()
    return re.sub(r'[-\s]+', '-', text)[:150]

def run_dry_run_validation(sample_size=10000):
    start_time = time.time()
    print(f"[1/5] Connecting to testpostgrey and loading memory caches...")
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
        LIMIT {sample_size};
    """)
    records = cur.fetchall()

    print("[3/5] Validating records against CityHangaround constraints...")
    staged_rows = []
    summary = {
        "total_processed": len(records),
        "valid_ready_to_sync": 0,
        "already_exists_in_cha": 0,
        "category_unresolved": 0,
        "city_unresolved": 0,
    }

    # Reset staged_pages for fresh sample
    cur.execute("TRUNCATE TABLE gold_mart.staged_pages;")

    for row in records:
        raw_id, raw_name, raw_cat, raw_city, raw_state, raw_area, raw_addr, raw_phone, raw_pin, raw_email, raw_fb, raw_lat, raw_lng = row
        str_id = str(raw_id).strip()
        title = str(raw_name).strip()[:250]
        
        # Check 1: Already in CityHangaround?
        if str_id in existing_pages_cache:
            summary["already_exists_in_cha"] += 1
            val_status = "ALREADY_IN_CHA"
            val_note = "Record already exists in CityHangaround database"
        else:
            val_status = "VALID"
            val_note = "Passed pre-flight validation"

        # Check 2: Category mapping
        cat_info = cat_cache.get(str(raw_cat).strip()) if raw_cat else None
        if not cat_info or not cat_info[0] or cat_info[2] < 80:
            if val_status == "VALID":
                val_status = "CATEGORY_UNRESOLVED"
                val_note = f"Category '{raw_cat}' has no high-confidence mapping in CityHangaround"
                summary["category_unresolved"] += 1
            cid = None
            cname = None
        else:
            cid = cat_info[0]
            cname = cat_info[1]

        # Check 3: City mapping
        city_norm = str(raw_city).strip().lower() if raw_city else ""
        city_info = city_cache.get(city_norm)
        if not city_info:
            if val_status == "VALID":
                val_status = "CITY_UNRESOLVED"
                val_note = f"City '{raw_city}' not found in CityHangaround cities"
                summary["city_unresolved"] += 1
            city_id = None
            state_id = None
            city_slug = "india"
        else:
            city_id = city_info[0]
            state_id = city_info[1]
            city_slug = city_info[2]

        if val_status == "VALID":
            summary["valid_ready_to_sync"] += 1

        # Deterministic unique slug
        hash_suffix = hashlib.md5(str_id.encode()).hexdigest()[:6]
        item_slug = f"{slugify(title)}-{city_slug}-{hash_suffix}"

        # Clean lat/lng
        lat_clean = str(raw_lat).strip() if raw_lat is not None else None
        lng_clean = str(raw_lng).strip() if raw_lng is not None else None

        staged_rows.append((
            str_id,
            str_id, # db_primary_id
            title,
            None,   # subtitle
            item_slug,
            'business',
            cid,
            cname,
            1,      # country_id (India)
            state_id,
            city_id,
            None,   # area_id
            str(raw_addr)[:500] if raw_addr else None,
            str(raw_pin)[:20] if raw_pin else None,
            str(raw_phone)[:100] if raw_phone else None,
            str(raw_email)[:250] if raw_email else None,
            str(raw_fb)[:250] if raw_fb else None, # website
            lat_clean,
            lng_clean,
            1,      # item_status = Active
            val_status,
            val_note,
            'PENDING'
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

    # Log in sync ledger
    import json
    cur.execute("""
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, finished_at, summary_json
        ) VALUES (
            'PRE_FLIGHT_DRY_RUN_SAMPLE', 'pages', %s, %s, 0, 0, 'VALIDATED_DRY_RUN', NOW(), %s
        );
    """, (summary["total_processed"], summary["valid_ready_to_sync"], json.dumps(summary)))

    elapsed = round(time.time() - start_time, 2)
    print("\n" + "="*50)
    print(" PRE-FLIGHT DRY-RUN VALIDATION REPORT")
    print("="*50)
    print(f"Total Listings Processed:       {summary['total_processed']:,}")
    print(f"100% Valid & Ready to Sync:     {summary['valid_ready_to_sync']:,} ({round(summary['valid_ready_to_sync']/summary['total_processed']*100, 1)}%)")
    print(f"Already in CityHangaround:      {summary['already_exists_in_cha']:,} (Deduplicated/Skipped)")
    print(f"Quarantined - City Unresolved:  {summary['city_unresolved']:,}")
    print(f"Quarantined - Category Pending: {summary['category_unresolved']:,}")
    print(f"Execution Duration:             {elapsed}s")
    print("Zero writes were performed on CityHangaround DB.")
    print("="*50)

    conn.close()

if __name__ == "__main__":
    run_dry_run_validation(10000)
