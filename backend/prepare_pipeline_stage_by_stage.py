"""Stage-by-Stage Local Pipeline Preparation & Alignment (testpostgrey ONLY).

Moves data sequentially from Scraping/Raw -> Silver Hygiene -> Category/Location Resolution
-> Gold Masters -> Verified Staging Queue -> Local Mirror Reconciliation & Matrix Snapshot.

CRITICAL INVARIANT: ZERO writes to CityHangaround (CHA_URL).
Only reads CHA public.pages / catalog_items (when CHA_URL is reachable) to reconcile
local testpostgrey tracking mirrors (gold_mart.synced_pages / ref_cha.existing_pages).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from typing import Any, Dict, List, Tuple

import psycopg2

import dry_run_preflight_validator
import prepare_local_readiness
from scrub_na_and_fix_locations import (
    fix_reference_tables_local,
    fix_source_states_and_pins,
    scan_na_counts,
    scrub_text_placeholders,
)

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

def _sanitize_pg_dsn(dsn: str | None) -> str | None:
    if not dsn:
        return None
    if dsn.startswith("postgresql+psycopg2://"):
        dsn = dsn.replace("postgresql+psycopg2://", "postgresql://", 1)
    if "://" in dsn and "@" in dsn:
        scheme, rest = dsn.split("://", 1)
        if "/" in rest:
            auth_host, path = rest.split("/", 1)
        else:
            auth_host, path = rest, ""
        if auth_host.count("@") > 1 and ":" in auth_host:
            creds, hostpart = auth_host.rsplit("@", 1)
            user, pwd = creds.split(":", 1)
            pwd = pwd.replace("@", "%40")
            dsn = f"{scheme}://{user}:{pwd}@{hostpart}" + (f"/{path}" if path else "")
    return dsn


DEFAULT_CHA_URL = (
    "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
)
CHA_URL = _sanitize_pg_dsn(os.getenv("CHA_URL") or os.getenv("CITYHANGAROUND_DB_URL")) or DEFAULT_CHA_URL

# Verified high-volume unmapped business categories -> ref_cha.page_categories IDs
BIZ_CROSSWALK_ENRICHMENTS: List[Tuple[str, int, str]] = [
    ("IT Services", 408, "IT Software Services"),
    ("Security System", 445, "Security System Services"),
    ("Internet Website Designers", 461, "Website Design and Development"),
    ("Website Designer", 461, "Website Design and Development"),
    ("Event Organizer", 390, "Event Management Services"),
    ("Advertising agency", 955, "Advertising Agencies"),
    ("Computer & Laptop Repair & Services", 246, "Computer Laptop and Office Electronics"),
    ("Painting Contractors", 1249, "Painter"),
    ("taxi service", 867, "Taxi and Cabs"),
    ("caterer", 714, "Catering Services"),
    ("Hobbies", 279, "Hobby Shops"),
    ("Dietitians", 682, "Dietitians and Nutritionists"),
    ("Woman acccessory", 332, "Women's Accessories"),
    ("grament store", 854, "Garment Store"),
    ("Nursing Services", 1224, "Nursing Homes"),
]

# Verified top unmapped product_category_master IDs -> ref_cha.page_product_categories IDs
PROD_CROSSWALK_ENRICHMENTS: List[Tuple[int, int]] = [
    (751, 24050),   # Diary -> Gifts & Stationery
    (885, 24637),   # Whiteboard -> Office Supplies
    (742, 23882),   # Concealer -> Beauty and Personal Care
    (759, 23882),   # Eyeliner -> Beauty and Personal Care
    (760, 23882),   # Eyeshadow Palette -> Beauty and Personal Care
    (805, 23882),   # Liquid Lipstick -> Beauty and Personal Care
    (830, 23882),   # Primer -> Beauty and Personal Care
    (788, 25360),   # Hair Mask -> Hair Masks and Packs
    (858, 24120),   # Soap -> bath soap
    (794, 25271),   # Hand Wash -> Hand Soaps and Sanitizers
    (718, 23880),   # Baby Shampoo -> Baby Products
    (867, 23880),   # Teether -> Baby Products
    (725, 23913),   # Bicycle for Kids -> Toys and Games
    (873, 25970),   # Travel Bag -> Luggage and Travel
    (864, 25970),   # Suitcase -> Luggage and Travel
    (3751, 25970),  # Bags & More -> Luggage and Travel
    (4346, 27270),  # Tableware & Dinnerware -> Tableware
    (2292, 24065),  # Masala, Oil & More -> Spices & Masala
    (2300, 24389),  # Sauces & Spreads -> Condiments, Sauces and Spices
    (3760, 23980),  # Gifting -> gift shop
    (859, 23896),   # Spray Bottle -> Home and Kitchen
    (851, 23896),   # Sipper Cup -> Home and Kitchen
    (747, 23896),   # Cutter -> Home and Kitchen
    (755, 23895),   # Epilator -> Health and Personal Care
    (791, 23895),   # Hair Straightener -> Health and Personal Care
]


def stage_silver_hygiene(conn, cur) -> Dict[str, Any]:
    """Stage 1->2: Scrub NA placeholders, fix blank PIM names, align master_table flags."""
    t0 = time.time()
    scrub_mt = scrub_text_placeholders(cur, "master_table")
    conn.commit()
    scrub_id = scrub_text_placeholders(cur, "item_data")
    conn.commit()
    ref_stats = fix_reference_tables_local(cur)
    conn.commit()
    loc_stats = fix_source_states_and_pins(cur)
    conn.commit()
    post_na = scan_na_counts(cur)
    scrub_summary = {
        "master_table": scrub_mt,
        "item_data": scrub_id,
        "ref_tables": ref_stats,
        "loc_fix": loc_stats,
        "post_na": post_na,
    }

    # Fix blank product_name rows in product_identity_master from linked offers
    cur.execute("""
        UPDATE public.product_identity_master pim
        SET product_name = COALESCE(
            NULLIF(TRIM(pmo.title), ''),
            'Unnamed Product ' || pim.master_id::text
        ),
            updated_at = NOW()
        FROM public.product_master_offer pmo
        WHERE pmo.master_id = pim.master_id
          AND (pim.product_name IS NULL OR TRIM(pim.product_name) = '');
    """)
    fixed_pim_names = cur.rowcount

    # Mark raw master_table rows evaluated by tier classification accurately
    cur.execute("""
        UPDATE public.master_table m
        SET cleaning_status = 'PROCESSED',
            assigned_tier = CASE
                WHEN LENGTH(TRIM(COALESCE(m.primary_phone, ''))) >= 7
                 AND LENGTH(TRIM(COALESCE(m.address, ''))) >= 5
                 AND NULLIF(TRIM(COALESCE(m.city, '')), '') IS NOT NULL
                 AND NULLIF(TRIM(COALESCE(m.area, '')), '') IS NOT NULL THEN 'tier1_master_clean'
                WHEN LENGTH(TRIM(COALESCE(m.primary_phone, ''))) >= 7
                  OR LENGTH(TRIM(COALESCE(m.address, ''))) >= 5 THEN 'tier2_partial'
                ELSE 'tier3_incomplete'
            END
        WHERE COALESCE(m.cleaning_status, 'PENDING') = 'PENDING';
    """)
    updated_master_flags = cur.rowcount
    conn.commit()
    return {
        "duration_s": round(time.time() - t0, 2),
        "scrub": scrub_summary,
        "fixed_blank_pim_names": fixed_pim_names,
        "reconciled_master_flags": updated_master_flags,
    }


def stage_crosswalk_and_pim_enrichment(conn, cur) -> Dict[str, Any]:
    """Stage 2->3: Map high-volume clean categories and backfill missing PIM category IDs."""
    t0 = time.time()

    # 1. Verify & add missing clean business category mappings
    biz_added = 0
    for raw_cat, cha_cat_id, _ in BIZ_CROSSWALK_ENRICHMENTS:
        cur.execute("SELECT id, name FROM ref_cha.page_categories WHERE id = %s;", (cha_cat_id,))
        pc_row = cur.fetchone()
        if not pc_row:
            continue
        cur.execute(
            """
            INSERT INTO ref_cha.category_crosswalk (
                raw_category_string, cleaned_category_name, cha_category_id, cha_category_name,
                match_type, confidence_score
            )
            SELECT %s, %s, %s, %s, 'VERIFIED_ENRICHMENT', 95
            WHERE NOT EXISTS (
                SELECT 1 FROM ref_cha.category_crosswalk WHERE raw_category_string = %s
            );
            """,
            (raw_cat, raw_cat.strip(), pc_row[0], pc_row[1], raw_cat),
        )
        biz_added += cur.rowcount
        # Update any unmapped rows sharing case-insensitive cleaned/bracketed name
        cur.execute(
            r"""
            UPDATE ref_cha.category_crosswalk
            SET cha_category_id = %s,
                cha_category_name = %s,
                match_type = 'VERIFIED_ENRICHMENT',
                confidence_score = GREATEST(COALESCE(confidence_score, 0), 95)
            WHERE cha_category_id IS NULL
              AND (
                LOWER(TRIM(COALESCE(cleaned_category_name, raw_category_string))) = LOWER(TRIM(%s))
                OR LOWER(TRIM(REGEXP_REPLACE(raw_category_string, '^\[[''\s]*|[''\s]*\]$', '', 'g'))) = LOWER(TRIM(%s))
              );
            """,
            (pc_row[0], pc_row[1], raw_cat, raw_cat),
        )
        biz_added += cur.rowcount

    # 2. Verify & add top product category crosswalk rows
    prod_added = 0
    for pcm_id, ppc_id in PROD_CROSSWALK_ENRICHMENTS:
        cur.execute("SELECT id, name FROM ref_cha.page_product_categories WHERE id = %s;", (ppc_id,))
        ppc_row = cur.fetchone()
        if not ppc_row:
            continue
        cur.execute("SELECT category_path FROM public.product_category_master WHERE id = %s;", (pcm_id,))
        pcm_row = cur.fetchone()
        if not pcm_row:
            continue
        cur.execute(
            """
            INSERT INTO ref_cha.product_category_crosswalk (
                pcm_id, cha_product_category_id, cha_product_category_name
            ) VALUES (%s, %s, %s)
            ON CONFLICT (pcm_id) DO UPDATE SET
                cha_product_category_id = EXCLUDED.cha_product_category_id,
                cha_product_category_name = EXCLUDED.cha_product_category_name
            WHERE ref_cha.product_category_crosswalk.cha_product_category_id IS NULL;
            """,
            (pcm_id, ppc_row[0], ppc_row[1]),
        )
        prod_added += cur.rowcount

    # 3. Backfill missing product_identity_master.product_category_id from product_master via offers
    cur.execute("""
        UPDATE public.product_identity_master pim
        SET product_category_id = sub.product_category_id,
            updated_at = NOW()
        FROM (
            SELECT DISTINCT ON (pmo.master_id)
                pmo.master_id,
                pm.product_category_id
            FROM public.product_master_offer pmo
            JOIN public.product_master pm
              ON LOWER(pm.marketplace_name) = LOWER(pmo.platform)
             AND LOWER(TRIM(pm.asin)) = LOWER(TRIM(pmo.source_id))
            WHERE pm.product_category_id IS NOT NULL
              AND pm.product_category_id > 0
            ORDER BY pmo.master_id, pm.id ASC
        ) sub
        WHERE pim.master_id = sub.master_id
          AND pim.product_category_id IS NULL;
    """)
    pim_backfilled = cur.rowcount
    conn.commit()
    return {
        "duration_s": round(time.time() - t0, 2),
        "biz_crosswalk_enriched": biz_added,
        "prod_crosswalk_enriched": prod_added,
        "pim_category_backfilled": pim_backfilled,
    }


def stage_reconcile_local_cha_mirror(conn, cur) -> Dict[str, Any]:
    """Read-only read from CHA to bring local testpostgrey mirrors 100% up to date."""
    t0 = time.time()
    cha = None
    for candidate_dsn in (_sanitize_pg_dsn(os.getenv("CHA_URL")), DEFAULT_CHA_URL):
        if not candidate_dsn:
            continue
        try:
            cha = psycopg2.connect(candidate_dsn, connect_timeout=10)
            break
        except psycopg2.Error:
            cha = None
    if cha is None:
        raise RuntimeError("Could not connect to CHA DB (read-only) for mirror reconciliation.")
    ccur = cha.cursor()
    try:
        ccur.execute("""
            SELECT id, db_primary_id, title, item_slug, category_id, city_id, area_id
            FROM public.pages
            ORDER BY id ASC;
        """)
        cha_pages = ccur.fetchall()
    finally:
        cha.close()

    by_id = {int(r[0]): r for r in cha_pages}
    cur.execute("SELECT sync_id, cha_page_id, area_id, item_slug FROM gold_mart.synced_pages WHERE cha_page_id IS NOT NULL;")
    updated_sp = 0
    for sync_id, cha_pid, cur_area, cur_slug in cur.fetchall():
        match = by_id.get(int(cha_pid))
        if not match:
            continue
        _, _, _, slug, cat_id, city_id, area_id = match
        if area_id != cur_area or (slug and slug != cur_slug):
            cur.execute(
                """
                UPDATE gold_mart.synced_pages
                SET area_id = %s,
                    item_slug = COALESCE(%s, item_slug),
                    city_id = COALESCE(%s, city_id),
                    updated_at = NOW()
                WHERE sync_id = %s;
                """,
                (area_id, slug, city_id, sync_id),
            )
            updated_sp += cur.rowcount

    # Upsert missing rows into ref_cha.existing_pages (local mirror only)
    from psycopg2.extras import execute_values
    ep_rows = [
        (int(pid), str(db_pid) if db_pid is not None else None, title, slug, city_id)
        for pid, db_pid, title, slug, _, city_id, _ in cha_pages
    ]
    execute_values(
        cur,
        """
        INSERT INTO ref_cha.existing_pages (id, db_primary_id, title, item_slug, city_id)
        VALUES %s
        ON CONFLICT (id) DO UPDATE SET
            db_primary_id = COALESCE(EXCLUDED.db_primary_id, ref_cha.existing_pages.db_primary_id),
            title = COALESCE(EXCLUDED.title, ref_cha.existing_pages.title),
            item_slug = COALESCE(EXCLUDED.item_slug, ref_cha.existing_pages.item_slug),
            city_id = COALESCE(EXCLUDED.city_id, ref_cha.existing_pages.city_id);
        """,
        ep_rows,
        page_size=2000,
    )
    conn.commit()
    return {
        "duration_s": round(time.time() - t0, 2),
        "cha_pages_mirrored": len(cha_pages),
        "synced_pages_area_slug_reconciled": updated_sp,
    }


def run_all_local_stages(staged_limit: int = 10000, skip_silver: bool = False) -> Dict[str, Any]:
    conn = psycopg2.connect(DASH_URL)
    conn.autocommit = False
    cur = conn.cursor()
    report: Dict[str, Any] = {}
    try:
        if not skip_silver:
            print("=== STAGE 1 -> 2: Bronze -> Silver Hygiene ===")
            report["stage_silver"] = stage_silver_hygiene(conn, cur)
            print(json.dumps(report["stage_silver"], indent=2))

        print("=== STAGE 2 -> 3: Crosswalks & PIM Category Backfill ===")
        report["stage_crosswalks"] = stage_crosswalk_and_pim_enrichment(conn, cur)
        print(json.dumps(report["stage_crosswalks"], indent=2))

        print("=== STAGE 3 -> 4A: Mirror Reconciliation (Read-Only CHA -> Local) ===")
        report["stage_mirror"] = stage_reconcile_local_cha_mirror(conn, cur)
        print(json.dumps(report["stage_mirror"], indent=2))
    finally:
        cur.close()
        conn.close()

    print("=== STAGE 3 -> 4B: Rebuild Gold Listing Master + Product Master Prep + Snapshot ===")
    gold_payload = prepare_local_readiness.run(step="all")
    report["gold_listing_summary"] = gold_payload["listing_summary"]
    report["gold_product_summary"] = gold_payload["product_summary"]

    print("=== STAGE 4C: Rebuild Clean Staged Queue ===")
    report["staged_queue"] = dry_run_preflight_validator.stage_verified_gold_queue(staged_limit)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Execute Stage-by-Stage Local Data Preparation (testpostgrey ONLY).")
    parser.add_argument("--staged-limit", type=int, default=10000)
    parser.add_argument("--skip-silver", action="store_true")
    args = parser.parse_args()
    out = run_all_local_stages(staged_limit=args.staged_limit, skip_silver=args.skip_silver)
    print("\n=== LOCAL STAGE-BY-STAGE PREPARATION SUMMARY ===")
    print(json.dumps(out, indent=2, default=str))
