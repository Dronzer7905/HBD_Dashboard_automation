"""Admin-only controls shared by all eight commerce scrapers."""
import redis
import re
from flask import Blueprint, current_app, jsonify
from flask_jwt_extended import jwt_required

from extensions import db
from routes.ingestion_routes import actor, api_errors, json_body
from services import commerce_service as service
from services.commerce_registry import definition
from services.commerce_storage import readiness_for
from services.ingestion_monitoring import dispatch
from services.ingestion_storage import IngestionError


commerce_bp = Blueprint('commerce_scrapers', __name__)


def operator():
    owner = actor()
    operators = {item.strip() for item in str(current_app.config.get('SCHEDULER_OPERATOR_IDS', '')).split(',')}
    if owner not in operators:
        raise IngestionError('Scraper operator permission is required', 403, 'forbidden')
    return owner


def context():
    settings = current_app.config
    return settings, service.store_for(settings), readiness_for(db.engine, settings)


@commerce_bp.errorhandler(redis.RedisError)
def redis_unavailable(error):
    return jsonify(status='error', code='broker_unavailable', message='Scraper controls are temporarily unavailable'), 503


@commerce_bp.get('/commerce/scrapers')
@jwt_required()
@api_errors
def status():
    operator()
    settings, store, readiness = context()
    try:
        return jsonify(service.snapshot(settings, store, readiness))
    finally:
        store.client.close()


@commerce_bp.put('/commerce/scrapers/<platform>/schedule')
@jwt_required(locations=['headers'])
@api_errors
def schedule(platform):
    operator()
    definition(platform)
    settings, store, readiness = context()
    try:
        return jsonify(service.update_schedule(platform, json_body(), settings, store, readiness))
    finally:
        store.client.close()


@commerce_bp.post('/commerce/scrapers/<platform>/run')
@jwt_required(locations=['headers'])
@api_errors
def run(platform):
    owner = operator()
    definition(platform)
    settings, store, readiness = context()
    try:
        result = service.trigger(platform, json_body(allow_empty=True), owner, settings, store, dispatch, readiness)
        return jsonify(service.public_run(result)), 202
    finally:
        store.client.close()


@commerce_bp.post('/commerce/scrapers/<platform>/stop')
@jwt_required(locations=['headers'])
@api_errors
def stop(platform):
    operator()
    definition(platform)
    body = json_body(allow_empty=True)
    if body:
        raise IngestionError('Stop does not accept settings')
    settings, store, readiness = context()
    try:
        return jsonify(service.public_run(store.stop(platform)))
    finally:
        store.client.close()


@commerce_bp.post('/commerce/scrapers/pause-all')
@jwt_required(locations=['headers'])
@api_errors
def pause_all():
    operator()
    if json_body(allow_empty=True):
        raise IngestionError('Pause all does not accept settings')
    settings, store, readiness = context()
    try:
        return jsonify(store.pause_all())
    finally:
        store.client.close()


def legacy_arguments(platform, raw):
    """Translate existing form field names; never accept shell or filesystem inputs."""
    if not isinstance(raw, dict):
        raise IngestionError('A JSON object is required')
    values = {key: value for key, value in raw.items() if value is not None and value != '' and value != []}
    if platform == 'zepto':
        if 'search_term' in values:
            values.setdefault('category', values.pop('search_term'))
        if 'categories' in values:
            values.setdefault('category', values.pop('categories'))
        if values.pop('mode', 'category') != 'category':
            raise IngestionError('Managed Zepto runs use category collection')
    elif platform == 'dmart':
        if values.pop('mode', 'category') != 'category':
            raise IngestionError('Managed DMart runs use category collection')
    return values


@jwt_required(locations=['headers'])
@api_errors
def legacy_start(platform, body):
    owner = operator()
    definition(platform)
    settings, store, readiness = context()
    try:
        values = legacy_arguments(platform, body)
        result = service.trigger(platform, {'arguments': values}, owner, settings, store, dispatch, readiness)
        return jsonify(status='queued', task_id=result['run_id'], run_id=result['run_id'],
                       publication_confirmed=result.get('publication_confirmed'),
                       message='Run recorded. Follow progress in Commerce scraper schedules.'), 202
    finally:
        store.client.close()


def legacy_record(record):
    counts = record.get('counts', {})
    status = record['status']
    compatibility = {'COMPLETED_EMPTY': 'COMPLETED', 'PARTIAL': 'FAILED', 'TIMED_OUT': 'FAILED',
                     'INTERRUPTED': 'FAILED', 'QUEUE_EXPIRED': 'FAILED'}
    return dict(id=record['run_id'], task_id=record['run_id'], platform=definition(record['platform'])['name'],
        query=record['arguments'].get('search_term') or record['arguments'].get('category') or 'Product collection',
        status=compatibility.get(status, status), managed_status=status,
        progress=record.get('progress') or 0, total_leads=counts.get('inserted', 0) + counts.get('updated', 0),
        total_found=counts.get('inserted', 0) + counts.get('updated', 0), error_message=record.get('reason'),
        created_at=record['created_at'], phase=record.get('phase'))


@commerce_bp.get('/tasks/<run_id>')
@jwt_required()
@api_errors
def managed_task(run_id):
    operator()
    if not re.fullmatch(r'[a-f0-9]{32}', run_id):
        raise IngestionError('Run not found', 404, 'run_not_found')
    settings, store, readiness = context()
    try:
        record = store.run(run_id)
        if not record:
            raise IngestionError('Run not found', 404, 'run_not_found')
        return jsonify(legacy_record(record))
    finally:
        store.client.close()


@commerce_bp.get('/tasks/<run_id>/logs')
@jwt_required()
@api_errors
def managed_task_logs(run_id):
    operator()
    if not re.fullmatch(r'[a-f0-9]{32}', run_id):
        raise IngestionError('Run not found', 404, 'run_not_found')
    settings, store, readiness = context()
    try:
        record = store.run(run_id)
        if not record:
            raise IngestionError('Run not found', 404, 'run_not_found')
        lines = [record.get('phase', ''), record.get('reason') or '']
        return jsonify(logs=[line for line in lines if line])
    finally:
        store.client.close()


@jwt_required(locations=['headers'])
@api_errors
def legacy_stop(platform):
    operator()
    definition(platform)
    settings, store, readiness = context()
    try:
        return jsonify(service.public_run(store.stop(platform)))
    finally:
        store.client.close()


@jwt_required(locations=['headers'])
@api_errors
def stop_run_identifier(run_id):
    operator()
    settings, store, readiness = context()
    try:
        record = store.run(run_id)
        if not record:
            raise IngestionError('Run not found', 404, 'run_not_found')
        return jsonify(service.public_run(store.stop(record['platform'])))
    finally:
        store.client.close()


@jwt_required()
@api_errors
def legacy_status(platform, flat=False):
    operator()
    settings, store, readiness = context()
    try:
        active = store.reconcile(platform)
        history = store.history(platform, 1)
        record = active or (history[0] if history else None)
        task = legacy_record(record) if record else None
        if flat:
            return jsonify(status='stopping' if active and active['stop_requested'] else 'running' if active else 'idle',
                task_id=record['run_id'] if active else None, total_scraped=task['total_leads'] if task else 0,
                products_inserted=record['counts']['inserted'] if record else 0,
                products_updated=record['counts']['updated'] if record else 0,
                current_category=record.get('phase') if record else None)
        return jsonify(task=task, state={'phase': record.get('phase') if record else 'idle'})
    finally:
        store.client.close()
