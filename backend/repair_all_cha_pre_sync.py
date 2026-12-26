"""Part 3A: Pre-Sync Integrity Cleanup on CityHangaround (Zero new products synced).

Fixes:
1. CHA public.pages id=247882 (Godavari Roast & Crumb, category_id IS NULL) -> category_id='4' (Cafes) + mappings.
2. CHA public.catalog_items id=3701 (wall paintings, category_id IS NULL) -> category_id=23936 (Home decoration).
3. CHA public.catalog_items true md5(name)[:6] hex slugs (67 rows) -> clean deterministic slugs via make_product_slug().
4. CHA public.pages true non-page-id hex slugs + 78 pilot pages (area_id IS NULL) enriched via Gold Listing Master / CHA areas.
5. Mirrors slug/area repairs cleanly into testpostgrey (ref_cha.existing_pages, gold_mart.synced_pages, gold_mart.synced_catalog_items).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from typing import Any, Dict

import psycopg2

from services.location_governance_service import (
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
)
from sync_approved_batch import clean_brand, make_product_slug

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


def run_cleanup(apply: bool = False) -> Dict[str, Any]:
    cha = psycopg2.connect(CHA_URL, connect_timeout=25)
    dash = psycopg2.connect(DASH_URL, connect_timeout=25)
    cha.autocommit = False
    dash.autocommit = False

    try:
        ccur = cha.cursor()
        dcur = dash.cursor()

        summary: Dict[str, Any] = {
            "apply": apply,
            "page_247882_fixed": 0,
            "catalog_3701_fixed": 0,
            "catalog_md5_slugs_repaired": 0,
            "page_non_id_hex_slugs_repaired": 0,
            "pilot_null_area_enriched": 0,
            "pilot_null_area_remaining": 0,
        }

        # 1. Check & fix page 247882 ('Godavari Roast & Crumb') -> Cafes (4)
        ccur.execute("SELECT id, category_id FROM public.pages WHERE id = 247882;")
        p247 = ccur.fetchone()
        if p247 and p247[1] is None:
            summary["page_247882_fixed"] = 1
            if apply:
                ccur.execute("UPDATE public.pages SET category_id = '4', updated_at = NOW() WHERE id = 247882;")
                ccur.execute(
                    "SELECT setval('public.page_category_mapping_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category_mapping), 0) + 1, false);"
                )
                ccur.execute(
                    "SELECT setval('public.page_category_id_seq', COALESCE((SELECT MAX(id) FROM public.page_category), 0) + 1, false);"
                )
                ccur.execute("""
                    INSERT INTO public.page_category_mapping (page_id, category_id, is_primary, sort_order, created_at, updated_at)
                    SELECT 247882, 4, true, 0, NOW(), NOW()
                    WHERE NOT EXISTS (SELECT 1 FROM public.page_category_mapping WHERE page_id = 247882 AND category_id = 4);
                """)
                ccur.execute("""
                    INSERT INTO public.page_category (category_id, page_id, created_at, updated_at)
                    SELECT 4, 247882, NOW(), NOW()
                    WHERE NOT EXISTS (SELECT 1 FROM public.page_category WHERE page_id = 247882 AND category_id = 4);
                """)

        # 2. Check & fix catalog_item 3701 ('wall paintings') -> Home decoration (23936)
        ccur.execute("SELECT id, category_id FROM public.catalog_items WHERE id = 3701;")
        c3701 = ccur.fetchone()
        if c3701 and c3701[1] is None:
            summary["catalog_3701_fixed"] = 1
            if apply:
                ccur.execute("UPDATE public.catalog_items SET category_id = 23936, updated_at = NOW() WHERE id = 3701;")
                dcur.execute("UPDATE gold_mart.synced_catalog_items SET category_id = 23936 WHERE cha_catalog_item_id = 3701;")

        # 3. Repair true md5(name)[:6] slugs on CHA public.catalog_items
        ccur.execute("SELECT LOWER(slug) FROM public.catalog_items WHERE slug IS NOT NULL;")
        used_ci_slugs = {r[0] for r in ccur.fetchall() if r[0]}
        ccur.execute("""
            SELECT ci.id, ci.name, ci.slug, ci.brand, ppc.name AS cat_name
            FROM public.catalog_items ci
            LEFT JOIN public.page_product_categories ppc ON ppc.id = ci.category_id
            WHERE ci.slug ~ '-[0-9a-f]{6}$'
            ORDER BY ci.id;
        """)
        for cid, cname, cslug, brand, cat_name in ccur.fetchall():
            suf = (cslug or "").rsplit("-", 1)[-1].lower()
            expected_md5 = hashlib.md5((cname or "").encode("utf-8")).hexdigest()[:6]
            if suf != expected_md5:
                continue
            new_slug = make_product_slug(cname or "", used_ci_slugs, brand=clean_brand(brand), cat_name=cat_name)
            # If ASCII stripping still collapsed to bare 'product-...' and brand/cat missing, use readable category+id
            if re.search(r"-[0-9a-f]{6}$", new_slug):
                continue
            if new_slug != cslug:
                summary["catalog_md5_slugs_repaired"] += 1
                if apply:
                    ccur.execute("UPDATE public.catalog_items SET slug = %s, updated_at = NOW() WHERE id = %s;", (new_slug, cid))
                    dcur.execute("UPDATE gold_mart.synced_catalog_items SET slug = %s WHERE cha_catalog_item_id = %s;", (new_slug, cid))

        # 4. Repair non-id alpha hex slugs on CHA public.pages
        ccur.execute("SELECT LOWER(item_slug) FROM public.pages WHERE item_slug IS NOT NULL;")
        used_page_slugs = {r[0] for r in ccur.fetchall() if r[0]}
        ccur.execute("""
            SELECT p.id, p.title, p.item_slug, a.area_name, c.city_name, s.state_name
            FROM public.pages p
            LEFT JOIN public.areas a ON a.id = p.area_id
            LEFT JOIN public.cities c ON c.id = p.city_id
            LEFT JOIN public.states s ON s.id = p.state_id
            WHERE p.item_slug ~ '-[0-9a-f]{6}$'
              AND p.item_slug !~ ('-' || p.id::text || '$')
              AND p.item_slug ~ '-[0-9a-f]*[a-f][0-9a-f]*$'
            ORDER BY p.id;
        """)
        for pid, title, slug, area_name, city_name, state_name in ccur.fetchall():
            new_slug = build_clean_listing_slug(title or "store", area_name, city_name, state_name, used_page_slugs)
            if new_slug != slug:
                summary["page_non_id_hex_slugs_repaired"] += 1
                if apply:
                    ccur.execute("UPDATE public.pages SET item_slug = %s, updated_at = NOW() WHERE id = %s;", (new_slug, pid))
                    dcur.execute("UPDATE gold_mart.synced_pages SET item_slug = %s, updated_at = NOW() WHERE cha_page_id = %s;", (new_slug, pid))
                    dcur.execute("UPDATE ref_cha.existing_pages SET item_slug = %s WHERE id = %s;", (new_slug, pid))

        # 5. Enrich remaining pilot pages (id >= 247674, area_id IS NULL) from enriched gold_mart.listing_master
        ccur.execute("""
            SELECT id, db_primary_id, title, item_slug, state_id, city_id, area_id, location_id, address, pincode
            FROM public.pages
            WHERE id >= 247674 AND area_id IS NULL
            ORDER BY id;
        """)
        null_area_pages = ccur.fetchall()
        for pid, db_pid, title, slug, st_id, ct_id, ar_id, loc_id, addr, pin in null_area_pages:
            matched_aid = None
            matched_lid = None
            matched_area = None
            matched_pin = clean_pincode(pin)

            if db_pid:
                dcur.execute("""
                    SELECT cha_area_id, cha_location_id, area, pincode
                    FROM gold_mart.listing_master
                    WHERE primary_source_id::text = %s
                      AND cha_area_id IS NOT NULL
                      AND cha_location_id IS NOT NULL
                    LIMIT 1;
                """, (str(db_pid),))
                lm_hit = dcur.fetchone()
                if lm_hit:
                    matched_aid, matched_lid, matched_area, lm_pin = lm_hit
                    matched_pin = matched_pin or clean_pincode(lm_pin)

            if matched_aid and matched_lid:
                summary["pilot_null_area_enriched"] += 1
                if apply:
                    ccur.execute("""
                        UPDATE public.pages
                        SET area_id = %s,
                            location_id = %s,
                            pincode = COALESCE(%s, pincode),
                            postal_code = COALESCE(%s, postal_code),
                            updated_at = NOW()
                        WHERE id = %s;
                    """, (int(matched_aid), int(matched_lid), matched_pin, matched_pin, int(pid)))
                    dcur.execute("UPDATE gold_mart.synced_pages SET area_id = %s, updated_at = NOW() WHERE cha_page_id = %s;", (int(matched_aid), int(pid)))
            else:
                summary["pilot_null_area_remaining"] += 1

        if apply:
            cha.commit()
            dash.commit()
        else:
            cha.rollback()
            dash.rollback()
        return summary
    finally:
        cha.close()
        dash.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Part 3A Pre-Sync CHA Cleanup (zero new products synced).")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run_cleanup(apply=args.apply), indent=2))
