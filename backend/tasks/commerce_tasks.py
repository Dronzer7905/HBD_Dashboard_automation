"""Managed commerce jobs. All schedules remain disabled until admin activation."""
import os
import uuid

from celery import shared_task

from services.commerce_registry import RUN_TASK, TICK_TASK
from services.commerce_runtime import supervise
from services.commerce_service import dispatch_due, store_for
from services.commerce_store import enabled


def settings():
    # Read once per task so an API process is not imported in a Celery worker.
    from dotenv import load_dotenv
    from pathlib import Path
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
    return dict(os.environ)


def enqueue_legacy(platform, values):
    """Old task names remain routable but use the same managed execution path."""
    from services.commerce_service import gate, trigger
    from services.commerce_child import database_engine
    from services.commerce_storage import readiness_for
    from services.ingestion_monitoring import dispatch
    config = settings()
    gate(config)
    store, engine = store_for(config), database_engine(config)
    try:
        return trigger(platform, {'arguments': values}, 'legacy-task', config, store, dispatch,
                       readiness_for(engine, config))
    finally:
        store.client.close()
        engine.dispose()


@shared_task(name=TICK_TASK, ignore_result=True)
def dispatch_commerce_schedules():
    config = settings()
    if not enabled(config):
        return {'enabled': False}
    from services.commerce_child import database_engine
    from services.commerce_storage import readiness_for
    from services.ingestion_monitoring import dispatch
    store = store_for(config)
    engine = database_engine(config)
    try:
        return dispatch_due(config, store, dispatch, readiness_for(engine, config))
    finally:
        store.client.close()
        engine.dispose()


@shared_task(bind=True, name=RUN_TASK, ignore_result=False, acks_late=True, reject_on_worker_lost=True, max_retries=None)
def run_commerce_scraper(self, run_id):
    config = settings()
    store = store_for(config)
    owner = uuid.uuid4().hex
    try:
        maximum = max(1, min(int(config.get('HBD_COMMERCE_MAX_PARALLEL', 1)), 4))
        # A queued run cancelled before this delivery cannot acquire ownership.
        run = store.claim(run_id, owner, maximum)
        if not run:
            return {'status': 'duplicate_or_stopped', 'run_id': run_id}
        if run.get('capacity_full'):
            raise self.retry(countdown=30)
        if not enabled(config):
            return store.finish(run_id, owner, 'STOPPED', 'Live scraper execution is disabled')
        state, reason = supervise(run, owner, store, config)
        return store.finish(run_id, owner, state, reason)
    finally:
        store.client.close()
