"""Replay/rollback tests against supplied schema shapes, plus owned PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
import uuid

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.commerce_registry import PLATFORMS
from services.commerce_storage import SourceWriter, SOURCE_KEYS, SOURCE_TITLES, readiness_for


CONTRACT = json.loads((Path(__file__).parent / 'fixtures' / 'commerce_sources.json').read_text())
SAMPLES = {
    'amazon': dict(asin='A001', title='Synthetic tea', reviews='120+', boughtInLastMonth='100+', price=12.50),
    'bigbasket': dict(sku_id='1001', product_name='Synthetic tea', selling_price=12.50, main_category='Groceries'),
    'blinkit': dict(product_id='1001', product_name='Synthetic tea', price=12.50, availability=True),
    'dmart': dict(ASIN='D001', Product_name='Synthetic tea', price='12.50', availability=1),
    'flipkart': dict(product_id='F001', product_name='Synthetic tea', price=12.50),
    'indiamart': dict(asin='I001', product_name='Synthetic tea', Price='12.50/pack', gst_registration_date='Since 2020'),
    'jiomart': dict(sku_id='J001', product_name='Synthetic tea', price=12.50, last_seen_at=datetime(2026, 12, 6)),
    'zepto': dict(sku_id='Z001', product_name='Synthetic tea', product_description='Actual description column', selling_price=12, availability=1),
}


def make_tables(engine, schema=None):
    metadata = sa.MetaData(schema=schema)
    for name, columns in CONTRACT['tables'].items():
        built = []
        for column, specification in columns.items():
            value = specification.rstrip('!')
            if value.startswith('varchar'):
                dtype = sa.String(int(re.search(r'\d+', value).group()))
            elif value.startswith('numeric'):
                precision, scale = map(int, re.findall(r'\d+', value))
                dtype = sa.Numeric(precision, scale)
            else:
                dtype = {'bigint': sa.BigInteger, 'integer': sa.Integer, 'text': sa.Text,
                         'boolean': sa.Boolean, 'float': sa.Float, 'timestamp': sa.DateTime}[value]()
            primary = CONTRACT['primary_keys'].get(name) == column
            if primary and column == 'id' and isinstance(dtype, sa.BigInteger):
                dtype = dtype.with_variant(sa.Integer, 'sqlite')
            built.append(sa.Column(column, dtype, primary_key=primary, nullable=not specification.endswith('!'),
                                   autoincrement=True if primary and column == 'id' else 'auto'))
        sa.Table(name, metadata, *built)
    metadata.create_all(engine)
    return metadata


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.engine = sa.create_engine('sqlite://')
        self.schema = None
        self.metadata = make_tables(self.engine)
        self.addCleanup(self.engine.dispose)

    def table(self, platform):
        name = PLATFORMS[platform]['table']
        return self.metadata.tables[(self.schema + '.' if self.schema else '') + name]

    def writer(self, platform, **kwargs):
        return SourceWriter(self.engine, self.schema, PLATFORMS[platform]['table'], SOURCE_KEYS[platform],
            required=[SOURCE_TITLES.get(platform, 'product_name')], **kwargs)

    def test_all_eight_sources_insert_then_update_without_replay_duplicates(self):
        for platform, record in SAMPLES.items():
            with self.subTest(platform=platform):
                writer = self.writer(platform)
                self.assertEqual(writer.put([record])['inserted'], 1)
                self.assertEqual(writer.put([record])['updated'], 1)
                with self.engine.connect() as conn:
                    self.assertEqual(conn.scalar(sa.select(sa.func.count()).select_from(self.table(platform))), 1)

    def test_actual_bigbasket_zepto_and_amazon_types_are_preserved(self):
        for platform in ('amazon', 'bigbasket', 'zepto'):
            self.writer(platform).put([SAMPLES[platform]])
        with self.engine.connect() as conn:
            amazon = conn.execute(sa.select(self.table('amazon'))).mappings().one()
            self.assertEqual(amazon['reviews'], '120+')
            self.assertEqual(amazon['boughtInLastMonth'], '100+')
            bb = conn.execute(sa.select(self.table('bigbasket'))).mappings().one()
            self.assertEqual(bb['sku_id'], 1001)
            self.assertEqual(bb['product_name'], 'Synthetic tea')
            zepto = conn.execute(sa.select(self.table('zepto'))).mappings().one()
            self.assertEqual(zepto['product_description'], 'Actual description column')

    def test_missing_optional_values_preserve_existing_and_no_category_or_brand_is_invented(self):
        writer = self.writer('blinkit')
        writer.put([dict(SAMPLES['blinkit'], brand='Existing brand', brand_id=42)])
        writer.put([dict(SAMPLES['blinkit'], brand=None)])
        with self.engine.connect() as conn:
            row = conn.execute(sa.select(self.table('blinkit'))).mappings().one()
        self.assertEqual(row['brand'], 'Existing brand')
        self.assertEqual(row['brand_id'], 42)
        self.assertIsNone(row['category_id'])

    def test_duplicates_in_existing_legacy_source_fail_instead_of_updating_ambiguous_rows(self):
        table = self.table('amazon')
        with self.engine.begin() as conn:
            conn.execute(table.insert(), [SAMPLES['amazon'], SAMPLES['amazon']])
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.writer('amazon').put([SAMPLES['amazon']])

    def test_repeated_identity_inside_batch_and_invalid_values(self):
        writer = self.writer('zepto')
        result = writer.put([SAMPLES['zepto'], SAMPLES['zepto'], {'sku_id': 'invalid'},
                             dict(SAMPLES['zepto'], sku_id='bad', selling_price='not-a-price')])
        self.assertEqual(result, {'inserted': 1, 'updated': 1, 'rejected': 2})

    def test_failed_second_transaction_keeps_only_confirmed_first_batch(self):
        metadata = sa.MetaData(schema=self.schema)
        table = sa.Table('rollback_probe', metadata, sa.Column('sku', sa.String, primary_key=True),
            sa.Column('price', sa.Integer), sa.CheckConstraint('price >= 0'))
        table.create(self.engine)
        reports = []
        writer = SourceWriter(self.engine, self.schema, 'rollback_probe', ['sku'], report=lambda **counts: reports.append(counts))
        records = [{'sku': str(i), 'price': 1} for i in range(100)] + [{'sku': 'bad', 'price': -1}]
        with self.assertRaises(sa.exc.IntegrityError):
            writer.put(records)
        with self.engine.connect() as conn:
            self.assertEqual(conn.scalar(sa.select(sa.func.count()).select_from(table)), 100)
        self.assertEqual(sum(item.get('inserted', 0) for item in reports), 100)

    def test_lost_ownership_before_commit_rolls_back_unconfirmed_writes(self):
        class LostLease(BaseException):
            pass
        def lost():
            raise LostLease()
        writer = self.writer('amazon', commit_guard=lost)
        with self.assertRaises(LostLease):
            writer.put([SAMPLES['amazon']])
        with self.engine.connect() as conn:
            self.assertEqual(conn.scalar(sa.select(sa.func.count()).select_from(self.table('amazon'))), 0)


@unittest.skipUnless(os.getenv('COMMERCE_TEST_PG_PROFILE'), 'Requires the owned disposable PostgreSQL runner')
class PostgreSQLStorageTests(StorageTests):
    def setUp(self):
        profile_path = Path(os.environ['COMMERCE_TEST_PG_PROFILE']).resolve()
        profile = json.loads(profile_path.read_text())
        directory = Path(profile['cluster_directory']).resolve()
        if (not profile.get('owned_cluster') or profile['host'] != '127.0.0.1'
                or directory.parent != Path(tempfile.gettempdir()).resolve()
                or not directory.name.startswith('bg113-owned-pg-') or profile_path.parent != directory
                or not profile['database'].startswith('bg113_test_')):
            raise RuntimeError('Refusing an unowned PostgreSQL test profile')
        self.engine = sa.create_engine(sa.URL.create('postgresql+psycopg2', username=profile['user'],
            host=profile['host'], port=profile['port'], database=profile['database']),
            connect_args={'passfile': profile['passfile'], 'sslmode': 'disable', 'connect_timeout': 5}, pool_size=8)
        self.schema = 'commerce_test_' + uuid.uuid4().hex[:12]
        with self.engine.begin() as conn:
            conn.execute(sa.schema.CreateSchema(self.schema))
        self.metadata = make_tables(self.engine, self.schema)
        self.addCleanup(self.cleanup_schema)

    def cleanup_schema(self):
        # Schema name is generated here; this engine is bound to the verified owned profile.
        with self.engine.begin() as conn:
            conn.execute(sa.schema.DropSchema(self.schema, cascade=True))
        self.engine.dispose()

    def test_real_postgres_advisory_lock_serializes_legacy_table_without_unique_identity(self):
        writers = [self.writer('amazon') for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda writer: writer.put([SAMPLES['amazon']]), writers))
        self.assertEqual(sum(result['inserted'] for result in results), 1)
        self.assertEqual(sum(result['updated'] for result in results), 7)
        with self.engine.connect() as conn:
            self.assertEqual(conn.scalar(sa.select(sa.func.count()).select_from(self.table('amazon'))), 1)

    def test_readiness_checks_actual_database_and_all_eight_shapes(self):
        settings = {'HBD_COMMERCE_DATABASE': self.engine.url.database,
            'HBD_COMMERCE_TASK_SCHEMA': self.schema,
            'HBD_COMMERCE_SOURCE_TABLES': {p: {'schema': self.schema, 'table': spec['table']} for p, spec in PLATFORMS.items()}}
        ready = readiness_for(self.engine, settings)
        for platform in PLATFORMS:
            self.assertTrue(ready(platform)['ready'], ready(platform))
        settings['HBD_COMMERCE_DATABASE'] = 'different_database'
        self.assertFalse(readiness_for(self.engine, settings)('amazon')['ready'])


if __name__ == '__main__':
    unittest.main()
