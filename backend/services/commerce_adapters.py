"""Reuse existing extraction engines with explicit PostgreSQL source sinks.

No adapter invokes category mapping, product-master sync, schema installers,
or a legacy MySQL writer. Source schemas are deployment-owned configuration.
"""
import asyncio
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from urllib.parse import urljoin, quote


ACTIVE = None


def collect(ctx):
    global ACTIVE
    ACTIVE = ctx
    return globals()['collect_' + ctx.platform](ctx)


def collect_amazon(ctx):
    import requests
    from bs4 import BeautifulSoup
    from services.scrapers import amazon_service as source
    pages = ctx.arguments.get('pages', 1)
    for page in range(1, pages + 1):
        unit = 'page:' + str(page)
        if ctx.completed(unit):
            continue
        ctx.guard()
        ctx.report(phase=f'Search page {page}/{pages}')
        response = requests.get(f'https://www.amazon.in/s?k={quote(ctx.arguments["search_term"])}&page={page}',
                                headers=source.get_headers(), timeout=(5, 30))
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')
        links = list(dict.fromkeys(urljoin(source.BASE_URL, node['href'])
            for node in soup.select('a.a-link-normal.s-no-outline[href]')))
        complete = bool(links)
        for link in links:
            ctx.guard()
            product = source.get_product_details(link)
            if product:
                if ctx.writer.put([product])['rejected']:
                    complete = False
            else:
                ctx.report(rejected=1)
                complete = False
        if complete:
            ctx.checkpoint(unit)
        ctx.report(progress=int(page / pages * 99))


def collect_blinkit(ctx):
    from services.scrapers.blinkit_engine.playwright_scraper import BlinkitPlaywrightScraper
    async def run():
        async with BlinkitPlaywrightScraper(None, ctx.arguments['pincode']) as scraper:
            if not await scraper.set_pincode_location():
                raise ValueError('Delivery location could not be established')
            categories = await scraper.discover_categories()
            if not categories:
                raise ValueError('Category discovery returned no usable categories')
            parents = {int(c['category_id']): c.get('category_name', '') for c in categories if c.get('category_level', 1) == 1}
            selected = {value.casefold() for value in ctx.arguments.get('selected_categories', [])}
            leaves = [c for c in categories if c.get('parent_id') and int(c['parent_id']) in parents]
            if selected:
                leaves = [c for c in leaves if c.get('category_name', '').casefold() in selected
                          or parents.get(int(c['parent_id']), '').casefold() in selected]
                if not leaves:
                    raise ValueError('Selected categories did not match the discovered catalog')
            if ctx.arguments.get('max_categories'):
                leaves = leaves[:ctx.arguments['max_categories']]
            if ctx.arguments.get('mode') == 'categories':
                ctx.report(phase=f'Discovered {len(categories)} categories; product collection was not requested')
                return
            if not leaves:
                raise ValueError('No product categories were available')
            for index, category in enumerate(leaves, 1):
                unit = 'category:' + str(category['category_id'])
                if ctx.completed(unit):
                    continue
                ctx.guard()
                ctx.report(phase=f'Category {index}/{len(leaves)}: {category["category_name"]}')
                category_rejected = 0
                def save(products, live_category_id):
                    nonlocal category_rejected
                    # Source category_id is a database mapping ID; do not invent it
                    # from an external category ID. Text categories remain intact.
                    for product in products:
                        product.pop('category_id', None)
                    category_rejected += ctx.writer.put(products)['rejected']
                before_failures = ctx.failures
                count = await scraper.scrape_subcategory_products(
                    parent_id=int(category['parent_id']), subcategory_id=int(category['category_id']),
                    parent_name=parents[int(category['parent_id'])], subcategory_name=category['category_name'],
                    on_product_batch=save)
                if count == 0:
                    ctx.failures += 1
                elif ctx.failures == before_failures and not category_rejected:
                    ctx.checkpoint(unit)
                ctx.report(progress=int(index / len(leaves) * 99))
    return asyncio.run(run())


def collect_zepto(ctx):
    from services.scrapers.zepto import zepto_scraper as source
    source.should_stop = ctx.stopped
    source.process_and_save = lambda products: None
    saved_writes = 0
    def save(products):
        nonlocal saved_writes
        for product in products:
            product['scraped_at'] = datetime.now(timezone.utc).replace(tzinfo=None)
        result = ctx.writer.put(products)
        saved_writes += result['inserted'] + result['updated']
        if result['rejected']:
            ctx.failures += 1
        ctx.report(phase='Saving collected Zepto products')
        return result['inserted'], result['updated'], result['rejected']
    source.upload_products_to_mysql = save
    scrape_category = source.scrape_category
    async def scrape_owned_category(context, url, pincode):
        unit = 'url:' + url
        if ctx.completed(unit):
            return
        before, failures = saved_writes, ctx.failures
        await scrape_category(context, url, pincode)
        if saved_writes > before and ctx.failures == failures:
            ctx.checkpoint(unit)
    source.scrape_category = scrape_owned_category
    import os
    checkpoint = ctx.state_dir / f'zepto-{ctx.run_id}-{ctx.attempt}.json'
    os.environ['HBD_COMMERCE_CHECKPOINT_FILE'] = str(checkpoint)
    args = ['--pincodes', ctx.arguments['pincodes']]
    if ctx.arguments.get('max_categories'):
        args.extend(['--max_categories', str(ctx.arguments['max_categories'])])
    if ctx.arguments.get('category'):
        args.extend(['--category', ctx.arguments['category']])
    if checkpoint.exists():
        args.append('--resume')
    asyncio.run(source.main(args))


class DMartSink:
    def __init__(self, ctx):
        self.ctx = ctx

    def resolve_category_path(self, path):
        return None

    def _get_deterministic_id(self, name):
        # An extraction-local handle only. It is never stored as a source FK.
        return int(hashlib.sha256(name.encode()).hexdigest()[:7], 16)

    def upsert_product(self, product, category_id=None, pincode=None):
        self.ctx.guard()
        result = self.ctx.writer.put([dict(ASIN=product.get('sku_id'), Product_name=product.get('product_name'),
            Image_URLs=product.get('image_url'), link=product.get('product_url'),
            price=product.get('dmart_price'), listPrice=product.get('mrp'),
            category=product.get('category_name'), Brand=product.get('brand'), quantity=product.get('pack_size'),
            availability=product.get('availability'), scraped_at=datetime.now(timezone.utc).replace(tzinfo=None))])
        self.ctx.report(phase='Saving collected DMart products')
        return result

    def get_stats(self):
        return (self.ctx.store.run(self.ctx.run_id) or {}).get('counts', {})


def collect_dmart(ctx):
    from services.scrapers.dmart_engine import config, scraper as source
    for name in ('EXPORT_DIR', 'CATEGORY_EXPORT_DIR', 'JSONL_EXPORT_DIR'):
        directory = ctx.state_dir / f'{ctx.run_id}-{ctx.attempt}' / name.lower()
        directory.mkdir(parents=True, exist_ok=True)
        setattr(config, name, directory)
        setattr(source, name, directory)
    config.CONCURRENT_CATEGORIES = 1
    class ManagedDMart(source.DMartScraper):
        def _is_category_completed(self, slug):
            return ctx.completed('category:' + slug)
        async def scrape_category(self, *args, **kwargs):
            failures, rejected = ctx.failures, self.stats.get('products_failed', 0)
            count = await super().scrape_category(*args, **kwargs)
            slug = kwargs.get('category_slug') or args[2]
            if (count and ctx.failures == failures
                    and self.stats.get('products_failed', 0) == rejected):
                ctx.checkpoint('category:' + slug)
            return count
    async def run():
        async with ManagedDMart(DMartSink(ctx), ctx.arguments['pincodes']) as scraper:
            selection = ctx.arguments.get('categories') or ctx.arguments.get('search_term', 'all')
            categories = [v.strip() for v in selection.split(',') if v.strip() and v.strip().casefold() != 'all']
            await scraper.run(max_categories=ctx.arguments.get('max_categories'), categories_to_scrape=categories or None)
            ctx.failures += scraper.stats.get('products_failed', 0)
    return asyncio.run(run())


def collect_bigbasket(ctx):
    from services.scrapers.bigbasket_service import scrape_bigbasket_category
    return scrape_bigbasket_category(category=ctx.arguments['category'],
        subcategories=ctx.arguments.get('subcategories', ''), pages=ctx.arguments.get('pages', 10),
        sink=ctx.writer.put, progress_callback=ctx.report)


class ManagedFlipkartPipeline:
    @classmethod
    def from_crawler(cls, crawler):
        return cls()

    def process_item(self, item, spider):
        from itemadapter import ItemAdapter
        record = dict(ItemAdapter(item).asdict())
        if record.get('spec_bullets') and isinstance(record['spec_bullets'], (list, dict)):
            import json
            record['spec_bullets'] = json.dumps(record['spec_bullets'], ensure_ascii=False)
        ACTIVE.writer.put([record])
        ACTIVE.report(phase='Saving collected Flipkart products')
        return item


class ManagedDownloadMiddleware:
    def process_request(self, request, spider):
        ACTIVE.pace()


def collect_flipkart(ctx):
    import os
    import sys
    engine_dir = Path(__file__).parent / 'scrapers' / 'flipkart_engine'
    sys.path.insert(0, str(engine_dir))
    os.environ['SCRAPY_SETTINGS_MODULE'] = 'flipkart_scraper.settings'
    from scrapy.crawler import CrawlerProcess
    from scrapy.utils.project import get_project_settings
    from flipkart_scraper.spiders.flipkart_search import FlipkartSearchSpider
    from flipkart_scraper.spiders.flipkart_products import FlipkartProductsSpider
    from flipkart_scraper import csv_manager
    rows = csv_manager.load_categories()
    for row in rows:
        if row.get('scrape_status') == 'done':
            row['scrape_status'] = 'verified'
    csv_manager.CATEGORIES_FILE = str(ctx.state_dir / 'flipkart-categories.csv')
    csv_manager.save_categories(rows)
    settings = get_project_settings()
    settings.set('ITEM_PIPELINES', {'flipkart_scraper.pipelines.CleaningPipeline': 100,
        'services.commerce_adapters.ManagedFlipkartPipeline': 400}, priority='cmdline')
    settings.set('DOWNLOADER_MIDDLEWARES', {'services.commerce_adapters.ManagedDownloadMiddleware': 40}, priority='cmdline')
    for key, value in {'CONCURRENT_REQUESTS': 1, 'CONCURRENT_REQUESTS_PER_DOMAIN': 1,
                       'DOWNLOAD_DELAY': 2.5, 'RANDOMIZE_DOWNLOAD_DELAY': False,
                       'DOWNLOAD_TIMEOUT': 30, 'RETRY_TIMES': 2, 'ROBOTSTXT_OBEY': True,
                       'FEEDS': {}, 'LOG_LEVEL': 'INFO'}.items():
        settings.set(key, value, priority='cmdline')
    if ctx.arguments.get('mode') == 'categories':
        # This work manages product collection; category-only runs remain explicit.
        raise ValueError('Choose product collection for managed Flipkart runs')
    search = ctx.arguments.get('search_term', 'all')
    if search.casefold() != 'all':
        spider = FlipkartSearchSpider
        args = {'query': search, 'pages': str(ctx.arguments.get('max_pages', 1))}
    else:
        spider = FlipkartProductsSpider
        args = {'pages': str(ctx.arguments.get('max_pages', 1)), 'debug': '0'}
        if ctx.arguments.get('categories'):
            args['category'] = ctx.arguments['categories']
    process = CrawlerProcess(settings)
    crawler = process.create_crawler(spider)
    process.crawl(crawler, **args)
    process.start()
    stats = crawler.stats.get_stats()
    ctx.failures += stats.get('item_error_count', 0) + stats.get('spider_exceptions/count', 0)
    if stats.get('finish_reason') not in {'finished', None}:
        ctx.failures += 1


def collect_indiamart(ctx):
    from services.scrapers.indiamart_service import scrape_indiamart
    result = asyncio.run(scrape_indiamart(ctx.arguments['search_term'], ctx.arguments.get('pages', 1),
        sink=ctx.writer.put, progress_callback=ctx.report))
    if result:
        ctx.failures += result.get('failed', 0)


def jiomart_records(items):
    from services.scrapers.jiomart_engine.scraper import parse_quantity_and_size
    for item in items:
        sku = item.get('item_code') or item.get('sku_code')
        if not sku:
            continue
        price = item.get('price') or {}
        name = item.get('name')
        quantity, size = parse_quantity_and_size(name or '')
        images = [media['url'] for media in item.get('medias', []) if media.get('type') == 'image' and media.get('url')]
        yield dict(sku_id=str(sku), product_name=name, brand=(item.get('brand') or {}).get('name'),
            mrp=(price.get('marked') or {}).get('max'), price=(price.get('effective') or {}).get('max'),
            quantity=quantity, size=size, product_url='https://www.jiomart.com/product/' + item['slug'] if item.get('slug') else None,
            image_url=images[0] if images else None,
            last_seen_at=datetime.now(timezone.utc).replace(tzinfo=None))


def collect_jiomart(ctx):
    from services.scrapers.jiomart_engine import scraper as source
    targets = source.load_targets_from_json()
    if not targets:
        raise ValueError('No source categories were available')
    targets = targets[:ctx.arguments.get('max_categories') or len(targets)]
    for index, target in enumerate(targets, 1):
        category_unit = 'category:' + target['l2_slug']
        if ctx.completed(category_unit):
            continue
        filter_value = source.build_filter_string(target)
        complete = False
        fully_saved = True
        failures = ctx.failures
        for page in range(1, 501):
            unit = target['l2_slug'] + ':' + str(page)
            if ctx.completed(unit):
                continue
            ctx.guard()
            ctx.report(phase=f'Mumbai 400001: category {index}/{len(targets)}, page {page}')
            payload = source.fetch_api_page(filter_value, page)
            if payload is None:
                ctx.failures += 1
                break
            items = payload.get('items') or []
            if not items:
                complete = True
                break
            records = list(jiomart_records(items))
            missing = len(items) - len(records)
            if missing:
                ctx.report(rejected=missing)
            result = ctx.writer.put(records)
            if missing or result['rejected']:
                fully_saved = False
            else:
                ctx.checkpoint(unit)
            if not (payload.get('page') or {}).get('has_next'):
                complete = True
                break
        if complete and fully_saved and ctx.failures == failures:
            ctx.checkpoint(category_unit)
        ctx.report(progress=int(index / len(targets) * 99))
