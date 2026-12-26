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
   gold_mart.synced_catalog_items, and gold_mart.sync_ledger, and refreshes
   readiness snapshots cleanly after completion.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
import unicodedata

import psycopg2
from psycopg2.extras import execute_values

from services.db_dsn import connect_cha, connect_dash
from services.location_governance_service import (
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
)

SUPER_ADMIN_EMAIL = "cityhangaround@gmail.com"
DEFAULT_USER_ID = 1


def slugify_page(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9\s-]", "", str(text or "")).strip().lower()
    return re.sub(r"[-\s]+", "-", text)[:120] or "store"


def normalize_name_key(name: str) -> str:
    val = unicodedata.normalize("NFKC", str(name or "")).lower().strip()
    return re.sub(r"\s+", " ", val)[:255]


def make_product_slug(
    name: str, used_slugs: set, brand: str | None = None, cat_name: str | None = None
) -> str:
    """Build deterministic product slug without random hex suffixes or NA segments."""
    def _slug_part(raw: str | None, fallback: str = "") -> str:
        val = unicodedata.normalize("NFKC", str(raw or "")).lower().strip()
        val = val.replace("&", " and ")
        val = re.sub(r"[^a-z0-9\s-]", "", val)
        tokens = [
            t
            for t in re.sub(r"[-\s]+", "-", val).strip("-").split("-")
            if t and t not in {"na", "nan", "null", "none", "n", "a"}
        ]
        out = "-".join(tokens)
        return out or fallback

    base = _slug_part(name, "product")[:240]
    candidates = [base]
    brand_slug = _slug_part(brand)
    cat_slug = _slug_part(cat_name)
    if brand_slug:
        candidates.append(f"{base[:200]}-{brand_slug[:35]}")
    if cat_slug:
        candidates.append(f"{base[:200]}-{cat_slug[:35]}")
    if brand_slug and cat_slug:
        candidates.append(f"{base[:180]}-{brand_slug[:25]}-{cat_slug[:25]}")

    slug = None
    for cand in candidates:
        cand_trim = cand[:255].strip("-")
        if cand_trim and cand_trim not in used_slugs:
            slug = cand_trim
            break

    if not slug:
        idx = 2
        while True:
            cand = f"{base[:245]}-{idx}"
            if cand not in used_slugs:
                slug = cand
                break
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


def _insert_single_listing(cha_cur, dash_cur, cha_conn, dash_conn, batch_id: int, item: dict) -> bool:
    """Atomic row-by-row fallback when a bulk chunk encounters a constraint error."""
    try:
        cha_cur.execute(
            """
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
            """,
            item["cha_tuple"],
        )
        cha_page_id = cha_cur.fetchone()[0]
        cha_cur.execute(
            """
            INSERT INTO public.page_category_mapping (
                page_id, category_id, is_primary, sort_order, created_at, updated_at
            ) VALUES (%s, %s, true, 0, NOW(), NOW());
            """,
            (cha_page_id, item["cat_id"]),
        )
        cha_cur.execute(
            """
            INSERT INTO public.page_category (category_id, page_id, created_at, updated_at)
            VALUES (%s, %s, NOW(), NOW());
            """,
            (item["cat_id"], cha_page_id),
        )
        cha_conn.commit()

        dash_cur.execute(
            """
            INSERT INTO gold_mart.synced_pages (
                source_id, cha_page_id, title, item_slug, category_id, city_id, area_id,
                user_id, claim_status, ownership_status, detail_checksum,
                protection_status, sync_direction, last_pushed_at, last_cha_updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s,
                %s, false, 'unclaimed', %s,
                'PROTECTED_AUTO_SYNC', 'FORWARD_PUSHED', NOW(), NOW()
            ) ON CONFLICT (source_id) DO UPDATE SET
                cha_page_id = EXCLUDED.cha_page_id,
                area_id = COALESCE(EXCLUDED.area_id, gold_mart.synced_pages.area_id),
                item_slug = EXCLUDED.item_slug,
                user_id = EXCLUDED.user_id,
                detail_checksum = EXCLUDED.detail_checksum,
                last_pushed_at = NOW();
            """,
            (
                item["src_id"], cha_page_id, item["title"], item["slug"], item["cat_id"],
                item["city_id"], item["area_id"], item["admin_user_id"], item["chk"],
            ),
        )
        dash_cur.execute(
            """
            INSERT INTO ref_cha.existing_pages (id, db_primary_id, title, item_slug, city_id, area_id)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING;
            """,
            (cha_page_id, item["str_src_id"], item["title"], item["slug"], item["city_id"], item["area_id"]),
        )
        dash_conn.commit()
        return True
    except Exception as exc:
        cha_conn.rollback()
        dash_cur.execute(
            """
            INSERT INTO gold_mart.sync_error_log (
                batch_id, target_table, source_id, error_code, error_message
            ) VALUES (%s, 'pages', %s, 'SYNC_INSERT_ERR', %s);
            """,
            (batch_id, item["src_id"], str(exc)[:500]),
        )
        dash_conn.commit()
        return False


def _flush_listing_chunk(cha_cur, dash_cur, cha_conn, dash_conn, batch_id: int, chunk: List[dict]) -> Tuple[int, int]:
    """Bulk-insert a chunk of validated listings into CHA and mirror to testpostgrey."""
    if not chunk:
        return 0, 0
    try:
        returned = execute_values(
            cha_cur,
            """
            INSERT INTO public.pages (
                user_id, db_primary_id, title, item_slug, page_type,
                category_id, country_id, state_id, city_id, area_id, location_id,
                address, pincode, postal_code,
                item_phone, primary_phone, item_email, email, item_website, website,
                item_status, claim_status, ownership_status, created_at, updated_at
            ) VALUES %s
            RETURNING id, db_primary_id, item_slug, category_id, city_id, area_id;
            """,
            [c["cha_tuple"] for c in chunk],
            template="(%s, %s, %s, %s, 'business', %s, 101, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 2, false, 'unclaimed', NOW(), NOW())",
            page_size=100,
            fetch=True,
        )
        by_src = {c["str_src_id"]: c for c in chunk}
        pcm_rows = []
        pc_rows = []
        sp_rows = []
        ep_rows = []
        for cha_page_id, db_pid, slug, _cat_str, city_id, area_id in returned:
            src_key = str(db_pid).strip()
            meta = by_src.get(src_key)
            if not meta:
                continue
            cat_id = meta["cat_id"]
            pcm_rows.append((cha_page_id, cat_id))
            pc_rows.append((cat_id, cha_page_id))
            sp_rows.append((
                meta["src_id"], cha_page_id, meta["title"], slug, cat_id,
                city_id, area_id, meta["admin_user_id"], meta["chk"],
            ))
            ep_rows.append((cha_page_id, src_key, meta["title"], slug, city_id, area_id))

        execute_values(
            cha_cur,
            """
            INSERT INTO public.page_category_mapping (
                page_id, category_id, is_primary, sort_order, created_at, updated_at
            ) VALUES %s;
            """,
            pcm_rows,
            template="(%s, %s, true, 0, NOW(), NOW())",
            page_size=250,
        )
        execute_values(
            cha_cur,
            """
            INSERT INTO public.page_category (category_id, page_id, created_at, updated_at)
            VALUES %s;
            """,
            pc_rows,
            template="(%s, %s, NOW(), NOW())",
            page_size=250,
        )
        cha_conn.commit()

        execute_values(
            dash_cur,
            """
            INSERT INTO gold_mart.synced_pages (
                source_id, cha_page_id, title, item_slug, category_id, city_id, area_id,
                user_id, claim_status, ownership_status, detail_checksum,
                protection_status, sync_direction, last_pushed_at, last_cha_updated_at
            ) VALUES %s
            ON CONFLICT (source_id) DO UPDATE SET
                cha_page_id = EXCLUDED.cha_page_id,
                area_id = COALESCE(EXCLUDED.area_id, gold_mart.synced_pages.area_id),
                item_slug = EXCLUDED.item_slug,
                user_id = EXCLUDED.user_id,
                detail_checksum = EXCLUDED.detail_checksum,
                last_pushed_at = NOW();
            """,
            sp_rows,
            template="(%s, %s, %s, %s, %s, %s, %s, %s, false, 'unclaimed', %s, 'PROTECTED_AUTO_SYNC', 'FORWARD_PUSHED', NOW(), NOW())",
            page_size=250,
        )
        execute_values(
            dash_cur,
            """
            INSERT INTO ref_cha.existing_pages (id, db_primary_id, title, item_slug, city_id, area_id)
            VALUES %s ON CONFLICT DO NOTHING;
            """,
            ep_rows,
            page_size=250,
        )
        dash_conn.commit()
        return len(returned), 0
    except Exception:
        cha_conn.rollback()
        dash_conn.rollback()
        ok = 0
        fail = 0
        for item in chunk:
            if _insert_single_listing(cha_cur, dash_cur, cha_conn, dash_conn, batch_id, item):
                ok += 1
            else:
                fail += 1
        return ok, fail


def sync_listings(
    dash_conn,
    cha_conn,
    limit: int,
    admin_user_id: int = DEFAULT_USER_ID,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    chunk_size: int = 100,
) -> dict:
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

    dash_cur.execute(
        """
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, started_at
        ) VALUES (%s, 'pages', %s, %s, 0, 0, 'RUNNING', NOW()) RETURNING batch_id;
        """,
        (f"clean_batch_{limit}_admin_{admin_user_id}", limit, limit),
    )
    batch_id = dash_cur.fetchone()[0]
    dash_conn.commit()

    synced = 0
    failed = 0
    skipped = 0
    stopped = False
    categories_hit = set()
    seen_master_ids = set()
    pending_chunk: List[dict] = []

    diverse_mode = limit <= 2000
    while synced < limit:
        if cancel_check and cancel_check():
            stopped = True
            break

        remaining = limit - synced
        fetch_cap = min(2000, max(remaining * 2, 200))
        if diverse_mode:
            dash_cur.execute(
                """
                WITH ranked AS (
                    SELECT
                        lm.master_listing_id, lm.primary_source_id, lm.business_name,
                        lm.cleaned_phone, lm.email, lm.website_url, lm.cleaned_address, lm.pincode,
                        lm.area, lm.cha_area_id, lm.cha_location_id,
                        lm.cha_city_id, lm.cha_state_id, lm.cha_category_id, lm.cha_category_name,
                        ROW_NUMBER() OVER (
                            PARTITION BY lm.cha_category_id
                            ORDER BY (lm.pin_status = 'PIN_VERIFIED') DESC, lm.has_valid_geo DESC,
                                     (lm.source_pools = 'both') DESC, lm.master_listing_id ASC
                        ) AS rn
                    FROM gold_mart.listing_master lm
                    LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
                    LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text
                    WHERE lm.contact_segment = 'CLEAN_FULL_CONTACT'
                      AND lm.readiness_status = 'SYNC_READY_FULL'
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
                    cha_city_id, cha_state_id, cha_category_id, cha_category_name
                FROM ranked
                WHERE rn <= 10
                ORDER BY rn ASC, master_listing_id ASC
                LIMIT %s;
                """,
                (fetch_cap,),
            )
            diverse_mode = False
        else:
            dash_cur.execute(
                """
                SELECT
                    lm.master_listing_id, lm.primary_source_id, lm.business_name,
                    lm.cleaned_phone, lm.email, lm.website_url, lm.cleaned_address, lm.pincode,
                    lm.area, lm.cha_area_id, lm.cha_location_id,
                    lm.cha_city_id, lm.cha_state_id, lm.cha_category_id, lm.cha_category_name
                FROM gold_mart.listing_master lm
                LEFT JOIN gold_mart.synced_pages sp ON sp.source_id = lm.primary_source_id
                LEFT JOIN ref_cha.existing_pages ep ON ep.db_primary_id = lm.primary_source_id::text
                WHERE lm.contact_segment = 'CLEAN_FULL_CONTACT'
                  AND lm.readiness_status = 'SYNC_READY_FULL'
                  AND lm.location_status = 'LOC_VERIFIED_COMPLETE'
                  AND lm.cha_city_id IS NOT NULL
                  AND lm.cha_state_id IS NOT NULL
                  AND lm.cha_area_id IS NOT NULL
                  AND lm.cha_category_id IS NOT NULL
                  AND sp.source_id IS NULL
                  AND ep.db_primary_id IS NULL
                ORDER BY (lm.pin_status = 'PIN_VERIFIED') DESC, lm.master_listing_id ASC
                LIMIT %s;
                """,
                (fetch_cap,),
            )

        rows = dash_cur.fetchall()
        new_rows = [r for r in rows if r[0] not in seen_master_ids]
        if not new_rows:
            break

        for row in new_rows:
            if synced + len(pending_chunk) >= limit:
                break
            ml_id, src_id, title, phone, email, website, addr, pin, area_name, area_id, location_id, city_id, state_id, cat_id, _cat_name = row
            seen_master_ids.add(ml_id)

            str_src_id = str(src_id).strip()
            if str_src_id in existing_db_ids:
                skipped += 1
                continue
            if (
                city_id not in cha_cities
                or state_id not in cha_states
                or area_id not in cha_areas
                or (location_id is not None and location_id not in cha_locations)
                or cat_id not in cha_cats
            ):
                skipped += 1
                continue

            title_clean = clean_location_token(title, 240)
            addr_clean = clean_location_token(addr, 300)
            phone_clean = clean_location_token(phone, 50)
            area_clean = clean_location_token(area_name, 200)
            email_clean = clean_location_token(email, 100)
            web_clean = clean_location_token(website, 250)
            pin_clean = clean_pincode(pin)

            if not title_clean or not addr_clean or not phone_clean or not area_clean:
                skipped += 1
                continue

            slug = build_clean_listing_slug(
                title_clean, area_clean, cha_cities[city_id], cha_states[state_id], used_slugs
            )
            chk = listing_checksum({
                "title": title_clean, "address": addr_clean, "pincode": pin_clean,
                "primary_phone": phone_clean, "email": email_clean, "website": web_clean,
                "category_id": str(cat_id),
            })

            used_slugs.add(slug)
            existing_db_ids.add(str_src_id)
            categories_hit.add(cat_id)
            pending_chunk.append({
                "src_id": src_id,
                "str_src_id": str_src_id,
                "title": title_clean,
                "slug": slug,
                "cat_id": cat_id,
                "city_id": city_id,
                "area_id": area_id,
                "admin_user_id": admin_user_id,
                "chk": chk,
                "cha_tuple": (
                    admin_user_id, src_id, title_clean, slug,
                    str(cat_id), state_id, city_id, area_id, location_id,
                    addr_clean, pin_clean, pin_clean,
                    phone_clean, phone_clean, email_clean, email_clean, web_clean, web_clean,
                ),
            })

            if len(pending_chunk) >= chunk_size:
                if cancel_check and cancel_check():
                    stopped = True
                    break
                ok_c, fail_c = _flush_listing_chunk(cha_cur, dash_cur, cha_conn, dash_conn, batch_id, pending_chunk)
                synced += ok_c
                failed += fail_c
                pending_chunk = []
                if progress_cb:
                    progress_cb({
                        "total_candidates": limit,
                        "processed": synced + failed,
                        "synced": synced,
                        "failed": failed,
                        "skipped": skipped,
                    })

        if pending_chunk and not stopped:
            ok_c, fail_c = _flush_listing_chunk(cha_cur, dash_cur, cha_conn, dash_conn, batch_id, pending_chunk)
            synced += ok_c
            failed += fail_c
            pending_chunk = []
            if progress_cb:
                progress_cb({
                    "total_candidates": limit,
                    "processed": synced + failed,
                    "synced": synced,
                    "failed": failed,
                    "skipped": skipped,
                })

    cha_cur.execute("SELECT COUNT(*) FROM public.pages;")
    cha_total_pages = cha_cur.fetchone()[0]
    dash_cur.execute(
        """
        UPDATE gold_mart.sync_ledger
        SET total_synced = %s, total_failed = %s, status = %s, finished_at = NOW()
        WHERE batch_id = %s;
        """,
        (synced, failed, "STOPPED" if stopped else ("COMPLETED" if failed == 0 else "COMPLETED_WITH_ERRORS"), batch_id),
    )
    dash_conn.commit()

    print(f"[LISTINGS] Synced={synced}, Failed={failed}, DistinctCategories={len(categories_hit)}, CHA_TotalPages={cha_total_pages}")
    return {
        "synced": synced,
        "failed": failed,
        "skipped": skipped,
        "stopped": stopped,
        "distinct_categories": len(categories_hit),
        "user_id": admin_user_id,
    }


def sync_products(
    dash_conn,
    cha_conn,
    limit: int,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    chunk_size: int = 1000,
) -> dict:
    dash_cur = dash_conn.cursor()
    cha_cur = cha_conn.cursor()

    # Verify bridge pairs exist in CHA
    dash_cur.execute(
        """
        SELECT page_category_id, product_category_id, COALESCE(sort_order, 0)
        FROM ref_cha.cha_biz_product_bridge
        WHERE is_verified = TRUE;
        """
    )
    bridge_rows = dash_cur.fetchall()
    bridged_cat_ids = sorted({r[1] for r in bridge_rows})

    cha_cur.execute("SELECT LOWER(slug), LOWER(type), LOWER(name_key), source_product_id FROM public.catalog_items;")
    existing_ci = cha_cur.fetchall()
    used_slugs = {r[0] for r in existing_ci if r[0]}
    used_keys = {(r[1], r[2]) for r in existing_ci if r[1] and r[2]}
    used_src_ids = {r[3] for r in existing_ci if r[3] is not None}

    cha_cur.execute("SELECT id, parent_id FROM public.page_product_categories;")
    ppc_parents = {r[0]: r[1] for r in cha_cur.fetchall()}
    cha_cur.execute("SELECT id FROM public.page_categories;")
    valid_pc = {r[0] for r in cha_cur.fetchall()}
    valid_bridge_rows = [r for r in bridge_rows if r[0] in valid_pc and r[1] in ppc_parents]

    # Advance sequences safely
    cha_cur.execute("SELECT setval('public.catalog_items_id_seq', COALESCE((SELECT MAX(id) FROM public.catalog_items), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.page_category_product_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_product_category), 0) + 1, false);")
    cha_conn.commit()

    # Ensure verified bridge pairs exist in CHA
    if valid_bridge_rows:
        execute_values(
            cha_cur,
            """
            INSERT INTO public.page_category_product_category (
                page_category_id, product_category_id, sort_order, created_at, updated_at
            ) VALUES %s
            ON CONFLICT (page_category_id, product_category_id) DO NOTHING;
            """,
            valid_bridge_rows,
            template="(%s, %s, %s, NOW(), NOW())",
            page_size=500,
        )
        cha_conn.commit()

    dash_cur.execute(
        """
        INSERT INTO gold_mart.sync_ledger (
            batch_name, target_table, total_staged, total_valid, total_synced, total_failed, status, started_at
        ) VALUES (%s, 'public.catalog_items', %s, %s, 0, 0, 'RUNNING', NOW()) RETURNING batch_id;
        """,
        (f"clean_catalog_{limit}", limit, limit),
    )
    batch_id = dash_cur.fetchone()[0]
    dash_conn.commit()

    total_synced = 0
    total_skipped = 0
    categories_hit = set()
    marketplaces_hit = set()
    stopped = False
    last_product_id = 0
    diverse_round = limit <= 5000

    while total_synced < limit:
        if cancel_check and cancel_check():
            stopped = True
            break

        want = min(chunk_size, limit - total_synced)
        if diverse_round:
            dash_cur.execute(
                """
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
                    LEFT JOIN gold_mart.synced_catalog_items sci ON sci.source_product_id = pmp.product_id
                    WHERE pmp.readiness_status = 'SYNC_READY_FULL'
                      AND pmp.cha_product_category_id = ANY(%s)
                      AND pmp.price IS NOT NULL AND pmp.price > 0
                      AND pmp.img_url IS NOT NULL AND TRIM(pmp.img_url) <> ''
                      AND sci.source_product_id IS NULL
                )
                SELECT product_id, marketplace_name, product_name, brand, price, img_url,
                       cha_product_category_id, cha_product_category_name
                FROM ranked
                WHERE rn <= 60
                ORDER BY rn ASC, product_id ASC
                LIMIT %s;
                """,
                (bridged_cat_ids, want * 4),
            )
            diverse_round = False
            candidates = dash_cur.fetchall()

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
            cat_order = sorted(by_cat.keys())
            while len(selected) < want and any(by_cat.values()):
                added_this_round = False
                for cid in cat_order:
                    if not by_cat[cid]:
                        continue
                    r = by_cat[cid].pop(0)
                    nk = normalize_name_key(r[2])
                    if ("product", nk.lower()) in used_keys:
                        continue
                    used_keys.add(("product", nk.lower()))
                    used_src_ids.add(r[0])
                    selected.append(r)
                    added_this_round = True
                    if len(selected) >= want:
                        break
                if not added_this_round:
                    break
        else:
            dash_cur.execute(
                """
                SELECT pmp.product_id, pmp.marketplace_name, pmp.product_name, pmp.brand,
                       pmp.price, pmp.img_url, pmp.cha_product_category_id, pmp.cha_product_category_name
                FROM gold_mart.product_master_prep pmp
                LEFT JOIN gold_mart.synced_catalog_items sci ON sci.source_product_id = pmp.product_id
                WHERE pmp.product_id > %s
                  AND pmp.readiness_status = 'SYNC_READY_FULL'
                  AND pmp.cha_product_category_id = ANY(%s)
                  AND pmp.price IS NOT NULL AND pmp.price > 0
                  AND pmp.img_url IS NOT NULL AND TRIM(pmp.img_url) <> ''
                  AND sci.source_product_id IS NULL
                ORDER BY pmp.product_id ASC
                LIMIT %s;
                """,
                (last_product_id, bridged_cat_ids, want * 3),
            )
            candidates = dash_cur.fetchall()
            if not candidates:
                break
            selected = []
            for r in candidates:
                pid, mp, pname, brand, price, img, cat_id, cat_name = r
                last_product_id = max(last_product_id, pid)
                if pid in used_src_ids or cat_id not in ppc_parents:
                    total_skipped += 1
                    continue
                nk = normalize_name_key(pname)
                if not nk or ("product", nk.lower()) in used_keys:
                    total_skipped += 1
                    continue
                used_keys.add(("product", nk.lower()))
                used_src_ids.add(pid)
                selected.append(r)
                if len(selected) >= want:
                    break

        if not selected:
            if not candidates:
                break
            continue

        ci_payload = []
        meta_by_key = {}
        for pid, mp, pname, brand, price, img, cat_id, cat_name in selected:
            clean_name = str(pname).strip()[:255]
            nk = normalize_name_key(clean_name)
            c_brand = clean_brand(brand)
            slug = make_product_slug(clean_name, used_slugs, brand=c_brand, cat_name=cat_name)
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
            marketplaces_hit.add(mp)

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
            categories_hit.add(cat_id)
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
        dash_conn.commit()

        total_synced += len(returned)
        if progress_cb:
            progress_cb({
                "total_candidates": limit,
                "processed": total_synced,
                "synced": total_synced,
                "failed": 0,
                "skipped": total_skipped,
            })

    dash_cur.execute(
        """
        UPDATE gold_mart.sync_ledger
        SET total_synced = %s, total_failed = 0, status = %s, finished_at = NOW()
        WHERE batch_id = %s;
        """,
        (total_synced, "STOPPED" if stopped else "COMPLETED", batch_id),
    )
    dash_conn.commit()

    print(f"[PRODUCTS] Synced={total_synced} catalog items -> cityhangaround.public.catalog_items")
    return {
        "synced": total_synced,
        "skipped": total_skipped,
        "stopped": stopped,
        "distinct_categories": len(categories_hit),
        "distinct_marketplaces": len(marketplaces_hit),
    }


def refresh_post_sync_views(dash_conn) -> None:
    """Refresh Readiness Matrix snapshot and staged queue so all UI tabs agree."""
    from dry_run_preflight_validator import stage_verified_gold_queue
    from prepare_local_readiness import build_snapshot_payload

    with dash_conn.cursor() as cur:
        payload = build_snapshot_payload(cur)
        cur.execute(
            "INSERT INTO gold_mart.readiness_matrix_snapshot (local_only, payload) VALUES (TRUE, %s::jsonb);",
            (json.dumps(payload),),
        )
    dash_conn.commit()
    stage_verified_gold_queue(sample_size=10000)


def main():
    parser = argparse.ArgumentParser(description="Sync approved clean listings & bridged products to CityHangaround.")
    parser.add_argument("--listings", type=int, default=200)
    parser.add_argument("--products", type=int, default=2000)
    parser.add_argument("--admin-user-id", type=int, default=DEFAULT_USER_ID)
    parser.add_argument("--skip-snapshot", action="store_true")
    args = parser.parse_args()

    dash_conn = connect_dash()
    dash_conn.autocommit = False
    cha_conn = connect_cha()
    cha_conn.autocommit = False
    try:
        l_res = sync_listings(dash_conn, cha_conn, args.listings, args.admin_user_id) if args.listings > 0 else {"skipped": True}
        p_res = sync_products(dash_conn, cha_conn, args.products) if args.products > 0 else {"skipped": True}
        if not args.skip_snapshot:
            refresh_post_sync_views(dash_conn)
        print("\n=== APPROVED BATCH SYNC SUMMARY ===")
        print(json.dumps({"listings": l_res, "products": p_res}, indent=2))
    finally:
        cha_conn.close()
        dash_conn.close()


if __name__ == "__main__":
    main()
