"""BG-1.2 schedules. Importing this module never imports scrapers or app config."""
from datetime import timedelta

from celery.schedules import crontab


def scraper_schedules(timezone='Asia/Kolkata'):
    # Keep maintenance in UTC. IST has no DST; convert the day as well as hour.
    if timezone not in {'Asia/Kolkata', 'UTC'}:
        raise ValueError('HBD_SCRAPER_TIMEZONE must be Asia/Kolkata or UTC')
    ist = timezone == 'Asia/Kolkata'
    return {
        'news-scraper-every-45-mins': {
            'task': 'tasks.news.crawl_local_news_feeds',
            # */45 cron gives alternating 45/15 minute gaps, not 45 minutes.
            'schedule': timedelta(minutes=45),
        },
        'quick-commerce-daily-2am': {
            'task': 'tasks.products_task.crawl_quick_commerce_prices',
            'schedule': crontab(minute=30 if ist else 0, hour=20 if ist else 2),
        },
        'zomato-menus-twice-weekly': {
            'task': 'tasks.listings_task.sync_restaurant_menus',
            'schedule': crontab(minute=30 if ist else 0, hour=21 if ist else 3,
                                day_of_week='1,3' if ist else '2,4'),
        },
        'gdrive-heavy-sync-weekly': {
            'task': 'tasks.gdrive_task.sync_drive_dumps',
            'schedule': crontab(minute=30 if ist else 0, hour=19 if ist else 1,
                                day_of_week='6' if ist else '0'),
        },
    }


def configure_scraper_schedules(app, settings):
    """Only opt-in, registered tasks enter Beat's active schedule."""
    timezone = settings.get('HBD_SCRAPER_TIMEZONE', 'Asia/Kolkata')
    definitions = scraper_schedules(timezone)
    enabled = {key.strip() for key in settings.get('HBD_ENABLED_SCRAPER_SCHEDULES', '').split(',') if key.strip()}
    unknown = enabled - definitions.keys()
    if unknown:
        raise ValueError('Unknown scraper schedule IDs: ' + ', '.join(sorted(unknown)))
    schedule = dict(app.conf.beat_schedule or {})
    for key, entry in definitions.items():
        schedule.pop(key, None)
        if key in enabled and entry['task'] in app.tasks:
            schedule[key] = entry
    app.conf.update(beat_schedule=schedule, hbd_scraper_timezone=timezone,
                    hbd_scraper_schedule_ids=sorted(enabled),
                    beat_scheduler='celery_scheduler:VerifiedScheduler',
                    beat_max_loop_interval=10)
