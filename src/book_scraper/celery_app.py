"""
Celery application: broker, result backend, serialization, worker pool, beat schedule and the shared cache client
Приложение Celery: брокер, backend результатов, сериализация, пул воркеров, расписание beat и клиент кэша
"""

import platform

from celery import Celery  # pylint: disable=import-error
import redis  # pylint: disable=import-error
from book_scraper.config import redis_settings, scraper_settings

# Initialize Celery app / Инициализация приложения Celery
app = Celery('book_scraper')

# Main Celery configuration / Основная конфигурация Celery
app.conf.update(
    # Broker and backend from environment / Брокер и backend из переменных окружения
    broker_url=f'redis://{redis_settings.host}:{redis_settings.port}/{redis_settings.broker_db}',
    result_backend=f'redis://{redis_settings.host}:{redis_settings.port}/{redis_settings.backend_db}',
    include=['book_scraper.tasks'],

    # Serialization / Сериализация
    task_serializer='json',
    result_serializer='json',
    accept_content=['json'],

    # Timezone / Часовой пояс
    timezone='UTC',
    enable_utc=True,

    # Task configuration / Настройки задач
    result_expires=3600,  # Results expire after 1 hour / Результаты истекают через 1 час
    worker_prefetch_multiplier=1,  # Take one task at a time / Брать по одной задаче
    task_acks_late=True,  # Acknowledge task after completion / Подтверждать задачу после выполнения
    task_reject_on_worker_lost=True,  # Requeue if worker dies / Вернуть в очередь, если воркер упал

    # Worker pool: 'threads' on Windows (async compatibility) / Пул воркеров: 'threads' на Windows (для async)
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

# Redis cache client (for storing parsed books) / Клиент кэша Redis (для хранения разобранных книг)
cache = redis.Redis(
    host=redis_settings.host,
    port=redis_settings.port,
    db=redis_settings.cache_db,
    # Auto decode bytes to strings / Автоматически декодировать байты в строки
    decode_responses=True  # type: ignore
)
