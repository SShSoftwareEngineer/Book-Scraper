"""
Celery application configuration optimized for Windows + async Playwright
Uses Pydantic BaseSettings for environment variables
"""

import platform

from celery import Celery  # pylint: disable=import-error
import redis  # pylint: disable=import-error
from book_scraper.config import redis_settings, scraper_settings

# Initialize Celery app
app = Celery('book_scraper')

# Main Celery configuration
app.conf.update(
    # Broker and backend from environment
    broker_url=f'redis://{redis_settings.host}:{redis_settings.port}/{redis_settings.broker_db}',
    result_backend=f'redis://{redis_settings.host}:{redis_settings.port}/{redis_settings.backend_db}',
    include=['book_scraper.tasks'],

    # Serialization
    task_serializer='json',
    result_serializer='json',
    accept_content=['json'],

    # Timezone
    timezone='UTC',
    enable_utc=True,

    # Task configuration
    result_expires=3600,  # Results expire after 1 hour
    worker_prefetch_multiplier=1,  # Take one task at a time
    task_acks_late=True,  # Acknowledge task after completion
    task_reject_on_worker_lost=True,  # Requeue if worker dies

    # Worker pool - use 'threads' for Windows + async compatibility
    # Celery time limits and worker_max_tasks_per_child do not work with the threads pool, so the time of one task
    # is limited inside parse_book (TASK_TIMEOUT)
    # Лимиты времени Celery и worker_max_tasks_per_child не работают с пулом потоков, поэтому время одной задачи
    # ограничено внутри parse_book (TASK_TIMEOUT)
    worker_pool='threads' if platform.system() in ['Windows', 'win32'] else 'prefork',

    # Periodic tasks schedule: a safety net that saves the books left in the cache (e.g. after a crashed scraper);
    # the scraper itself saves everything at the end of its run.
    # A tick that has not started within the interval is dropped (expires), so ticks do not pile up in the queue
    # behind the parsing tasks.
    # Периодические задачи: страховка, сохраняет книги, оставшиеся в кэше (например, после упавшего скрейпера);
    # сам скрейпер сохраняет всё в конце работы.
    # Тик, не начавший выполнение за интервал, отбрасывается (expires), поэтому тики не копятся в очереди за
    # задачами парсинга.
    beat_schedule={
        'collect-and-save-books': {
            'task': 'book_scraper.tasks.collect_and_save',
            'schedule': scraper_settings.collect_interval,
            'options': {'expires': scraper_settings.collect_interval},
        },
    },
)

# Redis cache client (for storing parsed books)
cache = redis.Redis(
    host=redis_settings.host,
    port=redis_settings.port,
    db=redis_settings.cache_db,
    decode_responses=True  # type: ignore   # Auto decode bytes to strings
)
