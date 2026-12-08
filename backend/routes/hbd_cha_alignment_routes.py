import os
import logging

import psycopg2
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required
from sqlalchemy import text

from extensions import db
from services.hbd_cha_alignment_service import (
    build_and_validate_tree,
    check_parent_branch_conflict,
    detect_alignment_drift,
    normalize_label,
    suggest_candidates,
)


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


def _fetch_cha_rows(search="", limit=None):
    """Fetch CHA page_product_categories from CHA_URL or local DB fallback."""
    cha_url = os.getenv("CHA_URL")
    if cha_url:
        connection = get_cha_connection()
        try:
            with connection.cursor() as cursor:
                if search:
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
                        SELECT id, parent_id, name, slug, category_path
                        FROM category_tree
                        WHERE name ILIKE %s OR category_path ILIKE %s OR slug ILIKE %s
                        ORDER BY category_path, id
                        LIMIT %s
                    """, (f"%{search}%", f"%{search}%", f"%{search}%", limit or 100))
                else:
                    cursor.execute("""
                        SELECT id, parent_id, name, slug
                        FROM public.page_product_categories
                        ORDER BY id
                    """)
                rows = cursor.fetchall()
                return [
                    {
                        "id": row[0],
                        "parent_id": row[1],
                        "name": row[2],
                        "slug": row[3],
                        **({"category_path": row[4]} if len(row) > 4 else {}),
                    }
                    for row in rows
                ]
        finally:
            connection.close()

    if db.engine.dialect.name == "postgresql":
        has_ref_cha = db.session.execute(
            text("SELECT to_regclass('ref_cha.page_product_categories') IS NOT NULL")
        ).scalar()
        if has_ref_cha:
            rows = db.session.execute(
                text("SELECT id, parent_id, name, slug FROM ref_cha.page_product_categories ORDER BY id")
            ).mappings().all()
            return [dict(row) for row in rows]

    rows = db.session.execute(
        text("SELECT id, parent_id, name, slug FROM page_product_categories ORDER BY id")
    ).mappings().all()
    return [dict(row) for row in rows]


def _load_hbd_tree_and_approvals():
    hbd_rows = db.session.execute(
        text("""
            SELECT id, marketplace_name, category_name, subcategory_name,
                   child_category_name, parent_id, category_level, category_path
            FROM product_category_master
        """)
    ).mappings().all()
    hbd_nodes, hbd_issues = build_and_validate_tree(
        [dict(r) for r in hbd_rows],
        id_key="id",
        parent_key="parent_id",
        name_key="name",
        level_key="category_level",
        stored_path_key="category_path",
    )
    approved_rows = db.session.execute(
        text("""
            SELECT hbd_product_category_id, cha_product_category_id
            FROM hbd_cha_category_alignment
            WHERE alignment_status = 'matched'
              AND cha_product_category_id IS NOT NULL
        """)
    ).mappings().all()
    approved_by_hbd_id = {
        int(r["hbd_product_category_id"]): int(r["cha_product_category_id"])
        for r in approved_rows
    }
    return hbd_nodes, hbd_issues, approved_by_hbd_id


@hbd_cha_alignment_bp.route("/categories", methods=["GET"])
def get_hbd_categories():
    try:
        search = request.args.get("q", "").strip()
        marketplace = request.args.get("marketplace", "").strip()
        status_filter = request.args.get("status", "").strip().lower()
        limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
        offset = max(request.args.get("offset", 0, type=int), 0)

        clauses = []
        params = {"limit": limit, "offset": offset}
        if search:
            clauses.append(
                "(LOWER(pcm.category_path) LIKE LOWER(:pattern) "
                "OR LOWER(pcm.category_name) LIKE LOWER(:pattern) "
                "OR LOWER(pcm.marketplace_name) LIKE LOWER(:pattern))"
            )
            params["pattern"] = f"%{search}%"
        if marketplace:
            clauses.append("LOWER(pcm.marketplace_name) = LOWER(:marketplace)")
            params["marketplace"] = marketplace
        if status_filter == "unmapped":
            clauses.append("a.id IS NULL")
        elif status_filter:
            clauses.append("LOWER(COALESCE(a.alignment_status, 'pending')) = :status_filter")
            params["status_filter"] = status_filter

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        rows = db.session.execute(text(f"""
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
            FROM product_category_master pcm
            LEFT JOIN hbd_cha_category_alignment a
                ON a.hbd_product_category_id = pcm.id
            {where_sql}
            ORDER BY pcm.marketplace_name, pcm.category_path, pcm.id
            LIMIT :limit OFFSET :offset
        """), params).mappings().all()

        marketplaces = db.session.execute(
            text("SELECT DISTINCT marketplace_name FROM product_category_master ORDER BY marketplace_name")
        ).scalars().all()

        return jsonify({
            "success": True,
            "count": len(rows),
            "marketplaces": list(marketplaces),
            "data": [dict(row) for row in rows],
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
    try:
        search = request.args.get("q", "").strip()
        if not search:
            return jsonify({
                "success": False,
                "error": "Search query q is required"
            }), 400

        limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
        if os.getenv("CHA_URL"):
            rows = _fetch_cha_rows(search=search, limit=limit)
            return jsonify({"success": True, "count": len(rows), "data": rows}), 200

        cha_nodes, _ = build_and_validate_tree(_fetch_cha_rows())
        term = search.lower()
        matches = [
            {
                "id": node["id"],
                "parent_id": node.get("parent_id"),
                "name": node["leaf_name"],
                "slug": node.get("slug"),
                "category_path": node["effective_path"],
            }
            for node in cha_nodes.values()
            if term in node["leaf_name"].lower()
            or term in node["effective_path"].lower()
            or term in str(node.get("slug") or "").lower()
        ]
        matches.sort(key=lambda item: (item["category_path"], item["id"]))
        matches = matches[:limit]
        return jsonify({"success": True, "count": len(matches), "data": matches}), 200

    except Exception:
        logger.exception("Failed to search CHA categories")
        return jsonify({
            "success": False,
            "error": "Failed to search CHA categories"
        }), 500


def _load_synonyms():
    """Load optional BG-1.11 synonym dictionary for category alignment."""
    try:
        rows = db.session.execute(
            text("SELECT raw_term, canonical_term FROM category_mapping_synonyms")
        ).mappings().all()
        return {
            normalize_label(r["raw_term"]): normalize_label(r["canonical_term"])
            for r in rows
            if r.get("raw_term") and r.get("canonical_term")
        }
    except Exception:
        db.session.rollback()
        return {}


@hbd_cha_alignment_bp.route("/suggest/<int:hbd_product_category_id>", methods=["GET"])
def suggest_cha_categories(hbd_product_category_id):
    try:
        hbd_nodes, _, approved_by_hbd_id = _load_hbd_tree_and_approvals()
        hbd_node = hbd_nodes.get(hbd_product_category_id)
        if not hbd_node:
            return jsonify({"success": False, "error": "HBD category not found"}), 404
        cha_nodes, _ = build_and_validate_tree(_fetch_cha_rows())
        result = suggest_candidates(
            hbd_node, cha_nodes, approved_by_hbd_id, synonyms=_load_synonyms()
        )
        return jsonify({
            "success": True,
            "hbd_product_category_id": hbd_product_category_id,
            "hbd_category_path": hbd_node["effective_path"],
            **result,
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Failed to suggest CHA categories")
        return jsonify({"success": False, "error": "Failed to generate suggestions"}), 500


@hbd_cha_alignment_bp.route("/lookup/<int:hbd_product_category_id>", methods=["GET"])
def lookup_category_alignment(hbd_product_category_id):
    try:
        hbd_row = db.session.execute(
            text("""
                SELECT pcm.id, pcm.marketplace_name, pcm.category_path,
                       a.cha_product_category_id, a.alignment_status,
                       a.reviewed_by, a.reviewed_at
                FROM product_category_master pcm
                LEFT JOIN hbd_cha_category_alignment a
                    ON a.hbd_product_category_id = pcm.id
                WHERE pcm.id = :hbd_id
            """),
            {"hbd_id": hbd_product_category_id},
        ).mappings().first()
        if not hbd_row:
            return jsonify({"success": False, "error": "HBD category not found"}), 404

        cha_id = hbd_row["cha_product_category_id"]
        alignment_status = hbd_row["alignment_status"]
        if alignment_status == "matched" and cha_id is not None:
            cha_nodes, _ = build_and_validate_tree(_fetch_cha_rows())
            cha_node = cha_nodes.get(int(cha_id))
            return jsonify({
                "success": True,
                "hbd_product_category_id": hbd_product_category_id,
                "marketplace_name": hbd_row["marketplace_name"],
                "hbd_category_path": hbd_row["category_path"],
                "status": "Mapped",
                "alignment_status": alignment_status,
                "cha_product_category_id": int(cha_id),
                "cha_category_path": cha_node["effective_path"] if cha_node else None,
            }), 200

        lookup_status = "Needs review" if alignment_status in ("pending", "manual_review") else "Unmapped"
        return jsonify({
            "success": True,
            "hbd_product_category_id": hbd_product_category_id,
            "marketplace_name": hbd_row["marketplace_name"],
            "hbd_category_path": hbd_row["category_path"],
            "status": lookup_status,
            "alignment_status": alignment_status or "unmapped",
            "cha_product_category_id": int(cha_id) if cha_id is not None else None,
            "cha_category_path": None,
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Failed to lookup category alignment")
        return jsonify({"success": False, "error": "Failed to lookup category alignment"}), 500


@hbd_cha_alignment_bp.route("/validate", methods=["GET"])
def validate_hierarchies():
    try:
        _, hbd_issues, _ = _load_hbd_tree_and_approvals()
        cha_issues = []
        try:
            _, cha_issues = build_and_validate_tree(_fetch_cha_rows())
        except Exception as exc:
            cha_issues = [{"issue": "cha_unavailable", "detail": str(exc)}]
        return jsonify({
            "success": True,
            "hbd_issue_count": len(hbd_issues),
            "hbd_issues": hbd_issues[:100],
            "cha_issue_count": len(cha_issues),
            "cha_issues": cha_issues[:100],
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Failed to validate category hierarchies")
        return jsonify({"success": False, "error": "Failed to validate hierarchies"}), 500


@hbd_cha_alignment_bp.route("/", methods=["POST"])
@jwt_required()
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
        force = bool(data.get("force", False))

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

        hbd_exists = db.session.execute(text("""
            SELECT id
            FROM product_category_master
            WHERE id = :hbd_id
        """), {"hbd_id": hbd_id}).first()

        if not hbd_exists:
            return jsonify({
                "success": False,
                "error": "HBD category not found"
            }), 404

        cha_nodes = {}
        if cha_id is not None:
            cha_rows = _fetch_cha_rows()
            cha_nodes, _ = build_and_validate_tree(cha_rows)
            if int(cha_id) not in cha_nodes:
                return jsonify({
                    "success": False,
                    "error": "CHA category not found"
                }), 404

        conflict = None
        if status == "matched" and cha_id is not None:
            hbd_nodes, _, approved_by_hbd_id = _load_hbd_tree_and_approvals()
            conflict = check_parent_branch_conflict(
                int(hbd_id), int(cha_id), hbd_nodes, cha_nodes, approved_by_hbd_id
            )
            if conflict and not force:
                return jsonify({
                    "success": False,
                    "error": conflict["message"],
                    "conflict": conflict,
                }), 409

        select_sql = """
            SELECT id, cha_product_category_id, alignment_status
            FROM hbd_cha_category_alignment
            WHERE hbd_product_category_id = :hbd_id
        """
        if db.engine.dialect.name == "postgresql":
            select_sql += " FOR UPDATE"
        existing = db.session.execute(text(select_sql), {"hbd_id": hbd_id}).mappings().first()

        old_cha_id = existing["cha_product_category_id"] if existing else None
        old_status = existing["alignment_status"] if existing else None

        if existing:
            alignment_id = existing["id"]

            db.session.execute(text("""
                UPDATE hbd_cha_category_alignment
                SET
                    cha_product_category_id = :cha_id,
                    alignment_status = :status,
                    match_type = :match_type,
                    confidence_score = :confidence,
                    reviewed_by = :reviewed_by,
                    reviewed_at = CASE
                        WHEN :reviewed_by IS NOT NULL THEN CURRENT_TIMESTAMP
                        ELSE reviewed_at
                    END,
                    notes = :notes,
                    updated_at = CURRENT_TIMESTAMP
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
                INSERT INTO hbd_cha_category_alignment (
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
                    CASE WHEN :reviewed_by IS NOT NULL THEN CURRENT_TIMESTAMP ELSE NULL END,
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
                INSERT INTO hbd_cha_category_alignment_history (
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
            "action": action,
            "conflict": conflict,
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
            FROM hbd_cha_category_alignment_history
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


@hbd_cha_alignment_bp.route("/sync-check", methods=["GET"])
def check_alignment_sync_drift():
    """Read-only drift check comparing HBD categories, CHA categories, and alignments."""
    try:
        hbd_nodes, hbd_issues, _ = _load_hbd_tree_and_approvals()
        cha_nodes, cha_issues = build_and_validate_tree(_fetch_cha_rows())
        alignment_rows = db.session.execute(
            text("""
                SELECT hbd_product_category_id, cha_product_category_id, alignment_status
                FROM hbd_cha_category_alignment
            """)
        ).mappings().all()
        drift = detect_alignment_drift(
            hbd_nodes, cha_nodes, [dict(r) for r in alignment_rows], synonyms=_load_synonyms()
        )
        return jsonify({
            "success": True,
            "dry_run": True,
            "cha_source": "CHA_URL" if os.getenv("CHA_URL") else "ref_cha.page_product_categories",
            "hbd_issue_count": len(hbd_issues),
            "cha_issue_count": len(cha_issues),
            **drift,
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Failed to run alignment sync-check")
        return jsonify({
            "success": False,
            "error": "Failed to check category alignment drift",
        }), 500


@hbd_cha_alignment_bp.route("/auto-map", methods=["POST"])
@jwt_required()
def auto_map_categories():
    """Dry-run preview (default) or batch auto-map of unambiguous HBD->CHA categories."""
    try:
        data = request.get_json(silent=True) or {}
        dry_run = bool(data.get("dry_run", True))
        min_score = float(data.get("min_score", 0.90))
        batch_limit = max(1, min(int(data.get("limit", 50)), 200))
        reviewer = str(data.get("reviewed_by") or "auto-mapper").strip()[:100]

        hbd_nodes, _, _ = _load_hbd_tree_and_approvals()
        cha_nodes, _ = build_and_validate_tree(_fetch_cha_rows())
        alignment_rows = db.session.execute(
            text("""
                SELECT hbd_product_category_id, cha_product_category_id, alignment_status
                FROM hbd_cha_category_alignment
            """)
        ).mappings().all()
        drift = detect_alignment_drift(
            hbd_nodes, cha_nodes, [dict(r) for r in alignment_rows],
            sample_limit=5000, synonyms=_load_synonyms(), include_fuzzy=(min_score < 0.90)
        )

        eligible = [
            item
            for item in drift["auto_match_ready_sample"]
            if float(item["suggested"]["score"]) >= min_score
        ][:batch_limit]

        if dry_run:
            return jsonify({
                "success": True,
                "dry_run": True,
                "batch_limit": batch_limit,
                "eligible_count": len(eligible),
                "unmapped_count": drift["unmapped_count"],
                "needs_review_count": len(drift["needs_review_sample"]),
                "sample": eligible[:25],
            }), 200

        applied = 0
        for item in eligible:
            hbd_id = int(item["hbd_product_category_id"])
            cha_id = int(item["suggested"]["cha_product_category_id"])
            score = round(float(item["suggested"]["score"]) * 100.0, 2)
            match_reason = item["suggested"]["match_reason"]

            existing = db.session.execute(
                text("SELECT id, cha_product_category_id FROM hbd_cha_category_alignment WHERE hbd_product_category_id = :hid"),
                {"hid": hbd_id},
            ).mappings().first()

            if existing:
                alignment_id = int(existing["id"])
                old_cha = existing["cha_product_category_id"]
                db.session.execute(
                    text("""
                        UPDATE hbd_cha_category_alignment
                        SET cha_product_category_id = :cid,
                            alignment_status = 'matched',
                            match_type = 'auto',
                            confidence_score = :score,
                            reviewed_by = :reviewer,
                            reviewed_at = CURRENT_TIMESTAMP,
                            notes = :notes,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :aid
                    """),
                    {
                        "cid": cha_id,
                        "score": score,
                        "reviewer": reviewer,
                        "notes": f"Auto-mapped ({match_reason})",
                        "aid": alignment_id,
                    },
                )
                action = "mapped" if old_cha is None else "remapped"
            else:
                alignment_id = db.session.execute(
                    text("""
                        INSERT INTO hbd_cha_category_alignment (
                            hbd_product_category_id, cha_product_category_id,
                            alignment_status, match_type, confidence_score,
                            reviewed_by, reviewed_at, notes
                        )
                        VALUES (
                            :hid, :cid, 'matched', 'auto', :score,
                            :reviewer, CURRENT_TIMESTAMP, :notes
                        )
                        RETURNING id
                    """),
                    {
                        "hid": hbd_id,
                        "cid": cha_id,
                        "score": score,
                        "reviewer": reviewer,
                        "notes": f"Auto-mapped ({match_reason})",
                    },
                ).scalar_one()
                old_cha = None
                action = "created"

            db.session.execute(
                text("""
                    INSERT INTO hbd_cha_category_alignment_history (
                        alignment_id, hbd_product_category_id, old_cha_category_id,
                        new_cha_category_id, action, match_type, confidence_score,
                        changed_by, notes
                    )
                    VALUES (:aid, :hid, :old_cid, :new_cid, :action, 'auto', :score, :reviewer, :notes)
                """),
                {
                    "aid": alignment_id,
                    "hid": hbd_id,
                    "old_cid": old_cha,
                    "new_cid": cha_id,
                    "action": action,
                    "score": score,
                    "reviewer": reviewer,
                    "notes": f"Auto-mapped ({match_reason})",
                },
            )
            applied += 1

        db.session.commit()
        return jsonify({
            "success": True,
            "dry_run": False,
            "applied_count": applied,
            "remaining_unmapped": max(0, drift["unmapped_count"] - applied),
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception("Failed to auto-map categories")
        return jsonify({
            "success": False,
            "error": "Failed to auto-map categories",
        }), 500
