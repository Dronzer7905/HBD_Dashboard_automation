"""
Local Data Readiness Matrix Routes (testpostgrey ONLY)
======================================================
Exposes unified preparation, contact segmentation (Master Clean vs Missing Contacts),
category crosswalk coverage, and product quality/category matrices on /api/readiness-matrix.
"""

import csv
import io
import math
from flask import Blueprint, Response, jsonify, request
from sqlalchemy import text
from extensions import db

readiness_matrix_bp = Blueprint("readiness_matrix_bp", __name__)

VALID_POOLS = {"all", "clean", "missing_contacts"}
VALID_CONTACT_SEGMENTS = {
    "CLEAN_FULL_CONTACT",
    "PHONE_ONLY_MISSING_ADDR",
    "ADDR_ONLY_MISSING_PHONE",
    "MISSING_BOTH",
}
VALID_CATEGORY_STATUSES = {"CHA_MAPPED", "UNMAPPED_VALID_CAT", "MISSING_OR_NOISE"}
VALID_LISTING_READINESS = {
    "SYNC_READY_FULL",
    "ENRICH_CONTACTS_NEEDED",
    "ENRICH_LOCATION_NEEDED",
    "MAP_CATEGORY_NEEDED",
    "NEEDS_BOTH",
    "NOISE_SKIP",
}
VALID_PRODUCT_QUALITY = {
    "CLEAN_COMPLETE",
    "MISSING_IMAGE_ONLY",
    "MISSING_OR_ZERO_PRICE",
    "MISSING_MULTIPLE",
}
VALID_PRODUCT_CAT_STATUS = {"CHA_MAPPED", "PCM_ONLY", "UNMAPPED"}
VALID_PRODUCT_READINESS = {
    "SYNC_READY_FULL",
    "READY_NO_IMAGE",
    "MAP_CATEGORY_NEEDED",
    "FIX_PRICE_OR_DATA",
}


def _safe_int(value, default, minimum=1, maximum=200):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(parsed, maximum))


@readiness_matrix_bp.route("/overview", methods=["GET"])
def get_readiness_overview():
    """Return latest snapshot of unified Listing Master & Product Master readiness matrices."""
    try:
        row = db.session.execute(text("""
            SELECT snapshot_id, generated_at, local_only, payload
            FROM gold_mart.readiness_matrix_snapshot
            ORDER BY snapshot_id DESC
            LIMIT 1;
        """)).fetchone()
        if not row:
            return jsonify({
                "status": "error",
                "message": "Readiness matrix snapshot not generated yet. Run prepare_local_readiness.py.",
            }), 404

        payload = dict(row[3]) if isinstance(row[3], dict) else row[3]
        return jsonify({
            "status": "success",
            "data": {
                "snapshot_id": row[0],
                "generated_at": row[1].isoformat() if row[1] else None,
                "local_only": bool(row[2]),
                **payload,
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to load readiness matrix overview: {exc}"}), 500


def _build_listing_filters():
    pool = (request.args.get("pool") or "all").strip().lower()
    contact_segment = (request.args.get("contact_segment") or "").strip().upper()
    category_status = (request.args.get("category_status") or "").strip().upper()
    readiness_status = (request.args.get("readiness_status") or "").strip().upper()
    source_pool = (request.args.get("source_pool") or "").strip().lower()
    location_status = (request.args.get("location_status") or "").strip().upper()
    pin_status = (request.args.get("pin_status") or "").strip().upper()
    city = (request.args.get("city") or "").strip()
    search = (request.args.get("search") or "").strip()

    where_clauses = ["1=1"]
    params = {}

    if pool == "clean":
        where_clauses.append("contact_segment = 'CLEAN_FULL_CONTACT'")
    elif pool == "missing_contacts":
        where_clauses.append("contact_segment <> 'CLEAN_FULL_CONTACT'")

    if contact_segment in VALID_CONTACT_SEGMENTS:
        where_clauses.append("contact_segment = :contact_segment")
        params["contact_segment"] = contact_segment

    if category_status in VALID_CATEGORY_STATUSES:
        where_clauses.append("category_status = :category_status")
        params["category_status"] = category_status

    if readiness_status in VALID_LISTING_READINESS:
        where_clauses.append("readiness_status = :readiness_status")
        params["readiness_status"] = readiness_status

    if location_status in {"LOC_VERIFIED_COMPLETE", "LOC_MISSING_AREA", "LOC_CONFLICT_BLOCKED", "LOC_INCOMPLETE"}:
        where_clauses.append("location_status = :location_status")
        params["location_status"] = location_status

    if pin_status in {"PIN_VERIFIED", "PIN_UNVERIFIED", "PIN_MISSING", "PIN_CONFLICT_BLOCKED"}:
        where_clauses.append("pin_status = :pin_status")
        params["pin_status"] = pin_status

    if source_pool in {"master_table", "item_data", "both"}:
        where_clauses.append("source_pools = :source_pool")
        params["source_pool"] = source_pool

    if city:
        where_clauses.append("LOWER(COALESCE(city, '')) = LOWER(:city)")
        params["city"] = city

    if search:
        where_clauses.append(
            "(business_name ILIKE :search OR COALESCE(cleaned_category, '') ILIKE :search "
            "OR COALESCE(cha_category_name, '') ILIKE :search OR COALESCE(cleaned_phone, '') ILIKE :search)"
        )
        params["search"] = f"%{search}%"

    return " AND ".join(where_clauses), params, pool


@readiness_matrix_bp.route("/listings", methods=["GET"])
def get_listing_master_rows():
    """Paginated drill-down into canonical gold_mart.listing_master (clean or missing contacts)."""
    try:
        page = _safe_int(request.args.get("page"), 1, 1, 100000)
        limit = _safe_int(request.args.get("limit"), 25, 1, 200)
        offset = (page - 1) * limit
        where_sql, params, pool = _build_listing_filters()
        params.update({"limit": limit, "offset": offset})

        total_items = int(
            db.session.execute(
                text(f"SELECT COUNT(*) FROM gold_mart.listing_master WHERE {where_sql};"),
                params,
            ).scalar() or 0
        )

        rows = db.session.execute(
            text(f"""
                SELECT
                    master_listing_id, business_name, cleaned_phone, secondary_phone,
                    email, cleaned_address, pincode, city, state, cha_city_id,
                    has_valid_geo, cleaned_category, cha_category_id, cha_category_name,
                    business_domain, is_retail, source_pools, merged_row_count,
                    contact_segment, category_status, readiness_status
                FROM gold_mart.listing_master
                WHERE {where_sql}
                ORDER BY master_listing_id ASC
                LIMIT :limit OFFSET :offset;
            """),
            params,
        ).fetchall()

        items = [
            {
                "master_listing_id": r[0],
                "business_name": r[1],
                "cleaned_phone": r[2],
                "secondary_phone": r[3],
                "email": r[4],
                "cleaned_address": r[5],
                "pincode": r[6],
                "city": r[7],
                "state": r[8],
                "cha_city_id": r[9],
                "has_valid_geo": bool(r[10]),
                "cleaned_category": r[11],
                "cha_category_id": r[12],
                "cha_category_name": r[13],
                "business_domain": r[14],
                "is_retail": bool(r[15]),
                "source_pools": r[16],
                "merged_row_count": int(r[17] or 1),
                "contact_segment": r[18],
                "category_status": r[19],
                "readiness_status": r[20],
            }
            for r in rows
        ]

        return jsonify({
            "status": "success",
            "data": {
                "pool": pool if pool in VALID_POOLS else "all",
                "items": items,
                "pagination": {
                    "page": page,
                    "limit": limit,
                    "total": total_items,
                    "total_pages": max(1, math.ceil(total_items / limit)),
                },
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to load listing readiness rows: {exc}"}), 500


@readiness_matrix_bp.route("/listings/export", methods=["GET"])
def export_listing_master_csv():
    """Export filtered Master Clean or Missing Contacts slice as CSV (capped safely at 50,000 rows)."""
    try:
        export_limit = _safe_int(request.args.get("limit"), 10000, 1, 50000)
        where_sql, params, pool = _build_listing_filters()
        params["limit"] = export_limit

        rows = db.session.execute(
            text(f"""
                SELECT
                    master_listing_id, business_name, cleaned_phone, cleaned_address,
                    city, state, pincode, cleaned_category, cha_category_id,
                    cha_category_name, source_pools, merged_row_count,
                    contact_segment, category_status, readiness_status
                FROM gold_mart.listing_master
                WHERE {where_sql}
                ORDER BY master_listing_id ASC
                LIMIT :limit;
            """),
            params,
        ).fetchall()

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "master_listing_id", "business_name", "cleaned_phone", "cleaned_address",
            "city", "state", "pincode", "cleaned_category", "cha_category_id",
            "cha_category_name", "source_pools", "merged_row_count",
            "contact_segment", "category_status", "readiness_status",
        ])
        writer.writerows(rows)

        filename = f"hbd_listing_master_{pool}.csv"
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to export listing CSV: {exc}"}), 500


@readiness_matrix_bp.route("/products", methods=["GET"])
def get_product_prep_rows():
    """Paginated drill-down into gold_mart.product_master_prep."""
    try:
        page = _safe_int(request.args.get("page"), 1, 1, 100000)
        limit = _safe_int(request.args.get("limit"), 25, 1, 200)
        offset = (page - 1) * limit
        marketplace = (request.args.get("marketplace") or "").strip()
        quality_segment = (request.args.get("quality_segment") or "").strip().upper()
        category_status = (request.args.get("category_status") or "").strip().upper()
        readiness_status = (request.args.get("readiness_status") or "").strip().upper()
        affiliate_status = (request.args.get("affiliate_status") or "").strip().upper()
        search = (request.args.get("search") or "").strip()

        where_clauses = ["1=1"]
        params = {"limit": limit, "offset": offset}

        if marketplace and marketplace.lower() != "all":
            where_clauses.append("LOWER(marketplace_name) = LOWER(:marketplace)")
            params["marketplace"] = marketplace

        if quality_segment in VALID_PRODUCT_QUALITY:
            where_clauses.append("quality_segment = :quality_segment")
            params["quality_segment"] = quality_segment

        if category_status in VALID_PRODUCT_CAT_STATUS:
            where_clauses.append("category_status = :category_status")
            params["category_status"] = category_status

        if readiness_status in VALID_PRODUCT_READINESS:
            where_clauses.append("readiness_status = :readiness_status")
            params["readiness_status"] = readiness_status

        if affiliate_status in {"CONVERTED", "PENDING", "FAILED"}:
            where_clauses.append("affiliate_status = :affiliate_status")
            params["affiliate_status"] = affiliate_status

        if search:
            where_clauses.append(
                "(product_name ILIKE :search OR COALESCE(asin, '') ILIKE :search "
                "OR COALESCE(pcm_category_path, '') ILIKE :search OR COALESCE(cha_product_category_name, '') ILIKE :search)"
            )
            params["search"] = f"%{search}%"

        where_sql = " AND ".join(where_clauses)
        total_items = int(
            db.session.execute(
                text(f"SELECT COUNT(*) FROM gold_mart.product_master_prep WHERE {where_sql};"),
                params,
            ).scalar() or 0
        )

        rows = db.session.execute(
            text(f"""
                SELECT
                    product_id, marketplace_name, asin, product_name, brand, price,
                    img_url, product_category_id, pcm_category_path,
                    cha_product_category_id, cha_product_category_name,
                    affiliate_status, quality_segment, category_status, readiness_status
                FROM gold_mart.product_master_prep
                WHERE {where_sql}
                ORDER BY product_id ASC
                LIMIT :limit OFFSET :offset;
            """),
            params,
        ).fetchall()

        items = [
            {
                "product_id": r[0],
                "marketplace_name": r[1],
                "asin": r[2],
                "product_name": r[3],
                "brand": r[4],
                "price": float(r[5]) if r[5] is not None else None,
                "img_url": r[6],
                "product_category_id": r[7],
                "pcm_category_path": r[8],
                "cha_product_category_id": r[9],
                "cha_product_category_name": r[10],
                "affiliate_status": r[11],
                "quality_segment": r[12],
                "category_status": r[13],
                "readiness_status": r[14],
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
                    "total": total_items,
                    "total_pages": max(1, math.ceil(total_items / limit)),
                },
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to load product readiness rows: {exc}"}), 500


@readiness_matrix_bp.route("/unmapped-categories", methods=["GET"])
def get_remaining_unmapped_categories():
    """Return top remaining unmapped listing & product categories by item count."""
    try:
        limit = _safe_int(request.args.get("limit"), 25, 1, 100)
        listing_rows = db.session.execute(
            text("""
                SELECT raw_category_string, cleaned_category_name, match_type, item_count
                FROM ref_cha.category_crosswalk
                WHERE cha_category_id IS NULL
                ORDER BY item_count DESC NULLS LAST
                LIMIT :limit;
            """),
            {"limit": limit},
        ).fetchall()

        product_rows = db.session.execute(
            text("""
                SELECT pcc.pcm_id, pcc.marketplace_name, pcc.pcm_category_path,
                       COUNT(pmp.product_id)::bigint AS product_count
                FROM ref_cha.product_category_crosswalk pcc
                LEFT JOIN gold_mart.product_master_prep pmp ON pmp.product_category_id = pcc.pcm_id
                WHERE pcc.cha_product_category_id IS NULL
                GROUP BY pcc.pcm_id, pcc.marketplace_name, pcc.pcm_category_path
                ORDER BY product_count DESC
                LIMIT :limit;
            """),
            {"limit": limit},
        ).fetchall()

        return jsonify({
            "status": "success",
            "data": {
                "unmapped_listing_categories": [
                    {
                        "raw_category": r[0],
                        "cleaned_category": r[1],
                        "match_type": r[2],
                        "item_count": int(r[3] or 0),
                    }
                    for r in listing_rows
                ],
                "unmapped_product_categories": [
                    {
                        "pcm_id": r[0],
                        "marketplace_name": r[1],
                        "category_path": r[2],
                        "product_count": int(r[3] or 0),
                    }
                    for r in product_rows
                ],
            },
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Failed to load unmapped categories: {exc}"}), 500
