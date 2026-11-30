import psycopg2
from psycopg2.extras import execute_batch

import os
DST_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")

def setup_vertical_crosswalk():
    print("[1/3] Connecting to testpostgrey...")
    conn = psycopg2.connect(DST_URL)
    conn.autocommit = True
    cur = conn.cursor()

    print("[2/3] Creating ref_cha.store_product_vertical_crosswalk...")
    cur.execute("DROP TABLE IF EXISTS ref_cha.store_product_vertical_crosswalk CASCADE;")
    cur.execute("""
        CREATE TABLE ref_cha.store_product_vertical_crosswalk (
            id SERIAL PRIMARY KEY,
            business_category_id INT,
            business_category_name TEXT,
            business_category_slug TEXT,
            can_have_products BOOLEAN DEFAULT FALSE,
            allowed_product_platforms TEXT[],
            default_product_category_id INT,
            vertical_name TEXT
        );
        CREATE INDEX idx_sp_vertical_cat_id ON ref_cha.store_product_vertical_crosswalk(business_category_id);
    """)

    # Identify retail product categories vs pure services
    # Let's inspect mapped categories and classify them
    cur.execute("""
        SELECT DISTINCT cha_category_id, cha_category_name, cha_category_slug 
        FROM ref_cha.category_crosswalk 
        WHERE confidence_score >= 80 AND cha_category_id IS NOT NULL;
    """)
    mapped_cats = cur.fetchall()

    vertical_rules = []
    for cid, name, slug in mapped_cats:
        name_lower = name.lower()
        slug_lower = slug.lower()

        # Grocery / FMCG / Supermarket
        if any(k in name_lower or k in slug_lower for k in ['supermarket', 'departmental', 'grocery', 'produce', 'convenience', 'kirana']):
            vertical_rules.append((cid, name, slug, True, ['Blinkit', 'Zepto', 'DMart', 'BigBasket', 'JioMart'], None, 'FMCG_GROCERY'))
        # Pharmacy / Health
        elif any(k in name_lower or k in slug_lower for k in ['pharmacy', 'chemist', 'drugstore', 'medical store']):
            vertical_rules.append((cid, name, slug, True, ['BigBasket', 'Blinkit', 'Zepto'], None, 'PHARMACY'))
        # Electronics / Mobile / Laptops
        elif any(k in name_lower or k in slug_lower for k in ['electronic', 'mobile', 'laptop', 'computer', 'appliances']):
            vertical_rules.append((cid, name, slug, True, ['Amazon', 'Flipkart', 'IndiaMART'], None, 'ELECTRONICS'))
        # Fashion / Garments / Footwear
        elif any(k in name_lower or k in slug_lower for k in ['clothing', 'garment', 'fashion', 'footwear', 'boutique', 'jeweller']):
            vertical_rules.append((cid, name, slug, True, ['Amazon', 'Flipkart', 'IndiaMART'], None, 'FASHION_APPAREL'))
        # Pure services (Strictly NO products)
        else:
            vertical_rules.append((cid, name, slug, False, [], None, 'NON_RETAIL_SERVICE'))

    insert_sql = """
        INSERT INTO ref_cha.store_product_vertical_crosswalk 
        (business_category_id, business_category_name, business_category_slug, can_have_products, allowed_product_platforms, default_product_category_id, vertical_name)
        VALUES (%s, %s, %s, %s, %s, %s, %s);
    """
    execute_batch(cur, insert_sql, vertical_rules, page_size=1000)

    cur.execute("""
        SELECT vertical_name, can_have_products, count(*) 
        FROM ref_cha.store_product_vertical_crosswalk 
        GROUP BY vertical_name, can_have_products 
        ORDER BY count(*) DESC;
    """)
    print("\n[3/3] Store Product Crosswalk Classification:")
    for r in cur.fetchall():
        print(f"  Vertical: {r[0]:22} | Can Have Products: {str(r[1]):5} | Categories: {r[2]:,}")

    conn.close()

if __name__ == "__main__":
    setup_vertical_crosswalk()
