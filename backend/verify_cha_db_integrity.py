"""
Track M (GH #50): CityHangaround DB Category & Page Mapping Verification
========================================================================
Performs a read-only integrity audit across CityHangaround DB (CHA_URL) and
HBD Dashboard DB (DASH_URL) covering:
  1. Category mapping accuracy (pages.category_id <-> page_categories <-> page_category_mapping)
  2. Zero duplicate slug / db_primary_id / recent page conflicts
  3. Zero literal 'NA'/'N/A'/'null'/'-' placeholders and zero orphaned FKs
  4. Catalog & bridge integrity (catalog_items, page_category_product_category)
  5. HBD sync drift (gold_mart.synced_pages & ref_cha.existing_pages vs live CHA)
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional
import psycopg2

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

PLACEHOLDER_TOKENS = {"na", "n/a", "null", "none", "nan", "nat", "-", "--"}


def parse_category_tokens(raw_category_id: Optional[str]) -> List[int]:
    """Parse comma-separated category_id values like '35,1352,19828' into unique ints."""
    if not raw_category_id:
        return []
    tokens: List[int] = []
    seen = set()
    for part in str(raw_category_id).split(","):
        cleaned = part.strip()
        if not cleaned or not cleaned.isdigit():
            continue
        val = int(cleaned)
        if val > 0 and val not in seen:
            seen.add(val)
            tokens.append(val)
    return tokens


def is_placeholder_value(val: Any) -> bool:
    """Return True if value is a literal NA/N/A/null/placeholder token."""
    if val is None:
        return False
    return str(val).strip().lower() in PLACEHOLDER_TOKENS


def detect_page_issues(page_row: Dict[str, Any]) -> Dict[str, List[str]]:
    """Inspect a single page dict for literal NA placeholders and missing required fields."""
    na_fields: List[str] = []
    for key in (
        "title", "item_slug", "category_id", "address", "pincode",
        "primary_phone", "item_phone", "email", "item_email",
        "website", "item_website", "open_hours", "status",
    ):
        if is_placeholder_value(page_row.get(key)):
            na_fields.append(key)

    missing_fields: List[str] = []
    if not str(page_row.get("title") or "").strip():
        missing_fields.append("title")
    if not str(page_row.get("item_slug") or "").strip():
        missing_fields.append("item_slug")
    if not parse_category_tokens(page_row.get("category_id")):
        missing_fields.append("category_id")
    if not page_row.get("city_id"):
        missing_fields.append("city_id")
    if not page_row.get("state_id"):
        missing_fields.append("state_id")
    if not page_row.get("user_id"):
        missing_fields.append("user_id")
    if not (str(page_row.get("primary_phone") or "").strip() or str(page_row.get("item_phone") or "").strip()):
        missing_fields.append("phone")
    if not str(page_row.get("address") or "").strip():
        missing_fields.append("address")

    return {"na_fields": na_fields, "missing_fields": missing_fields}


def run_audit(cha_conn, dash_conn) -> Dict[str, Any]:
    cha_cur = cha_conn.cursor()
    dash_cur = dash_conn.cursor()

    # 1. HBD tracking tables
    dash_cur.execute("SELECT cha_page_id FROM gold_mart.synced_pages WHERE cha_page_id IS NOT NULL ORDER BY cha_page_id;")
    synced_cha_ids = [r[0] for r in dash_cur.fetchall()]

    dash_cur.execute("SELECT COUNT(*) FROM ref_cha.existing_pages;")
    ref_existing_count = dash_cur.fetchone()[0]

    # 2. Global CHA pages counts & constraints
    cha_cur.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM public.pages;")
    total_pages, max_page_id = cha_cur.fetchone()

    cha_cur.execute("SELECT COUNT(*) FROM (SELECT item_slug FROM public.pages GROUP BY item_slug HAVING COUNT(*) > 1) d;")
    dup_slugs = cha_cur.fetchone()[0]

    cha_cur.execute("""
        SELECT COUNT(*) FROM (
            SELECT db_primary_id FROM public.pages
            WHERE db_primary_id IS NOT NULL
            GROUP BY db_primary_id HAVING COUNT(*) > 1
        ) d;
    """)
    dup_db_primary_id = cha_cur.fetchone()[0]

    cha_cur.execute("""
        SELECT id, title FROM public.pages
        WHERE category_id IS NULL OR TRIM(category_id) = ''
        ORDER BY id;
    """)
    null_category_pages = [{"id": r[0], "title": r[1]} for r in cha_cur.fetchall()]

    cha_cur.execute("""
        SELECT p.id, p.title, p.category_id
        FROM public.pages p
        LEFT JOIN public.page_category_mapping pcm ON pcm.page_id = p.id
        WHERE pcm.id IS NULL
        ORDER BY p.id;
    """)
    missing_pcm_pages = [{"id": r[0], "title": r[1], "category_id": r[2]} for r in cha_cur.fetchall()]

    cha_cur.execute("""
        SELECT COUNT(*) FILTER (WHERE p.id IS NULL),
               COUNT(*) FILTER (WHERE pc.id IS NULL)
        FROM public.page_category_mapping pcm
        LEFT JOIN public.pages p ON pcm.page_id = p.id
        LEFT JOIN public.page_categories pc ON pcm.category_id = pc.id;
    """)
    pcm_orphan_page, pcm_orphan_cat = cha_cur.fetchone()

    cha_cur.execute("""
        SELECT COUNT(*) FILTER (WHERE p.city_id IS NOT NULL AND c.id IS NULL),
               COUNT(*) FILTER (WHERE p.state_id IS NOT NULL AND s.id IS NULL),
               COUNT(*) FILTER (WHERE p.area_id IS NOT NULL AND a.id IS NULL),
               COUNT(*) FILTER (WHERE p.user_id IS NOT NULL AND u.id IS NULL),
               COUNT(*) FILTER (WHERE p.city_id IS NULL),
               COUNT(*) FILTER (WHERE p.state_id IS NULL)
        FROM public.pages p
        LEFT JOIN public.cities c ON p.city_id = c.id
        LEFT JOIN public.states s ON p.state_id = s.id
        LEFT JOIN public.areas a ON p.area_id = a.id
        LEFT JOIN public.users u ON p.user_id = u.id;
    """)
    bad_city, bad_state, bad_area, bad_user, null_city, null_state = cha_cur.fetchone()

    cha_cur.execute("""
        SELECT COUNT(*) FROM public.pages
        WHERE LOWER(TRIM(COALESCE(address, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(pincode, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(primary_phone, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(item_phone, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(email, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(item_email, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(website, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(item_website, ''))) IN ('na','n/a','null','none','nan','-')
           OR LOWER(TRIM(COALESCE(open_hours, ''))) IN ('na','n/a','null','none','nan','-');
    """)
    literal_na_rows = cha_cur.fetchone()[0]

    # 3. Synced / recent pages audit (user_id=888 or id >= 247600 or tracked in synced_pages)
    cha_cur.execute("""
        SELECT id, user_id, title, item_slug, category_id, subcategory_id,
               city_id, state_id, area_id, address, pincode,
               primary_phone, item_phone, email, item_email, website, item_website,
               open_hours, status
        FROM public.pages
        WHERE id = ANY(%s) OR user_id = 888 OR id >= 247600
        ORDER BY id;
    """, (synced_cha_ids or [-1],))
    cols = [
        "id", "user_id", "title", "item_slug", "category_id", "subcategory_id",
        "city_id", "state_id", "area_id", "address", "pincode",
        "primary_phone", "item_phone", "email", "item_email", "website", "item_website",
        "open_hours", "status",
    ]
    recent_rows = [dict(zip(cols, r)) for r in cha_cur.fetchall()]
    live_recent_ids = {r["id"] for r in recent_rows}

    missing_in_cha = [cid for cid in synced_cha_ids if cid not in live_recent_ids]

    # Validate comma-separated category_id tokens for recent rows
    cha_cur.execute("""
        SELECT p.id, tok
        FROM public.pages p
        CROSS JOIN LATERAL unnest(string_to_array(COALESCE(p.category_id, ''), ',')) AS t(tok)
        LEFT JOIN public.page_categories pc ON NULLIF(TRIM(tok), '')::bigint = pc.id
        WHERE p.id = ANY(%s) AND TRIM(tok) <> '' AND pc.id IS NULL;
    """, (list(live_recent_ids) or [-1],))
    invalid_recent_cat_tokens = [{"page_id": r[0], "token": r[1]} for r in cha_cur.fetchall()]

    recent_na_issues = []
    recent_missing_required = []
    for row in recent_rows:
        issues = detect_page_issues(row)
        if issues["na_fields"]:
            recent_na_issues.append({"id": row["id"], "title": row["title"], "fields": issues["na_fields"]})
        if issues["missing_fields"]:
            recent_missing_required.append({"id": row["id"], "title": row["title"], "fields": issues["missing_fields"]})

    # Near-duplicate recent titles in same city+area
    cha_cur.execute("""
        SELECT LOWER(TRIM(title)), city_id, area_id, ARRAY_AGG(id ORDER BY id)
        FROM public.pages
        WHERE id = ANY(%s)
        GROUP BY 1, 2, 3
        HAVING COUNT(*) > 1;
    """, (list(live_recent_ids) or [-1],))
    near_dup_recent = [
        {"title_norm": r[0], "city_id": r[1], "area_id": r[2], "page_ids": r[3]}
        for r in cha_cur.fetchall()
    ]

    # 4. Catalog & bridge checks
    cha_cur.execute("""
        SELECT COUNT(*) FROM public.catalog_items ci
        LEFT JOIN public.page_product_categories ppc ON ci.category_id = ppc.id
        WHERE ci.category_id IS NOT NULL AND ppc.id IS NULL;
    """)
    catalog_orphan_cats = cha_cur.fetchone()[0]

    cha_cur.execute("""
        SELECT COUNT(*) FROM public.page_category_product_category b
        LEFT JOIN public.page_categories pc ON b.page_category_id = pc.id
        LEFT JOIN public.page_product_categories ppc ON b.product_category_id = ppc.id
        WHERE pc.id IS NULL OR ppc.id IS NULL;
    """)
    bridge_orphans = cha_cur.fetchone()[0]

    return {
        "global_pages": {
            "total_pages": total_pages,
            "max_page_id": max_page_id,
            "dup_slugs": dup_slugs,
            "dup_db_primary_id": dup_db_primary_id,
            "null_category_pages_count": len(null_category_pages),
            "null_category_pages": null_category_pages,
            "missing_pcm_pages_count": len(missing_pcm_pages),
            "missing_pcm_pages": missing_pcm_pages,
            "pcm_orphan_page_id": pcm_orphan_page,
            "pcm_orphan_category_id": pcm_orphan_cat,
            "orphan_fks": {
                "city_id": bad_city,
                "state_id": bad_state,
                "area_id": bad_area,
                "user_id": bad_user,
                "null_city_id": null_city,
                "null_state_id": null_state,
            },
            "literal_na_rows": literal_na_rows,
        },
        "recent_synced_pages": {
            "inspected_count": len(recent_rows),
            "invalid_category_tokens": invalid_recent_cat_tokens,
            "na_issues": recent_na_issues,
            "missing_required_fields": recent_missing_required,
            "near_duplicates": near_dup_recent,
        },
        "catalog_and_bridge": {
            "catalog_items_orphan_category_id": catalog_orphan_cats,
            "bridge_orphan_links": bridge_orphans,
        },
        "hbd_sync_drift": {
            "dash_synced_pages_count": len(synced_cha_ids),
            "synced_pages_missing_in_cha_count": len(missing_in_cha),
            "synced_pages_missing_in_cha": missing_in_cha,
            "ref_cha_existing_pages_count": ref_existing_count,
            "ref_cha_delta": ref_existing_count - total_pages,
        },
    }


def format_markdown_report(report: Dict[str, Any]) -> str:
    g = report["global_pages"]
    r = report["recent_synced_pages"]
    c = report["catalog_and_bridge"]
    d = report["hbd_sync_drift"]
    lines = [
        "# Track M (GH #50) — CityHangaround DB Integrity Audit Report",
        "",
        "## Global `public.pages` & `page_category_mapping` Checks",
        f"- **Total `public.pages`**: {g['total_pages']:,} (max id: `{g['max_page_id']}`)",
        f"- **Duplicate `item_slug`**: {g['dup_slugs']}",
        f"- **Duplicate `db_primary_id` (legacy)**: {g['dup_db_primary_id']}",
        f"- **Pages with `NULL`/empty `category_id`**: {g['null_category_pages_count']}",
        f"- **Pages missing `page_category_mapping`**: {g['missing_pcm_pages_count']}",
        f"- **`page_category_mapping` orphans**: page_id={g['pcm_orphan_page_id']}, category_id={g['pcm_orphan_category_id']}",
        f"- **Orphan geography/user FKs**: {g['orphan_fks']}",
        f"- **Literal `'NA'`/`'N/A'`/`'null'` rows**: {g['literal_na_rows']}",
        "",
        "## Catalog & Category Bridge Checks",
        f"- **`catalog_items` orphan `category_id`**: {c['catalog_items_orphan_category_id']}",
        f"- **`page_category_product_category` orphan links**: {c['bridge_orphan_links']}",
        "",
        "## Recent / Synced Pages & HBD Drift",
        f"- **Recent/synced pages inspected**: {r['inspected_count']}",
        f"- **Invalid category tokens**: {len(r['invalid_category_tokens'])}",
        f"- **Near-duplicate `(title, city_id, area_id)`**: {r['near_duplicates']}",
        f"- **`gold_mart.synced_pages` count**: {d['dash_synced_pages_count']} (missing in CHA: {d['synced_pages_missing_in_cha_count']})",
        f"- **`ref_cha.existing_pages` count**: {d['ref_cha_existing_pages_count']:,} (delta vs live CHA: {d['ref_cha_delta']:+,})",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="Verify CityHangaround DB category and page mapping integrity.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    parser.add_argument("--report-path", type=str, help="Write markdown report to path")
    parser.add_argument("--fail-on-synced-issues", action="store_true", help="Exit 1 if core sync/category/FK conflicts exist")
    args = parser.parse_args()

    cha_conn = psycopg2.connect(CHA_URL)
    dash_conn = psycopg2.connect(DASH_URL)
    try:
        report = run_audit(cha_conn, dash_conn)
    finally:
        cha_conn.close()
        dash_conn.close()

    if args.report_path:
        with open(args.report_path, "w", encoding="utf-8") as f:
            f.write(format_markdown_report(report))

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_markdown_report(report))

    if args.fail_on_synced_issues:
        g = report["global_pages"]
        c = report["catalog_and_bridge"]
        d = report["hbd_sync_drift"]
        r = report["recent_synced_pages"]
        fk_sum = sum(g["orphan_fks"].values())
        failures = (
            g["dup_slugs"]
            + g["null_category_pages_count"]
            + g["missing_pcm_pages_count"]
            + g["pcm_orphan_page_id"]
            + g["pcm_orphan_category_id"]
            + fk_sum
            + g["literal_na_rows"]
            + len(r["invalid_category_tokens"])
            + c["catalog_items_orphan_category_id"]
            + c["bridge_orphan_links"]
            + d["synced_pages_missing_in_cha_count"]
            + abs(d["ref_cha_delta"])
        )
        if failures > 0:
            sys.exit(1)


if __name__ == "__main__":
    main()
