"""Synthetic extraction-to-source wiring. No external source is contacted."""
from pathlib import Path
import sys
import os
import tempfile
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import commerce_adapters as adapters


class Context:
    def __init__(self, **arguments):
        self.arguments = arguments
        self.run_id, self.attempt = 'synthetic-run', 1
        self.writer = SimpleNamespace(put=Mock(side_effect=lambda rows: {'inserted': len(rows), 'updated': 0, 'rejected': 0}))
        self.guard, self.report = Mock(), Mock()
        self.failures = 0
        self.units = set()
    def completed(self, unit):
        return unit in self.units
    def checkpoint(self, unit):
        self.units.add(unit)
    def stopped(self):
        return False


class AdapterTests(unittest.TestCase):
    def test_amazon_updates_source_and_checkpoints_only_a_fully_saved_page(self):
        source = ModuleType('services.scrapers.amazon_service')
        source.BASE_URL = 'https://www.amazon.in'
        source.get_headers = Mock(return_value={})
        source.get_product_details = Mock(return_value={'asin': 'A1', 'title': 'Synthetic tea'})
        response = SimpleNamespace(text='<a class="a-link-normal s-no-outline" href="/dp/A1">tea</a>', raise_for_status=Mock())
        with patch.dict(sys.modules, {'services.scrapers.amazon_service': source}), \
                patch('requests.get', return_value=response):
            ctx = Context(search_term='tea', pages=1)
            adapters.collect_amazon(ctx)
            self.assertIn('page:1', ctx.units)
            self.assertEqual(ctx.writer.put.call_args.args[0][0]['asin'], 'A1')
            source.get_product_details.return_value = None
            failed = Context(search_term='tea', pages=1)
            adapters.collect_amazon(failed)
            self.assertNotIn('page:1', failed.units)

    def test_blinkit_requires_location_and_does_not_forge_database_category_ids(self):
        source = ModuleType('services.scrapers.blinkit_engine.playwright_scraper')
        class Scraper:
            location_ok = True
            def __init__(self, db, pincode): self.pincode = pincode
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def set_pincode_location(self): return self.location_ok
            async def discover_categories(self):
                return [{'category_id': 1, 'category_name': 'Groceries', 'category_level': 1},
                        {'category_id': 2, 'parent_id': 1, 'category_name': 'Tea'}]
            async def scrape_subcategory_products(self, **kwargs):
                kwargs['on_product_batch']([{'product_id': 1001, 'product_name': 'tea', 'category_id': 2}], 2)
                return 1
        source.BlinkitPlaywrightScraper = Scraper
        with patch.dict(sys.modules, {'services.scrapers.blinkit_engine.playwright_scraper': source}):
            ctx = Context(pincode='411001')
            adapters.collect_blinkit(ctx)
            self.assertNotIn('category_id', ctx.writer.put.call_args.args[0][0])
            self.assertIn('category:2', ctx.units)
            Scraper.location_ok = False
            denied = Context(pincode='411001')
            with self.assertRaisesRegex(ValueError, 'location'):
                adapters.collect_blinkit(denied)
            denied.writer.put.assert_not_called()

    def test_dmart_native_fields_map_to_actual_source_columns_without_category_mutation(self):
        ctx = Context()
        adapters.DMartSink(ctx).upsert_product({'sku_id': 'D1', 'product_name': 'tea', 'dmart_price': 12,
            'mrp': 15, 'pack_size': '500 g', 'availability': 1}, 999, '411001')
        row = ctx.writer.put.call_args.args[0][0]
        self.assertEqual((row['ASIN'], row['Product_name'], row['price']), ('D1', 'tea', 12))
        self.assertNotIn('category_id', row)

    def test_zepto_uses_actual_description_field_and_limits_every_category_path(self):
        source = ModuleType('services.scrapers.zepto.zepto_scraper')
        observed = []
        async def scrape_category(context, url, pincode):
            source.upload_products_to_mysql([{'sku_id': 'Z1', 'product_name': 'tea',
                'product_description': 'Source description'}])
        source.scrape_category = scrape_category
        async def main(args):
            observed.extend(args)
            await source.scrape_category(None, 'https://www.zepto.com/cn/tea', '411001')
        source.main = main
        with tempfile.TemporaryDirectory(prefix='commerce-zepto-test-') as directory, \
                patch.dict(sys.modules, {'services.scrapers.zepto.zepto_scraper': source}), \
                patch.dict(os.environ):
            ctx = Context(pincodes='411001', max_categories=1)
            ctx.state_dir = Path(directory)
            adapters.collect_zepto(ctx)
            self.assertIn('url:https://www.zepto.com/cn/tea', ctx.units)
        self.assertIn('--max_categories', observed)
        self.assertEqual(ctx.writer.put.call_args.args[0][0]['product_description'], 'Source description')

    def test_bigbasket_and_indiamart_receive_incremental_sinks(self):
        bb = ModuleType('services.scrapers.bigbasket_service')
        def collect_bb(**kwargs):
            return kwargs['sink']([{'sku_id': '123', 'product_name': 'tea', 'selling_price': 12}])
        bb.scrape_bigbasket_category = collect_bb
        im = ModuleType('services.scrapers.indiamart_service')
        async def collect_im(search_term, pages_limit, **kwargs):
            kwargs['sink']([{'asin': 'I1', 'product_name': search_term, 'Price': '12/pack'}])
            return {'failed': 0}
        im.scrape_indiamart = collect_im
        with patch.dict(sys.modules, {'services.scrapers.bigbasket_service': bb, 'services.scrapers.indiamart_service': im}):
            ctx = Context(category='Tea', pages=1)
            adapters.collect_bigbasket(ctx)
            self.assertEqual(ctx.writer.put.call_args.args[0][0]['sku_id'], '123')
            ctx = Context(search_term='tea', pages=1)
            adapters.collect_indiamart(ctx)
            self.assertEqual(ctx.writer.put.call_args.args[0][0]['asin'], 'I1')

    def test_flipkart_pipeline_uses_source_sink_and_serializes_structured_specs(self):
        ctx = Context()
        with patch.object(adapters, 'ACTIVE', ctx):
            adapters.ManagedFlipkartPipeline().process_item({'product_id': 'F1', 'product_name': 'tea',
                'spec_bullets': ['500 g', 'leaf tea']}, None)
        self.assertEqual(ctx.writer.put.call_args.args[0][0]['spec_bullets'], '["500 g", "leaf tea"]')

    def test_jiomart_native_payload_and_category_checkpoint_do_not_use_mysql(self):
        from services.scrapers.jiomart_engine import scraper as source
        self.assertIsNone(source.db)
        target = {'main_slug': 'groceries', 'l1_slug': 'tea', 'l2_slug': 'leaf-tea'}
        payload = {'items': [{'item_code': 'J1', 'name': 'tea 500 g', 'brand': {'name': 'Example'},
            'price': {'marked': {'max': 15}, 'effective': {'max': 12}}, 'slug': 'tea', 'medias': []}],
            'page': {'has_next': False}}
        with patch.object(source, 'load_targets_from_json', return_value=[target]), \
                patch.object(source, 'fetch_api_page', return_value=payload) as fetch:
            ctx = Context(max_categories=1)
            adapters.collect_jiomart(ctx)
            row = ctx.writer.put.call_args.args[0][0]
            self.assertEqual((row['sku_id'], row['price'], row['mrp']), ('J1', 12, 15))
            self.assertNotIn('category_id', row)
            adapters.collect_jiomart(ctx)
            self.assertEqual(fetch.call_count, 1)


if __name__ == '__main__':
    unittest.main()
