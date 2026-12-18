"""
Sync Approved Clean Batch to CityHangaround
===========================================
1. Transfers N verified, clean listings from gold_mart.listing_master_clean
   (SYNC_READY_FULL) into cityhangaround.public.pages + page_category_mapping +
   page_category, owned by super admin cityhangaround@gmail.com (user_id = 1).
2. Transfers M diverse, verified, bridged products from gold_mart.product_master_prep
   (SYNC_READY_FULL & present in ref_cha.cha_biz_product_bridge) into
   cityhangaround.public.catalog_items so they appear in website Suggested search.
3. Tracks every synced entity in gold_mart.synced_pages,
   gold_mart.synced_catalog_items, and gold_mart.sync_ledger.
"""

import argparse
import hashlib
import json
import os
import re
import unicodedata
from collections import defaultdict
import psycopg2
from psycopg2.extras import execute_values

from services.location_governance_service import (
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
)

CHA_URL = (
    os.getenv("CHA_URL")
    or "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
)
DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

SUPER_ADMIN_EMAIL = "cityhangaround@gmail.com"
DEFAULT_USER_ID = 1


def slugify_page(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9\s-]", "", str(text or "")).strip().lower()
    return re.sub(r"[-\s]+", "-", text)[:120] or "store"


def normalize_name_key(name: str) -> str:
    val = unicodedata.normalize("NFKC", str(name or "")).lower().strip()
    return re.sub(r"\s+", " ", val)[:255]


def make_product_slug(name: str, used_slugs: set) -> str:
    val = unicodedata.normalize("NFKC", str(name or "")).lower().strip()
    val = val.replace("&", " and ")
    val = re.sub(r"[^a-z0-9\s-]", "", val)
    base = (re.sub(r"[-\s]+", "-", val).strip("-") or "product")[:255]
    slug = base
    if slug in used_slugs:
        suffix = hashlib.md5(name.encode("utf-8")).hexdigest()[:6]
        slug = f"{base[:248]}-{suffix}"
    idx = 2
    while slug in used_slugs:
        slug = f"{base[:245]}-{idx}"
        idx += 1
    used_slugs.add(slug)
    return slug[:280]


def clean_brand(brand):
    if not brand:
        return None
    b = str(brand).strip()
    if b.lower() in ("n/a", "na", "none", "null", "unknown", "generic", "-"):
        return None
    return b[:150]


def listing_checksum(rec: dict) -> str:
    keys = ["title", "address", "pincode", "primary_phone", "email", "website", "description", "open_hours", "category_id"]
    parts = [str(rec.get(k) or "").strip().lower() for k in keys]
    return hashlib.md5("||".join(parts).encode("utf-8")).hexdigest()


def product_checksum(rec: dict) -> str:
    parts = [
        rec["type"], rec["name_key"], str(rec["category_id"]),
        str(rec["subcategory_id"] or ""), str(rec["min_price"]),
        str(rec["mrp"]), str(rec["thumbnail_image"] or ""),
    ]
    return hashlib.md5("||".join(parts).encode("utf-8")).hexdigest()


def sync_listings(dash_conn, cha_conn, limit: int, admin_user_id: int) -> dict:
    dash_cur = dash_conn.cursor()
    cha_cur = cha_conn.cursor()

    # Verify super admin user exists in CHA
    cha_cur.execute("SELECT id, email FROM public.users WHERE id = %s;", (admin_user_id,))
    user_row = cha_cur.fetchone()
    if not user_row:
        raise RuntimeError(f"Super admin user_id={admin_user_id} not found in cityhangaround.public.users")
    print(f"[LISTINGS] Target owner verified: id={user_row[0]}, email={user_row[1]}")

    # Preload live CHA valid FK sets
    cha_cur.execute("SELECT id, city_name FROM public.cities;")
    cha_cities = {r[0]: (r[1] or "city") for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id, state_name FROM public.states;")
    cha_states = {r[0]: (r[1] or "") for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.areas;")
    cha_areas = {r[0] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.locations WHERE location_type = 'area';")
    cha_locations = {r[0] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.page_categories;")
    cha_cats = {r[0] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT LOWER(item_slug) FROM public.pages WHERE item_slug IS NOT NULL;")
    used_slugs = {r[0] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT db_primary_id FROM public.pages WHERE db_primary_id IS NOT NULL;")
    existing_db_ids = {str(r[0]).strip() for r in cha_cur.fetchall()}

    # Advance CHA sequences safely
    cha_cur.execute("SELECT setval('public.pages_id_seq', COALESCE((SELECT MAX(id) FROM public.pages), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.page_category_mapping_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_mapping), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.page_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category), 0) + 1, false);")
    cha_conn.commit()

    # Select diverse clean candidates from gold_mart.listing_master_clean (strictly requiring verified area_id + location_id)
    dash_cur.execute("""
        WITH ranked AS (
            SELECT
                master_listing_id, primary_source_id, business_name,
                cleaned_phone, email, website_url, cleaned_address, pincode,
                area, cha_area_id, cha_location_id,
                cha_city_id, cha_state_id, cha_category_id, cha_category_name,
                latitude, longitude,
                ROW_NUMBER() OVER (
                    PARTITION BY cha_category_id
                    ORDER BY (pin_status = 'PIN_VERIFIED') DESC, has_valid_geo DESC, (source_pools = 'both') DESC, master_listing_id ASC
                ) AS rn
            FROM gold_mart.listing_master_clean lm
            LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
            LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text
            WHERE lm.readiness_status = 'SYNC_READY_FULL'
              AND lm.location_status = 'LOC_VERIFIED_COMPLETE'
              AND lm.cha_city_id IS NOT NULL
              AND lm.cha_state_id IS NOT NULL
              AND lm.cha_area_id IS NOT NULL
              AND lm.cha_category_id IS NOT NULL
              AND sp.source_id IS NULL
              AND ep.db_primary_id IS NULL
        )
        SELECT
            master_listing_id, primary_source_id, business_name,
            cleaned_phone, email, website_url, cleaned_address, pincode,
            area, cha_area_id, cha_location_id,
            cha_city_id, cha_state_id, cha_category_id, cha_category_name,
            latitude, longitude
        FROM ranked
        WHERE rn <= 10
        ORDER BY rn ASC, master_listing_id ASC
        LIMIT %s;
    """, (limit * 3,))
    raw_candidates = dash_cur.fetchall()

    dash_cur.execute("""
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, started_at
        ) VALUES (%s, 'pages', %s, %s, 0, 0, 'RUNNING', NOW()) RETURNING batch_id;
    """, (f"clean_batch_{limit}_admin_1", limit, limit))
    batch_id = dash_cur.fetchone()[0]
    dash_conn.commit()

    synced = 0
    failed = 0
    categories_hit = set()

    for row in raw_candidates:
        if synced >= limit:
            break
        (
            ml_id, src_id, title, phone, email, website, addr, pin,
            area_name, area_id, location_id,
            city_id, state_id, cat_id, cat_name, lat, lng
        ) = row

        str_src_id = str(src_id).strip()
        if str_src_id in existing_db_ids:
            continue
        if (
            city_id not in cha_cities
            or state_id not in cha_states
            or area_id not in cha_areas
            or (location_id is not None and location_id not in cha_locations)
            or cat_id not in cha_cats
        ):
            continue

        title_clean = clean_location_token(title, 240)
        addr_clean = clean_location_token(addr, 300)
        phone_clean = clean_location_token(phone, 50)
        area_clean = clean_location_token(area_name, 200)
        email_clean = clean_location_token(email, 100)
        web_clean = clean_location_token(website, 250)
        pin_clean = clean_pincode(pin)

        if not title_clean or not addr_clean or not phone_clean or not area_clean:
            continue

        slug = build_clean_listing_slug(
            title_clean, area_clean, cha_cities[city_id], cha_states[state_id], used_slugs
        )

        chk = listing_checksum({
            "title": title_clean, "address": addr_clean, "pincode": pin_clean,
            "primary_phone": phone_clean, "email": email_clean, "website": web_clean,
            "category_id": str(cat_id),
        })

        try:
            cha_cur.execute("""
                INSERT INTO public.pages (
                    user_id, db_primary_id, title, item_slug, page_type,
                    category_id, country_id, state_id, city_id, area_id, location_id,
                    address, pincode, postal_code,
                    item_phone, primary_phone, item_email, email, item_website, website,
                    item_status, claim_status, ownership_status, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, 'business',
                    %s, 101, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s, %s, %s,
                    2, false, 'unclaimed', NOW(), NOW()
                ) RETURNING id;
            """, (
                admin_user_id, src_id, title_clean, slug,
                str(cat_id), state_id, city_id, area_id, location_id,
                addr_clean, pin_clean, pin_clean,
                phone_clean, phone_clean, email_clean, email_clean, web_clean, web_clean,
            ))
            cha_page_id = cha_cur.fetchone()[0]
            cha_cur.execute("""
                INSERT INTO public.page_category_mapping (
                    page_id, category_id, is_primary, sort_order, created_at, updated_at
                ) VALUES (%s, %s, true, 0, NOW(), NOW());
            """, (cha_page_id, cat_id))
            cha_cur.execute("""
                INSERT INTO public.page_category (category_id, page_id, created_at, updated_at)
                VALUES (%s, %s, NOW(), NOW());
            """, (cat_id, cha_page_id))
            cha_conn.commit()

            used_slugs.add(slug)
            existing_db_ids.add(str_src_id)
            categories_hit.add(cat_id)

            dash_cur.execute("""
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
                    user_id = EXCLUDED.user_id,
                    detail_checksum = EXCLUDED.detail_checksum,
                    last_pushed_at = NOW();
            """, (src_id, cha_page_id, title_clean, slug, cat_id, city_id, admin_user_id, chk))
            dash_conn.commit()
            synced += 1
        except Exception as exc:
            cha_conn.rollback()
            failed += 1
            dash_cur.execute("""
                INSERT INTO gold_mart.sync_error_log (
                    batch_id, target_table, source_id, error_code, error_message
                ) VALUES (%s, 'pages', %s, 'SYNC_INSERT_ERR', %s);
            """, (batch_id, src_id, str(exc)[:500]))
            dash_conn.commit()

    # Keep ref_cha.existing_pages mirrored for newly synced pages
    cha_cur.execute("SELECT COUNT(*) FROM public.pages;")
    cha_total_pages = cha_cur.fetchone()[0]
    dash_cur.execute("""
        UPDATE gold_mart.sync_ledger
        SET total_synced = %s, total_failed = %s, status = 'COMPLETED', finished_at = NOW()
        WHERE batch_id = %s;
    """, (synced, failed, batch_id))
    dash_conn.commit()

    print(f"[LISTINGS] Synced={synced}, Failed={failed}, DistinctCategories={len(categories_hit)}, CHA_TotalPages={cha_total_pages}")
    return {"synced": synced, "failed": failed, "distinct_categories": len(categories_hit), "user_id": admin_user_id}


def sync_products(dash_conn, cha_conn, limit: int) -> dict:
    dash_cur = dash_conn.cursor()
    cha_cur = cha_conn.cursor()

    # Verify bridge pairs exist in CHA
    dash_cur.execute("""
        SELECT page_category_id, product_category_id, sort_order
        FROM ref_cha.cha_biz_product_bridge
        WHERE is_verified = TRUE;
    """)
    bridge_rows = dash_cur.fetchall()
    bridged_cat_ids = sorted({r[1] for r in bridge_rows})

    cha_cur.execute("SELECT LOWER(slug), LOWER(type), LOWER(name_key), source_product_id FROM public.catalog_items;")
    existing_ci = cha_cur.fetchall()
    used_slugs = {r[0] for r in existing_ci if r[0]}
    used_keys = {(r[1], r[2]) for r in existing_ci if r[1] and r[2]}
    used_src_ids = {r[3] for r in existing_ci if r[3] is not None}

    cha_cur.execute("SELECT id, parent_id FROM public.page_product_categories;")
    ppc_parents = {r[0]: r[1] for r in cha_cur.fetchall()}

    # Advance sequences safely
    cha_cur.execute("SELECT setval('public.catalog_items_id_seq', COALESCE((SELECT MAX(id) FROM public.catalog_items), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.page_category_product_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_product_category), 0) + 1, false);")
    cha_conn.commit()

    # Pull diverse SYNC_READY_FULL bridged products from gold_mart.product_master_prep
    dash_cur.execute("""
        WITH ranked AS (
            SELECT
                pmp.product_id,
                pmp.marketplace_name,
                pmp.product_name,
                pmp.brand,
                pmp.price,
                pmp.img_url,
                pmp.cha_product_category_id,
                pmp.cha_product_category_name,
                ROW_NUMBER() OVER (
                    PARTITION BY pmp.cha_product_category_id, pmp.marketplace_name
                    ORDER BY pmp.product_id ASC
                ) AS rn
            FROM gold_mart.product_master_prep pmp
            WHERE pmp.readiness_status = 'SYNC_READY_FULL'
              AND pmp.cha_product_category_id = ANY(%s)
              AND pmp.price IS NOT NULL AND pmp.price > 0
              AND pmp.img_url IS NOT NULL AND TRIM(pmp.img_url) <> ''
        )
        SELECT product_id, marketplace_name, product_name, brand, price, img_url,
               cha_product_category_id, cha_product_category_name
        FROM ranked
        WHERE rn <= 60
        ORDER BY rn ASC, product_id ASC
        LIMIT %s;
    """, (bridged_cat_ids, limit * 4))
    candidates = dash_cur.fetchall()

    # Build round-robin diversified list of exactly `limit` fresh products
    by_cat = defaultdict(list)
    for r in candidates:
        pid, mp, pname, brand, price, img, cat_id, cat_name = r
        if pid in used_src_ids or cat_id not in ppc_parents:
            continue
        nk = normalize_name_key(pname)
        if not nk or ("product", nk.lower()) in used_keys:
            continue
        by_cat[cat_id].append(r)

    selected = []
    seen_local_keys = set()
    round_idx = 0
    cat_order = sorted(by_cat.keys())
    while len(selected) < limit and any(by_cat.values()):
        added_this_round = False
        for cid in cat_order:
            if not by_cat[cid]:
                continue
            r = by_cat[cid].pop(0)
            pid, mp, pname, brand, price, img, cat_id, cat_name = r
            nk = normalize_name_key(pname)
            if ("product", nk.lower()) in seen_local_keys:
                continue
            seen_local_keys.add(("product", nk.lower()))
            selected.append(r)
            added_this_round = True
            if len(selected) >= limit:
                break
        if not added_this_round:
            break
        round_idx += 1

    print(f"[PRODUCTS] Selected {len(selected)} fresh diverse bridged products across {len({r[6] for r in selected})} CHA categories.")

    dash_cur.execute("""
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, started_at
        ) VALUES (%s, 'public.catalog_items', %s, %s, 0, 0, 'RUNNING', NOW()) RETURNING batch_id;
    """, (f"clean_catalog_{limit}", len(selected), len(selected)))
    batch_id = dash_cur.fetchone()[0]
    dash_conn.commit()

    # Ensure all verified bridge pairs exist in CHA
    execute_values(
        cha_cur,
        """
        INSERT INTO public.page_category_product_category (
            page_category_id, product_category_id, sort_order, created_at, updated_at
        ) VALUES %s
        ON CONFLICT (page_category_id, product_category_id) DO NOTHING;
        """,
        bridge_rows,
        template="(%s, %s, %s, NOW(), NOW())",
        page_size=500,
    )

    ci_payload = []
    meta_by_key = {}
    for pid, mp, pname, brand, price, img, cat_id, cat_name in selected:
        clean_name = str(pname).strip()[:255]
        nk = normalize_name_key(clean_name)
        slug = make_product_slug(clean_name, used_slugs)
        c_brand = clean_brand(brand)
        p_val = round(float(price), 2)
        parent_id = ppc_parents.get(cat_id)
        if parent_id is not None and parent_id in ppc_parents:
            root_cat_id = parent_id
            sub_cat_id = cat_id
        else:
            root_cat_id = cat_id
            sub_cat_id = None
        short_desc = f"{clean_name} ({cat_name})"[:240]
        gallery_json = json.dumps([img])
        chk = product_checksum({
            "type": "Product", "name_key": nk, "category_id": root_cat_id,
            "subcategory_id": sub_cat_id, "min_price": p_val, "mrp": p_val,
            "thumbnail_image": img,
        })
        ci_payload.append((
            "Product", clean_name, slug, nk,
            root_cat_id, sub_cat_id, c_brand, short_desc, short_desc,
            img, gallery_json, pid, 0, p_val, p_val, p_val, "Active",
        ))
        meta_by_key[("Product", nk)] = (pid, chk)

    returned = execute_values(
        cha_cur,
        """
        INSERT INTO public.catalog_items (
            type, name, slug, name_key,
            category_id, subcategory_id, brand, short_description, description,
            thumbnail_image, gallery, source_product_id, listings_count,
            min_price, max_price, mrp, status, created_at, updated_at
        )
        VALUES %s
        ON CONFLICT (type, name_key) DO UPDATE SET
            thumbnail_image = COALESCE(EXCLUDED.thumbnail_image, public.catalog_items.thumbnail_image),
            min_price = EXCLUDED.min_price,
            max_price = EXCLUDED.max_price,
            mrp = EXCLUDED.mrp,
            updated_at = NOW()
        RETURNING id, type, name_key, slug, category_id, subcategory_id, status;
        """,
        ci_payload,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, NOW(), NOW())",
        page_size=250,
        fetch=True,
    )
    cha_conn.commit()

    synced_records = []
    for cha_id, itype, nk, slug, cat_id, sub_id, status in returned:
        src_pid, chk = meta_by_key.get((itype, nk), (None, None))
        synced_records.append((None, src_pid, cha_id, itype, nk, slug, cat_id, sub_id, chk, status))

    execute_values(
        dash_cur,
        """
        INSERT INTO gold_mart.synced_catalog_items (
            staged_id, source_product_id, cha_catalog_item_id, type, name_key,
            slug, category_id, subcategory_id, detail_checksum, status, last_synced_at
        ) VALUES %s
        ON CONFLICT (type, name_key) DO UPDATE SET
            cha_catalog_item_id = EXCLUDED.cha_catalog_item_id,
            detail_checksum = EXCLUDED.detail_checksum,
            last_synced_at = NOW();
        """,
        synced_records,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
        page_size=250,
    )

    dash_cur.execute("""
        UPDATE gold_mart.sync_ledger
        SET total_synced = %s, total_failed = 0, status = 'COMPLETED', finished_at = NOW()
        WHERE batch_id = %s;
    """, (len(returned), batch_id))
    dash_conn.commit()

    print(f"[PRODUCTS] Synced={len(returned)} catalog items -> cityhangaround.public.catalog_items")
    return {
        "synced": len(returned),
        "distinct_categories": len({r[4] for r in returned}),
        "distinct_marketplaces": len({r[1] for r in selected}),
    }


def main():
    parser = argparse.ArgumentParser(description="Sync approved clean listings & bridged products to CityHangaround.")
    parser.add_argument("--listings", type=int, default=200)
    parser.add_argument("--products", type=int, default=2000)
    parser.add_argument("--admin-user-id", type=int, default=DEFAULT_USER_ID)
    args = parser.parse_args()

    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = False
    cha_conn = psycopg2.connect(CHA_URL)
    cha_conn.autocommit = False
    try:
        l_res = sync_listings(dash_conn, cha_conn, args.listings, args.admin_user_id) if args.listings > 0 else {"skipped": True}
        p_res = sync_products(dash_conn, cha_conn, args.products) if args.products > 0 else {"skipped": True}
        print("\n=== APPROVED BATCH SYNC SUMMARY ===")
        print(json.dumps({"listings": l_res, "products": p_res}, indent=2))
    finally:
        cha_conn.close()
        dash_conn.close()


if __name__ == "__main__":
    main()
