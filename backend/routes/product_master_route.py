import json
import logging
import os

import psycopg2

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy import text

from extensions import db
from services.product_master_service import (
    accept_offer,
    backfill_legacy_rows,
)
from services.product_catalogue_sync_service import (
    capture_cha_catalogue_changes,
    sync_product_master_to_catalogue,
)

product_master_bp = Blueprint("product_master_bp", __name__)
logger = logging.getLogger(__name__)


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _float(value):
    return float(value) if value is not None else None


def _json_value(value, default):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value if value is not None else default


def _offer_payload(row):
    if row is None:
        return None
    return {
        "offer_id": int(row["offer_id"]),
        "platform": row.get("platform_name") or row.get("platform") or "",
        "source_id": row.get("source_id") or "",
        "source_product_id": row.get("source_product_id") or "",
        "title": row.get("title") or "",
        "brand": row.get("offer_brand", row.get("brand")) or "",
        "model": row.get("offer_model", row.get("model")) or "",
        "size": row.get("offer_size", row.get("size")) or "",
        "pack_count": row.get("offer_pack_count", row.get("pack_count")) or "",
        "color": row.get("offer_color", row.get("color")) or "",
        "barcode": row.get("offer_barcode", row.get("barcode")) or "",
        "source_url": row.get("source_url") or "",
        "image_url": row.get("image_url") or "",
        "price": _float(row.get("price")),
        "list_price": _float(row.get("list_price")),
        "availability": row.get("availability") or "",
        "last_seen_at": _iso(row.get("last_seen_at")),
    }


def _variant_row(row):
    return {
        "master_id": int(row["master_id"]),
        "product_name": row.get("product_name") or "",
        "brand": row.get("master_brand", row.get("brand")) or "",
        "model": row.get("master_model", row.get("model")) or "",
        "size": row.get("master_size", row.get("size")) or "",
        "pack_count": row.get("master_pack_count", row.get("pack_count")) or "",
        "color": row.get("master_color", row.get("color")) or "",
        "barcode": row.get("master_barcode", row.get("barcode")) or "",
        "product_category_id": row.get("product_category_id"),
        "category_path": row.get("category_path") or "",
        "cha_product_category_id": row.get("cha_product_category_id"),
        "cha_alignment_status": row.get("cha_alignment_status") or "unmapped",
        "offer_count": int(row.get("offer_count") or 0),
        "representative_offer": _offer_payload(row)
        if row.get("offer_id") is not None
        else None,
        "representative_reason": row.get("representative_reason") or "",
    }


def _has_cha_alignment_table():
    if db.engine.dialect.name == "postgresql":
        return bool(
            db.session.execute(
                text("SELECT to_regclass('public.hbd_cha_category_alignment') IS NOT NULL")
            ).scalar()
        )
    return bool(
        db.session.execute(
            text(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hbd_cha_category_alignment'"
            )
        ).scalar()
    )


@product_master_bp.route("/variants", methods=["GET"], strict_slashes=False)
def fetch_product_variants():
    """Return one row per canonical product variant with its representative offer."""
    try:
        page = max(request.args.get("page", 1, type=int), 1)
        limit = max(1, min(request.args.get("limit", 20, type=int), 100))
        search = (request.args.get("search") or request.args.get("name") or "").strip()
        category_id = request.args.get(
            "product_category_id", type=int
        ) or request.args.get("category_id", type=int)
        platform = (request.args.get("platform") or "").strip().lower()
        multi_offer = request.args.get("multi_offer", "").strip().lower() in {"1", "true", "yes"}

        clauses = []
        params = {
            "limit": limit,
            "offset": (page - 1) * limit,
        }
        if multi_offer:
            clauses.append(
                "(SELECT COUNT(*) FROM product_master_offer mo WHERE mo.master_id = m.master_id) > 1"
            )
        if search:
            clauses.append(
                "(LOWER(m.product_name) LIKE LOWER(:search) "
                "OR LOWER(COALESCE(m.brand, '')) LIKE LOWER(:search) "
                "OR LOWER(COALESCE(m.model, '')) LIKE LOWER(:search) "
                "OR LOWER(COALESCE(m.size, '')) LIKE LOWER(:search))"
            )
            params["search"] = f"%{search}%"
        if category_id is not None:
            clauses.append("m.product_category_id = :category_id")
            params["category_id"] = category_id
        if platform:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM product_master_offer filter_offer
                    WHERE filter_offer.master_id = m.master_id
                      AND LOWER(filter_offer.platform) = :platform
                )
                """
            )
            params["platform"] = platform
        where_clause = " WHERE " + " AND ".join(clauses) if clauses else ""

        if not clauses and db.engine.dialect.name == "postgresql":
            total = db.session.execute(
                text(
                    "SELECT GREATEST(COALESCE(reltuples::bigint, 0), 0) "
                    "FROM pg_class WHERE oid = 'public.product_identity_master'::regclass"
                )
            ).scalar()
            if not total:
                total = db.session.execute(
                    text("SELECT COUNT(*) FROM product_identity_master")
                ).scalar() or 0
        else:
            total = db.session.execute(
                text(
                    "SELECT COUNT(*) FROM product_identity_master m"
                    + where_clause
                ),
                params,
            ).scalar() or 0

        has_cha = _has_cha_alignment_table()
        cha_select = (
            ", a.cha_product_category_id, a.alignment_status AS cha_alignment_status"
            if has_cha
            else ", NULL AS cha_product_category_id, NULL AS cha_alignment_status"
        )
        cha_join = (
            "LEFT JOIN hbd_cha_category_alignment a ON a.hbd_product_category_id = m.product_category_id"
            if has_cha
            else ""
        )

        rows = db.session.execute(
            text(
                f"""
                SELECT m.master_id, m.product_name, m.brand AS master_brand,
                       m.model AS master_model, m.size AS master_size,
                       m.pack_count AS master_pack_count,
                       m.color AS master_color, m.barcode AS master_barcode,
                       m.product_category_id,
                       c.category_path AS category_path, m.representative_offer_id,
                       o.offer_id, o.platform, o.platform_name, o.source_id,
                       o.source_product_id, o.title, o.brand AS offer_brand,
                       o.model AS offer_model, o.size AS offer_size,
                       o.pack_count AS offer_pack_count, o.color AS offer_color,
                       o.barcode AS offer_barcode, o.source_url, o.image_url,
                       o.price, o.list_price, o.availability, o.last_seen_at,
                       (SELECT COUNT(*) FROM product_master_offer all_offers
                        WHERE all_offers.master_id = m.master_id) AS offer_count,
                       COALESCE(m.representative_reason, '') AS representative_reason
                       {cha_select}
                FROM product_identity_master m
                LEFT JOIN product_category_master c ON c.id = m.product_category_id
                LEFT JOIN product_master_offer o
                       ON o.offer_id = m.representative_offer_id
                {cha_join}
                """
                + where_clause
                + """
                ORDER BY m.master_id DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        ).mappings().all()
        data = [_variant_row(dict(row)) for row in rows]
        return jsonify(
            {
                "total_count": int(total),
                "current_page": page,
                "page_size": limit,
                "total_pages": max(1, (int(total) + limit - 1) // limit),
                "data": data,
            }
        ), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load canonical product variants.")
        return jsonify({"error": "Could not load Product Master variants."}), 500


@product_master_bp.route(
    "/variants/<int:master_id>", methods=["GET"], strict_slashes=False
)
def fetch_product_variant_detail(master_id):
    try:
        has_cha = _has_cha_alignment_table()
        cha_select = (
            ", a.cha_product_category_id, a.alignment_status AS cha_alignment_status"
            if has_cha
            else ", NULL AS cha_product_category_id, NULL AS cha_alignment_status"
        )
        cha_join = (
            "LEFT JOIN hbd_cha_category_alignment a ON a.hbd_product_category_id = m.product_category_id"
            if has_cha
            else ""
        )
        master = db.session.execute(
            text(
                f"""
                SELECT m.master_id, m.product_name, m.brand AS master_brand,
                       m.model AS master_model, m.size AS master_size,
                       m.pack_count AS master_pack_count,
                       m.color AS master_color, m.barcode AS master_barcode,
                       m.product_category_id,
                       c.category_path AS category_path, m.representative_offer_id,
                       COALESCE(m.representative_reason, '') AS representative_reason
                       {cha_select}
                FROM product_identity_master m
                LEFT JOIN product_category_master c ON c.id = m.product_category_id
                {cha_join}
                WHERE m.master_id = :master_id
                """
            ),
            {"master_id": master_id},
        ).mappings().first()
        if not master:
            return jsonify({"error": "Product master not found."}), 404
        offers = db.session.execute(
            text(
                """
                SELECT offer_id, platform, platform_name, source_id,
                       source_product_id, title, brand, model, size, pack_count,
                       color, barcode, source_url, image_url, price, list_price,
                       availability, last_seen_at
                FROM product_master_offer
                WHERE master_id = :master_id
                ORDER BY platform, source_id
                """
            ),
            {"master_id": master_id},
        ).mappings().all()
        result = _variant_row(dict(master))
        result["offers"] = [_offer_payload(dict(offer)) for offer in offers]
        return jsonify({"data": result}), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load product master detail.")
        return jsonify({"error": "Could not load Product Master details."}), 500


@product_master_bp.route("/marketplaces", methods=["GET"], strict_slashes=False)
def fetch_product_master_marketplaces():
    try:
        rows = db.session.execute(
            text(
                """
                SELECT platform, MAX(platform_name) AS platform_name
                FROM product_master_offer
                GROUP BY platform
                ORDER BY platform
                """
            )
        ).mappings().all()
        return jsonify(
            {
                "data": [
                    {
                        "key": row["platform"],
                        "name": row["platform_name"] or row["platform"],
                    }
                    for row in rows
                ]
            }
        ), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load Product Master marketplaces.")
        return jsonify({"error": "Could not load marketplaces."}), 500


@product_master_bp.route("/categories", methods=["GET"], strict_slashes=False)
def fetch_product_master_categories():
    try:
        rows = db.session.execute(
            text(
                """
                SELECT id, marketplace_name, category_name, category_path
                FROM product_category_master
                ORDER BY marketplace_name, category_path, id
                """
            )
        ).mappings().all()
        return jsonify(
            {
                "data": [
                    {
                        "id": int(row["id"]),
                        "marketplace_name": row["marketplace_name"],
                        "name": row["category_name"],
                        "category_path": row["category_path"],
                        "path": row["category_path"],
                    }
                    for row in rows
                ]
            }
        ), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load HBD product categories.")
        return jsonify({"error": "Could not load HBD product categories."}), 500


@product_master_bp.route("/reviews", methods=["GET"], strict_slashes=False)
def fetch_product_match_reviews():
    status = (request.args.get("status") or "PENDING").upper()
    if status not in {"PENDING", "ACCEPTED", "LINKED", "DISMISSED"}:
        return jsonify({"error": "Unsupported review status."}), 400
    try:
        rows = db.session.execute(
            text(
                """
                SELECT review_id, platform, source_id, source_row_id,
                       proposed_master_id, reason, source_payload, candidates,
                       status, created_at
                FROM (
                    SELECT review_id, platform, source_id, source_row_id,
                           proposed_master_id, reason, source_payload, candidates,
                           status, created_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY COALESCE(source_row_id, review_id)
                               ORDER BY review_id DESC
                           ) AS source_rank
                    FROM product_match_review
                    WHERE status = :status
                ) pending_reviews
                WHERE source_rank = 1
                ORDER BY review_id DESC
                """
            ),
            {"status": status},
        ).mappings().all()
        data = []
        for row in rows:
            item = dict(row)
            item["source_payload"] = _json_value(item["source_payload"], {})
            item["candidates"] = _json_value(item["candidates"], [])
            item["created_at"] = _iso(item["created_at"])
            data.append(item)
        return jsonify({"data": data}), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load Product Master review queue.")
        return jsonify({"error": "Could not load the review queue."}), 500


@product_master_bp.route("/offers/accept", methods=["POST"], strict_slashes=False)
@jwt_required()
def accept_product_offer():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Provide an offer as a JSON object."}), 400
    try:
        result = accept_offer(payload, master_id=payload.get("master_id"))
        status = 202 if result.get("action") == "review" else 200
        return jsonify(result), status
    except LookupError as error:
        db.session.rollback()
        return jsonify({"error": str(error)}), 404
    except ValueError as error:
        db.session.rollback()
        return jsonify({"error": str(error)}), 400
    except Exception:
        db.session.rollback()
        logger.exception("Could not reconcile Product Master offer.")
        return jsonify({"error": "Could not reconcile the marketplace offer."}), 500


@product_master_bp.route(
    "/reviews/<int:review_id>/accept", methods=["POST"], strict_slashes=False
)
@jwt_required()
def accept_product_review(review_id):
    data = request.get_json(silent=True) or {}
    try:
        review = db.session.execute(
            text(
                """
                SELECT platform, source_id, source_row_id, source_payload, status
                FROM product_match_review
                WHERE review_id = :review_id
                """
            ),
            {"review_id": review_id},
        ).mappings().first()
        if not review or review["status"] != "PENDING":
            return jsonify({"error": "Pending product review was not found."}), 404
        record = _json_value(review["source_payload"], {})
        record["platform"] = review["platform"]
        record["source_id"] = review["source_id"]

        reviewer_variant = data.get("variant")
        if reviewer_variant is not None:
            if not isinstance(reviewer_variant, dict):
                return jsonify({"error": "variant must be an object."}), 400
            variant = dict(record.get("variant") or {})
            variant.update(reviewer_variant)
            record["variant"] = variant

        for field in ("product_name", "brand", "barcode", "product_category_id"):
            if field in data and data[field] not in (None, ""):
                record[field] = data[field]

        result = accept_offer(record, master_id=data.get("master_id"))
        if result.get("action") == "review":
            return jsonify({"data": result}), 202
        status = "LINKED" if data.get("master_id") is not None else "ACCEPTED"
        db.session.execute(
            text(
                """
                UPDATE product_match_review
                SET status = :status, resolved_master_id = :master_id,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE review_id = :review_id
                   OR (:source_row_id IS NOT NULL
                       AND source_row_id = :source_row_id
                       AND status = 'PENDING')
                """
            ),
            {
                "status": status,
                "master_id": result["master_id"],
                "review_id": review_id,
                "source_row_id": review["source_row_id"],
            },
        )
        db.session.commit()
        result["review_status"] = status
        return jsonify({"data": result}), 200
    except LookupError as error:
        db.session.rollback()
        return jsonify({"error": str(error)}), 404
    except ValueError as error:
        db.session.rollback()
        return jsonify({"error": str(error)}), 400
    except Exception:
        db.session.rollback()
        logger.exception("Could not accept Product Master review.")
        return jsonify({"error": "Could not accept the incoming product."}), 500


@product_master_bp.route("/backfill", methods=["POST"], strict_slashes=False)
@jwt_required()
def backfill_product_master():
    data = request.get_json(silent=True) or {}
    try:
        result = backfill_legacy_rows(
            batch_size=data.get("limit", 500),
            after_id=data.get("after_id", 0),
        )
        return jsonify(result), 200
    except (TypeError, ValueError) as error:
        db.session.rollback()
        return jsonify({"error": str(error)}), 400
    except Exception:
        db.session.rollback()
        logger.exception("Product Master backfill failed.")
        return jsonify({"error": "Product Master backfill failed."}), 500


@product_master_bp.route("/stats", methods=["GET"], strict_slashes=False)
def fetch_product_master_stats():
    """Return high-level admin counts for Product Master v2."""
    try:
        if db.engine.dialect.name == "postgresql":
            total_variants = db.session.execute(
                text(
                    "SELECT GREATEST(COALESCE(reltuples::bigint, 0), 0) "
                    "FROM pg_class WHERE oid = 'public.product_identity_master'::regclass"
                )
            ).scalar() or 0
        else:
            total_variants = db.session.execute(
                text("SELECT COUNT(*) FROM product_identity_master")
            ).scalar() or 0

        deduplicated_variants = db.session.execute(
            text("SELECT COUNT(*) FROM product_identity_master WHERE identity_key IS NOT NULL")
        ).scalar() or 0
        pending_reviews = db.session.execute(
            text("SELECT COUNT(*) FROM product_match_review WHERE status = 'PENDING'")
        ).scalar() or 0
        total_categories = db.session.execute(
            text("SELECT COUNT(*) FROM product_category_master")
        ).scalar() or 0
        aligned_categories = 0
        if _has_cha_alignment_table():
            aligned_categories = db.session.execute(
                text("SELECT COUNT(*) FROM hbd_cha_category_alignment WHERE alignment_status = 'matched'")
            ).scalar() or 0

        return jsonify({
            "total_variants": int(total_variants),
            "deduplicated_variants": int(deduplicated_variants),
            "pending_reviews": int(pending_reviews),
            "total_categories": int(total_categories),
            "aligned_categories": int(aligned_categories),
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load Product Master stats.")
        return jsonify({"error": "Could not load Product Master stats."}), 500


@product_master_bp.route("/catalogue-sync/status", methods=["GET"], strict_slashes=False)
def get_catalogue_sync_status():
    """Return processed, locked, and pending counts for Product Master <-> product_catalogue sync."""
    try:
        cha_url = os.getenv("CHA_URL")
        if cha_url:
            conn = psycopg2.connect(cha_url, connect_timeout=8)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM public.product_catalogue")
                    total_cha = cur.fetchone()[0] or 0
            finally:
                conn.close()
        elif db.engine.dialect.name == "postgresql":
            total_cha = db.session.execute(
                text(
                    "SELECT GREATEST(COALESCE(reltuples::bigint, 0), 0) "
                    "FROM pg_class WHERE oid = 'public.product_catalogue'::regclass"
                )
            ).scalar() or 0
        else:
            total_cha = db.session.execute(text("SELECT COUNT(*) FROM product_catalogue")).scalar() or 0

        if db.engine.dialect.name == "postgresql":
            total_masters = db.session.execute(
                text(
                    "SELECT GREATEST(COALESCE(reltuples::bigint, 0), 0) "
                    "FROM pg_class WHERE oid = 'public.product_identity_master'::regclass"
                )
            ).scalar() or 0
            has_synced = db.session.execute(
                text("SELECT to_regclass('gold_mart.synced_products') IS NOT NULL")
            ).scalar()
            synced_table = "gold_mart.synced_products" if has_synced else None
        else:
            total_masters = db.session.execute(text("SELECT COUNT(*) FROM product_identity_master")).scalar() or 0
            has_synced = db.session.execute(
                text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synced_products'")
            ).scalar()
            synced_table = "synced_products" if has_synced else None

        synced_count = 0
        locked_count = 0
        if synced_table:
            synced_count = db.session.execute(text(f"SELECT COUNT(*) FROM {synced_table}")).scalar() or 0
            locked_count = db.session.execute(
                text(f"SELECT COUNT(*) FROM {synced_table} WHERE is_manually_edited IS TRUE")
                if db.engine.dialect.name == "postgresql"
                else text(f"SELECT COUNT(*) FROM {synced_table} WHERE is_manually_edited = 1")
            ).scalar() or 0

        return jsonify({
            "total_masters": int(total_masters),
            "total_cha_catalogue": int(total_cha),
            "synced_count": int(synced_count),
            "locked_count": int(locked_count),
            "pending_outbound": max(0, int(total_masters) - int(synced_count)),
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load catalogue sync status.")
        return jsonify({"error": "Could not load catalogue sync status."}), 500


@product_master_bp.route("/catalogue-sync/preview", methods=["GET"], strict_slashes=False)
def preview_catalogue_sync():
    """Dry-run preflight preview of Product Master -> product_catalogue readiness."""
    try:
        limit = max(1, min(request.args.get("limit", 50, type=int), 500))
        offset = max(0, request.args.get("offset", 0, type=int))
        result = sync_product_master_to_catalogue(limit=limit, offset=offset, dry_run=True)
        return jsonify(result), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not preview product_catalogue sync.")
        return jsonify({"error": "Could not preview product_catalogue sync."}), 500


@product_master_bp.route("/catalogue-sync/outbound", methods=["POST"], strict_slashes=False)
@jwt_required()
def run_catalogue_outbound_sync():
    """Approval-gated small-batch outbound sync to product_catalogue."""
    data = request.get_json(silent=True) or {}
    try:
        limit = max(1, min(int(data.get("limit", 50)), 200))
        offset = max(0, int(data.get("offset", 0)))
        dry_run = bool(data.get("dry_run", True))
        result = sync_product_master_to_catalogue(limit=limit, offset=offset, dry_run=dry_run)
        return jsonify(result), 200
    except Exception:
        db.session.rollback()
        logger.exception("Outbound product_catalogue sync failed.")
        return jsonify({"error": "Outbound product_catalogue sync failed."}), 500


@product_master_bp.route("/catalogue-sync/inbound-preview", methods=["GET"], strict_slashes=False)
def preview_catalogue_inbound_sync():
    """Dry-run preview of new/edited/offline products in CityHangaround product_catalogue."""
    try:
        limit = max(1, min(request.args.get("limit", 50, type=int), 500))
        offset = max(0, request.args.get("offset", 0, type=int))
        result = capture_cha_catalogue_changes(limit=limit, offset=offset, dry_run=True)
        return jsonify(result), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not preview inbound product_catalogue capture.")
        return jsonify({"error": "Could not preview inbound product_catalogue capture."}), 500


@product_master_bp.route("/catalogue-sync/inbound", methods=["POST"], strict_slashes=False)
@jwt_required()
def run_catalogue_inbound_sync():
    """Approval-gated small-batch inbound capture from product_catalogue."""
    data = request.get_json(silent=True) or {}
    try:
        limit = max(1, min(int(data.get("limit", 50)), 200))
        offset = max(0, int(data.get("offset", 0)))
        dry_run = bool(data.get("dry_run", True))
        result = capture_cha_catalogue_changes(limit=limit, offset=offset, dry_run=dry_run)
        return jsonify(result), 200
    except Exception:
        db.session.rollback()
        logger.exception("Inbound product_catalogue capture failed.")
        return jsonify({"error": "Inbound product_catalogue capture failed."}), 500


@product_master_bp.route("/fetch-data", methods=["GET"], strict_slashes=False)
def fetch_product_master_data():
    """Keep the original source-row endpoint available for legacy screens."""
    try:
        page = max(request.args.get("page", 1, type=int), 1)
        limit = max(1, min(request.args.get("limit", 20, type=int), 100))
        conditions = []
        params = {
            "limit": limit,
            "offset": (page - 1) * limit,
        }
        search_name = (request.args.get("name") or "").strip()
        search_category = (request.args.get("category") or "").strip()
        source = (request.args.get("source") or "").strip()
        if search_name:
            conditions.append("LOWER(product_name) LIKE LOWER(:search_name)")
            params["search_name"] = f"%{search_name}%"
        if search_category:
            conditions.append("LOWER(category_name) LIKE LOWER(:search_category)")
            params["search_category"] = f"%{search_category}%"
        if source:
            conditions.append("LOWER(marketplace_name) = LOWER(:source)")
            params["source"] = source
        where_clause = (
            " WHERE " + " AND ".join(conditions) if conditions else ""
        )
        total = db.session.execute(
            text("SELECT COUNT(*) FROM product_master" + where_clause), params
        ).scalar() or 0
        rows = db.session.execute(
            text(
                """
                SELECT id, marketplace_name, asin, product_name, brand, price,
                       list_price, stars, reviews, availability, category_name,
                       product_url, img_url, manufacturer, is_best_seller
                FROM product_master
                """
                + where_clause
                + " ORDER BY id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        ).mappings().all()
        data = []
        for row in rows:
            item = dict(row)
            item["id"] = int(item["id"])
            item["price"] = _float(item["price"]) or 0.0
            item["list_price"] = _float(item["list_price"]) or 0.0
            item["stars"] = _float(item["stars"]) or 0.0
            item["reviews"] = int(item["reviews"] or 0)
            item["is_best_seller"] = bool(item["is_best_seller"])
            data.append(item)
        return jsonify(
            {
                "total_count": int(total),
                "total_pages": max(1, (int(total) + limit - 1) // limit),
                "current_page": page,
                "data": data,
            }
        ), 200
    except Exception:
        db.session.rollback()
        logger.exception("Could not load legacy Product Master source rows.")
        return jsonify({"error": "Could not load legacy product records."}), 500
