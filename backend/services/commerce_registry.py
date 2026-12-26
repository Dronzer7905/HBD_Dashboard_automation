"""Commerce scraper definitions; importing this module starts no app or scraper."""
import json
import re
from datetime import datetime, timedelta, timezone

from services.ingestion_storage import IngestionError


IST = timezone(timedelta(hours=5, minutes=30), 'Asia/Kolkata')
RUN_TASK = 'tasks.products.commerce.run'
TICK_TASK = 'tasks.commerce.dispatch_due'
QUEUE = 'quick_commerce'
PLATFORMS = {
    'amazon': dict(name='Amazon', time='02:00', table='amazon_products',
        fields={'search_term': 'text', 'pages': 'pages', 'resume': 'bool'}, required=['search_term'],
        defaults={'pages': 1, 'resume': False}),
    'blinkit': dict(name='Blinkit', time='02:30', table='blinkit',
        fields={'pincode': 'pincode', 'mode': ('full', 'incremental'),
                'max_categories': 'limit', 'resume': 'bool', 'selected_categories': 'list'},
        required=['pincode'], defaults={'mode': 'full', 'resume': False}),
    'zepto': dict(name='Zepto', time='03:00', table='zepto',
        fields={'pincodes': 'pincodes', 'category': 'text', 'max_categories': 'limit', 'resume': 'bool'},
        required=['pincodes'], defaults={'resume': False}),
    'dmart': dict(name='DMart', time='03:30', table='dmart_products',
        fields={'search_term': 'text', 'pincodes': 'pincodes', 'categories': 'text', 'max_categories': 'limit', 'resume': 'bool'},
        required=['pincodes'], defaults={'search_term': 'all', 'resume': False}),
    'bigbasket': dict(name='BigBasket', time='04:00', table='bigbasket',
        fields={'category': 'text', 'subcategories': 'text', 'pages': 'scrolls'},
        required=['category'], defaults={'pages': 10}),
    'flipkart': dict(name='Flipkart', time='04:30', table='flipkart_products_new',
        fields={'search_term': 'text', 'mode': ('products',), 'categories': 'text', 'max_pages': 'pages'},
        required=[], defaults={'search_term': 'all', 'mode': 'products', 'max_pages': 1}),
    'indiamart': dict(name='IndiaMART', time='05:00', table='indiamart_products',
        fields={'search_term': 'text', 'pages': 'pages'}, required=['search_term'], defaults={'pages': 1}),
    'jiomart': dict(name='JioMart', time='05:30', table='jiomart_products',
        fields={'max_categories': 'limit', 'resume': 'bool'}, required=[], defaults={'resume': False}),
}
IDENTIFIER = re.compile(r'^[a-z_][a-z0-9_]{0,62}$')


def definition(platform):
    if platform not in PLATFORMS:
        raise IngestionError('Unknown commerce scraper', 404, 'scraper_not_found')
    return PLATFORMS[platform]


def arguments(platform, supplied, *, complete=True):
    spec = definition(platform)
    if not isinstance(supplied, dict) or supplied.keys() - spec['fields'].keys():
        raise IngestionError('Unknown scraper settings')
    result = dict(spec['defaults'])
    for key, value in supplied.items():
        kind = spec['fields'][key]
        if isinstance(kind, tuple):
            valid = isinstance(value, str) and value in kind
        elif kind == 'bool':
            valid = type(value) is bool
        elif kind in {'pages', 'scrolls', 'limit'}:
            valid = type(value) is int and 1 <= value <= {'pages': 20, 'scrolls': 200, 'limit': 100}[kind]
        elif kind == 'list':
            valid = (isinstance(value, list) and 0 < len(value) <= 30
                     and all(isinstance(v, str) and 0 < len(v.strip()) <= 200 for v in value))
        else:
            valid = isinstance(value, str) and 0 < len(value.strip()) <= 500 and '\x00' not in value
            if valid and kind == 'pincode':
                valid = bool(re.fullmatch(r'[1-9][0-9]{5}', value))
            if valid and kind == 'pincodes':
                codes = value.split(',')
                # Current PostgreSQL sources have no pincode column. A single
                # configured location prevents merging prices from different cities.
                valid = len(codes) == 1 and all(re.fullmatch(r'[1-9][0-9]{5}', v.strip()) for v in codes)
                value = ','.join(v.strip() for v in codes)
        if not valid:
            raise IngestionError('Invalid value for ' + key)
        result[key] = value.strip() if isinstance(value, str) else value
    if complete and any(not result.get(key) for key in spec['required']):
        raise IngestionError('Configure required scraper settings: ' + ', '.join(spec['required']))
    return result


def default_schedule(platform):
    spec = definition(platform)
    return dict(enabled=False, time=spec['time'], days=list(range(7)),
                arguments=dict(spec['defaults']), revision=0)


def validate_schedule(platform, data):
    if not isinstance(data, dict) or data.keys() != {'enabled', 'time', 'days', 'arguments'}:
        raise IngestionError('Schedule requires enabled, time, days and arguments')
    if type(data['enabled']) is not bool or not isinstance(data['time'], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', data['time']):
        raise IngestionError('Use a valid daily time in IST')
    days = data['days']
    if not isinstance(days, list) or not days or len(days) != len(set(map(str, days))) or any(type(d) is not int or not 0 <= d <= 6 for d in days):
        raise IngestionError('Choose weekdays numbered Monday=0 through Sunday=6')
    return dict(enabled=data['enabled'], time=data['time'], days=sorted(days),
                arguments=arguments(platform, data['arguments'], complete=data['enabled']))


def next_run(schedule, instant=None):
    if not schedule['enabled']:
        return None
    local = (instant or datetime.now(timezone.utc)).astimezone(IST)
    hour, minute = map(int, schedule['time'].split(':'))
    for offset in range(8):
        candidate = (local + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate > local and candidate.weekday() in schedule['days']:
            return candidate.isoformat()


def source_settings(settings):
    """Only deployment-owned identifiers; never accept a table name from HTTP."""
    value = settings.get('HBD_COMMERCE_SOURCE_TABLES', '{}')
    try:
        mapping = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        raise IngestionError('Source table configuration is invalid', 503, 'configuration_error') from None
    if not isinstance(mapping, dict) or mapping.keys() - PLATFORMS.keys():
        raise IngestionError('Source table configuration is invalid', 503, 'configuration_error')
    result = {}
    for platform, spec in PLATFORMS.items():
        configured = mapping.get(platform)
        if configured is None:
            result[platform] = None
            continue
        if (not isinstance(configured, dict) or configured.keys() != {'schema', 'table'}
                or any(not isinstance(v, str) or not IDENTIFIER.fullmatch(v) for v in configured.values())
                or configured['schema'] in {'pg_catalog', 'information_schema'}
                or configured['table'] in {'retail_quick_commerce_skus', 'city_news_articles', 'dining_nightlife_details'}):
            raise IngestionError('Use a verified source schema/table for ' + platform, 503, 'configuration_error')
        result[platform] = configured
    return result
