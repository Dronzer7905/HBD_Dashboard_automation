import ast
import os
import re
import psycopg2
from psycopg2.extras import execute_batch

DST_URL = (
    os.getenv("DASH_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)
if DST_URL.startswith("postgresql+psycopg2://"):
    DST_URL = DST_URL.replace("postgresql+psycopg2://", "postgresql://", 1)

NOISE_PATTERN = re.compile(r"^(?:\d+(?:\.\d+)?\s*stars?|others?|na|n/a|null|none|-+|)$", re.IGNORECASE)


def slugify(text):
    text = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"[-\s]+", "-", text)


def parse_category_string(raw):
    raw = (raw or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        try:
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, list) and len(parsed) > 0:
                return [str(x).strip() for x in parsed if str(x).strip()]
            return []
        except Exception:
            pass
    cleaned = raw.strip("[]'\" ")
    if "," in cleaned:
        return [c.strip(" '\"") for c in cleaned.split(",") if c.strip(" '\"")]
    return [cleaned] if cleaned else []


def is_noise_category(cleaned_name: str) -> bool:
    return bool(NOISE_PATTERN.match((cleaned_name or "").strip()))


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

    # Curated high-frequency canonical domain synonyms mapped to verified ref_cha.pagecategories targets
    domain_synonyms = {
        "university/college": by_name.get("colleges & universities") or by_name.get("college"),
        "budget eats": by_name.get("casual dining") or by_name.get("restaurants"),
        "delivery only": by_name.get("restaurants") or by_name.get("casual dining"),
        "ready-made garment shop": by_name.get("clothing stores") or by_name.get("garments"),
        "fashion brand store": by_name.get("clothing stores") or by_name.get("fashion"),
        "multi-brand fashion store": by_name.get("clothing stores") or by_name.get("fashion"),
        "jewellery store": by_name.get("jewellery shops") or by_name.get("jewellery"),
        "jewellery showrooms": by_name.get("jewellery shops") or by_name.get("jewellery"),
        "cosmetics": by_name.get("cosmetic shops") or by_name.get("cosmetic stores"),
        "electrical accessories": by_name.get("electrical shop") or by_name.get("electrical equipments"),
        "enterprises & traders": by_name.get("traders and distributors") or by_name.get("traders"),
        "electronics repair": by_name.get("electronic equipment repair services") or by_name.get("electronics"),
        "laptops & accessories": by_name.get("computer laptop and office electronics") or by_name.get("computer hardware stores"),
        "fresh produce": by_name.get("fruit shops") or by_name.get("fruits & vegetables") or by_name.get("supermarkets"),
        "fruit and vegetable store": by_name.get("fruit shops") or by_name.get("fruits & vegetables"),
        "tailor-made shop": by_name.get("tailors"),
        "religious goods store": by_name.get("religious stores") or by_name.get("religious site"),
        "convenience store": by_name.get("departmental stores") or by_name.get("supermarkets"),
        "major appliances": by_name.get("home appliance stores") or by_name.get("appliances"),
        "small appliances": by_name.get("home appliance stores") or by_name.get("appliances"),
        "autocare": by_name.get("automobile") or by_name.get("auto repair and services"),
        "car service": by_name.get("auto repair and services") or by_name.get("automobile"),
        "fashion accessories": by_name.get("fashion") or by_name.get("jewellery shops"),
        "fashion store": by_name.get("clothing stores") or by_name.get("fashion"),
        "chemist": by_name.get("chemists and medical stores") or by_name.get("pharmacy"),
        "pharma store": by_name.get("pharmacy") or by_name.get("chemists and medical stores"),
        "medical store": by_name.get("pharmacy") or by_name.get("chemists and medical stores"),
        "furniture store": by_name.get("furniture shops") or by_name.get("furniture"),
        "electronic stores": by_name.get("electronics & electricals") or by_name.get("electronics"),
        "mobile store": by_name.get("mobile store") or by_name.get("mobile phone dealers"),
        "mobile phone dealers": by_name.get("mobile store") or by_name.get("mobile phone dealers"),
        "general store": by_name.get("departmental stores") or by_name.get("supermarkets"),
        "coaching": by_name.get("coaching classes") or by_name.get("coaching institues"),
        "pathology laboratory": by_name.get("pathology clinics") or by_name.get("pathology doctor"),
        "health clinics": by_name.get("clinics"),
        "doctor": by_name.get("doctors") or by_name.get("clinics"),
        "videographer and photograher": by_name.get("photographers") or by_name.get("photography"),
        "transporters": by_name.get("transport services") or by_name.get("logistics"),
        "laundary service": by_name.get("laundry services") or by_name.get("laundry"),
        "optical shop": by_name.get("optometrists") or by_name.get("optical stores"),
        "pan shop": by_name.get("paan shop"),
        "bike showroom": by_name.get("motorcycles & scooters") or by_name.get("automobile"),
        "tax consultants": by_name.get("chartered accountants") or by_name.get("accountants"),
        "cbse schools": by_name.get("school"),
        "sweet shop": by_name.get("mithai shop") or by_name.get("sweets"),
        "grocery delivery": by_name.get("grocery stores") or by_name.get("supermarkets"),
        "garment shops": by_name.get("clothing stores") or by_name.get("boutiques"),
        "textile fabric dealers": by_name.get("textile dealers") or by_name.get("textiles"),
        "pet store": by_name.get("pet shops") or by_name.get("pet stores"),
        "beauty parlour": by_name.get("beauty parlour") or by_name.get("salons"),
        "gym": by_name.get("gym") or by_name.get("gyms"),
        "services": by_name.get("services"),
    }

    # Combine raw categories from BOTH public.item_data AND public.master_table
    cur.execute("""
        WITH combined AS (
            SELECT TRIM(category) AS raw_cat, COUNT(*)::bigint AS cnt
            FROM public.item_data
            WHERE category IS NOT NULL AND TRIM(category) <> ''
            GROUP BY TRIM(category)
            UNION ALL
            SELECT TRIM(business_category) AS raw_cat, COUNT(*)::bigint AS cnt
            FROM public.master_table
            WHERE business_category IS NOT NULL AND TRIM(business_category) <> ''
            GROUP BY TRIM(business_category)
        )
        SELECT raw_cat, SUM(cnt)::bigint AS total_cnt
        FROM combined
        GROUP BY raw_cat
        ORDER BY total_cnt DESC;
    """)
    raw_cats = cur.fetchall()

    matched_rows = []
    mapped_count = 0
    unmapped_count = 0
    noise_count = 0

    def _lookup_match(candidate: str):
        cl = candidate.lower().strip()
        cslug = slugify(candidate)
        if cl in by_name:
            return by_name[cl], "EXACT_NAME", 100
        if cslug in by_slug:
            return by_slug[cslug], "EXACT_SLUG", 95
        if cl + "s" in by_name:
            return by_name[cl + "s"], "PLURAL_S_NAME", 92
        if cl + "es" in by_name:
            return by_name[cl + "es"], "PLURAL_ES_NAME", 92
        if cslug + "-s" in by_slug or cslug + "s" in by_slug:
            return (by_slug.get(cslug + "s") or by_slug.get(cslug + "-s")), "PLURAL_SLUG", 92
        if cl.endswith("s") and cl[:-1] in by_name:
            return by_name[cl[:-1]], "SINGULAR_NAME", 92
        stripped_store = re.sub(r"\b(store|shop|centre|center)\b", "", cl).strip()
        if stripped_store and stripped_store + "s" in by_name:
            return by_name[stripped_store + "s"], "STRIP_STORE_PLURAL", 90
        if cl in domain_synonyms and domain_synonyms[cl]:
            return domain_synonyms[cl], "CURATED_SYNONYM", 88
        return None, None, 0

    for raw_str, cnt in raw_cats:
        parsed_list = parse_category_string(raw_str)
        primary = parsed_list[0] if parsed_list else ""
        prim_lower = primary.lower().strip()

        if is_noise_category(primary):
            noise_count += 1
            matched_rows.append((raw_str, primary, None, None, None, 0, "NOISE_TAG", int(cnt)))
            continue

        match, match_type, confidence = _lookup_match(primary)

        # Fallback: strip promotional prefixes ('Top ', 'Popular ', 'Best ', 'Local ', 'Latest ')
        if not match:
            de_prefixed = re.sub(r"^(?:top|popular|best|local|latest)\s+", "", prim_lower).strip()
            if de_prefixed and de_prefixed != prim_lower:
                m2, mt2, c2 = _lookup_match(de_prefixed)
                if m2:
                    match, match_type, confidence = m2, f"PREFIX_{mt2}", max(84, c2 - 5)

        if not match:
            if re.search(r"\batm\b", prim_lower):
                match = by_name.get("atm")
                match_type, confidence = "TOKEN_ATM", 85
            elif re.search(r"\bbank\b", prim_lower) and "blood" not in prim_lower:
                match = by_name.get("banks") or by_name.get("bank")
                match_type, confidence = "TOKEN_BANK", 85
            elif re.search(r"\bhospital\b", prim_lower) or re.search(r"\bclinic\b", prim_lower):
                match = by_name.get("clinics") or by_name.get("hospitals") or by_name.get("hospital")
                match_type, confidence = "TOKEN_HOSPITAL", 85
            elif re.search(r"\bschool\b", prim_lower):
                match = by_name.get("school") or by_name.get("schools")
                match_type, confidence = "TOKEN_SCHOOL", 85
            elif re.search(r"\b(?:pharm|chemist|medical\s+store)\b", prim_lower):
                match = by_name.get("pharmacy") or by_name.get("chemists and medical stores")
                match_type, confidence = "TOKEN_PHARMA", 84
            elif re.search(r"\belectric", prim_lower):
                match = by_name.get("electrical shop") or by_name.get("electricians")
                match_type, confidence = "TOKEN_ELECTRIC", 82
            elif re.search(r"\b(?:cloth|garment|saree|apparel)\b", prim_lower):
                match = by_name.get("clothing stores") or by_name.get("boutiques")
                match_type, confidence = "TOKEN_APPAREL", 82
            elif re.search(r"\b(?:jewel|goldsmith)\b", prim_lower):
                match = by_name.get("jewellery shops") or by_name.get("jewellery")
                match_type, confidence = "TOKEN_JEWELLERY", 82
            elif re.search(r"\b(?:doctor|physician|surgeon)\b", prim_lower):
                match = by_name.get("doctors") or by_name.get("clinics")
                match_type, confidence = "TOKEN_DOCTOR", 82
            elif re.search(r"\b(?:restaurant|cafe|bakery|dhaba|eatery)\b", prim_lower):
                match = by_name.get("restaurants") or by_name.get("cafes") or by_name.get("bakery")
                match_type, confidence = "TOKEN_DINING", 82

        if match:
            mapped_count += 1
        else:
            unmapped_count += 1
            match_type, confidence = "UNMAPPED", 0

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
            int(cnt),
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
