"""Legacy task name retained; all execution uses shared commerce ownership."""
from celery import shared_task


@shared_task(name="tasks.products.scrape_dmart", ignore_result=False)
def run_dmart_scraper(task_id, search_term, mode="category", pincodes="400001", max_categories=None):
    from tasks.commerce_tasks import enqueue_legacy
    return enqueue_legacy('dmart', {'search_term': search_term, 'pincodes': pincodes, **({'max_categories': max_categories} if max_categories is not None else {})})
