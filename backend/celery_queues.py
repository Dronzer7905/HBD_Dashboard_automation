"""BG-1.1 routing shared by publishers and workers; no app/config imports."""
from kombu import Exchange, Queue


# Four workload queues plus the historical queue retained for old messages/producers.
QUEUE_NAMES = ('fast_news', 'quick_commerce', 'heavy_ingestion', 'default', 'celery')
TASK_ROUTES = {
    'tasks.commerce.*': {'queue': 'default'},
    'tasks.news.*': {'queue': 'fast_news'},
    'tasks.products_task.*': {'queue': 'quick_commerce'},
    'tasks.gdrive_task.*': {'queue': 'heavy_ingestion'},
    'tasks.bulk_ingest.*': {'queue': 'heavy_ingestion'},
    'tasks.cleanup.*': {'queue': 'default'},
    # Match registered names, not just their Python package paths.
    'tasks.products.*': {'queue': 'quick_commerce'},
    'tasks.gdrive.refresh_stats': {'queue': 'default'},
    'tasks.gdrive.*': {'queue': 'heavy_ingestion'},
    'tasks.auto_clean_pipeline.*': {'queue': 'default'},
    'tasks.sync.*': {'queue': 'default'},
}


def configure_task_queues(app):
    """Apply required routes first, retaining unrelated queues and routers."""
    existing_routes = app.conf.task_routes or ()
    if not isinstance(existing_routes, (tuple, list)):
        existing_routes = (existing_routes,)
    queues = {queue.name: queue for queue in (app.conf.task_queues or ())}
    queues.update({name: Queue(name, Exchange(name, type='direct'), routing_key=name)
                   for name in QUEUE_NAMES})
    app.conf.update(
        task_default_queue='default',
        task_default_exchange='default',
        task_default_routing_key='default',
        task_queues=tuple(queues.values()),
        task_routes=(TASK_ROUTES, *existing_routes),
    )


def monitored_queue_names(app):
    """Include required queues, legacy backlog and any deployment-specific queues."""
    names = set(QUEUE_NAMES)
    names.add(app.conf.task_default_queue or 'celery')
    names.update(queue.name for queue in (getattr(app.conf, 'task_queues', None) or ()))
    return tuple(sorted(names))
