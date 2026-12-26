"""Atomic Redis control state and bounded run history. No company schema changes."""
import json
import os
import time
import uuid
from datetime import datetime, timezone

import redis

from services.commerce_registry import PLATFORMS, arguments, default_schedule, validate_schedule
from services.ingestion_storage import IngestionError


PREFIX = 'hbd:commerce:v1:'
LEASE_SECONDS = 90
QUEUE_SECONDS = 18 * 3600
RETENTION_SECONDS = 30 * 86400
TERMINAL = {'COMPLETED', 'COMPLETED_EMPTY', 'PARTIAL', 'FAILED', 'STOPPED', 'TIMED_OUT', 'INTERRUPTED', 'QUEUE_EXPIRED'}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def enabled(settings):
    return str(settings.get('HBD_COMMERCE_ENABLED', 'false')).lower() == 'true'


def connection(settings):
    url = settings.get('CELERY_BROKER_URL') or settings.get('broker_url') or os.getenv('CELERY_BROKER_URL')
    if not isinstance(url, str) or not url.startswith(('redis://', 'rediss://')):
        raise IngestionError('A Redis broker is required for scraper controls', 503, 'broker_unavailable')
    return redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)


class CommerceStore:
    def __init__(self, client, *, clock=time.time, queue_seconds=QUEUE_SECONDS):
        self.client = client
        self.clock = clock
        self.queue_seconds = max(600, min(int(queue_seconds), 86400))

    def key(self, kind, identifier=''):
        return PREFIX + kind + (':' + identifier if identifier else '')

    def _atomic(self, keys, function):
        for _ in range(8):
            with self.client.pipeline() as pipe:
                try:
                    pipe.watch(*keys)
                    return function(pipe)
                except redis.WatchError:
                    continue
        raise IngestionError('Scraper state changed concurrently; refresh and retry', 409, 'state_conflict')

    def schedule(self, platform):
        default = default_schedule(platform)
        raw = self.client.get(self.key('schedule', platform))
        return json.loads(raw) if raw else default

    def save_schedule(self, platform, body):
        value = validate_schedule(platform, body)
        key = self.key('schedule', platform)
        def update(pipe):
            raw = pipe.get(key)
            old = json.loads(raw) if raw else default_schedule(platform)
            value['revision'] = old['revision'] + 1
            value['updated_at'] = timestamp()
            if value['enabled']:
                for other in PLATFORMS:
                    if other == platform:
                        continue
                    raw_other = pipe.get(self.key('schedule', other))
                    other_value = json.loads(raw_other) if raw_other else default_schedule(other)
                    if (other_value['enabled'] and other_value['time'] == value['time']
                            and set(other_value['days']) & set(value['days'])):
                        raise IngestionError('Choose a separate start time from ' + PLATFORMS[other]['name'])
            pipe.multi()
            pipe.set(key, json.dumps(value))
            pipe.execute()
            return value
        return self._atomic([self.key('schedule', p) for p in PLATFORMS], update)

    def pause_all(self):
        keys = [self.key('schedule', p) for p in PLATFORMS]
        def pause(pipe):
            values = {}
            for platform, key in zip(PLATFORMS, keys):
                raw = pipe.get(key)
                value = json.loads(raw) if raw else default_schedule(platform)
                value.update(enabled=False, revision=value['revision'] + 1, updated_at=timestamp())
                values[key] = json.dumps(value)
            pipe.multi()
            pipe.mset(values)
            pipe.execute()
            return {'paused': list(PLATFORMS)}
        return self._atomic(keys, pause)

    def run(self, run_id):
        raw = self.client.get(self.key('run', run_id))
        return json.loads(raw) if raw else None

    def active(self, platform):
        run_id = self.client.get(self.key('active', platform))
        return self.run(run_id) if run_id else None

    def history(self, platform, limit=20):
        default_schedule(platform)
        ids = self.client.lrange(self.key('history', platform), 0, min(limit, 100) - 1)
        return [value for value in (self.run(run_id) for run_id in ids) if value]

    def reserve(self, platform, supplied, actor, *, occurrence=None, revision=None):
        values = arguments(platform, supplied)
        active_key = self.key('active', platform)
        schedule_key = self.key('schedule', platform)
        occurrence_key = self.key('occurrence', platform + ':' + occurrence) if occurrence else None
        keys = [active_key, schedule_key] + ([occurrence_key] if occurrence_key else [])
        def reserve(pipe):
            if occurrence:
                raw = pipe.get(schedule_key)
                schedule = json.loads(raw) if raw else default_schedule(platform)
                if not schedule['enabled'] or schedule['revision'] != revision or pipe.exists(occurrence_key):
                    return None
            existing = pipe.get(active_key)
            if existing:
                return {'existing': True, 'run_id': existing}
            run_id = uuid.uuid4().hex
            record = dict(run_id=run_id, platform=platform, actor=actor, arguments=values,
                status='QUEUED', created_at=timestamp(), created_epoch=self.clock(), queued_epoch=self.clock(),
                updated_at=timestamp(), attempt=0, stop_requested=False, occurrence=occurrence,
                counts={'inserted': 0, 'updated': 0, 'rejected': 0}, progress=None,
                phase='Waiting for a worker', reason=None, published_epoch=None)
            if values.get('resume'):
                comparison = {k: v for k, v in values.items() if k != 'resume'}
                for previous_id in pipe.lrange(self.key('history', platform), 0, 99):
                    previous_raw = pipe.get(self.key('run', previous_id))
                    if not previous_raw:
                        continue
                    previous = json.loads(previous_raw)
                    previous_args = {k: v for k, v in previous['arguments'].items() if k != 'resume'}
                    if previous_args == comparison and previous['status'] in {'STOPPED', 'PARTIAL', 'FAILED', 'INTERRUPTED', 'TIMED_OUT'}:
                        record['checkpoint'] = previous.get('checkpoint', [])
                        record['resume_root'] = previous.get('resume_root', previous_id)
                        break
            pipe.multi()
            pipe.set(active_key, run_id, ex=RETENTION_SECONDS)
            pipe.set(self.key('run', run_id), json.dumps(record), ex=RETENTION_SECONDS)
            pipe.lpush(self.key('history', platform), run_id)
            pipe.ltrim(self.key('history', platform), 0, 99)
            if occurrence_key:
                pipe.set(occurrence_key, run_id, ex=8 * 86400)
            pipe.execute()
            return record
        return self._atomic(keys + [self.key('history', platform)], reserve)

    def mutate(self, run_id, function, *, owner=None):
        key, lease = self.key('run', run_id), self.key('lease', run_id)
        def update(pipe):
            raw = pipe.get(key)
            if not raw or (owner is not None and pipe.get(lease) != owner):
                return None
            record = json.loads(raw)
            function(record)
            record['updated_at'] = timestamp()
            pipe.multi()
            pipe.set(key, json.dumps(record), ex=RETENTION_SECONDS)
            pipe.execute()
            return record
        return self._atomic([key, lease], update)

    def published(self, run_id, confirmed):
        def update(record):
            # A worker may already have claimed the run before the publisher returns.
            if record['status'] == 'QUEUED':
                record['published_epoch'] = self.clock() if confirmed or record.get('delivery_epoch') is not None else None
                record['reason'] = None if confirmed else 'Publication unconfirmed; recovery will retry the same run'
        return self.mutate(run_id, update)

    def claim(self, run_id, owner, maximum=1):
        record = self.run(run_id)
        if not record:
            return None
        active_key = self.key('active', record['platform'])
        run_key, lease_key = self.key('run', run_id), self.key('lease', run_id)
        slots_key = self.key('slots')
        def claim(pipe):
            raw = pipe.get(run_key)
            if not raw or pipe.get(active_key) != run_id or pipe.exists(lease_key):
                return None
            current = json.loads(raw)
            if current['status'] in TERMINAL or current['stop_requested']:
                return None
            if current['status'] == 'QUEUED' and self.clock() - current.get('queued_epoch', current['created_epoch']) > self.queue_seconds:
                current.update(status='QUEUE_EXPIRED', finished_at=timestamp(), reason='Queue wait limit reached')
                pipe.multi()
                pipe.set(run_key, json.dumps(current), ex=RETENTION_SECONDS)
                pipe.delete(active_key)
                pipe.execute()
                return None
            live = pipe.zrangebyscore(slots_key, '(' + str(self.clock()), '+inf')
            if len(live) >= maximum:
                current.update(delivery_epoch=self.clock(), published_epoch=self.clock(),
                    phase='Waiting for another collector to finish', updated_at=timestamp())
                pipe.multi()
                pipe.set(run_key, json.dumps(current), ex=RETENTION_SECONDS)
                pipe.execute()
                return {'capacity_full': True}
            current.update(status='RUNNING', owner=owner, attempt=current['attempt'] + 1,
                           started_at=timestamp(), heartbeat_at=timestamp(), heartbeat_epoch=self.clock(), activity_epoch=self.clock(),
                           phase='Starting scraper', reason=None)
            pipe.multi()
            pipe.set(lease_key, owner, ex=LEASE_SECONDS)
            pipe.zremrangebyscore(slots_key, '-inf', self.clock())
            pipe.zadd(slots_key, {run_id: self.clock() + LEASE_SECONDS})
            pipe.set(run_key, json.dumps(current), ex=RETENTION_SECONDS)
            pipe.execute()
            return current
        return self._atomic([active_key, run_key, lease_key, slots_key], claim)

    def heartbeat(self, run_id, owner):
        run_key, lease_key, slots_key = self.key('run', run_id), self.key('lease', run_id), self.key('slots')
        def renew(pipe):
            if pipe.get(lease_key) != owner:
                return None
            raw = pipe.get(run_key)
            if not raw:
                return None
            record = json.loads(raw)
            if record['status'] in TERMINAL:
                return None
            record.update(heartbeat_epoch=self.clock(), heartbeat_at=timestamp())
            pipe.multi()
            pipe.expire(lease_key, LEASE_SECONDS)
            pipe.zadd(slots_key, {run_id: self.clock() + LEASE_SECONDS})
            pipe.set(run_key, json.dumps(record), ex=RETENTION_SECONDS)
            pipe.execute()
            return record
        return self._atomic([run_key, lease_key, slots_key], renew)

    def finish(self, run_id, owner, status, reason=None):
        if status not in TERMINAL:
            raise ValueError('Invalid terminal run state')
        run_key, lease_key, slots_key = self.key('run', run_id), self.key('lease', run_id), self.key('slots')
        original = self.run(run_id)
        if not original:
            return None
        active_key = self.key('active', original['platform'])
        def finish(pipe):
            if pipe.get(lease_key) != owner:
                return None
            record = json.loads(pipe.get(run_key))
            owns_active = pipe.get(active_key) == run_id
            record.update(status=status, reason=reason, finished_at=timestamp(), updated_at=timestamp(),
                          phase='Finished', progress=100 if status.startswith('COMPLETED') else record.get('progress'))
            record.pop('owner', None)
            pipe.multi()
            pipe.set(run_key, json.dumps(record), ex=RETENTION_SECONDS)
            pipe.delete(lease_key)
            pipe.zrem(slots_key, run_id)
            if owns_active:
                pipe.delete(active_key)
            pipe.execute()
            return record
        return self._atomic([run_key, lease_key, slots_key, active_key], finish)

    def clear_active(self, platform, run_id):
        key = self.key('active', platform)
        def clear(pipe):
            if pipe.get(key) != run_id:
                return False
            pipe.multi()
            pipe.delete(key)
            pipe.execute()
            return True
        return self._atomic([key], clear)

    def stop(self, platform):
        record = self.active(platform)
        if not record:
            return {'status': 'idle'}
        def stop(value):
            if value['status'] in TERMINAL:
                return
            value['stop_requested'] = True
            value['status'] = 'STOPPING' if self.client.exists(self.key('lease', value['run_id'])) else 'STOPPED'
            value['phase'] = 'Saving progress and closing resources' if value['status'] == 'STOPPING' else 'Stopped before execution'
            if value['status'] == 'STOPPED':
                value['finished_at'] = timestamp()
        record = self.mutate(record['run_id'], stop)
        if record and record['status'] == 'STOPPED':
            self.clear_active(platform, record['run_id'])
        return record

    def reconcile(self, platform):
        """Recover publications and broker/worker loss without inventing success."""
        record = self.active(platform)
        if not record:
            return None
        run_id = record['run_id']
        active_key, run_key, lease_key = self.key('active', platform), self.key('run', run_id), self.key('lease', run_id)
        def reconcile(pipe):
            if pipe.get(active_key) != run_id:
                return None
            raw = pipe.get(run_key)
            if not raw:
                pipe.multi()
                pipe.delete(active_key)
                pipe.execute()
                return None
            value = json.loads(raw)
            if pipe.exists(lease_key):
                return value
            if value['status'] == 'QUEUED' and self.clock() - value.get('queued_epoch', value['created_epoch']) > self.queue_seconds:
                value.update(status='QUEUE_EXPIRED', finished_at=timestamp(),
                    reason='No worker started this run within the configured queue wait limit')
            elif value['status'] in {'RUNNING', 'STOPPING'}:
                if value['stop_requested'] or value['attempt'] >= 3:
                    value.update(status='INTERRUPTED', finished_at=timestamp(),
                        reason='Worker heartbeat was lost; saved records were retained')
                else:
                    value.update(status='QUEUED', published_epoch=None, queued_epoch=self.clock(),
                        phase='Recovering interrupted run from saved progress')
            pipe.multi()
            pipe.set(run_key, json.dumps(value), ex=RETENTION_SECONDS)
            if value['status'] in TERMINAL:
                pipe.delete(active_key)
            pipe.execute()
            return None if value['status'] in TERMINAL else value
        return self._atomic([active_key, run_key, lease_key], reconcile)
