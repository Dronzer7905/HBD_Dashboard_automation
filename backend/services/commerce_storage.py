"""Verified PostgreSQL source storage. Never creates or alters company tables."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import time
import threading
import weakref

import sqlalchemy as sa

from services.commerce_registry import source_settings


SOURCE_KEYS = {'amazon': ['asin'], 'flipkart': ['product_id'], 'blinkit': ['product_id'],
               'zepto': ['sku_id'], 'dmart': ['ASIN'], 'bigbasket': ['sku_id'],
               'indiamart': ['asin'], 'jiomart': ['sku_id']}
SOURCE_TITLES = {'amazon': 'title', 'dmart': 'Product_name'}
REQUIRED_COLUMNS = {
    'amazon': {'asin', 'title', 'price', 'listPrice', 'productUrl'},
    'blinkit': {'product_id', 'product_name', 'price', 'mrp', 'quantity', 'availability'},
    'zepto': {'sku_id', 'product_name', 'product_description', 'mrp', 'selling_price', 'quantity'},
    'dmart': {'ASIN', 'Product_name', 'price', 'listPrice', 'quantity', 'availability'},
    'bigbasket': {'sku_id', 'product_name', 'mrp', 'selling_price', 'main_category', 'subcategory'},
    'flipkart': {'product_id', 'product_name', 'price', 'mrp', 'product_url'},
    'indiamart': {'asin', 'product_name', 'Price', 'price_numeric', 'productUrl'},
    'jiomart': {'sku_id', 'product_name', 'price', 'mrp', 'product_url'},
}
CATEGORY_TABLES = {'blinkit': 'blinkit_mapping', 'dmart': 'dmart_categories',
                   'indiamart': 'indiamart_mappings', 'jiomart': 'jiomart_categories'}
_METADATA_CACHE = weakref.WeakKeyDictionary()
_CACHE_LOCK = threading.RLock()


def readiness_for(engine, settings):
    """One-request cache; metadata discovery never implies a successful live run."""
    cache = {}
    configured = source_settings(settings)
    database_failed = False
    def check(platform):
        nonlocal database_failed
        if platform in cache:
            return cache[platform]
        signature = (platform, settings.get('HBD_COMMERCE_DATABASE', 'testpostgrey'),
                     settings.get('HBD_COMMERCE_TASK_SCHEMA', 'public'), str(configured[platform]))
        with _CACHE_LOCK:
            entries = _METADATA_CACHE.setdefault(engine, {})
            cached = entries.get(signature)
            if cached and cached[0] > time.monotonic():
                cache[platform] = dict(cached[1])
                return cache[platform]
        result = dict(ready=False, reason=None, source=configured[platform])
        if configured[platform] is None:
            result['reason'] = 'The source table has not been configured and verified'
        elif engine.dialect.name != 'postgresql':
            result['reason'] = 'This deployment requires the approved PostgreSQL database'
        elif database_failed:
            result['reason'] = 'Database connection or access could not be verified'
        else:
            try:
                with engine.connect() as conn:
                    with conn.begin():
                        conn.exec_driver_sql('SET TRANSACTION READ ONLY')
                        conn.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
                        conn.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
                        if conn.scalar(sa.text('SELECT current_database()')) != settings.get('HBD_COMMERCE_DATABASE', 'testpostgrey'):
                            raise ValueError('The connected database is not the approved scraper database')
                        target = configured[platform]
                        inspector = sa.inspect(conn)
                        if not inspector.has_table(target['table'], schema=target['schema']):
                            raise ValueError('The configured source table does not exist')
                        columns = {c['name'] for c in inspector.get_columns(target['table'], schema=target['schema'])}
                        needed = REQUIRED_COLUMNS[platform]
                        if not needed <= columns:
                            raise ValueError('The source table does not match the scraper identity/title contract')
                        task_schema = settings.get('HBD_COMMERCE_TASK_SCHEMA', 'public')
                        if not inspector.has_table('scraper_tasks', schema=task_schema):
                            raise ValueError('The existing scraper task table is missing')
                        task_columns = {c['name'] for c in inspector.get_columns('scraper_tasks', schema=task_schema)}
                        if not {'id', 'platform', 'query', 'location', 'status', 'progress', 'total_leads',
                                'last_index', 'should_stop', 'error_message', 'created_at'} <= task_columns:
                            raise ValueError('The existing scraper task table requires contract verification')
                        relation = conn.scalar(sa.text('SELECT to_regclass(:name)::oid'),
                            {'name': target['schema'] + '.' + target['table']})
                        for privilege in ('SELECT', 'INSERT', 'UPDATE'):
                            if not conn.scalar(sa.text('SELECT has_table_privilege(:oid, :privilege)'),
                                               {'oid': relation, 'privilege': privilege}):
                                raise ValueError('The worker role lacks source-table ' + privilege + ' permission')
                        sequences = conn.execute(sa.text('''
                            SELECT sc.oid FROM pg_catalog.pg_depend d
                            JOIN pg_catalog.pg_class sc ON sc.oid = d.objid AND sc.relkind = 'S'
                            WHERE d.refobjid = :oid AND d.deptype IN ('a','i')
                              AND d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass
                        '''), {'oid': relation}).scalars()
                        for sequence in sequences:
                            if not conn.scalar(sa.text("SELECT has_sequence_privilege(:oid, 'USAGE') OR has_sequence_privilege(:oid, 'UPDATE')"), {'oid': sequence}):
                                raise ValueError('The worker role cannot generate source record IDs')
                        result.update(ready=True, columns=sorted(columns),
                            location_storage='pincode' in columns,
                            reason='Source metadata verified; live collection still requires validation')
            except ValueError as error:
                result['reason'] = str(error)
            except sa.exc.SQLAlchemyError:
                database_failed = True
                result['reason'] = 'Database connection, source metadata or access could not be verified'
        result['checked_at'] = datetime.now(timezone.utc).isoformat()
        cache[platform] = result
        with _CACHE_LOCK:
            entries[signature] = (time.monotonic() + (60 if result['ready'] else 10), dict(result))
        return result
    return check


class SourceWriter:
    """Small transactions, replay-safe source identity, and counts after commit.

    Advisory locking serializes managed writers even for legacy source tables
    without a unique natural-key index. Unmanaged writers must use the same lock
    or a DBA-owned unique constraint to participate in this guarantee.
    """
    def __init__(self, engine, schema, table, keys, *, required=(), guard=lambda: None,
                 commit_guard=None, report=lambda **kwargs: None, failure=lambda: None):
        self.engine, self.keys, self.guard, self.report = engine, list(keys), guard, report
        self.required = set(keys) | set(required)
        self.failure = failure
        self.commit_guard = commit_guard or guard
        self.table = sa.Table(table, sa.MetaData(), schema=schema, autoload_with=engine)
        if not set(keys) <= set(self.table.c.keys()):
            raise ValueError('Source identity columns are missing')

    def clean(self, record):
        result = {}
        for key, value in record.items():
            if key not in self.table.c or value is None or value == '':
                continue
            column = self.table.c[key]
            if column.computed is not None or column.identity is not None:
                continue
            if isinstance(column.type, sa.Boolean):
                if type(value) is not bool:
                    if value in (0, 1):
                        value = bool(value)
                    else:
                        raise ValueError('Unknown stock/boolean value')
            elif isinstance(column.type, sa.Integer):
                decimal = Decimal(str(value))
                if not decimal.is_finite() or decimal != decimal.to_integral_value():
                    raise ValueError('Invalid integer')
                value = int(decimal)
            elif isinstance(column.type, (sa.Numeric, sa.Float)):
                value = Decimal(str(value).replace(',', ''))
                if not value.is_finite():
                    raise ValueError('Invalid numeric value')
            elif isinstance(column.type, sa.DateTime) and not isinstance(value, datetime):
                value = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            elif isinstance(column.type, (sa.String, sa.Text)):
                value = str(value)
                if column.type.length and len(value) > column.type.length:
                    raise ValueError('Source value exceeds the verified column length')
            result[key] = value
        if any(key not in result for key in self.required):
            raise ValueError('Missing source identity or required product field')
        return result

    def put(self, records):
        total = dict(inserted=0, updated=0, rejected=0)
        rows = []
        for record in records:
            try:
                rows.append(self.clean(record))
            except (ValueError, TypeError, InvalidOperation, OverflowError):
                total['rejected'] += 1
        for offset in range(0, len(rows), 100):
            batch = rows[offset:offset + 100]
            for attempt in range(3):
                counts = dict(inserted=0, updated=0)
                self.guard()
                try:
                    with self.engine.begin() as conn:
                        if self.engine.dialect.name == 'postgresql':
                            conn.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
                            conn.exec_driver_sql("SET LOCAL statement_timeout = '15s'")
                            conn.execute(sa.text('SELECT pg_advisory_xact_lock(hashtext(:name))'),
                                {'name': 'hbd:commerce:source:' + self.table.fullname})
                        predicates = sa.or_(*(sa.and_(*(self.table.c[key] == row[key] for key in self.keys)) for row in batch))
                        found = conn.execute(sa.select(*(self.table.c[key] for key in self.keys))
                            .where(predicates).with_for_update()).all()
                        existing_keys = set()
                        for item in found:
                            identity = tuple(item)
                            if identity in existing_keys:
                                raise ValueError('Source identity is ambiguous; duplicate rows require review')
                            existing_keys.add(identity)
                        for row in batch:
                            self.guard()
                            predicate = sa.and_(*(self.table.c[key] == row[key] for key in self.keys))
                            identity = tuple(row[key] for key in self.keys)
                            if identity in existing_keys:
                                # Preserve existing values absent from the incoming record.
                                values = {k: v for k, v in row.items() if k not in self.keys and not self.table.c[k].primary_key}
                                if values:
                                    conn.execute(self.table.update().where(predicate).values(**values))
                                    counts['updated'] += 1
                            else:
                                initial = dict(row)
                                for name in ('first_seen_at', 'created_at'):
                                    if name in self.table.c and name not in initial:
                                        initial[name] = datetime.now(timezone.utc).replace(tzinfo=None)
                                conn.execute(self.table.insert().values(**initial))
                                existing_keys.add(identity)
                                counts['inserted'] += 1
                        self.commit_guard()
                    for key in counts:
                        total[key] += counts[key]
                    self.report(**counts)
                    break
                except sa.exc.OperationalError as error:
                    code = getattr(error.orig, 'pgcode', None) or getattr(error.orig, 'sqlstate', None)
                    if code not in {'40001', '40P01', '55P03'} or attempt == 2:
                        self.failure()
                        raise
                    time.sleep(0.25 * (2 ** attempt))
                except Exception:
                    self.failure()
                    raise
        if total['rejected']:
            self.report(rejected=total['rejected'])
        return total
