"""Actual owned child-process shutdown and actual memory-broker task delivery."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from celery import Celery
from celery.contrib.testing.worker import start_worker
import fakeredis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.commerce_runtime import supervise
from services.commerce_store import CommerceStore
from services.commerce_registry import RUN_TASK


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.store = CommerceStore(self.client)
        self.run = self.store.reserve('amazon', {'search_term': 'synthetic'}, '1')
        self.owner = 'a' * 32
        self.claimed = self.store.claim(self.run['run_id'], self.owner)
        self.directory = tempfile.TemporaryDirectory(prefix='commerce-supervisor-test-')
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.client.close)
        self.config = {'HBD_COMMERCE_LOG_DIR': self.directory.name, 'HBD_COMMERCE_STOP_GRACE_SECONDS': 5}
        self.process = None

    def child(self, script):
        def create(command, **options):
            # Use the real subprocess options, but execute no browser or scraper.
            self.process = subprocess.Popen([sys.executable, '-u', '-c', script], **options)
            return self.process
        return create

    def test_success_requires_child_result_not_only_zero_exit_code(self):
        status, reason = supervise(self.claimed, self.owner, self.store, self.config,
                                  popen=self.child('print("synthetic child")'), sleep=lambda _: time.sleep(0.01))
        self.assertEqual(status, 'FAILED')
        self.assertIn('without a verified completion', reason)
        self.assertIsNotNone(self.process.poll())

    def test_confirmed_child_result_is_used(self):
        self.store.mutate(self.run['run_id'], lambda r: r.update(child_result={'status': 'COMPLETED', 'reason': None}), owner=self.owner)
        status, reason = supervise(self.claimed, self.owner, self.store, self.config,
                                  popen=self.child('print("saved synthetic rows")'), sleep=lambda _: time.sleep(0.01))
        self.assertEqual(status, 'COMPLETED')
        self.assertIsNone(reason)

    def test_stop_kills_a_noncooperative_owned_process_after_grace(self):
        self.store.stop('amazon')
        tick = [0]
        def clock():
            tick[0] += 1
            return tick[0]
        status, reason = supervise(self.claimed, self.owner, self.store, self.config,
            popen=self.child('import time; time.sleep(120)'), sleep=lambda _: time.sleep(0.02), clock=clock)
        self.assertEqual(status, 'STOPPED')
        self.assertIsNotNone(self.process.poll())

    def test_broker_loss_stops_the_owned_child(self):
        with patch.object(self.store, 'heartbeat', side_effect=ConnectionError('synthetic broker lost')):
            status, reason = supervise(self.claimed, self.owner, self.store, self.config,
                popen=self.child('import time; time.sleep(120)'), sleep=lambda _: time.sleep(0.01))
        self.assertEqual(status, 'FAILED')
        self.assertIsNotNone(self.process.poll())
        self.assertNotIn('synthetic broker lost', reason)


class ActualWorkerTests(unittest.TestCase):
    def test_registered_commerce_task_delivers_to_real_worker_with_duplicate_suppression(self):
        from tasks import commerce_tasks
        app = Celery('commerce-actual-worker-test', broker='memory://', backend='cache+memory://', set_as_current=False)
        app.conf.update(task_default_queue='quick_commerce', task_ignore_result=False)
        self.addCleanup(app.close)
        client = fakeredis.FakeRedis(decode_responses=True)
        self.addCleanup(client.close)
        store = CommerceStore(client)
        run = store.reserve('amazon', {'search_term': 'synthetic'}, '1')
        deliveries = []
        # Bind the production task's actual run method, with external execution injected.
        function = commerce_tasks.run_commerce_scraper.run.__func__
        task = app.task(bind=True, name=RUN_TASK)(function)
        def execute(record, owner, state, config):
            deliveries.append(record['run_id'])
            return 'COMPLETED_EMPTY', 'Synthetic worker probe; no scraping'
        with patch.object(commerce_tasks, 'settings', return_value={'HBD_COMMERCE_ENABLED': 'true'}), \
                patch.object(commerce_tasks, 'store_for', return_value=store), \
                patch.object(commerce_tasks, 'supervise', side_effect=execute), \
                start_worker(app, pool='solo', perform_ping_check=False, shutdown_timeout=15):
            self.assertEqual(task.apply_async(kwargs={'run_id': run['run_id']}).get(timeout=10)['status'], 'COMPLETED_EMPTY')
            self.assertEqual(task.apply_async(kwargs={'run_id': run['run_id']}).get(timeout=10)['status'], 'duplicate_or_stopped')
        self.assertEqual(deliveries, [run['run_id']])
        self.assertEqual(store.history('amazon')[0]['status'], 'COMPLETED_EMPTY')


if __name__ == '__main__':
    unittest.main()
