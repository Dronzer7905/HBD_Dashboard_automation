import warnings
warnings.filterwarnings("ignore", message="urllib3.*charset_normalizer.*doesn't match")
warnings.filterwarnings("ignore", module="requests")

import sys

# Only patch for an explicitly selected gevent pool; keep the solo fallback usable.
if ('--pool=gevent' in sys.argv or '-Pgevent' in sys.argv or
        any(arg in ('-P', '--pool') and index + 1 < len(sys.argv) and
            sys.argv[index + 1] == 'gevent' for index, arg in enumerate(sys.argv))):
    from gevent import monkey
    monkey.patch_all()

    # Patch gevent hub IMMEDIATELY after monkey-patching so the pidbox greenlet
    # never prints its noisy TimeoutError traceback to stderr.
    try:
        import gevent
        _hub = gevent.get_hub()
        _not_err = _hub.NOT_ERROR
        import redis as _redis_mod
        for _exc in (TimeoutError, _redis_mod.exceptions.TimeoutError):
            if _exc not in _not_err:
                _not_err = _not_err + (_exc,)
        _hub.NOT_ERROR = _not_err
    except Exception:
        pass

import os
import re
import pathlib
import logging
import redis
import requests
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_ready, setup_logging
from celery_queues import configure_task_queues, monitored_queue_names
# ... (rest of imports)

celery = Celery("tasks")

# Custom Formatter to strip ANSI codes and format consistently
class LogFormatter(logging.Formatter):
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

    def format(self, record):
        record_copy = logging.makeLogRecord(record.__dict__)
        if isinstance(record_copy.msg, str):
            record_copy.msg = self.ansi_escape.sub('', record_copy.msg)
        record_copy.levelname = f"{record_copy.levelname:<8}"
        return super().format(record_copy)

# SECTION: Logging Configuration via Signal
# This ensures Celery doesn't override our logging config
@setup_logging.connect
def setup_celery_logging(**kwargs):
    # Setup logging to file (rotates daily)
    log_dir = pathlib.Path(__file__).parent / 'logs' / 'celery'
    log_dir.mkdir(parents=True, exist_ok=True)
    # Isolated workers must not rotate the same file concurrently.
    log_filename = log_dir / f"celery_{datetime.now().strftime('%Y-%m-%d')}_{os.getpid()}.log"

    # Define format: Date Time | Level | Logger | Message
    log_format = '%(asctime)s | %(levelname)s | %(name)-15s : %(message)s'

    file_handler = TimedRotatingFileHandler(str(log_filename), when='midnight', backupCount=14, encoding='utf-8')
    file_formatter = LogFormatter(log_format, datefmt='%Y-%m-%d %H:%M:%S')
    file_handler.setFormatter(file_formatter)
    file_handler.setLevel(logging.INFO)

    stream_handler = logging.StreamHandler()
    stream_formatter = logging.Formatter('[%(asctime)s] %(levelname)s %(name)s: %(message)s')
    stream_handler.setFormatter(stream_formatter)
    stream_handler.setLevel(logging.INFO)

    # Attach handlers to root logger to capture ALL logs (including libraries)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = [] # Clear existing handlers
    root_logger.addHandler(file_handler)
    root_logger.addHandler(stream_handler)
    
    # Explicitly setup celery specific loggers to propagate to root
    logging.getLogger('celery').setLevel(logging.INFO)
    logging.getLogger('celery').propagate = True
    
    # Silence Noisy Celery Internal Loggers
    # "Task received" logs come from here -> Set to WARNING to hide them
    logging.getLogger('celery.worker.strategy').setLevel(logging.WARNING) 
    # "Mingle: searching for neighbors" -> Set to WARNING
    logging.getLogger('celery.worker.consumer.mingle').setLevel(logging.WARNING)
    logging.getLogger('celery.worker.gossip').setLevel(logging.WARNING)
    logging.getLogger('celery.worker.control').setLevel(logging.WARNING)
    logging.getLogger('celery.worker.pidbox').setLevel(logging.CRITICAL)  # Silence pidbox timeout noise
    
    # Silence 'Task succeeded' default log
    logging.getLogger('celery.app.trace').setLevel(logging.WARNING)

# SECTION 2: Celery Worker - Full Optimized Config
celery.conf.update(
    broker_url = os.getenv("CELERY_BROKER_URL"),
    # Use DB 1 for results to separate them from the task queue (DB 0)
    result_backend = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    timezone='UTC',
    enable_utc=True,
    # Extreme Throughput Optimizations:
    worker_concurrency=8,             
    worker_prefetch_multiplier=1,      
    task_ignore_result=True,           
    task_acks_late=True,               
    task_reject_on_worker_lost=True,   
    result_expires=1200,                # Shorter duration for results
    # Redis Resilience (Windows Specific):
    broker_connection_retry_on_startup=True,
    broker_connection_retry=True,
    broker_transport_options={
        'visibility_timeout': 3600,
        'fanout_patterns': True,
        'fanout_prefix': True,
        'health_check_interval': 10,
        'socket_timeout': 120,
        'socket_connect_timeout': 120,
        'retry_on_timeout': True,
        'socket_keepalive': True,
    },
)
# Force concurrency to 4 to avoid socket exhaustion on Windows
celery.conf.worker_concurrency = 8

# SECTION 6: Periodic Stats Refresh Schedule
celery.conf.beat_schedule = {
    'refresh-stats-every-5-mins': {
        'task': 'tasks.gdrive.refresh_stats',
        'schedule': 300.0,
    },
    'refresh-top-cities-every-24-hours': {
        'task': 'tasks.refresh_top_cities.update_business_counts',
        'schedule': 86400.0,
    },
    'auto-sync-locations-daily': {
        'task': 'tasks.refresh_locations.sync_new_locations',
        'schedule': 86400.0,
    },
    'auto-clean-master-twice-weekly': {
        'task': 'tasks.auto_clean_pipeline.auto_clean_master_table',
        'schedule': crontab(minute=0, hour=1, day_of_week='0,4'), # Sundays and Thursdays at 1:00 AM
    },
    'auto-clean-product-twice-weekly': {
        'task': 'tasks.auto_clean_pipeline.auto_clean_product_master',
        'schedule': crontab(minute=0, hour=2, day_of_week='0,4'), # Sundays and Thursdays at 2:00 AM
    },
    'auto-route-tiers-twice-weekly': {
        'task': 'tasks.auto_clean_pipeline.auto_route_item_tiers',
        'schedule': crontab(minute=0, hour=3, day_of_week='0,4'), # Sundays and Thursdays at 3:00 AM
    },
}

celery.autodiscover_tasks(["tasks"])

# BG-1.1: four workload queues, with legacy celery messages still consumable.
configure_task_queues(celery)
import tasks.bulk_ingest

import tasks.listings_task.upload_asklaila_task
import tasks.listings_task.upload_atm_task
import tasks.listings_task.upload_bank_task
import tasks.listings_task.upload_college_dunia_task
import tasks.listings_task.upload_freelisting_task
import tasks.listings_task.upload_google_map_scrape_task
import tasks.listings_task.upload_google_map_task
import tasks.listings_task.upload_heyplaces_task
import tasks.listings_task.upload_justdial_task
import tasks.listings_task.upload_magicpin_task
import tasks.listings_task.upload_nearbuy_task
import tasks.listings_task.upload_pinda_task
import tasks.listings_task.upload_post_office_task
import tasks.listings_task.upload_schoolgis_task
import tasks.listings_task.upload_yellow_pages_task
import tasks.listings_task.upload_shiksha_task
import tasks.products_task.upload_amazon_products_task
import tasks.products_task.upload_big_basket_task
import tasks.products_task.upload_zepto_task
import tasks.products_task.amazon_scraper_task
import tasks.products_task.dmart_scraper_task
import tasks.products_task.indiamart_scraper_task
import tasks.products_task.blinkit_scraper_task
import tasks.gdrive_task.etl_tasks
import tasks.deep_scraper_task
import tasks.refresh_top_cities
import tasks.refresh_locations
import tasks.auto_clean_pipeline
import tasks.commerce_tasks

# Configure after task registration; unimplemented scraper tasks stay disabled.
from celery_schedules import configure_scraper_schedules
configure_scraper_schedules(celery, os.environ)
celery.conf.beat_schedule['commerce-control-tick'] = {
    'task': 'tasks.commerce.dispatch_due', 'schedule': 20.0,
    'options': {'queue': 'default', 'expires': 30},
}
# # SECTION 8: Prometheus Metrics Server (starts with worker)
# @worker_ready.connect
# def start_metrics_on_worker_ready(**kwargs):
#     """Start Prometheus metrics endpoint when the Celery worker boots."""
#     try:
#         from utils.metrics import start_metrics_server
#         start_metrics_server()
#     except Exception as e:
#         logging.warning(f"Could not start Prometheus metrics server: {e}")


# SECTION 7: Queue Backlog Monitor
def check_queue_health():
    """
    Checks all configured workload queues and the legacy backlog.
    Returns: int (total queued messages)
    """
    try:
        broker_url = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
        r = redis.from_url(broker_url)
        
        depths = {queue: r.llen(queue) for queue in monitored_queue_names(celery)}
        length = sum(depths.values())
        
        if length > 100:
            logging.warning("[ALERT] High Queue Depth: %s pending tasks across %s", length, depths)
            
            # Slack Webhook Integration (set SLACK_WEBHOOK_URL in .env)
            slack_url = os.getenv('SLACK_WEBHOOK_URL')
            if slack_url:
                try:
                    requests.post(slack_url, json={"text": f"Queue Alert: {length} tasks pending!"}, timeout=5)
                except Exception:
                    pass
                
        return int(length)
    except Exception as e:
        logging.warning(f"Failed to check queue health: {e}")
        return 0
