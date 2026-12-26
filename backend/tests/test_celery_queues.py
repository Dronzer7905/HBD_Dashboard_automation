"""BG-1.1 offline routing, launchers and actual memory-transport workers.

No application/task imports, .env, Redis service, scraper or company database.
PowerShell launch tests intercept process execution; worker tests use synthetic tasks.
"""
import ast
from contextlib import ExitStack
import configparser
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from celery import Celery
from celery.contrib.testing.worker import start_worker
from celery.schedules import crontab
from kombu import Queue
import yaml

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
from celery_queues import configure_task_queues, monitored_queue_names

PROFILES = {
    'default': ({'default', 'celery'}, 2),
    'fast_news': ({'fast_news'}, 2),
    'quick_commerce': ({'quick_commerce'}, 2),
    'heavy_ingestion': ({'heavy_ingestion'}, 1),
}
POWERSHELL = shutil.which('powershell.exe') or shutil.which('pwsh')


def configured_app():
    app = Celery('bg11-offline', broker='memory://', backend='cache+memory://', set_as_current=False)
    app.conf.update(task_always_eager=False, task_ignore_result=False,
                    broker_connection_retry_on_startup=False, worker_prefetch_multiplier=1)
    configure_task_queues(app)
    return app


def option(arguments, name):
    for i, value in enumerate(arguments):
        if value == name:
            return arguments[i + 1]
        if isinstance(value, str) and value.startswith(name + '='):
            return value.split('=', 1)[1]
    raise AssertionError(f'{name} missing from {arguments}')


class QueueRoutingTests(unittest.TestCase):
    def setUp(self):
        self.network = patch('socket.socket.connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.app = configured_app()
        self.addCleanup(self.app.close)

    def route(self, name, **options):
        return self.app.amqp.router.route(options, name, args=(), kwargs={})['queue'].name

    def test_all_required_task_families(self):
        for name, queue in {
            'tasks.news.crawl_local_news_feeds': 'fast_news',
            'tasks.products_task.crawl_quick_commerce_prices': 'quick_commerce',
            'tasks.gdrive_task.sync_drive_dumps': 'heavy_ingestion',
            'tasks.bulk_ingest.stream_chunked_ingest': 'heavy_ingestion',
            'tasks.cleanup.example': 'default',
        }.items():
            with self.subTest(task=name):
                self.assertEqual(self.route(name), queue)

    def test_existing_registered_names_and_maintenance(self):
        for name, queue in {
            'tasks.products.scrape_amazon': 'quick_commerce',
            'tasks.products.scrape_blinkit': 'quick_commerce',
            'tasks.products.scrape_dmart': 'quick_commerce',
            'tasks.products.scrape_indiamart': 'quick_commerce',
            'tasks.products_task.upload_zepto_task.process_zepto_task': 'quick_commerce',
            'tasks.gdrive.process_csv': 'heavy_ingestion',
            'tasks.gdrive.refresh_stats': 'default',
            'tasks.auto_clean_pipeline.auto_clean_master_table': 'default',
            'tasks.refresh_locations.sync_new_locations': 'default',
        }.items():
            with self.subTest(task=name):
                self.assertEqual(self.route(name), queue)

    def test_default_and_explicit_legacy_queue(self):
        self.assertEqual(self.route('legacy.unmatched'), 'default')
        self.assertEqual(self.route('legacy.unmatched', queue='celery'), 'celery')
        self.assertEqual(self.app.conf.task_default_queue, 'default')
        self.assertEqual(set(self.app.amqp.queues), {'default', 'celery', 'fast_news', 'quick_commerce', 'heavy_ingestion'})
        for name, queue in self.app.amqp.queues.items():
            self.assertEqual((queue.exchange.name, queue.routing_key), (name, name))

    def test_unrelated_routes_and_queues_preserved(self):
        for routes in ({'custom.*': {'queue': 'custom'}}, ({'custom.*': {'queue': 'custom'}},)):
            with self.subTest(routes=type(routes).__name__):
                app = Celery('bg11-existing', broker='memory://', set_as_current=False)
                self.addCleanup(app.close)
                app.conf.update(task_queues=(Queue('custom'),), task_routes=routes)
                configure_task_queues(app)
                self.assertEqual(app.amqp.router.route({}, 'custom.job')['queue'].name, 'custom')
                self.assertEqual(app.amqp.router.route({}, 'tasks.bulk_ingest.job')['queue'].name, 'heavy_ingestion')
                self.assertIn('custom', monitored_queue_names(app))

    def test_production_configuration_wires_routes_before_task_imports(self):
        tree = ast.parse((BACKEND / 'celery_app.py').read_text(encoding='utf-8'))
        calls = [node for node in tree.body if isinstance(node, ast.Expr)
                 and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                 and node.value.func.id == 'configure_task_queues']
        self.assertEqual(len(calls), 1)
        first_task_import = min(node.lineno for node in tree.body if isinstance(node, ast.Import)
                                and any(alias.name.startswith('tasks.') for alias in node.names))
        self.assertLess(calls[0].lineno, first_task_import)
        selected = []
        for node in tree.body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                func = node.value.func
                if ast.unparse(func) in {'celery.conf.update', 'configure_task_queues'}:
                    selected.append(node)
            elif isinstance(node, ast.Assign) and any(ast.unparse(t).startswith('celery.conf.') for t in node.targets):
                selected.append(node)
        env = SimpleNamespace(getenv=lambda key, default=None: {
            'CELERY_BROKER_URL': 'memory://', 'CELERY_RESULT_BACKEND': 'cache+memory://'
        }.get(key, default))
        exec(compile(ast.Module(body=selected, type_ignores=[]), 'celery_app.py:configuration', 'exec'),
             {'celery': self.app, 'os': env, 'crontab': crontab, 'configure_task_queues': configure_task_queues})
        self.assertEqual(self.route('tasks.news.synthetic'), 'fast_news')
        self.assertEqual(self.app.conf.timezone, 'UTC')
        schedules = self.app.conf.beat_schedule
        self.assertEqual(set(schedules), {'refresh-stats-every-5-mins', 'refresh-top-cities-every-24-hours',
            'auto-sync-locations-daily', 'auto-clean-master-twice-weekly',
            'auto-clean-product-twice-weekly', 'auto-route-tiers-twice-weekly', 'commerce-control-tick'})
        self.assertEqual(schedules['commerce-control-tick'], {
            'task': 'tasks.commerce.dispatch_due', 'schedule': 20.0,
            'options': {'queue': 'default', 'expires': 30}})
        self.assertEqual(self.route('tasks.commerce.dispatch_due'), 'default')
        self.assertEqual(self.route('tasks.products.commerce.run'), 'quick_commerce')
        self.assertEqual([schedules[key]['schedule'] for key in ('refresh-stats-every-5-mins',
            'refresh-top-cities-every-24-hours', 'auto-sync-locations-daily')], [300.0, 86400.0, 86400.0])
        for key, hour in [('auto-clean-master-twice-weekly', 1), ('auto-clean-product-twice-weekly', 2),
                          ('auto-route-tiers-twice-weekly', 3)]:
            schedule = schedules[key]['schedule']
            self.assertEqual((schedule.minute, schedule.hour, schedule.day_of_week), ({0}, {hour}, {0, 4}))

    def test_gevent_patch_only_runs_for_an_explicit_gevent_pool(self):
        from unittest.mock import Mock
        tree = ast.parse((BACKEND / 'celery_app.py').read_text(encoding='utf-8'))
        guard = next(node for node in tree.body if isinstance(node, ast.If)
                     and any(isinstance(child, ast.ImportFrom) and child.module == 'gevent'
                             for child in ast.walk(node)))
        for arguments, expected in [
            (['celery', '-A', 'celery_app.celery', 'worker', '-P', 'solo'], False),
            (['celery', '-A', 'celery_app.celery', 'worker'], False),
            (['celery', '--pool', 'prefork'], False),
            (['celery', '-P', 'gevent'], True),
            (['celery', '--pool', 'gevent'], True),
            (['celery', '--pool=gevent'], True),
            (['celery', '-Pgevent'], True),
        ]:
            with self.subTest(argv=arguments):
                patched = Mock()
                hub = SimpleNamespace(NOT_ERROR=())
                module = SimpleNamespace(monkey=SimpleNamespace(patch_all=patched), get_hub=lambda: hub)
                def imports(name, *args, **kwargs):
                    if name != 'gevent':
                        raise ImportError('Optional hub import excluded from this fixture')
                    return module
                # The optional Redis/hub adjustment may fail in this restricted namespace;
                # patch_all must still happen only for the requested pool.
                namespace = {'sys': SimpleNamespace(argv=arguments), '__builtins__':
                             dict(vars(__import__('builtins')), __import__=imports)}
                exec(compile(ast.Module(body=[guard], type_ignores=[]), 'celery_app.py:pool_guard', 'exec'), namespace)
                self.assertEqual(patched.call_count, int(expected))

    def test_backlog_monitor_counts_every_queue(self):
        import logging
        tree = ast.parse((BACKEND / 'celery_app.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'check_queue_health')
        depths = {'celery': 4, 'default': 1, 'fast_news': 2, 'quick_commerce': 3, 'heavy_ingestion': 5}
        store = SimpleNamespace(llen=lambda queue: depths[queue])
        namespace = dict(celery=self.app, monitored_queue_names=monitored_queue_names, logging=logging,
            os=SimpleNamespace(getenv=lambda key, default=None: default),
            redis=SimpleNamespace(from_url=lambda url: store))
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'celery_app.py:queue_health', 'exec'), namespace)
        self.assertEqual(namespace['check_queue_health'](), 15)

    def test_light_work_and_legacy_backlog_complete_while_heavy_is_busy(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        @self.app.task(name='tasks.bulk_ingest.bg11_synthetic_block', shared=False)
        def heavy():
            started.set()
            if not release.wait(30):
                raise RuntimeError('Synthetic heavy task release timed out')
            return 'heavy released'

        @self.app.task(name='tasks.news.bg11_synthetic_probe', shared=False)
        def news():
            return 'news completed'

        @self.app.task(name='tasks.products_task.bg11_synthetic_probe', shared=False)
        def commerce():
            return 'commerce completed'

        @self.app.task(name='bg11.synthetic_legacy_probe', shared=False)
        def legacy():
            return 'legacy completed'

        with ExitStack() as stack:
            for name, (queues, _) in PROFILES.items():
                stack.enter_context(start_worker(self.app, pool='solo', concurrency=1,
                    queues=sorted(queues), perform_ping_check=False,
                    shutdown_timeout=10))
            try:
                blocked = heavy.delay()
                self.assertTrue(started.wait(10), 'Heavy worker did not receive its task')
                for task, expected in [(news, 'news completed'), (commerce, 'commerce completed')]:
                    self.assertEqual(task.delay().get(timeout=10), expected)
                self.assertEqual(legacy.apply_async(queue='celery').get(timeout=10), 'legacy completed')
                self.assertEqual(legacy.delay().get(timeout=10), 'legacy completed')
                self.assertFalse(blocked.ready(), 'Heavy work should still be blocked')
            finally:
                release.set()
            self.assertEqual(blocked.get(timeout=10), 'heavy released')


class LauncherTests(unittest.TestCase):
    def assert_profiles(self, commands):
        actual = {}
        for command in commands:
            args = shlex.split(command) if isinstance(command, str) else command
            queues = set(option(args, '-Q').split(','))
            name = option(args, '--hostname').split('@')[0].removeprefix('hbd-')
            self.assertNotIn(name, actual, 'Worker names must be unique')
            actual[name] = (queues, int(option(args, '-c')))
            self.assertEqual(option(args, '-A'), 'celery_app.celery')
            self.assertEqual(option(args, '-P'), 'gevent')
        self.assertEqual(actual, PROFILES)

    def test_compose_workers_and_shared_staging(self):
        services = yaml.safe_load((BACKEND / 'docker-compose.yml').read_text())['services']
        workers = [value for key, value in services.items() if key.startswith('worker')]
        self.assert_profiles([worker['command'] for worker in workers])
        for worker in workers:
            self.assertEqual(worker['volumes'], services['web']['volumes'])
            self.assertEqual(worker['environment'], workers[0]['environment'])
            self.assertEqual(worker['stop_grace_period'], '10m')
            self.assertEqual(worker['restart'], 'unless-stopped')

    def test_supervisor_commands_and_hostname_escaping(self):
        parser = configparser.ConfigParser()
        parser.read(ROOT / 'supervisord.conf')
        workers = [parser[section] for section in parser.sections() if section.startswith('program:celery')]
        self.assert_profiles([worker['command'] for worker in workers])
        for worker in workers:
            self.assertIn('@%h', worker['command'])
            self.assertEqual(worker['stopwaitsecs'], '600')

    @unittest.skipUnless(shutil.which('node'), 'Node is needed to load the PM2 configuration')
    def test_pm2_loads_and_uses_isolated_workers(self):
        command = "console.log(JSON.stringify(require('./ecosystem.config.js').apps))"
        result = subprocess.run(['node', '-e', command], cwd=BACKEND, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        workers = [app for app in json.loads(result.stdout) if app['name'].startswith('celery')]
        self.assert_profiles([worker['args'] for worker in workers])
        for worker in workers:
            self.assertEqual(worker['instances'], 1)
            self.assertEqual(worker['kill_timeout'], 600000)

    @unittest.skipUnless(POWERSHELL, 'PowerShell is needed for launcher execution checks')
    def test_powershell_foreground_profiles_in_both_pool_modes(self):
        script = str(BACKEND / 'start_worker.ps1').replace("'", "''")
        for pool in ('gevent', 'solo'):
            commands = []
            for name in PROFILES:
                with self.subTest(pool=pool, profile=name):
                    probe_code = 0 if pool == 'gevent' else 1
                    wrapper = f"""
function Get-Command {{ [CmdletBinding()]param($Name); [pscustomobject]@{{Source='Invoke-QueueFixture'}} }}
function Test-Path {{ param($LiteralPath); return $false }}
function Invoke-QueueFixture {{
    if ($args[0] -eq '-c') {{ $global:LASTEXITCODE={probe_code}; return }}
    ConvertTo-Json -Compress -InputObject @($args)
    $global:LASTEXITCODE=0
}}
& '{script}' -Queue '{name}'
"""
                    result = subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NonInteractive', '-Command', wrapper],
                                            capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    args = json.loads(next(line for line in result.stdout.splitlines() if line.startswith('[')))
                    commands.append(args)
                    self.assertEqual(set(option(args, '-Q').split(',')), PROFILES[name][0])
                    self.assertEqual(option(args, '-P'), pool)
                    self.assertEqual(int(option(args, '-c')), PROFILES[name][1] if pool == 'gevent' else 1)
            if pool == 'gevent':
                self.assert_profiles(commands)

    @unittest.skipUnless(POWERSHELL, 'PowerShell is needed for launcher execution checks')
    def test_start_all_requests_four_workers_with_matching_profiles(self):
        script = str(BACKEND / 'start_all.ps1').replace("'", "''")
        wrapper = f"""
$global:bg11Started = [System.Collections.Generic.List[object]]::new()
function Get-Command {{ [CmdletBinding()]param($Name); [pscustomobject]@{{Source='fixture-python'}} }}
function Test-Path {{ param($LiteralPath); return $false }}
function Start-Process {{
    [CmdletBinding()]param($FilePath,$WorkingDirectory,$WindowStyle,[switch]$PassThru,[string[]]$ArgumentList)
    $global:bg11Started.Add([pscustomobject]@{{file=$FilePath;arguments=$ArgumentList;window=$WindowStyle}})
    [pscustomobject]@{{Id=$global:bg11Started.Count}}
}}
& '{script}'
ConvertTo-Json -Compress -Depth 5 -InputObject @($global:bg11Started.ToArray())
"""
        result = subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NonInteractive', '-Command', wrapper],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        started = json.loads(next(line for line in result.stdout.splitlines() if line.startswith('[')))
        self.assertEqual(len(started), 7)
        self.assertEqual({option(p['arguments'], '-Queue') for p in started[:4]}, set(PROFILES))
        self.assertTrue(all(p['window'] == 'Hidden' for p in started))
        self.assertTrue(any('start_beat.ps1' in ' '.join(p['arguments']) for p in started))
        self.assertTrue(all(option(p['arguments'], '-ExecutionPolicy') == 'Bypass' for p in started[:5]))


if __name__ == '__main__':
    unittest.main()
