"""Legacy task name retained; all execution uses shared commerce ownership."""
from celery import shared_task


@shared_task(name="tasks.products.scrape_amazon", ignore_result=False)
def run_amazon_scraper(search_term, pages=1):
    from tasks.commerce_tasks import enqueue_legacy
    return enqueue_legacy('amazon', {'search_term': search_term, 'pages': pages})
