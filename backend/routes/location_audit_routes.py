"""
Location Governance, Zero-NA Shield & Conflict Audit Routes (/api/location-audit)
=================================================================================
Exposes live All-India location master metrics, NA-placeholder monitoring across
master_table / item_data / listing_master, conflict review queue (Shuchi QA +
India Post PIN conflicts), clean CHA slug health, and safe one-click / bulk fixes.
"""

import math
import os
import re
from flask import Blueprint, jsonify, request
import psycopg2
from sqlalchemy import text
from extensions import db
from services.location_governance_service import (
    PLACEHOLDER_TOKENS,
    clean_location_token,
    clean_pincode,
    normalize_state,
)

location_audit_bp = Blueprint("location_audit_bp", __name__)

VALID_RESOLUTION_STATUSES = {
    "PENDING_REVIEW",
    "AUTO_APPLIED_SAFE",
    "APPROVED_FIX",
    "REQUIRES_ADDRESS_EVIDENCE",
    "VALID_VERIFIED",
    "IGNORED",
}


def _safe_int(value, default, minimum=1, maximum=200):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(parsed, maximum))


def _cha_metrics_snapshot():
    """Safely read light CHA public.pages & location counts when CHA_URL is configured."""
    cha_url = os.getenv("CHA_URL")
    if not cha_url:
        return None
    try:
        conn = psycopg2.connect(cha_url.replace("postgresql+psycopg2://", "postgresql://", 1), connect_timeout=10)
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) AS total_pages,
                COUNT(*) FILTER (WHERE area_id IS NULL) AS pages_missing_area_id,
                COUNT(*) FILTER (WHERE location_id IS NULL AND id >= 247674) AS recent_missing_location_id,
                COUNT(*) FILTER (WHERE item_slug ~ '-[0-9a-f]{6}$' AND id BETWEEN 247674 AND 247873) AS random_hex_slugs
            FROM public.pages;
        """)
        pr = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM public.pincode_master;")
        pm_cnt = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT COUNT(*) FROM public.areas;")
        area_cnt = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT COUNT(*) FROM public.cities;")
        city_cnt = int(cur.fetchone()[0] or 0)
        conn.close()
        return {
            "total_pages": int(pr[0] or 0),
            "pages_missing_area_id": int(pr[1] or 0),
            "recent_missing_location_id": int(pr[2] or 0),
            "random_hex_slugs": int(pr[3] or 0),
            "pincode_master_rows": pm_cnt,
            "cities_count": city_cnt,
            "areas_count": area_cnt,
        }
    except Exception as exc:
        return {"error": str(exc)[:180]}


@location_audit_bp.route("/overview", methods=["GET"])
def get_location_audit_overview():
    """Return Zero-NA Shield health, canonical All-India master totals, and listing readiness location funnel."""
    try:
        canon_row = db.session.execute(text("""
            SELECT
                COUNT(*) AS total_canonical_locations,
                COUNT(DISTINCT state_name) AS states_covered,
                COUNT(DISTINCT (state_name, city_name)) AS cities_covered,
                COUNT(*) FILTER (WHERE cha_area_id IS NOT NULL) AS cha_backed_areas,
                COUNT(*) FILTER (WHERE verified_pincode IS NOT NULL) AS with_verified_pincode
            FROM ref_cha.location_master_canonical;
        """)).fetchone()

        india_post_cnt = int(db.session.execute(text("SELECT COUNT(*), COUNT(DISTINCT pincode) FROM ref_cha.india_post_pincodes;")).fetchone()[1] or 0)
        india_post_offices = int(db.session.execute(text("SELECT COUNT(*) FROM ref_cha.india_post_pincodes;")).scalar() or 0)

        # Latest NA audit snapshot
        na_snap = db.session.execute(text("""
            SELECT snapshot_id, scanned_at, scope, total_na_hits, details_json
            FROM gold_mart.na_audit_snapshots
            ORDER BY snapshot_id DESC
            LIMIT 1;
        """)).fetchone()

        # Check live NA hits on gold_mart.listing_master (fast indexed/compact table)
        lm_row = db.session.execute(text("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE location_status = 'LOC_VERIFIED_COMPLETE') AS loc_verified,
                COUNT(*) FILTER (WHERE location_status = 'LOC_MISSING_AREA') AS loc_missing_area,
                COUNT(*) FILTER (WHERE location_status = 'LOC_CONFLICT_BLOCKED') AS loc_conflict_blocked,
                COUNT(*) FILTER (WHERE location_status = 'LOC_INCOMPLETE') AS loc_incomplete,
                COUNT(*) FILTER (WHERE pin_status = 'PIN_VERIFIED') AS pin_verified,
                COUNT(*) FILTER (WHERE pin_status = 'PIN_MISSING') AS pin_missing,
                COUNT(*) FILTER (WHERE pin_status = 'PIN_CONFLICT_BLOCKED') AS pin_conflict_blocked,
                COUNT(*) FILTER (
                    WHERE LOWER(TRIM(COALESCE(state,''))) IN ('na','n/a','null','none','unknown')
                       OR LOWER(TRIM(COALESCE(city,''))) IN ('na','n/a','null','none','unknown')
                       OR LOWER(TRIM(COALESCE(area,''))) IN ('na','n/a','null','none','unknown')
                ) AS listing_master_na_leaks
            FROM gold_mart.listing_master;
        """)).fetchone()

        issue_rows = db.session.execute(text("""
            SELECT resolution_status, mismatch_type, COUNT(*)::int, COALESCE(SUM(record_count), 0)::bigint
            FROM gold_mart.location_audit_issues
            GROUP BY 1, 2
            ORDER BY 3 DESC;
        """)).fetchall()

        cha_snapshot = _cha_metrics_snapshot()

        return jsonify({
            "status": "success",
            "data": {
                "canonical_master": {
                    "total_locations": int(canon_row[0] or 0),
                    "states_covered": int(canon_row[1] or 0),
                    "cities_covered": int(canon_row[2] or 0),
                    "cha_backed_areas": int(canon_row[3] or 0),
                    "with_verified_pincode": int(canon_row[4] or 0),
                    "india_post_unique_pincodes": india_post_cnt,
                    "india_post_offices": india_post_offices,
                },
                "na_shield": {
                    "last_scan_at": na_snap[1].isoformat() if na_snap and na_snap[1] else None,
                    "last_scan_scope": na_snap[2] if na_snap else None,
                    "source_tables_na_hits": int(na_snap[3] or 0) if na_snap else None,
                    "source_scan_details": na_snap[4] if na_snap else {},
                    "listing_master_na_leaks": int(lm_row[8] or 0) if lm_row else 0,
                },
                "listing_location_funnel": {
                    "total": int(lm_row[0] or 0) if lm_row else 0,
                    "loc_verified_complete": int(lm_row[1] or 0) if lm_row else 0,
                    "loc_missing_area_blocked": int(lm_row[2] or 0) if lm_row else 0,
                    "loc_conflict_blocked": int(lm_row[3] or 0) if lm_row else 0,
                    "loc_incomplete_blocked": int(lm_row[4] or 0) if lm_row else 0,
                    "pin_verified": int(lm_row[5] or 0) if lm_row else 0,
                    "pin_missing": int(lm_row[6] or 0) if lm_row else 0,
                    "pin_conflict_blocked": int(lm_row[7] or 0) if lm_row else 0,
                },
                "issue_breakdown": [
                    {
                        "resolution_status": r[0],
                        "mismatch_type": r[1],
                        "clusters": int(r[2]),
                        "record_count": int(r[3]),
                    }
                    for r in issue_rows
                ],
                "cha_live_health": cha_snapshot,
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to load location audit overview: {exc}"}), 500


@location_audit_bp.route("/issues", methods=["GET"])
def list_location_issues():
    """Return paginated mismatch / conflict / unverified location clusters from gold_mart.location_audit_issues."""
    page = _safe_int(request.args.get("page"), 1, 1, 100000)
    limit = _safe_int(request.args.get("limit"), 25, 1, 200)
    resolution_status = (request.args.get("status") or "all").strip().upper()
    mismatch_type = (request.args.get("mismatch_type") or "all").strip().upper()
    source_db = (request.args.get("source_db") or "all").strip()
    search = (request.args.get("search") or "").strip()

    where_clauses = ["1=1"]
    params = {"limit": limit, "offset": (page - 1) * limit}

    if resolution_status in VALID_RESOLUTION_STATUSES:
        where_clauses.append("resolution_status = :res_status")
        params["res_status"] = resolution_status
    if mismatch_type != "ALL":
        where_clauses.append("UPPER(mismatch_type) = :mtype")
        params["mtype"] = mismatch_type
    if source_db.lower() != "all":
        where_clauses.append("LOWER(source_db) = LOWER(:src_db)")
        params["src_db"] = source_db
    if search:
        where_clauses.append(
            "(COALESCE(raw_city, '') ILIKE :q OR COALESCE(raw_state, '') ILIKE :q "
            "OR COALESCE(raw_area, '') ILIKE :q OR COALESCE(suggested_city, '') ILIKE :q "
            "OR COALESCE(raw_pincode, '') ILIKE :q OR COALESCE(sample_listing_name, '') ILIKE :q)"
        )
        params["q"] = f"%{search}%"

    where_sql = " AND ".join(where_clauses)
    try:
        total = int(
            db.session.execute(
                text(f"SELECT COUNT(*) FROM gold_mart.location_audit_issues WHERE {where_sql};"),
                params,
            ).scalar()
            or 0
        )
        rows = db.session.execute(
            text(f"""
                SELECT
                    issue_id, external_source_row_id, source_db, source_table,
                    raw_area, raw_city, raw_state, raw_pincode, sample_listing_name,
                    record_count, mismatch_type, flagged_reason,
                    suggested_state, suggested_city, suggested_area, suggested_pincode,
                    suggested_cha_state_id, suggested_cha_city_id, suggested_cha_area_id,
                    verification_status, verification_reference, verification_notes,
                    pincode_review, reviewer_note, resolution_status, resolved_by, resolved_at
                FROM gold_mart.location_audit_issues
                WHERE {where_sql}
                ORDER BY
                    CASE resolution_status
                        WHEN 'PENDING_REVIEW' THEN 1
                        WHEN 'REQUIRES_ADDRESS_EVIDENCE' THEN 2
                        ELSE 3
                    END,
                    record_count DESC,
                    issue_id ASC
                LIMIT :limit OFFSET :offset;
            """),
            params,
        ).fetchall()

        items = [
            {
                "issue_id": r[0],
                "external_source_row_id": r[1],
                "source_db": r[2],
                "source_table": r[3],
                "raw_area": r[4],
                "raw_city": r[5],
                "raw_state": r[6],
                "raw_pincode": r[7],
                "sample_listing_name": r[8],
                "record_count": int(r[9] or 0),
                "mismatch_type": r[10],
                "flagged_reason": r[11],
                "suggested_state": r[12],
                "suggested_city": r[13],
                "suggested_area": r[14],
                "suggested_pincode": r[15],
                "suggested_cha_state_id": r[16],
                "suggested_cha_city_id": r[17],
                "suggested_cha_area_id": r[18],
                "verification_status": r[19],
                "verification_reference": r[20],
                "verification_notes": r[21],
                "pincode_review": r[22],
                "reviewer_note": r[23],
                "resolution_status": r[24],
                "resolved_by": r[25],
                "resolved_at": r[26].isoformat() if r[26] else None,
            }
            for r in rows
        ]
        return jsonify({
            "status": "success",
            "data": {
                "items": items,
                "pagination": {
                    "page": page,
                    "limit": limit,
                    "total": total,
                    "total_pages": max(1, math.ceil(total / limit)),
                },
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to fetch location issues: {exc}"}), 500


@location_audit_bp.route("/issues/<int:issue_id>/resolve", methods=["POST"])
def resolve_location_issue(issue_id: int):
    """Apply an operator-verified location fix or block/ignore decision to a flagged issue."""
    payload = request.get_json(silent=True) or {}
    action = (payload.get("action") or "APPROVED_FIX").strip().upper()
    if action not in VALID_RESOLUTION_STATUSES:
        return jsonify({"status": "error", "message": f"Invalid resolution_status: {action}"}), 400

    note = clean_location_token(payload.get("reviewer_note"), max_len=500)
    actor = clean_location_token(payload.get("resolved_by"), max_len=120) or "dashboard_operator"

    new_state_raw = clean_location_token(payload.get("state"), 120)
    new_city = clean_location_token(payload.get("city"), 200)
    new_area = clean_location_token(payload.get("area"), 255)
    new_pin = clean_pincode(payload.get("pincode"))

    st_info = normalize_state(new_state_raw) if new_state_raw else None
    canon_state = st_info[0] if st_info else new_state_raw
    cha_state_id = st_info[2] if st_info else None

    try:
        issue = db.session.execute(
            text("SELECT issue_id, source_db, source_table, raw_area, raw_city, raw_state FROM gold_mart.location_audit_issues WHERE issue_id = :id;"),
            {"id": issue_id},
        ).fetchone()
        if not issue:
            return jsonify({"status": "error", "message": "Location audit issue not found"}), 404

        if action == "APPROVED_FIX" and (not canon_state or not new_city or not new_area):
            return jsonify({
                "status": "error",
                "message": "Approved fixes must provide non-empty non-NA State, City, and Area.",
            }), 400

        # Resolve CHA city/area IDs if canonical match exists
        cha_city_id = None
        cha_area_id = None
        if cha_state_id and new_city:
            c_row = db.session.execute(
                text("SELECT cha_city_id FROM ref_cha.india_city_aliases WHERE cha_state_id = :st AND alias_city_key = LOWER(:c) LIMIT 1;"),
                {"st": cha_state_id, "c": new_city},
            ).fetchone()
            cha_city_id = c_row[0] if c_row else None
        if cha_city_id and new_area:
            a_row = db.session.execute(
                text("SELECT id FROM ref_cha.areas WHERE city_id = :cid AND LOWER(TRIM(area_name)) = LOWER(:a) LIMIT 1;"),
                {"cid": cha_city_id, "a": new_area},
            ).fetchone()
            cha_area_id = a_row[0] if a_row else None

        db.session.execute(
            text("""
                UPDATE gold_mart.location_audit_issues
                SET
                    suggested_state = COALESCE(:st, suggested_state),
                    suggested_city = COALESCE(:ct, suggested_city),
                    suggested_area = COALESCE(:ar, suggested_area),
                    suggested_pincode = COALESCE(:pin, suggested_pincode),
                    suggested_cha_state_id = COALESCE(:cst, suggested_cha_state_id),
                    suggested_cha_city_id = COALESCE(:cct, suggested_cha_city_id),
                    suggested_cha_area_id = COALESCE(:car, suggested_cha_area_id),
                    reviewer_note = COALESCE(:note, reviewer_note),
                    resolution_status = :act,
                    resolved_by = :actor,
                    resolved_at = NOW(),
                    updated_at = NOW()
                WHERE issue_id = :id;
            """),
            {
                "id": issue_id,
                "st": canon_state,
                "ct": new_city,
                "ar": new_area,
                "pin": new_pin,
                "cst": cha_state_id,
                "cct": cha_city_id,
                "car": cha_area_id,
                "note": note,
                "act": action,
                "actor": actor,
            },
        )

        # Also propagate approved fix into local gold_mart.listing_master rows matching the old tuple
        updated_master_rows = 0
        if action == "APPROVED_FIX" and issue[4]:
            res = db.session.execute(
                text("""
                    UPDATE gold_mart.listing_master
                    SET
                        state = :st,
                        city = :ct,
                        area = :ar,
                        pincode = COALESCE(:pin, pincode),
                        cha_state_id = COALESCE(:cst, cha_state_id),
                        cha_city_id = COALESCE(:cct, cha_city_id),
                        cha_area_id = COALESCE(:car, cha_area_id),
                        location_status = CASE WHEN :cst IS NOT NULL AND :cct IS NOT NULL AND :car IS NOT NULL
                                               THEN 'LOC_VERIFIED_COMPLETE' ELSE location_status END,
                        location_conflict_reason = NULL,
                        updated_at = NOW()
                    WHERE LOWER(TRIM(COALESCE(city, ''))) = LOWER(TRIM(:raw_city))
                      AND LOWER(TRIM(COALESCE(state, ''))) = LOWER(TRIM(COALESCE(:raw_state, '')))
                      AND (:raw_area IS NULL OR LOWER(TRIM(COALESCE(area, ''))) = LOWER(TRIM(:raw_area)));
                """),
                {
                    "st": canon_state,
                    "ct": new_city,
                    "ar": new_area,
                    "pin": new_pin,
                    "cst": cha_state_id,
                    "cct": cha_city_id,
                    "car": cha_area_id,
                    "raw_city": issue[4] or "",
                    "raw_state": issue[5] or "",
                    "raw_area": issue[3],
                },
            )
            updated_master_rows = res.rowcount or 0

        db.session.commit()
        return jsonify({
            "status": "success",
            "data": {
                "issue_id": issue_id,
                "resolution_status": action,
                "updated_listing_master_rows": updated_master_rows,
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to resolve location issue: {exc}"}), 500


@location_audit_bp.route("/pincode/<pincode>", methods=["GET"])
def lookup_india_post_pincode(pincode: str):
    """Look up official India Post office/taluk/district/state entries for any 6-digit PIN."""
    cleaned = clean_pincode(pincode)
    if not cleaned:
        return jsonify({"status": "error", "message": "Enter a valid 6-digit Indian PIN code."}), 400
    try:
        rows = db.session.execute(
            text("""
                SELECT pincode, office_name, area_clean, branch_type, delivery_status,
                       taluk, district, state_name, cha_state_id, cha_city_id, latitude, longitude
                FROM ref_cha.india_post_pincodes
                WHERE pincode = :pin
                ORDER BY office_name ASC;
            """),
            {"pin": cleaned},
        ).fetchall()
        return jsonify({
            "status": "success",
            "data": [
                {
                    "pincode": r[0],
                    "office_name": r[1],
                    "area_clean": r[2],
                    "branch_type": r[3],
                    "delivery_status": r[4],
                    "taluk": r[5],
                    "district": r[6],
                    "state_name": r[7],
                    "cha_state_id": r[8],
                    "cha_city_id": r[9],
                    "latitude": float(r[10]) if r[10] is not None else None,
                    "longitude": float(r[11]) if r[11] is not None else None,
                }
                for r in rows
            ],
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to lookup pincode: {exc}"}), 500


@location_audit_bp.route("/run-na-scan", methods=["POST"])
def trigger_live_na_scan():
    """Run a fast NA-placeholder check across gold_mart.listing_master and snapshot it."""
    try:
        tok_list = ", ".join(f"'{t}'" for t in sorted(PLACEHOLDER_TOKENS) if "'" not in t)
        row = db.session.execute(text(f"""
            SELECT
                COUNT(*) FILTER (WHERE business_name IS NOT NULL AND LOWER(TRIM(business_name)) IN ({tok_list})),
                COUNT(*) FILTER (WHERE cleaned_address IS NOT NULL AND LOWER(TRIM(cleaned_address)) IN ({tok_list})),
                COUNT(*) FILTER (WHERE state IS NOT NULL AND LOWER(TRIM(state)) IN ({tok_list})),
                COUNT(*) FILTER (WHERE city IS NOT NULL AND LOWER(TRIM(city)) IN ({tok_list})),
                COUNT(*) FILTER (WHERE area IS NOT NULL AND LOWER(TRIM(area)) IN ({tok_list})),
                COUNT(*) FILTER (WHERE pincode IS NOT NULL AND LOWER(TRIM(pincode)) IN ({tok_list} , '0', '000000'))
            FROM gold_mart.listing_master;
        """)).fetchone()
        details = {
            "listing_master": {
                "business_name": int(row[0] or 0),
                "cleaned_address": int(row[1] or 0),
                "state": int(row[2] or 0),
                "city": int(row[3] or 0),
                "area": int(row[4] or 0),
                "pincode": int(row[5] or 0),
            }
        }
        total = sum(details["listing_master"].values())
        db.session.commit()
        return jsonify({"status": "success", "data": {"total_na_hits": total, "details": details}})
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to run NA scan: {exc}"}), 500
