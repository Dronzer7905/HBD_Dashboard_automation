"""Synthetic Redis/API/scheduling tests. No scraper or company connection starts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import fakeredis
from flask import Flask
from flask_jwt_extended import create_access_token
import redis
import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.commerce_registry import arguments, default_schedule, next_run, PLATFORMS, source_settings
from services.commerce_store import CommerceStore
from services.commerce_service import dispatch_due, trigger
from services.ingestion_storage import IngestionError


READY = lambda platform: {'ready': True, 'reason': 'synthetic verified source'}
CONFIG = {'HBD_COMMERCE_ENABLED': 'true'}


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.now = 10000.0
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.store = CommerceStore(self.client, clock=lambda: self.now)
        self.dispatch = Mock()
        self.addCleanup(self.client.close)

    def schedule(self, platform='amazon', **changes):
        value = default_schedule(platform)
        value.pop('revision')
        value.update(arguments={'search_term': 'tea', 'pages': 1}, enabled=True, **changes)
        return self.store.save_schedule(platform, value)

    def reserve(self, platform='amazon'):
        values = {'search_term': 'tea'} if platform in {'amazon', 'indiamart'} else {'pincode': '411001'}
        return self.store.reserve(platform, values, '1')

    def test_all_eight_schedules_default_disabled_and_staggered(self):
        schedules = [self.store.schedule(platform) for platform in PLATFORMS]
        self.assertEqual(len(schedules), 8)
        self.assertTrue(all(not item['enabled'] for item in schedules))
        self.assertEqual(len({item['time'] for item in schedules}), 8)

    def test_strict_platform_arguments_and_single_location(self):
        for payload in [{'pages': True}, {'pages': 0}, {'pages': 21}, {'search_term': 'x', 'shell': 'whoami'}]:
            with self.assertRaises(IngestionError):
                arguments('amazon', payload)
        for value in ['all', '000000', '411001,400001', '41100x']:
            with self.assertRaises(IngestionError):
                arguments('zepto', {'pincodes': value})
        self.assertEqual(arguments('zepto', {'pincodes': '411001'})['pincodes'], '411001')
        with self.assertRaises(IngestionError):
            source_settings({'HBD_COMMERCE_SOURCE_TABLES': '{"amazon":{"schema":"public;DROP","table":"x"}}'})

    def test_manual_run_disabled_and_unready_cannot_publish(self):
        for settings, ready in [({}, READY), (CONFIG, lambda p: {'ready': False, 'reason': 'missing'})]:
            with self.assertRaises(IngestionError):
                trigger('amazon', {'arguments': {'search_term': 'tea'}}, '1', settings, self.store, self.dispatch, ready)
        self.dispatch.assert_not_called()

    def test_duplicate_requests_share_one_run_and_one_publication(self):
        first = trigger('amazon', {'arguments': {'search_term': 'tea'}}, '1', CONFIG, self.store, self.dispatch, READY)
        second = trigger('amazon', {'arguments': {'search_term': 'tea'}}, '1', CONFIG, self.store, self.dispatch, READY)
        self.assertEqual(first['run_id'], second['run_id'])
        self.assertTrue(second['existing'])
        self.assertEqual(self.dispatch.call_count, 1)

    def test_concurrent_reservations_never_create_parallel_platform_runs(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.reserve(), range(8)))
        self.assertEqual(len({result['run_id'] for result in results}), 1)
        self.assertEqual(len(self.store.history('amazon')), 1)

    def test_ist_previous_day_and_no_catchup(self):
        schedule = self.schedule(time='02:00', days=[1])  # Tuesday IST
        due = datetime(2026, 12, 7, 20, 30, tzinfo=timezone.utc)  # Monday UTC
        result = dispatch_due(CONFIG, self.store, self.dispatch, READY, due)
        self.assertEqual(len(result['queued']), 1)
        dispatch_due(CONFIG, self.store, self.dispatch, READY, due)
        self.assertEqual(self.dispatch.call_count, 1)
        next_time = next_run(schedule, due)
        self.assertTrue(next_time.startswith('2026-12-15T02:00'))

    def test_pause_and_revision_change_prevent_stale_schedule_publish(self):
        old = self.schedule()
        self.store.pause_all()
        self.assertIsNone(self.store.reserve('amazon', old['arguments'], 'scheduler',
            occurrence='2026-12-07T02:00', revision=old['revision']))
        self.assertTrue(all(not self.store.schedule(p)['enabled'] for p in PLATFORMS))
        self.assertEqual(dispatch_due({}, self.store, self.dispatch, READY), {'enabled': False, 'queued': []})

    def test_enabled_start_times_must_differ(self):
        self.schedule()
        body = dict(enabled=True, time='02:00', days=[0], arguments={'pincode': '411001'})
        with self.assertRaises(IngestionError):
            self.store.save_schedule('blinkit', body)
        body['time'] = '02:30'
        self.store.save_schedule('blinkit', body)

    def test_publication_uncertainty_is_recovered_with_same_run(self):
        self.dispatch.side_effect = ConnectionError('synthetic acknowledgement lost')
        run = trigger('amazon', {'arguments': {'search_term': 'tea'}}, '1', CONFIG, self.store, self.dispatch, READY)
        self.assertFalse(run['publication_confirmed'])
        self.dispatch.side_effect = None
        dispatch_due(CONFIG, self.store, self.dispatch, READY)
        self.assertEqual(self.dispatch.call_args.kwargs['task_id'], run['run_id'])
        self.assertEqual(len(self.store.history('amazon')), 1)

    def test_confirmed_waiting_delivery_does_not_accumulate_duplicate_messages(self):
        run = trigger('amazon', {'arguments': {'search_term': 'tea'}}, '1', CONFIG, self.store, self.dispatch, READY)
        self.now += 120
        dispatch_due(CONFIG, self.store, self.dispatch, READY)
        self.assertEqual(self.dispatch.call_count, 1)
        self.assertEqual(self.store.active('amazon')['run_id'], run['run_id'])

    def test_stop_queued_run_prevents_delayed_delivery(self):
        run = self.reserve()
        self.store.stop('amazon')
        self.assertIsNone(self.store.claim(run['run_id'], 'owner'))
        self.store.published(run['run_id'], True)
        self.assertEqual(self.store.run(run['run_id'])['status'], 'STOPPED')

    def test_global_capacity_lease_renewal_and_owner_checked_finish(self):
        one, two = self.reserve(), self.reserve('blinkit')
        claimed = self.store.claim(one['run_id'], 'owner')
        self.assertEqual(claimed['attempt'], 1)
        self.assertTrue(self.store.claim(two['run_id'], 'other')['capacity_full'])
        self.assertIsNone(self.store.claim(one['run_id'], 'duplicate'))
        self.assertIsNone(self.store.finish(one['run_id'], 'wrong-owner', 'FAILED'))
        self.assertEqual(self.store.active('amazon')['run_id'], one['run_id'])
        self.store.stop('amazon')
        self.assertTrue(self.store.heartbeat(one['run_id'], 'owner')['stop_requested'])
        self.store.finish(one['run_id'], 'owner', 'STOPPED')
        self.assertIsNone(self.store.active('amazon'))
        self.assertEqual(self.store.claim(two['run_id'], 'other')['status'], 'RUNNING')

    def test_worker_loss_requeues_same_run_and_keeps_checkpoint(self):
        run = self.reserve()
        self.store.claim(run['run_id'], 'old')
        self.store.mutate(run['run_id'], lambda r: r.update(checkpoint=['page:1']), owner='old')
        self.now += 1000
        self.client.delete(self.store.key('lease', run['run_id']))
        recovered = self.store.reconcile('amazon')
        self.assertEqual(recovered['status'], 'QUEUED')
        self.assertEqual(recovered['checkpoint'], ['page:1'])
        current = self.store.claim(run['run_id'], 'new')
        self.assertEqual(current['attempt'], 2)
        self.assertIsNone(self.store.finish(run['run_id'], 'old', 'COMPLETED'))

    def test_expired_queue_does_not_launch_and_history_retains_failure(self):
        run = self.reserve()
        self.now += self.store.queue_seconds + 1
        self.assertIsNone(self.store.claim(run['run_id'], 'owner'))
        self.assertEqual(self.store.history('amazon')[0]['status'], 'QUEUE_EXPIRED')

    def test_manual_resume_reuses_only_matching_failed_scope(self):
        run = self.reserve()
        self.store.claim(run['run_id'], 'owner')
        self.store.mutate(run['run_id'], lambda r: r.update(checkpoint=['page:1']), owner='owner')
        self.store.finish(run['run_id'], 'owner', 'STOPPED')
        resumed = self.store.reserve('amazon', {'search_term': 'tea', 'resume': True}, '1')
        self.assertEqual(resumed['checkpoint'], ['page:1'])
        self.assertEqual(resumed['resume_root'], run['run_id'])
        self.store.stop('amazon')
        fresh = self.store.reserve('amazon', {'search_term': 'coffee', 'resume': True}, '1')
        self.assertNotIn('checkpoint', fresh)


class CommerceApiTests(unittest.TestCase):
    def setUp(self):
        from extensions import db, jwt
        from routes.commerce_routes import commerce_bp
        self.app = Flask('commerce-test')
        self.app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://', JWT_SECRET_KEY='test-only-' * 8,
            SCHEDULER_OPERATOR_IDS='1', HBD_COMMERCE_ENABLED='true')
        db.init_app(self.app)
        jwt.init_app(self.app)
        self.app.register_blueprint(commerce_bp, url_prefix='/api')
        with self.app.app_context():
            self.engine = db.engine
            users = sa.Table('users', sa.MetaData(), sa.Column('id', sa.Integer, primary_key=True))
            users.create(self.engine)
            with self.engine.begin() as connection:
                connection.execute(users.insert(), [{'id': 1}, {'id': 2}])
            self.headers = {'Authorization': 'Bearer ' + create_access_token(identity='1')}
            self.viewer = {'Authorization': 'Bearer ' + create_access_token(identity='2')}
        self.redis = fakeredis.FakeRedis(decode_responses=True)
        self.store = CommerceStore(self.redis)
        self.dispatch = Mock()
        for target, replacement in [('routes.commerce_routes.service.store_for', lambda settings: self.store),
                                    ('routes.commerce_routes.readiness_for', lambda engine, settings: READY),
                                    ('routes.commerce_routes.dispatch', self.dispatch)]:
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = self.app.test_client()
        self.addCleanup(self.redis.close)
        self.addCleanup(self.engine.dispose)

    def test_admin_authentication_and_operator_allowlist(self):
        self.assertEqual(self.client.get('/api/commerce/scrapers').status_code, 401)
        self.assertEqual(self.client.get('/api/commerce/scrapers', headers=self.viewer).status_code, 403)
        self.app.config['SCHEDULER_OPERATOR_IDS'] = ''
        self.assertEqual(self.client.get('/api/commerce/scrapers', headers=self.headers).status_code, 403)

    def test_all_eight_status_and_real_mutations(self):
        response = self.client.get('/api/commerce/scrapers', headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json['scrapers']), 8)
        self.assertTrue(all(not p['schedule']['enabled'] for p in response.json['scrapers']))
        run = self.client.post('/api/commerce/scrapers/amazon/run', headers=self.headers,
                               json={'arguments': {'search_term': 'tea'}})
        self.assertEqual(run.status_code, 202, run.json)
        run_id = run.json['run_id']
        self.assertEqual(self.client.get('/api/tasks/' + run_id, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.post('/api/commerce/scrapers/amazon/stop', headers=self.headers, json={}).json['status'], 'STOPPED')
        self.assertEqual(self.client.post('/api/commerce/scrapers/pause-all', headers=self.headers, json={}).status_code, 200)

    def test_unknown_task_injection_and_bad_arguments_never_publish(self):
        for platform, body, status in [('unknown', {}, 404), ('amazon', {'arguments': {'shell': 'x'}}, 400),
                                      ('amazon', {'task_id': 'x'}, 400)]:
            response = self.client.post('/api/commerce/scrapers/' + platform + '/run', headers=self.headers, json=body)
            self.assertEqual(response.status_code, status, response.json)
        self.dispatch.assert_not_called()

    def test_disabled_run_and_redis_failure_are_explicit(self):
        self.app.config['HBD_COMMERCE_ENABLED'] = 'false'
        response = self.client.post('/api/commerce/scrapers/amazon/run', headers=self.headers, json={'arguments': {'search_term': 'tea'}})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json['code'], 'scraping_disabled')
        with patch.object(self.redis, 'get', side_effect=redis.ConnectionError('private-test-secret')):
            response = self.client.get('/api/commerce/scrapers', headers=self.headers)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private-test-secret', json.dumps(response.json))


if __name__ == '__main__':
    unittest.main()
