"""Isolated, owned PostgreSQL scraper execution; never import the full API app."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import sys
import threading
import time
import types

import sqlalchemy as sa

from services.commerce_registry import source_settings
from services.commerce_service import store_for
from services.commerce_storage import SourceWriter, SOURCE_KEYS, SOURCE_TITLES, readiness_for


BACKEND = Path(__file__).resolve().parents[1]


class StopRequested(BaseException):
    pass


class OwnershipLost(BaseException):
    pass


class UnsafeWrite(BaseException):
    pass


def database_engine(settings):
    value = settings.get('SQLALCHEMY_DATABASE_URI') or settings.get('DATABASE_URL')
    if value:
        value = value.replace('postgres://', 'postgresql+psycopg2://', 1).replace('postgresql://', 'postgresql+psycopg2://', 1)
        url = sa.engine.make_url(value)
    else:
        url = sa.URL.create('postgresql+psycopg2', username=settings.get('DB_USER'),
            password=settings.get('DB_PASSWORD'), host=settings.get('DB_HOST'),
            port=int(settings.get('DB_PORT', 5432)), database=settings.get('DB_NAME'))
    if url.get_backend_name() != 'postgresql':
        raise ValueError('Managed commerce scrapers require PostgreSQL')
    return sa.create_engine(url, pool_size=2, max_overflow=0, pool_pre_ping=True,
        connect_args={'connect_timeout': 5, 'application_name': 'hbd-commerce-worker',
                      'options': '-c statement_timeout=15000 -c lock_timeout=2000'})


class RunContext:
    def __init__(self, run, owner, store, engine, settings):
        self.run_id, self.platform, self.owner = run['run_id'], run['platform'], owner
        self.attempt = run['attempt']
        self.store, self.engine, self.settings = store, engine, settings
        self.arguments = run['arguments']
        self.failures = 0
        self.failure_reason = None
        self._pace_lock = threading.Lock()
        self._next_request = 0.0
        self._last_guard = -10.0
        self._guard_lock = threading.Lock()
        root = Path(settings.get('HBD_COMMERCE_STATE_DIR') or BACKEND / 'output' / 'commerce').resolve()
        scope = {key: value for key, value in self.arguments.items() if key != 'resume'}
        digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[:20]
        self.state_dir = root / self.platform / digest / run.get('resume_root', self.run_id)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = source_settings(settings)[self.platform]
        self.writer = SourceWriter(engine, target['schema'], target['table'], SOURCE_KEYS[self.platform],
                                   required=[SOURCE_TITLES.get(self.platform, 'product_name')],
                                   guard=self.guard, commit_guard=lambda: self.guard(force=True),
                                   report=self.report, failure=self.failed)
        self._install_write_guard()

    def _install_write_guard(self):
        @sa.event.listens_for(self.engine, 'before_cursor_execute')
        def guard_sql(conn, cursor, statement, parameters, context, executemany):
            self.guard()
            first = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ''
            if first in {'CREATE', 'ALTER', 'DROP', 'TRUNCATE', 'GRANT', 'REVOKE', 'DELETE'}:
                raise UnsafeWrite('The scraper cannot change database structure or delete records')
            if first in {'INSERT', 'UPDATE'}:
                table = getattr(getattr(context.compiled, 'statement', None), 'table', None)
                if table is None or table.fullname != self.writer.table.fullname:
                    raise UnsafeWrite('The scraper attempted a write outside its source table')

    def guard(self, *, force=False):
        with self._guard_lock:
            if not force and time.monotonic() - self._last_guard < 0.5:
                return
            if self.store.client.get(self.store.key('lease', self.run_id)) != self.owner:
                raise OwnershipLost()
            record = self.store.run(self.run_id)
            if record and self.store.clock() - record.get('heartbeat_epoch', 0) > 20:
                raise OwnershipLost()
            if not record or record['stop_requested']:
                raise StopRequested()
            self._last_guard = time.monotonic()

    def stopped(self):
        try:
            self.guard(force=True)
            return False
        except StopRequested:
            return True

    def failed(self, reason=None):
        self.failures += 1
        self.failure_reason = reason or 'A PostgreSQL source write failed; earlier commits were retained'

    def report(self, *, phase=None, progress=None, **counts):
        self.guard()
        def update(record):
            record['activity_epoch'] = self.store.clock()
            if phase is not None:
                record['phase'] = str(phase)[:200]
            if progress is not None:
                record['progress'] = max(0, min(int(progress), 99))
            for key in ('inserted', 'updated', 'rejected'):
                record['counts'][key] += int(counts.get(key, 0))
        if self.store.mutate(self.run_id, update, owner=self.owner) is None:
            raise OwnershipLost()

    def completed(self, unit):
        record = self.store.run(self.run_id) or {}
        return unit in record.get('checkpoint', [])

    def checkpoint(self, unit):
        def update(record):
            units = record.setdefault('checkpoint', [])
            if unit not in units and len(units) < 5000:
                units.append(unit)
            record['activity_epoch'] = self.store.clock()
        self.guard()
        if self.store.mutate(self.run_id, update, owner=self.owner) is None:
            raise OwnershipLost()

    def pace(self):
        with self._pace_lock:
            while time.monotonic() < self._next_request:
                self.guard()
                time.sleep(min(0.1, max(0, self._next_request - time.monotonic())))
            self.guard()
            self._next_request = time.monotonic() + random.uniform(2.0, 2.5)
        self.report()

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.guard()
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))


def install_http_controls(ctx):
    """Pace all managed HTTP attempts, including retry attempts and browser APIs."""
    import requests
    original = requests.sessions.Session.request
    def request(session, method, url, **kwargs):
        kwargs['timeout'] = kwargs.get('timeout') or (5, 30)
        for attempt in range(3):
            ctx.pace()
            try:
                response = original(session, method, url, **kwargs)
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 2:
                    ctx.failed('The source request timed out or could not connect after bounded retries')
                    raise
                ctx.wait(2 ** (attempt + 1))
                continue
            if response.status_code in {401, 403}:
                ctx.failed(f'The source rejected automated access (HTTP {response.status_code})')
                raise requests.HTTPError('Source requires access or rejected automated collection', response=response)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    retry_after = response.headers.get('Retry-After', '')
                    delay = min(int(retry_after), 60) if retry_after.isdecimal() else 2 ** (attempt + 1)
                    response.close()
                    ctx.wait(delay)
                    continue
                ctx.failed(f'The source remained unavailable after bounded retries (HTTP {response.status_code})')
                response.raise_for_status()
            return response
    requests.sessions.Session.request = request

    import urllib.request
    original_urlopen = urllib.request.urlopen
    def urlopen(*args, **kwargs):
        ctx.pace()
        kwargs.setdefault('timeout', 30)
        return original_urlopen(*args, **kwargs)
    urllib.request.urlopen = urlopen

    from playwright.async_api import Browser as AsyncBrowser, BrowserType as AsyncBrowserType
    from playwright.sync_api import Browser as SyncBrowser, BrowserType as SyncBrowserType
    async def attach_async(context):
        async def route(handler):
            kind = handler.request.resource_type
            if kind in {'image', 'media', 'font'}:
                await handler.abort()
            else:
                if kind in {'document', 'xhr', 'fetch'}:
                    await asyncio.to_thread(ctx.pace)
                await handler.continue_()
        await context.route('**/*', route)
        async def response(value):
            if value.request.resource_type in {'document', 'xhr', 'fetch'} and value.status in {401, 403, 429}:
                ctx.failed(f'The source rejected a browser request (HTTP {value.status})')
        context.on('response', response)
        return context
    def attach_sync(context):
        def route(handler):
            kind = handler.request.resource_type
            if kind in {'image', 'media', 'font'}:
                handler.abort()
            else:
                if kind in {'document', 'xhr', 'fetch'}:
                    ctx.pace()
                handler.continue_()
        context.route('**/*', route)
        context.on('response', lambda value: ctx.failed(f'The source rejected a browser request (HTTP {value.status})')
                   if value.request.resource_type in {'document', 'xhr', 'fetch'} and value.status in {401, 403, 429} else None)
        return context
    async_new = AsyncBrowser.new_context
    async_persistent = AsyncBrowserType.launch_persistent_context
    sync_new = SyncBrowser.new_context
    sync_persistent = SyncBrowserType.launch_persistent_context
    async def new_async(browser, *args, **kwargs):
        kwargs['service_workers'] = 'block'
        return await attach_async(await async_new(browser, *args, **kwargs))
    async def persistent_async(browser_type, *args, **kwargs):
        kwargs['service_workers'] = 'block'
        return await attach_async(await async_persistent(browser_type, *args, **kwargs))
    def new_sync(browser, *args, **kwargs):
        kwargs['service_workers'] = 'block'
        return attach_sync(sync_new(browser, *args, **kwargs))
    def persistent_sync(browser_type, *args, **kwargs):
        kwargs['service_workers'] = 'block'
        return attach_sync(sync_persistent(browser_type, *args, **kwargs))
    AsyncBrowser.new_context, AsyncBrowserType.launch_persistent_context = new_async, persistent_async
    SyncBrowser.new_context, SyncBrowserType.launch_persistent_context = new_sync, persistent_sync


def minimal_app(engine):
    """Legacy extractors need an app context, but must not import API startup."""
    from flask import Flask
    from extensions import db
    app = Flask('commerce-extractors')
    app.config.update(SQLALCHEMY_DATABASE_URI=engine.url, SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    shim = types.ModuleType('app')
    shim.app, shim.db = app, db
    sys.modules['app'] = shim
    # Extractors in managed sink mode have no reason to write through this ORM.
    with app.app_context():
        @sa.event.listens_for(db.engine, 'before_cursor_execute')
        def no_legacy_writes(conn, cursor, statement, parameters, context, executemany):
            if not statement.lstrip().upper().startswith(('SELECT', 'SHOW', 'SET')):
                raise UnsafeWrite('Managed extraction attempted legacy database persistence')
    return app


def start_watchdog(ctx):
    """A lost parent cannot leave a browser running past lease recovery time."""
    finished = threading.Event()
    grace = max(5, min(int(ctx.settings.get('HBD_COMMERCE_STOP_GRACE_SECONDS', 30)), 120))
    def watch():
        deadline = None
        while not finished.wait(2):
            try:
                ctx.guard(force=True)
            except StopRequested:
                deadline = deadline or time.monotonic() + grace
            except BaseException:
                # Fail closed well before a replacement can acquire the 90s lease.
                deadline = min(deadline or float('inf'), time.monotonic() + 5)
            if deadline is not None and time.monotonic() >= deadline:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(os.getpid()), '/T', '/F'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
                else:
                    os.killpg(os.getpgrp(), signal.SIGTERM)
                return
    threading.Thread(target=watch, name='commerce-owner-watchdog', daemon=True).start()
    return finished


def execute(run_id, owner, settings):
    store, engine, ctx, watchdog = store_for(settings), None, None, None
    outcome = {'status': 'FAILED', 'reason': 'Scraper execution could not be initialized'}
    try:
        run = store.run(run_id)
        if not run or store.client.get(store.key('lease', run_id)) != owner:
            return 2
        engine = database_engine(settings)
        ready = readiness_for(engine, settings)(run['platform'])
        if not ready['ready']:
            outcome['reason'] = ready['reason']
            return 2
        ctx = RunContext(run, owner, store, engine, settings)
        ctx.guard(force=True)
        watchdog = start_watchdog(ctx)
        install_http_controls(ctx)
        app = minimal_app(engine)
        from services.commerce_adapters import collect
        with app.app_context():
            collect(ctx)
        ctx.guard(force=True)
        counts = (store.run(run_id) or {}).get('counts', {})
        writes = counts.get('inserted', 0) + counts.get('updated', 0)
        if ctx.failures or counts.get('rejected', 0):
            outcome = {'status': 'PARTIAL' if writes else 'FAILED',
                       'reason': ctx.failure_reason or 'Some requests or records failed; saved records were retained'}
        else:
            outcome = {'status': 'COMPLETED' if writes else 'COMPLETED_EMPTY',
                       'reason': None if writes else 'Collection finished but no product writes were confirmed'}
        return 0
    except StopRequested:
        outcome = {'status': 'STOPPED', 'reason': 'Stopped at a safe execution boundary'}
        return 0
    except OwnershipLost:
        outcome = {'status': 'INTERRUPTED', 'reason': 'Execution ownership was lost'}
        return 2
    except UnsafeWrite:
        outcome = {'status': 'FAILED', 'reason': 'An extractor attempted persistence outside its verified source table'}
        return 2
    except BaseException as error:
        if isinstance(error, (KeyboardInterrupt, SystemExit)) and getattr(error, 'code', 1) == 0:
            outcome = {'status': 'FAILED', 'reason': 'Extractor exited without reporting verified results'}
        else:
            reason = (ctx.failure_reason if ctx else None) or 'Extraction failed; inspect the restricted operator log'
            if isinstance(error, ValueError) and str(error).startswith('Source identity is ambiguous'):
                reason = 'Existing duplicate source product IDs require review; ambiguous rows were not changed'
            outcome = {'status': 'FAILED', 'reason': reason}
        # Exception class is useful without leaking connection strings or row data.
        print('Managed scraper failure:', type(error).__name__, flush=True)
        return 1
    finally:
        if watchdog is not None:
            watchdog.set()
        try:
            store.mutate(run_id, lambda record: record.update(child_result=outcome), owner=owner)
        finally:
            store.client.close()
            if engine is not None:
                engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-f0-9]{32}', args.run_id):
        parser.error('Invalid run identifier')
    owner = os.environ.get('HBD_COMMERCE_RUN_OWNER', '')
    if not re.fullmatch(r'[a-f0-9]{32}', owner):
        parser.error('An owned worker lease is required')
    from dotenv import load_dotenv
    load_dotenv(BACKEND / '.env', override=False)
    sys.exit(execute(args.run_id, owner, dict(os.environ)))
