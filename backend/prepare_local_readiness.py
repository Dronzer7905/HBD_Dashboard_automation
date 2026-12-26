"""
Local Product & Listing Preparation ETL (testpostgrey ONLY)
=============================================================
Strictly prepares, cleans, deduplicates, and classifies ALL HBD listings and
products locally into:
  - gold_mart.listing_master (canonical deduplicated Listing Master)
  - gold_mart.listing_master_clean (derived view: clean complete contacts)
  - gold_mart.listing_master_missing_contacts (derived view: missing phone/addr)
  - gold_mart.product_master_prep (1.81M products with quality/category/affiliate matrix)
  - gold_mart.readiness_matrix_snapshot (instant JSONB dashboard snapshot)

CRITICAL SAFETY INVARIANT: This module performs ZERO connections and ZERO
writes to CityHangaround DB.
"""

import argparse
import json
import os
import re
import time
from typing import Any, Dict, Optional, Tuple
import psycopg2

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

PLACEHOLDER_TOKENS = {"", "na", "n/a", "null", "none", "nan", "nat", "-", "--", "nil"}
NOISE_CAT_RE = re.compile(r"^(?:\d+(?:\.\d+)?\s*stars?|others?|na|n/a|null|none|-+|\[\]|)$", re.IGNORECASE)
RETAIL_CAT_RE = re.compile(
    r"(?:supermarket|grocery|kirana|general\s+store|departmental|fruit|vegetable|pharma|chemist|medical\s+store|"
    r"cloth|garment|apparel|fashion|boutique|saree|textile|footwear|shoe|jewel|gold|electronics?|mobile|computer|"
    r"laptop|appliance|furniture|hardware|electrical\s+shop|cosmetic|beauty|salon|bakery|sweet|mithai|gift|toy|"
    r"book|stationery|optical|sports|pet\s+shop|florist|optical|shopping)",
    re.IGNORECASE,
)


def clean_token(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if s.startswith("[") and s.endswith("]"):
        s = s.strip("[]'\" ").strip()
        if "," in s:
            s = s.split(",")[0].strip(" '\"")
    if s.lower() in PLACEHOLDER_TOKENS:
        return None
    return re.sub(r"\s+", " ", s) or None


def clean_phone(val: Any) -> Optional[str]:
    cleaned = clean_token(val)
    if not cleaned:
        return None
    digits = re.sub(r"\D", "", cleaned)
    if not (7 <= len(digits) <= 15):
        return None
    if set(digits) == {"0"}:
        return None
    return digits


def clean_address(val: Any) -> Optional[str]:
    cleaned = clean_token(val)
    if not cleaned or len(cleaned) < 5:
        return None
    return cleaned


def clean_geo(lat: Any, lng: Any) -> Tuple[Optional[float], Optional[float], bool]:
    if lat is None or lng is None:
        return None, None, False
    try:
        lf = float(str(lat).strip())
        gf = float(str(lng).strip())
        if -90.0 <= lf <= 90.0 and -180.0 <= gf <= 180.0 and not (lf == 0.0 and gf == 0.0):
            return round(lf, 7), round(gf, 7), True
    except (TypeError, ValueError):
        pass
    return None, None, False


def classify_contact_segment(cleaned_phone: Optional[str], cleaned_addr: Optional[str]) -> str:
    has_p = bool(cleaned_phone)
    has_a = bool(cleaned_addr)
    if has_p and has_a:
        return "CLEAN_FULL_CONTACT"
    if has_p and not has_a:
        return "PHONE_ONLY_MISSING_ADDR"
    if not has_p and has_a:
        return "ADDR_ONLY_MISSING_PHONE"
    return "MISSING_BOTH"


def classify_category_status(cha_category_id: Any, cleaned_category: Optional[str], match_type: Optional[str] = None) -> str:
    if cha_category_id is not None:
        return "CHA_MAPPED"
    if not cleaned_category or match_type == "NOISE_TAG" or NOISE_CAT_RE.match(cleaned_category):
        return "MISSING_OR_NOISE"
    return "UNMAPPED_VALID_CAT"


def classify_listing_readiness(contact_segment: str, category_status: str) -> str:
    is_clean_contact = contact_segment == "CLEAN_FULL_CONTACT"
    if category_status == "CHA_MAPPED":
        return "SYNC_READY_FULL" if is_clean_contact else "ENRICH_CONTACTS_NEEDED"
    if category_status == "UNMAPPED_VALID_CAT":
        return "MAP_CATEGORY_NEEDED" if is_clean_contact else "NEEDS_BOTH"
    return "MAP_CATEGORY_NEEDED" if is_clean_contact else "NOISE_SKIP"


def classify_product_quality(price: Any, img_url: Any) -> str:
    has_price = False
    try:
        has_price = price is not None and float(price) > 0.0
    except (TypeError, ValueError):
        has_price = False
    has_img = bool(clean_token(img_url))
    if has_price and has_img:
        return "CLEAN_COMPLETE"
    if has_price and not has_img:
        return "MISSING_IMAGE_ONLY"
    if not has_price and has_img:
        return "MISSING_OR_ZERO_PRICE"
    return "MISSING_MULTIPLE"


def classify_product_category_status(cha_product_category_id: Any, product_category_id: Any) -> str:
    if cha_product_category_id is not None:
        return "CHA_MAPPED"
    if product_category_id is not None and int(product_category_id) > 0:
        return "PCM_ONLY"
    return "UNMAPPED"


def classify_product_readiness(quality_segment: str, category_status: str) -> str:
    if quality_segment == "CLEAN_COMPLETE":
        return "SYNC_READY_FULL" if category_status == "CHA_MAPPED" else "MAP_CATEGORY_NEEDED"
    if quality_segment == "MISSING_IMAGE_ONLY":
        return "READY_NO_IMAGE" if category_status == "CHA_MAPPED" else "MAP_CATEGORY_NEEDED"
    return "FIX_PRICE_OR_DATA"


def _apply_ddl(cur):
    sql_path = os.path.join(os.path.dirname(__file__), "sql", "007_local_readiness_preparation.sql")
    with open(sql_path, "r", encoding="utf-8") as f:
        cur.execute(f.read())


def build_listing_master_sql(cur) -> Dict[str, Any]:
    t0 = time.time()
    # Set-based deduplication & field enrichment across master_table (priority 1) and item_data (priority 2)
    # without heavy ARRAY_AGG sorts: uses a single temp table + hash aggregates + single-pass DISTINCT ON.
    cur.execute("SET LOCAL work_mem = '32MB';")
    cur.execute("TRUNCATE TABLE gold_mart.listing_master RESTART IDENTITY;")
    cur.execute(r"""
        CREATE TEMP TABLE _tmp_raw_listings ON COMMIT DROP AS
        SELECT
            1 AS pool_prio,
            'master_table'::varchar(30) AS src_tbl,
            m.id::bigint AS src_id,
            REGEXP_REPLACE(TRIM(m.business_name), '\s+', ' ', 'g') AS bname,
            (LOWER(REGEXP_REPLACE(TRIM(m.business_name), '\s+', ' ', 'g')) || '|' ||
             LOWER(REGEXP_REPLACE(TRIM(
                 CASE WHEN LOWER(TRIM(COALESCE(m.city, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area') THEN '' ELSE m.city END
             ), '\s+', ' ', 'g'))) AS dedup_key,
            CASE WHEN LOWER(TRIM(COALESCE(m.city, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(m.city), '[\r\n\t]+', ' ', 'g'), 255) END AS city_raw,
            CASE WHEN LOWER(TRIM(COALESCE(m.state, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(m.state), '[\r\n\t]+', ' ', 'g'), 255) END AS state_raw,
            CASE WHEN LOWER(TRIM(COALESCE(m.area, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(m.area), '[\r\n\t]+', ' ', 'g'), 255) END AS area_raw,
            CASE
                WHEN TRIM(COALESCE(m.pincode::text, '')) ~ '^[1-9][0-9]{5}$' THEN TRIM(m.pincode::text)
                ELSE NULL
            END AS pincode_clean,
            CASE
                WHEN REGEXP_REPLACE(COALESCE(m.primary_phone, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(m.primary_phone, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(m.primary_phone, '\D', '', 'g')
                ELSE NULL
            END AS phone_clean,
            CASE
                WHEN REGEXP_REPLACE(COALESCE(m.secondary_phone, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(m.secondary_phone, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(m.secondary_phone, '\D', '', 'g')
                ELSE NULL
            END AS phone2_clean,
            CASE WHEN UPPER(TRIM(COALESCE(m.email, ''))) IN ('NA','N/A','NULL','NONE','-','') THEN NULL ELSE LEFT(TRIM(m.email), 255) END AS email_clean,
            CASE WHEN UPPER(TRIM(COALESCE(m.website_url, ''))) IN ('NA','N/A','NULL','NONE','-','') THEN NULL ELSE TRIM(m.website_url) END AS web_clean,
            CASE
                WHEN LENGTH(TRIM(COALESCE(m.address, ''))) >= 5
                 AND UPPER(TRIM(m.address)) NOT IN ('NA','N/A','NULL','NONE','-','--','NIL')
                THEN REGEXP_REPLACE(TRIM(m.address), '\s+', ' ', 'g')
                ELSE NULL
            END AS addr_clean,
            CASE
                WHEN COALESCE(m.latitude, 0) BETWEEN -90 AND 90
                 AND COALESCE(m.longitude, 0) BETWEEN -180 AND 180
                 AND NOT (COALESCE(m.latitude, 0) = 0 AND COALESCE(m.longitude, 0) = 0)
                THEN ROUND(m.latitude::numeric, 7) ELSE NULL
            END AS lat_clean,
            CASE
                WHEN COALESCE(m.latitude, 0) BETWEEN -90 AND 90
                 AND COALESCE(m.longitude, 0) BETWEEN -180 AND 180
                 AND NOT (COALESCE(m.latitude, 0) = 0 AND COALESCE(m.longitude, 0) = 0)
                THEN ROUND(m.longitude::numeric, 7) ELSE NULL
            END AS lng_clean,
            NULLIF(TRIM(m.business_category), '') AS raw_cat
        FROM public.master_table m
        WHERE m.business_name IS NOT NULL AND TRIM(m.business_name) <> ''
          AND UPPER(TRIM(m.business_name)) NOT IN ('NA','N/A','NULL','NONE','-')

        UNION ALL

        SELECT
            2 AS pool_prio,
            'item_data'::varchar(30) AS src_tbl,
            i."ID"::bigint AS src_id,
            REGEXP_REPLACE(TRIM(i.name), '\s+', ' ', 'g') AS bname,
            (LOWER(REGEXP_REPLACE(TRIM(i.name), '\s+', ' ', 'g')) || '|' ||
             LOWER(REGEXP_REPLACE(TRIM(
                 CASE WHEN LOWER(TRIM(COALESCE(i.city, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area') THEN '' ELSE i.city END
             ), '\s+', ' ', 'g'))) AS dedup_key,
            CASE WHEN LOWER(TRIM(COALESCE(i.city, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(i.city), '[\r\n\t]+', ' ', 'g'), 255) END AS city_raw,
            CASE WHEN LOWER(TRIM(COALESCE(i.state, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(i.state), '[\r\n\t]+', ' ', 'g'), 255) END AS state_raw,
            CASE WHEN LOWER(TRIM(COALESCE(i.area, ''))) IN ('','na','n/a','null','none','nan','nat','nil','-','--','unknown','not available','city','state','area')
                 THEN NULL ELSE LEFT(REGEXP_REPLACE(TRIM(i.area), '[\r\n\t]+', ' ', 'g'), 255) END AS area_raw,
            CASE
                WHEN TRIM(COALESCE(i.pincode::text, '')) ~ '^[1-9][0-9]{5}$' THEN TRIM(i.pincode::text)
                ELSE NULL
            END AS pincode_clean,
            CASE
                WHEN REGEXP_REPLACE(COALESCE(i.phone_no_1, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(i.phone_no_1, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(i.phone_no_1, '\D', '', 'g')
                WHEN REGEXP_REPLACE(COALESCE(i.phone_no_2, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(i.phone_no_2, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(i.phone_no_2, '\D', '', 'g')
                WHEN REGEXP_REPLACE(COALESCE(i.whatsapp_no, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(i.whatsapp_no, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(i.whatsapp_no, '\D', '', 'g')
                ELSE NULL
            END AS phone_clean,
            CASE
                WHEN REGEXP_REPLACE(COALESCE(i.phone_no_2, ''), '\D', '', 'g') ~ '^[0-9]{7,15}$'
                 AND REGEXP_REPLACE(COALESCE(i.phone_no_2, ''), '\D', '', 'g') !~ '^0+$'
                THEN REGEXP_REPLACE(i.phone_no_2, '\D', '', 'g')
                ELSE NULL
            END AS phone2_clean,
            CASE WHEN UPPER(TRIM(COALESCE(i.email, ''))) IN ('NA','N/A','NULL','NONE','-','') THEN NULL ELSE LEFT(TRIM(i.email), 255) END AS email_clean,
            CASE WHEN UPPER(TRIM(COALESCE(i.facebook_url, ''))) IN ('NA','N/A','NULL','NONE','-','') THEN NULL ELSE TRIM(i.facebook_url) END AS web_clean,
            CASE
                WHEN LENGTH(TRIM(COALESCE(i.address, ''))) >= 5
                 AND UPPER(TRIM(i.address)) NOT IN ('NA','N/A','NULL','NONE','-','--','NIL')
                THEN REGEXP_REPLACE(TRIM(i.address), '\s+', ' ', 'g')
                ELSE NULL
            END AS addr_clean,
            CASE
                WHEN COALESCE(i.latitude, 0) BETWEEN -90 AND 90
                 AND COALESCE(i.longitude, 0) BETWEEN -180 AND 180
                 AND NOT (COALESCE(i.latitude, 0) = 0 AND COALESCE(i.longitude, 0) = 0)
                THEN ROUND(i.latitude::numeric, 7) ELSE NULL
            END AS lat_clean,
            CASE
                WHEN COALESCE(i.latitude, 0) BETWEEN -90 AND 90
                 AND COALESCE(i.longitude, 0) BETWEEN -180 AND 180
                 AND NOT (COALESCE(i.latitude, 0) = 0 AND COALESCE(i.longitude, 0) = 0)
                THEN ROUND(i.longitude::numeric, 7) ELSE NULL
            END AS lng_clean,
            NULLIF(TRIM(i.category), '') AS raw_cat
        FROM public.item_data i
        WHERE i.name IS NOT NULL AND TRIM(i.name) <> ''
          AND UPPER(TRIM(i.name)) NOT IN ('NA','N/A','NULL','NONE','-');

        CREATE TEMP TABLE _tmp_pool_stats ON COMMIT DROP AS
        SELECT
            dedup_key,
            COUNT(*)::int AS merged_row_count,
            CASE
                WHEN BOOL_OR(pool_prio = 1) AND BOOL_OR(pool_prio = 2) THEN 'both'
                WHEN BOOL_OR(pool_prio = 1) THEN 'master_table'
                ELSE 'item_data'
            END AS source_pools,
            MAX(phone_clean) AS any_phone,
            MAX(phone2_clean) AS any_phone2,
            MAX(email_clean) AS any_email,
            MAX(web_clean) AS any_web,
            MAX(state_raw) AS any_state,
            MAX(area_raw) AS any_area,
            MAX(pincode_clean) AS any_pincode,
            MAX(lat_clean) AS any_lat,
            MAX(lng_clean) AS any_lng
        FROM _tmp_raw_listings
        GROUP BY dedup_key;

        CREATE TEMP TABLE _tmp_pin_state ON COMMIT DROP AS
        SELECT
            pincode,
            MIN(state_name) AS pin_state,
            MIN(cha_state_id) AS pin_cha_state_id
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL
        GROUP BY pincode
        HAVING COUNT(DISTINCT cha_state_id) = 1;
        CREATE INDEX ON _tmp_pin_state (pincode);

        CREATE TEMP TABLE _tmp_single_state_city ON COMMIT DROP AS
        SELECT
            alias_city_key AS city_key,
            MIN(cha_state_id) AS cha_state_id
        FROM ref_cha.india_city_aliases
        GROUP BY alias_city_key
        HAVING COUNT(DISTINCT cha_state_id) = 1;
        CREATE INDEX ON _tmp_single_state_city (city_key);

        CREATE TEMP TABLE _tmp_city_canon ON COMMIT DROP AS
        SELECT DISTINCT ON (cha_city_id)
            cha_city_id,
            cha_state_id,
            LOWER(canonical_city_name) AS canon_city_key
        FROM ref_cha.india_city_aliases
        WHERE cha_city_id IS NOT NULL
        ORDER BY cha_city_id, alias_id ASC;
        CREATE INDEX ON _tmp_city_canon (cha_city_id);

        CREATE TEMP TABLE _tmp_area_lookup ON COMMIT DROP AS
        SELECT DISTINCT ON (cc.cha_state_id, cc.canon_city_key, LOWER(REGEXP_REPLACE(TRIM(a.area_name), '\s+', '', 'g')))
            a.city_id,
            cc.cha_state_id,
            cc.canon_city_key,
            LOWER(TRIM(a.area_name)) AS area_key_exact,
            LOWER(REGEXP_REPLACE(TRIM(a.area_name), '\s+', '', 'g')) AS area_key_compact,
            LOWER(REGEXP_REPLACE(TRIM(REGEXP_REPLACE(a.area_name, '\s+(?:[SBH]\.?O\.?|G\.?P\.?O\.?)(?:\s*\([^)]*\))?$', '', 'i')), '\s+', '', 'g')) AS area_key_po_stripped,
            LOWER(REGEXP_REPLACE(a.area_name, '[^a-zA-Z0-9]+', '', 'g')) AS area_key_alnum,
            a.id AS cha_area_id,
            a.area_name AS canonical_area_name,
            mm.location_id AS cha_location_id
        FROM ref_cha.areas a
        JOIN _tmp_city_canon cc ON cc.cha_city_id = a.city_id
        LEFT JOIN ref_cha.location_migration_map mm
          ON mm.source_table = 'areas' AND mm.source_id = a.id
        WHERE a.area_name IS NOT NULL AND TRIM(a.area_name) <> ''
        ORDER BY cc.cha_state_id, cc.canon_city_key, LOWER(REGEXP_REPLACE(TRIM(a.area_name), '\s+', '', 'g')), a.id ASC;
        CREATE INDEX ON _tmp_area_lookup (cha_state_id, canon_city_key, area_key_exact);
        CREATE INDEX ON _tmp_area_lookup (cha_state_id, canon_city_key, area_key_compact);
        CREATE INDEX ON _tmp_area_lookup (cha_state_id, canon_city_key, area_key_po_stripped);
        CREATE INDEX ON _tmp_area_lookup (cha_state_id, canon_city_key, area_key_alnum);
        CREATE INDEX ON _tmp_area_lookup (city_id, area_key_alnum);

        CREATE TEMP TABLE _tmp_pin_city_area ON COMMIT DROP AS
        SELECT DISTINCT ON (lmc.verified_pincode, lmc.cha_state_id, lmc.cha_city_id)
            lmc.verified_pincode AS pincode,
            lmc.cha_state_id,
            lmc.cha_city_id,
            lmc.cha_area_id,
            lmc.cha_location_id,
            lmc.area_name AS canonical_area_name
        FROM ref_cha.location_master_canonical lmc
        WHERE lmc.verified_pincode IS NOT NULL
          AND lmc.cha_state_id IS NOT NULL
          AND lmc.cha_city_id IS NOT NULL
          AND lmc.cha_area_id IS NOT NULL
          AND lmc.cha_location_id IS NOT NULL
        ORDER BY lmc.verified_pincode, lmc.cha_state_id, lmc.cha_city_id, lmc.cha_area_id ASC;
        CREATE INDEX ON _tmp_pin_city_area (pincode, cha_state_id, cha_city_id);

        WITH best_base AS (
            SELECT DISTINCT ON (r.dedup_key)
                r.dedup_key,
                r.bname AS business_name,
                r.phone_clean,
                r.phone2_clean,
                r.email_clean,
                r.web_clean,
                r.addr_clean AS cleaned_address,
                r.pincode_clean AS pincode,
                r.area_raw AS area,
                r.city_raw AS city,
                r.state_raw AS state,
                r.lat_clean,
                r.lng_clean,
                r.raw_cat AS raw_category,
                cc.cleaned_category_name AS cleaned_category,
                cc.cha_category_id,
                cc.cha_category_name,
                cc.match_type,
                r.src_tbl AS primary_source_table,
                r.src_id AS primary_source_id
            FROM _tmp_raw_listings r
            LEFT JOIN ref_cha.category_crosswalk cc ON r.raw_cat = cc.raw_category_string
            ORDER BY
                r.dedup_key,
                (cc.cha_category_id IS NULL) ASC,
                (r.phone_clean IS NULL) ASC,
                (r.addr_clean IS NULL) ASC,
                (r.area_raw IS NULL) ASC,
                (r.pincode_clean IS NULL) ASC,
                r.pool_prio ASC,
                r.src_id ASC
        ),
        merged_raw AS (
            SELECT
                b.dedup_key,
                b.business_name,
                COALESCE(b.phone_clean, s.any_phone) AS cleaned_phone,
                COALESCE(b.phone2_clean, s.any_phone2) AS secondary_phone,
                COALESCE(b.email_clean, s.any_email) AS email,
                COALESCE(b.web_clean, s.any_web) AS website_url,
                b.cleaned_address,
                COALESCE(
                    b.pincode,
                    s.any_pincode,
                    SUBSTRING(b.cleaned_address FROM '.*\m([1-9][0-9]{5})\M')
                ) AS candidate_pincode,
                COALESCE(b.area, s.any_area) AS area_raw_merged,
                b.city AS city_raw_merged,
                COALESCE(b.state, s.any_state) AS state_raw_merged,
                COALESCE(b.lat_clean, s.any_lat) AS latitude,
                COALESCE(b.lng_clean, s.any_lng) AS longitude,
                b.raw_category,
                b.cleaned_category,
                b.cha_category_id,
                b.cha_category_name,
                b.match_type,
                s.source_pools,
                b.primary_source_table,
                b.primary_source_id,
                s.merged_row_count
            FROM best_base b
            JOIN _tmp_pool_stats s ON b.dedup_key = s.dedup_key
        ),
        resolved_state AS (
            SELECT
                m.*,
                COALESCE(sa.cha_state_id, ssc.cha_state_id, ps.pin_cha_state_id) AS cha_state_id,
                COALESCE(sa.canonical_state, rs_st.state_name, ps.pin_state, m.state_raw_merged) AS canonical_state,
                ps.pin_cha_state_id,
                ps.pin_state
            FROM merged_raw m
            LEFT JOIN ref_cha.india_state_aliases sa
              ON LOWER(TRIM(REGEXP_REPLACE(COALESCE(m.state_raw_merged, ''), '\s*&\s*', ' and ', 'g'))) = sa.alias_key
            LEFT JOIN _tmp_single_state_city ssc
              ON sa.cha_state_id IS NULL
             AND LOWER(TRIM(COALESCE(m.city_raw_merged, ''))) = ssc.city_key
            LEFT JOIN _tmp_pin_state ps
              ON m.candidate_pincode = ps.pincode
            LEFT JOIN ref_cha.states rs_st
              ON rs_st.id = ssc.cha_state_id
        ),
        resolved_city AS (
            SELECT
                rs.*,
                ica.cha_city_id,
                COALESCE(ica.canonical_city_name, rs.city_raw_merged) AS canonical_city
            FROM resolved_state rs
            LEFT JOIN ref_cha.india_city_aliases ica
              ON ica.cha_state_id = rs.cha_state_id
             AND ica.alias_city_key = LOWER(TRIM(COALESCE(rs.city_raw_merged, '')))
        ),
        resolved_area AS (
            SELECT
                rc.*,
                COALESCE(al_ex.cha_area_id, al_cp.cha_area_id, al_po.cha_area_id, al_alnum.cha_area_id, al_city_strip.cha_area_id, al_pin.cha_area_id) AS cha_area_id,
                COALESCE(al_ex.cha_location_id, al_cp.cha_location_id, al_po.cha_location_id, al_alnum.cha_location_id, al_city_strip.cha_location_id, al_pin.cha_location_id) AS cha_location_id,
                COALESCE(al_ex.canonical_area_name, al_cp.canonical_area_name, al_po.canonical_area_name, al_alnum.canonical_area_name, al_city_strip.canonical_area_name, al_pin.canonical_area_name, rc.area_raw_merged) AS canonical_area,
                CASE
                    WHEN rc.candidate_pincode IS NULL THEN 'PIN_MISSING'
                    WHEN rc.pin_cha_state_id IS NOT NULL AND rc.cha_state_id IS NOT NULL AND rc.pin_cha_state_id <> rc.cha_state_id THEN 'PIN_CONFLICT_BLOCKED'
                    WHEN rc.pin_cha_state_id IS NOT NULL THEN 'PIN_VERIFIED'
                    ELSE 'PIN_UNVERIFIED'
                END AS pin_status,
                CASE
                    WHEN rc.pin_cha_state_id IS NOT NULL AND rc.cha_state_id IS NOT NULL AND rc.pin_cha_state_id <> rc.cha_state_id
                    THEN 'PIN ' || rc.candidate_pincode || ' belongs to ' || COALESCE(rc.pin_state, 'other state') || ', conflicts with ' || COALESCE(rc.canonical_state, '')
                    ELSE NULL
                END AS location_conflict_reason
            FROM resolved_city rc
            LEFT JOIN _tmp_area_lookup al_ex
              ON al_ex.cha_state_id = rc.cha_state_id
             AND al_ex.canon_city_key = LOWER(COALESCE(rc.canonical_city, ''))
             AND al_ex.area_key_exact = LOWER(TRIM(COALESCE(rc.area_raw_merged, '')))
            LEFT JOIN _tmp_area_lookup al_cp
              ON al_ex.cha_area_id IS NULL
             AND al_cp.cha_state_id = rc.cha_state_id
             AND al_cp.canon_city_key = LOWER(COALESCE(rc.canonical_city, ''))
             AND al_cp.area_key_compact = LOWER(REGEXP_REPLACE(TRIM(COALESCE(rc.area_raw_merged, '')), '\s+', '', 'g'))
            LEFT JOIN _tmp_area_lookup al_po
              ON al_ex.cha_area_id IS NULL AND al_cp.cha_area_id IS NULL
             AND al_po.cha_state_id = rc.cha_state_id
             AND al_po.canon_city_key = LOWER(COALESCE(rc.canonical_city, ''))
             AND al_po.area_key_po_stripped = LOWER(REGEXP_REPLACE(TRIM(REGEXP_REPLACE(COALESCE(rc.area_raw_merged, ''), '\s+(?:[SBH]\.?O\.?|G\.?P\.?O\.?)(?:\s*\([^)]*\))?$', '', 'i')), '\s+', '', 'g'))
            LEFT JOIN _tmp_area_lookup al_alnum
              ON al_ex.cha_area_id IS NULL AND al_cp.cha_area_id IS NULL AND al_po.cha_area_id IS NULL
             AND LENGTH(REGEXP_REPLACE(COALESCE(rc.area_raw_merged, ''), '[^a-zA-Z0-9]+', '', 'g')) >= 4
             AND al_alnum.cha_state_id = rc.cha_state_id
             AND al_alnum.canon_city_key = LOWER(COALESCE(rc.canonical_city, ''))
             AND al_alnum.area_key_alnum = LOWER(REGEXP_REPLACE(COALESCE(rc.area_raw_merged, ''), '[^a-zA-Z0-9]+', '', 'g'))
            LEFT JOIN _tmp_area_lookup al_city_strip
              ON al_ex.cha_area_id IS NULL AND al_cp.cha_area_id IS NULL AND al_po.cha_area_id IS NULL AND al_alnum.cha_area_id IS NULL
             AND rc.canonical_city IS NOT NULL
             AND LENGTH(TRIM(COALESCE(rc.area_raw_merged, ''))) > LENGTH(TRIM(rc.canonical_city)) + 4
             AND LOWER(TRIM(COALESCE(rc.area_raw_merged, ''))) LIKE ('% ' || LOWER(TRIM(rc.canonical_city)))
             AND al_city_strip.cha_state_id = rc.cha_state_id
             AND al_city_strip.canon_city_key = LOWER(rc.canonical_city)
             AND al_city_strip.area_key_alnum = LOWER(REGEXP_REPLACE(TRIM(SUBSTRING(LOWER(TRIM(COALESCE(rc.area_raw_merged, ''))) FROM 1 FOR GREATEST(0, LENGTH(TRIM(COALESCE(rc.area_raw_merged, ''))) - LENGTH(TRIM(COALESCE(rc.canonical_city, '')))))), '[^a-zA-Z0-9]+', '', 'g'))
            LEFT JOIN _tmp_pin_city_area al_pin
              ON al_ex.cha_area_id IS NULL AND al_cp.cha_area_id IS NULL AND al_po.cha_area_id IS NULL AND al_alnum.cha_area_id IS NULL AND al_city_strip.cha_area_id IS NULL
             AND rc.candidate_pincode IS NOT NULL
             AND (rc.pin_cha_state_id IS NULL OR rc.pin_cha_state_id = rc.cha_state_id)
             AND al_pin.pincode = rc.candidate_pincode
             AND al_pin.cha_state_id = rc.cha_state_id
             AND al_pin.cha_city_id = rc.cha_city_id
        ),
        classified AS (
            SELECT
                ra.*,
                CASE WHEN ra.pin_status = 'PIN_CONFLICT_BLOCKED' THEN NULL ELSE ra.candidate_pincode END AS clean_pincode,
                (ra.latitude IS NOT NULL AND ra.longitude IS NOT NULL) AS has_valid_geo,
                (COALESCE(ra.cha_category_name, ra.cleaned_category, '') ~* '(supermarket|grocery|kirana|general\s+store|departmental|fruit|vegetable|pharma|chemist|medical\s+store|cloth|garment|apparel|fashion|boutique|saree|textile|footwear|shoe|jewel|gold|electronics?|mobile|computer|laptop|appliance|furniture|hardware|electrical\s+shop|cosmetic|beauty|salon|bakery|sweet|mithai|gift|toy|book|stationery|optical|sports|pet\s+shop|florist|shopping)') AS is_retail,
                CASE
                    WHEN ra.cleaned_phone IS NOT NULL AND ra.cleaned_address IS NOT NULL THEN 'CLEAN_FULL_CONTACT'
                    WHEN ra.cleaned_phone IS NOT NULL AND ra.cleaned_address IS NULL THEN 'PHONE_ONLY_MISSING_ADDR'
                    WHEN ra.cleaned_phone IS NULL AND ra.cleaned_address IS NOT NULL THEN 'ADDR_ONLY_MISSING_PHONE'
                    ELSE 'MISSING_BOTH'
                END AS contact_segment,
                CASE
                    WHEN ra.cha_category_id IS NOT NULL THEN 'CHA_MAPPED'
                    WHEN NULLIF(TRIM(COALESCE(ra.cleaned_category, ra.raw_category, '')), '') IS NULL
                      OR ra.match_type = 'NOISE_TAG'
                      OR TRIM(COALESCE(ra.cleaned_category, ra.raw_category, '')) ~* '^(?:\d+(?:\.\d+)?\s*stars?|others?|na|n/a|null|none|-+|\[\])$'
                    THEN 'MISSING_OR_NOISE'
                    ELSE 'UNMAPPED_VALID_CAT'
                END AS category_status,
                CASE
                    WHEN ra.pin_status = 'PIN_CONFLICT_BLOCKED' THEN 'LOC_CONFLICT_BLOCKED'
                    WHEN ra.cha_state_id IS NOT NULL AND ra.cha_city_id IS NOT NULL AND ra.cha_area_id IS NOT NULL AND ra.canonical_area IS NOT NULL THEN 'LOC_VERIFIED_COMPLETE'
                    WHEN ra.cha_state_id IS NOT NULL AND ra.cha_city_id IS NOT NULL THEN 'LOC_MISSING_AREA'
                    ELSE 'LOC_INCOMPLETE'
                END AS location_status
            FROM resolved_area ra
        )
        INSERT INTO gold_mart.listing_master (
            dedup_key, business_name, cleaned_phone, secondary_phone, email, website_url,
            cleaned_address, pincode, area, city, state, cha_country_id, cha_city_id, cha_state_id,
            cha_area_id, cha_location_id, location_status, pin_status, location_conflict_reason,
            latitude, longitude, has_valid_geo,
            raw_category, cleaned_category, cha_category_id, cha_category_name,
            business_domain, is_retail,
            source_pools, primary_source_table, primary_source_id, merged_row_count,
            contact_segment, category_status, readiness_status
        )
        SELECT DISTINCT ON (dedup_key)
            dedup_key,
            business_name,
            cleaned_phone,
            secondary_phone,
            email,
            website_url,
            cleaned_address,
            clean_pincode,
            LEFT(canonical_area, 255),
            LEFT(canonical_city, 255),
            LEFT(canonical_state, 255),
            101,
            cha_city_id,
            cha_state_id,
            cha_area_id,
            cha_location_id,
            location_status,
            pin_status,
            location_conflict_reason,
            latitude,
            longitude,
            has_valid_geo,
            raw_category,
            LEFT(cleaned_category, 255),
            cha_category_id,
            LEFT(cha_category_name, 255),
            CASE WHEN is_retail THEN 'RETAIL_COMMERCE' ELSE 'SERVICES_NON_RETAIL' END,
            is_retail,
            source_pools,
            primary_source_table,
            primary_source_id,
            merged_row_count,
            contact_segment,
            category_status,
            CASE
                WHEN category_status = 'CHA_MAPPED'
                 AND contact_segment = 'CLEAN_FULL_CONTACT'
                 AND location_status = 'LOC_VERIFIED_COMPLETE'
                 AND cha_location_id IS NOT NULL
                 AND NULLIF(TRIM(business_name), '') IS NOT NULL
                 AND LOWER(TRIM(business_name)) NOT IN ('na', 'n/a', 'null', 'none', 'nan', 'unknown')
                THEN 'SYNC_READY_FULL'
                WHEN category_status = 'CHA_MAPPED' AND contact_segment = 'CLEAN_FULL_CONTACT' THEN 'ENRICH_LOCATION_NEEDED'
                WHEN category_status = 'CHA_MAPPED' THEN 'ENRICH_CONTACTS_NEEDED'
                WHEN contact_segment = 'CLEAN_FULL_CONTACT' THEN 'MAP_CATEGORY_NEEDED'
                WHEN category_status = 'UNMAPPED_VALID_CAT' THEN 'NEEDS_BOTH'
                ELSE 'NOISE_SKIP'
            END AS readiness_status
        FROM classified
        ORDER BY dedup_key, (cha_location_id IS NULL) ASC, (cha_area_id IS NULL) ASC;
    """)
    inserted = cur.rowcount

    # Pass B & D: Internal Area Enrichment using cleaned_address n-grams + valid lat/lng within same CHA city
    cur.execute(r"""
        WITH addr_missing AS (
            SELECT
                lm.master_listing_id,
                lm.cha_city_id,
                LOWER(REGEXP_REPLACE(COALESCE(lm.city, ''), '[^a-zA-Z0-9]+', '', 'g')) AS city_alnum,
                REGEXP_SPLIT_TO_ARRAY(
                    TRIM(REGEXP_REPLACE(LOWER(lm.cleaned_address), '[^a-z0-9]+', ' ', 'g')),
                    '\s+'
                ) AS words
            FROM gold_mart.listing_master lm
            WHERE lm.location_status = 'LOC_MISSING_AREA'
              AND lm.cha_city_id IS NOT NULL
              AND lm.cha_state_id IS NOT NULL
              AND lm.cleaned_address IS NOT NULL
              AND LENGTH(lm.cleaned_address) >= 6
        ),
        addr_grams AS (
            SELECT
                am.master_listing_id,
                am.cha_city_id,
                am.city_alnum,
                gs.idx,
                w_len,
                CASE w_len
                    WHEN 1 THEN am.words[gs.idx]
                    WHEN 2 THEN am.words[gs.idx] || am.words[gs.idx + 1]
                    WHEN 3 THEN am.words[gs.idx] || am.words[gs.idx + 1] || am.words[gs.idx + 2]
                END AS gram_alnum
            FROM addr_missing am
            CROSS JOIN LATERAL generate_series(1, ARRAY_LENGTH(am.words, 1)) AS gs(idx)
            CROSS JOIN (VALUES (3), (2), (1)) AS lens(w_len)
            WHERE gs.idx + w_len - 1 <= ARRAY_LENGTH(am.words, 1)
        ),
        best_addr_area AS (
            SELECT DISTINCT ON (g.master_listing_id)
                g.master_listing_id,
                al.cha_area_id,
                al.cha_location_id,
                al.canonical_area_name
            FROM addr_grams g
            JOIN _tmp_area_lookup al
              ON al.city_id = g.cha_city_id
             AND al.area_key_alnum = g.gram_alnum
             AND LENGTH(al.area_key_alnum) >= 5
             AND al.area_key_alnum <> g.city_alnum
            WHERE al.cha_location_id IS NOT NULL
            ORDER BY g.master_listing_id, g.w_len DESC, LENGTH(al.area_key_alnum) DESC, g.idx DESC, al.cha_area_id ASC
        )
        UPDATE gold_mart.listing_master lm
        SET cha_area_id = b.cha_area_id,
            cha_location_id = b.cha_location_id,
            area = LEFT(b.canonical_area_name, 255),
            location_status = 'LOC_VERIFIED_COMPLETE',
            readiness_status = CASE
                WHEN lm.category_status = 'CHA_MAPPED'
                 AND lm.contact_segment = 'CLEAN_FULL_CONTACT'
                 AND NULLIF(TRIM(lm.business_name), '') IS NOT NULL
                 AND LOWER(TRIM(lm.business_name)) NOT IN ('na', 'n/a', 'null', 'none', 'nan', 'unknown')
                THEN 'SYNC_READY_FULL'
                ELSE lm.readiness_status
            END,
            updated_at = NOW()
        FROM best_addr_area b
        WHERE lm.master_listing_id = b.master_listing_id;
    """)
    addr_enriched = cur.rowcount

    cur.execute(r"""
        WITH geo_cand AS (
            SELECT
                lm.master_listing_id,
                lm.cha_state_id,
                lm.cha_city_id,
                lm.latitude,
                lm.longitude
            FROM gold_mart.listing_master lm
            WHERE lm.cha_area_id IS NULL
              AND lm.location_status IN ('LOC_MISSING_AREA', 'LOC_INCOMPLETE')
              AND lm.has_valid_geo = TRUE
              AND lm.cha_state_id IS NOT NULL
        ),
        best_geo AS (
            SELECT
                gc.master_listing_id,
                nearest.cha_area_id,
                nearest.cha_location_id,
                nearest.area_name,
                nearest.cha_city_id,
                nearest.city_name
            FROM geo_cand gc
            CROSS JOIN LATERAL (
                SELECT
                    lmc.cha_area_id,
                    lmc.cha_location_id,
                    lmc.area_name,
                    lmc.cha_city_id,
                    lmc.city_name
                FROM ref_cha.location_master_canonical lmc
                WHERE lmc.cha_state_id = gc.cha_state_id
                  AND (gc.cha_city_id IS NULL OR lmc.cha_city_id = gc.cha_city_id)
                  AND lmc.cha_area_id IS NOT NULL
                  AND lmc.cha_location_id IS NOT NULL
                  AND lmc.latitude BETWEEN gc.latitude - 0.06 AND gc.latitude + 0.06
                  AND lmc.longitude BETWEEN gc.longitude - 0.06 AND gc.longitude + 0.06
                ORDER BY ((lmc.latitude - gc.latitude) * (lmc.latitude - gc.latitude)
                        + (lmc.longitude - gc.longitude) * (lmc.longitude - gc.longitude)) ASC
                LIMIT 1
            ) nearest
        )
        UPDATE gold_mart.listing_master lm
        SET cha_area_id = bg.cha_area_id,
            cha_location_id = bg.cha_location_id,
            area = LEFT(bg.area_name, 255),
            cha_city_id = COALESCE(lm.cha_city_id, bg.cha_city_id),
            city = COALESCE(NULLIF(TRIM(lm.city), ''), LEFT(bg.city_name, 255)),
            location_status = 'LOC_VERIFIED_COMPLETE',
            readiness_status = CASE
                WHEN lm.category_status = 'CHA_MAPPED'
                 AND lm.contact_segment = 'CLEAN_FULL_CONTACT'
                 AND NULLIF(TRIM(lm.business_name), '') IS NOT NULL
                 AND LOWER(TRIM(lm.business_name)) NOT IN ('na', 'n/a', 'null', 'none', 'nan', 'unknown')
                THEN 'SYNC_READY_FULL'
                ELSE lm.readiness_status
            END,
            updated_at = NOW()
        FROM best_geo bg
        WHERE lm.master_listing_id = bg.master_listing_id;
    """)
    geo_enriched = cur.rowcount

    print(f"[1/3] Built gold_mart.listing_master: {inserted:,} canonical listings (addr_enriched={addr_enriched:,}, geo_enriched={geo_enriched:,}) in {time.time() - t0:.1f}s")
    return {"listing_master_count": inserted, "addr_enriched": addr_enriched, "geo_enriched": geo_enriched}


def build_product_master_prep_sql(conn, cur) -> Dict[str, Any]:
    t0 = time.time()
    cur.execute("TRUNCATE TABLE gold_mart.product_master_prep;")
    conn.commit()

    # Load converted ASIN/source pairs cleanly by marketplace chunk to keep PostgreSQL work_mem tiny (<= 32MB)
    cur.execute("SELECT DISTINCT marketplace_name FROM public.product_master ORDER BY 1;")
    marketplaces = [r[0] for r in cur.fetchall() if r[0]]
    total_inserted = 0

    for mp in marketplaces:
        cur.execute("SET LOCAL work_mem = '32MB';")
        cur.execute("""
            WITH mp_offers AS (
                SELECT source_id,
                       CASE WHEN BOOL_OR(affiliate_status = 'CONVERTED') THEN 'CONVERTED'
                            ELSE MAX(COALESCE(NULLIF(TRIM(affiliate_status), ''), 'PENDING'))
                       END AS affiliate_status
                FROM public.product_master_offer
                WHERE platform = %s
                GROUP BY source_id
            ),
            prep AS (
                SELECT
                    pm.id::bigint AS product_id,
                    LEFT(COALESCE(pm.marketplace_name, 'Unknown'), 80) AS marketplace_name,
                    LEFT(pm.asin, 100) AS asin,
                    COALESCE(NULLIF(TRIM(pm.product_name), ''), 'Unnamed Product') AS product_name,
                    LEFT(NULLIF(TRIM(pm.brand), ''), 255) AS brand,
                    pm.price::numeric(12, 2) AS price,
                    CASE
                        WHEN UPPER(TRIM(COALESCE(pm.img_url, ''))) IN ('','NA','N/A','NULL','NONE','-') THEN NULL
                        ELSE TRIM(pm.img_url)
                    END AS clean_img,
                    pm.product_category_id,
                    pcm.category_path AS pcm_category_path,
                    pcc.cha_product_category_id,
                    LEFT(pcc.cha_product_category_name, 255) AS cha_product_category_name,
                    LEFT(COALESCE(o.affiliate_status, 'PENDING'), 30) AS affiliate_status
                FROM public.product_master pm
                LEFT JOIN public.product_category_master pcm ON pm.product_category_id = pcm.id
                LEFT JOIN ref_cha.product_category_crosswalk pcc ON pm.product_category_id = pcc.pcm_id
                LEFT JOIN mp_offers o ON o.source_id = pm.asin
                WHERE pm.marketplace_name = %s
            ),
            classified AS (
                SELECT
                    *,
                    CASE
                        WHEN COALESCE(price, 0) > 0 AND clean_img IS NOT NULL THEN 'CLEAN_COMPLETE'
                        WHEN COALESCE(price, 0) > 0 AND clean_img IS NULL THEN 'MISSING_IMAGE_ONLY'
                        WHEN COALESCE(price, 0) <= 0 AND clean_img IS NOT NULL THEN 'MISSING_OR_ZERO_PRICE'
                        ELSE 'MISSING_MULTIPLE'
                    END AS quality_segment,
                    CASE
                        WHEN cha_product_category_id IS NOT NULL THEN 'CHA_MAPPED'
                        WHEN product_category_id IS NOT NULL AND product_category_id > 0 THEN 'PCM_ONLY'
                        ELSE 'UNMAPPED'
                    END AS category_status
                FROM prep
            )
            INSERT INTO gold_mart.product_master_prep (
                product_id, marketplace_name, asin, product_name, brand, price, img_url,
                product_category_id, pcm_category_path, cha_product_category_id, cha_product_category_name,
                affiliate_status, quality_segment, category_status, readiness_status
            )
            SELECT
                product_id, marketplace_name, asin, product_name, brand, price, clean_img,
                product_category_id, pcm_category_path, cha_product_category_id, cha_product_category_name,
                affiliate_status,
                quality_segment,
                category_status,
                CASE
                    WHEN quality_segment = 'CLEAN_COMPLETE' AND category_status = 'CHA_MAPPED' THEN 'SYNC_READY_FULL'
                    WHEN quality_segment = 'MISSING_IMAGE_ONLY' AND category_status = 'CHA_MAPPED' THEN 'READY_NO_IMAGE'
                    WHEN quality_segment IN ('CLEAN_COMPLETE', 'MISSING_IMAGE_ONLY') THEN 'MAP_CATEGORY_NEEDED'
                    ELSE 'FIX_PRICE_OR_DATA'
                END AS readiness_status
            FROM classified;
        """, (mp, mp))
        total_inserted += cur.rowcount
        conn.commit()
    print(f"[2/3] Built gold_mart.product_master_prep: {total_inserted:,} products in {time.time() - t0:.1f}s")
    return {"product_master_prep_count": total_inserted}


def build_snapshot_payload(cur) -> Dict[str, Any]:
    t0 = time.time()
    cur.execute("SELECT COUNT(*) FROM public.master_table;")
    raw_master_count = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM public.item_data;")
    raw_item_count = int(cur.fetchone()[0])

    cur.execute("""
        SELECT
            COUNT(*) AS total_listings,
            COUNT(*) FILTER (WHERE contact_segment = 'CLEAN_FULL_CONTACT') AS clean_contacts_total,
            COUNT(*) FILTER (WHERE contact_segment <> 'CLEAN_FULL_CONTACT') AS missing_contacts_total,
            COUNT(*) FILTER (WHERE readiness_status = 'SYNC_READY_FULL') AS sync_ready_full,
            COUNT(*) FILTER (WHERE category_status = 'CHA_MAPPED') AS cha_category_mapped,
            COUNT(*) FILTER (WHERE has_valid_geo) AS with_valid_geo,
            COALESCE(SUM(merged_row_count), 0) AS raw_rows_collapsed,
            COUNT(*) FILTER (WHERE source_pools = 'master_table') AS pool_master_only,
            COUNT(*) FILTER (WHERE source_pools = 'item_data') AS pool_item_only,
            COUNT(*) FILTER (WHERE source_pools = 'both') AS pool_both_enriched,
            COUNT(*) FILTER (WHERE location_status = 'LOC_VERIFIED_COMPLETE') AS loc_verified_complete,
            COUNT(*) FILTER (WHERE location_status = 'LOC_MISSING_AREA') AS loc_missing_area_blocked,
            COUNT(*) FILTER (WHERE location_status = 'LOC_CONFLICT_BLOCKED') AS loc_conflict_blocked,
            COUNT(*) FILTER (WHERE location_status = 'LOC_INCOMPLETE') AS loc_incomplete_blocked,
            COUNT(*) FILTER (WHERE pin_status = 'PIN_VERIFIED') AS pin_verified,
            COUNT(*) FILTER (WHERE pin_status = 'PIN_MISSING') AS pin_missing,
            COUNT(*) FILTER (WHERE pin_status = 'PIN_CONFLICT_BLOCKED') AS pin_conflict_blocked
        FROM gold_mart.listing_master;
    """)
    r = cur.fetchone()
    listing_summary = {
        "raw_master_table": raw_master_count,
        "raw_item_data": raw_item_count,
        "raw_combined": raw_master_count + raw_item_count,
        "canonical_listing_master": int(r[0]),
        "duplicates_collapsed": int(r[6]) - int(r[0]),
        "master_clean_contacts": int(r[1]),
        "master_missing_contacts": int(r[2]),
        "sync_ready_full": int(r[3]),
        "cha_category_mapped": int(r[4]),
        "with_valid_geo": int(r[5]),
        "pool_master_only": int(r[7]),
        "pool_item_only": int(r[8]),
        "pool_both_enriched": int(r[9]),
        "loc_verified_complete": int(r[10]),
        "loc_missing_area_blocked": int(r[11]),
        "loc_conflict_blocked": int(r[12]),
        "loc_incomplete_blocked": int(r[13]),
        "pin_verified": int(r[14]),
        "pin_missing": int(r[15]),
        "pin_conflict_blocked": int(r[16]),
    }

    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE lm.readiness_status = 'SYNC_READY_FULL' AND sp.source_id IS NULL AND ep.db_primary_id IS NULL) AS sync_ready_unsynced,
            COUNT(*) FILTER (WHERE lm.readiness_status = 'SYNC_READY_FULL' AND lm.pin_status = 'PIN_VERIFIED' AND sp.source_id IS NULL AND ep.db_primary_id IS NULL) AS sync_ready_unsynced_with_pin
        FROM gold_mart.listing_master lm
        LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
        LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text;
    """)
    unsync_r = cur.fetchone()
    listing_summary["sync_ready_unsynced"] = int(unsync_r[0] or 0)
    listing_summary["sync_ready_unsynced_with_pin"] = int(unsync_r[1] or 0)
    listing_summary["sync_ready_synced"] = max(0, listing_summary["sync_ready_full"] - listing_summary["sync_ready_unsynced"])

    cur.execute("SELECT COUNT(*) FROM gold_mart.synced_pages;")
    listing_summary["synced_pages_tracked"] = int(cur.fetchone()[0] or 0)
    cur.execute("SELECT COUNT(*) FROM ref_cha.existing_pages;")
    listing_summary["cha_existing_pages"] = int(cur.fetchone()[0] or 0)

    cur.execute("""
        SELECT
            location_status,
            pin_status,
            COUNT(*)::bigint AS total_count,
            COUNT(*) FILTER (WHERE contact_segment = 'CLEAN_FULL_CONTACT' AND category_status = 'CHA_MAPPED')::bigint AS cat_clean_count,
            COUNT(*) FILTER (WHERE readiness_status = 'SYNC_READY_FULL')::bigint AS sync_ready_count
        FROM gold_mart.listing_master
        GROUP BY 1, 2
        ORDER BY 3 DESC;
    """)
    listing_location_matrix = [
        {
            "location_status": row[0],
            "pin_status": row[1],
            "total": int(row[2]),
            "cat_clean": int(row[3]),
            "sync_ready": int(row[4]),
        }
        for row in cur.fetchall()
    ]

    cur.execute("""
        SELECT contact_segment, category_status, readiness_status, COUNT(*)::bigint AS cnt
        FROM gold_mart.listing_master
        GROUP BY 1, 2, 3
        ORDER BY 4 DESC;
    """)
    listing_matrix_cells = [
        {
            "contact_segment": row[0],
            "category_status": row[1],
            "readiness_status": row[2],
            "count": int(row[3]),
        }
        for row in cur.fetchall()
    ]

    cur.execute("""
        SELECT
            COUNT(*) AS total_products,
            COUNT(*) FILTER (WHERE quality_segment = 'CLEAN_COMPLETE') AS clean_complete,
            COUNT(*) FILTER (WHERE quality_segment = 'MISSING_IMAGE_ONLY') AS missing_image_only,
            COUNT(*) FILTER (WHERE quality_segment IN ('MISSING_OR_ZERO_PRICE', 'MISSING_MULTIPLE')) AS missing_price_or_multi,
            COUNT(*) FILTER (WHERE category_status = 'CHA_MAPPED') AS cha_category_mapped,
            COUNT(*) FILTER (WHERE affiliate_status = 'CONVERTED') AS affiliate_converted,
            COUNT(*) FILTER (WHERE readiness_status = 'SYNC_READY_FULL') AS sync_ready_full
        FROM gold_mart.product_master_prep;
    """)
    pr = cur.fetchone()
    product_summary = {
        "total_products": int(pr[0]),
        "clean_complete": int(pr[1]),
        "missing_image_only": int(pr[2]),
        "missing_price_or_multi": int(pr[3]),
        "cha_category_mapped": int(pr[4]),
        "affiliate_converted": int(pr[5]),
        "sync_ready_full": int(pr[6]),
    }

    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE pmp.readiness_status = 'SYNC_READY_FULL' AND sci.source_product_id IS NULL) AS prod_unsynced_ready,
            COUNT(*) FILTER (
                WHERE pmp.readiness_status = 'SYNC_READY_FULL'
                  AND sci.source_product_id IS NULL
                  AND EXISTS (SELECT 1 FROM ref_cha.cha_biz_product_bridge b WHERE b.product_category_id = pmp.cha_product_category_id AND b.is_verified = TRUE)
            ) AS prod_unsynced_bridged
        FROM gold_mart.product_master_prep pmp
        LEFT JOIN gold_mart.synced_catalog_items sci ON sci.source_product_id = pmp.product_id;
    """)
    pu_r = cur.fetchone()
    product_summary["unsynced_ready"] = int(pu_r[0] or 0)
    product_summary["unsynced_ready_bridged"] = int(pu_r[1] or 0)
    cur.execute("SELECT COUNT(*) FROM gold_mart.synced_catalog_items;")
    product_summary["synced_catalog_items"] = int(cur.fetchone()[0] or 0)
    cur.execute("SELECT COUNT(*) FROM gold_mart.synced_affiliate_products WHERE stage = 'SYNCED';")
    product_summary["synced_affiliate_products"] = int(cur.fetchone()[0] or 0)

    cur.execute("""
        SELECT
            marketplace_name,
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE quality_segment = 'CLEAN_COMPLETE') AS clean_complete,
            COUNT(*) FILTER (WHERE quality_segment = 'MISSING_IMAGE_ONLY') AS missing_image,
            COUNT(*) FILTER (WHERE quality_segment IN ('MISSING_OR_ZERO_PRICE', 'MISSING_MULTIPLE')) AS missing_price_or_data,
            COUNT(*) FILTER (WHERE category_status = 'CHA_MAPPED') AS cha_mapped,
            COUNT(*) FILTER (WHERE affiliate_status = 'CONVERTED') AS affiliate_converted,
            COUNT(*) FILTER (WHERE readiness_status = 'SYNC_READY_FULL') AS sync_ready_full
        FROM gold_mart.product_master_prep
        GROUP BY marketplace_name
        ORDER BY total DESC;
    """)
    product_marketplace_matrix = [
        {
            "marketplace_name": row[0],
            "total": int(row[1]),
            "clean_complete": int(row[2]),
            "missing_image": int(row[3]),
            "missing_price_or_data": int(row[4]),
            "cha_mapped": int(row[5]),
            "affiliate_converted": int(row[6]),
            "sync_ready_full": int(row[7]),
        }
        for row in cur.fetchall()
    ]

    payload = {
        "sync_to_cha_executed": False,
        "local_database": "testpostgrey",
        "listing_summary": listing_summary,
        "listing_matrix_cells": listing_matrix_cells,
        "listing_location_matrix": listing_location_matrix,
        "product_summary": product_summary,
        "product_marketplace_matrix": product_marketplace_matrix,
    }

    cur.execute("DELETE FROM gold_mart.readiness_matrix_snapshot;")
    cur.execute(
        "INSERT INTO gold_mart.readiness_matrix_snapshot (local_only, payload) VALUES (TRUE, %s::jsonb);",
        (json.dumps(payload),),
    )
    print(f"[3/3] Refreshed gold_mart.readiness_matrix_snapshot in {time.time() - t0:.1f}s")
    return payload


def run(step: str = "all") -> Dict[str, Any]:
    conn = psycopg2.connect(DASH_URL)
    conn.autocommit = False
    cur = conn.cursor()
    try:
        _apply_ddl(cur)
        conn.commit()
        if step in ("all", "listing"):
            build_listing_master_sql(cur)
            conn.commit()
        if step in ("all", "product"):
            build_product_master_prep_sql(conn, cur)
        payload = build_snapshot_payload(cur)
        conn.commit()
        return payload
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        if not cur.closed:
            cur.close()
        if not conn.closed:
            conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prepare canonical Listing Master & Product Master locally in testpostgrey.")
    parser.add_argument("--step", choices=["all", "listing", "product", "snapshot"], default="all")
    args = parser.parse_args()
    summary = run(step=args.step)
    print(json.dumps(summary["listing_summary"], indent=2))
    print(json.dumps(summary["product_summary"], indent=2))
