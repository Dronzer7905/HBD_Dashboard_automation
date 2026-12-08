"""Synthetic BG-1.2 clocks, fail-closed Beat publishing and runner contracts."""
import configparser
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import pickle
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from celery import Celery
from celery.beat import ScheduleEntry, PersistentScheduler
from celery.contrib.testing.worker import start_worker
import yaml

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
from celery_queues import configure_task_queues
from celery_schedules import configure_scraper_schedules, scraper_schedules
from celery_scheduler import VerifiedScheduler, worker_accepts


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.app = Celery('bg12-test', broker='memory://', backend='cache+memory://', set_as_current=False)
        self.app.conf.update(timezone='UTC', task_ignore_result=False)
        configure_task_queues(self.app)
        self.addCleanup(self.app.close)

    def test_ist_calendar_boundaries_and_persistence(self):
        cases = [
            ('quick-commerce-daily-2am', datetime(2026, 12, 4, 20, 30, tzinfo=timezone.utc)),
            ('zomato-menus-twice-weekly', datetime(2026, 12, 7, 21, 30, tzinfo=timezone.utc)),
            ('zomato-menus-twice-weekly', datetime(2026, 12, 9, 21, 30, tzinfo=timezone.utc)),
            ('gdrive-heavy-sync-weekly', datetime(2026, 12, 5, 19, 30, tzinfo=timezone.utc)),
        ]
        for key, instant in cases:
            with self.subTest(key=key, instant=instant):
                schedule = pickle.loads(pickle.dumps(scraper_schedules()[key]['schedule']))
                schedule.app = self.app
                schedule.nowfun = lambda: instant
                self.assertTrue(schedule.is_due(instant - timedelta(seconds=1)).is_due)
                schedule.nowfun = lambda: instant - timedelta(seconds=1)
                self.assertFalse(schedule.is_due(instant - timedelta(seconds=2)).is_due)

    def test_news_is_a_true_45_minute_interval(self):
        self.assertEqual(scraper_schedules()['news-scraper-every-45-mins']['schedule'], timedelta(minutes=45))

    def test_opt_in_and_registered_task_required_while_maintenance_is_preserved(self):
        self.app.conf.beat_schedule = {'maintenance': {'task': 'existing', 'schedule': 300}}
        definitions = scraper_schedules()
        enabled = ','.join(definitions)
        configure_scraper_schedules(self.app, {'HBD_ENABLED_SCRAPER_SCHEDULES': enabled})
        self.assertEqual(set(self.app.conf.beat_schedule), {'maintenance'})
        name = definitions['news-scraper-every-45-mins']['task']
        def synthetic_news():
            return None
        self.app.task(name=name, shared=False)(synthetic_news)
        configure_scraper_schedules(self.app, {'HBD_ENABLED_SCRAPER_SCHEDULES': enabled})
        self.assertEqual(set(self.app.conf.beat_schedule), {'maintenance', 'news-scraper-every-45-mins'})
        configure_scraper_schedules(self.app, {})
        self.assertEqual(set(self.app.conf.beat_schedule), {'maintenance'})
        self.assertEqual(self.app.conf.timezone, 'UTC')
        with self.assertRaises(ValueError):
            configure_scraper_schedules(self.app, {'HBD_ENABLED_SCRAPER_SCHEDULES': 'typo'})
        with self.assertRaises(ValueError):
            configure_scraper_schedules(self.app, {'HBD_SCRAPER_TIMEZONE': 'typo'})

    def scheduler(self):
        scheduler = object.__new__(VerifiedScheduler)
        scheduler.app = self.app
        scheduler.store = Mock()
        scheduler.token = 'owned-token'
        scheduler.last_renewal = None
        return scheduler

    def test_disabling_a_schedule_removes_its_persisted_entry(self):
        def synthetic_news():
            return None
        self.app.task(name='tasks.news.crawl_local_news_feeds', shared=False)(synthetic_news)
        self.app.conf.beat_schedule = {'maintenance': {'task': 'existing', 'schedule': 300}}
        key = 'news-scraper-every-45-mins'
        configure_scraper_schedules(self.app, {'HBD_ENABLED_SCRAPER_SCHEDULES': key})
        with tempfile.TemporaryDirectory(prefix='bg12-persist-') as directory:
            filename = str(Path(directory) / 'schedule')
            first = VerifiedScheduler(app=self.app, schedule_filename=filename)
            self.assertIn(key, first.schedule)
            first.close()
            configure_scraper_schedules(self.app, {})
            second = VerifiedScheduler(app=self.app, schedule_filename=filename)
            try:
                self.assertNotIn(key, second.schedule)
                self.assertIn('maintenance', second.schedule)
            finally:
                second.close()

    def test_competing_runner_and_broker_failure_cannot_publish(self):
        scheduler = self.scheduler()
        scheduler.store.set.return_value = False
        scheduler.store.eval.return_value = 0
        with patch.object(PersistentScheduler, 'tick') as tick:
            self.assertEqual(scheduler.tick(), 10)
            tick.assert_not_called()
        scheduler.store.set.side_effect = ConnectionError('synthetic broker offline')
        self.assertFalse(scheduler.owns_lease(force=True))

    def test_expired_lease_is_rechecked_after_slow_inspection(self):
        scheduler = self.scheduler()
        entry = ScheduleEntry(name='probe', task='celery.backend_cleanup', schedule=60, app=self.app)
        with patch('celery_scheduler.worker_accepts', return_value=True), \
                patch.object(scheduler, 'owns_lease', return_value=False), \
                patch.object(PersistentScheduler, 'apply_entry') as publish:
            scheduler.apply_entry(entry)
            publish.assert_not_called()

    def test_unregistered_task_and_absent_consumer_are_skipped(self):
        scheduler = self.scheduler()
        for task in ['missing.synthetic.task', 'celery.backend_cleanup']:
            entry = ScheduleEntry(name='probe', task=task, schedule=60, app=self.app)
            with patch('celery_scheduler.worker_accepts', return_value=False), \
                    patch.object(PersistentScheduler, 'apply_entry') as publish:
                scheduler.apply_entry(entry)
                publish.assert_not_called()

    def test_registration_and_queue_must_belong_to_same_worker(self):
        from contextlib import nullcontext
        entry = ScheduleEntry(name='probe', task='tasks.news.synthetic', schedule=60, app=self.app)
        inspector = Mock()
        inspector.registered.return_value = {'a': [entry.task], 'b': []}
        inspector.active_queues.return_value = {'a': [{'name': 'default'}], 'b': [{'name': 'fast_news'}]}
        with patch.object(self.app, 'connection_for_write', return_value=nullcontext(Mock())), \
                patch.object(self.app.control, 'inspect', return_value=inspector):
            self.assertFalse(worker_accepts(self.app, entry))
            inspector.active_queues.return_value['a'] = [{'name': 'fast_news'}]
            self.assertTrue(worker_accepts(self.app, entry))

    def test_real_beat_publishes_to_real_worker(self):
        @self.app.task(name='tasks.news.bg12_probe', shared=False)
        def probe():
            return 'Beat reached isolated worker'

        self.app.conf.beat_schedule = {'probe': {'task': probe.name, 'schedule': 0.01}}
        with tempfile.TemporaryDirectory(prefix='bg12-beat-') as directory:
            scheduler = VerifiedScheduler(app=self.app, schedule_filename=str(Path(directory) / 'schedule'))
            # Memory transport for actual Celery messages; fake only the Redis lease.
            scheduler.store = Mock()
            scheduler.store.set.return_value = True
            try:
                with start_worker(self.app, pool='solo', queues=['fast_news'], perform_ping_check=False):
                    entry = scheduler.schedule['probe']
                    entry.last_run_at = self.app.now() - timedelta(seconds=1)
                    self.assertTrue(worker_accepts(self.app, entry))
                    delivered = []
                    original = scheduler.apply_async
                    def capture(*args, **kwargs):
                        result = original(*args, **kwargs)
                        delivered.append(result)
                        return result
                    with patch.object(scheduler, 'apply_async', side_effect=capture) as publish:
                        scheduler.tick()
                        self.assertEqual(publish.call_count, 1)
                    self.assertEqual(delivered[0].get(timeout=10), 'Beat reached isolated worker')
            finally:
                scheduler.close()

    def test_all_process_managers_supply_one_standalone_beat(self):
        services = yaml.safe_load((BACKEND / 'docker-compose.yml').read_text(encoding='utf-8'))['services']
        self.assertIn('--scheduler celery_scheduler:VerifiedScheduler', services['beat']['command'])
        self.assertEqual(services['beat']['volumes'], ['beat_state:/app/tmp/beat'])
        parser = configparser.ConfigParser()
        parser.read(ROOT / 'supervisord.conf')
        self.assertIn('--scheduler celery_scheduler:VerifiedScheduler', parser['program:beat']['command'])
        self.assertFalse(any(' -B' in service.get('command', '') for service in services.values()))
        if shutil.which('node'):
            result = subprocess.run(['node', '-e', "console.log(JSON.stringify(require('./ecosystem.config.js').apps))"],
                                    cwd=BACKEND, capture_output=True, text=True, timeout=10, check=True)
            beat = [app for app in json.loads(result.stdout) if app['name'] == 'beat']
            self.assertEqual(len(beat), 1)
            self.assertEqual(beat[0]['instances'], 1)
        script = (BACKEND / 'start_beat.ps1').read_text(encoding='utf-8')
        self.assertIn('--scheduler celery_scheduler:VerifiedScheduler', script)


if __name__ == '__main__':
    unittest.main()
