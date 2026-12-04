"""Single leased Beat runner; dispatch only to a worker that knows the task."""
import logging
from copy import copy
import time
import uuid

import redis
from celery.beat import PersistentScheduler


logger = logging.getLogger(__name__)
LEASE_KEY = 'hbd:beat:lease'
LEASE_SECONDS = 60
RENEW = "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('expire',KEYS[1],ARGV[2]) else return 0 end"
RELEASE = "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end"


def worker_accepts(app, entry):
    """Require task registration AND its routed queue on the same live worker."""
    try:
        route = app.amqp.router.route(dict(entry.options), entry.task, entry.args, entry.kwargs)
        queue = route['queue'].name
        with app.connection_for_write(connect_timeout=2, transport_options={
                'socket_connect_timeout': 2, 'socket_timeout': 2, 'max_retries': 0}) as conn:
            conn.ensure_connection(max_retries=0)
            inspector = app.control.inspect(timeout=1, connection=conn)
            registered = inspector.registered() or {}
            queues = inspector.active_queues() or {}
        return any(entry.task in tasks and any(q['name'] == queue for q in queues.get(worker, []))
                   for worker, tasks in registered.items())
    except Exception:
        return False


class VerifiedScheduler(PersistentScheduler):
    """A second Beat instance remains passive; expired leases recover on restart."""
    def __init__(self, *args, **kwargs):
        self.token = uuid.uuid4().hex
        self.store = None
        self.last_renewal = None
        super().__init__(*args, **kwargs)

    def owns_lease(self, *, force=False):
        # Cache only inside a short fraction of the lease lifetime.
        if not force and self.last_renewal is not None and time.monotonic() - self.last_renewal < 10:
            return True
        try:
            if self.store is None:
                self.store = redis.Redis.from_url(self.app.conf.broker_url,
                    socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
            acquired = self.store.set(LEASE_KEY, self.token, nx=True, ex=LEASE_SECONDS)
            if not acquired:
                acquired = self.store.eval(RENEW, 1, LEASE_KEY, self.token, LEASE_SECONDS)
            self.last_renewal = time.monotonic() if acquired else None
            return bool(acquired)
        except Exception:
            self.last_renewal = None
            return False

    def tick(self, *args, **kwargs):
        if not self.owns_lease():
            return 10
        return super().tick(*args, **kwargs)

    @property
    def producer(self):
        # Scheduler.tick evaluates this before apply_entry. Do not let Celery's
        # default producer enter unbounded reconnects before worker/lease checks.
        return None

    def apply_entry(self, entry, producer=None):
        if entry.task not in self.app.tasks or not worker_accepts(self.app, entry):
            logger.warning('Schedule %s skipped: task or consuming worker unavailable', entry.name)
            return
        try:
            with self.app.connection_for_write(connect_timeout=2, transport_options={
                    'socket_connect_timeout': 2, 'socket_timeout': 2, 'max_retries': 0}) as connection:
                connection.ensure_connection(max_retries=0)
                # Inspection/connect can block: revalidate before publishing.
                if not self.owns_lease(force=True):
                    logger.warning('Schedule %s skipped: Beat lease unavailable', entry.name)
                    return
                outgoing = copy(entry)
                outgoing.options = dict(entry.options, retry=False)
                with self.app.amqp.Producer(connection, auto_declare=False) as bounded_producer:
                    super().apply_entry(outgoing, producer=bounded_producer)
        except Exception:
            logger.warning('Schedule %s skipped: broker unavailable', entry.name)

    def close(self):
        try:
            super().close()
        finally:
            if self.store is not None:
                try:
                    self.store.eval(RELEASE, 1, LEASE_KEY, self.token)
                except redis.RedisError:
                    pass
                self.store.close()
