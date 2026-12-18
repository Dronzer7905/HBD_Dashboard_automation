"""
Repair Recent HBD Synced Pages on CityHangaround (id 247674..247873)
=====================================================================
Fixes the 200 Dec 12 HBD-synced pages in cityhangaround.public.pages:
  1. Resolves verified `area_id` (public.areas) + `location_id` (location_migration_map)
     from address segments / listing_master WITHOUT city-name echo fallback unless true match.
  2. Validates `pincode` / `postal_code` against ref_cha.india_post_pincodes so cross-state
     corrupted PINs (e.g. 400101 on Chandigarh) are set to NULL instead of saved wrong.
  3. Replaces `-<6-hex>` random slug suffixes (`creative-forum-private-limited-kolkata-fd703e`)
     with clean deterministic slugs (`creative-forum-private-limited`) and updates
     `gold_mart.synced_pages` + `ref_cha.existing_pages`.

Default mode is --dry-run. Pass --apply to persist changes to CHA and testpostgrey.
"""

import argparse
import os
import re
import sys
import psycopg2
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
from services.location_governance_service import (
    RANDOM_HEX_SLUG_RE,
    build_clean_listing_slug,
    clean_location_token,
    clean_pincode,
    extract_pincode_from_address,
)

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

CHA_URL = (
    os.getenv("CHA_URL")
    or "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4@127.0.0.1:15433/cityhangaround?sslmode=disable"
).replace("postgresql+psycopg2://", "postgresql://", 1)

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("DATABASE_URL")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
).replace("postgresql+psycopg2://", "postgresql://", 1)


def main():
    parser = argparse.ArgumentParser(description="Repair area_id, location_id, verified PIN, and clean slugs on 200 Dec 12 CHA pages.")
    parser.add_argument("--apply", action="store_true", help="Apply updates to CHA and testpostgrey")
    args = parser.parse_args()

    cha_conn = psycopg2.connect(CHA_URL)
    dash_conn = psycopg2.connect(DASH_URL)
    cha_cur = cha_conn.cursor()
    dash_cur = dash_conn.cursor()

    try:
        cha_cur.execute("""
            SELECT p.id, p.db_primary_id, p.title, p.item_slug, p.state_id, p.city_id,
                   c.city_name, s.state_name, p.address, p.pincode
            FROM public.pages p
            LEFT JOIN public.cities c ON c.id = p.city_id
            LEFT JOIN public.states s ON s.id = p.state_id
            WHERE p.id BETWEEN 247674 AND 247873
            ORDER BY p.id;
        """)
        pages = cha_cur.fetchall()

        cha_cur.execute("SELECT LOWER(item_slug) FROM public.pages WHERE item_slug IS NOT NULL AND id NOT BETWEEN 247674 AND 247873;")
        used_slugs = {r[0] for r in cha_cur.fetchall()}

        # Preload validated PIN -> cha_state_id map
        dash_cur.execute("""
            SELECT pincode, MIN(cha_state_id)
            FROM ref_cha.india_post_pincodes
            WHERE cha_state_id IS NOT NULL
            GROUP BY pincode
            HAVING COUNT(DISTINCT cha_state_id) = 1;
        """)
        pin_to_state = {r[0]: r[1] for r in dash_cur.fetchall()}

        # Preload area lookup by city_id (exact & space-collapsed)
        city_ids = list({r[5] for r in pages if r[5]})
        dash_cur.execute("""
            SELECT a.city_id, LOWER(TRIM(a.area_name)), LOWER(REGEXP_REPLACE(TRIM(a.area_name), '\\s+', '', 'g')),
                   a.id, a.area_name, mm.location_id
            FROM ref_cha.areas a
            LEFT JOIN ref_cha.location_migration_map mm
              ON mm.source_table = 'areas' AND mm.source_id = a.id
            WHERE a.city_id = ANY(%s)
            ORDER BY a.id ASC;
        """, (city_ids,))
        areas_exact = {}
        areas_compact = {}
        for cid, alow, acomp, aid, aname, loc_id in dash_cur.fetchall():
            areas_exact.setdefault(cid, {}).setdefault(alow, (aid, aname, loc_id))
            areas_compact.setdefault(cid, {}).setdefault(acomp, (aid, aname, loc_id))

        # Preload HBD listing_master rows for db_primary_id
        src_ids = [r[1] for r in pages if r[1]]
        dash_cur.execute("""
            SELECT primary_source_id, area, pincode
            FROM gold_mart.listing_master
            WHERE primary_source_id = ANY(%s);
        """, (src_ids,))
        lm_map = {r[0]: r for r in dash_cur.fetchall()}

        stats = {"total": len(pages), "area_filled": 0, "pin_verified": 0, "pin_rejected_conflict": 0, "slugs_cleaned": 0}
        plan_updates = []

        for pid, src_id, title, old_slug, st_id, cid, cname, sname, addr, cur_pin in pages:
            lm = lm_map.get(src_id)
            raw_area = clean_location_token(lm[1]) if lm else None
            ex_map = areas_exact.get(cid, {})
            cp_map = areas_compact.get(cid, {})

            # Prefer specific locality segments in address over city-echo fallback
            cname_clean_low = (cname or "").strip().lower()
            area_hit = None
            if addr:
                for seg in reversed([x.strip() for x in str(addr).split(",") if x.strip()]):
                    seg_c = re.sub(r"\b[1-9][0-9]{5}\b", "", seg).strip(" -.")
                    if not seg_c or seg_c.lower() == cname_clean_low:
                        continue
                    seg_l = seg_c.lower()
                    seg_comp = re.sub(r"\s+", "", seg_l)
                    area_hit = ex_map.get(seg_l) or cp_map.get(seg_comp)
                    if area_hit:
                        break
            if not area_hit and raw_area:
                r_low = raw_area.lower()
                r_comp = re.sub(r"\s+", "", r_low)
                area_hit = ex_map.get(r_low) or cp_map.get(r_comp)

            # Validate PIN against page.state_id
            cand_pin = extract_pincode_from_address(addr) or clean_pincode(cur_pin) or (clean_pincode(lm[2]) if lm else None)
            valid_pin = None
            if cand_pin:
                expected_st = pin_to_state.get(cand_pin)
                if expected_st is None or expected_st == st_id:
                    valid_pin = cand_pin
                    stats["pin_verified"] += 1
                else:
                    stats["pin_rejected_conflict"] += 1

            area_id = area_hit[0] if area_hit else None
            area_name = area_hit[1] if area_hit else raw_area
            location_id = area_hit[2] if area_hit else None
            if area_id:
                stats["area_filled"] += 1

            clean_slug = build_clean_listing_slug(title, area_name, cname, sname, used_slugs)
            if old_slug and RANDOM_HEX_SLUG_RE.search(old_slug) and not RANDOM_HEX_SLUG_RE.search(clean_slug):
                stats["slugs_cleaned"] += 1

            plan_updates.append((pid, src_id, clean_slug, area_id, location_id, valid_pin, old_slug, area_name))

        print("Dry-run / Repair Summary:", stats)
        for sample in plan_updates[:8]:
            print(f"  Page {sample[0]}: slug '{sample[6]}' -> '{sample[2]}' | area={sample[7]} (#{sample[3]}, loc={sample[4]}) | pin={sample[5]}")

        if not args.apply:
            print("[DRY RUN] Pass --apply to persist these updates.")
            return

        for pid, src_id, clean_slug, area_id, location_id, valid_pin, _old_slug, _aname in plan_updates:
            cha_cur.execute("""
                UPDATE public.pages
                SET
                    item_slug = %s,
                    area_id = COALESCE(%s, area_id),
                    location_id = COALESCE(%s, location_id),
                    pincode = %s,
                    postal_code = %s,
                    updated_at = NOW()
                WHERE id = %s;
            """, (clean_slug, area_id, location_id, valid_pin, valid_pin, pid))

            dash_cur.execute("""
                UPDATE gold_mart.synced_pages
                SET item_slug = %s, updated_at = NOW()
                WHERE cha_page_id = %s;
            """, (clean_slug, pid))

            dash_cur.execute("""
                UPDATE ref_cha.existing_pages
                SET item_slug = %s
                WHERE id = %s;
            """, (clean_slug, pid))

        cha_conn.commit()
        dash_conn.commit()
        print("[APPLIED] Repaired all 200 recent CHA pages cleanly.")
    finally:
        cha_conn.close()
        dash_conn.close()


if __name__ == "__main__":
    main()
