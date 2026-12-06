
import os
import logging

import psycopg2
from flask import Blueprint, request, jsonify
from sqlalchemy import text

from extensions import db


logger = logging.getLogger(__name__)

hbd_cha_alignment_bp = Blueprint(
    "hbd_cha_alignment_bp",
    __name__
)


def get_cha_connection():
    cha_url = os.getenv("CHA_URL")

    if not cha_url:
        raise RuntimeError("CHA_URL is not configured in backend/.env")

    return psycopg2.connect(cha_url)


@hbd_cha_alignment_bp.route("/categories", methods=["GET"])
def get_hbd_categories():
    try:
        search = request.args.get("q", "").strip()
        limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
        offset = max(request.args.get("offset", 0, type=int), 0)

        query = text("""
            SELECT
                pcm.id,
                pcm.marketplace_name,
                pcm.category_name,
                pcm.subcategory_name,
                pcm.child_category_name,
                pcm.parent_id,
                pcm.category_level,
                pcm.category_path,
                a.id AS alignment_id,
                a.cha_product_category_id,
                a.alignment_status,
                a.match_type,
                a.confidence_score,
                a.reviewed_by,
                a.reviewed_at,
                a.notes
            FROM public.product_category_master pcm
            LEFT JOIN public.hbd_cha_category_alignment a
                ON a.hbd_product_category_id = pcm.id
            WHERE (
                :search = ''
                OR pcm.category_path ILIKE :pattern
                OR pcm.category_name ILIKE :pattern
                OR pcm.marketplace_name ILIKE :pattern
            )
            ORDER BY pcm.marketplace_name, pcm.category_path, pcm.id
            LIMIT :limit OFFSET :offset
        """)

        rows = db.session.execute(query, {
            "search": search,
            "pattern": f"%{search}%",
            "limit": limit,
            "offset": offset
        }).mappings().all()

        return jsonify({
            "success": True,
            "count": len(rows),
            "data": [dict(row) for row in rows]
        }), 200

    except Exception:
        db.session.rollback()
        logger.exception("Failed to fetch HBD categories")
        return jsonify({
            "success": False,
            "error": "Failed to fetch HBD categories"
        }), 500


@hbd_cha_alignment_bp.route("/cha-categories", methods=["GET"])
def search_cha_categories():
    connection = None

    try:
        search = request.args.get("q", "").strip()

        if not search:
            return jsonify({
                "success": False,
                "error": "Search query q is required"
            }), 400

        limit = min(max(request.args.get("limit", 100, type=int), 1), 500)

        connection = get_cha_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                WITH RECURSIVE category_tree AS (
                    SELECT
                        id,
                        parent_id,
                        name,
                        slug,
                        name::text AS category_path,
                        ARRAY[id]::bigint[] AS visited
                    FROM public.page_product_categories
                    WHERE parent_id IS NULL OR parent_id = 0

                    UNION ALL

                    SELECT
                        child.id,
                        child.parent_id,
                        child.name,
                        child.slug,
                        parent.category_path || ' > ' || child.name,
                        parent.visited || child.id
                    FROM public.page_product_categories child
                    JOIN category_tree parent
                        ON child.parent_id = parent.id
                    WHERE NOT child.id = ANY(parent.visited)
                )
                SELECT
                    id,
                    parent_id,
                    name,
                    slug,
                    category_path
                FROM category_tree
                WHERE
                    name ILIKE %s
                    OR category_path ILIKE %s
                    OR slug ILIKE %s
                ORDER BY category_path, id
                LIMIT %s
            """, (
                f"%{search}%",
                f"%{search}%",
                f"%{search}%",
                limit
            ))

            rows = cursor.fetchall()

        return jsonify({
            "success": True,
            "count": len(rows),
            "data": [
                {
                    "id": row[0],
                    "parent_id": row[1],
                    "name": row[2],
                    "slug": row[3],
                    "category_path": row[4]
                }
                for row in rows
            ]
        }), 200

    except Exception:
        logger.exception("Failed to search CHA categories")
        return jsonify({
            "success": False,
            "error": "Failed to search CHA categories"
        }), 500

    finally:
        if connection:
            connection.close()


@hbd_cha_alignment_bp.route("/", methods=["POST"])
def save_category_alignment():
    try:
        data = request.get_json(silent=True) or {}

        hbd_id = data.get("hbd_product_category_id")
        cha_id = data.get("cha_product_category_id")
        status = data.get("alignment_status", "matched")
        match_type = data.get("match_type")
        confidence = data.get("confidence_score")
        reviewed_by = data.get("reviewed_by")
        notes = data.get("notes")

        if not hbd_id:
            return jsonify({
                "success": False,
                "error": "hbd_product_category_id is required"
            }), 400

        allowed_statuses = {
            "pending",
            "matched",
            "manual_review",
            "rejected"
        }

        if status not in allowed_statuses:
            return jsonify({
                "success": False,
                "error": "Invalid alignment_status"
            }), 400

        if status in {"matched", "manual_review"} and not cha_id:
            return jsonify({
                "success": False,
                "error": "CHA category ID is required for this status"
            }), 400

        if confidence is not None:
            try:
                confidence = float(confidence)
            except (TypeError, ValueError):
                return jsonify({
                    "success": False,
                    "error": "confidence_score must be numeric"
                }), 400

            if not 0 <= confidence <= 100:
                return jsonify({
                    "success": False,
                    "error": "confidence_score must be between 0 and 100"
                }), 400

        # Verify the HBD category exists.
        hbd_exists = db.session.execute(text("""
            SELECT id
            FROM public.product_category_master
            WHERE id = :hbd_id
        """), {"hbd_id": hbd_id}).first()

        if not hbd_exists:
            return jsonify({
                "success": False,
                "error": "HBD category not found"
            }), 404

        # Verify the CHA category exists in the separate CHA database.
        if cha_id is not None:
            connection = get_cha_connection()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        SELECT id
                        FROM public.page_product_categories
                        WHERE id = %s
                    """, (cha_id,))
                    cha_exists = cursor.fetchone()
            finally:
                connection.close()

            if not cha_exists:
                return jsonify({
                    "success": False,
                    "error": "CHA category not found"
                }), 404

        existing = db.session.execute(text("""
            SELECT id, cha_product_category_id, alignment_status
            FROM public.hbd_cha_category_alignment
            WHERE hbd_product_category_id = :hbd_id
            FOR UPDATE
        """), {"hbd_id": hbd_id}).mappings().first()

        old_cha_id = existing["cha_product_category_id"] if existing else None
        old_status = existing["alignment_status"] if existing else None

        if existing:
            alignment_id = existing["id"]

            db.session.execute(text("""
                UPDATE public.hbd_cha_category_alignment
                SET
                    cha_product_category_id = :cha_id,
                    alignment_status = :status,
                    match_type = :match_type,
                    confidence_score = :confidence,
                    reviewed_by = :reviewed_by,
                    reviewed_at = CASE
                        WHEN :reviewed_by IS NOT NULL THEN NOW()
                        ELSE reviewed_at
                    END,
                    notes = :notes,
                    updated_at = NOW()
                WHERE id = :alignment_id
            """), {
                "cha_id": cha_id,
                "status": status,
                "match_type": match_type,
                "confidence": confidence,
                "reviewed_by": reviewed_by,
                "notes": notes,
                "alignment_id": alignment_id
            })

            if old_cha_id != cha_id:
                action = "unmapped" if cha_id is None else (
                    "mapped" if old_cha_id is None else "remapped"
                )
            elif old_status != status:
                action = "status_changed"
            else:
                action = None

        else:
            result = db.session.execute(text("""
                INSERT INTO public.hbd_cha_category_alignment (
                    hbd_product_category_id,
                    cha_product_category_id,
                    alignment_status,
                    match_type,
                    confidence_score,
                    reviewed_by,
                    reviewed_at,
                    notes
                )
                VALUES (
                    :hbd_id,
                    :cha_id,
                    :status,
                    :match_type,
                    :confidence,
                    :reviewed_by,
                    CASE WHEN :reviewed_by IS NOT NULL THEN NOW() ELSE NULL END,
                    :notes
                )
                RETURNING id
            """), {
                "hbd_id": hbd_id,
                "cha_id": cha_id,
                "status": status,
                "match_type": match_type,
                "confidence": confidence,
                "reviewed_by": reviewed_by,
                "notes": notes
            })

            alignment_id = result.scalar_one()
            action = "created"

        if action:
            db.session.execute(text("""
                INSERT INTO public.hbd_cha_category_alignment_history (
                    alignment_id,
                    hbd_product_category_id,
                    old_cha_category_id,
                    new_cha_category_id,
                    action,
                    match_type,
                    confidence_score,
                    changed_by,
                    notes
                )
                VALUES (
                    :alignment_id,
                    :hbd_id,
                    :old_cha_id,
                    :new_cha_id,
                    :action,
                    :match_type,
                    :confidence,
                    :changed_by,
                    :notes
                )
            """), {
                "alignment_id": alignment_id,
                "hbd_id": hbd_id,
                "old_cha_id": old_cha_id,
                "new_cha_id": cha_id,
                "action": action,
                "match_type": match_type,
                "confidence": confidence,
                "changed_by": reviewed_by,
                "notes": notes
            })

        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Category alignment saved",
            "alignment_id": alignment_id,
            "action": action
        }), 200

    except Exception:
        db.session.rollback()
        logger.exception("Failed to save category alignment")
        return jsonify({
            "success": False,
            "error": "Failed to save category alignment"
        }), 500


@hbd_cha_alignment_bp.route(
    "/history/<int:hbd_product_category_id>",
    methods=["GET"]
)
def get_category_alignment_history(hbd_product_category_id):
    try:
        query = text("""
            SELECT
                id,
                alignment_id,
                hbd_product_category_id,
                old_cha_category_id,
                new_cha_category_id,
                action,
                match_type,
                confidence_score,
                changed_by,
                notes,
                created_at
            FROM public.hbd_cha_category_alignment_history
            WHERE hbd_product_category_id = :hbd_id
            ORDER BY created_at DESC, id DESC
        """)

        rows = db.session.execute(
            query,
            {"hbd_id": hbd_product_category_id}
        ).mappings().all()

        return jsonify({
            "success": True,
            "count": len(rows),
            "data": [
                dict(row) for row in rows
            ]
        }), 200

    except Exception:
        db.session.rollback()
        logger.exception(
            "Failed to fetch category alignment history"
        )
        return jsonify({
            "success": False,
            "error": "Failed to fetch category alignment history"
        }), 500

