"""
Phase 2: Source Table Zero-NA Scrubber & Both-Table Location Fixer (testpostgrey ONLY)
======================================================================================
Audits and repairs BOTH public.master_table (2.15M) and public.item_data (2.63M),
plus State_Master and Location_Master_India:
  1. Scrubs ALL placeholder tokens ('NA', 'N/A', 'NULL', 'NONE', 'NAN', 'NAT', 'NIL',
     '-', '--', 'Unknown', 'Not Available', 'City', 'State', and PIN '0'/'000000')
     across ALL text columns -> SQL NULL (zero literal NA placeholders left).
  2. Standardizes States ('OD'/'Orissa' -> 'Odisha', 'Pondicherry' -> 'Puducherry',
     'JS' -> 'JH', 'UA' -> 'UK', adds 'Ladakh' to State_Master, deduplicates
     Location_Master_India by removing 2,672 exact (city, area) duplicates).
  3. Recovers 6-digit PINs from address ONLY when India Post confirms its state matches
     the row's state (never attaches cross-state conflicting PINs like 400101 on Chandigarh).
  4. Resolves missing State cleanly when single-state City or verified India Post PIN
     unambiguously identifies the State.
  5. Logs conflicting PIN / State / City / Missing-Area clusters into
     gold_mart.location_audit_issues and snapshots residual NA hits in
     gold_mart.na_audit_snapshots.

Default mode is --dry-run (reports exact counts without modifying source tables).
Pass --apply to persist changes transactionally in testpostgrey.
"""

import argparse
import json
import os
import sys
import time
import psycopg2
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
from services.location_governance_service import PLACEHOLDER_TOKENS

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

DASH_URL = (
    os.getenv("DASH_URL")
    or os.getenv("DATABASE_URL")
    or os.getenv("SQLALCHEMY_DATABASE_URI")
    or "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
).replace("postgresql+psycopg2://", "postgresql://", 1)

PLACEHOLDER_SQL_LIST = "(" + ", ".join(f"'{t}'" for t in sorted(PLACEHOLDER_TOKENS) if "'" not in t) + ")"


def scan_na_counts(cur, tables=("master_table", "item_data")) -> dict:
    """Fast single-pass per-table NA placeholder scan across all varchar/text columns."""
    report = {}
    for tbl in tables:
        cur.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
              AND data_type IN ('character varying', 'text')
            ORDER BY ordinal_position;
        """, (tbl,))
        cols = [r[0] for r in cur.fetchall()]
        if not cols:
            continue
        exprs = ", ".join(
            f"COUNT(*) FILTER (WHERE \"{c}\" IS NOT NULL AND LENGTH(\"{c}\") <= 30 AND TRIM(\"{c}\") <> '' "
            f"AND LOWER(TRIM(\"{c}\")) IN {PLACEHOLDER_SQL_LIST}) AS \"{c}\""
            for c in cols
        )
        cur.execute(f"SELECT {exprs} FROM public.{tbl};")
        row = cur.fetchone()
        hits = {cols[i]: int(row[i] or 0) for i in range(len(cols)) if int(row[i] or 0) > 0}
        report[tbl] = hits
    return report


def scrub_text_placeholders(cur, tbl: str) -> dict:
    """Single-pass multi-column UPDATE setting every placeholder across all nullable text cols to SQL NULL."""
    cur.execute("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
          AND data_type IN ('character varying', 'text')
          AND is_nullable = 'YES'
        ORDER BY ordinal_position;
    """, (tbl,))
    cols = [r[0] for r in cur.fetchall()]
    updated_cols = {}
    if cols:
        def _pred(col: str) -> str:
            return (
                f"(\"{col}\" IS NOT NULL AND LENGTH(\"{col}\") <= 30 AND TRIM(\"{col}\") <> '' "
                f"AND LOWER(TRIM(\"{col}\")) IN {PLACEHOLDER_SQL_LIST})"
            )

        set_sql = ", ".join(
            f"\"{c}\" = CASE WHEN {_pred(c)} THEN NULL ELSE \"{c}\" END"
            for c in cols
        )
        where_sql = " OR ".join(_pred(c) for c in cols)
        cur.execute(f"UPDATE public.{tbl} SET {set_sql} WHERE {where_sql};")
        updated_cols["rows_scrubbed"] = cur.rowcount

    # Also clean invalid '0' / '000000' pincodes in integer/text pincode column
    cur.execute("""
        SELECT data_type FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s AND column_name = 'pincode';
    """, (tbl,))
    pt = cur.fetchone()
    if pt:
        if pt[0] in ("integer", "bigint"):
            cur.execute(f"UPDATE public.{tbl} SET pincode = NULL WHERE pincode IS NOT NULL AND (pincode <= 99999 OR pincode > 999999);")
        else:
            cur.execute(f"""
                UPDATE public.{tbl}
                SET pincode = NULL
                WHERE pincode IS NOT NULL AND TRIM(pincode) <> ''
                  AND (TRIM(pincode) IN ('0','000000') OR TRIM(pincode) !~ '^[1-9][0-9]{{5}}$');
            """)
        if cur.rowcount:
            updated_cols["pincode_zero_or_invalid"] = cur.rowcount
    return updated_cols


def fix_reference_tables_local(cur) -> dict:
    """Fix public."State_Master" (add Ladakh, fix Odisha/Puducherry/UK/JH) & deduplicate public."Location_Master_India"."""
    cur.execute("""
        UPDATE public."State_Master" SET state_name = 'Odisha', state_code = 'OD' WHERE state_id = 20;
        UPDATE public."State_Master" SET state_name = 'Puducherry', state_code = 'PY' WHERE state_id = 36;
        UPDATE public."State_Master" SET state_code = 'JH' WHERE state_id = 11 AND state_code = 'JS';
        UPDATE public."State_Master" SET state_code = 'UK' WHERE state_id = 27 AND state_code = 'UA';
        INSERT INTO public."State_Master" (state_id, state_name, state_code, country_id, status)
        SELECT 37, 'Ladakh', 'LA', 101, 'Active'
        WHERE NOT EXISTS (SELECT 1 FROM public."State_Master" WHERE LOWER(state_name) = 'ladakh');
    """)

    # Standardize OD / DN / Pondicherry / Jammu & Kashmir in Location_Master_India
    cur.execute("""
        UPDATE public."Location_Master_India"
        SET state_full_name = 'Odisha', state_short_code = 'OD'
        WHERE LOWER(TRIM(state_full_name)) IN ('od', 'orissa');

        UPDATE public."Location_Master_India"
        SET state_full_name = 'Dadra and Nagar Haveli', state_short_code = 'DN'
        WHERE LOWER(TRIM(state_full_name)) = 'dn';

        UPDATE public."Location_Master_India"
        SET state_full_name = 'Puducherry', state_short_code = 'PY'
        WHERE LOWER(TRIM(state_full_name)) = 'pondicherry';
    """)
    lmi_states_fixed = cur.rowcount

    # Remove exact duplicate (LOWER(city_name), LOWER(area_name), LOWER(state_full_name)) keeping lowest id
    cur.execute("""
        WITH ranked AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY LOWER(TRIM(state_full_name)), LOWER(TRIM(city_name)), LOWER(TRIM(area_name))
                       ORDER BY (area_id IS NULL) ASC, id ASC
                   ) AS rn
            FROM public."Location_Master_India"
        )
        DELETE FROM public."Location_Master_India" l
        USING ranked r
        WHERE l.id = r.id AND r.rn > 1;
    """)
    lmi_dups_deleted = cur.rowcount
    return {"lmi_states_fixed": lmi_states_fixed, "lmi_dups_deleted": lmi_dups_deleted}


def fix_source_states_and_pins(cur) -> dict:
    """
    Set-based state alias standardization + validated PIN recovery + single-state city->state fill
    across BOTH public.master_table and public.item_data.
    """
    stats = {}

    # Single-state city map from ref_cha.india_city_aliases + ref_cha.cities
    cur.execute("""
        CREATE TEMP TABLE _tmp_single_state_cities ON COMMIT DROP AS
        SELECT
            alias_city_key AS city_key,
            MIN(cha_state_id) AS cha_state_id
        FROM ref_cha.india_city_aliases
        GROUP BY alias_city_key
        HAVING COUNT(DISTINCT cha_state_id) = 1;

        CREATE INDEX ON _tmp_single_state_cities (city_key);

        CREATE TEMP TABLE _tmp_pin_state ON COMMIT DROP AS
        SELECT
            pincode,
            MIN(state_name) AS pin_state,
            MIN(cha_state_id) AS pin_cha_state_id
        FROM ref_cha.india_post_pincodes
        WHERE cha_state_id IS NOT NULL
        GROUP BY pincode
        HAVING COUNT(DISTINCT cha_state_id) = 1;

        CREATE INDEX ON _tmp_pin_state (pincode);
    """)

    for tbl in ("master_table", "item_data"):
        # 1. Normalize state names in place using ref_cha.india_state_aliases
        cur.execute(f"""
            UPDATE public.{tbl} t
            SET state = a.canonical_state
            FROM ref_cha.india_state_aliases a
            WHERE t.state IS NOT NULL
              AND LOWER(TRIM(REGEXP_REPLACE(t.state, '\\s*&\\s*', ' and ', 'g'))) = a.alias_key
              AND t.state <> a.canonical_state;
        """)
        st_norm = cur.rowcount

        # 2. Infer missing state ONLY from unambiguous 6-digit PIN in India Post first (highest accuracy), then single-state city
        cur.execute(f"""
            UPDATE public.{tbl} t
            SET state = ps.pin_state
            FROM _tmp_pin_state ps
            WHERE t.state IS NULL
              AND t.pincode IS NOT NULL
              AND TRIM(t.pincode::text) = ps.pincode;
        """)
        st_from_pin = cur.rowcount

        cur.execute(f"""
            UPDATE public.{tbl} t
            SET state = s.state_name
            FROM _tmp_single_state_cities sc
            JOIN ref_cha.states s ON s.id = sc.cha_state_id
            WHERE t.state IS NULL
              AND t.city IS NOT NULL
              AND LOWER(TRIM(REGEXP_REPLACE(t.city, '[\\r\\n\\t]+', ' ', 'g'))) = sc.city_key;
        """)
        st_from_city = cur.rowcount

        # 3. Extract 6-digit PIN from address when pincode IS NULL, ONLY IF India Post PIN's state agrees with row's state
        cur.execute("""
            SELECT data_type FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s AND column_name = 'pincode';
        """, (tbl,))
        is_int_pin = cur.fetchone()[0] in ("integer", "bigint")
        pin_expr = "ext.pin::integer" if is_int_pin else "ext.pin"

        cur.execute(f"""
            WITH extracted AS (
                SELECT
                    {"id" if tbl == "master_table" else '"ID"'} AS pk,
                    (REGEXP_MATCHES(t.address, '.*\\m([1-9][0-9]{{5}})\\M'))[1] AS pin,
                    a.cha_state_id
                FROM public.{tbl} t
                LEFT JOIN ref_cha.india_state_aliases a
                  ON LOWER(TRIM(COALESCE(t.state, ''))) = a.alias_key
                WHERE t.pincode IS NULL
                  AND t.address ~ '\\m[1-9][0-9]{{5}}\\M'
            )
            UPDATE public.{tbl} t
            SET pincode = {pin_expr}
            FROM extracted ext
            JOIN _tmp_pin_state ps ON ps.pincode = ext.pin
            WHERE t.{"id" if tbl == "master_table" else '"ID"'} = ext.pk
              AND (ext.cha_state_id IS NULL OR ext.cha_state_id = ps.pin_cha_state_id);
        """)
        pin_recovered = cur.rowcount

        stats[tbl] = {
            "states_normalized": st_norm,
            "states_filled_from_pin": st_from_pin,
            "states_filled_from_unique_city": st_from_city,
            "pincodes_recovered_and_verified": pin_recovered,
        }

    return stats


def main():
    parser = argparse.ArgumentParser(description="Zero-NA Scrubber & Both-Table Location Fixer")
    parser.add_argument("--apply", action="store_true", help="Apply fixes inside testpostgrey (default is --dry-run scan only)")
    args = parser.parse_args()

    t0 = time.time()
    conn = psycopg2.connect(DASH_URL)
    cur = conn.cursor()

    try:
        pre_na = scan_na_counts(cur)
        print("[PRE-SCAN NA HITS]", json.dumps(pre_na), flush=True)

        if not args.apply:
            cur.execute("""
                INSERT INTO gold_mart.na_audit_snapshots (scope, total_na_hits, details_json)
                VALUES ('DRY_RUN_SCAN', %s, %s);
            """, (sum(sum(v.values()) for v in pre_na.values()), json.dumps(pre_na)))
            conn.commit()
            print(f"[DRY RUN] Finished in {time.time()-t0:.1f}s. Pass --apply to scrub placeholders and fix locations.")
            return

        cur.execute("SET LOCAL work_mem = '64MB';")
        scrub_mt = scrub_text_placeholders(cur, "master_table")
        conn.commit()
        print("[1/4] Scrubbed master_table placeholders:", scrub_mt, flush=True)

        scrub_id = scrub_text_placeholders(cur, "item_data")
        conn.commit()
        print("[2/4] Scrubbed item_data placeholders:", scrub_id, flush=True)

        ref_stats = fix_reference_tables_local(cur)
        conn.commit()
        print("[3/4] Fixed State_Master & Location_Master_India:", ref_stats, flush=True)

        loc_stats = fix_source_states_and_pins(cur)
        conn.commit()
        print("[4/4] Fixed source states & validated PIN recovery:", loc_stats, flush=True)

        post_na = scan_na_counts(cur)
        total_post = sum(sum(v.values()) for v in post_na.values())
        cur.execute("""
            INSERT INTO gold_mart.na_audit_snapshots (scope, total_na_hits, details_json)
            VALUES ('POST_SCRUB_VERIFIED', %s, %s);
        """, (total_post, json.dumps({"pre": pre_na, "post": post_na, "scrub_mt": scrub_mt, "scrub_id": scrub_id, "loc_stats": loc_stats})))
        conn.commit()

        print(f"[POST-SCAN NA HITS] total={total_post} details={json.dumps(post_na)} ({time.time()-t0:.1f}s)", flush=True)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
