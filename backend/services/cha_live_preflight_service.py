"""Live CityHangAround Preflight Audit, Location/Bridge Repair & Target Reconciliation.

Ensures that before syncing to ANY target CHA_URL (especially Main Live CHA):
1. Missing city/area location_migration_map links & missing category bridges are detected.
2. Live CHA schema/sequence/owner health (cityhangaround@gmail.com, id=1) is verified.
3. Staging tracking drift in testpostgrey (synced_pages, synced_catalog_items,
   synced_affiliate_products, ref_cha.existing_pages) is detected and cleanly
   reconciled against real rows present on the active target CHA DB.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import execute_values

from backfill_missing_cha_locations import run_backfill as backfill_cha_locations
from services.db_dsn import connect_cha, connect_dash, describe_target, get_cha_url, get_dash_url
from services.location_governance_service import build_clean_listing_slug


def _copy_rows(cur, table: str, columns: List[str], rows: List[Tuple[Any, ...]]) -> int:
    if not rows:
        return 0
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for r in rows:
        writer.writerow(["__PG_NULL__" if v is None else v for v in r])
    buf.seek(0)
    cur.copy_expert(
        f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT CSV, NULL '__PG_NULL__')",
        buf,
    )
    return len(rows)


def ensure_sync_target_schema(dash_conn) -> None:
    """Apply sql/009_sync_jobs_and_target_state.sql idempotently if needed."""
    sql_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "sql", "009_sync_jobs_and_target_state.sql")
    )
    with dash_conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                to_regclass('gold_mart.sync_jobs') IS NOT NULL
                AND to_regclass('gold_mart.sync_target_state') IS NOT NULL
                AND to_regclass('gold_mart.synced_affiliate_products_archive') IS NOT NULL;
            """
        )
        exists = bool(cur.fetchone()[0])
        if not exists and os.path.exists(sql_path):
            with open(sql_path, "r", encoding="utf-8") as fh:
                cur.execute(fh.read())
            dash_conn.commit()


def _load_target_info(cha_url: Optional[str]) -> Dict[str, Any]:
    return describe_target(cha_url or get_cha_url())


def get_target_gate_state(dash_conn=None, cha_url: Optional[str] = None) -> Dict[str, Any]:
    """Read cached preflight status for the currently active CHA_URL target signature."""
    target = _load_target_info(cha_url)
    own_dash = dash_conn is None
    conn = dash_conn or connect_dash(connect_timeout=10)
    try:
        ensure_sync_target_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT last_preflight_at, preflight_passed, repair_required,
                       preflight_report_json, last_repaired_at, last_reconciled_at
                FROM gold_mart.sync_target_state
                WHERE target_signature = %s;
                """,
                (target["target_signature"],),
            )
            row = cur.fetchone()
            if not row:
                return {
                    **target,
                    "preflight_passed": False,
                    "repair_required": True,
                    "last_preflight_at": None,
                    "last_repaired_at": None,
                    "last_reconciled_at": None,
                    "report": None,
                }
            return {
                **target,
                "last_preflight_at": row[0].isoformat() if row[0] else None,
                "preflight_passed": bool(row[1]),
                "repair_required": bool(row[2]),
                "report": row[3],
                "last_repaired_at": row[4].isoformat() if row[4] else None,
                "last_reconciled_at": row[5].isoformat() if row[5] else None,
            }
    finally:
        if own_dash:
            conn.close()


def run_cha_preflight(
    cha_url: Optional[str] = None,
    dash_url: Optional[str] = None,
    admin_user_id: int = 1,
) -> Dict[str, Any]:
    """Read-only preflight audit of Target CityHangAround DB + tracking parity."""
    cha_conn = psycopg2.connect(cha_url, connect_timeout=20) if cha_url else connect_cha(connect_timeout=20)
    dash_conn = psycopg2.connect(dash_url, connect_timeout=20) if dash_url else connect_dash(connect_timeout=20)
    target = _load_target_info(cha_url)

    try:
        ensure_sync_target_schema(dash_conn)
        ccur = cha_conn.cursor()
        dcur = dash_conn.cursor()

        # 1. Owner verification
        ccur.execute("SELECT id, email FROM public.users WHERE id = %s;", (admin_user_id,))
        owner = ccur.fetchone()
        owner_ok = bool(owner)
        owner_email = owner[1] if owner else None

        # 2. Target CHA live table counts
        ccur.execute("SELECT COUNT(*) FROM public.pages;")
        cha_pages_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.catalog_items;")
        cha_catalog_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.affiliate_products;")
        cha_affiliate_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.cities;")
        cha_cities_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.areas;")
        cha_areas_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.locations;")
        cha_locations_total = int(ccur.fetchone()[0])
        ccur.execute("SELECT COUNT(*) FROM public.page_category_product_category;")
        cha_bridges_total = int(ccur.fetchone()[0])

        # 3. Location hierarchy gaps on Target CHA
        ccur.execute(
            """
            SELECT COUNT(*)
            FROM public.cities c
            LEFT JOIN public.location_migration_map mm
              ON mm.source_table = 'cities' AND mm.source_id = c.id
            WHERE mm.id IS NULL;
            """
        )
        cities_missing_loc_map = int(ccur.fetchone()[0])

        ccur.execute(
            """
            SELECT COUNT(*)
            FROM public.areas a
            LEFT JOIN public.location_migration_map mm
              ON mm.source_table = 'areas' AND mm.source_id = a.id
            WHERE mm.id IS NULL;
            """
        )
        areas_missing_loc_map = int(ccur.fetchone()[0])

        ccur.execute("SELECT COUNT(*) FROM public.pages WHERE category_id IS NULL;")
        pages_null_cat = int(ccur.fetchone()[0])

        ccur.execute("SELECT COUNT(*) FROM public.pages WHERE area_id IS NULL;")
        pages_null_area = int(ccur.fetchone()[0])

        ccur.execute(
            """
            SELECT COUNT(*)
            FROM public.pages
            WHERE item_slug ~ '-[0-9a-f]{6}$'
              AND item_slug !~ ('-' || id::text || '$')
              AND item_slug ~ '-[0-9a-f]*[a-f][0-9a-f]*$';
            """
        )
        pages_alpha_hex_slugs = int(ccur.fetchone()[0])

        ccur.execute("SELECT COUNT(*) FROM public.catalog_items WHERE category_id IS NULL;")
        catalog_null_cat = int(ccur.fetchone()[0])

        ccur.execute("SELECT id, name, slug FROM public.catalog_items WHERE slug ~ '-[0-9a-f]{6}$';")
        catalog_md5_slugs = 0
        for cid, cname, cslug in ccur.fetchall():
            suf = (cslug or "").rsplit("-", 1)[-1].lower()
            if suf == hashlib.md5((cname or "").encode("utf-8")).hexdigest()[:6]:
                catalog_md5_slugs += 1

        # 4. FK & bridge parity between testpostgrey and Target CHA
        ccur.execute("SELECT id FROM public.cities;")
        cha_city_ids = {int(r[0]) for r in ccur.fetchall()}
        ccur.execute("SELECT id FROM public.areas;")
        cha_area_ids = {int(r[0]) for r in ccur.fetchall()}
        ccur.execute("SELECT id FROM public.locations WHERE location_type = 'area';")
        cha_area_loc_ids = {int(r[0]) for r in ccur.fetchall()}
        ccur.execute("SELECT id FROM public.page_categories;")
        cha_page_cat_ids = {int(r[0]) for r in ccur.fetchall()}
        ccur.execute("SELECT id FROM public.page_product_categories;")
        cha_prod_cat_ids = {int(r[0]) for r in ccur.fetchall()}
        ccur.execute("SELECT page_category_id, product_category_id FROM public.page_category_product_category;")
        cha_bridge_pairs = {(int(r[0]), int(r[1])) for r in ccur.fetchall()}

        dcur.execute(
            """
            SELECT DISTINCT cha_city_id, cha_area_id, cha_location_id, cha_category_id
            FROM gold_mart.listing_master
            WHERE readiness_status = 'SYNC_READY_FULL';
            """
        )
        lm_ready_fks = dcur.fetchall()
        cities_id_mismatch = len({int(r[0]) for r in lm_ready_fks if r[0] is not None} - cha_city_ids)
        areas_id_mismatch = len({int(r[1]) for r in lm_ready_fks if r[1] is not None} - cha_area_ids)
        locations_id_mismatch = len({int(r[2]) for r in lm_ready_fks if r[2] is not None} - cha_area_loc_ids)
        page_cats_missing_on_target = len({int(r[3]) for r in lm_ready_fks if r[3] is not None} - cha_page_cat_ids)

        dcur.execute(
            """
            SELECT DISTINCT cha_product_category_id
            FROM gold_mart.product_master_prep
            WHERE readiness_status = 'SYNC_READY_FULL' AND cha_product_category_id IS NOT NULL;
            """
        )
        prod_cats_missing_on_target = len({int(r[0]) for r in dcur.fetchall()} - cha_prod_cat_ids)

        dcur.execute(
            """
            SELECT page_category_id, product_category_id
            FROM ref_cha.cha_biz_product_bridge
            WHERE is_verified = TRUE;
            """
        )
        verified_bridge_pairs = {(int(r[0]), int(r[1])) for r in dcur.fetchall()}
        missing_bridge_pairs = len(
            {
                pair
                for pair in verified_bridge_pairs
                if pair[0] in cha_page_cat_ids and pair[1] in cha_prod_cat_ids and pair not in cha_bridge_pairs
            }
        )

        # 5. Tracking drift (testpostgrey synced_* vs real Target CHA rows)
        ccur.execute("SELECT id, db_primary_id FROM public.pages;")
        cha_page_map = {int(r[0]): (str(r[1]).strip() if r[1] is not None else None) for r in ccur.fetchall()}
        dcur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE cha_page_id IS NOT NULL) FROM gold_mart.synced_pages;")
        total_tracked_pages, _ = dcur.fetchone()
        dcur.execute("SELECT source_id, cha_page_id FROM gold_mart.synced_pages WHERE cha_page_id IS NOT NULL;")
        stale_synced_pages = sum(
            1
            for src_id, cpid in dcur.fetchall()
            if int(cpid) not in cha_page_map or (cha_page_map[int(cpid)] not in (None, str(src_id)))
        )

        ccur.execute("SELECT id, LOWER(type), LOWER(name_key) FROM public.catalog_items;")
        cha_ci_rows = ccur.fetchall()
        cha_ci_by_id = {int(r[0]): (r[1], r[2]) for r in cha_ci_rows}
        dcur.execute("SELECT COUNT(*) FROM gold_mart.synced_catalog_items;")
        total_tracked_ci = int(dcur.fetchone()[0])
        dcur.execute("SELECT cha_catalog_item_id, LOWER(type), LOWER(name_key) FROM gold_mart.synced_catalog_items;")
        stale_synced_ci = sum(
            1
            for cid, itype, nkey in dcur.fetchall()
            if cid is None or int(cid) not in cha_ci_by_id or cha_ci_by_id[int(cid)] != (itype, nkey)
        )

        ccur.execute("SELECT id, LOWER(source), source_product_id FROM public.affiliate_products;")
        cha_aff_by_id = {int(r[0]): (r[1], r[2]) for r in ccur.fetchall()}
        dcur.execute("SELECT COUNT(*) FILTER (WHERE stage = 'SYNCED') FROM gold_mart.synced_affiliate_products;")
        total_tracked_aff_synced = int(dcur.fetchone()[0])
        dcur.execute(
            """
            SELECT cha_affiliate_id, LOWER(source), source_product_id
            FROM gold_mart.synced_affiliate_products
            WHERE stage = 'SYNCED';
            """
        )
        stale_synced_aff = sum(
            1
            for aid, src, spid in dcur.fetchall()
            if aid is None or int(aid) not in cha_aff_by_id or cha_aff_by_id[int(aid)] != (src, spid)
        )

        dcur.execute("SELECT COUNT(*) FROM ref_cha.existing_pages;")
        mirrored_existing_pages = int(dcur.fetchone()[0])
        existing_pages_mirror_drift = abs(mirrored_existing_pages - cha_pages_total)

        blocking_reasons: List[str] = []
        if not owner_ok:
            blocking_reasons.append(f"Target CHA user_id={admin_user_id} ({owner_email or 'cityhangaround@gmail.com'}) missing")
        if cities_missing_loc_map > 0 or areas_missing_loc_map > 0:
            blocking_reasons.append(
                f"Target CHA missing location_migration_map links (cities={cities_missing_loc_map}, areas={areas_missing_loc_map})"
            )
        if cities_id_mismatch > 0 or areas_id_mismatch > 0 or locations_id_mismatch > 0:
            blocking_reasons.append(
                f"Target CHA location IDs differ from Gold matrix (cities={cities_id_mismatch}, areas={areas_id_mismatch}, locations={locations_id_mismatch})"
            )
        if missing_bridge_pairs > 0:
            blocking_reasons.append(f"Target CHA missing {missing_bridge_pairs} verified category->product bridges")
        if page_cats_missing_on_target > 0 or prod_cats_missing_on_target > 0:
            blocking_reasons.append(
                f"Target CHA missing category IDs (page_categories={page_cats_missing_on_target}, product_categories={prod_cats_missing_on_target})"
            )
        if pages_null_cat > 0 or pages_alpha_hex_slugs > 0 or catalog_null_cat > 0 or catalog_md5_slugs > 0:
            blocking_reasons.append(
                f"Target CHA pre-sync hygiene issues (pages_null_cat={pages_null_cat}, pages_hex={pages_alpha_hex_slugs}, catalog_null_cat={catalog_null_cat}, catalog_md5={catalog_md5_slugs})"
            )
        if stale_synced_pages > 0 or stale_synced_ci > 0 or stale_synced_aff > 0 or existing_pages_mirror_drift > 0:
            blocking_reasons.append(
                f"Tracking drift vs Target CHA (stale_pages={stale_synced_pages}, stale_catalog={stale_synced_ci}, stale_affiliate={stale_synced_aff}, existing_pages_drift={existing_pages_mirror_drift})"
            )

        warnings: List[str] = []
        if cha_affiliate_total == 0:
            warnings.append("Target CHA currently has 0 affiliate_products (affiliate sync will auto-promote parent catalog_items as needed).")
        if pages_null_area > 0:
            warnings.append(f"Target CHA has {pages_null_area} existing legacy/pilot pages with area_id IS NULL (new syncs block NULL area_id).")

        preflight_passed = len(blocking_reasons) == 0
        repair_required = not preflight_passed

        report: Dict[str, Any] = {
            "target": target,
            "owner_user_ok": owner_ok,
            "owner_email": owner_email,
            "preflight_passed": preflight_passed,
            "repair_required": repair_required,
            "blocking_reasons": blocking_reasons,
            "warnings": warnings,
            "live_counts": {
                "pages": cha_pages_total,
                "catalog_items": cha_catalog_total,
                "affiliate_products": cha_affiliate_total,
                "cities": cha_cities_total,
                "areas": cha_areas_total,
                "locations": cha_locations_total,
                "bridges": cha_bridges_total,
            },
            "location_gaps": {
                "cities_missing_loc_map": cities_missing_loc_map,
                "areas_missing_loc_map": areas_missing_loc_map,
                "cities_id_mismatch": cities_id_mismatch,
                "areas_id_mismatch": areas_id_mismatch,
                "locations_id_mismatch": locations_id_mismatch,
                "pages_null_area": pages_null_area,
            },
            "bridge_and_category_gaps": {
                "missing_bridge_pairs": missing_bridge_pairs,
                "page_cats_missing_on_target": page_cats_missing_on_target,
                "prod_cats_missing_on_target": prod_cats_missing_on_target,
                "pages_null_cat": pages_null_cat,
                "pages_alpha_hex_slugs": pages_alpha_hex_slugs,
                "catalog_null_cat": catalog_null_cat,
                "catalog_md5_slugs": catalog_md5_slugs,
            },
            "tracking_drift": {
                "local_tracked_pages": total_tracked_pages,
                "stale_synced_pages": stale_synced_pages,
                "local_tracked_catalog_items": total_tracked_ci,
                "stale_synced_catalog_items": stale_synced_ci,
                "local_tracked_affiliate_synced": total_tracked_aff_synced,
                "stale_synced_affiliate_products": stale_synced_aff,
                "mirrored_existing_pages": mirrored_existing_pages,
                "existing_pages_mirror_drift": existing_pages_mirror_drift,
            },
        }

        dcur.execute(
            """
            INSERT INTO gold_mart.sync_target_state (
                target_signature, target_label, env_tier, host, port, db_name,
                last_preflight_at, preflight_passed, repair_required, preflight_report_json, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, NOW(), %s, %s, %s::jsonb, NOW())
            ON CONFLICT (target_signature) DO UPDATE SET
                target_label = EXCLUDED.target_label,
                env_tier = EXCLUDED.env_tier,
                host = EXCLUDED.host,
                port = EXCLUDED.port,
                db_name = EXCLUDED.db_name,
                last_preflight_at = NOW(),
                preflight_passed = EXCLUDED.preflight_passed,
                repair_required = EXCLUDED.repair_required,
                preflight_report_json = EXCLUDED.preflight_report_json,
                updated_at = NOW();
            """,
            (
                target["target_signature"],
                target["target_label"],
                target["env_tier"],
                target["host"],
                target["port"],
                target["db_name"],
                preflight_passed,
                repair_required,
                json.dumps(report),
            ),
        )
        dash_conn.commit()
        return report
    finally:
        cha_conn.close()
        dash_conn.close()


def _emit(progress_cb: Optional[Callable[[str, int, Dict[str, Any]], None]], phase: str, pct: int, stats: Dict[str, Any]) -> None:
    if progress_cb:
        progress_cb(phase, pct, stats)


def repair_and_reconcile_live_cha(
    apply: bool = True,
    cha_url: Optional[str] = None,
    dash_url: Optional[str] = None,
    progress_cb: Optional[Callable[[str, int, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Repair missing Target CHA locations/bridges/hygiene & reconcile testpostgrey tracking cleanly."""
    pre_report = run_cha_preflight(cha_url=cha_url, dash_url=dash_url)
    target = pre_report["target"]
    stats: Dict[str, Any] = {
        "apply": apply,
        "target": target,
        "location_backfill": {},
        "bridges_inserted": 0,
        "catalog_md5_slugs_repaired": 0,
        "pages_alpha_hex_slugs_repaired": 0,
        "archived_synced_pages": 0,
        "archived_synced_catalog_items": 0,
        "archived_synced_affiliate_products": 0,
        "ref_cha_refreshed": {},
    }
    if not apply:
        return {"pre_report": pre_report, **stats}

    _emit(progress_cb, "Step 1/5: Backfilling missing CHA locations & migration map", 15, stats)
    stats["location_backfill"] = backfill_cha_locations(apply=True, cha_url=cha_url, dash_url=dash_url)

    cha_conn = psycopg2.connect(cha_url, connect_timeout=25) if cha_url else connect_cha(connect_timeout=25)
    dash_conn = psycopg2.connect(dash_url, connect_timeout=25) if dash_url else connect_dash(connect_timeout=25)
    cha_conn.autocommit = False
    dash_conn.autocommit = False

    try:
        ensure_sync_target_schema(dash_conn)
        ccur = cha_conn.cursor()
        dcur = dash_conn.cursor()

        # Step 1b: Ensure any missing CHA page_categories present in legacy pagecategories are synced cleanly
        ccur.execute("SELECT id FROM public.page_categories;")
        valid_pc = {int(r[0]) for r in ccur.fetchall()}
        dcur.execute(
            """
            SELECT DISTINCT cha_category_id
            FROM gold_mart.listing_master
            WHERE readiness_status = 'SYNC_READY_FULL' AND cha_category_id IS NOT NULL;
            """
        )
        needed_pc_ids = [int(r[0]) for r in dcur.fetchall() if int(r[0]) not in valid_pc]
        if needed_pc_ids:
            ccur.execute(
                """
                SELECT id, category_name, category_slug, category_parent_id
                FROM public.pagecategories
                WHERE id = ANY(%s);
                """,
                (needed_pc_ids,),
            )
            legacy_cats = ccur.fetchall()
            ccur.execute("SELECT setval('public.page_categories_id_seq', COALESCE((SELECT MAX(id) FROM public.page_categories), 0) + 1, false);")
            for lcid, lcname, lcslug, lparent in legacy_cats:
                safe_slug = (lcslug or f"cat-{lcid}")[:250]
                ccur.execute(
                    """
                    INSERT INTO public.page_categories (id, name, slug, parent_id, status, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, 'Active', NOW(), NOW())
                    ON CONFLICT DO NOTHING;
                    """,
                    (lcid, lcname, safe_slug, lparent),
                )
                valid_pc.add(int(lcid))

        # Step 2: Sync missing verified category bridges onto Target CHA
        _emit(progress_cb, "Step 2/5: Syncing missing page->product category bridges", 30, stats)
        ccur.execute(
            "SELECT setval('public.page_category_product_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_product_category), 0) + 1, false);"
        )
        ccur.execute("SELECT id FROM public.page_product_categories;")
        valid_ppc = {int(r[0]) for r in ccur.fetchall()}
        dcur.execute(
            """
            SELECT page_category_id, product_category_id, COALESCE(sort_order, 0)
            FROM ref_cha.cha_biz_product_bridge
            WHERE is_verified = TRUE;
            """
        )
        bridge_candidates = [
            (int(r[0]), int(r[1]), int(r[2]))
            for r in dcur.fetchall()
            if int(r[0]) in valid_pc and int(r[1]) in valid_ppc
        ]
        if bridge_candidates:
            ccur.execute("SELECT COUNT(*) FROM public.page_category_product_category;")
            before_b = int(ccur.fetchone()[0])
            execute_values(
                ccur,
                """
                INSERT INTO public.page_category_product_category (
                    page_category_id, product_category_id, sort_order, created_at, updated_at
                ) VALUES %s
                ON CONFLICT (page_category_id, product_category_id) DO NOTHING;
                """,
                bridge_candidates,
                template="(%s, %s, %s, NOW(), NOW())",
                page_size=500,
            )
            ccur.execute("SELECT COUNT(*) FROM public.page_category_product_category;")
            after_b = int(ccur.fetchone()[0])
            stats["bridges_inserted"] = max(0, after_b - before_b)

        # Step 3: Clean true MD5 product slugs, non-ID alpha-hex page slugs, and any null categories on Target CHA
        _emit(progress_cb, "Step 3/5: Cleaning CHA slugs & legacy nulls", 45, stats)
        from sync_approved_batch import clean_brand, make_product_slug

        # 3a. Fill null category_id on CHA catalog_items via product_master_prep lookup (if resolvable)
        ccur.execute("SELECT id, source_product_id FROM public.catalog_items WHERE category_id IS NULL;")
        null_cat_ci = ccur.fetchall()
        for cid, spid in null_cat_ci:
            resolved_cat = None
            if spid is not None:
                dcur.execute(
                    "SELECT cha_product_category_id FROM gold_mart.product_master_prep WHERE product_id = %s AND cha_product_category_id IS NOT NULL LIMIT 1;",
                    (spid,),
                )
                r = dcur.fetchone()
                if r:
                    resolved_cat = int(r[0])
            if resolved_cat and resolved_cat in valid_ppc:
                ccur.execute("UPDATE public.catalog_items SET category_id = %s, updated_at = NOW() WHERE id = %s;", (resolved_cat, cid))

        # 3b. Fill null category_id on CHA pages via listing_master lookup (if resolvable)
        ccur.execute("SELECT id, db_primary_id FROM public.pages WHERE category_id IS NULL;")
        for pid, db_pid in ccur.fetchall():
            resolved_pcat = None
            if db_pid and str(db_pid).strip().isdigit():
                dcur.execute(
                    "SELECT cha_category_id FROM gold_mart.listing_master WHERE primary_source_id = %s AND cha_category_id IS NOT NULL LIMIT 1;",
                    (int(str(db_pid).strip()),),
                )
                r = dcur.fetchone()
                if r:
                    resolved_pcat = int(r[0])
            if resolved_pcat and resolved_pcat in valid_pc:
                ccur.execute("UPDATE public.pages SET category_id = %s, updated_at = NOW() WHERE id = %s;", (str(resolved_pcat), pid))
                ccur.execute(
                    """
                    INSERT INTO public.page_category_mapping (page_id, category_id, is_primary, sort_order, created_at, updated_at)
                    SELECT %s, %s, true, 0, NOW(), NOW()
                    WHERE NOT EXISTS (SELECT 1 FROM public.page_category_mapping WHERE page_id = %s AND category_id = %s);
                    """,
                    (pid, resolved_pcat, pid, resolved_pcat),
                )
                ccur.execute(
                    """
                    INSERT INTO public.page_category (category_id, page_id, created_at, updated_at)
                    SELECT %s, %s, NOW(), NOW()
                    WHERE NOT EXISTS (SELECT 1 FROM public.page_category WHERE category_id = %s AND page_id = %s);
                    """,
                    (resolved_pcat, pid, resolved_pcat, pid),
                )

        ccur.execute("SELECT LOWER(slug) FROM public.catalog_items WHERE slug IS NOT NULL;")
        used_ci_slugs = {r[0] for r in ccur.fetchall() if r[0]}
        ccur.execute(
            """
            SELECT ci.id, ci.name, ci.slug, ci.brand, ppc.name
            FROM public.catalog_items ci
            LEFT JOIN public.page_product_categories ppc ON ppc.id = ci.category_id
            WHERE ci.slug ~ '-[0-9a-f]{6}$'
            ORDER BY ci.id;
            """
        )
        for cid, cname, cslug, brand, cat_name in ccur.fetchall():
            suf = (cslug or "").rsplit("-", 1)[-1].lower()
            if suf != hashlib.md5((cname or "").encode("utf-8")).hexdigest()[:6]:
                continue
            new_slug = make_product_slug(cname or "", used_ci_slugs, brand=clean_brand(brand), cat_name=cat_name)
            if re.search(r"-[0-9a-f]{6}$", new_slug) or new_slug == cslug:
                continue
            ccur.execute("UPDATE public.catalog_items SET slug = %s, updated_at = NOW() WHERE id = %s;", (new_slug, cid))
            stats["catalog_md5_slugs_repaired"] += 1

        ccur.execute("SELECT LOWER(item_slug) FROM public.pages WHERE item_slug IS NOT NULL;")
        used_page_slugs = {r[0] for r in ccur.fetchall() if r[0]}
        ccur.execute(
            """
            SELECT p.id, p.title, p.item_slug, a.area_name, c.city_name, s.state_name
            FROM public.pages p
            LEFT JOIN public.areas a ON a.id = p.area_id
            LEFT JOIN public.cities c ON c.id = p.city_id
            LEFT JOIN public.states s ON s.id = p.state_id
            WHERE p.item_slug ~ '-[0-9a-f]{6}$'
              AND p.item_slug !~ ('-' || p.id::text || '$')
              AND p.item_slug ~ '-[0-9a-f]*[a-f][0-9a-f]*$'
            ORDER BY p.id;
            """
        )
        for pid, title, slug, area_name, city_name, state_name in ccur.fetchall():
            new_slug = build_clean_listing_slug(title or "store", area_name, city_name, state_name, used_page_slugs)
            if new_slug != slug:
                ccur.execute("UPDATE public.pages SET item_slug = %s, updated_at = NOW() WHERE id = %s;", (new_slug, pid))
                stats["pages_alpha_hex_slugs_repaired"] += 1

        cha_conn.commit()

        # Step 4: Refresh testpostgrey.ref_cha mirrors directly from Target CHA (skip unchanged large mirrors cleanly)
        _emit(progress_cb, "Step 4/5: Refreshing ref_cha mirrors from Target CHA", 65, stats)
        mirror_specs = [
            ("ref_cha.states", "public.states", ["id", "country_id", "state_name"], "SELECT id, country_id, state_name FROM public.states ORDER BY id"),
            ("ref_cha.cities", "public.cities", ["id", "state_id", "city_name", "city_slug"], "SELECT id, state_id, city_name, city_slug FROM public.cities ORDER BY id"),
            ("ref_cha.areas", "public.areas", ["id", "city_id", "area_name", "area_slug"], "SELECT id, city_id, area_name, area_slug FROM public.areas ORDER BY id"),
            (
                "ref_cha.locations",
                "public.locations",
                ["id", "parent_id", "location_type", "name", "short_name", "slug", "postal_code", "latitude", "longitude", "status"],
                "SELECT id, parent_id, location_type, name, short_name, slug, postal_code, latitude, longitude, status FROM public.locations ORDER BY id",
            ),
            ("ref_cha.location_migration_map", "public.location_migration_map", ["id", "source_table", "source_id", "location_id"], "SELECT id, source_table, source_id, location_id FROM public.location_migration_map ORDER BY id"),
            ("ref_cha.page_categories", "public.page_categories", ["id", "name", "slug", "parent_id"], "SELECT id, name, slug, parent_id FROM public.page_categories ORDER BY id"),
            ("ref_cha.pagecategories", "public.pagecategories", ["id", "category_name", "category_slug", "category_parent_id"], "SELECT id, category_name, category_slug, category_parent_id FROM public.pagecategories ORDER BY id"),
            ("ref_cha.page_product_categories", "public.page_product_categories", ["id", "parent_id", "name", "slug"], "SELECT id, parent_id, name, slug FROM public.page_product_categories ORDER BY id"),
            ("ref_cha.existing_pages", "public.pages", ["id", "db_primary_id", "title", "item_slug", "city_id", "area_id"], "SELECT id, db_primary_id, title, item_slug, city_id, area_id FROM public.pages ORDER BY id"),
        ]
        force_full_mirror = (
            pre_report["location_gaps"].get("cities_id_mismatch", 0) > 0
            or pre_report["location_gaps"].get("areas_id_mismatch", 0) > 0
            or pre_report["location_gaps"].get("locations_id_mismatch", 0) > 0
        )
        for dst_table, src_table, cols, src_sql in mirror_specs:
            ccur.execute(f"SELECT COUNT(*), COALESCE(MAX(id), 0) FROM {src_table};")
            src_cnt, src_max = ccur.fetchone()
            dcur.execute(f"SELECT COUNT(*), COALESCE(MAX(id), 0) FROM {dst_table};")
            dst_cnt, dst_max = dcur.fetchone()
            if (not force_full_mirror) and (src_cnt == dst_cnt and src_max == dst_max) and dst_table != "ref_cha.page_categories":
                stats["ref_cha_refreshed"][dst_table] = 0
                continue
            ccur.execute(src_sql)
            rows = ccur.fetchall()
            dcur.execute(f"TRUNCATE TABLE {dst_table};")
            stats["ref_cha_refreshed"][dst_table] = _copy_rows(dcur, dst_table, cols, rows)

        # Step 5: Reconcile synced_* tracking against actual rows present on Target CHA
        _emit(progress_cb, "Step 5/5: Reconciling local sync tracking against Target CHA", 82, stats)

        # 5a. Reconcile synced_pages
        ccur.execute("SELECT id, db_primary_id, title, item_slug, category_id, city_id, area_id, user_id FROM public.pages;")
        live_pages = ccur.fetchall()
        live_page_by_id = {int(r[0]): r for r in live_pages}
        dcur.execute("SELECT sync_id, source_id, cha_page_id, title, item_slug, category_id, city_id, area_id, user_id FROM gold_mart.synced_pages;")
        stale_sp_ids = []
        archive_sp_rows = []
        for sync_id, src_id, cpid, title, islg, cat_id, cid, aid, uid in dcur.fetchall():
            live_r = live_page_by_id.get(int(cpid)) if cpid is not None else None
            live_db_id = str(live_r[1]).strip() if live_r and live_r[1] is not None else None
            if not live_r or live_db_id != str(src_id):
                stale_sp_ids.append(sync_id)
                archive_sp_rows.append((target["target_signature"], "TARGET_SWITCH_RECONCILE", sync_id, src_id, cpid, title, islg, cat_id, cid, aid, uid))
        if stale_sp_ids:
            execute_values(
                dcur,
                """
                INSERT INTO gold_mart.synced_pages_archive (
                    archived_from_target, archive_reason, sync_id, source_id, cha_page_id,
                    title, item_slug, category_id, city_id, area_id, user_id
                ) VALUES %s;
                """,
                archive_sp_rows,
                page_size=500,
            )
            dcur.execute("DELETE FROM gold_mart.synced_pages WHERE sync_id = ANY(%s);", (stale_sp_ids,))
            stats["archived_synced_pages"] = len(stale_sp_ids)

        # Backfill synced_pages for numeric db_primary_id rows already present on Target CHA & listing_master
        dcur.execute(
            """
            INSERT INTO gold_mart.synced_pages (
                source_id, cha_page_id, title, item_slug, category_id, city_id, area_id,
                user_id, claim_status, ownership_status, protection_status,
                sync_direction, last_pushed_at, last_cha_updated_at
            )
            SELECT
                ep.db_primary_id::bigint, ep.id, LEFT(ep.title, 255), LEFT(ep.item_slug, 255),
                lm.cha_category_id::int, ep.city_id::int, ep.area_id::int,
                1, FALSE, 'unclaimed', 'PROTECTED_AUTO_SYNC',
                'TARGET_RECONCILED', NOW(), NOW()
            FROM ref_cha.existing_pages ep
            JOIN gold_mart.listing_master lm ON lm.primary_source_id = ep.db_primary_id::bigint
            WHERE ep.db_primary_id ~ '^[0-9]+$'
              AND NOT EXISTS (SELECT 1 FROM gold_mart.synced_pages sp WHERE sp.source_id = ep.db_primary_id::bigint)
              AND NOT EXISTS (SELECT 1 FROM gold_mart.synced_pages sp2 WHERE sp2.cha_page_id = ep.id)
            ON CONFLICT DO NOTHING;
            """
        )

        # 5b. Reconcile synced_catalog_items
        ccur.execute("SELECT id, type, LOWER(name_key), name_key, slug, category_id, subcategory_id, source_product_id, status FROM public.catalog_items;")
        live_ci_rows = ccur.fetchall()
        live_ci_by_id = {int(r[0]): (str(r[1]).lower(), r[2]) for r in live_ci_rows}
        dcur.execute("SELECT sync_id, source_product_id, cha_catalog_item_id, type, name_key, slug, category_id, subcategory_id FROM gold_mart.synced_catalog_items;")
        stale_ci_ids = []
        archive_ci_rows = []
        for sync_id, spid, cid, itype, nkey, slug, cat_id, sub_id in dcur.fetchall():
            match = live_ci_by_id.get(int(cid)) if cid is not None else None
            if not match or match != (str(itype or "").lower(), str(nkey or "").lower()):
                stale_ci_ids.append(sync_id)
                archive_ci_rows.append((target["target_signature"], "TARGET_SWITCH_RECONCILE", sync_id, spid, cid, itype, nkey, slug, cat_id, sub_id))
        if stale_ci_ids:
            execute_values(
                dcur,
                """
                INSERT INTO gold_mart.synced_catalog_items_archive (
                    archived_from_target, archive_reason, sync_id, source_product_id,
                    cha_catalog_item_id, type, name_key, slug, category_id, subcategory_id
                ) VALUES %s;
                """,
                archive_ci_rows,
                page_size=500,
            )
            dcur.execute("DELETE FROM gold_mart.synced_catalog_items WHERE sync_id = ANY(%s);", (stale_ci_ids,))
            stats["archived_synced_catalog_items"] = len(stale_ci_ids)

        if live_ci_rows:
            up_ci = [
                (r[7], int(r[0]), r[1], r[3], r[4], r[5], r[6], r[8] or "Active")
                for r in live_ci_rows
            ]
            execute_values(
                dcur,
                """
                INSERT INTO gold_mart.synced_catalog_items (
                    source_product_id, cha_catalog_item_id, type, name_key, slug,
                    category_id, subcategory_id, status, last_synced_at
                ) VALUES %s
                ON CONFLICT (type, name_key) DO UPDATE SET
                    cha_catalog_item_id = EXCLUDED.cha_catalog_item_id,
                    source_product_id = COALESCE(EXCLUDED.source_product_id, gold_mart.synced_catalog_items.source_product_id),
                    slug = EXCLUDED.slug,
                    category_id = EXCLUDED.category_id,
                    subcategory_id = EXCLUDED.subcategory_id,
                    last_synced_at = NOW();
                """,
                up_ci,
                template="(%s, %s, %s, %s, %s, %s, %s, %s, NOW())",
                page_size=500,
            )

        # 5c. Reconcile synced_affiliate_products
        ccur.execute("SELECT id, source, source_product_id, catalog_product_id, product_category_id, category_name, affiliate_url, status FROM public.affiliate_products;")
        live_aff_rows = ccur.fetchall()
        live_aff_by_id = {int(r[0]): (str(r[1]).lower(), r[2]) for r in live_aff_rows}
        dcur.execute(
            """
            SELECT sync_id, offer_id, master_id, source, source_product_id, cha_affiliate_id,
                   cha_catalog_item_id, product_category_id, stage
            FROM gold_mart.synced_affiliate_products;
            """
        )
        stale_aff_ids = []
        archive_aff_rows = []
        for sync_id, oid, mid, src, spid, caid, ccid, pcid, stage in dcur.fetchall():
            match = live_aff_by_id.get(int(caid)) if caid is not None else None
            if not match or match != (str(src or "").lower(), str(spid)):
                stale_aff_ids.append(sync_id)
                archive_aff_rows.append((target["target_signature"], "TARGET_SWITCH_RECONCILE", sync_id, oid, mid, src, spid, caid, ccid, pcid, stage))
        if stale_aff_ids:
            execute_values(
                dcur,
                """
                INSERT INTO gold_mart.synced_affiliate_products_archive (
                    archived_from_target, archive_reason, sync_id, offer_id, master_id,
                    source, source_product_id, cha_affiliate_id, cha_catalog_item_id,
                    product_category_id, stage
                ) VALUES %s;
                """,
                archive_aff_rows,
                page_size=500,
            )
            dcur.execute("DELETE FROM gold_mart.synced_affiliate_products WHERE sync_id = ANY(%s);", (stale_aff_ids,))
            stats["archived_synced_affiliate_products"] = len(stale_aff_ids)

        # Keep ref_cha.location_master_canonical & listing_master location_id aligned
        dcur.execute(
            """
            UPDATE ref_cha.location_master_canonical lmc
            SET cha_location_id = mm.location_id,
                is_cha_backed = TRUE
            FROM ref_cha.location_migration_map mm
            WHERE mm.source_table = 'areas'
              AND mm.source_id = lmc.cha_area_id
              AND (lmc.cha_location_id IS NULL OR lmc.cha_location_id <> mm.location_id);
            """
        )
        dcur.execute(
            """
            UPDATE gold_mart.listing_master lm
            SET cha_location_id = mm.location_id
            FROM ref_cha.location_migration_map mm
            WHERE mm.source_table = 'areas'
              AND mm.source_id = lm.cha_area_id
              AND (lm.cha_location_id IS NULL OR lm.cha_location_id <> mm.location_id);
            """
        )
        dash_conn.commit()

        # Refresh readiness snapshot + staged preview using updated mirrors
        from dry_run_preflight_validator import stage_verified_gold_queue
        from prepare_local_readiness import build_snapshot_payload

        _emit(progress_cb, "Refreshing Readiness Matrix snapshot & staged queue", 92, stats)
        payload = build_snapshot_payload(dcur)
        dcur.execute(
            "INSERT INTO gold_mart.readiness_matrix_snapshot (local_only, payload) VALUES (TRUE, %s::jsonb);",
            (json.dumps(payload),),
        )
        dash_conn.commit()
        stage_verified_gold_queue(sample_size=10000)

        post_report = run_cha_preflight(cha_url=cha_url, dash_url=dash_url)
        dcur.execute(
            """
            UPDATE gold_mart.sync_target_state
            SET last_repaired_at = NOW(), last_reconciled_at = NOW(), updated_at = NOW()
            WHERE target_signature = %s;
            """,
            (target["target_signature"],),
        )
        dash_conn.commit()
        _emit(progress_cb, "Target CHA repair & reconciliation complete", 100, stats)
        return {"pre_report": pre_report, "post_report": post_report, **stats}
    except Exception:
        cha_conn.rollback()
        dash_conn.rollback()
        raise
    finally:
        cha_conn.close()
        dash_conn.close()
