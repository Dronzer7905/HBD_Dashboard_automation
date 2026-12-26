"""Legacy task name retained; all execution uses shared commerce ownership."""
from celery import shared_task


@shared_task(name="tasks.products.scrape_blinkit", ignore_result=False)
def run_blinkit_scraper(task_id, pincode="110001", mode="full", max_categories=None, resume=False):
    from tasks.commerce_tasks import enqueue_legacy
    return enqueue_legacy('blinkit', {'pincode': pincode, 'mode': mode, 'resume': resume, **({'max_categories': max_categories} if max_categories is not None else {})})
