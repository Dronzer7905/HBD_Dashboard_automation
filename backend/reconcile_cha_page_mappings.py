"""
Track M (GH #50): Reconcile CityHangaround Page/Category Mappings & HBD Sync Drift
==================================================================================
Safely fixes verified conflicts identified by verify_cha_db_integrity.py:
  1. Backfills pages.category_id (and legacy page_category) for pages that have
     page_category_mapping rows but NULL/empty pages.category_id.
  2. Inserts missing page_category_mapping rows for pages that have valid
     pages.category_id tokens but zero page_category_mapping rows.
  3. Logs ghost rows in testpostgrey.gold_mart.synced_pages (missing from CHA_URL)
     to gold_mart.sync_error_log and removes stale rows from synced_pages.
  4. Refreshes ref_cha.existing_pages from live cityhangaround.public.pages.

Defaults to --dry-run; pass --apply to commit changes.
"""

import argparse
import json
import os
import psycopg2
from psycopg2.extras import execute_values
from verify_cha_db_integrity import CHA_URL, DASH_URL, parse_category_tokens


def reconcile(apply: bool = False):
    cha_conn = psycopg2.connect(CHA_URL)
    cha_conn.autocommit = False
    cha_cur = cha_conn.cursor()

    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = False
    dash_cur = dash_conn.cursor()

    summary = {
        "apply": apply,
        "backfilled_null_page_category_id": 0,
        "inserted_missing_pcm_rows": 0,
        "inserted_missing_legacy_pc_rows": 0,
        "ghost_synced_pages_reconciled": 0,
        "ref_cha_existing_pages_refreshed": 0,
    }

    try:
        # Advance sequences safely before any inserts
        if apply:
            cha_cur.execute("SELECT setval('public.page_category_mapping_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_mapping), 0) + 1, false);")
            cha_cur.execute("SELECT setval('public.page_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category), 0) + 1, false);")

        # 1. Pages with NULL/empty pages.category_id that already have page_category_mapping
        cha_cur.execute("""
            SELECT p.id,
                   ARRAY_AGG(pcm.category_id ORDER BY pcm.is_primary DESC, pcm.sort_order ASC, pcm.id ASC) AS cat_ids
            FROM public.pages p
            JOIN public.page_category_mapping pcm ON pcm.page_id = p.id
            WHERE p.category_id IS NULL OR TRIM(p.category_id) = ''
            GROUP BY p.id
            ORDER BY p.id;
        """)
        null_cat_rows = cha_cur.fetchall()
        print(f"[1/4] Pages with NULL category_id having page_category_mapping: {len(null_cat_rows)}")

        if apply and null_cat_rows:
            for page_id, cat_ids in null_cat_rows:
                cat_str = ",".join(str(c) for c in cat_ids)
                cha_cur.execute(
                    "UPDATE public.pages SET category_id = %s, updated_at = NOW() WHERE id = %s;",
                    (cat_str, page_id),
                )
                summary["backfilled_null_page_category_id"] += 1

                for cid in cat_ids:
                    cha_cur.execute(
                        "SELECT 1 FROM public.page_category WHERE page_id = %s AND category_id = %s LIMIT 1;",
                        (page_id, cid),
                    )
                    if not cha_cur.fetchone():
                        cha_cur.execute(
                            "INSERT INTO public.page_category (category_id, page_id, created_at, updated_at) VALUES (%s, %s, NOW(), NOW());",
                            (cid, page_id),
                        )
                        summary["inserted_missing_legacy_pc_rows"] += 1

        # 2. Pages with valid pages.category_id missing page_category_mapping
        cha_cur.execute("""
            SELECT p.id, p.category_id
            FROM public.pages p
            LEFT JOIN public.page_category_mapping pcm ON pcm.page_id = p.id
            WHERE pcm.id IS NULL
              AND p.category_id IS NOT NULL
              AND TRIM(p.category_id) <> ''
            ORDER BY p.id;
        """)
        missing_pcm_rows = cha_cur.fetchall()
        print(f"[2/4] Pages missing page_category_mapping: {len(missing_pcm_rows)}")

        if apply and missing_pcm_rows:
            cha_cur.execute("SELECT id FROM public.page_categories;")
            valid_cat_ids = {r[0] for r in cha_cur.fetchall()}

            for page_id, raw_cat in missing_pcm_rows:
                tokens = [t for t in parse_category_tokens(raw_cat) if t in valid_cat_ids]
                for idx, cid in enumerate(tokens):
                    cha_cur.execute(
                        """
                        INSERT INTO public.page_category_mapping (page_id, category_id, is_primary, sort_order, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, NOW(), NOW());
                        """,
                        (page_id, cid, idx == 0, idx),
                    )
                    summary["inserted_missing_pcm_rows"] += 1

                    cha_cur.execute(
                        "SELECT 1 FROM public.page_category WHERE page_id = %s AND category_id = %s LIMIT 1;",
                        (page_id, cid),
                    )
                    if not cha_cur.fetchone():
                        cha_cur.execute(
                            "INSERT INTO public.page_category (category_id, page_id, created_at, updated_at) VALUES (%s, %s, NOW(), NOW());",
                            (cid, page_id),
                        )
                        summary["inserted_missing_legacy_pc_rows"] += 1

        # 3. Reconcile ghost rows in testpostgrey.gold_mart.synced_pages
        cha_cur.execute("SELECT id FROM public.pages;")
        live_cha_ids = {r[0] for r in cha_cur.fetchall()}

        dash_cur.execute("""
            SELECT sync_id, source_id, cha_page_id, title, item_slug, sync_direction
            FROM gold_mart.synced_pages
            WHERE cha_page_id IS NOT NULL;
        """)
        synced_rows = dash_cur.fetchall()
        ghost_rows = [r for r in synced_rows if r[2] not in live_cha_ids]
        print(f"[3/4] Ghost gold_mart.synced_pages missing from live CHA_URL: {len(ghost_rows)}")

        if apply and ghost_rows:
            log_tuples = [
                (
                    "gold_mart.synced_pages",
                    str(r[1]),
                    "CHA_RECORD_MISSING",
                    f"Tracked cha_page_id={r[2]} not found in live cityhangaround.public.pages during Track M reconciliation",
                    json.dumps({
                        "sync_id": r[0], "source_id": r[1], "cha_page_id": r[2],
                        "title": r[3], "item_slug": r[4], "sync_direction": r[5],
                    }),
                )
                for r in ghost_rows
            ]
            execute_values(
                dash_cur,
                """
                INSERT INTO gold_mart.sync_error_log (
                    target_table, source_id, error_code, error_message, record_payload
                )
                VALUES %s;
                """,
                log_tuples,
            )
            ghost_sync_ids = [r[0] for r in ghost_rows]
            dash_cur.execute("DELETE FROM gold_mart.synced_pages WHERE sync_id = ANY(%s);", (ghost_sync_ids,))
            summary["ghost_synced_pages_reconciled"] = len(ghost_rows)

        # 4. Refresh ref_cha.existing_pages from live CHA_URL
        cha_cur.execute("SELECT id, db_primary_id::text, title, item_slug, city_id, area_id FROM public.pages ORDER BY id;")
        live_pages = cha_cur.fetchall()
        dash_cur.execute("SELECT COUNT(*) FROM ref_cha.existing_pages;")
        old_ref_cnt = dash_cur.fetchone()[0]
        print(f"[4/4] ref_cha.existing_pages count={old_ref_cnt:,} vs live CHA public.pages={len(live_pages):,}")

        if apply and old_ref_cnt != len(live_pages):
            dash_cur.execute("TRUNCATE TABLE ref_cha.existing_pages;")
            execute_values(
                dash_cur,
                """
                INSERT INTO ref_cha.existing_pages (id, db_primary_id, title, item_slug, city_id, area_id)
                VALUES %s;
                """,
                live_pages,
                page_size=5000,
            )
            summary["ref_cha_existing_pages_refreshed"] = len(live_pages)

        if apply:
            cha_conn.commit()
            dash_conn.commit()
            print("[COMMITTED] Track M reconciliation complete.")
        else:
            cha_conn.rollback()
            dash_conn.rollback()
            print("[DRY-RUN] No changes committed. Pass --apply to execute.")

    except Exception:
        cha_conn.rollback()
        dash_conn.rollback()
        raise
    finally:
        cha_conn.close()
        dash_conn.close()

    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reconcile CityHangaround page/category mappings and HBD sync drift.")
    parser.add_argument("--apply", action="store_true", help="Commit fixes to both databases")
    args = parser.parse_args()
    reconcile(apply=args.apply)
