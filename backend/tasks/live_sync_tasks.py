"""DB-persisted async sync job runner (Celery primary + subprocess fallback)."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import uuid
from typing import Any, Dict, Optional

from celery_app import celery
from services.affiliate_cha_sync import push_affiliate_products_to_cha
from services.cha_live_preflight_service import (
    ensure_sync_target_schema,
    repair_and_reconcile_live_cha,
    run_cha_preflight,
)
from services.db_dsn import connect_cha, connect_dash, describe_target, get_cha_url
from sync_approved_batch import refresh_post_sync_views, sync_listings, sync_products

VALID_JOB_TYPES = {
    "REPAIR_CHA_PREREQS",
    "LISTINGS",
    "CATALOG_PRODUCTS",
    "AFFILIATE_PRODUCTS",
}


def create_sync_job(
    dash_conn,
    job_type: str,
    requested_limit: int = 0,
    started_by: str = "Admin",
    chunk_size: int = 100,
    target_info: Optional[Dict[str, Any]] = None,
) -> str:
    """Create a QUEUED job row in gold_mart.sync_jobs after guarding against duplicate active lanes."""
    jtype = str(job_type or "").strip().upper()
    if jtype not in VALID_JOB_TYPES:
        raise ValueError(f"Unsupported job_type: {job_type}")

    ensure_sync_target_schema(dash_conn)
    target = target_info or describe_target(get_cha_url())
    job_id = str(uuid.uuid4())

    with dash_conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_id, status
            FROM gold_mart.sync_jobs
            WHERE job_type = %s
              AND status IN ('QUEUED', 'RUNNING', 'STOPPING')
            LIMIT 1;
            """,
            (jtype,),
        )
        active = cur.fetchone()
        if active:
            raise ValueError(f"{jtype} already has an active job ({active[0]}: {active[1]}).")

        cur.execute(
            """
            INSERT INTO gold_mart.sync_jobs (
                job_id, job_type, target_signature, target_label, status,
                requested_limit, chunk_size, total_candidates, current_phase,
                last_message, started_by, created_at, updated_at
            ) VALUES (
                %s, %s, %s, %s, 'QUEUED',
                %s, %s, %s, %s,
                %s, %s, NOW(), NOW()
            );
            """,
            (
                job_id,
                jtype,
                target["target_signature"],
                target["target_label"],
                int(requested_limit),
                int(chunk_size),
                int(requested_limit),
                f"Queued {jtype}",
                f"Queued for execution against {target['target_label']}",
                str(started_by or "Admin")[:150],
            ),
        )
    dash_conn.commit()
    return job_id


def _update_job(dash_conn, job_id: str, **fields) -> None:
    if not fields:
        return
    sets = []
    vals = []
    for k, v in fields.items():
        if k in {"error_summary", "metrics_json"}:
            sets.append(f"{k} = %s::jsonb")
            vals.append(json.dumps(v, default=str))
        else:
            sets.append(f"{k} = %s")
            vals.append(v)
    sets.append("updated_at = NOW()")
    vals.append(job_id)
    with dash_conn.cursor() as cur:
        cur.execute(f"UPDATE gold_mart.sync_jobs SET {', '.join(sets)} WHERE job_id = %s;", tuple(vals))
    dash_conn.commit()


def _check_cancel_requested(dash_conn, job_id: str) -> bool:
    try:
        with dash_conn.cursor() as cur:
            cur.execute("SELECT cancel_requested FROM gold_mart.sync_jobs WHERE job_id = %s;", (job_id,))
            row = cur.fetchone()
            return bool(row and row[0])
    except Exception:
        return False


def run_sync_job_by_id(job_id: str) -> Dict[str, Any]:
    """Execute one persisted sync_jobs row end-to-end with chunked progress updates."""
    dash_conn = connect_dash(connect_timeout=25)
    dash_conn.autocommit = False

    try:
        ensure_sync_target_schema(dash_conn)
        with dash_conn.cursor() as cur:
            cur.execute(
                """
                SELECT job_type, requested_limit, chunk_size, target_signature
                FROM gold_mart.sync_jobs
                WHERE job_id = %s;
                """,
                (job_id,),
            )
            row = cur.fetchone()
            if not row:
                raise RuntimeError(f"Job {job_id} not found in gold_mart.sync_jobs.")
            job_type, requested_limit, chunk_size, target_sig = row

        _update_job(
            dash_conn,
            job_id,
            status="RUNNING",
            started_at=datetime.datetime.now(datetime.timezone.utc),
            current_phase=f"Starting {job_type}",
            progress_pct=2,
        )

        if job_type == "REPAIR_CHA_PREREQS":
            def repair_cb(phase: str, pct: int, stats: Dict[str, Any]):
                _update_job(
                    dash_conn,
                    job_id,
                    current_phase=phase[:255],
                    progress_pct=pct,
                    metrics_json=stats,
                )

            res = repair_and_reconcile_live_cha(apply=True, progress_cb=repair_cb)
            post_passed = bool((res.get("post_report") or {}).get("preflight_passed"))
            _update_job(
                dash_conn,
                job_id,
                status="COMPLETED" if post_passed else "COMPLETED_WITH_ERRORS",
                progress_pct=100,
                current_phase="Repair & Reconciliation Complete",
                last_message="Target CHA locations, bridges, and tracking reconciled.",
                metrics_json=res,
                finished_at=datetime.datetime.now(datetime.timezone.utc),
            )
            return res

        cha_conn = connect_cha(connect_timeout=25)
        cha_conn.autocommit = False
        try:
            def progress_cb(stats: Dict[str, Any]):
                tot = max(int(stats.get("total_candidates") or requested_limit or 1), 1)
                proc = int(stats.get("processed") or 0)
                pct = min(96.0, round((proc / tot) * 95.0, 2))
                _update_job(
                    dash_conn,
                    job_id,
                    total_candidates=tot,
                    processed=proc,
                    synced=int(stats.get("synced") or 0),
                    failed=int(stats.get("failed") or 0),
                    skipped=int(stats.get("skipped") or 0),
                    catalog_promoted=int(stats.get("catalog_promoted") or 0),
                    progress_pct=pct,
                    current_phase=f"Syncing {job_type} ({proc:,}/{tot:,})",
                )

            def cancel_check() -> bool:
                return _check_cancel_requested(dash_conn, job_id)

            if job_type == "LISTINGS":
                res = sync_listings(
                    dash_conn,
                    cha_conn,
                    limit=int(requested_limit or 200),
                    admin_user_id=1,
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                    chunk_size=max(25, min(int(chunk_size or 100), 250)),
                )
            elif job_type == "CATALOG_PRODUCTS":
                res = sync_products(
                    dash_conn,
                    cha_conn,
                    limit=int(requested_limit or 1000),
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                    chunk_size=max(100, min(int(chunk_size or 1000), 2000)),
                )
            elif job_type == "AFFILIATE_PRODUCTS":
                res = push_affiliate_products_to_cha(
                    limit=int(requested_limit or 100),
                    dry_run=False,
                    dash_conn=dash_conn,
                    cha_conn=cha_conn,
                    verify_target_catalog=True,
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                )
            else:
                raise ValueError(f"Unsupported job_type: {job_type}")

            _update_job(dash_conn, job_id, current_phase="Refreshing Dashboard Snapshot", progress_pct=98)
            refresh_post_sync_views(dash_conn)
            run_cha_preflight()

            stopped = bool(res.get("stopped"))
            failed_n = int(res.get("failed") or 0)
            synced_n = int(res.get("synced") or 0)
            final_status = "STOPPED" if stopped else ("COMPLETED" if failed_n == 0 else "COMPLETED_WITH_ERRORS")
            _update_job(
                dash_conn,
                job_id,
                status=final_status,
                processed=synced_n + failed_n,
                synced=synced_n,
                failed=failed_n,
                skipped=int(res.get("skipped") or res.get("rejected_count") or 0),
                catalog_promoted=int(res.get("catalog_promoted") or 0),
                progress_pct=100,
                current_phase=f"{job_type} {final_status}",
                last_message=f"Synced {synced_n:,} rows ({failed_n} failed).",
                metrics_json=res,
                error_summary=res.get("errors") or None,
                finished_at=datetime.datetime.now(datetime.timezone.utc),
            )
            return res
        finally:
            cha_conn.close()
    except Exception as exc:
        try:
            _update_job(
                dash_conn,
                job_id,
                status="FAILED",
                current_phase="Failed",
                last_message=str(exc)[:500],
                error_summary={"error": str(exc)},
                finished_at=datetime.datetime.now(datetime.timezone.utc),
            )
        except Exception:
            pass
        raise
    finally:
        dash_conn.close()


@celery.task(name="tasks.sync.execute_live_sync_job")
def execute_live_sync_job(job_id: str) -> Dict[str, Any]:
    return run_sync_job_by_id(job_id)


def _celery_worker_available() -> bool:
    broker = os.getenv("CELERY_BROKER_URL") or os.getenv("REDIS_URL")
    if not broker:
        return False
    try:
        import redis
        client = redis.Redis.from_url(broker, socket_connect_timeout=1.0, socket_timeout=1.0)
        if not client.ping():
            return False
        pong = celery.control.ping(timeout=1.0)
        return bool(pong)
    except Exception:
        return False


def dispatch_sync_job(job_id: str) -> str:
    """Enqueue sync job via Celery if Redis/worker is up, else launch detached Python worker."""
    if _celery_worker_available():
        try:
            execute_live_sync_job.delay(job_id)
            return "celery"
        except Exception:
            pass

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    subprocess.Popen(
        [sys.executable, "-m", "tasks.live_sync_tasks", "--job-id", job_id],
        cwd=backend_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
    )
    return "subprocess"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Execute a persisted gold_mart.sync_jobs task.")
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args()
    print(json.dumps(run_sync_job_by_id(args.job_id), default=str, indent=2))
