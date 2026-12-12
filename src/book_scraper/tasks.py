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


# Columns of the books table that bulk_save_to_db writes, in the order of book_row(); id is generated by the database
# Колонки таблицы books, которые пишет bulk_save_to_db, в порядке book_row(); id генерирует база данных
BOOK_COLUMNS = ('title', 'category', 'price', 'currency', 'rating', 'available', 'image_url', 'description', 'upc',
                'product_type', 'price_excl_tax', 'price_incl_tax', 'tax', 'reviews_count', 'extra_info', 'url',
                'scraped_at')

# Upsert: a new book is inserted; a known one (same url) is updated by every column but url, and only if the incoming
# scrape is newer, so that the order of batches does not matter and a repeated write of the same entry changes nothing.
# RETURNING gives the rows that were inserted or updated.
# Upsert: новая книга вставляется; известная (тот же url) обновляется по всем колонкам, кроме url, и только если
# пришедший скрейп новее, поэтому порядок батчей не важен, а повторная запись той же записи ничего не меняет.
# RETURNING возвращает вставленные и обновлённые строки.
UPSERT_BOOKS_SQL = f"""
    INSERT INTO books ({', '.join(BOOK_COLUMNS)})
    VALUES %s
    ON CONFLICT (url) DO UPDATE SET {', '.join(f'{name} = EXCLUDED.{name}' for name in BOOK_COLUMNS if name != 'url')}
    WHERE EXCLUDED.scraped_at > books.scraped_at
    RETURNING id, url
"""


def book_row(book: Book) -> tuple:
    """
    Convert a Book to the row of values for UPSERT_BOOKS_SQL (the order of BOOK_COLUMNS)
    Преобразует Book в строку значений для UPSERT_BOOKS_SQL (порядок BOOK_COLUMNS)

    Args:
        book: Book to write

    Returns:
        tuple: Values of the columns
    """
    return (book.title, book.category, book.price, book.currency, book.rating, book.available, book.image_url,
            book.description, book.upc, book.product_type, book.price_excl_tax, book.price_incl_tax, book.tax,
            book.reviews_count, Json(book.extra_info), book.url, book.scraped_at)


def newest_book_per_url(books: list[Book]) -> list[Book]:
    """
    Keep the newest scrape of every url and sort the books by url. Two rows of one url in a single INSERT ... ON
    CONFLICT DO UPDATE fail the whole statement; the fixed order makes parallel batches lock shared rows in the same
    order, so they cannot deadlock.
    Оставляет самый новый скрейп каждого url и сортирует книги по url. Две строки с одним url в одном INSERT ... ON
    CONFLICT DO UPDATE роняют весь запрос; фиксированный порядок заставляет параллельные батчи блокировать общие
    строки в одном порядке, поэтому взаимной блокировки не будет.

    Args:
        books: Books of one batch, may contain several scrapes of the same url

    Returns:
        list[Book]: One book per url, sorted by url
    """
    newest: dict[str, Book] = {}
    for book in books:
        current = newest.get(book.url)
        if current is None or book.scraped_at > current.scraped_at:
            newest[book.url] = book
    return sorted(newest.values(), key=lambda item: item.url)


def read_cached_books(task_ids: list[str]) -> tuple[list[Book], list[str], int]:
    """
    Read the books of the given tasks from the Redis cache; an entry that is not a valid Book is skipped with a
    warning (it stays in the cache until its TTL expires)
    Читает книги указанных задач из кэша Redis; запись, не являющаяся корректной Book, пропускается с предупреждением
    (она остаётся в кэше до истечения TTL)

    Args:
        task_ids: List of task IDs (cache keys)

    Returns:
        tuple[list[Book], list[str], int]: Valid books, their cache keys and the number of skipped entries
    """
    books: list[Book] = []
    cache_keys: list[str] = []
    error_count = 0

    for task_id in task_ids:
        cache_key = f'book:{task_id}'
        book_json = cache.get(cache_key)

        if not book_json:
            continue

        # Validate the entry as a Book first; a bad entry is skipped, no rollback is needed
        # Сначала проверяем запись как Book; плохая запись пропускается, rollback не нужен
        try:
            books.append(Book.model_validate_json(book_json))
        except ValidationError as book_err:
            error_count += 1
            logger.warning('Invalid book in cache for task %s: %s', task_id, book_err)
            continue
        cache_keys.append(cache_key)

    return books, cache_keys, error_count


def upsert_books(batch: list[Book]) -> tuple[int, int]:
    """
    Write the books to PostgreSQL in one transaction (UPSERT_BOOKS_SQL); the new books are told from the updated ones
    by the urls the database knew before the write
    Записывает книги в PostgreSQL одной транзакцией (UPSERT_BOOKS_SQL); новые книги отличаются от обновлённых по url,
    которые база знала до записи

    Args:
        batch: One book per url (see newest_book_per_url)

    Returns:
        tuple[int, int]: Number of inserted and of updated books (the rest of the batch was already up to date)

    Raises:
        psycopg2.DatabaseError: If the write fails (the transaction is rolled back)
    """
    # db_connection commits on success, rolls back on an error and always closes the connection
    # db_connection делает commit при успехе, rollback при ошибке и всегда закрывает соединение
    with db_connection() as connection, connection.cursor() as cursor:
        # Same transaction as the write, so the counts of the log are consistent
        # Та же транзакция, что и запись, поэтому счётчики в логе согласованы
        cursor.execute('SELECT url FROM books WHERE url = ANY(%s)', ([book.url for book in batch],))
        known_urls = {row[0] for row in cursor.fetchall()}
        written_rows = execute_values(cursor, UPSERT_BOOKS_SQL, [book_row(book) for book in batch],
                                      page_size=len(batch), fetch=True)
    updated_count = sum(1 for _, url in written_rows if url in known_urls)
    return len(written_rows) - updated_count, updated_count


@app.task
def bulk_save_to_db(task_ids: list[str]) -> int:
    """
    Save batch of books from Redis cache to PostgreSQL (upsert by url: a newer scrape updates a known book). An
    invalid cache entry (broken JSON, an old format) is skipped with a warning; of several entries with the same url
    the newest is written and all of them are removed from the cache after the commit.
    Сохраняет батч книг из кэша Redis в PostgreSQL (upsert по url: более новый скрейп обновляет известную книгу).
    Некорректная запись кэша (битый JSON, старый формат) пропускается с предупреждением; из нескольких записей с
    одним url пишется самая новая, из кэша после commit удаляются все.

    Args:
        task_ids: List of task IDs (cache keys)

    Returns:
        int: Number of different books (urls) processed in the batch

    Raises:
        psycopg2.DatabaseError: If the database write fails; the batch is rolled back and its books stay in the cache
    """
    if not task_ids:
        return 0

    books, cache_keys, error_count = read_cached_books(task_ids)
    if not books:
        logger.info('Saved 0 new and 0 updated books to database (0 already up to date, 0 duplicates, %s errors)',
                    error_count)
        return 0

    batch = newest_book_per_url(books)
    try:
        new_count, updated_count = upsert_books(batch)
    except psycopg2.DatabaseError as db_err:
        logger.error('Database write error, %s books not saved (they stay in the cache): %s', len(batch), db_err)
        raise

    # The cache is cleaned only after the commit
    # Кэш очищается только после commit
    cache.delete(*cache_keys)

    logger.info('Saved %s new and %s updated books to database (%s already up to date, %s duplicates, %s errors)',
                new_count, updated_count, len(batch) - new_count - updated_count, len(books) - len(batch),
                error_count)
    return len(batch)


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
