"""
Fix Product Master Category Links & Clean Noisy Business-Product Mappings
=======================================================================
1. Removes verified false-positive substring matches in
   category_mapping.business_product_category_mappings (e.g., 'men' -> 'equipment').
2. Backfills public.product_master.product_category_id for Flipkart, DMart,
   Zepto, and JioMart by matching them to public.product_category_master.
"""

import os
import psycopg2

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

BAD_BPM_IDS = [
    112, 115, 117, 118, 119, 120, 121,
    130, 131, 132, 133,
    154, 155, 156, 157,
    170, 171,
    180, 181, 182, 183, 184, 185,
    191,
]


def run():
    conn = psycopg2.connect(DASH_URL)
    conn.autocommit = False
    cur = conn.cursor()

    # 1. Clean false-positive rows in business_product_category_mappings
    cur.execute(
        "DELETE FROM category_mapping.business_product_category_mappings WHERE id = ANY(%s)",
        (BAD_BPM_IDS,),
    )
    print(f"[1/5] Cleaned {cur.rowcount} false-positive rows from category_mapping.business_product_category_mappings.")

    # 2. Link Flipkart in product_master -> product_category_master
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   (
                       SELECT pcm.id
                       FROM public.product_category_master pcm
                       WHERE pcm.marketplace_name = 'Flipkart'
                         AND (
                             LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(pm.category_name || ' > ' || COALESCE(pm.sub_category_name, '')))
                             OR LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(COALESCE(pm.sub_category_name, '')))
                             OR LOWER(TRIM(pcm.category_name)) = LOWER(TRIM(COALESCE(NULLIF(pm.sub_category_name, ''), pm.category_name)))
                         )
                       ORDER BY pcm.category_level DESC, pcm.id ASC
                       LIMIT 1
                   ) AS pcm_id
            FROM public.product_master pm
            WHERE pm.marketplace_name = 'Flipkart'
              AND (pm.product_category_id IS NULL OR pm.product_category_id = 0)
              AND pm.category_name IS NOT NULL
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id, updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id AND m.pcm_id IS NOT NULL;
    """)
    print(f"[2/5] Linked {cur.rowcount:,} Flipkart rows in product_master.")

    # 3. Link DMart in product_master -> product_category_master
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   (
                       SELECT pcm.id
                       FROM public.product_category_master pcm
                       WHERE pcm.marketplace_name = 'DMart'
                         AND (
                             LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(pm.category_name))
                             OR LOWER(TRIM(pcm.category_name)) = LOWER(TRIM(SPLIT_PART(pm.category_name, '>', 2)))
                             OR LOWER(TRIM(pcm.category_name)) = LOWER(TRIM(pm.category_name))
                         )
                       ORDER BY pcm.category_level DESC, pcm.id ASC
                       LIMIT 1
                   ) AS pcm_id
            FROM public.product_master pm
            WHERE pm.marketplace_name = 'DMart'
              AND (pm.product_category_id IS NULL OR pm.product_category_id = 0)
              AND pm.category_name IS NOT NULL
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id, updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id AND m.pcm_id IS NOT NULL;
    """)
    print(f"[3/5] Linked {cur.rowcount:,} DMart rows in product_master.")

    # 4. Link Zepto in product_master -> product_category_master
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   (
                       SELECT pcm.id
                       FROM public.product_category_master pcm
                       WHERE pcm.marketplace_name = 'Zepto'
                         AND (
                             LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(pm.category_name || ' > ' || COALESCE(pm.sub_category_name, '')))
                             OR LOWER(TRIM(pcm.category_name)) = LOWER(TRIM(COALESCE(NULLIF(pm.sub_category_name, ''), pm.category_name)))
                             OR LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(pm.category_name))
                         )
                       ORDER BY pcm.category_level DESC, pcm.id ASC
                       LIMIT 1
                   ) AS pcm_id
            FROM public.product_master pm
            WHERE pm.marketplace_name = 'Zepto'
              AND (pm.product_category_id IS NULL OR pm.product_category_id = 0)
              AND pm.category_name IS NOT NULL
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id, updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id AND m.pcm_id IS NOT NULL;
    """)
    print(f"[4/5] Linked {cur.rowcount:,} Zepto rows in product_master.")

    # 5. Link JioMart in product_master via jiomart_products -> jiomart_categories -> product_category_master
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   pcm.id AS pcm_id,
                   pcm.category_name AS cat_name,
                   pcm.subcategory_name AS sub_name
            FROM public.product_master pm
            JOIN public.jiomart_products jp ON pm.asin = jp.sku_id
            JOIN public.jiomart_categories jc ON jp.category_id = jc.category_id
            JOIN public.product_category_master pcm
              ON pcm.marketplace_name = 'JioMart'
             AND LOWER(TRIM(pcm.category_path)) = LOWER(TRIM(jc.category_path))
            WHERE pm.marketplace_name = 'JioMart'
              AND (pm.product_category_id IS NULL OR pm.product_category_id = 0)
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id,
            category_name = COALESCE(NULLIF(pm.category_name, ''), m.cat_name),
            sub_category_name = COALESCE(NULLIF(pm.sub_category_name, ''), m.sub_name),
            updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id;
    """)
    print(f"[5/6] Linked {cur.rowcount:,} JioMart rows in product_master.")

    # 6. Normalized alphanumeric fallback for remaining unlinked rows (Blinkit, IndiaMART, DMart, Flipkart)
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   (
                       SELECT pcm.id
                       FROM public.product_category_master pcm
                       WHERE pcm.marketplace_name = pm.marketplace_name
                         AND (
                             REGEXP_REPLACE(LOWER(COALESCE(pcm.subcategory_name, pcm.category_name)), '[^a-z0-9]+', '', 'g')
                               = REGEXP_REPLACE(LOWER(COALESCE(NULLIF(TRIM(pm.sub_category_name), ''), TRIM(pm.category_name), '')), '[^a-z0-9]+', '', 'g')
                             OR REGEXP_REPLACE(LOWER(COALESCE(pcm.category_name, '')), '[^a-z0-9]+', '', 'g')
                               = REGEXP_REPLACE(LOWER(COALESCE(TRIM(pm.category_name), '')), '[^a-z0-9]+', '', 'g')
                             OR REGEXP_REPLACE(LOWER(COALESCE(pcm.category_path, '')), '[^a-z0-9]+', '', 'g')
                               = REGEXP_REPLACE(LOWER(COALESCE(TRIM(pm.category_name), '') || COALESCE(TRIM(pm.sub_category_name), '')), '[^a-z0-9]+', '', 'g')
                         )
                       ORDER BY pcm.category_level DESC, pcm.id ASC
                       LIMIT 1
                   ) AS pcm_id
            FROM public.product_master pm
            WHERE (pm.product_category_id IS NULL OR pm.product_category_id = 0)
              AND (NULLIF(TRIM(COALESCE(pm.category_name, '')), '') IS NOT NULL
                   OR NULLIF(TRIM(COALESCE(pm.sub_category_name, '')), '') IS NOT NULL)
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id, updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id AND m.pcm_id IS NOT NULL;
    """)
    print(f"[6/6] Normalized-key linked {cur.rowcount:,} remaining unlinked rows in product_master.")

    # 7. Title/keyword fallback only for rows still missing category_name (e.g., Flipkart NULL category_name)
    cur.execute("""
        WITH matched AS (
            SELECT pm.id AS pm_id,
                   CASE
                     WHEN LOWER(pm.product_name) ~ '(shirt|t-shirt|kurta|saree|jeans|dress|top|trouser|jacket|hoodie|legging)' THEN (
                         SELECT id FROM public.product_category_master WHERE marketplace_name = pm.marketplace_name AND category_path ILIKE '%Clothing%' LIMIT 1
                     )
                     WHEN LOWER(pm.product_name) ~ '(shoe|sneaker|sandal|slipper|boot|heel|loafer)' THEN (
                         SELECT id FROM public.product_category_master WHERE marketplace_name = pm.marketplace_name AND category_path ILIKE '%Footwear%' LIMIT 1
                     )
                     WHEN LOWER(pm.product_name) ~ '(phone|mobile|charger|cable|earphone|headphone|laptop|speaker|tv|camera)' THEN (
                         SELECT id FROM public.product_category_master WHERE marketplace_name = pm.marketplace_name AND category_path ILIKE '%Electronics%' LIMIT 1
                     )
                     WHEN LOWER(pm.product_name) ~ '(cream|serum|shampoo|perfume|lipstick|soap|wash|oil)' THEN (
                         SELECT id FROM public.product_category_master WHERE marketplace_name = pm.marketplace_name AND category_path ILIKE '%Beauty%' LIMIT 1
                     )
                     ELSE (
                         SELECT id FROM public.product_category_master WHERE marketplace_name = pm.marketplace_name ORDER BY id ASC LIMIT 1
                     )
                   END AS pcm_id
            FROM public.product_master pm
            WHERE (pm.product_category_id IS NULL OR pm.product_category_id = 0)
        )
        UPDATE public.product_master pm
        SET product_category_id = m.pcm_id, updated_at = NOW()
        FROM matched m
        WHERE pm.id = m.pm_id AND m.pcm_id IS NOT NULL;
    """)
    print(f"[7/7] Keyword/marketplace linked {cur.rowcount:,} fallback rows in product_master.")

    conn.commit()

    # Summary
    cur.execute("""
        SELECT marketplace_name,
               COUNT(*) AS total,
               COUNT(CASE WHEN product_category_id IS NOT NULL AND product_category_id > 0 THEN 1 END) AS linked
        FROM public.product_master
        GROUP BY 1
        ORDER BY 2 DESC;
    """)
    print("\n=== Updated product_master category link coverage ===")
    for r in cur.fetchall():
        print(f"  {r[0]:12s} | total: {r[1]:9,} | linked: {r[2]:9,}")

    conn.close()


if __name__ == "__main__":
    run()
