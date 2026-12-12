"""
Setup Verified Business-to-Product Category Bridge (HBD ref_cha.cha_biz_product_bridge)
====================================================================================
Builds a clean, verified many-to-many mapping between CityHangaround business
categories (page_categories.id) and CityHangaround product categories
(page_product_categories.id) across 17 retail verticals (38 business categories,
55+ product categories) inside testpostgrey before syncing to cityhangaround.
"""

import os
import psycopg2
from psycopg2.extras import execute_values

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

# Each entry: (vertical_name, [page_category_ids], [product_category_ids])
VERTICAL_MAPPINGS = [
    (
        "GROCERY_FMCG",
        [1243, 316, 250, 32],  # Grocery Stores, Supermarkets, Departmental Stores, Kirana Store
        [23894, 24424, 23948, 24114, 24103, 24386, 26320, 24062, 23998, 24419, 24070, 33087, 24476, 24044, 24045, 24049, 33397],
    ),
    (
        "PHARMACY_HEALTH",
        [28322, 1362],  # Local Pharmacies, Pharmacy
        [23895, 24485, 24487, 33595, 25057, 25041, 25043, 24073],
    ),
    (
        "ELECTRONICS_APPLIANCES",
        [28318, 4481],  # Electronics and Appliance Stores, Home Electronics And Home Appliance Stores
        [23890, 26117, 23876, 27064, 26143, 26138, 24127],
    ),
    (
        "MOBILE_PHONES",
        [28344, 957],  # Popular Mobile Phone Dealers, Mobile Phones
        [23918, 32788, 26143, 25899, 23939],
    ),
    (
        "COMPUTERS_IT",
        [28316, 882, 1193, 910],  # Computer Hardware Stores, Computer Accessories, Computer Peripherals...
        [23889, 26138],
    ),
    (
        "CLOTHING_APPAREL",
        [28311, 28313],  # Clothing Stores, Readymade Garment Shops
        [23887, 32521, 26017, 26001, 24313, 47614, 47666, 32500, 24374, 24298, 24299, 24302, 25963, 47747],
    ),
    (
        "KIDS_WEAR",
        [1153],  # Kids Wear Shops
        [24302, 24315],
    ),
    (
        "FOOTWEAR_SHOES",
        [28323, 313, 2367],  # Shoes, Shoe Stores, Footwear Shops Footwear Shops
        [24726, 47732],
    ),
    (
        "JEWELLERY",
        [28312, 285, 916],  # Jewellery Stores, Imitation Jewellery Suppliers, Jewellery
        [23898],
    ),
    (
        "WATCHES",
        [1349],  # Watch Stores
        [23915],
    ),
    (
        "COSMETICS_BEAUTY",
        [1255, 681, 907],  # Cosmetic Stores, Cosmetic Shops, Beauty And Wellness
        [23882, 24195, 24190, 25327, 29904, 29753, 24490, 24091],
    ),
    (
        "FURNITURE",
        [28319],  # Furniture Dealers
        [24508, 27069],
    ),
    (
        "HOME_KITCHEN_DECOR",
        [1145, 1474],  # Furnishing Stores, Home and Decor Stores
        [23896, 24508, 27069, 24510, 27277, 27064],
    ),
    (
        "STATIONERY_ARTS",
        [28310],  # Stationery Stores
        [36658],
    ),
    (
        "BOOKS",
        [240, 1244],  # Book Stores, Text Book Shops
        [23883, 24841],
    ),
    (
        "TOYS_GIFTS",
        [1445, 268],  # Fancy & Gift shop, Gift Shops
        [23913, 24093, 23877, 23898, 23915],
    ),
    (
        "TOYS_ONLY",
        [1228],  # Toys Shop
        [23913, 24093],
    ),
    (
        "SPORTS_FITNESS",
        [40, 1184],  # Sports, Sports Shop
        [24744, 46899, 46894, 28232, 46159, 37528, 32500],
    ),
    (
        "OPTICAL",
        [1211],  # Optical Stores
        [32519],
    ),
    (
        "HARDWARE_ELECTRICAL",
        [28320, 328],  # Hardware and Electrical Shops, Electrical Shop
        [23876, 23890],
    ),
    (
        "AUTOMOTIVE",
        [28343, 931],  # Auto Parts Dealers, Automobiles
        [23884, 23879, 24160],
    ),
    (
        "PET_SHOPS",
        [1335],  # Pet Shops
        [23908],
    ),
]


def run():
    conn = psycopg2.connect(DASH_URL)
    conn.autocommit = False
    cur = conn.cursor()

    # Load valid CHA category names from ref_cha mirrors
    cur.execute("SELECT id, name FROM ref_cha.page_categories;")
    biz_cats = {r[0]: r[1] for r in cur.fetchall()}

    cur.execute("SELECT id, name FROM ref_cha.page_product_categories;")
    prod_cats = {r[0]: r[1] for r in cur.fetchall()}

    # Also find Tools & Home Improvement in ref_cha.page_product_categories dynamically
    for pid, pname in prod_cats.items():
        if pname and pname.lower().strip() in ("tools & home improvement", "tools and home improvement", "home improvement"):
            for vname, _, plist in VERTICAL_MAPPINGS:
                if vname == "HARDWARE_ELECTRICAL" and pid not in plist:
                    plist.append(pid)

    cur.execute("""
        DROP TABLE IF EXISTS ref_cha.cha_biz_product_bridge;
        CREATE TABLE ref_cha.cha_biz_product_bridge (
            id BIGSERIAL PRIMARY KEY,
            vertical_name VARCHAR(80) NOT NULL,
            page_category_id BIGINT NOT NULL,
            page_category_name VARCHAR(255) NOT NULL,
            product_category_id BIGINT NOT NULL,
            product_category_name VARCHAR(255) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            is_verified BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ DEFAULT NOW(),
            CONSTRAINT uq_cha_biz_prod_pair UNIQUE (page_category_id, product_category_id)
        );
    """)

    rows = []
    seen_pairs = set()
    missing_biz = []
    missing_prod = []

    for vertical_name, biz_ids, prod_ids in VERTICAL_MAPPINGS:
        for b_id in biz_ids:
            if b_id not in biz_cats:
                missing_biz.append(b_id)
                continue
            for idx, p_id in enumerate(prod_ids):
                if p_id not in prod_cats:
                    missing_prod.append(p_id)
                    continue
                if (b_id, p_id) in seen_pairs:
                    continue
                seen_pairs.add((b_id, p_id))
                rows.append((
                    vertical_name,
                    b_id,
                    biz_cats[b_id],
                    p_id,
                    prod_cats[p_id],
                    idx + 1,
                ))

    execute_values(
        cur,
        """
        INSERT INTO ref_cha.cha_biz_product_bridge (
            vertical_name, page_category_id, page_category_name,
            product_category_id, product_category_name, sort_order
        )
        VALUES %s;
        """,
        rows,
    )
    conn.commit()

    print(f"[BRIDGE] Inserted {len(rows)} verified business-to-product pairs across {len(VERTICAL_MAPPINGS)} vertical groups.")
    if missing_biz:
        print(f"  [WARN] Missing business category IDs: {set(missing_biz)}")
    if missing_prod:
        print(f"  [WARN] Missing product category IDs: {set(missing_prod)}")

    cur.execute("""
        SELECT COUNT(DISTINCT page_category_id), COUNT(DISTINCT product_category_id)
        FROM ref_cha.cha_biz_product_bridge;
    """)
    b_cnt, p_cnt = cur.fetchone()
    print(f"[BRIDGE] Distinct CHA business categories: {b_cnt} | Distinct CHA product categories: {p_cnt}")
    conn.close()


if __name__ == "__main__":
    run()
