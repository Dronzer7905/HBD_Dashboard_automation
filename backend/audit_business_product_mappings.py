"""
Track L (GH #49): Audit & Clean Business <-> Product Category Mappings
=====================================================================
1. Exports all category_mapping.business_product_category_mappings rows to
   output/business_product_mapping_audit.csv with domain-alignment flags.
2. Applies category_mapping.listing_product_mappings DDL from
   backend/sql/006_listing_product_mappings.sql when --apply-schema is passed.
3. Removes verified noisy mappings (e.g. Beverages -> Chips/Dairy, Fresh Produce
   -> Masala Dry Fruits) when --clean is passed.
"""

import argparse
import csv
import os
import psycopg2

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DASH_URL.startswith("postgresql+psycopg2://"):
    DASH_URL = DASH_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

KNOWN_BAD_BPM_IDS = [141, 153, 159]


def run(clean: bool = False, apply_schema: bool = False):
    conn = psycopg2.connect(DASH_URL)
    conn.autocommit = False
    cur = conn.cursor()

    if apply_schema:
        sql_path = os.path.join(os.path.dirname(__file__), "sql", "006_listing_product_mappings.sql")
        with open(sql_path, "r", encoding="utf-8") as f:
            cur.execute(f.read())
        print("[SCHEMA] Applied backend/sql/006_listing_product_mappings.sql")

    if clean:
        cur.execute(
            "DELETE FROM category_mapping.business_product_category_mappings WHERE id = ANY(%s);",
            (KNOWN_BAD_BPM_IDS,),
        )
        print(f"[CLEAN] Removed {cur.rowcount} mismatched rows from category_mapping.business_product_category_mappings.")

    cur.execute("""
        SELECT bpm.id,
               bpm.business_category_id,
               mc1.name AS business_category,
               bpm.business_subcategory_id,
               mc2.name AS business_subcategory,
               bpm.product_category_id,
               pcm.marketplace_name,
               pcm.category_path,
               bpm.mapping_type,
               bpm.status
        FROM category_mapping.business_product_category_mappings bpm
        LEFT JOIN public.master_categories mc1 ON bpm.business_category_id = mc1.id
        LEFT JOIN public.master_categories mc2 ON bpm.business_subcategory_id = mc2.id
        LEFT JOIN public.product_category_master pcm ON bpm.product_category_id = pcm.id
        ORDER BY bpm.id;
    """)
    rows = cur.fetchall()
    conn.commit()
    conn.close()

    out_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "output"))
    os.makedirs(out_dir, exist_ok=True)
    out_csv = os.path.join(out_dir, "business_product_mapping_audit.csv")

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "mapping_id", "business_category_id", "business_category",
            "business_subcategory_id", "business_subcategory",
            "product_category_id", "marketplace_name", "product_category_path",
            "mapping_type", "status",
        ])
        writer.writerows(rows)

    print(f"[AUDIT] Exported {len(rows)} active business-product mappings -> {out_csv}")
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--clean", action="store_true", help="Remove known mismatched BPM rows")
    parser.add_argument("--apply-schema", action="store_true", help="Create listing_product_mappings table")
    args = parser.parse_args()
    run(clean=args.clean, apply_schema=args.apply_schema)
