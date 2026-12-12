"""
Prepare & Stage 1,000 Diverse, Verified Catalog Products
=======================================================
Selects 1,000 clean, deduplicated products from public.product_master across
all mapped retail verticals, product categories, and marketplaces, and stages
them into gold_mart.staged_catalog_items with validation_status = 'VALID'.
"""

import hashlib
import json
import os
import re
import unicodedata
from collections import defaultdict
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

TARGET_COUNT = 1000


def normalize_name_key(name: str) -> str:
    val = unicodedata.normalize("NFKC", str(name)).lower().strip()
    val = re.sub(r"\s+", " ", val)
    return val[:255]


def make_slug(name: str, used_slugs: set) -> str:
    val = unicodedata.normalize("NFKC", str(name)).lower().strip()
    val = val.replace("&", " and ")
    val = re.sub(r"[^a-z0-9\s-]", "", val)
    base = re.sub(r"[-\s]+", "-", val).strip("-") or "product"
    base = base[:260]
    slug = base
    if slug in used_slugs:
        suffix = hashlib.md5(name.encode("utf-8")).hexdigest()[:6]
        slug = f"{base[:253]}-{suffix}"
    idx = 2
    while slug in used_slugs:
        slug = f"{base[:250]}-{idx}"
        idx += 1
    return slug[:280]


def clean_brand(brand: str):
    if not brand:
        return None
    b = str(brand).strip()
    if b.lower() in ("n/a", "na", "none", "null", "unknown", "generic", "-"):
        return None
    return b[:150]


def compute_checksum(rec: dict) -> str:
    parts = [
        rec["type"],
        rec["name_key"],
        str(rec["category_id"]),
        str(rec["subcategory_id"] or ""),
        str(rec["min_price"]),
        str(rec["mrp"]),
        str(rec["thumbnail_image"] or ""),
    ]
    return hashlib.md5("||".join(parts).encode("utf-8")).hexdigest()


def run():
    cha_conn = psycopg2.connect(CHA_URL)
    cha_cur = cha_conn.cursor()
    cha_cur.execute("SELECT LOWER(slug), LOWER(type), LOWER(name_key) FROM public.catalog_items;")
    existing_cha = cha_cur.fetchall()
    used_slugs = {r[0] for r in existing_cha if r[0]}
    used_type_name_keys = {(r[1], r[2]) for r in existing_cha if r[1] and r[2]}
    cha_conn.close()

    dash_conn = psycopg2.connect(DASH_URL)
    dash_conn.autocommit = False
    dash_cur = dash_conn.cursor()

    # Fetch distinct bridged product_category_ids + their primary vertical
    dash_cur.execute("""
        SELECT DISTINCT ON (product_category_id)
               product_category_id, vertical_name, product_category_name
        FROM ref_cha.cha_biz_product_bridge
        ORDER BY product_category_id, sort_order ASC;
    """)
    bridged_cats = {r[0]: (r[1], r[2]) for r in dash_cur.fetchall()}
    bridged_cat_ids = list(bridged_cats.keys())
    print(f"[1/4] Loaded {len(bridged_cat_ids)} bridged CHA product categories.")

    # Pull up to 80 candidate clean products per bridged product category (diversified across marketplaces)
    dash_cur.execute("""
        WITH ranked AS (
            SELECT
                pm.id AS source_product_id,
                pm.marketplace_name,
                pcc.cha_product_category_id AS category_id,
                pm.product_name,
                pm.brand,
                pm.description,
                pm.img_url,
                ROUND(pm.price::numeric, 2) AS price,
                ROUND(GREATEST(COALESCE(pm.list_price, pm.price), pm.price)::numeric, 2) AS mrp,
                ROW_NUMBER() OVER (
                    PARTITION BY pcc.cha_product_category_id, pm.marketplace_name
                    ORDER BY COALESCE(pm.reviews, 0) DESC, COALESCE(pm.stars, 0) DESC, pm.id ASC
                ) AS rn
            FROM public.product_master pm
            JOIN ref_cha.product_category_crosswalk pcc ON pm.product_category_id = pcc.pcm_id
            WHERE pcc.cha_product_category_id = ANY(%s)
              AND pm.price > 0 AND pm.price < 500000
              AND pm.img_url IS NOT NULL AND pm.img_url LIKE 'http%%'
              AND pm.product_name IS NOT NULL
              AND pm.product_name ~ '^[[:ascii:]]+$'
              AND LENGTH(TRIM(pm.product_name)) BETWEEN 10 AND 180
              AND pm.product_name !~* '(test product|dummy|sample|http://|https://)'
        )
        SELECT source_product_id, marketplace_name, category_id, product_name, brand, description, img_url, price, mrp
        FROM ranked
        WHERE rn <= 40
        ORDER BY category_id, rn, marketplace_name;
    """, (bridged_cat_ids,))
    candidates = dash_cur.fetchall()
    print(f"[2/4] Fetched {len(candidates):,} candidate products across bridged categories.")

    # Group by (vertical_name, category_id) for balanced round-robin selection
    buckets = defaultdict(list)
    for row in candidates:
        cat_id = row[2]
        v_name = bridged_cats[cat_id][0]
        buckets[(v_name, cat_id)].append(row)

    # Sort bucket keys so verticals interleave cleanly
    vertical_to_cats = defaultdict(list)
    for v_name, cat_id in sorted(buckets.keys()):
        vertical_to_cats[v_name].append(cat_id)

    vertical_list = sorted(vertical_to_cats.keys())
    v_cat_idx = {v: 0 for v in vertical_list}

    selected_rows = []
    exhausted_buckets = set()

    # Round-robin across verticals, and within each vertical across its product categories
    while len(selected_rows) < TARGET_COUNT and len(exhausted_buckets) < len(buckets):
        progressed = False
        for v_name in vertical_list:
            if len(selected_rows) >= TARGET_COUNT:
                break
            cat_list = vertical_to_cats[v_name]
            if not cat_list:
                continue
            # Find next non-exhausted category in this vertical
            picked = False
            for _ in range(len(cat_list)):
                idx = v_cat_idx[v_name] % len(cat_list)
                v_cat_idx[v_name] += 1
                cat_id = cat_list[idx]
                b_key = (v_name, cat_id)
                if b_key in exhausted_buckets:
                    continue
                while buckets[b_key]:
                    cand = buckets[b_key].pop(0)
                    src_id, mp, cid, pname, brand, desc, img_url, price, mrp = cand
                    clean_name = re.sub(r"\s+", " ", pname.strip())[:255]
                    name_key = normalize_name_key(clean_name)
                    if not name_key or ("product", name_key) in used_type_name_keys:
                        continue
                    slug = make_slug(clean_name, used_slugs)
                    used_slugs.add(slug)
                    used_type_name_keys.add(("product", name_key))

                    clean_desc = re.sub(r"<[^>]+>", " ", str(desc or "")).strip()
                    clean_desc = re.sub(r"\s+", " ", clean_desc)
                    short_desc = (clean_desc[:497] + "...") if len(clean_desc) > 500 else (clean_desc or None)
                    brand_val = clean_brand(brand)
                    gallery_json = json.dumps([img_url.strip()])
                    rec = {
                        "source_product_id": src_id,
                        "source_platform": mp,
                        "vertical_name": v_name,
                        "type": "Product",
                        "name": clean_name,
                        "slug": slug,
                        "name_key": name_key,
                        "category_id": cid,
                        "subcategory_id": None,
                        "brand": brand_val,
                        "short_description": short_desc,
                        "description": clean_desc or None,
                        "thumbnail_image": img_url.strip(),
                        "gallery": gallery_json,
                        "min_price": price,
                        "max_price": price,
                        "mrp": mrp,
                        "status": "Active",
                    }
                    rec["detail_checksum"] = compute_checksum(rec)
                    selected_rows.append(rec)
                    picked = True
                    progressed = True
                    break
                if not buckets[b_key]:
                    exhausted_buckets.add(b_key)
                if picked:
                    break
        if not progressed:
            break

    print(f"[3/4] Selected {len(selected_rows)} deduplicated, validated products.")

    # Stage into gold_mart.staged_catalog_items
    dash_cur.execute("TRUNCATE TABLE gold_mart.staged_catalog_items RESTART IDENTITY;")
    insert_tuples = [
        (
            r["source_product_id"], r["source_platform"], r["vertical_name"],
            r["type"], r["name"], r["slug"], r["name_key"],
            r["category_id"], r["subcategory_id"], r["brand"],
            r["short_description"], r["description"], r["thumbnail_image"], r["gallery"],
            r["min_price"], r["max_price"], r["mrp"], r["status"],
            r["detail_checksum"], "VALID", "Passed all quality and category checks", "PENDING",
        )
        for r in selected_rows
    ]

    execute_values(
        dash_cur,
        """
        INSERT INTO gold_mart.staged_catalog_items (
            source_product_id, source_platform, vertical_name,
            type, name, slug, name_key,
            category_id, subcategory_id, brand,
            short_description, description, thumbnail_image, gallery,
            min_price, max_price, mrp, status,
            detail_checksum, validation_status, validation_notes, sync_status
        )
        VALUES %s;
        """,
        insert_tuples,
        page_size=500,
    )
    dash_conn.commit()

    # Print breakdown
    dash_cur.execute("""
        SELECT vertical_name, COUNT(*), COUNT(DISTINCT category_id)
        FROM gold_mart.staged_catalog_items
        GROUP BY 1
        ORDER BY 2 DESC;
    """)
    print("\n=== Staged 1,000 Products by Vertical ===")
    for r in dash_cur.fetchall():
        print(f"  {r[0]:24s} | products: {r[1]:4d} | product_categories: {r[2]:2d}")

    dash_cur.execute("""
        SELECT source_platform, COUNT(*)
        FROM gold_mart.staged_catalog_items
        GROUP BY 1
        ORDER BY 2 DESC;
    """)
    print("\n=== Staged 1,000 Products by Marketplace ===")
    for r in dash_cur.fetchall():
        print(f"  {r[0]:12s} | products: {r[1]:4d}")

    dash_conn.close()
    print("[4/4] Staging complete!")


if __name__ == "__main__":
    run()
