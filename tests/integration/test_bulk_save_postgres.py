"""
Integration tests of `tasks.bulk_save_to_db` on a real PostgreSQL and a real Redis (containers): what the upsert really
does, which books the database rejects and what happens to the cache.
Интеграционные тесты `tasks.bulk_save_to_db` на настоящих PostgreSQL и Redis (контейнеры): что на самом деле делает
upsert, какие книги отвергает база и что происходит с кэшем.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg2  # pylint: disable=import-error
import pytest
import redis  # pylint: disable=import-error

from book_scraper import tasks

# NUMERIC(10, 2) holds at most 8 digits before the point / NUMERIC(10, 2) держит не больше 8 цифр до запятой
TOO_BIG_PRICE = Decimal('99999999999.99')


def put(redis_cache: redis.Redis, make_book: Callable[..., str], entries: dict[str, dict[str, Any]]) -> list[str]:
    """
    Put `entries` ({task id: book arguments}) into the cache and return the task ids
    Кладёт `entries` ({id задачи: аргументы книги}) в кэш и возвращает id задач
    """
    for task_id, arguments in entries.items():
        redis_cache.set(f'book:{task_id}', make_book(**arguments))
    return list(entries)


def titles(database: Any) -> dict[str, str]:
    """
    {url: title} of the books in the database
    {url: заголовок} книг в базе данных
    """
    return dict(database.rows('SELECT url, title FROM books'))


def test_new_books_are_stored_with_typed_columns_and_removed_from_the_cache(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str], now: datetime) -> None:
    """
    Test the happy path on the real schema: the values come back with their types and the cache is cleaned
    Проверяет основной сценарий на настоящей схеме: значения возвращаются со своими типами, кэш очищен
    """
    ids = put(redis_cache, make_book, {'1': {'title': 'First', 'url': 'https://example.test/1', 'scraped_at': now},
                                       '2': {'title': 'Second', 'url': 'https://example.test/2', 'scraped_at': now}})

    result = tasks.bulk_save_to_db.run(ids)

    assert result == {'books': 2, 'skipped': []}
    rows = database.rows('SELECT title, price, currency, rating, available, extra_info, scraped_at, image_url '
                         'FROM books ORDER BY url')
    assert [row[0] for row in rows] == ['First', 'Second']
    _, price, currency, rating, available, extra_info, scraped_at, image_url = rows[0]
    assert (price, currency, rating, available, extra_info) == (Decimal('10.00'), 'GBP', 3, 5, {})
    assert scraped_at == now and image_url == 'https://example.test/image.jpg'
    assert redis_cache.keys('book:*') == []


def test_a_newer_scrape_updates_a_known_book_and_an_older_or_equal_one_does_not(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str], now: datetime,
        caplog: pytest.LogCaptureFixture) -> None:
    """
    Test the guard `EXCLUDED.scraped_at > books.scraped_at` on the real database: the newest scrape of a url
    wins, whatever the order of the writes
    Проверяет защиту `EXCLUDED.scraped_at > books.scraped_at` на настоящей базе: побеждает самый новый скрейп url,
    в каком бы порядке ни шли записи
    """
    url = 'https://example.test/same'

    def write(title: str, scraped_at: datetime) -> str:
        """
        Save one scrape of the url and return the log text of the write
        Сохраняет один скрейп url и возвращает текст лога записи
        """
        ids = put(redis_cache, make_book, {'1': {'title': title, 'url': url, 'scraped_at': scraped_at}})
        with caplog.at_level('INFO'):
            caplog.clear()
            tasks.bulk_save_to_db.run(ids)
        return caplog.text

    assert 'Saved 1 new and 0 updated' in write('v1', now)
    assert 'Saved 0 new and 1 updated' in write('v2', now + timedelta(minutes=1))
    assert titles(database) == {url: 'v2'}
    assert '1 already up to date' in write('older', now - timedelta(minutes=1))
    assert '1 already up to date' in write('equal', now + timedelta(minutes=1))
    assert titles(database) == {url: 'v2'}
    assert database.rows('SELECT count(*) FROM books') == [(1,)]


def test_of_duplicate_urls_in_one_batch_only_the_newest_is_written(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str], now: datetime) -> None:
    """
    Test that two scrapes of one url in a batch do not fail the INSERT ... ON CONFLICT and the newest wins
    Проверяет, что два скрейпа одного url в пачке не ломают INSERT ... ON CONFLICT и побеждает самый новый
    """
    url = 'https://example.test/dup'
    ids = put(redis_cache, make_book, {
        '1': {'title': 'old', 'url': url, 'scraped_at': now},
        '2': {'title': 'newest', 'url': url, 'scraped_at': now + timedelta(minutes=5)},
        '3': {'title': 'middle', 'url': url, 'scraped_at': now + timedelta(minutes=1)}})

    result = tasks.bulk_save_to_db.run(ids)

    assert result['books'] == 1 and not result['skipped']
    assert titles(database) == {url: 'newest'}
    assert redis_cache.keys('book:*') == []


def test_a_value_that_does_not_fit_the_column_skips_only_that_book(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str]) -> None:
    """
    Test a real NumericValueOutOfRange: the batch is rewritten one by one, the good books are saved and the bad
    one is reported with its url (kind database_data). Everything leaves the cache.
    Проверяет настоящий NumericValueOutOfRange: пачка переписывается по одной, хорошие книги сохранены, плохая
    названа по url (вид database_data). Всё уходит из кэша.
    """
    good1, good2, bad = 'https://example.test/g1', 'https://example.test/g2', 'https://example.test/bad'
    redis_cache.set('book:1', make_book(url=good1))
    redis_cache.set('book:2', make_book(url=bad).replace('"price":"10.00"', f'"price":"{TOO_BIG_PRICE}"'))
    redis_cache.set('book:3', make_book(url=good2))

    result = tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert result['books'] == 2
    [skipped] = result['skipped']
    assert (skipped['url'], skipped['kind']) == (bad, 'database_data')
    assert sorted(titles(database)) == [good1, good2]
    assert redis_cache.keys('book:*') == []


def test_a_book_that_breaks_a_constraint_is_skipped_and_the_others_are_saved(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str]) -> None:
    """
    Test a real IntegrityError (a temporary CHECK added for the test): kind database_constraint
    Проверяет настоящий IntegrityError (временный CHECK, добавленный для теста): вид database_constraint
    """
    database.execute("ALTER TABLE books ADD CONSTRAINT ck_test_title CHECK (title <> 'forbidden')")
    try:
        ids = put(redis_cache, make_book, {'1': {'title': 'fine', 'url': 'https://example.test/1'},
                                           '2': {'title': 'forbidden', 'url': 'https://example.test/2'}})

        result = tasks.bulk_save_to_db.run(ids)
    finally:
        database.execute('ALTER TABLE books DROP CONSTRAINT ck_test_title')

    [skipped] = result['skipped']
    assert (skipped['url'], skipped['kind']) == ('https://example.test/2', 'database_constraint')
    assert 'ck_test_title' in skipped['reason']
    assert titles(database) == {'https://example.test/1': 'fine'}


def test_when_the_database_rejects_every_book_the_task_fails_and_the_cache_stays(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str]) -> None:
    """
    Test the safety valve with the real database: all books rejected means a code / schema problem, so nothing is
    deleted from the cache and the task fails.
    Проверяет предохранитель на настоящей базе: отвергнуты все книги - значит, проблема в коде или схеме, поэтому
    из кэша ничего не удаляется, а задача падает.
    """
    ids: list[str] = []
    for number in (1, 2):
        redis_cache.set(f'book:{number}', make_book(url=f'https://example.test/{number}')
                        .replace('"price":"10.00"', f'"price":"{TOO_BIG_PRICE}"'))
        ids.append(str(number))

    with pytest.raises(psycopg2.DataError):
        tasks.bulk_save_to_db.run(ids)

    assert sorted(redis_cache.keys('book:*')) == ['book:1', 'book:2']
    assert database.rows('SELECT count(*) FROM books') == [(0,)]


def test_an_error_that_is_not_about_a_book_fails_the_task_and_keeps_the_cache(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str]) -> None:
    """
    Test a real ProgrammingError (the table is missing): no retry one by one, nothing is lost from the cache
    Проверяет настоящий ProgrammingError (таблицы нет): повтора по одной нет, из кэша ничего не теряется
    """
    ids = put(redis_cache, make_book, {'1': {'url': 'https://example.test/1'}})
    database.execute('ALTER TABLE books RENAME TO books_moved')
    try:
        with pytest.raises(psycopg2.ProgrammingError):
            tasks.bulk_save_to_db.run(ids)
    finally:
        database.execute('ALTER TABLE books_moved RENAME TO books')

    assert redis_cache.keys('book:*') == ['book:1']


def test_bad_cache_entries_are_skipped_and_removed_while_the_good_ones_are_saved(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str]) -> None:
    """
    Test a cache with a broken JSON, a book of the old format and a good book
    Проверяет кэш с битым JSON, книгой старого формата и хорошей книгой
    """
    redis_cache.set('book:1', '{not json')
    redis_cache.set('book:2', '{"title": "old format", "url": "https://example.test/old"}')
    redis_cache.set('book:3', make_book(url='https://example.test/good'))

    result = tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert result['books'] == 1
    assert sorted(item['kind'] for item in result['skipped']) == ['invalid_book', 'invalid_json']
    assert titles(database) == {'https://example.test/good': 'Book'}
    assert redis_cache.keys('book:*') == []


def test_an_existing_row_is_updated_in_place_keeping_its_id(
        database: Any, redis_cache: redis.Redis, make_book: Callable[..., str],
        insert_book: Callable[..., None]) -> None:
    """
    Test that the upsert updates the row (same id) and does not insert a second one
    Проверяет, что upsert обновляет строку (тот же id), а не вставляет вторую
    """
    insert_book(url='https://example.test/known', title='Old title', scraped_at='2026-01-01')
    old_id = database.rows('SELECT id FROM books')[0][0]
    ids = put(redis_cache, make_book, {'1': {'title': 'New title', 'url': 'https://example.test/known'}})

    tasks.bulk_save_to_db.run(ids)

    assert database.rows('SELECT id, title FROM books') == [(old_id, 'New title')]
