"""
Category Coverage Routes (Track K / GH #48)
===========================================
Provides category-wise product and listing count aggregations, unmapped totals,
and CityHangaround (CHA) crosswalk coverage under /api/category-coverage.

Endpoints:
  GET /api/category-coverage/products   Aggregated product counts per product category/subcategory
  GET /api/category-coverage/listings   Aggregated listing counts per business category/subcategory
"""

import math
import time
from flask import Blueprint, jsonify, request
from sqlalchemy import text
from extensions import db

category_coverage_bp = Blueprint("category_coverage_bp", __name__)

_CACHE_TTL_SECONDS = 60
_COVERAGE_CACHE = {}

VALID_SOURCES = {
    "product_master": "public.product_master",
    "identity": "public.product_identity_master",
}

PRODUCT_SORT_FIELDS = {
    "product_count": "product_count",
    "category_name": "LOWER(COALESCE(pcm.category_path, pcm.category_name, ''))",
    "marketplace_name": "LOWER(COALESCE(pcm.marketplace_name, ''))",
}

LISTING_SORT_FIELDS = {
    "listing_count": "listing_count",
    "category_name": "LOWER(COALESCE(NULLIF(TRIM(idata.category), ''), 'UNMAPPED'))",
}


def _safe_int(value, default, minimum=1, maximum=200):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(parsed, maximum))


def _cache_get(key):
    entry = _COVERAGE_CACHE.get(key)
    if entry and (time.time() - entry["ts"]) < _CACHE_TTL_SECONDS:
        return entry["data"]
    return None


def _cache_set(key, data):
    _COVERAGE_CACHE[key] = {"ts": time.time(), "data": data}


def _compute_product_summary(table_name: str, marketplace: str = ""):
    cache_key = ("prod_summary", table_name, marketplace.lower())
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params = {}
    mp_filter = ""
    pcm_mp_filter = ""
    if marketplace and marketplace.lower() != "all":
        mp_filter = "WHERE LOWER(pm.marketplace_name) = LOWER(:marketplace)"
        pcm_mp_filter = "WHERE LOWER(marketplace_name) = LOWER(:marketplace)"
        params["marketplace"] = marketplace

    summary_sql = text(f"""
        SELECT
            COUNT(*) AS total_products,
            COUNT(*) FILTER (WHERE pm.product_category_id IS NOT NULL AND pm.product_category_id > 0) AS mapped_products,
            COUNT(*) FILTER (WHERE pm.product_category_id IS NULL OR pm.product_category_id = 0) AS unmapped_products,
            COUNT(*) FILTER (WHERE pcc.cha_product_category_id IS NOT NULL) AS cha_mapped_products
        FROM {table_name} pm
        LEFT JOIN ref_cha.product_category_crosswalk pcc
          ON pm.product_category_id = pcc.pcm_id
        {mp_filter};
    """)
    row = db.session.execute(summary_sql, params).fetchone()
    total_products = int(row[0] or 0)
    mapped_products = int(row[1] or 0)
    unmapped_products = int(row[2] or 0)
    cha_mapped_products = int(row[3] or 0)

    cat_cnt_sql = text(f"SELECT COUNT(*) FROM public.product_category_master {pcm_mp_filter};")
    total_categories = int(db.session.execute(cat_cnt_sql, params).scalar() or 0)

    unmapped_sql = text(f"""
        SELECT
            COALESCE(NULLIF(TRIM(pm.marketplace_name), ''), 'Unknown') AS marketplace_name,
            COUNT(*) AS product_count
        FROM {table_name} pm
        {mp_filter}
        {"AND" if mp_filter else "WHERE"} (pm.product_category_id IS NULL OR pm.product_category_id = 0)
        GROUP BY 1
        ORDER BY 2 DESC;
    """)
    unmapped_rows = [
        {"marketplace_name": r[0], "product_count": int(r[1] or 0)}
        for r in db.session.execute(unmapped_sql, params).fetchall()
    ]

    result = {
        "summary": {
            "total_products": total_products,
            "mapped_products": mapped_products,
            "unmapped_products": unmapped_products,
            "cha_mapped_products": cha_mapped_products,
            "cha_unmapped_products": max(0, mapped_products - cha_mapped_products),
            "coverage_percent": round((mapped_products / total_products) * 100, 2) if total_products else 0.0,
            "cha_coverage_percent": round((cha_mapped_products / total_products) * 100, 2) if total_products else 0.0,
            "total_categories": total_categories,
        },
        "unmapped_by_marketplace": unmapped_rows,
    }
    _cache_set(cache_key, result)
    return result


@category_coverage_bp.route("/products", methods=["GET"], strict_slashes=False)
def get_product_category_coverage():
    """Return category-wise product counts, unmapped totals, and CHA crosswalk coverage."""
    source_key = (request.args.get("source") or "product_master").strip().lower()
    table_name = VALID_SOURCES.get(source_key, VALID_SOURCES["product_master"])

    marketplace = (request.args.get("marketplace") or "all").strip()
    status_filter = (request.args.get("status") or "all").strip().lower()
    level_filter = (request.args.get("level") or "all").strip().lower()
    search = (request.args.get("search") or "").strip()
    sort_by = (request.args.get("sort_by") or "product_count").strip().lower()
    sort_dir = "ASC" if (request.args.get("sort_dir") or "desc").strip().lower() == "asc" else "DESC"
    page = _safe_int(request.args.get("page"), default=1, minimum=1, maximum=100000)
    limit = _safe_int(request.args.get("limit"), default=50, minimum=1, maximum=200)
    refresh = (request.args.get("refresh") or "false").strip().lower() == "true"

    if refresh:
        _COVERAGE_CACHE.clear()

    try:
        summary_bundle = _compute_product_summary(table_name, marketplace)
        summary = summary_bundle["summary"]
        unmapped_by_marketplace = summary_bundle["unmapped_by_marketplace"]

        # When filtering specifically for products lacking product_category_id
        if status_filter == "unmapped":
            items = [
                {
                    "category_id": None,
                    "marketplace_name": u["marketplace_name"],
                    "category_name": "UNMAPPED",
                    "subcategory_name": "",
                    "child_category_name": "",
                    "category_level": None,
                    "category_path": "UNMAPPED (Missing product_category_id)",
                    "cha_product_category_id": None,
                    "cha_product_category_name": None,
                    "product_count": u["product_count"],
                    "status": "UNMAPPED",
                }
                for u in unmapped_by_marketplace
                if not search or search.lower() in u["marketplace_name"].lower() or search.lower() in "unmapped"
            ]
            total_items = len(items)
            start = (page - 1) * limit
            paged = items[start:start + limit]
            return jsonify({
                "status": "success",
                "data": {
                    "source": source_key if source_key in VALID_SOURCES else "product_master",
                    "summary": summary,
                    "unmapped_by_marketplace": unmapped_by_marketplace,
                    "items": paged,
                    "pagination": {
                        "page": page,
                        "limit": limit,
                        "total": total_items,
                        "total_pages": max(1, math.ceil(total_items / limit)),
                    },
                },
            })

        # Category-level breakdown
        where_clauses = ["1=1"]
        params = {"limit": limit, "offset": (page - 1) * limit}

        if marketplace and marketplace.lower() != "all":
            where_clauses.append("LOWER(pcm.marketplace_name) = LOWER(:marketplace)")
            params["marketplace"] = marketplace

        if level_filter in ("1", "2", "3"):
            where_clauses.append("pcm.category_level = :cat_level")
            params["cat_level"] = int(level_filter)

        if status_filter == "cha_mapped":
            where_clauses.append("pcc.cha_product_category_id IS NOT NULL")
        elif status_filter == "cha_unmapped":
            where_clauses.append("pcc.cha_product_category_id IS NULL")
        elif status_filter == "mapped":
            where_clauses.append("COALESCE(agg.cnt, 0) > 0")

        if search:
            where_clauses.append(
                "(pcm.category_path ILIKE :search OR pcm.category_name ILIKE :search "
                "OR COALESCE(pcc.cha_product_category_name, '') ILIKE :search)"
            )
            params["search"] = f"%{search}%"

        where_sql = " AND ".join(where_clauses)
        order_expr = PRODUCT_SORT_FIELDS.get(sort_by, PRODUCT_SORT_FIELDS["product_count"])

        mp_agg_where = ""
        if marketplace and marketplace.lower() != "all":
            mp_agg_where = "AND LOWER(marketplace_name) = LOWER(:marketplace)"

        count_sql = text(f"""
            WITH agg AS (
                SELECT product_category_id, COUNT(*) AS cnt
                FROM {table_name}
                WHERE product_category_id IS NOT NULL AND product_category_id > 0
                {mp_agg_where}
                GROUP BY product_category_id
            )
            SELECT COUNT(*)
            FROM public.product_category_master pcm
            LEFT JOIN agg ON agg.product_category_id = pcm.id
            LEFT JOIN ref_cha.product_category_crosswalk pcc ON pcc.pcm_id = pcm.id
            WHERE {where_sql};
        """)
        total_items = int(db.session.execute(count_sql, params).scalar() or 0)

        rows_sql = text(f"""
            WITH agg AS (
                SELECT product_category_id, COUNT(*) AS cnt
                FROM {table_name}
                WHERE product_category_id IS NOT NULL AND product_category_id > 0
                {mp_agg_where}
                GROUP BY product_category_id
            )
            SELECT
                pcm.id AS category_id,
                pcm.marketplace_name,
                pcm.category_name,
                COALESCE(pcm.subcategory_name, '') AS subcategory_name,
                COALESCE(pcm.child_category_name, '') AS child_category_name,
                pcm.category_level,
                pcm.category_path,
                pcc.cha_product_category_id,
                pcc.cha_product_category_name,
                COALESCE(agg.cnt, 0) AS product_count
            FROM public.product_category_master pcm
            LEFT JOIN agg ON agg.product_category_id = pcm.id
            LEFT JOIN ref_cha.product_category_crosswalk pcc ON pcc.pcm_id = pcm.id
            WHERE {where_sql}
            ORDER BY {order_expr} {sort_dir}, pcm.id ASC
            LIMIT :limit OFFSET :offset;
        """)
        rows = db.session.execute(rows_sql, params).fetchall()

        items = [
            {
                "category_id": r[0],
                "marketplace_name": r[1],
                "category_name": r[2],
                "subcategory_name": r[3],
                "child_category_name": r[4],
                "category_level": r[5],
                "category_path": r[6],
                "cha_product_category_id": r[7],
                "cha_product_category_name": r[8],
                "product_count": int(r[9] or 0),
                "status": "CHA_MAPPED" if r[7] is not None else "CHA_UNMAPPED",
            }
            for r in rows
        ]

        return jsonify({
            "status": "success",
            "data": {
                "source": source_key if source_key in VALID_SOURCES else "product_master",
                "summary": summary,
                "unmapped_by_marketplace": unmapped_by_marketplace,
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
        return jsonify({"status": "error", "message": f"Failed to load product category coverage: {exc}"}), 500


def _compute_listing_summary(source: str = "listing_master"):
    cache_key = ("listing_summary", source)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    if source == "listing_master":
        sql = text("""
            SELECT
                COUNT(*) AS total_listings,
                COUNT(*) FILTER (WHERE category_status <> 'MISSING_OR_NOISE') AS with_raw_category,
                COUNT(*) FILTER (WHERE category_status = 'MISSING_OR_NOISE') AS unmapped_listings,
                COUNT(*) FILTER (WHERE category_status = 'CHA_MAPPED') AS cha_mapped_listings,
                COUNT(DISTINCT COALESCE(NULLIF(TRIM(cleaned_category), ''), NULLIF(TRIM(raw_category), ''), 'MISSING_OR_NOISE')) AS total_categories,
                COUNT(*) FILTER (WHERE category_status = 'UNMAPPED_VALID_CAT') AS unmapped_valid_cat_listings
            FROM gold_mart.listing_master;
        """)
        row = db.session.execute(sql).fetchone()
        total_listings = int(row[0] or 0)
        with_raw_category = int(row[1] or 0)
        unmapped_listings = int(row[2] or 0)
        cha_mapped_listings = int(row[3] or 0)
        total_categories = int(row[4] or 0)
        unmapped_valid_cat = int(row[5] or 0)
    else:
        sql = text("""
            SELECT
                COUNT(*) AS total_listings,
                COUNT(*) FILTER (WHERE NULLIF(TRIM(COALESCE(idata.category, '')), '') IS NOT NULL) AS with_raw_category,
                COUNT(*) FILTER (WHERE NULLIF(TRIM(COALESCE(idata.category, '')), '') IS NULL) AS unmapped_listings,
                COUNT(*) FILTER (WHERE cc.cha_category_id IS NOT NULL) AS cha_mapped_listings,
                COUNT(DISTINCT COALESCE(NULLIF(TRIM(idata.category), ''), 'UNMAPPED')) AS total_categories
            FROM public.item_data idata
            LEFT JOIN ref_cha.category_crosswalk cc
              ON idata.category = cc.raw_category_string;
        """)
        row = db.session.execute(sql).fetchone()
        total_listings = int(row[0] or 0)
        with_raw_category = int(row[1] or 0)
        unmapped_listings = int(row[2] or 0)
        cha_mapped_listings = int(row[3] or 0)
        total_categories = int(row[4] or 0)
        unmapped_valid_cat = max(0, with_raw_category - cha_mapped_listings)

    summary = {
        "source": source,
        "total_listings": total_listings,
        "with_raw_category": with_raw_category,
        "unmapped_listings": unmapped_listings,
        "unmapped_valid_cat_listings": unmapped_valid_cat,
        "cha_mapped_listings": cha_mapped_listings,
        "cha_unmapped_listings": max(0, total_listings - cha_mapped_listings),
        "coverage_percent": round((with_raw_category / total_listings) * 100, 2) if total_listings else 0.0,
        "cha_coverage_percent": round((cha_mapped_listings / total_listings) * 100, 2) if total_listings else 0.0,
        "total_categories": total_categories,
    }
    _cache_set(cache_key, summary)
    return summary


@category_coverage_bp.route("/listings", methods=["GET"], strict_slashes=False)
def get_listing_category_coverage():
    """Return category-wise business listing counts, unmapped totals, and CHA crosswalk coverage."""
    source = (request.args.get("source") or "listing_master").strip().lower()
    if source not in ("listing_master", "item_data"):
        source = "listing_master"
    group_by = (request.args.get("group_by") or "category").strip().lower()
    status_filter = (request.args.get("status") or "all").strip().lower()
    search = (request.args.get("search") or "").strip()
    sort_by = (request.args.get("sort_by") or "listing_count").strip().lower()
    sort_dir = "ASC" if (request.args.get("sort_dir") or "desc").strip().lower() == "asc" else "DESC"
    page = _safe_int(request.args.get("page"), default=1, minimum=1, maximum=100000)
    limit = _safe_int(request.args.get("limit"), default=50, minimum=1, maximum=200)
    refresh = (request.args.get("refresh") or "false").strip().lower() == "true"

    if refresh:
        _COVERAGE_CACHE.clear()

    try:
        summary = _compute_listing_summary(source)

        where_clauses = ["1=1"]
        params = {"limit": limit, "offset": (page - 1) * limit}

        if source == "listing_master":
            if status_filter == "unmapped":
                where_clauses.append("lm.category_status = 'MISSING_OR_NOISE'")
            elif status_filter == "mapped":
                where_clauses.append("lm.category_status <> 'MISSING_OR_NOISE'")
            elif status_filter == "cha_mapped":
                where_clauses.append("lm.category_status = 'CHA_MAPPED'")
            elif status_filter == "cha_unmapped":
                where_clauses.append("lm.category_status <> 'CHA_MAPPED'")

            if search:
                where_clauses.append(
                    "(COALESCE(lm.raw_category, '') ILIKE :search "
                    "OR COALESCE(lm.cleaned_category, '') ILIKE :search "
                    "OR COALESCE(lm.cha_category_name, '') ILIKE :search)"
                )
                params["search"] = f"%{search}%"

            where_sql = " AND ".join(where_clauses)
            order_expr = (
                "listing_count"
                if sort_by == "listing_count"
                else "LOWER(COALESCE(NULLIF(TRIM(lm.cleaned_category), ''), NULLIF(TRIM(lm.raw_category), ''), 'MISSING_OR_NOISE'))"
            )

            count_sql = text(f"""
                SELECT COUNT(*) FROM (
                    SELECT
                        COALESCE(NULLIF(TRIM(lm.cleaned_category), ''), NULLIF(TRIM(lm.raw_category), ''), 'MISSING_OR_NOISE') AS cleaned_cat,
                        lm.cha_category_id,
                        lm.cha_category_name,
                        lm.category_status
                    FROM gold_mart.listing_master lm
                    WHERE {where_sql}
                    GROUP BY 1, 2, 3, 4
                ) sub;
            """)
            total_items = int(db.session.execute(count_sql, params).scalar() or 0)

            rows_sql = text(f"""
                SELECT
                    COALESCE(NULLIF(TRIM(lm.cleaned_category), ''), NULLIF(TRIM(lm.raw_category), ''), 'MISSING_OR_NOISE') AS cleaned_cat,
                    '' AS sub_category,
                    COALESCE(NULLIF(TRIM(lm.cleaned_category), ''), NULLIF(TRIM(lm.raw_category), ''), 'MISSING_OR_NOISE') AS cleaned_category_name,
                    lm.cha_category_id,
                    lm.cha_category_name,
                    lm.category_status,
                    COUNT(*) AS listing_count
                FROM gold_mart.listing_master lm
                WHERE {where_sql}
                GROUP BY 1, 2, 3, 4, 5, 6
                ORDER BY {order_expr} {sort_dir}, cleaned_cat ASC
                LIMIT :limit OFFSET :offset;
            """)
            rows = db.session.execute(rows_sql, params).fetchall()

            items = [
                {
                    "raw_category": r[0],
                    "sub_category": r[1],
                    "cleaned_category_name": r[2] if r[5] != "MISSING_OR_NOISE" else None,
                    "cha_category_id": r[3],
                    "cha_category_name": r[4],
                    "match_type": "CANONICAL_MASTER",
                    "confidence_score": 100 if r[5] == "CHA_MAPPED" else None,
                    "listing_count": int(r[6] or 0),
                    "status": r[5],
                }
                for r in rows
            ]
        else:
            if status_filter == "unmapped":
                where_clauses.append("NULLIF(TRIM(COALESCE(idata.category, '')), '') IS NULL")
            elif status_filter == "mapped":
                where_clauses.append("NULLIF(TRIM(COALESCE(idata.category, '')), '') IS NOT NULL")
            elif status_filter == "cha_mapped":
                where_clauses.append("cc.cha_category_id IS NOT NULL")
            elif status_filter == "cha_unmapped":
                where_clauses.append("cc.cha_category_id IS NULL")

            if search:
                where_clauses.append(
                    "(COALESCE(idata.category, '') ILIKE :search "
                    "OR COALESCE(idata.sub_category, '') ILIKE :search "
                    "OR COALESCE(cc.cleaned_category_name, '') ILIKE :search "
                    "OR COALESCE(cc.cha_category_name, '') ILIKE :search)"
                )
                params["search"] = f"%{search}%"

            where_sql = " AND ".join(where_clauses)
            sub_select = (
                "COALESCE(NULLIF(TRIM(idata.sub_category), ''), '')"
                if group_by == "subcategory"
                else "''"
            )
            group_cols = "1, 2, 3, 4, 5, 6, 7"
            order_expr = LISTING_SORT_FIELDS.get(sort_by, LISTING_SORT_FIELDS["listing_count"])

            count_sql = text(f"""
                SELECT COUNT(*) FROM (
                    SELECT
                        COALESCE(NULLIF(TRIM(idata.category), ''), 'UNMAPPED') AS raw_category,
                        {sub_select} AS sub_category,
                        cc.cleaned_category_name,
                        cc.cha_category_id,
                        cc.cha_category_name,
                        cc.match_type,
                        cc.confidence_score
                    FROM public.item_data idata
                    LEFT JOIN ref_cha.category_crosswalk cc
                      ON idata.category = cc.raw_category_string
                    WHERE {where_sql}
                    GROUP BY {group_cols}
                ) sub;
            """)
            total_items = int(db.session.execute(count_sql, params).scalar() or 0)

            rows_sql = text(f"""
                SELECT
                    COALESCE(NULLIF(TRIM(idata.category), ''), 'UNMAPPED') AS raw_category,
                    {sub_select} AS sub_category,
                    cc.cleaned_category_name,
                    cc.cha_category_id,
                    cc.cha_category_name,
                    cc.match_type,
                    cc.confidence_score,
                    COUNT(*) AS listing_count
                FROM public.item_data idata
                LEFT JOIN ref_cha.category_crosswalk cc
                  ON idata.category = cc.raw_category_string
                WHERE {where_sql}
                GROUP BY {group_cols}
                ORDER BY {order_expr} {sort_dir}, raw_category ASC
                LIMIT :limit OFFSET :offset;
            """)
            rows = db.session.execute(rows_sql, params).fetchall()

            items = []
            for r in rows:
                raw_cat = r[0]
                cha_id = r[3]
                if raw_cat == "UNMAPPED":
                    row_status = "UNMAPPED"
                elif cha_id is not None:
                    row_status = "CHA_MAPPED"
                else:
                    row_status = "CHA_UNMAPPED"

                items.append({
                    "raw_category": raw_cat,
                    "sub_category": r[1],
                    "cleaned_category_name": r[2] or (raw_cat if raw_cat != "UNMAPPED" else None),
                    "cha_category_id": cha_id,
                    "cha_category_name": r[4],
                    "match_type": r[5],
                    "confidence_score": r[6],
                    "listing_count": int(r[7] or 0),
                    "status": row_status,
                })

        return jsonify({
            "status": "success",
            "data": {
                "source": source,
                "group_by": "subcategory" if group_by == "subcategory" else "category",
                "summary": summary,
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
        return jsonify({"status": "error", "message": f"Failed to load listing category coverage: {exc}"}), 500
