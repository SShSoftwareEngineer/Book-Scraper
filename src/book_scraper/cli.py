"""
Scraper entry point (`book-scraper`): collects book URLs, sends parsing tasks to Celery, waits for them and saves
the books to the database
Точка входа скрейпера (`book-scraper`): собирает URL книг, отправляет задачи разбора в Celery, дожидается их и
сохраняет книги в БД
"""

import argparse
import asyncio
import logging
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from celery import states
from celery.result import AsyncResult

from book_scraper.config import TASK_RETRY_DELAY, docker_settings, flower_settings, logging_settings, scraper_settings
from book_scraper.exit_codes import EXIT_FAILED, EXIT_OK, EXIT_PARTIAL
from book_scraper.models import (KIND_DATABASE_CONSTRAINT, KIND_DATABASE_DATA, KIND_INVALID_BOOK, KIND_INVALID_JSON,
                                 ListingResult, SkippedBook)
from book_scraper.parsers import book_urls_parser
from book_scraper.tasks import parse_book, collect_and_save
from book_scraper.celery_app import app

logger = logging.getLogger(__name__)

# Wording of the kinds of reasons why a book was skipped while saving (see models.SkippedBook)
# Формулировки видов причин, по которым книга пропущена при сохранении (см. models.SkippedBook)
SKIPPED_KIND_LABELS = {
    KIND_INVALID_JSON: 'invalid JSON in the cache',
    KIND_INVALID_BOOK: 'not a valid book in the cache',
    KIND_DATABASE_CONSTRAINT: 'rejected by a database constraint',
    KIND_DATABASE_DATA: 'value does not fit the column type',
}


def parse_args() -> argparse.Namespace:
    """
    Parse command line arguments for scraper logging
    Разбирает аргументы командной строки для логирования скрейпера

    Returns:
        argparse.Namespace: Arguments `loglevel` and `logfile`
    """
    parser = argparse.ArgumentParser(description='Run book scraper and wait for Celery tasks.')
    parser.add_argument(
        '--loglevel',
        default=logging_settings.scraper,
        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
        help='Logging level for the scraper process.',
    )
    parser.add_argument(
        '--logfile',
        default=None,
        help='Optional file path for scraper logs.',
    )
    return parser.parse_args()


def configure_logging(loglevel: str, logfile: str | None = None) -> None:
    """
    Configure console and optional file logging for this process
    Настраивает вывод логов в консоль и, при необходимости, в файл для этого процесса

    Args:
        loglevel: Logging level name, e.g. 'INFO'
        logfile: Path of the log file, None for console only
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]

    if logfile:
        log_path = Path(logfile)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path, encoding='utf-8'))

    logging.basicConfig(
        level=getattr(logging, loglevel.upper(), logging.INFO),
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        handlers=handlers,
        force=True,
    )


def unique_urls(listings: list[ListingResult]) -> tuple[list[str], int]:
    """
    Merge URLs of all listings into one list without duplicates (first occurrence wins, order is kept)
    Объединяет URL всех листингов в один список без дублей (остаётся первое вхождение, порядок сохраняется)

    Args:
        listings: Crawl results
    Returns:
        tuple[list[str], int]: Unique URLs and the number of removed duplicates
    """
    all_urls = [url for listing in listings for url in listing.urls]
    unique = list(dict.fromkeys(all_urls))
    return unique, len(all_urls) - len(unique)


def log_listings_summary(listings: list[ListingResult], unique_count: int, duplicates: int) -> None:
    """
    Log the crawl result: one INFO line for the successful part, a detailed WARNING for every problem
    Логирует результат обхода: одна строка INFO по успешной части, подробный WARNING на каждую проблему

    Args:
        listings: Crawl results
        unique_count: Number of unique book URLs collected
        duplicates: Number of duplicate URLs removed
    """
    problems = [listing for listing in listings if not listing.complete]
    for listing in listings:
        if listing.complete:
            logger.debug('Listing %s: read completely, %s page(s), %s URLs',
                         listing.name or listing.start_url, listing.pages_read, len(listing.urls))
    for listing in problems:
        label = f'category "{listing.name}"' if listing.name else 'listing'
        if listing.start_url is None:
            logger.warning('Problem with %s: %s', label, listing.error)
            continue
        logger.warning(
            'Problem with %s (first page: %s): stopped at page %s (%s) after %s attempt(s): %s. '
            'Collected %s URLs from %s page(s) before the stop, the rest of this listing is skipped',
            label, listing.start_url, listing.stopped_at_page, listing.failed_url, listing.attempts, listing.error,
            len(listing.urls), listing.pages_read)
    logger.info('Crawl finished: %s of %s listing(s) read completely, %s unique URLs (%s duplicates removed)',
                len(listings) - len(problems), len(listings), unique_count, duplicates)


@dataclass
class WaitResult:
    """
    Outcome of waiting for a group of Celery tasks
    Итог ожидания группы задач Celery

    Attributes:
        total: Number of tasks waited for
        succeeded: Number of tasks finished successfully
        results: Return values of the tasks finished successfully
        failed: (label, error text) of every task that finished with an error
        unfinished: Labels of the tasks that did not finish before the idle timeout
    """
    total: int
    succeeded: int = 0
    results: list[Any] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)


def short_error(error: object, limit: int = 300) -> str:
    """
    Collapse an error text into one line of at most `limit` characters
    Сворачивает текст ошибки в одну строку не длиннее `limit` символов

    Args:
        error: Error or any object with the error text
        limit: Maximum length of the result
    Returns:
        str: One-line text, cut with '...' if it is longer than `limit`
    """
    text = ' '.join(str(error).split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


# pylint: disable=too-many-arguments,too-many-locals
def wait_for_tasks(
        items: Sequence[tuple[str, AsyncResult]],
        idle_timeout: float,
        poll_interval: float,
        *,
        what: str = 'tasks',
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
) -> WaitResult:
    """
    Wait until every task finishes by polling task states. The states PENDING (queued), STARTED and RETRY count as
    not finished, so queued tasks and retries are waited for. Waiting stops early only when no task has finished for
    `idle_timeout` seconds (a stuck worker or a lost task).
    Ждёт завершения всех задач опросом их состояний. Состояния PENDING (в очереди), STARTED и RETRY считаются
    незавершёнными, поэтому очередь и повторы дожидаются. Ожидание прерывается, только если ни одна задача не
    завершилась за `idle_timeout` секунд (зависший воркер или потерянная задача).

    Args:
        items: (label, result) pairs; the label (URL or task name) is used in logs and in the outcome
        idle_timeout: Seconds without any finished task after which waiting stops
        poll_interval: Seconds between two checks
        what: Name of the tasks for log messages
        sleep: Pause function (replaced in tests)
        clock: Monotonic clock (replaced in tests)
    Returns:
        WaitResult: Counts of successful, failed and unfinished tasks
    """
    outcome = WaitResult(total=len(items))
    pending = list(items)
    last_progress = clock()
    logged_done = 0

    while pending:
        still_pending = []
        for label, result in pending:
            state = result.state
            if state not in states.READY_STATES:
                still_pending.append((label, result))
            elif state == states.SUCCESS:
                outcome.succeeded += 1
                outcome.results.append(result.result)
            else:
                outcome.failed.append((label, short_error(result.result)))
        finished_now = len(pending) - len(still_pending)
        pending = still_pending

        done = outcome.total - len(pending)
        if finished_now:
            last_progress = clock()
        if done != logged_done:
            logged_done = done
            logger.info('Progress: %s/%s %s finished (%s successful, %s failed)',
                        done, outcome.total, what, outcome.succeeded, len(outcome.failed))
        if not pending:
            break
        if clock() - last_progress >= idle_timeout:
            outcome.unfinished = [label for label, _ in pending]
            logger.warning('Stopped waiting for %s: no task finished for %s s, %s of %s not finished',
                           what, idle_timeout, len(pending), outcome.total)
            break
        sleep(poll_interval)

    return outcome


def log_wait_result(stage: str, failure_label: str, outcome: WaitResult, show_unfinished: int = 10) -> None:
    """
    Log the outcome of a waiting stage: one INFO summary line and a WARNING for every failed and unfinished task
    Логирует итог этапа ожидания: одна строка INFO и WARNING на каждую упавшую и недождавшуюся задачу

    Args:
        stage: Name of the stage for the summary line
        failure_label: Prefix of the WARNING for a failed task
        outcome: Result of `wait_for_tasks`
        show_unfinished: How many unfinished tasks to list one by one (the rest is counted only)
    """
    for label, error in outcome.failed:
        logger.warning('%s: %s: %s', failure_label, label, error)
    for label in outcome.unfinished[:show_unfinished]:
        logger.warning('Not finished in time: %s', label)
    if len(outcome.unfinished) > show_unfinished:
        logger.warning('...and %s more not finished', len(outcome.unfinished) - show_unfinished)
    logger.info('%s complete: %s successful, %s failed, %s not finished (of %s)',
                stage, outcome.succeeded, len(outcome.failed), len(outcome.unfinished), outcome.total)


@dataclass
class SaveResult:
    """
    Outcome of the final flush of the cache to the database
    Итог финального сохранения кэша в БД

    Attributes:
        ok: True if collecting and every database write batch finished successfully.
        skipped: Books that were not saved, with the reasons (bad cache entries, books the database rejected).
    """
    ok: bool
    skipped: list[SkippedBook] = field(default_factory=list)


def summarize_skipped(skipped: list[SkippedBook]) -> str:
    """
    Count the skipped books by the kind of the reason, e.g. '2 invalid JSON in the cache, 1 rejected by a database
    constraint'
    Считает пропущенные книги по виду причины, например '2 invalid JSON in the cache, 1 rejected by a database
    constraint'

    Args:
        skipped: Skipped books
    Returns:
        str: Counts of the books by the kind of the reason
    """
    counts: dict[str, int] = {}
    for item in skipped:
        counts[item['kind']] = counts.get(item['kind'], 0) + 1
    return ', '.join(f'{count} {SKIPPED_KIND_LABELS.get(kind, kind)}' for kind, count in counts.items())


def log_skipped_books(skipped: list[SkippedBook]) -> None:
    """
    Log the books that were not saved: one summary line by reason and a WARNING for every book with its URL and
    reason (no limit: the URL of every lost book is what is needed to scrape it again)
    Логирует несохранённые книги: одна сводка по причинам и WARNING на каждую книгу с URL и причиной (без лимита:
    URL каждой потерянной книги нужен, чтобы скрейпнуть её заново)

    Args:
        skipped: Skipped books collected from all the write batches
    """
    if not skipped:
        return
    logger.warning('%s book(s) skipped while saving: %s', len(skipped), summarize_skipped(skipped))
    for item in skipped:
        logger.warning('Book not saved (%s): %s: %s', item['kind'],
                       item['url'] or f"cache entry of task {item['task_id']}", item['reason'])


def flush_cache_to_db() -> SaveResult:
    """
    Save the books left in the Redis cache to the database and wait for the write tasks to finish
    Сохраняет книги из кэша Redis в БД и дожидается завершения задач записи

    Returns:
        SaveResult: Whether collecting and every write batch succeeded, and the books that were skipped
    """
    idle_timeout = scraper_settings.task_wait_timeout
    poll_interval = scraper_settings.task_poll_interval

    flush_task = collect_and_save.delay()
    flush = wait_for_tasks([('collect_and_save', flush_task)], idle_timeout, poll_interval, what='collect task')
    if flush.failed or flush.unfinished:
        log_wait_result('Collecting books', 'Collecting books failed', flush)
        return SaveResult(ok=False)

    batch_ids = cast(list[str], flush_task.result)
    batches: list[tuple[str, AsyncResult]] = [
        (f'batch {task_id}', AsyncResult(task_id, app=app)) for task_id in batch_ids]
    writes = wait_for_tasks(batches, idle_timeout, poll_interval, what='database write batches')
    log_wait_result('Database write', 'Database write failed', writes)
    skipped = [item for result in writes.results if isinstance(result, dict) for item in result.get('skipped', [])]
    log_skipped_books(skipped)
    return SaveResult(ok=not writes.failed and not writes.unfinished, skipped=skipped)


def evaluate_run(listings: list[ListingResult], parsing: WaitResult, saved: SaveResult) -> tuple[int, list[str]]:
    """
    Decide the exit code of the run from its results: fatal problems give EXIT_FAILED, skipped books or listings
    give EXIT_PARTIAL, otherwise EXIT_OK
    Определяет код возврата по результатам запуска: фатальные проблемы - EXIT_FAILED, пропущенные книги или
    листинги - EXIT_PARTIAL, иначе EXIT_OK

    Args:
        listings: Crawl results
        parsing: Result of waiting for the parsing tasks
        saved: Result of `flush_cache_to_db`
    Returns:
        tuple[int, list[str]]: Exit code and the reasons why it is not EXIT_OK
    """
    fatal: list[str] = []
    partial: list[str] = []
    if not saved.ok:
        fatal.append('database write failed or did not finish')
    if saved.skipped:
        partial.append(f'{len(saved.skipped)} book(s) skipped while saving ({summarize_skipped(saved.skipped)})')
    not_parsed = len(parsing.failed) + len(parsing.unfinished)
    details = f'{len(parsing.failed)} failed, {len(parsing.unfinished)} not finished'
    if parsing.total and not parsing.succeeded:
        fatal.append(f'no book was parsed ({details})')
    elif not_parsed:
        partial.append(f'{not_parsed} of {parsing.total} book(s) not parsed ({details})')
    incomplete = sum(1 for listing in listings if not listing.complete)
    if incomplete:
        partial.append(f'{incomplete} of {len(listings)} listing(s) read incompletely')
    if fatal:
        return EXIT_FAILED, fatal + partial
    if partial:
        return EXIT_PARTIAL, partial
    return EXIT_OK, []


def log_run_result(code: int, reasons: list[str], parsing: WaitResult) -> None:
    """
    Log the final line of the run: OK / PARTIAL / FAILED with the reasons
    Логирует итоговую строку запуска: OK / PARTIAL / FAILED с причинами

    Args:
        code: Exit code from `evaluate_run`
        reasons: Reasons from `evaluate_run`
        parsing: Result of waiting for the parsing tasks
    """
    if code == EXIT_OK:
        logger.info('Run result: OK (exit code %s), %s book(s) parsed and saved', code, parsing.succeeded)
    elif code == EXIT_PARTIAL:
        logger.warning('Run result: PARTIAL (exit code %s): %s', code, '; '.join(reasons))
    else:
        logger.error('Run result: FAILED (exit code %s): %s', code, '; '.join(reasons))


def check_wait_settings() -> None:
    """
    Warn when TASK_WAIT_TIMEOUT is shorter than the longest possible time of one parse_book task
    Предупреждает, если TASK_WAIT_TIMEOUT короче самого долгого возможного времени одной задачи parse_book
    """
    worst_case = scraper_settings.task_worst_case
    if scraper_settings.task_wait_timeout < worst_case:
        logger.warning(
            'TASK_WAIT_TIMEOUT (%g s) is shorter than the longest possible task time %g s = (MAX_RETRIES %s + 1) x '
            'TASK_TIMEOUT %g s + %s x %g s retry pause: a hung task may be reported as not finished',
            scraper_settings.task_wait_timeout, worst_case, scraper_settings.max_retries,
            scraper_settings.task_timeout, scraper_settings.max_retries, TASK_RETRY_DELAY)


def main() -> int:
    """
    Main execution flow of the scraper
    Основной ход работы скрейпера

    Returns:
        int: Exit code: EXIT_OK (0), EXIT_FAILED (1) or EXIT_PARTIAL (2), see `evaluate_run`
    """
    args = parse_args()
    configure_logging(args.loglevel, args.logfile)
    check_wait_settings()

    # Extract all book URLs (uses async internally) / Собираем URL всех книг (внутри используется async)
    logger.info('Extracting book URLs...')

    try:
        listings = book_urls_parser()
    except (asyncio.TimeoutError, asyncio.CancelledError) as err:
        logger.error('Failed to extract URLs: %s', err)
        return EXIT_FAILED
    except Exception as err:  # pylint: disable=broad-exception-caught
        logger.exception('Failed to extract URLs: %s', err)
        return EXIT_FAILED

    book_urls, duplicates = unique_urls(listings)
    log_listings_summary(listings, len(book_urls), duplicates)

    if not book_urls:
        logger.error('No book URLs collected, nothing to parse. Exiting.')
        return EXIT_FAILED

    # Send parsing tasks to Celery workers / Отправляем задачи разбора воркерам Celery
    logger.info('Sending %s parsing tasks to Celery workers...', len(book_urls))
    parse_tasks: list[tuple[str, AsyncResult]] = []
    for i, url in enumerate(book_urls, 1):
        parse_tasks.append((url, parse_book.delay(url)))
        if i % 10 == 0:
            logger.info('Submitted %s/%s tasks', i, len(book_urls))

    logger.info('All %s parsing tasks submitted to queue', len(parse_tasks))

    # Wait for all parsing tasks, including queued ones and retries / Ждём все задачи разбора, включая очередь и повторы
    logger.info('Waiting for all %s parsing tasks to complete...', len(parse_tasks))
    parsing = wait_for_tasks(parse_tasks, scraper_settings.task_wait_timeout, scraper_settings.task_poll_interval,
                             what='parsing tasks')
    log_wait_result('Parsing', 'Book not parsed', parsing)

    # Final flush: save the books left in the cache and wait for the database write
    # Финальный сброс: сохраняем книги из кэша и ждём записи в БД
    logger.info('Flushing remaining books to database...')
    saved = flush_cache_to_db()

    code, reasons = evaluate_run(listings, parsing, saved)
    log_run_result(code, reasons, parsing)

    # Flower is published on a different host port in the Docker mode (see "Run Modes and Ports" in docs/run-modes.md)
    # В Docker-режиме Flower опубликован на другом порту хоста (см. «Run Modes and Ports» в docs/run-modes.md)
    in_docker = Path('/.dockerenv').exists()
    logger.info('Monitoring tasks via Flower: http://localhost:%s',
                docker_settings.flower_port if in_docker else flower_settings.port)

    if in_docker:
        print('\n' + '=' * 70)
        if code == EXIT_OK:
            print('SCRAPING DEMONSTRATION COMPLETE')
        else:
            print(f'SCRAPING FINISHED WITH PROBLEMS (exit code {code}), see the log above')
        print('=' * 70)
        print('\nTo stop all services, run from your host:')
        print('  docker compose stop')
    logger.info('Scraper finished.')
    return code


if __name__ == '__main__':
    sys.exit(main())
