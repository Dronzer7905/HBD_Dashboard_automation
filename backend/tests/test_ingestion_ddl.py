"""Actual DBA SQL integration tests, exclusively in the owned PostgreSQL runner."""
import os
import unittest
import uuid

import psycopg2
import sqlalchemy as sa

import test_ingestion as fixture
from services.ingestion_store import require_schema


@unittest.skipUnless(os.getenv('INGESTION_TEST_PG_PROFILE'), 'DBA SQL requires the owned PostgreSQL runner')
class BronzeDDLTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.IngestionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.engine = self.fixture.engine
        self.batches = self.fixture.batches

    def apply(self, **overrides):
        fixture.apply_bronze_ddl(self.engine, overrides)

    def test_actual_ddl_matches_runtime_contract_identity_and_indexes(self):
        require_schema(self.engine)
        with self.engine.connect() as connection:
            count = connection.scalar(sa.text("""SELECT count(*) FROM pg_constraint c
                JOIN pg_class r ON r.oid=c.conrelid JOIN pg_namespace n ON n.oid=r.relnamespace
                WHERE n.nspname='bronze_staging' AND r.relname IN
                  ('raw_ingest_batches','raw_businesses','quarantine_records') AND c.contype<>'n'"""))
            self.assertEqual(count, 11)
            indexes = connection.scalar(sa.text("""SELECT count(*) FROM pg_index i
                JOIN pg_class r ON r.oid=i.indrelid JOIN pg_namespace n ON n.oid=r.relnamespace
                WHERE n.nspname='bronze_staging' AND r.relname IN
                  ('raw_ingest_batches','raw_businesses','quarantine_records')
                  AND i.indisvalid AND i.indisunique"""))
            self.assertEqual(indexes, 6)
            for table in ['raw_businesses', 'quarantine_records']:
                identity = connection.scalar(sa.text("""SELECT attidentity FROM pg_attribute
                    WHERE attrelid=to_regclass(:relation) AND attname='id'"""),
                    {'relation': 'bronze_staging.'+table})
                self.assertEqual(identity, 'd')
        inspector = sa.inspect(self.engine)
        columns = {c['name']: c for c in inspector.get_columns('raw_ingest_batches', schema='bronze_staging')}
        self.assertTrue(all(str(columns[c]['default']) == '0'
                            for c in ['processed_rows', 'valid_count', 'quarantine_count']))

    def test_rerun_preserves_records_checkpoints_and_identity_sequences(self):
        _, batch_id = self.fixture.batch()
        self.fixture.run_batch(batch_id)
        before = self.fixture.get_progress(batch_id).json
        with self.engine.connect() as connection:
            ids = connection.execute(sa.select(self.fixture.businesses.c.id).order_by(
                self.fixture.businesses.c.id)).scalars().all()
            relation = connection.scalar(sa.text("SELECT 'bronze_staging.raw_businesses'::regclass::oid"))
            sequence = connection.scalar(sa.text("SELECT pg_get_serial_sequence('bronze_staging.raw_businesses','id')"))
        self.apply()
        self.apply()
        self.assertEqual(self.fixture.get_progress(batch_id).json, before)
        with self.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.text("SELECT 'bronze_staging.raw_businesses'::regclass::oid")), relation)
            self.assertEqual(connection.scalar(sa.text("SELECT pg_get_serial_sequence('bronze_staging.raw_businesses','id')")), sequence)
        _, another = self.fixture.batch()
        self.fixture.run_batch(another)
        with self.engine.connect() as connection:
            next_ids = connection.execute(sa.select(self.fixture.businesses.c.id).where(
                self.fixture.businesses.c.batch_id == another)).scalars().all()
        self.assertTrue(min(next_ids) > max(ids))

    def test_write_guards_refuse_unconfirmed_or_wrong_targets(self):
        self.batches.metadata.drop_all(self.engine)
        cases = [{'environment': ''}, {'environment': 'production'}, {'target_database': 'wrong_database'},
                 {'confirm_write': ''}, {'confirm_write': 'yes'}]
        for settings in cases:
            with self.subTest(settings=settings):
                with self.assertRaisesRegex(psycopg2.Error, 'explicit non-production'):
                    self.apply(**settings)
                self.assertFalse(sa.inspect(self.engine).has_table('raw_ingest_batches', schema='bronze_staging'))

    def test_incompatible_columns_roll_back_other_new_tables(self):
        self.fixture.quarantine.drop(self.engine)
        with self.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_businesses ALTER COLUMN business_name TYPE varchar(200)')
        with self.assertRaisesRegex(psycopg2.Error, 'incompatible column contract'):
            self.apply()
        inspector = sa.inspect(self.engine)
        self.assertFalse(inspector.has_table('quarantine_records', schema='bronze_staging'))
        columns = {c['name']: c for c in inspector.get_columns('raw_businesses', schema='bronze_staging')}
        self.assertEqual(columns['business_name']['type'].length, 200)

    def test_missing_foreign_key_is_refused_without_repair(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_businesses DROP CONSTRAINT fk_bg113_business_batch')
        with self.assertRaisesRegex(psycopg2.Error, 'constraint/index fk_bg113_business_batch'):
            self.apply()
        self.assertEqual(sa.inspect(self.engine).get_foreign_keys('raw_businesses', schema='bronze_staging'), [])

    def test_weakened_counter_check_and_unexpected_unique_index_are_refused(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_ingest_batches DROP CONSTRAINT ck_bg113_batch_balance')
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_ingest_batches ADD CONSTRAINT ck_bg113_batch_balance CHECK (processed_rows >= 0)')
        with self.assertRaisesRegex(psycopg2.Error, 'counter constraint ck_bg113_batch_balance'):
            self.apply()
        with self.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_ingest_batches DROP CONSTRAINT ck_bg113_batch_balance')
            connection.exec_driver_sql('ALTER TABLE bronze_staging.raw_ingest_batches ADD CONSTRAINT ck_bg113_batch_balance CHECK (processed_rows = valid_count + quarantine_count)')
            connection.exec_driver_sql('CREATE UNIQUE INDEX unexpected_business_name ON bronze_staging.raw_businesses(business_name)')
        with self.assertRaisesRegex(psycopg2.Error, 'unexpected constraints or unique indexes'):
            self.apply()

    def test_counter_constraints_reject_invalid_updates(self):
        _, batch_id = self.fixture.batch()
        for values in [dict(processed_rows=-1, valid_count=-1), dict(processed_rows=2, valid_count=1),
                       dict(total_rows=-1)]:
            with self.subTest(values=values):
                with self.assertRaises(sa.exc.IntegrityError):
                    with self.engine.begin() as connection:
                        connection.execute(self.batches.update().where(self.batches.c.batch_id == batch_id).values(**values))
        self.assertEqual(self.fixture.get_progress(batch_id).json['processed_rows'], 0)

    def test_checkpoint_unique_keys_and_batch_foreign_keys_enforced(self):
        _, batch_id = self.fixture.batch()
        self.fixture.run_batch(batch_id)
        table = self.fixture.businesses
        with self.engine.connect() as connection:
            existing = dict(connection.execute(sa.select(table)).mappings().first())
        existing.pop('id')
        with self.assertRaises(sa.exc.IntegrityError):
            with self.engine.begin() as connection:
                connection.execute(table.insert().values(**existing))
        existing['batch_id'] = uuid.uuid4().hex
        with self.assertRaises(sa.exc.IntegrityError):
            with self.engine.begin() as connection:
                connection.execute(table.insert().values(**existing))
        with self.assertRaises(sa.exc.IntegrityError):
            with self.engine.begin() as connection:
                connection.execute(self.batches.delete().where(self.batches.c.batch_id == batch_id))
        self.assertEqual(self.fixture.count(table), 2)


if __name__ == '__main__':
    unittest.main()
