import psycopg2
from psycopg2.extras import execute_batch
import re
import ast

import os
DST_URL = os.getenv("DASH_URL") or os.getenv("SQLALCHEMY_DATABASE_URI")

def slugify(text):
    text = re.sub(r'[^\w\s-]', '', text.lower()).strip()
    return re.sub(r'[-\s]+', '-', text)

def parse_category_string(raw):
    raw = raw.strip()
    if raw.startswith('[') and raw.endswith(']'):
        try:
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, list) and len(parsed) > 0:
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
    cleaned = raw.strip("[]'\" ")
    if ',' in cleaned:
        return [c.strip(" '\"") for c in cleaned.split(',') if c.strip(" '\"")]
    return [cleaned]

def run_crosswalk():
    conn = psycopg2.connect(DST_URL)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("SELECT id, category_name, category_slug FROM ref_cha.pagecategories")
    cha_cats = cur.fetchall()
    
    by_name = {}
    by_slug = {}
    for cid, name, slug in cha_cats:
        if name:
            by_name[name.strip().lower()] = (cid, name, slug)
        if slug:
            by_slug[slug.strip().lower()] = (cid, name, slug)

    # Curated high-frequency canonical domain synonyms
    domain_synonyms = {
        "university/college": by_name.get("colleges & universities") or by_name.get("college"),
        "budget eats": by_name.get("casual dining") or by_name.get("restaurants"),
        "delivery only": by_name.get("restaurants") or by_name.get("casual dining"),
        "ready-made garment shop": by_name.get("clothing stores") or by_name.get("garments"),
        "fashion brand store": by_name.get("clothing stores") or by_name.get("fashion"),
        "multi-brand fashion store": by_name.get("clothing stores") or by_name.get("fashion"),
        "jewellery store": by_name.get("jewellery and accessories") or by_name.get("jewellery"),
        "cosmetics": by_name.get("cosmetic shops") or by_name.get("cosmetic and beauty supply stores"),
        "electrical accessories": by_name.get("electrical goods stores") or by_name.get("electricals"),
        "enterprises & traders": by_name.get("enterprises") or by_name.get("traders"),
        "electronics repair": by_name.get("electronics repair and services") or by_name.get("electronics"),
        "laptops & accessories": by_name.get("computer & laptop sales & service") or by_name.get("computer sales & service"),
        "fresh produce": by_name.get("fruits & vegetables") or by_name.get("supermarkets"),
        "tailor-made shop": by_name.get("tailors"),
        "religious goods store": by_name.get("pooja items") or by_name.get("religious places"),
        "convenience store": by_name.get("departmental stores") or by_name.get("supermarkets"),
        "major appliances": by_name.get("home appliances"),
        "autocare": by_name.get("automobile") or by_name.get("car repair & services"),
        "fashion accessories": by_name.get("jewellery and accessories") or by_name.get("fashion"),
    }

    cur.execute("""
        SELECT category, count(*) as cnt 
        FROM public.item_data 
        WHERE category IS NOT NULL AND category != ''
        GROUP BY category 
        ORDER BY cnt DESC;
    """)
    raw_cats = cur.fetchall()

    matched_rows = []
    mapped_count = 0
    unmapped_count = 0

    for raw_str, cnt in raw_cats:
        parsed_list = parse_category_string(raw_str)
        primary = parsed_list[0] if parsed_list else raw_str.strip()
        prim_lower = primary.lower().strip()
        prim_slug = slugify(primary)

        match = None
        match_type = None
        confidence = 0

        # Tier 1: Exact Name (100)
        if prim_lower in by_name:
            match = by_name[prim_lower]
            match_type = "EXACT_NAME"
            confidence = 100
        # Tier 2: Exact Slug (95)
        elif prim_slug in by_slug:
            match = by_slug[prim_slug]
            match_type = "EXACT_SLUG"
            confidence = 95
        # Tier 3: Bidirectional Plural check (92)
        # e.g., 'salon' -> 'salons', 'supermarket' -> 'supermarkets'
        elif prim_lower + "s" in by_name:
            match = by_name[prim_lower + "s"]
            match_type = "PLURAL_S_NAME"
            confidence = 92
        elif prim_lower + "es" in by_name:
            match = by_name[prim_lower + "es"]
            match_type = "PLURAL_ES_NAME"
            confidence = 92
        elif prim_slug + "-s" in by_slug or prim_slug + "s" in by_slug:
            match = by_slug.get(prim_slug + "s") or by_slug.get(prim_slug + "-s")
            match_type = "PLURAL_SLUG"
            confidence = 92
        # If source is plural ('departmental stores' -> 'departmental store')
        elif prim_lower.endswith("s") and prim_lower[:-1] in by_name:
            match = by_name[prim_lower[:-1]]
            match_type = "SINGULAR_NAME"
            confidence = 92
        # Tier 4: Store / Shop / Centre stripped (90)
        # e.g., "Departmental Store" -> "Departmental Stores"
        elif re.sub(r'\b(store|shop|centre|center)\b', '', prim_lower).strip() + "s" in by_name:
            match = by_name[re.sub(r'\b(store|shop|centre|center)\b', '', prim_lower).strip() + "s"]
            match_type = "STRIP_STORE_PLURAL"
            confidence = 90
        # Tier 5: Curated Domain Synonyms (88)
        elif prim_lower in domain_synonyms and domain_synonyms[prim_lower]:
            match = domain_synonyms[prim_lower]
            match_type = "CURATED_SYNONYM"
            confidence = 88
        # Tier 6: Token boundary keywords (85)
        elif re.search(r'\batm\b', prim_lower):
            match = by_name.get('atm')
            match_type = "TOKEN_ATM"
            confidence = 85
        elif re.search(r'\bbank\b', prim_lower) and 'blood' not in prim_lower:
            match = by_name.get('bank')
            match_type = "TOKEN_BANK"
            confidence = 85
        elif re.search(r'\bhospital\b', prim_lower) or re.search(r'\bclinic\b', prim_lower):
            match = by_name.get('hospitals') or by_name.get('hospital') or by_name.get('clinics')
            match_type = "TOKEN_HOSPITAL"
            confidence = 85
        elif re.search(r'\bschool\b', prim_lower):
            match = by_name.get('schools') or by_name.get('school')
            match_type = "TOKEN_SCHOOL"
            confidence = 85
        else:
            unmapped_count += 1
            match_type = "UNMAPPED"
            confidence = 0

        if match:
            mapped_count += 1

        cid = match[0] if match else None
        cname = match[1] if match else None
        cslug = match[2] if match else None

        matched_rows.append((
            raw_str,
            primary,
            cid,
            cname,
            cslug,
            confidence,
            match_type,
            cnt
        ))

    cur.execute("DROP TABLE IF EXISTS ref_cha.category_crosswalk CASCADE;")
    cur.execute("""
        CREATE TABLE ref_cha.category_crosswalk (
            raw_category_string TEXT PRIMARY KEY,
            cleaned_category_name TEXT,
            cha_category_id INT,
            cha_category_name TEXT,
            cha_category_slug TEXT,
            confidence_score INT,
            match_type TEXT,
            item_count INT
        );
        CREATE INDEX idx_cat_crosswalk_cha_id ON ref_cha.category_crosswalk(cha_category_id);
        CREATE INDEX idx_cat_crosswalk_conf ON ref_cha.category_crosswalk(confidence_score);
    """)

    insert_sql = """
        INSERT INTO ref_cha.category_crosswalk 
        (raw_category_string, cleaned_category_name, cha_category_id, cha_category_name, cha_category_slug, confidence_score, match_type, item_count)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """
    execute_batch(cur, insert_sql, matched_rows, page_size=1000)

    cur.execute("""
        SELECT 
            SUM(CASE WHEN confidence_score >= 80 THEN item_count ELSE 0 END) as mapped_items,
            SUM(item_count) as total_items,
            ROUND(SUM(CASE WHEN confidence_score >= 80 THEN item_count ELSE 0 END)::numeric / SUM(item_count)::numeric * 100, 2) as pct_coverage
        FROM ref_cha.category_crosswalk;
    """)
    mapped_items, total_items, pct = cur.fetchone()

    print("\n=== REFINED CATEGORY MAPPING RESULTS ===")
    print(f"Total Unique Category Strings: {len(raw_cats):,}")
    print(f"  Mapped Category Patterns:    {mapped_count:,}")
    print(f"  Unmapped Patterns:           {unmapped_count:,}")
    print(f"Listing Item Coverage:         {mapped_items:,} / {total_items:,} ({pct}%)")

    conn.close()

if __name__ == "__main__":
    run_crosswalk()
