import os
import re
import psycopg2
from psycopg2.extras import execute_batch, RealDictCursor
import hashlib
import json
import datetime

DEFAULT_CHA_URL = "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
DEFAULT_DASH_URL = "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"

CHA_URL = os.getenv("CHA_URL") or DEFAULT_CHA_URL
DASH_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI") or DEFAULT_DASH_URL
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

_PLACEHOLDER_VALUES = {'', 'na', 'n/a', 'null', 'none', 'nan', 'nat', '-', '--', 'nil'}


def _clean_sync_field(val, max_len=None):
    """Strip whitespace and convert literal NA/placeholder values to empty string."""
    s = str(val or '').strip()
    if s.lower() in _PLACEHOLDER_VALUES:
        return ''
    return s[:max_len] if max_len else s


def _is_valid_phone(val):
    digits = re.sub(r'\D', '', _clean_sync_field(val))
    return 7 <= len(digits) <= 15


def compute_listing_checksum(record):
    """
    Computes an MD5 checksum across all vital listing details after cleaning
    placeholder values so NA/None/whitespace differences never cause false diffs.
    """
    components = [
        _clean_sync_field(record.get("title")).lower(),
        _clean_sync_field(record.get("address")).lower(),
        _clean_sync_field(record.get("pincode") or record.get("postal_code")),
        _clean_sync_field(record.get("primary_phone") or record.get("phone_number") or record.get("phone_no_1")),
        _clean_sync_field(record.get("email") or record.get("item_email")).lower(),
        _clean_sync_field(record.get("website") or record.get("item_website")).lower(),
        _clean_sync_field(record.get("description")),
        _clean_sync_field(record.get("open_hours")),
        _clean_sync_field(record.get("category_id"))
    ]
    raw_str = "||".join(components)
    return hashlib.md5(raw_str.encode("utf-8")).hexdigest()

def setup_two_way_sync_tables():
    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = True
    dash_cur = dash_conn.cursor()

    dash_cur.execute("""
        CREATE SCHEMA IF NOT EXISTS silver_clean;
        CREATE SCHEMA IF NOT EXISTS gold_mart;

        CREATE TABLE IF NOT EXISTS silver_clean.merchant_business_overrides (
            business_id BIGINT PRIMARY KEY,
            override_business_name VARCHAR(255),
            override_phone VARCHAR(50),
            override_whatsapp VARCHAR(50),
            override_email VARCHAR(100),
            override_website VARCHAR(255),
            override_address TEXT,
            override_timings JSONB,
            override_menu JSONB,
            override_photos TEXT[],
            locked_fields TEXT[],
            is_merchant_verified BOOLEAN DEFAULT FALSE,
            verified_by_user_id BIGINT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS gold_mart.synced_pages (
            sync_id SERIAL PRIMARY KEY,
            source_id BIGINT UNIQUE NOT NULL,
            cha_page_id BIGINT UNIQUE,
            title VARCHAR(255),
            item_slug VARCHAR(255),
            category_id INT,
            city_id INT,
            area_id INT,
            user_id BIGINT,
            claim_status BOOLEAN DEFAULT FALSE,
            ownership_status VARCHAR(50) DEFAULT 'unclaimed',
            claimed_by BIGINT,
            claimed_at TIMESTAMP WITHOUT TIME ZONE,
            vendor_edited BOOLEAN DEFAULT FALSE,
            is_manually_edited BOOLEAN DEFAULT FALSE,
            locked_fields TEXT[],
            detail_checksum VARCHAR(64),
            protection_status VARCHAR(50) DEFAULT 'PROTECTED_AUTO_SYNC',
            last_pushed_at TIMESTAMP WITH TIME ZONE,
            last_cha_updated_at TIMESTAMP WITH TIME ZONE,
            sync_direction VARCHAR(50) DEFAULT 'FORWARD_PUSHED',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS gold_mart.reverse_sync_audit_log (
            log_id SERIAL PRIMARY KEY,
            cha_page_id BIGINT,
            source_id BIGINT,
            event_type VARCHAR(50),
            field_name VARCHAR(100),
            old_value TEXT,
            new_value TEXT,
            detected_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            acknowledged BOOLEAN DEFAULT FALSE
        );
    """)
    dash_conn.close()

def pull_two_way_reverse_sync():
    """
    Checks CityHangaround for:
    1. Claim events (claim_status = true, ownership_status != 'unclaimed').
    2. Detail modifications (title, phone, address, timings, description, etc.).
    
    If ANY listing detail is modified on CityHangaround:
    - Automatically captures the updated fields and pulls them into dashboard item_data.
    - Records the change in reverse_sync_audit_log.
    - Marks is_manually_edited = TRUE and protection_status = 'LOCKED_USER_MODIFIED'.
    - Locks forward sync so automated scrapers can NEVER overwrite the user's/admin's edits!
    """
    setup_two_way_sync_tables()
    print("[REVERSE SYNC & DETAIL PROTECTION] Scanning CityHangaround for claims and detail changes...")
    
    dash_conn = psycopg2.connect(DASH_URL)
    dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)

    dash_cur.execute("""
        SELECT 
            sync_id, source_id, cha_page_id, title, detail_checksum,
            last_cha_updated_at, claim_status, ownership_status,
            is_manually_edited, locked_fields
        FROM gold_mart.synced_pages 
        WHERE cha_page_id IS NOT NULL;
    """)
    tracked = dash_cur.fetchall()

    if not tracked:
        print("       No listings currently tracked in synced_pages.")
        dash_conn.close()
        return []

    cha_conn = psycopg2.connect(CHA_URL)
    cha_cur = cha_conn.cursor(cursor_factory=RealDictCursor)

    cha_ids = [t["cha_page_id"] for t in tracked]
    cha_cur.execute("""
        SELECT 
            id, title, user_id, owner_user_id, claim_status, ownership_status,
            claimed_by, claimed_at, updated_at, primary_phone, item_phone, email,
            item_email, website, item_website, address, pincode, description,
            open_hours, category_id
        FROM public.pages 
        WHERE id = ANY(%s);
    """, (cha_ids,))
    live_pages = {p["id"]: p for p in cha_cur.fetchall()}

    detected_changes = []

    for t in tracked:
        pid = t["cha_page_id"]
        live = live_pages.get(pid)
        if not live:
            continue

        # Standardize & clean live fields before checksum comparison
        live_phone = _clean_sync_field(live["primary_phone"]) or _clean_sync_field(live["item_phone"])
        live_email = _clean_sync_field(live["email"]) or _clean_sync_field(live["item_email"])
        live_website = _clean_sync_field(live["website"]) or _clean_sync_field(live["item_website"])
        live_address = _clean_sync_field(live["address"])
        live_title = _clean_sync_field(live["title"])
        live_pincode = _clean_sync_field(live["pincode"])
        live_desc = _clean_sync_field(live["description"])
        live_hours = _clean_sync_field(live["open_hours"])
        live_cat = _clean_sync_field(live["category_id"])
        
        # Compute fresh checksum on CityHangaround live row
        live_record = {
            "title": live_title,
            "address": live_address,
            "pincode": live_pincode,
            "primary_phone": live_phone,
            "email": live_email,
            "website": live_website,
            "description": live_desc,
            "open_hours": live_hours,
            "category_id": live_cat
        }
        current_checksum = compute_listing_checksum(live_record)

        cha_claimed = live["claim_status"]
        cha_ownership = live["ownership_status"]
        cha_updated = live["updated_at"]
        last_checksum = t["detail_checksum"]

        # Check conditions:
        # Condition A: Claim Status Changed
        claim_changed = (cha_claimed != t["claim_status"]) or (cha_ownership != t["ownership_status"])
        is_claimed = cha_claimed or (cha_ownership in ['verified', 'claim_requested'])

        # Condition B: Listing Details Changed (Checksum Mismatch)
        details_changed = (last_checksum is not None and current_checksum != last_checksum)

        if claim_changed or details_changed:
            print(f"       [MODIFICATION DETECTED] Listing ID {pid} ('{live_title}'):")
            if claim_changed:
                print(f"         - Claim Transition: {t['ownership_status']} -> {cha_ownership} (Claimed={cha_claimed})")
            if details_changed:
                print(f"         - Listing Detail Changed! Checksum mismatch ({last_checksum[:8]}... -> {current_checksum[:8]}...)")

            # Determine which specific fields changed
            changed_fields = list(t["locked_fields"] or [])
            if details_changed:
                # Compare against dashboard item_data
                dash_cur.execute("""
                    SELECT name, address, phone_no_1, email, description 
                    FROM public.item_data 
                    WHERE "ID" = %s;
                """, (t["source_id"],))
                dash_item = dash_cur.fetchone()
                
                if dash_item:
                    field_pairs = [
                        ('title', dash_item.get('name'), live_title),
                        ('address', dash_item.get('address'), live_address),
                        ('primary_phone', dash_item.get('phone_no_1'), live_phone),
                        ('email', dash_item.get('email'), live_email),
                        ('description', dash_item.get('description'), live_desc),
                    ]
                    for fname, old_val, new_val in field_pairs:
                        old_s = str(old_val or "").strip()
                        new_s = str(new_val or "").strip()
                        if old_s != new_s:
                            if fname not in changed_fields:
                                changed_fields.append(fname)
                            # Log audit record
                            dash_cur.execute("""
                                INSERT INTO gold_mart.reverse_sync_audit_log (
                                    cha_page_id, source_id, event_type, field_name, old_value, new_value
                                ) VALUES (%s, %s, %s, %s, %s, %s);
                            """, (
                                pid, t["source_id"],
                                'DETAIL_MODIFIED_ON_CHA', fname, old_s, new_s
                            ))
                            print(f"           • {fname}: '{old_s[:40]}' -> '{new_s[:40]}'")

            # 1. Update Silver Layer (silver_clean.merchant_business_overrides)
            dash_cur.execute("""
                INSERT INTO silver_clean.merchant_business_overrides (
                    business_id, override_business_name, override_address, override_phone,
                    override_email, override_website, locked_fields,
                    is_merchant_verified, verified_by_user_id, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
                ) ON CONFLICT (business_id) DO UPDATE SET
                    override_business_name = COALESCE(NULLIF(EXCLUDED.override_business_name, ''), silver_clean.merchant_business_overrides.override_business_name),
                    override_address = COALESCE(NULLIF(EXCLUDED.override_address, ''), silver_clean.merchant_business_overrides.override_address),
                    override_phone = COALESCE(NULLIF(EXCLUDED.override_phone, ''), silver_clean.merchant_business_overrides.override_phone),
                    override_email = COALESCE(NULLIF(EXCLUDED.override_email, ''), silver_clean.merchant_business_overrides.override_email),
                    override_website = COALESCE(NULLIF(EXCLUDED.override_website, ''), silver_clean.merchant_business_overrides.override_website),
                    locked_fields = EXCLUDED.locked_fields,
                    is_merchant_verified = EXCLUDED.is_merchant_verified,
                    verified_by_user_id = EXCLUDED.verified_by_user_id,
                    updated_at = NOW();
            """, (
                t["source_id"], live_title, live_address, live_phone,
                live_email, live_website, changed_fields,
                bool(is_claimed), live["claimed_by"]
            ))

            # 2. Update serving layers (tier1_master_clean & item_data)
            dash_cur.execute("""
                UPDATE public.tier1_master_clean SET
                    page_name = COALESCE(NULLIF(%s, ''), page_name),
                    primary_phone = COALESCE(NULLIF(%s, ''), primary_phone),
                    email = COALESCE(NULLIF(%s, ''), email),
                    address = COALESCE(NULLIF(%s, ''), address)
                WHERE id = %s;

                UPDATE public.item_data SET
                    name = COALESCE(NULLIF(%s, ''), name),
                    address = COALESCE(NULLIF(%s, ''), address),
                    phone_no_1 = COALESCE(NULLIF(%s, ''), phone_no_1),
                    email = COALESCE(NULLIF(%s, ''), email),
                    description = COALESCE(NULLIF(%s, ''), description),
                    updated_at = NOW()
                WHERE "ID" = %s;
            """, (
                live_title, live_phone, live_email, live_address, t["source_id"],
                live_title, live_address, live_phone, live_email, live_desc, t["source_id"]
            ))

            # Lock the listing in synced_pages against forward overwrite
            dash_cur.execute("""
                UPDATE gold_mart.synced_pages SET
                    title = %s,
                    claim_status = %s,
                    ownership_status = %s,
                    claimed_by = %s,
                    claimed_at = %s,
                    is_manually_edited = TRUE,
                    vendor_edited = TRUE,
                    locked_fields = %s,
                    detail_checksum = %s,
                    protection_status = 'LOCKED_USER_MODIFIED',
                    last_cha_updated_at = %s,
                    sync_direction = 'REVERSE_PULLED',
                    updated_at = NOW()
                WHERE cha_page_id = %s;
            """, (
                live_title, cha_claimed, cha_ownership, live["claimed_by"], live["claimed_at"],
                changed_fields, current_checksum, cha_updated, pid
            ))

            detected_changes.append({
                "cha_page_id": pid,
                "title": live_title,
                "claim_status": cha_claimed,
                "ownership_status": cha_ownership,
                "details_changed": details_changed,
                "changed_fields": changed_fields
            })
        else:
            # If checksum wasn't initialized yet, initialize it
            if t["detail_checksum"] is None:
                dash_cur.execute("""
                    UPDATE gold_mart.synced_pages SET
                        detail_checksum = %s,
                        last_cha_updated_at = %s
                    WHERE cha_page_id = %s;
                """, (current_checksum, cha_updated, pid))

    dash_conn.commit()
    cha_conn.close()
    dash_conn.close()
    
    print(f"[REVERSE SYNC & DETAIL PROTECTION] Completed scan. Found {len(detected_changes)} modified listing(s).")
    return detected_changes

from services.location_governance_service import (
    PLACEHOLDER_TOKENS as GOV_PLACEHOLDERS,
    build_clean_listing_slug,
    clean_pincode,
)

def slugify(text):
    text = re.sub(r'[^a-zA-Z0-9\s-]', '', str(text or '')).strip().lower()
    return re.sub(r'[-\s]+', '-', text)[:120] or 'store'

def push_forward_sync_batch(limit=100, user_id=1, item_status=2):
    """
    Pushes next batch of verified, non-duplicate listings from HBD item_data
    into live CityHangaround (public.pages + public.page_category_mapping + public.page_category),
    enforcing required fields, zero NA/placeholder values, LOCKED_USER_MODIFIED protection,
    and per-row atomic error isolation.
    """
    setup_two_way_sync_tables()
    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = True
    dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)

    cha_conn = psycopg2.connect(CHA_URL)
    cha_conn.autocommit = False
    cha_cur = cha_conn.cursor(cursor_factory=RealDictCursor)

    fetch_sql = '''
        SELECT 
            lm.primary_source_id as source_id,
            lm.business_name as title,
            lm.city,
            lm.state,
            lm.area,
            lm.cha_category_id,
            lm.cha_category_name,
            lm.cha_city_id as city_id,
            lm.cha_state_id as state_id,
            lm.cha_area_id as area_id,
            lm.cha_location_id as location_id,
            c.city_slug,
            lm.cleaned_address as address,
            lm.cleaned_phone as primary_phone,
            lm.email,
            lm.pincode,
            lm.website_url as website,
            NULL::text as description
        FROM gold_mart.listing_master_clean lm
        JOIN ref_cha.cities c ON c.id = lm.cha_city_id
        LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text
        LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
        WHERE lm.readiness_status = 'SYNC_READY_FULL'
          AND lm.location_status = 'LOC_VERIFIED_COMPLETE'
          AND lm.cha_city_id IS NOT NULL
          AND lm.cha_state_id IS NOT NULL
          AND lm.cha_area_id IS NOT NULL
          AND lm.cha_category_id IS NOT NULL
          AND ep.db_primary_id IS NULL
          AND COALESCE(sp.protection_status, '') != 'LOCKED_USER_MODIFIED'
        ORDER BY (lm.pin_status = 'PIN_VERIFIED') DESC, lm.master_listing_id
        LIMIT %s;
    '''
    dash_cur.execute(fetch_sql, (limit,))
    candidates = dash_cur.fetchall()

    if not candidates:
        cha_conn.close()
        dash_conn.close()
        return {"synced": 0, "failed": 0, "message": "No new un-synced listings found."}

    dash_cur.execute('''
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, started_at
        ) VALUES ('FORWARD_SYNC_BATCH', 'pages', %s, %s, 0, 0, 'RUNNING', NOW()) RETURNING batch_id;
    ''', (len(candidates), len(candidates)))
    batch_id = dash_cur.fetchone()['batch_id']

    synced_count = 0
    failed_count = 0

    insert_cha_sql = '''
        INSERT INTO public.pages (
            user_id, db_primary_id, title, item_slug, page_type,
            category_id, country_id, state_id, city_id, area_id, location_id,
            address, pincode, postal_code,
            item_phone, primary_phone, item_email, email, item_website, website,
            description, item_status, claim_status, ownership_status, created_at, updated_at
        ) VALUES (
            %s, %s, %s, %s, 'business',
            %s, 101, %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s, %s, %s,
            %s, %s, false, 'unclaimed', NOW(), NOW()
        ) RETURNING id;
    '''

    insert_pcm_sql = '''
        INSERT INTO public.page_category_mapping (
            page_id, category_id, is_primary, sort_order, created_at, updated_at
        ) VALUES (%s, %s, true, 0, NOW(), NOW());
    '''

    insert_legacy_pc_sql = '''
        INSERT INTO public.page_category (
            category_id, page_id, created_at, updated_at
        ) VALUES (%s, %s, NOW(), NOW());
    '''

    insert_synced_sql = '''
        INSERT INTO gold_mart.synced_pages (
            source_id, cha_page_id, title, item_slug, category_id, city_id,
            user_id, claim_status, ownership_status, detail_checksum,
            protection_status, sync_direction, last_pushed_at, last_cha_updated_at
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, false, 'unclaimed', %s,
            'PROTECTED_AUTO_SYNC', 'FORWARD_PUSHED', NOW(), NOW()
        ) ON CONFLICT (source_id) DO UPDATE SET
            cha_page_id = EXCLUDED.cha_page_id,
            detail_checksum = EXCLUDED.detail_checksum,
            last_pushed_at = NOW();
    '''

    # Preload valid CityHangaround FK sets & advance mapping sequences safely
    cha_cur.execute("SELECT id FROM public.cities;")
    valid_cha_cities = {row['id'] for row in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.states;")
    valid_cha_states = {row['id'] for row in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.areas;")
    valid_cha_areas = {row['id'] for row in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.page_categories;")
    valid_cha_categories = {row['id'] for row in cha_cur.fetchall()}
    cha_cur.execute("SELECT LOWER(item_slug) FROM public.pages WHERE item_slug IS NOT NULL;")
    used_slugs = {row['lower'] if 'lower' in row else list(row.values())[0] for row in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.users WHERE id = %s;", (user_id,))
    valid_user = cha_cur.fetchone() is not None
    cha_cur.execute("SELECT setval('public.page_category_mapping_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_mapping), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.page_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category), 0) + 1, false);")
    cha_conn.commit()

    for r in candidates:
        sid = r['source_id']
        title = _clean_sync_field(r['title'], 240)
        area_val = _clean_sync_field(r.get('area'), 200)
        city_val = _clean_sync_field(r.get('city'), 200)
        state_val = _clean_sync_field(r.get('state'), 120)
        slug = build_clean_listing_slug(title or 'store', area_val, city_val, state_val, used_slugs)
        clean_pin = clean_pincode(r.get('pincode'))
        clean_phone = _clean_sync_field(r.get('primary_phone'), 50)
        clean_addr = _clean_sync_field(r.get('address'), 300)
        clean_email = _clean_sync_field(r.get('email'), 100)
        clean_website = _clean_sync_field(r.get('website'), 250)
        clean_desc = _clean_sync_field(r.get('description'))

        if (
            not valid_user
            or not title
            or not _is_valid_phone(clean_phone)
            or not clean_addr
            or not area_val
            or r['city_id'] not in valid_cha_cities
            or r['state_id'] not in valid_cha_states
            or r.get('area_id') not in valid_cha_areas
            or r['cha_category_id'] not in valid_cha_categories
        ):
            failed_count += 1
            dash_cur.execute('''
                INSERT INTO gold_mart.sync_error_log (
                    batch_id, target_table, source_id, error_code, error_message, record_payload
                ) VALUES (%s, 'pages', %s, 'PREFLIGHT_ORPHAN_OR_PLACEHOLDER', %s, %s);
            ''', (
                batch_id,
                sid,
                'Missing/placeholder required field (title/phone/address/area) or invalid FK (area/city/state/category/user)',
                json.dumps(r, default=str),
            ))
            continue

        chk = compute_listing_checksum({
            'title': title, 'address': clean_addr, 'pincode': clean_pin,
            'primary_phone': clean_phone, 'email': clean_email,
            'website': clean_website, 'description': clean_desc,
            'category_id': r['cha_category_id']
        })

        try:
            cha_cur.execute(insert_cha_sql, (
                user_id, sid, title, slug, str(r['cha_category_id']),
                r['state_id'], r['city_id'], r['area_id'], r.get('location_id'),
                clean_addr, clean_pin, clean_pin,
                clean_phone, clean_phone, clean_email, clean_email,
                clean_website, clean_website, clean_desc, item_status
            ))
            cha_page_id = cha_cur.fetchone()['id']
            cha_cur.execute(insert_pcm_sql, (cha_page_id, r['cha_category_id']))
            cha_cur.execute(insert_legacy_pc_sql, (r['cha_category_id'], cha_page_id))
            cha_conn.commit()

            dash_cur.execute(insert_synced_sql, (
                sid, cha_page_id, title, slug, r['cha_category_id'], r['city_id'], user_id, chk
            ))
            dash_cur.execute('''
                INSERT INTO ref_cha.existing_pages (id, db_primary_id, title, item_slug, city_id)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING;
            ''', (cha_page_id, str(sid), title, slug, r['city_id']))
            synced_count += 1
        except Exception as e:
            cha_conn.rollback()
            failed_count += 1
            dash_cur.execute('''
                INSERT INTO gold_mart.sync_error_log (
                    batch_id, target_table, source_id, error_code, error_message, record_payload
                ) VALUES (%s, 'pages', %s, 'SYNC_INSERT_ERR', %s, %s);
            ''', (batch_id, sid, str(e), json.dumps(r, default=str)))

    dash_cur.execute('''
        UPDATE gold_mart.sync_ledger SET
            total_synced = %s,
            total_failed = %s,
            status = 'COMPLETED',
            finished_at = NOW(),
            summary_json = %s
        WHERE batch_id = %s;
    ''', (synced_count, failed_count, json.dumps({'synced': synced_count, 'failed': failed_count, 'batch_id': batch_id, 'user_id': user_id}), batch_id))

    cha_conn.close()
    dash_conn.close()
    return {"batch_id": batch_id, "synced": synced_count, "failed": failed_count}

def verify_protection_status():
    dash_conn = psycopg2.connect(DASH_URL)
    dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)
    dash_cur.execute("""
        SELECT 
            cha_page_id, source_id, title, claim_status, ownership_status,
            is_manually_edited, locked_fields, protection_status, detail_checksum
        FROM gold_mart.synced_pages
        ORDER BY cha_page_id;
    """)
    rows = dash_cur.fetchall()
    dash_conn.close()
    return rows

if __name__ == "__main__":
    changes = pull_two_way_reverse_sync()
    print("\n=== CURRENT PROTECTION STATE IN DASHBOARD ===")
    status_list = verify_protection_status()
    for s in status_list:
        print(f"Page ID: {s['cha_page_id']} | Title: {s['title']} | Protected: {s['protection_status']} | Manually Edited: {s['is_manually_edited']} | Locked Fields: {s['locked_fields']} | Checksum: {s['detail_checksum'][:10]}...")
