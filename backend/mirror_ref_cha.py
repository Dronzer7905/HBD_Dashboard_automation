import psycopg2
from psycopg2.extras import execute_batch
import time

import os
SRC_URL = os.getenv("CHA_URL")
DST_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")

def run_mirror():
    start_time = time.time()
    print("[1/6] Connecting to databases...")
    src_conn = psycopg2.connect(SRC_URL)
    src_cur = src_conn.cursor()
    
    dst_conn = psycopg2.connect(DST_URL)
    dst_conn.autocommit = True
    dst_cur = dst_conn.cursor()
    
    print("[2/6] Ensuring ref_cha schema exists in testpostgrey...")
    dst_cur.execute("CREATE SCHEMA IF NOT EXISTS ref_cha;")
    
    # 1. Countries
    print("[3/6] Mirroring countries...")
    src_cur.execute("SELECT id, country_name, country_code FROM public.countries")
    countries = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.countries CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.countries (
            id INT PRIMARY KEY,
            country_name TEXT,
            country_code TEXT
        );
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.countries VALUES (%s, %s, %s)", countries)
    print(f"       Populated ref_cha.countries with {len(countries):,} rows.")

    # 2. States
    print("[3/6] Mirroring states...")
    src_cur.execute("SELECT id, country_id, state_name FROM public.states")
    states = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.states CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.states (
            id INT PRIMARY KEY,
            country_id INT,
            state_name TEXT
        );
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.states VALUES (%s, %s, %s)", states)
    print(f"       Populated ref_cha.states with {len(states):,} rows.")

    # 3. Cities
    print("[3/6] Mirroring cities (id, state_id, city_name, city_slug)...")
    src_cur.execute("SELECT id, state_id, city_name, city_slug FROM public.cities")
    cities = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.cities CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.cities (
            id INT PRIMARY KEY,
            state_id INT,
            city_name TEXT,
            city_slug TEXT
        );
        CREATE INDEX idx_ref_cities_slug ON ref_cha.cities(city_slug);
        CREATE INDEX idx_ref_cities_lower_name ON ref_cha.cities(LOWER(city_name));
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.cities VALUES (%s, %s, %s, %s)", cities, page_size=2000)
    print(f"       Populated ref_cha.cities with {len(cities):,} rows.")

    # 4. Areas (281k rows)
    print("[4/6] Mirroring areas (id, city_id, area_name, area_slug)...")
    src_cur.execute("SELECT id, city_id, area_name, area_slug FROM public.areas")
    areas = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.areas CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.areas (
            id INT PRIMARY KEY,
            city_id INT,
            area_name TEXT,
            area_slug TEXT
        );
        CREATE INDEX idx_ref_areas_city ON ref_cha.areas(city_id);
        CREATE INDEX idx_ref_areas_slug ON ref_cha.areas(area_slug);
        CREATE INDEX idx_ref_areas_lower_name ON ref_cha.areas(LOWER(area_name));
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.areas VALUES (%s, %s, %s, %s)", areas, page_size=5000)
    print(f"       Populated ref_cha.areas with {len(areas):,} rows.")

    # 5. Page Categories (24k rows)
    print("[5/6] Mirroring pagecategories (id, category_name, category_slug, category_parent_id)...")
    src_cur.execute("SELECT id, category_name, category_slug, category_parent_id FROM public.pagecategories")
    cats = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.pagecategories CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.pagecategories (
            id INT PRIMARY KEY,
            category_name TEXT,
            category_slug TEXT,
            category_parent_id INT
        );
        CREATE INDEX idx_ref_pagecat_slug ON ref_cha.pagecategories(category_slug);
        CREATE INDEX idx_ref_pagecat_lower_name ON ref_cha.pagecategories(LOWER(category_name));
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.pagecategories VALUES (%s, %s, %s, %s)", cats, page_size=2000)
    print(f"       Populated ref_cha.pagecategories with {len(cats):,} rows.")

    # 6. Page Product Categories (23k rows)
    print("[5/6] Mirroring page_product_categories (id, parent_id, name, slug)...")
    src_cur.execute("SELECT id, parent_id, name, slug FROM public.page_product_categories")
    prod_cats = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.page_product_categories CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.page_product_categories (
            id INT PRIMARY KEY,
            parent_id INT,
            name TEXT,
            slug TEXT
        );
        CREATE INDEX idx_ref_prodcat_slug ON ref_cha.page_product_categories(slug);
        CREATE INDEX idx_ref_prodcat_lower_name ON ref_cha.page_product_categories(LOWER(name));
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.page_product_categories VALUES (%s, %s, %s, %s)", prod_cats, page_size=2000)
    print(f"       Populated ref_cha.page_product_categories with {len(prod_cats):,} rows.")

    # 7. Existing Pages Identifiers (to prevent re-sync or collision)
    print("[6/6] Mirroring existing pages (id, db_primary_id, title, item_slug, city_id, area_id)...")
    src_cur.execute("SELECT id, db_primary_id, title, item_slug, city_id, area_id FROM public.pages")
    existing_pages = src_cur.fetchall()
    dst_cur.execute("DROP TABLE IF EXISTS ref_cha.existing_pages CASCADE;")
    dst_cur.execute("""
        CREATE TABLE ref_cha.existing_pages (
            id INT PRIMARY KEY,
            db_primary_id TEXT,
            title TEXT,
            item_slug TEXT,
            city_id INT,
            area_id INT
        );
        CREATE INDEX idx_ref_pages_dbid ON ref_cha.existing_pages(db_primary_id);
        CREATE INDEX idx_ref_pages_slug ON ref_cha.existing_pages(item_slug);
    """)
    execute_batch(dst_cur, "INSERT INTO ref_cha.existing_pages VALUES (%s, %s, %s, %s, %s, %s)", existing_pages, page_size=5000)
    print(f"       Populated ref_cha.existing_pages with {len(existing_pages):,} rows.")

    elapsed = round(time.time() - start_time, 2)
    print(f"\nSUCCESS: All CityHangaround reference entities mirrored into testpostgrey.ref_cha in {elapsed}s!")
    src_conn.close()
    dst_conn.close()

if __name__ == "__main__":
    run_mirror()
