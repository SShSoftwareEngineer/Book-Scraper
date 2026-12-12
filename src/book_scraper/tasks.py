"""
Celery tasks for book scraping using async Playwright
Optimized for Windows + Redis + Celery
"""

import asyncio
import contextlib
import threading
from celery.utils.log import get_task_logger

from playwright.async_api import async_playwright  # pylint: disable=import-error
import psycopg2  # pylint: disable=import-error
from psycopg2.extras import Json, execute_values  # pylint: disable=import-error
from pydantic import ValidationError
from book_scraper.celery_app import app, cache
from book_scraper.config import TASK_RETRY_DELAY, scraper_settings
from book_scraper.db import db_connection
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError
from book_scraper.models import Book
from book_scraper.parsers import parse_book_page

# Thread-local storage for Playwright instances (one per thread)
_thread_local = threading.local()

# Создаем логгер, который Celery считает "своим"
logger = get_task_logger(__name__)


async def close_browser(browser, playwright) -> None:
    """
    Close a browser and stop its Playwright driver; errors of an already dead browser are ignored
    Закрывает браузер и останавливает драйвер Playwright; ошибки уже упавшего браузера игнорируются

    Args:
        browser: Playwright browser or None
        playwright: Started Playwright driver or None
    """
    try:
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()
    finally:
        # The driver is stopped even if the attempt is cancelled while the browser is closing
        # Драйвер останавливается, даже если попытку отменили во время закрытия браузера
        if playwright is not None:
            with contextlib.suppress(Exception):
                await playwright.stop()


async def reset_thread_browser() -> None:
    """
    Forget the Playwright objects cached for this thread and close them
    Забывает объекты Playwright, закэшированные для этого потока, и закрывает их
    """
    browser = getattr(_thread_local, 'browser', None)
    playwright = getattr(_thread_local, 'playwright', None)
    # Delete before any await: a cancellation during the close must not leave a dead cache behind
    # Удаляем до любого await: отмена во время закрытия не должна оставить мёртвый кэш
    for attr in ('context', 'browser', 'playwright'):
        if hasattr(_thread_local, attr):
            delattr(_thread_local, attr)
    await close_browser(browser, playwright)


async def get_browser_context():
    """
    Get or create Playwright browser context for current Celery worker thread; a closed browser is replaced
    Возвращает или создаёт контекст браузера Playwright для текущего потока воркера; закрытый браузер заменяется
    """
    context = getattr(_thread_local, 'context', None)
    browser = getattr(_thread_local, 'browser', None)
    if context is not None and browser is not None and browser.is_connected():
        return context
    if context is not None:
        # Chromium of this thread died (killed, out of memory, crashed): without a reset every task of the
        # thread would fail on new_page() until the worker is restarted
        # Chromium этого потока упал (убит, нехватка памяти, сбой): без сброса каждая задача потока падала бы
        # на new_page() до перезапуска воркера
        logger.warning('Browser of this thread was closed, starting a new one')
        await reset_thread_browser()
    playwright = None
    browser = None

    try:
        playwright = await async_playwright().start()

        browser = await playwright.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])

        context = await browser.new_context()
    except BaseException:  # also CancelledError: the attempt may be cancelled by the task time limit
        await close_browser(browser, playwright)
        raise

    _thread_local.playwright = playwright
    _thread_local.browser = browser
    _thread_local.context = context
    return context


def get_event_loop():
    """Get or create event loop for current thread"""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop


async def scrape_book_with_browser(url: str) -> Book:
    """
    Parse single book using async Playwright; the page is always closed, errors are passed to the caller
    Разбирает одну книгу через async Playwright; страница закрывается всегда, ошибки передаются вызывающему

    Args:
        url: Book URL to parse

    Returns:
        Book: Parsed book

    Raises:
        PermanentScrapeError: If the page does not exist or has unexpected data (the task is not retried)
        Exception: Any other error (the task is retried)
    """
    page = None
    try:
        context = await get_browser_context()
        page = await context.new_page()
        return await parse_book_page(page, url)
    finally:
        if page:
            # A failed close (e.g. a crashed browser) must not hide the real error
            # Сбой закрытия (например, упавший браузер) не должен скрывать настоящую ошибку
            with contextlib.suppress(Exception):
                await page.close()


@app.task(bind=True, autoretry_for=(Exception,), dont_autoretry_for=(PermanentScrapeError,),
          max_retries=scraper_settings.max_retries, default_retry_delay=TASK_RETRY_DELAY)
def parse_book(self, url: str):
    """
    Parse single book and store result in Redis cache. One attempt is limited by TASK_TIMEOUT (Celery time limits
    do not work with the threads pool). Any error, including the timeout, is retried except PermanentScrapeError
    (page not found, unexpected data): such a task fails at once with the real reason.
    Разбирает одну книгу и кладёт результат в кэш Redis. Одна попытка ограничена TASK_TIMEOUT (лимиты времени Celery
    не работают с пулом потоков). Любая ошибка, включая таймаут, повторяется, кроме PermanentScrapeError (страницы
    нет, неожиданные данные): такая задача сразу падает с настоящей причиной.

    Args:
        self: Celery task instance
        url: Book URL to parse

    Returns:
        str: Task ID (used as cache key)

    Raises:
        TemporaryScrapeError: If the attempt did not finish within TASK_TIMEOUT (the task is retried)
    """
    # Get or create event loop for this thread
    loop = get_event_loop()

    # Run async parser in thread's event loop; wait_for cancels the attempt and frees the thread on timeout
    try:
        book = loop.run_until_complete(
            asyncio.wait_for(scrape_book_with_browser(url), timeout=scraper_settings.task_timeout))
    except TimeoutError as err:
        raise TemporaryScrapeError(f'Timed out after {scraper_settings.task_timeout:g} s: {url}') from err

    # Store in Redis cache with task_id as key
    cache_key = f'book:{self.request.id}'
    cache.set(cache_key, book.model_dump_json(), ex=3600)
    logger.debug('Parsed and cached: %s', url)
    return self.request.id


@app.task
def bulk_save_to_db(task_ids: list[str]) -> int:
    """
    Save batch of books from Redis cache to PostgreSQL. A cache entry that is not a valid Book (broken JSON, an old
    format) is skipped with a warning and stays in the cache until its TTL expires.
    Сохраняет батч книг из кэша Redis в PostgreSQL. Запись кэша, не являющаяся корректной Book (битый JSON, старый
    формат), пропускается с предупреждением и остаётся в кэше до истечения TTL.

    Args:
        task_ids: List of task IDs (cache keys)

    Returns:
        int: Number of books processed in the batch

    Raises:
        psycopg2.DatabaseError: If the database write fails; the batch is rolled back and its books stay in the cache
    """
    if not task_ids:
        return 0

    batch_buffer = []
    cache_keys_to_delete = []
    error_count = 0

    for task_id in task_ids:
        cache_key = f'book:{task_id}'
        book_json = cache.get(cache_key)

        if not book_json:
            continue

        # Validate the entry as a Book first; a bad entry is skipped, no rollback is needed
        # Сначала проверяем запись как Book; плохая запись пропускается, rollback не нужен
        try:
            book = Book.model_validate_json(book_json)
        except ValidationError as book_err:
            error_count += 1
            logger.warning('Invalid book in cache for task %s: %s', task_id, book_err)
            continue

        batch_buffer.append((
            book.title,
            book.category,
            book.price,
            book.currency,
            book.rating,
            book.available,
            book.image_url,
            book.description,
            book.upc,
            book.product_type,
            book.price_excl_tax,
            book.price_incl_tax,
            book.tax,
            book.reviews_count,
            Json(book.extra_info),
            book.url,
            book.scraped_at,
        ))
        cache_keys_to_delete.append(cache_key)

    if not batch_buffer:
        logger.info('Saved 0 new books to database (0 already in database, %s errors)', error_count)
        return 0

    # RETURNING gives the rows that were really inserted; the rest of the batch was already in the database
    # db_connection commits on success, rolls back on an error and always closes the connection
    # RETURNING возвращает реально вставленные строки; остальные книги батча уже были в БД
    # db_connection делает commit при успехе, rollback при ошибке и всегда закрывает соединение
    try:
        with db_connection() as connection, connection.cursor() as cursor:
            inserted_rows = execute_values(cursor, """
                                           INSERT INTO books (title, category, price, currency, rating, available,
                                                              image_url, description, upc, product_type,
                                                              price_excl_tax, price_incl_tax, tax, reviews_count,
                                                              extra_info, url, scraped_at)
                                           VALUES %s ON CONFLICT (url) DO NOTHING RETURNING id
                                           """, batch_buffer, page_size=len(batch_buffer), fetch=True)
    except psycopg2.DatabaseError as db_err:
        logger.error('Database write error, %s books not saved (they stay in the cache): %s',
                     len(batch_buffer), db_err)
        raise

    # The cache is cleaned only after the commit
    # Кэш очищается только после commit
    cache.delete(*cache_keys_to_delete)

    saved_count = len(batch_buffer)
    inserted_count = len(inserted_rows)
    logger.info('Saved %s new books to database (%s already in database, %s errors)',
                inserted_count, saved_count - inserted_count, error_count)
    return saved_count


@app.task
def collect_and_save() -> list[str]:
    """
    Collect parsed books from Redis and save them to database in batches. The scraper calls it at the end of its run
    (the main way); Celery Beat calls it periodically as a safety net for books left in the cache.
    Собирает разобранные книги из Redis и сохраняет их в БД батчами. Скрейпер вызывает её в конце работы
    (основной способ); Celery Beat вызывает периодически как страховку для книг, оставшихся в кэше.

    Returns:
        list[str]: IDs of database write tasks
    """
    # Get all book cache keys
    pattern = 'book:*'
    book_keys = list(cache.scan_iter(match=pattern, count=100))  # pylint: disable=no-member

    if not book_keys:
        return []

    # Extract task IDs from keys
    task_ids = [key.split(':')[1] for key in book_keys]

    # Split into batches
    batch_size = scraper_settings.batch_size
    batches = [task_ids[i:i + batch_size] for i in range(0, len(task_ids), batch_size)]

    logger.info('Collecting %s books in %s batches', len(task_ids), len(batches))

    # Send each batch to database writer
    batch_task_ids = []
    for batch in batches:
        result = bulk_save_to_db.delay(batch)
        batch_task_ids.append(result.id)
    return batch_task_ids
