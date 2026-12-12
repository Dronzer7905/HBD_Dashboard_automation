"""
Two-Way Taxonomy & Category Synchronization Engine
==================================================
Handles bidirectional category synchronization between HBD Internal Data Layer and CityHangaround:

1. Inbound (CityHangaround -> HBD):
   Detects new or updated categories created by CityHangaround admins/vendors.
   Pulls them into HBD's ref_cha and HBD mapping dropdowns automatically.

2. Outbound (HBD -> CityHangaround):
   Detects new categories discovered by HBD scrapers/enrichers.
   Creates the category in CityHangaround (pagecategories / page_product_categories)
   with clean slug, assigns parent, and maps the new ID back to HBD crosswalk.

3. Clean Separation of Concerns:
   Bhargav & Ingestion team focus 100% on HBD internal data (Ingestion, Bronze/Silver,
   product_category_master). The Sync process handles all downstream CityHangaround bridge.
"""

import psycopg2
from psycopg2.extras import RealDictCursor, execute_batch
import re
import datetime

import os

CHA_URL = os.getenv("CHA_URL")
DASH_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")

def slugify(text):
    if not text:
        return "category"
    text = re.sub(r'[^\w\s-]', '', str(text).lower()).strip()
    return re.sub(r'[-\s]+', '-', text)[:100]

def sync_new_categories_from_cityhangaround():
    """
    INBOUND: Detects categories newly created on CityHangaround side
    and pulls them into HBD's ref_cha.pagecategories so HBD has immediate access.
    """
    print("[TAXONOMY SYNC] Checking CityHangaround for new categories...")
    try:
        cha_conn = psycopg2.connect(CHA_URL)
        cha_cur = cha_conn.cursor(cursor_factory=RealDictCursor)

        dash_conn = psycopg2.connect(DASH_URL)
        dash_conn.autocommit = True
        dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)
    except Exception as e:
        print(f"[TAXONOMY SYNC] Connection failed (tunnels may be closed): {e}")
        return []

    # 1. Fetch current known category IDs in HBD
    dash_cur.execute("SELECT id FROM ref_cha.pagecategories;")
    known_hbd_ids = set(r["id"] for r in dash_cur.fetchall())

    # 2. Query all categories in CityHangaround
    cha_cur.execute("SELECT id, category_name, category_slug, category_parent_id, created_at FROM public.pagecategories;")
    cha_cats = cha_cur.fetchall()

    new_cats_to_pull = []
    for c in cha_cats:
        if c["id"] not in known_hbd_ids:
            new_cats_to_pull.append((
                c["id"], c["category_name"], c["category_slug"], c["category_parent_id"]
            ))

    if new_cats_to_pull:
        print(f"       Found {len(new_cats_to_pull)} NEW category(ies) on CityHangaround! Pulling into HBD...")
        insert_sql = """
            INSERT INTO ref_cha.pagecategories (id, category_name, category_slug, category_parent_id)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                category_name = EXCLUDED.category_name,
                category_slug = EXCLUDED.category_slug,
                category_parent_id = EXCLUDED.category_parent_id;
        """
        execute_batch(dash_cur, insert_sql, new_cats_to_pull)
        print(f"       Successfully mirrored {len(new_cats_to_pull)} new categories to HBD ref_cha.")
    else:
        print("       HBD is completely up to date with CityHangaround categories.")

    cha_conn.close()
    dash_conn.close()
    return new_cats_to_pull

def register_and_sync_new_hbd_category(category_name, parent_id=None):
    """
    OUTBOUND: When HBD discovers a new category that doesn't exist in CityHangaround,
    this creates it safely in CityHangaround and maps it back to HBD.
    """
    print(f"[TAXONOMY SYNC] Registering new category from HBD: '{category_name}'...")
    try:
        cha_conn = psycopg2.connect(CHA_URL)
        cha_cur = cha_conn.cursor()

        dash_conn = psycopg2.connect(DASH_URL)
        dash_conn.autocommit = True
        dash_cur = dash_conn.cursor()
    except Exception as e:
        print(f"[TAXONOMY SYNC] Connection failed: {e}")
        return None

    cat_slug = slugify(category_name)

    # Check if already exists in CityHangaround by slug or name
    cha_cur.execute("SELECT id FROM public.pagecategories WHERE category_slug = %s OR LOWER(category_name) = LOWER(%s);", (cat_slug, category_name))
    existing = cha_cur.fetchone()

    if existing:
        cha_id = existing[0]
        print(f"       Category already exists in CityHangaround with ID {cha_id}.")
    else:
        # Create in CityHangaround
        insert_sql = """
            INSERT INTO public.pagecategories (
                category_name, category_slug, category_parent_id, is_approved, is_parent, created_at, updated_at
            ) VALUES (
                %s, %s, %s, 'Y', 'N', NOW(), NOW()
            ) RETURNING id;
        """
        cha_cur.execute(insert_sql, (category_name, cat_slug, parent_id))
        cha_id = cha_cur.fetchone()[0]
        
        # Align sequence
        cha_cur.execute("SELECT setval('public.pagecategories_id_seq', (SELECT MAX(id) FROM public.pagecategories));")
        cha_conn.commit()
        print(f"       Successfully created category '{category_name}' in CityHangaround (New ID={cha_id}).")

    # Update HBD ref_cha and category_crosswalk
    dash_cur.execute("""
        INSERT INTO ref_cha.pagecategories (id, category_name, category_slug, category_parent_id)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            category_name = EXCLUDED.category_name,
            category_slug = EXCLUDED.category_slug;
    """, (cha_id, category_name, cat_slug, parent_id))

    dash_cur.execute("""
        INSERT INTO ref_cha.category_crosswalk (
            raw_category_string, cleaned_category_name, cha_category_id, cha_category_name,
            cha_category_slug, confidence_score, match_type, item_count
        ) VALUES (
            %s, %s, %s, %s, %s, 100, 'DYNAMIC_AUTO_CREATED', 0
        ) ON CONFLICT (raw_category_string) DO UPDATE SET
            cha_category_id = EXCLUDED.cha_category_id,
            cha_category_name = EXCLUDED.cha_category_name,
            confidence_score = 100;
    """, (category_name, category_name, cha_id, category_name, cat_slug))

    cha_conn.close()
    dash_conn.close()
    return cha_id


def sync_new_product_categories_from_cityhangaround(dry_run=True):
    """Mirror new/updated CityHangaround page_product_categories into ref_cha.page_product_categories."""
    if not CHA_URL:
        return {"dry_run": dry_run, "status": "skipped", "reason": "CHA_URL not configured"}
    try:
        cha_conn = psycopg2.connect(CHA_URL)
        cha_cur = cha_conn.cursor(cursor_factory=RealDictCursor)
        dash_conn = psycopg2.connect(DASH_URL)
        dash_conn.autocommit = True
        dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)
    except Exception as exc:
        return {"dry_run": dry_run, "status": "error", "error": str(exc)}

    try:
        dash_cur.execute("SELECT id, parent_id, name, slug FROM ref_cha.page_product_categories;")
        known = {r["id"]: r for r in dash_cur.fetchall()}

        cha_cur.execute("SELECT id, parent_id, name, slug FROM public.page_product_categories;")
        cha_rows = cha_cur.fetchall()

        upserts = [
            (r["id"], r["parent_id"], r["name"], r["slug"])
            for r in cha_rows
            if r["id"] not in known
            or (
                known[r["id"]]["parent_id"] != r["parent_id"]
                or known[r["id"]]["name"] != r["name"]
                or known[r["id"]]["slug"] != r["slug"]
            )
        ]

        if dry_run or not upserts:
            return {"dry_run": dry_run, "cha_total": len(cha_rows), "pending_upserts": len(upserts)}

        execute_batch(
            dash_cur,
            """
            INSERT INTO ref_cha.page_product_categories (id, parent_id, name, slug)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                parent_id = EXCLUDED.parent_id,
                name = EXCLUDED.name,
                slug = EXCLUDED.slug;
            """,
            upserts,
        )
        return {"dry_run": False, "cha_total": len(cha_rows), "upserted_count": len(upserts)}
    finally:
        cha_conn.close()
        dash_conn.close()


if __name__ == "__main__":
    print("Testing Two-Way Category Sync Engine...")
    sync_new_categories_from_cityhangaround()
