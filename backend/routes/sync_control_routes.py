import datetime
import os
from flask import Blueprint, jsonify, request
import psycopg2
from psycopg2.extras import RealDictCursor

from services.cha_live_preflight_service import (
    ensure_sync_target_schema,
    get_target_gate_state,
    run_cha_preflight,
)
from services.db_dsn import connect_cha, connect_dash, describe_target, get_cha_url
from tasks.live_sync_tasks import VALID_JOB_TYPES, create_sync_job, dispatch_sync_job

sync_control_bp = Blueprint("sync_control_bp", __name__)


def get_dash_conn():
    return connect_dash(connect_timeout=15)


def get_cha_conn():
    return connect_cha(connect_timeout=15)


@sync_control_bp.route("/overview", methods=["GET"])
def get_sync_overview():
    """
    Returns executive summary of sync health, target CityHangaround metadata,
    preflight gate status, local tracked counts, and active protection locks.
    """
    try:
        dash_conn = get_dash_conn()
        ensure_sync_target_schema(dash_conn)
        dash_cur = dash_conn.cursor(cursor_factory=RealDictCursor)

        # 1. Local tracked listings in synced_pages
        dash_cur.execute(
            """
            SELECT
                COUNT(*) as total_tracked,
                COUNT(CASE WHEN is_manually_edited = TRUE THEN 1 END) as locked_user_edits,
                COUNT(CASE WHEN claim_status = TRUE THEN 1 END) as claimed_count,
                COUNT(CASE WHEN protection_status = 'PROTECTED_AUTO_SYNC' THEN 1 END) as auto_sync_protected
            FROM gold_mart.synced_pages;
            """
        )
        synced_stats = dash_cur.fetchone()

        # 1b. Local tracked catalog products in synced_catalog_items
        dash_cur.execute("SELECT COUNT(*) as total_tracked_products FROM gold_mart.synced_catalog_items;")
        synced_prod_row = dash_cur.fetchone()
        total_tracked_products = synced_prod_row["total_tracked_products"] if synced_prod_row else 0

        # 2. Staged pending approval + breakdown
        dash_cur.execute(
            """
            SELECT
                COUNT(*) as total_staged,
                COUNT(CASE WHEN validation_status = 'VALID' THEN 1 END) as valid_staged,
                COUNT(CASE WHEN validation_status != 'VALID' THEN 1 END) as quarantined_staged,
                COUNT(CASE WHEN validation_status = 'PLACEHOLDER_NA_DETECTED' THEN 1 END) as na_blocked_count,
                COUNT(CASE WHEN validation_status = 'MISSING_REQUIRED_FIELD' THEN 1 END) as missing_required_count
            FROM gold_mart.staged_pages;
            """
        )
        staged_stats = dash_cur.fetchone()

        # 3. Dead letter errors
        dash_cur.execute("SELECT COUNT(*) as error_count FROM gold_mart.sync_error_log;")
        error_count = dash_cur.fetchone()["error_count"]

        # 4. Canonical readiness snapshot + affiliate tracked + CHA mirror
        dash_cur.execute(
            """
            SELECT payload FROM gold_mart.readiness_matrix_snapshot
            ORDER BY snapshot_id DESC LIMIT 1;
            """
        )
        snap_row = dash_cur.fetchone()
        snap_payload = snap_row["payload"] if snap_row and isinstance(snap_row.get("payload"), dict) else {}
        lsum = snap_payload.get("listing_summary") or {}
        psum = snap_payload.get("product_summary") or {}

        dash_cur.execute(
            """
            SELECT COUNT(*) FILTER (WHERE stage = 'SYNCED') AS synced_aff
            FROM gold_mart.synced_affiliate_products;
            """
        )
        aff_row = dash_cur.fetchone()
        synced_affiliate_products = int((aff_row or {}).get("synced_aff") or 0)

        dash_cur.execute("SELECT COUNT(*) AS cnt FROM ref_cha.existing_pages;")
        cha_existing_mirrored = int((dash_cur.fetchone() or {}).get("cnt") or 0)

        target_gate = get_target_gate_state(dash_conn)
        dash_conn.close()

        # 5. CityHangaround live health check
        cha_online = False
        cha_total_pages = None
        cha_total_catalog_items = None
        cha_total_affiliate_products = None
        cha_error = None
        try:
            cha_conn = connect_cha(connect_timeout=8)
            cha_cur = cha_conn.cursor()
            cha_cur.execute("SELECT COUNT(*) FROM public.pages;")
            cha_total_pages = cha_cur.fetchone()[0]
            cha_cur.execute("SELECT COUNT(*) FROM public.catalog_items;")
            cha_total_catalog_items = cha_cur.fetchone()[0]
            cha_cur.execute("SELECT COUNT(*) FROM public.affiliate_products;")
            cha_total_affiliate_products = cha_cur.fetchone()[0]
            cha_online = True
            cha_conn.close()
        except Exception as exc:
            cha_online = False
            cha_error = str(exc)

        rep = target_gate.get("report") or {}
        return jsonify(
            {
                "status": "success",
                "data": {
                    "approval_required": True,
                    "auto_sync_enabled": False,
                    "guardrails_active": True,
                    "dash_database_online": True,
                    "cha_database_online": cha_online,
                    "cha_connection_error": cha_error,
                    "cha_total_pages": cha_total_pages,
                    "cha_total_catalog_items": cha_total_catalog_items,
                    "cha_total_affiliate_products": cha_total_affiliate_products,
                    "zero_affiliate_warning": cha_total_affiliate_products == 0,
                    "cha_existing_pages_mirrored": cha_existing_mirrored,
                    "default_admin_email": "cityhangaround@gmail.com",
                    "default_admin_user_id": 1,
                    "cha_target": {
                        "target_signature": target_gate.get("target_signature"),
                        "target_label": target_gate.get("target_label"),
                        "env_tier": target_gate.get("env_tier"),
                        "host": target_gate.get("host"),
                        "port": target_gate.get("port"),
                        "db_name": target_gate.get("db_name"),
                        "preflight_passed": target_gate.get("preflight_passed", False),
                        "repair_required": target_gate.get("repair_required", True),
                        "last_preflight_at": target_gate.get("last_preflight_at"),
                        "last_repaired_at": target_gate.get("last_repaired_at"),
                        "last_reconciled_at": target_gate.get("last_reconciled_at"),
                        "blocking_reasons": rep.get("blocking_reasons") or [],
                        "warnings": rep.get("warnings") or [],
                        "location_gaps": rep.get("location_gaps") or {},
                        "bridge_and_category_gaps": rep.get("bridge_and_category_gaps") or {},
                        "tracking_drift": rep.get("tracking_drift") or {},
                    },
                    "total_tracked": synced_stats["total_tracked"] if synced_stats else 0,
                    "total_tracked_products": total_tracked_products,
                    "synced_affiliate_products": synced_affiliate_products,
                    "canonical_listings_total": lsum.get("canonical_listing_master"),
                    "loc_verified_listings": lsum.get("loc_verified_complete"),
                    "sync_ready_listings": lsum.get("sync_ready_full"),
                    "sync_ready_unsynced_listings": lsum.get("sync_ready_unsynced"),
                    "total_products": psum.get("total_products"),
                    "sync_ready_products": psum.get("sync_ready_full"),
                    "unsynced_ready_bridged_products": psum.get("unsynced_ready_bridged"),
                    "locked_by_user_edits": synced_stats["locked_user_edits"] if synced_stats else 0,
                    "claimed_count": synced_stats["claimed_count"] if synced_stats else 0,
                    "auto_sync_protected": synced_stats["auto_sync_protected"] if synced_stats else 0,
                    "staged_pages_count": staged_stats["total_staged"] if staged_stats else 0,
                    "valid_staged_count": staged_stats["valid_staged"] if staged_stats else 0,
                    "quarantined_staged_count": staged_stats["quarantined_staged"] if staged_stats else 0,
                    "na_blocked_count": staged_stats["na_blocked_count"] if staged_stats else 0,
                    "missing_required_count": staged_stats["missing_required_count"] if staged_stats else 0,
                    "dead_letter_error_count": error_count,
                    "last_checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                },
            }
        )
    except psycopg2.OperationalError:
        return jsonify(
            {
                "status": "degraded",
                "message": "Database offline or unreachable.",
                "data": {
                    "approval_required": True,
                    "auto_sync_enabled": False,
                    "guardrails_active": True,
                    "dash_database_online": False,
                    "cha_database_online": False,
                    "cha_target": describe_target(get_cha_url()),
                    "cha_total_pages": None,
                    "cha_total_catalog_items": None,
                    "cha_total_affiliate_products": None,
                    "total_tracked": None,
                    "total_tracked_products": None,
                    "staged_pages_count": None,
                    "valid_staged_count": None,
                    "quarantined_staged_count": None,
                    "dead_letter_error_count": None,
                    "last_checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "note": "Database unreachable: live sync statistics paused.",
                },
            }
        ), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/preflight", methods=["POST"])
def run_target_preflight():
    """Step 1 Gate: Read-only audit of Target CHA locations, category bridges, hygiene & tracking drift."""
    try:
        report = run_cha_preflight()
        return jsonify({"status": "success", "data": report}), 200
    except psycopg2.OperationalError as exc:
        return jsonify({"status": "degraded", "message": f"Target DB unreachable: {exc}"}), 503
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/repair-prereqs", methods=["POST"])
def trigger_repair_prereqs():
    """Step 2 Gate: Repair missing Target CHA locations/bridges/hygiene & reconcile testpostgrey tracking."""
    body = request.get_json(silent=True) or {}
    if body.get("confirm_text", "") != "APPROVE_SYNC_BATCH":
        return jsonify(
            {
                "status": "error",
                "message": "Confirmation text 'APPROVE_SYNC_BATCH' is required before modifying Target CHA prerequisites.",
            }
        ), 400

    approved_by = str(body.get("approved_by") or "Admin")[:150]
    try:
        dash_conn = get_dash_conn()
        try:
            job_id = create_sync_job(
                dash_conn,
                job_type="REPAIR_CHA_PREREQS",
                requested_limit=0,
                started_by=approved_by,
                chunk_size=100,
            )
        finally:
            dash_conn.close()
        mode = dispatch_sync_job(job_id)
        return jsonify(
            {
                "status": "success",
                "message": "Target CHA location/bridge repair & reconciliation job started.",
                "data": {"job_id": job_id, "job_type": "REPAIR_CHA_PREREQS", "dispatch": mode},
            }
        ), 202
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 409
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "message": "Database unreachable."}), 503
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/jobs/start", methods=["POST"])
def start_sync_job():
    """Launch an async live sync job for LISTINGS, CATALOG_PRODUCTS, or AFFILIATE_PRODUCTS."""
    body = request.get_json(silent=True) or {}
    if body.get("confirm_text", "") != "APPROVE_SYNC_BATCH":
        return jsonify(
            {
                "status": "error",
                "message": "Confirmation text 'APPROVE_SYNC_BATCH' is required. Direct sync is blocked.",
            }
        ), 400

    job_type = str(body.get("job_type") or "").strip().upper()
    if job_type not in (VALID_JOB_TYPES - {"REPAIR_CHA_PREREQS"}):
        return jsonify(
            {
                "status": "error",
                "message": "job_type must be LISTINGS, CATALOG_PRODUCTS, or AFFILIATE_PRODUCTS.",
            }
        ), 400

    try:
        limit = max(1, min(int(body.get("limit") or 200), 500000))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid batch limit."}), 400

    approved_by = str(body.get("approved_by") or "Admin")[:150]
    try:
        dash_conn = get_dash_conn()
        try:
            gate = get_target_gate_state(dash_conn)
            if not gate.get("preflight_passed"):
                reasons = (gate.get("report") or {}).get("blocking_reasons") or ["Run Step 1 Preflight Audit first."]
                return jsonify(
                    {
                        "status": "error",
                        "message": "Target CHA Preflight has not passed. Fix gaps before syncing.",
                        "data": {"blocking_reasons": reasons, "target": gate.get("target_label")},
                    }
                ), 409

            chunk_size = 100 if job_type == "LISTINGS" else (1000 if job_type == "CATALOG_PRODUCTS" else 50)
            job_id = create_sync_job(
                dash_conn,
                job_type=job_type,
                requested_limit=limit,
                started_by=approved_by,
                chunk_size=chunk_size,
            )
        finally:
            dash_conn.close()

        mode = dispatch_sync_job(job_id)
        return jsonify(
            {
                "status": "success",
                "message": f"Started {job_type} sync job for up to {limit:,} records.",
                "data": {"job_id": job_id, "job_type": job_type, "limit": limit, "dispatch": mode},
            }
        ), 202
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 409
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "message": "Database unreachable."}), 503
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/jobs", methods=["GET"])
def list_sync_jobs():
    """List latest sync jobs and active count for live UI progress polling."""
    limit = max(1, min(int(request.args.get("limit", 20)), 100))
    try:
        conn = get_dash_conn()
        ensure_sync_target_schema(conn)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT job_id, job_type, target_signature, target_label, status,
                   requested_limit, chunk_size, total_candidates, processed,
                   synced, failed, skipped, catalog_promoted, progress_pct,
                   current_phase, cancel_requested, last_message, error_summary,
                   metrics_json, started_by, created_at, started_at, finished_at, updated_at
            FROM gold_mart.sync_jobs
            ORDER BY created_at DESC
            LIMIT %s;
            """,
            (limit,),
        )
        rows = cur.fetchall()
        conn.close()
        active_count = sum(1 for r in rows if r["status"] in ("QUEUED", "RUNNING", "STOPPING"))
        return jsonify({"status": "success", "data": {"items": rows, "active_count": active_count}}), 200
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": {"items": [], "active_count": 0}}), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/jobs/<job_id>", methods=["GET"])
def get_sync_job(job_id: str):
    """Return single job progress snapshot."""
    try:
        conn = get_dash_conn()
        ensure_sync_target_schema(conn)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM gold_mart.sync_jobs WHERE job_id = %s;", (job_id,))
        row = cur.fetchone()
        conn.close()
        if not row:
            return jsonify({"status": "error", "message": "Job not found."}), 404
        return jsonify({"status": "success", "data": row}), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def cancel_sync_job(job_id: str):
    """Request safe stop between chunks for a queued/running job."""
    try:
        conn = get_dash_conn()
        ensure_sync_target_schema(conn)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            UPDATE gold_mart.sync_jobs
            SET cancel_requested = TRUE,
                status = CASE WHEN status = 'QUEUED' THEN 'STOPPED'
                              WHEN status = 'RUNNING' THEN 'STOPPING'
                              ELSE status END,
                updated_at = NOW()
            WHERE job_id = %s
            RETURNING job_id, status, cancel_requested;
            """,
            (job_id,),
        )
        row = cur.fetchone()
        conn.commit()
        conn.close()
        if not row:
            return jsonify({"status": "error", "message": "Job not found."}), 404
        return jsonify({"status": "success", "data": row}), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@sync_control_bp.route("/staged", methods=["GET"])
def get_staged_pages():
    """Returns paginated preview of staged records awaiting approval."""
    limit = int(request.args.get("limit", 50))
    offset = int(request.args.get("offset", 0))
    status_filter = request.args.get("status", "ALL")

    try:
        conn = get_dash_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        query = """
            SELECT
                staged_id, source_id, db_primary_id, title, item_slug,
                category_name, postal_code, phone_number, validation_status,
                validation_notes, sync_status, staged_at
            FROM gold_mart.staged_pages
        """
        params = []
        if status_filter != "ALL":
            query += " WHERE validation_status = %s"
            params.append(status_filter)
        query += " ORDER BY staged_id LIMIT %s OFFSET %s;"
        params.extend([limit, offset])

        cur.execute(query, tuple(params))
        rows = cur.fetchall()

        if status_filter != "ALL":
            cur.execute("SELECT COUNT(*) as cnt FROM gold_mart.staged_pages WHERE validation_status = %s;", (status_filter,))
        else:
            cur.execute("SELECT COUNT(*) as cnt FROM gold_mart.staged_pages;")
        total_count = cur.fetchone()["cnt"]
        conn.close()

        return jsonify(
            {
                "status": "success",
                "data": {"items": rows, "total": total_count, "limit": limit, "offset": offset},
            }
        )
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": {"items": [], "total": 0, "limit": limit, "offset": offset}}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/alerts", methods=["GET"])
def get_sync_alerts():
    """Returns reverse sync alerts when vendor edits or claims occur on CityHangaround."""
    try:
        conn = get_dash_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                log_id, cha_page_id, source_id, event_type,
                field_name, old_value, new_value, detected_at, acknowledged
            FROM gold_mart.reverse_sync_audit_log
            ORDER BY log_id DESC
            LIMIT 50;
            """
        )
        alerts = cur.fetchall()
        conn.close()
        return jsonify({"status": "success", "data": alerts})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": []}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/logs", methods=["GET"])
def get_sync_logs():
    """Returns audit log of all batch runs from sync_ledger."""
    try:
        conn = get_dash_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                batch_id, batch_name, target_table, total_staged,
                total_valid, total_synced, total_failed, status,
                started_at, finished_at, summary_json
            FROM gold_mart.sync_ledger
            ORDER BY batch_id DESC
            LIMIT 25;
            """
        )
        logs = cur.fetchall()
        conn.close()
        return jsonify({"status": "success", "data": logs})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": []}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/tracked-listings", methods=["GET"])
def get_tracked_listings():
    """Returns list of currently synced listings and their lock state."""
    try:
        conn = get_dash_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                sync_id, source_id, cha_page_id, title, item_slug,
                category_id, user_id,
                CASE WHEN user_id = 1 THEN 'cityhangaround@gmail.com'
                     WHEN user_id = 888 THEN 'ankit@gmail.com'
                     ELSE 'user:' || COALESCE(user_id::text, 'unknown')
                END AS user_email,
                claim_status, ownership_status,
                is_manually_edited, locked_fields, protection_status,
                last_pushed_at, last_cha_updated_at, sync_direction
            FROM gold_mart.synced_pages
            ORDER BY sync_id DESC
            LIMIT 200;
            """
        )
        listings = cur.fetchall()
        conn.close()
        return jsonify({"status": "success", "data": listings})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": []}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/tracked-products", methods=["GET"])
def get_tracked_products():
    """Returns recently synced catalog products from gold_mart.synced_catalog_items."""
    limit = max(1, min(int(request.args.get("limit", 100)), 500))
    offset = max(0, int(request.args.get("offset", 0)))
    try:
        conn = get_dash_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                sync_id, source_product_id, cha_catalog_item_id, type, name_key,
                slug, category_id, subcategory_id, status, last_synced_at
            FROM gold_mart.synced_catalog_items
            ORDER BY sync_id DESC
            LIMIT %s OFFSET %s;
            """,
            (limit, offset),
        )
        products = cur.fetchall()
        cur.execute("SELECT COUNT(*) as cnt FROM gold_mart.synced_catalog_items;")
        total = cur.fetchone()["cnt"]
        conn.close()
        return jsonify({"status": "success", "data": {"items": products, "total": total, "limit": limit, "offset": offset}})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "data": {"items": [], "total": 0, "limit": limit, "offset": offset}}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/approve-batch", methods=["POST"])
def approve_and_execute_batch():
    """
    STRICT APPROVAL GATEWAY:
    No sync to CityHangaround can ever run without an explicit POST call with approval token.
    """
    body = request.get_json(silent=True) or {}
    confirm_text = body.get("confirm_text", "")
    approved_by = body.get("approved_by", "Admin")

    if confirm_text != "APPROVE_SYNC_BATCH":
        return jsonify(
            {
                "status": "error",
                "message": "Confirmation text 'APPROVE_SYNC_BATCH' is required. Direct sync is blocked.",
            }
        ), 400

    try:
        from two_way_sync import pull_two_way_reverse_sync, push_forward_sync_batch

        batch_size = int(body.get("batch_size", 100))
        target_user = int(body.get("user_id", 1))

        push_result = push_forward_sync_batch(limit=batch_size, user_id=target_user)
        reverse_updates = pull_two_way_reverse_sync()

        return jsonify(
            {
                "status": "success",
                "message": f"Sync batch approved by {approved_by}. {push_result.get('synced', 0)} listings synced cleanly with active anti-overwrite safeguards.",
                "data": {
                    "approved_by": approved_by,
                    "approved_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "batch_result": push_result,
                    "reverse_updates_count": len(reverse_updates),
                },
            }
        )
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "message": "Database unreachable."}), 503
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/affiliate-status", methods=["GET"])
def get_affiliate_sync_status():
    """Return Track E2 stage-wise counts and live CityHangaround affiliate totals."""
    try:
        from services.affiliate_cha_sync import get_affiliate_sync_progress

        return jsonify({"status": "success", "data": get_affiliate_sync_progress()})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "message": "Database unreachable."}), 503
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@sync_control_bp.route("/affiliate-sync", methods=["POST"])
def execute_affiliate_sync():
    """Run Track E2 affiliate sync (defaults to dry_run=True; live requires APPROVE_SYNC_BATCH)."""
    body = request.get_json(silent=True) or {}
    dry_run = bool(body.get("dry_run", True))
    limit = int(body.get("limit", 100))

    if not dry_run and body.get("confirm_text", "") != "APPROVE_SYNC_BATCH":
        return jsonify(
            {
                "status": "error",
                "message": "Confirmation text 'APPROVE_SYNC_BATCH' is required when dry_run=false.",
            }
        ), 400

    try:
        from services.affiliate_cha_sync import (
            pull_affiliate_reverse_sync,
            push_affiliate_products_to_cha,
        )

        push_res = push_affiliate_products_to_cha(
            limit=limit, dry_run=dry_run, verify_target_catalog=(not dry_run)
        )
        reverse_res = pull_affiliate_reverse_sync(limit=limit, dry_run=dry_run)
        return jsonify({"status": "success", "data": {"push": push_res, "reverse": reverse_res}})
    except psycopg2.OperationalError:
        return jsonify({"status": "degraded", "message": "Database unreachable."}), 503
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500
