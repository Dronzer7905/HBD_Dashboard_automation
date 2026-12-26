
import unittest
from services.scrapers.amazon_service import convert_amazon_affiliate_url


class TestAmazonAffiliateURL(unittest.TestCase):

    def test_valid_amazon_url(self):
        url = "https://www.amazon.in/dp/B0ABCDE123"
        affiliate_url, status = convert_amazon_affiliate_url(url)

        self.assertEqual(status, "CONVERTED")
        self.assertIn("tag=gadgetrevi0cc-21", affiliate_url)

    def test_existing_tag_replaced(self):
        url = "https://www.amazon.in/dp/B0ABCDE123?tag=oldtag"
        affiliate_url, status = convert_amazon_affiliate_url(url)

        self.assertEqual(status, "CONVERTED")
        self.assertIn("tag=gadgetrevi0cc-21", affiliate_url)
        self.assertNotIn("oldtag", affiliate_url)

    def test_invalid_url(self):
        url = "https://www.flipkart.com/product"
        affiliate_url, status = convert_amazon_affiliate_url(url)

        self.assertEqual(status, "FAILED")
        self.assertEqual(affiliate_url, url)

    def test_query_parameters_preserved(self):
        url = "https://www.amazon.in/dp/B0ABCDE123?ref=homepage"
        affiliate_url, status = convert_amazon_affiliate_url(url)

        self.assertEqual(status, "CONVERTED")
        self.assertIn("ref=homepage", affiliate_url)

    def test_invalid_amazon_domain(self):
        url = "https://notamazon.in/dp/B0ABCDE123"
        affiliate_url, status = convert_amazon_affiliate_url(url)

        self.assertEqual(status, "FAILED")
        self.assertEqual(affiliate_url, url)

if __name__ == "__main__":
    unittest.main()
