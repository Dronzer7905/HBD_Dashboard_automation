"""
Sync Verified Business-Product Bridge & Staged Catalog Items to CityHangaround
=============================================================================
1. Upserts ref_cha.cha_biz_product_bridge -> cityhangaround.public.page_category_product_category.
2. Upserts gold_mart.staged_catalog_items (VALID, PENDING) -> cityhangaround.public.catalog_items.
3. Records synced IDs in gold_mart.synced_catalog_items and batch metrics in gold_mart.sync_ledger.
"""

import argparse
import json
import os
import psycopg2
from psycopg2.extras import execute_values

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


def run(dry_run: bool = False):
    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = False
    dash_cur = dash_conn.cursor()

    cha_conn = psycopg2.connect(CHA_URL)
    cha_conn.autocommit = False
    cha_cur = cha_conn.cursor()

    # 1. Load bridge rows
    dash_cur.execute("""
        SELECT page_category_id, product_category_id, sort_order
        FROM ref_cha.cha_biz_product_bridge
        WHERE is_verified = TRUE
        ORDER BY page_category_id, sort_order;
    """)
    bridge_rows = dash_cur.fetchall()

    # 2. Load staged catalog items
    dash_cur.execute("""
        SELECT
            staged_id, source_product_id, type, name, slug, name_key,
            category_id, subcategory_id, brand, short_description, description,
            thumbnail_image, gallery, min_price, max_price, mrp, status, detail_checksum
        FROM gold_mart.staged_catalog_items
        WHERE validation_status = 'VALID' AND sync_status = 'PENDING'
        ORDER BY staged_id;
    """)
    staged_items = dash_cur.fetchall()

    print(f"[SYNC] Ready to sync: {len(bridge_rows)} category bridge pairs, {len(staged_items)} catalog items (dry_run={dry_run}).")
    if dry_run:
        dash_conn.close()
        cha_conn.close()
        return

    # Ensure sync_ledger batch entry
    dash_cur.execute("""
        INSERT INTO gold_mart.sync_ledger (batch_name, target_table, total_staged, total_valid, status)
        VALUES (%s, %s, %s, %s, 'STARTED')
        RETURNING batch_id;
    """, ("pilot_1000_catalog_sync", "public.catalog_items", len(staged_items), len(staged_items)))
    batch_id = dash_cur.fetchone()[0]

    # Ensure sequences on CHA are ahead of MAX(id)
    cha_cur.execute("SELECT setval('public.page_category_product_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_product_category), 0) + 1, false);")
    cha_cur.execute("SELECT setval('public.catalog_items_id_seq', COALESCE((SELECT MAX(id) FROM public.catalog_items), 0) + 1, false);")

    # 3. Sync page_category_product_category
    execute_values(
        cha_cur,
        """
        INSERT INTO public.page_category_product_category (
            page_category_id, product_category_id, sort_order, created_at, updated_at
        )
        VALUES %s
        ON CONFLICT (page_category_id, product_category_id) DO UPDATE SET
            sort_order = EXCLUDED.sort_order,
            updated_at = NOW();
        """,
        bridge_rows,
        template="(%s, %s, %s, NOW(), NOW())",
        page_size=500,
    )
    print(f"[1/3] Synced {len(bridge_rows)} bridge pairs -> cityhangaround.public.page_category_product_category.")

    # 4. Sync catalog_items in batches of 250
    synced_records = []
    staged_by_key = {}
    ci_payload = []

    for row in staged_items:
        (
            staged_id, src_id, itype, name, slug, name_key,
            cat_id, sub_id, brand, short_desc, desc,
            thumb, gallery, min_p, max_p, mrp, status, checksum
        ) = row
        staged_by_key[(itype, name_key)] = (staged_id, src_id, checksum)
        gallery_str = json.dumps(gallery) if isinstance(gallery, (list, dict)) else gallery
        ci_payload.append((
            itype, name, slug, name_key,
            cat_id, sub_id, brand, short_desc, desc,
            thumb, gallery_str, src_id, 0, min_p, max_p, mrp, status
        ))

    returned_rows = execute_values(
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
            category_id = EXCLUDED.category_id,
            subcategory_id = EXCLUDED.subcategory_id,
            brand = COALESCE(EXCLUDED.brand, public.catalog_items.brand),
            short_description = COALESCE(EXCLUDED.short_description, public.catalog_items.short_description),
            description = COALESCE(EXCLUDED.description, public.catalog_items.description),
            thumbnail_image = COALESCE(EXCLUDED.thumbnail_image, public.catalog_items.thumbnail_image),
            gallery = COALESCE(EXCLUDED.gallery, public.catalog_items.gallery),
            min_price = EXCLUDED.min_price,
            max_price = EXCLUDED.max_price,
            mrp = EXCLUDED.mrp,
            status = EXCLUDED.status,
            updated_at = NOW()
        RETURNING id, type, name_key, slug, category_id, subcategory_id, status;
        """,
        ci_payload,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, NOW(), NOW())",
        page_size=250,
        fetch=True,
    )

    cha_conn.commit()
    print(f"[2/3] Synced {len(returned_rows)} catalog items -> cityhangaround.public.catalog_items.")

    # 5. Update gold_mart.synced_catalog_items and gold_mart.staged_catalog_items
    synced_ids = []
    for cha_id, itype, name_key, slug, cat_id, sub_id, status in returned_rows:
        staged_id, src_id, checksum = staged_by_key.get((itype, name_key), (None, None, None))
        synced_records.append((
            staged_id, src_id, cha_id, itype, name_key, slug, cat_id, sub_id, checksum, status
        ))
        if staged_id:
            synced_ids.append(staged_id)

    execute_values(
        dash_cur,
        """
        INSERT INTO gold_mart.synced_catalog_items (
            staged_id, source_product_id, cha_catalog_item_id,
            type, name_key, slug, category_id, subcategory_id,
            detail_checksum, status, last_synced_at
        )
        VALUES %s
        ON CONFLICT (type, name_key) DO UPDATE SET
            staged_id = EXCLUDED.staged_id,
            source_product_id = EXCLUDED.source_product_id,
            cha_catalog_item_id = EXCLUDED.cha_catalog_item_id,
            slug = EXCLUDED.slug,
            category_id = EXCLUDED.category_id,
            subcategory_id = EXCLUDED.subcategory_id,
            detail_checksum = EXCLUDED.detail_checksum,
            status = EXCLUDED.status,
            last_synced_at = NOW();
        """,
        synced_records,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
        page_size=500,
    )

    if synced_ids:
        dash_cur.execute("""
            UPDATE gold_mart.staged_catalog_items
            SET sync_status = 'SYNCED', synced_at = NOW()
            WHERE staged_id = ANY(%s);
        """, (synced_ids,))

    dash_cur.execute("""
        UPDATE gold_mart.sync_ledger
        SET total_synced = %s,
            status = 'COMPLETED',
            finished_at = NOW(),
            summary_json = %s::jsonb
        WHERE batch_id = %s;
    """, (
        len(returned_rows),
        json.dumps({"bridge_pairs_synced": len(bridge_rows), "catalog_items_synced": len(returned_rows)}),
        batch_id,
    ))

    dash_conn.commit()
    print(f"[3/3] Updated HBD sync ledger (batch_id={batch_id}) and synced_catalog_items.")

    dash_conn.close()
    cha_conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run(dry_run=args.dry_run)
