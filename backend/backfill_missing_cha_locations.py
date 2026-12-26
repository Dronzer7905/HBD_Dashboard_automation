"""Backfill missing public.locations and public.location_migration_map entries
for existing CHA cities and areas (e.g., Pune city #7067 + 229 Pune areas),
and mirror them into testpostgrey.ref_cha so cha_location_id resolves cleanly.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from typing import Any, Dict, Optional

import psycopg2
from psycopg2.extras import execute_values

from services.db_dsn import connect_cha, connect_dash


def _slugify(val: Any, fallback: str = "loc") -> str:
    s = re.sub(r"[^a-zA-Z0-9\s-]+", "", str(val or "").lower()).strip()
    return re.sub(r"[-\s]+", "-", s).strip("-")[:120] or fallback


def run_backfill(
    apply: bool = False,
    cha_url: Optional[str] = None,
    dash_url: Optional[str] = None,
) -> Dict[str, Any]:
    cha = psycopg2.connect(cha_url, connect_timeout=25) if cha_url else connect_cha(connect_timeout=25)
    dash = psycopg2.connect(dash_url, connect_timeout=25) if dash_url else connect_dash(connect_timeout=25)
    cha.autocommit = False
    dash.autocommit = False

    try:
        ccur = cha.cursor()
        dcur = dash.cursor()

        # 1. Inspect missing cities in location_migration_map
        ccur.execute("""
            SELECT c.id, c.city_name, c.city_slug, c.state_id
            FROM public.cities c
            LEFT JOIN public.location_migration_map mm
              ON mm.source_table = 'cities' AND mm.source_id = c.id
            WHERE mm.id IS NULL
            ORDER BY c.id;
        """)
        missing_cities = ccur.fetchall()

        # 2. Inspect missing areas in location_migration_map
        ccur.execute("""
            SELECT a.id, a.area_name, a.area_slug, a.city_id
            FROM public.areas a
            LEFT JOIN public.location_migration_map mm
              ON mm.source_table = 'areas' AND mm.source_id = a.id
            WHERE mm.id IS NULL
            ORDER BY a.id;
        """)
        missing_areas = ccur.fetchall()

        summary: Dict[str, Any] = {
            "apply": apply,
            "missing_cities_count": len(missing_cities),
            "missing_areas_count": len(missing_areas),
            "cities_linked_existing_loc": 0,
            "cities_inserted_new_loc": 0,
            "areas_linked_existing_loc": 0,
            "areas_inserted_new_loc": 0,
            "ref_cha_locations_synced": 0,
            "ref_cha_mig_synced": 0,
        }

        if not apply:
            return summary

        # Advance sequences on CHA
        ccur.execute("SELECT setval('public.locations_id_seq', COALESCE((SELECT MAX(id) FROM public.locations), 0) + 1, false);")
        ccur.execute("SELECT setval('public.location_migration_map_id_seq', COALESCE((SELECT MAX(id) FROM public.location_migration_map), 0) + 1, false);")

        # Load state -> location_id map
        ccur.execute("SELECT source_id, location_id FROM public.location_migration_map WHERE source_table = 'states';")
        state_loc = {int(r[0]): int(r[1]) for r in ccur.fetchall()}

        # Load existing city & area location lookups for reuse
        ccur.execute("""
            SELECT id, parent_id, location_type, LOWER(TRIM(name))
            FROM public.locations
            WHERE location_type IN ('city', 'area') AND name IS NOT NULL;
        """)
        existing_city_locs = {}
        existing_area_locs = {}
        for lid, pid, ltype, lname in ccur.fetchall():
            if ltype == "city" and pid is not None:
                existing_city_locs.setdefault((int(pid), lname), int(lid))
            elif ltype == "area" and pid is not None:
                existing_area_locs.setdefault((int(pid), lname), int(lid))

        touched_loc_ids = set()
        touched_mig_rows = []

        # Backfill missing cities
        for cid, cname, cslug, st_id in missing_cities:
            parent_id = state_loc.get(int(st_id)) if st_id is not None else None
            cname_clean = str(cname or f"City {cid}").strip()[:200]
            existing_id = existing_city_locs.get((parent_id, cname_clean.lower())) if parent_id else None
            if existing_id:
                loc_id = existing_id
                summary["cities_linked_existing_loc"] += 1
            else:
                ccur.execute("""
                    INSERT INTO public.locations (
                        parent_id, location_type, name, short_name, slug, status,
                        is_searchable, is_serviceable, created_at, updated_at
                    ) VALUES (%s, 'city', %s, %s, %s, 'Active', true, true, NOW(), NOW())
                    RETURNING id;
                """, (parent_id, cname_clean, cname_clean, cslug or _slugify(cname_clean, f"city-{cid}")))
                loc_id = int(ccur.fetchone()[0])
                summary["cities_inserted_new_loc"] += 1
                if parent_id:
                    existing_city_locs[(parent_id, cname_clean.lower())] = loc_id

            ccur.execute("""
                INSERT INTO public.location_migration_map (source_table, source_id, location_id, created_at)
                VALUES ('cities', %s, %s, NOW())
                RETURNING id;
            """, (cid, loc_id))
            mm_id = int(ccur.fetchone()[0])
            touched_loc_ids.add(loc_id)
            touched_mig_rows.append((mm_id, "cities", cid, loc_id))

        # Reload city -> location_id map
        ccur.execute("SELECT source_id, location_id FROM public.location_migration_map WHERE source_table = 'cities';")
        city_loc = {int(r[0]): int(r[1]) for r in ccur.fetchall()}

        # Backfill missing areas
        for aid, aname, aslug, cid in missing_areas:
            parent_id = city_loc.get(int(cid)) if cid is not None else None
            aname_clean = str(aname or f"Area {aid}").strip()[:255]
            existing_id = existing_area_locs.get((parent_id, aname_clean.lower())) if parent_id else None
            if existing_id:
                loc_id = existing_id
                summary["areas_linked_existing_loc"] += 1
            else:
                ccur.execute("""
                    INSERT INTO public.locations (
                        parent_id, location_type, name, short_name, slug, status,
                        is_searchable, is_serviceable, created_at, updated_at
                    ) VALUES (%s, 'area', %s, %s, %s, 'Active', true, true, NOW(), NOW())
                    RETURNING id;
                """, (parent_id, aname_clean, aname_clean, aslug or _slugify(aname_clean, f"area-{aid}")))
                loc_id = int(ccur.fetchone()[0])
                summary["areas_inserted_new_loc"] += 1
                if parent_id:
                    existing_area_locs[(parent_id, aname_clean.lower())] = loc_id

            ccur.execute("""
                INSERT INTO public.location_migration_map (source_table, source_id, location_id, created_at)
                VALUES ('areas', %s, %s, NOW())
                RETURNING id;
            """, (aid, loc_id))
            mm_id = int(ccur.fetchone()[0])
            touched_loc_ids.add(loc_id)
            touched_mig_rows.append((mm_id, "areas", aid, loc_id))

        cha.commit()

        # Mirror touched locations & migration map rows into testpostgrey.ref_cha
        if touched_loc_ids:
            ccur.execute("""
                SELECT id, parent_id, location_type, name, short_name, slug, postal_code, latitude, longitude, status
                FROM public.locations
                WHERE id = ANY(%s);
            """, (sorted(touched_loc_ids),))
            loc_rows = ccur.fetchall()
            execute_values(
                dcur,
                """
                INSERT INTO ref_cha.locations (
                    id, parent_id, location_type, name, short_name, slug, postal_code, latitude, longitude, status
                ) VALUES %s
                ON CONFLICT (id) DO UPDATE SET
                    parent_id = EXCLUDED.parent_id,
                    location_type = EXCLUDED.location_type,
                    name = EXCLUDED.name,
                    short_name = EXCLUDED.short_name,
                    slug = EXCLUDED.slug,
                    status = EXCLUDED.status;
                """,
                loc_rows,
                page_size=1000,
            )
            summary["ref_cha_locations_synced"] = len(loc_rows)

        if touched_mig_rows:
            execute_values(
                dcur,
                """
                INSERT INTO ref_cha.location_migration_map (id, source_table, source_id, location_id)
                VALUES %s
                ON CONFLICT (source_table, source_id) DO UPDATE SET
                    location_id = EXCLUDED.location_id;
                """,
                touched_mig_rows,
                page_size=1000,
            )
            summary["ref_cha_mig_synced"] = len(touched_mig_rows)

        dcur.execute("""
            UPDATE ref_cha.location_master_canonical lmc
            SET cha_location_id = mm.location_id,
                is_cha_backed = TRUE
            FROM ref_cha.location_migration_map mm
            WHERE mm.source_table = 'areas'
              AND mm.source_id = lmc.cha_area_id
              AND (lmc.cha_location_id IS NULL OR lmc.cha_location_id <> mm.location_id);
        """)
        summary["lmc_updated"] = dcur.rowcount

        dash.commit()
        return summary
    finally:
        cha.close()
        dash.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill missing CHA locations & location_migration_map links.")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run_backfill(apply=args.apply), indent=2))
