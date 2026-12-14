"""
Celery tasks: parse one book with async Playwright into the Redis cache, save batches of books to PostgreSQL
Задачи Celery: разбор одной книги через async Playwright в кэш Redis, сохранение батчей книг в PostgreSQL
"""

import asyncio
import contextlib
import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any
from celery import Task  # pylint: disable=import-error
from celery.utils.log import get_task_logger

from playwright.async_api import (  # pylint: disable=import-error
    Browser, BrowserContext, Playwright, async_playwright)
import psycopg2  # pylint: disable=import-error
from psycopg2.extras import Json, execute_values  # pylint: disable=import-error
from pydantic import ValidationError
from book_scraper.celery_app import app, cache
from book_scraper.config import TASK_RETRY_DELAY, scraper_settings
from book_scraper.db import db_connection
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError
from book_scraper.models import (KIND_DATABASE_CONSTRAINT, KIND_DATABASE_DATA, Book, SkippedBook,
                                 explain_invalid_book)
from book_scraper.parsers import parse_book_page

# Thread-local storage for Playwright instances (one per thread)
# Потоковое хранилище объектов Playwright (по одному на поток)
_thread_local = threading.local()

# Logger that Celery treats as its own / Логгер, который Celery считает «своим»
logger = get_task_logger(__name__)


async def close_browser(browser: Browser | None, playwright: Playwright | None) -> None:
    """
    Close a browser and stop its Playwright driver; errors of an already dead browser are ignored
    Закрывает браузер и останавливает драйвер Playwright; ошибки уже упавшего браузера игнорируются

    Args:
        browser: Playwright browser, None if it was not started
        playwright: Started Playwright driver, None if it was not started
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


async def get_browser_context() -> BrowserContext:
    """
    Get or create Playwright browser context for current Celery worker thread; a closed browser is replaced
    Возвращает или создаёт контекст браузера Playwright для текущего потока воркера; закрытый браузер заменяется

    Returns:
        BrowserContext: Context cached for this thread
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
    # Also CancelledError: the attempt may be cancelled by the task time limit
    # Включая CancelledError: попытка может быть отменена лимитом времени задачи
    except BaseException:
        await close_browser(browser, playwright)
        raise

    _thread_local.playwright = playwright
    _thread_local.browser = browser
    _thread_local.context = context
    return context


def get_event_loop() -> asyncio.AbstractEventLoop:
    """
    Get or create event loop for current thread
    Возвращает или создаёт цикл событий для текущего потока

    Returns:
        asyncio.AbstractEventLoop: Open event loop of this thread
    """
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
def parse_book(self: Task, url: str) -> str | None:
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
        str | None: Task ID (used as cache key); None only outside a running task

    Raises:
        TemporaryScrapeError: If the attempt did not finish within TASK_TIMEOUT (the task is retried)
    """
    # Get or create event loop for this thread / Берём или создаём цикл событий для этого потока
    loop = get_event_loop()

    # Run async parser in thread's event loop; wait_for cancels the attempt and frees the thread on timeout
    # Запускаем async-парсер в цикле событий потока; wait_for отменяет попытку и освобождает поток по таймауту
    try:
        book = loop.run_until_complete(
            asyncio.wait_for(scrape_book_with_browser(url), timeout=scraper_settings.task_timeout))
    except TimeoutError as err:
        raise TemporaryScrapeError(f'Timed out after {scraper_settings.task_timeout:g} s: {url}') from err

    # Store in Redis cache with task_id as key / Кладём в кэш Redis, ключ - task_id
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


def book_row(book: Book) -> tuple[Any, ...]:
    """
    Convert a Book to the row of values for UPSERT_BOOKS_SQL (the order of BOOK_COLUMNS)
    Преобразует Book в строку значений для UPSERT_BOOKS_SQL (порядок BOOK_COLUMNS)

    Args:
        book: Book to write

    Returns:
        tuple[Any, ...]: Values of the columns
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


@dataclass
class CachedBooks:
    """
    Books read from the Redis cache for one batch
    Книги, прочитанные из кэша Redis для одного батча

    Attributes:
        books: Valid books.
        keys: Cache keys of the valid books.
        skipped: Cache entries that are not valid books, with the reasons.
        skipped_keys: Cache keys of the skipped entries.
    """
    books: list[Book] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    skipped: list[SkippedBook] = field(default_factory=list)
    skipped_keys: list[str] = field(default_factory=list)


def entry_url(book_json: str | bytes) -> str | None:
    """
    Best-effort URL of a cache entry that is not a valid Book (None if it cannot be read)
    URL записи кэша, не являющейся корректной Book, по возможности (None, если прочитать нельзя)

    Args:
        book_json: Raw cache entry

    Returns:
        str | None: The url field of the entry, None if the entry is not JSON or has no string url
    """
    try:
        url = json.loads(book_json).get('url')
    except (ValueError, AttributeError):
        return None
    return url if isinstance(url, str) else None


def read_cached_books(task_ids: list[str]) -> CachedBooks:
    """
    Read the books of the given tasks from the Redis cache; an entry that is not a valid Book is recorded with the
    reason (broken JSON, an old format, wrong values) and its key is kept to be removed after the write
    Читает книги указанных задач из кэша Redis; запись, не являющаяся корректной Book, фиксируется с причиной (битый
    JSON, старый формат, неверные значения), а её ключ запоминается, чтобы удалить после записи

    Args:
        task_ids: List of task IDs (cache keys)

    Returns:
        CachedBooks: Valid books and skipped entries
    """
    cached = CachedBooks()

    for task_id in task_ids:
        cache_key = f'book:{task_id}'
        book_json = cache.get(cache_key)

        if not book_json:
            continue

        # Validate the entry as a Book first; a bad entry is skipped, no rollback is needed
        # Сначала проверяем запись как Book; плохая запись пропускается, rollback не нужен
        try:
            cached.books.append(Book.model_validate_json(book_json))
        except ValidationError as book_err:
            kind, reason = explain_invalid_book(book_err)
            cached.skipped.append(SkippedBook(task_id=task_id, url=entry_url(book_json), kind=kind, reason=reason))
            cached.skipped_keys.append(cache_key)
            continue
        cached.keys.append(cache_key)

    return cached


def describe_db_error(error: psycopg2.Error) -> str:
    """
    One-line description of a database error: the error class and the first line of the server message
    Описание ошибки БД одной строкой: класс ошибки и первая строка сообщения сервера

    Args:
        error: Error raised by psycopg2

    Returns:
        str: '<error class>: <first line of the server message>'
    """
    lines = (error.pgerror or str(error)).strip().splitlines()
    message = lines[0].removeprefix('ERROR:').strip() if lines else ''
    return f'{type(error).__name__}: {message}'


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


def upsert_books_one_by_one(batch: list[Book]) -> tuple[int, int, list[SkippedBook]]:
    """
    Write the books one by one in one transaction, every book in its own SAVEPOINT: a book the database rejects
    (IntegrityError, DataError) is rolled back alone and reported, the other books are saved. If the database rejects
    every book, the cause is probably not the books (e.g. the code and the schema do not match), so nothing is
    written and the first error is raised.
    Записывает книги по одной в одной транзакции, каждую в своём SAVEPOINT: книга, которую БД отвергла
    (IntegrityError, DataError), откатывается отдельно и попадает в отчёт, остальные сохраняются. Если БД отвергла все
    книги, причина, вероятно, не в книгах (например, код и схема не совпадают), поэтому ничего не пишется и
    выбрасывается первая ошибка.

    Args:
        batch: One book per url (see newest_book_per_url)

    Returns:
        tuple[int, int, list[SkippedBook]]: Number of inserted and of updated books and the rejected books

    Raises:
        psycopg2.DatabaseError: If the write fails for a reason that is not a single book, or every book is rejected
    """
    written_rows: list[tuple] = []
    rejected: list[SkippedBook] = []
    first_error: psycopg2.Error | None = None
    with db_connection() as connection, connection.cursor() as cursor:
        cursor.execute('SELECT url FROM books WHERE url = ANY(%s)', ([book.url for book in batch],))
        known_urls = {row[0] for row in cursor.fetchall()}
        for book in batch:
            cursor.execute('SAVEPOINT book_row')
            try:
                written_rows.extend(execute_values(cursor, UPSERT_BOOKS_SQL, [book_row(book)], page_size=1,
                                                   fetch=True))
            except (psycopg2.IntegrityError, psycopg2.DataError) as err:
                cursor.execute('ROLLBACK TO SAVEPOINT book_row')
                first_error = first_error or err
                kind = KIND_DATABASE_CONSTRAINT if isinstance(err, psycopg2.IntegrityError) else KIND_DATABASE_DATA
                rejected.append(SkippedBook(task_id=None, url=book.url, kind=kind, reason=describe_db_error(err)))
            else:
                cursor.execute('RELEASE SAVEPOINT book_row')
        if first_error is not None and len(rejected) == len(batch):
            raise first_error
    updated_count = sum(1 for _, url in written_rows if url in known_urls)
    return len(written_rows) - updated_count, updated_count, rejected


def write_batch(batch: list[Book]) -> tuple[int, int, list[SkippedBook]]:
    """
    Write the batch with one INSERT; if the database rejects a single book (IntegrityError, DataError), roll the
    batch back and write the books one by one so that only the bad ones are lost
    Записывает батч одним INSERT; если БД отвергла отдельную книгу (IntegrityError, DataError), откатывает батч и
    записывает книги по одной, чтобы пропали только плохие

    Args:
        batch: One book per url (see newest_book_per_url)

    Returns:
        tuple[int, int, list[SkippedBook]]: Number of inserted and of updated books and the rejected books

    Raises:
        psycopg2.DatabaseError: If the write fails for a reason that is not a single book, or every book is rejected
    """
    try:
        new_count, updated_count = upsert_books(batch)
    except (psycopg2.IntegrityError, psycopg2.DataError) as err:
        logger.warning('The database rejected a book of a batch of %s (%s), writing the books one by one',
                       len(batch), describe_db_error(err))
        return upsert_books_one_by_one(batch)
    return new_count, updated_count, []


def log_skipped(skipped: SkippedBook) -> None:
    """
    Log one skipped book: ERROR if the database rejected it, WARNING for a bad cache entry
    Логирует одну пропущенную книгу: ERROR, если её отвергла БД, WARNING для плохой записи кэша

    Args:
        skipped: Skipped book with the reason
    """
    level = logging.ERROR if skipped['kind'].startswith('database') else logging.WARNING
    logger.log(level, 'Book skipped (%s): %s: %s', skipped['kind'], skipped['url'] or f"task {skipped['task_id']}",
               skipped['reason'])


@app.task
def bulk_save_to_db(task_ids: list[str]) -> dict[str, Any]:
    """
    Save batch of books from Redis cache to PostgreSQL (upsert by url: a newer scrape updates a known book). Of
    several cache entries with the same url the newest is written. A book that cannot be saved is skipped, not
    retried: a bad cache entry (broken JSON, an old format) or a book the database rejects (IntegrityError,
    DataError; the other books of the batch are still saved). All the entries, saved and skipped, are removed from
    the cache after the commit. If the database rejects every book or fails for another reason, the task fails and
    the books stay in the cache.
    Сохраняет батч книг из кэша Redis в PostgreSQL (upsert по url: более новый скрейп обновляет известную книгу). Из
    нескольких записей с одним url пишется самая новая. Книга, которую нельзя сохранить, пропускается без повторов:
    плохая запись кэша (битый JSON, старый формат) или книга, отвергнутая БД (IntegrityError, DataError; остальные
    книги батча сохраняются). Все записи, сохранённые и пропущенные, удаляются из кэша после commit. Если БД отвергла
    все книги или упала по другой причине, задача падает, а книги остаются в кэше.

    Args:
        task_ids: List of task IDs (cache keys)

    Returns:
        dict[str, Any]: {'books': number of different books (urls) saved or already up to date,
            'skipped': list of SkippedBook}

    Raises:
        psycopg2.DatabaseError: If the database write fails; the batch is rolled back and its books stay in the cache
    """
    if not task_ids:
        return {'books': 0, 'skipped': []}

    cached = read_cached_books(task_ids)
    batch = newest_book_per_url(cached.books)
    new_count = updated_count = 0
    rejected: list[SkippedBook] = []
    if batch:
        try:
            new_count, updated_count, rejected = write_batch(batch)
        except psycopg2.DatabaseError as db_err:
            logger.error('Database write error, %s books not saved (they stay in the cache): %s',
                         len(batch), db_err)
            raise

    # The cache is cleaned only after the commit / Кэш очищается только после commit
    keys_to_delete = cached.keys + cached.skipped_keys
    if keys_to_delete:
        cache.delete(*keys_to_delete)

    skipped = cached.skipped + rejected
    for item in skipped:
        log_skipped(item)
    saved_count = len(batch) - len(rejected)
    logger.info('Saved %s new and %s updated books to database (%s already up to date, %s duplicates, %s skipped)',
                new_count, updated_count, saved_count - new_count - updated_count,
                len(cached.books) - len(batch), len(skipped))
    return {'books': saved_count, 'skipped': skipped}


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
    # Get all book cache keys / Берём все ключи книг в кэше
    pattern = 'book:*'
    book_keys = list(cache.scan_iter(match=pattern, count=100))  # pylint: disable=no-member

    if not book_keys:
        return []

    # Extract task IDs from keys / Извлекаем id задач из ключей
    task_ids = [key.split(':')[1] for key in book_keys]

    # Split into batches / Делим на батчи
    batch_size = scraper_settings.batch_size
    batches = [task_ids[i:i + batch_size] for i in range(0, len(task_ids), batch_size)]

    logger.info('Collecting %s books in %s batches', len(task_ids), len(batches))

    # Send each batch to database writer / Отправляем каждый батч на запись в БД
    batch_task_ids = []
    for batch in batches:
        result = bulk_save_to_db.delay(batch)
        batch_task_ids.append(result.id)
    return batch_task_ids
