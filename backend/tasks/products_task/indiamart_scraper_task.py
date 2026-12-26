"""Legacy task name retained; all execution uses shared commerce ownership."""
from celery import shared_task


@shared_task(name="tasks.products.scrape_indiamart", ignore_result=False)
def run_indiamart_scraper(task_id, search_term, pages=1):
    from tasks.commerce_tasks import enqueue_legacy
    return enqueue_legacy('indiamart', {'search_term': search_term, 'pages': pages})
