"""Commerce admin operations and schedule dispatch; no scraper imports."""
from datetime import datetime, timezone

from services.commerce_registry import IST, PLATFORMS, QUEUE, RUN_TASK, next_run
from services.commerce_store import CommerceStore, QUEUE_SECONDS, connection, enabled
from services.ingestion_storage import IngestionError


def store_for(settings):
    return CommerceStore(connection(settings), queue_seconds=settings.get('HBD_COMMERCE_QUEUE_SECONDS', QUEUE_SECONDS))


def gate(settings):
    if not enabled(settings):
        raise IngestionError('Live scraper execution is disabled by deployment configuration', 503, 'scraping_disabled')


def publish(store, run, dispatch):
    if not run or run.get('existing'):
        return run
    try:
        dispatch(RUN_TASK, kwargs={'run_id': run['run_id']}, task_id=run['run_id'], queue=QUEUE)
    except Exception:
        # Publication may have reached the broker. Reuse the run ID on recovery.
        store.published(run['run_id'], False)
        return dict(run, publication_confirmed=False)
    store.published(run['run_id'], True)
    return dict(run, publication_confirmed=True)


def trigger(platform, body, actor, settings, store, dispatch, readiness):
    gate(settings)
    if not isinstance(body, dict) or body.keys() - {'arguments'}:
        raise IngestionError('Use an arguments object for a manual run')
    status = readiness(platform)
    if not status['ready']:
        raise IngestionError(status['reason'], 503, 'scraper_not_ready')
    store.reconcile(platform)
    values = body.get('arguments', store.schedule(platform)['arguments'])
    run = store.reserve(platform, values, actor)
    return publish(store, run, dispatch)


def update_schedule(platform, body, settings, store, readiness):
    if isinstance(body, dict) and body.get('enabled'):
        gate(settings)
        status = readiness(platform)
        if not status['ready']:
            raise IngestionError(status['reason'], 503, 'scraper_not_ready')
    return store.save_schedule(platform, body)


def dispatch_due(settings, store, dispatch, readiness, instant=None):
    if not enabled(settings):
        return {'enabled': False, 'queued': []}
    instant = instant or datetime.now(timezone.utc)
    local = instant.astimezone(IST)
    queued = []
    store.client.set(store.key('dispatcher'), instant.isoformat(), ex=90)
    for platform in PLATFORMS:
        active = store.reconcile(platform)
        if active:
            # Recover an unconfirmed publish or a lost worker with the same run ID.
            age = store.clock() - active.get('queued_epoch', active['created_epoch'])
            last = active.get('published_epoch')
            # A confirmed queued delivery may simply be waiting behind a long
            # collector. Republishing it each minute would create a growing backlog.
            if active['status'] == 'QUEUED' and age < store.queue_seconds and last is None:
                if readiness(platform)['ready']:
                    publish(store, active, dispatch)
            continue
        schedule = store.schedule(platform)
        # No surprise catch-up of old schedules. A due slot has a one-minute window.
        if (not schedule['enabled'] or local.weekday() not in schedule['days']
                or local.strftime('%H:%M') != schedule['time']):
            continue
        if not readiness(platform)['ready']:
            continue
        occurrence = local.strftime('%Y-%m-%dT%H:%M')
        run = store.reserve(platform, schedule['arguments'], 'scheduler',
                            occurrence=occurrence, revision=schedule['revision'])
        if run and not run.get('existing'):
            publish(store, run, dispatch)
            queued.append(run['run_id'])
    return {'enabled': True, 'queued': queued}


def snapshot(settings, store, readiness):
    scrapers = []
    for platform, spec in PLATFORMS.items():
        active = store.reconcile(platform)
        schedule = store.schedule(platform)
        history = store.history(platform, 10)
        scrapers.append(dict(id=platform, name=spec['name'], schedule=schedule,
            next_run=next_run(schedule) if enabled(settings) else None,
            readiness=readiness(platform), active_run=public_run(active),
            last_run=public_run(history[0]) if history else None,
            history=[public_run(run) for run in history],
            fields={name: list(kind) if isinstance(kind, tuple) else kind for name, kind in spec['fields'].items()},
            required=spec['required']))
    return dict(enabled=enabled(settings), timezone='Asia/Kolkata', scrapers=scrapers,
        dispatcher_heartbeat=store.client.get(store.key('dispatcher')),
        max_parallel=max(1, min(int(settings.get('HBD_COMMERCE_MAX_PARALLEL', 1)), 4)))


def public_run(record):
    if not record:
        return None
    # Internal lease tokens and filesystem details are never admin UI payloads.
    return {key: value for key, value in record.items()
            if key not in {'owner', 'created_epoch', 'queued_epoch', 'delivery_epoch', 'activity_epoch', 'heartbeat_epoch', 'published_epoch', 'checkpoint'}}
