"""
Unit tests of `tasks.bulk_save_to_db`: reading of the cache, the upsert into PostgreSQL and the handling of bad books.
The cache and the database are replaced by the stand-ins of `tests/unit/conftest.py`; the real database is covered
by the integration tests.
Unit-тесты `tasks.bulk_save_to_db`: чтение кэша, upsert в PostgreSQL и обработка плохих книг. Кэш и БД заменены
заглушками из `tests/unit/conftest.py`; настоящая БД покрыта интеграционными тестами.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from psycopg2 import errors as pg_errors  # pylint: disable=import-error

from book_scraper import db, tasks

EXECUTE_VALUES = 'execute_values'
CONNECT = 'connect'

URL_INDEX = tasks.BOOK_COLUMNS.index('url')


def written_rows(rows):
    """ What the database returns for written rows (RETURNING id, url): every given row. """
    return [(index, row[URL_INDEX]) for index, row in enumerate(rows, start=1)]


def test_bulk_save_to_db_writes_valid_books_as_one_batch(monkeypatch, new_cache, new_connection, make_book):
    """ Test that `bulk_save_to_db` processes valid book items, commits transaction, and cleans cache. """
    fake_cache = new_cache(values={
        'book:1': make_book(title='First', url='https://example.test/1'),
        'book:2': make_book(title='Second', url='https://example.test/2'),
    })
    fake_connection = new_connection()
    executed = {}

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        executed['cursor'] = cursor
        executed['sql'] = sql
        executed['rows'] = rows
        executed['fetch'] = fetch
        _ = page_size
        return written_rows(rows)

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: fake_connection)

    result = tasks.bulk_save_to_db.run(['1', '2'])

    assert result == {'books': 2, 'skipped': []}
    assert executed['fetch'] is True
    assert len(executed['rows']) == 2
    assert all(len(row) == len(tasks.BOOK_COLUMNS) for row in executed['rows'])
    assert executed['rows'][0][0] == 'First'
    assert executed['rows'][1][0] == 'Second'
    assert executed['rows'][0][2] == Decimal('10.00')  # price is passed as a number, not a string
    assert executed['rows'][0][3] == 'GBP'
    assert 'DO UPDATE' in executed['sql']
    assert 'EXCLUDED.scraped_at > books.scraped_at' in executed['sql']
    assert fake_connection.committed is True
    assert fake_connection.rolled_back is False
    assert fake_connection.closed is True
    assert fake_cache.deleted == ('book:1', 'book:2')


def test_bulk_save_to_db_tells_new_updated_and_up_to_date_books_in_the_log(
        monkeypatch, caplog, new_cache, new_connection, make_book):
    """ Test the log counts: a book the database did not know is new, a known one that was written is updated,
    a known one that was not returned (the stored scrape is not older) is already up to date. """
    fake_cache = new_cache(values={
        'book:1': make_book(title='New', url='https://example.test/new'),
        'book:2': make_book(title='Changed', url='https://example.test/changed'),
        'book:3': make_book(title='Same', url='https://example.test/same'),
    })
    connection = new_connection(known_urls=['https://example.test/changed', 'https://example.test/same'])

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        _ = (cursor, sql, rows, page_size, fetch)
        # the database returns the inserted and the updated rows; 'same' hit the WHERE condition and is not returned
        return [(7, 'https://example.test/new'), (3, 'https://example.test/changed')]

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: connection)

    with caplog.at_level('INFO'):
        tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert 'Saved 1 new and 1 updated books to database (1 already up to date, 0 duplicates, 0 skipped)' in caplog.text
    sql, params = connection.fake_cursor.executed[0]
    assert 'SELECT url FROM books' in sql
    assert params == (['https://example.test/changed', 'https://example.test/new', 'https://example.test/same'],)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_bulk_save_to_db_writes_the_newest_of_duplicate_urls(
        monkeypatch, caplog, new_cache, new_connection, make_book, now):
    """ Test that of several cache entries with one url only the newest scrape is written (two rows with the same
    url would fail the whole INSERT ... ON CONFLICT DO UPDATE) and all the entries are removed from the cache. """
    url = 'https://example.test/dup'
    fake_cache = new_cache(values={
        'book:1': make_book(title='Old', url=url, scraped_at=now),
        'book:2': make_book(title='Newest', url=url, scraped_at=now + timedelta(minutes=5)),
        'book:3': make_book(title='Middle', url=url, scraped_at=now + timedelta(minutes=1)),
    })
    executed = {}

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        executed['rows'] = rows
        _ = (cursor, sql, page_size, fetch)
        return written_rows(rows)

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: new_connection())

    with caplog.at_level('INFO'):
        result = tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert result['books'] == 1
    assert [row[0] for row in executed['rows']] == ['Newest']
    assert sorted(fake_cache.deleted) == ['book:1', 'book:2', 'book:3']
    assert '2 duplicates' in caplog.text


def test_bulk_save_to_db_sorts_rows_by_url(monkeypatch, new_cache, new_connection, make_book):
    """ Test that the rows are sent in the order of the url, so that parallel batches lock shared rows in one order. """
    fake_cache = new_cache(values={
        'book:1': make_book(title='B', url='https://example.test/b'),
        'book:2': make_book(title='C', url='https://example.test/c'),
        'book:3': make_book(title='A', url='https://example.test/a'),
    })
    executed = {}

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        executed['rows'] = rows
        _ = (cursor, sql, page_size, fetch)
        return written_rows(rows)

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: new_connection())

    tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert [row[0] for row in executed['rows']] == ['A', 'B', 'C']


def test_newest_book_per_url_keeps_one_book_per_url_sorted_by_url(make_book_model, now):
    """ Test the pure helper: the newest scrape of every url, books sorted by url. """
    books = [
        make_book_model('b-old', 'https://example.test/b', now),
        make_book_model('a', 'https://example.test/a', now),
        make_book_model('b-new', 'https://example.test/b', now + timedelta(seconds=1)),
    ]

    result = tasks.newest_book_per_url(books)

    assert [book.title for book in result] == ['a', 'b-new']


def test_bulk_save_to_db_skips_invalid_json(monkeypatch, new_cache, new_connection, make_book):
    """ Test that `bulk_save_to_db` skips malformed JSON records without failing the batch. """
    fake_cache = new_cache(values={
        'book:1': '{not-json',
        'book:2': make_book(title='Valid', url='https://example.test/valid'), })
    fake_connection = new_connection()
    executed = {}

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        executed['rows'] = rows
        _ = (cursor, sql, page_size, fetch)
        return written_rows(rows)

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: fake_connection)

    result = tasks.bulk_save_to_db.run(['1', '2'])

    assert result['books'] == 1
    assert len(executed['rows']) == 1
    assert executed['rows'][0][0] == 'Valid'
    # the broken entry is reported (its url is unknown, the task id is given) and removed from the cache
    assert [(item['task_id'], item['url'], item['kind']) for item in result['skipped']] == [('1', None, 'invalid_json')]
    assert fake_cache.deleted == ('book:2', 'book:1')


def test_bulk_save_to_db_skips_book_in_old_cache_format(monkeypatch, caplog, new_cache, new_connection, make_book):
    """ Test that a cache entry without the new Book fields is reported, removed and not sent to the database. """
    fake_cache = new_cache(values={
        'book:1': '{"title": "Old format", "url": "https://example.test/old"}',
        'book:2': make_book(title='Valid', url='https://example.test/valid'),
    })
    executed = {}

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        executed['rows'] = rows
        _ = (cursor, sql, page_size, fetch)
        return written_rows(rows)

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: new_connection())

    with caplog.at_level('INFO'):
        result = tasks.bulk_save_to_db.run(['1', '2'])

    assert result['books'] == 1
    assert [row[0] for row in executed['rows']] == ['Valid']
    assert fake_cache.deleted == ('book:2', 'book:1')
    [skipped] = result['skipped']
    assert skipped['kind'] == 'invalid_book'
    assert skipped['url'] == 'https://example.test/old'
    assert skipped['reason'].startswith('missing fields: ') and 'upc' in skipped['reason']
    assert 'Book skipped (invalid_book): https://example.test/old' in caplog.text
    assert 'Saved 1 new and 0 updated books to database (0 already up to date, 0 duplicates, 1 skipped)' in caplog.text


def test_bulk_save_to_db_rolls_back_and_keeps_cache_on_database_error(
        monkeypatch, new_cache, new_connection, make_book):
    """ Test that `bulk_save_to_db` rolls back, keeps the cache and raises the error upon database error. """
    fake_cache = new_cache(values={
        'book:1': make_book(),
    })
    fake_connection = new_connection()

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        _ = (cursor, sql, rows, page_size, fetch)
        raise tasks.psycopg2.DatabaseError('boom')

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: fake_connection)

    with pytest.raises(tasks.psycopg2.DatabaseError):
        tasks.bulk_save_to_db.run(['1'])

    assert fake_connection.committed is False
    assert fake_connection.rolled_back is True
    assert fake_connection.closed is True
    assert not fake_cache.deleted


def make_row_error_execute_values(bad_urls, error_class, calls):
    """
    Build a fake `execute_values` that fails with `error_class` when a statement contains a bad url, as the database
    does (one bad row fails the whole INSERT, and the single-row INSERT of that row).
    """
    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        calls.append(len(rows))
        _ = (cursor, sql, page_size, fetch)
        if any(row[URL_INDEX] in bad_urls for row in rows):
            raise error_class('violates something')
        return written_rows(rows)

    return fake_execute_values


def test_bulk_save_to_db_saves_the_good_books_when_the_database_rejects_one(
        monkeypatch, caplog, new_cache, new_connection, make_book):
    """ Test that a CHECK violation of one book fails the batch INSERT, the books are then written one by one in
    SAVEPOINTs and only the bad one is skipped (reported with its url and reason) and removed from the cache. """
    fake_cache = new_cache(values={
        'book:1': make_book(title='Good 1', url='https://example.test/1'),
        'book:2': make_book(title='Bad', url='https://example.test/2'),
        'book:3': make_book(title='Good 3', url='https://example.test/3'),
    })
    connections = []

    def fake_connect(**_kwargs):
        connections.append(new_connection())
        return connections[-1]

    calls = []
    check_violation = pg_errors.CheckViolation
    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES,
                        make_row_error_execute_values({'https://example.test/2'}, check_violation, calls))
    monkeypatch.setattr(db.psycopg2, CONNECT, fake_connect)

    with caplog.at_level('INFO'):
        result = tasks.bulk_save_to_db.run(['1', '2', '3'])

    assert calls == [3, 1, 1, 1]  # the whole batch once, then every book alone
    assert result['books'] == 2
    [skipped] = result['skipped']
    assert (skipped['url'], skipped['kind']) == ('https://example.test/2', 'database_constraint')
    assert skipped['reason'].startswith('CheckViolation')
    assert sorted(fake_cache.deleted) == ['book:1', 'book:2', 'book:3']
    # the failed batch transaction was rolled back, the retry was committed
    first, second = connections[0], connections[1]
    assert first.rolled_back is True and first.closed is True
    assert second.committed is True and second.closed is True
    statements = [sql for sql, _ in second.fake_cursor.executed]
    assert statements.count('SAVEPOINT book_row') == 3
    assert statements.count('ROLLBACK TO SAVEPOINT book_row') == 1
    assert statements.count('RELEASE SAVEPOINT book_row') == 2
    assert 'writing the books one by one' in caplog.text
    assert 'Book skipped (database_constraint): https://example.test/2' in caplog.text
    assert 'Saved 2 new and 0 updated books to database (0 already up to date, 0 duplicates, 1 skipped)' in caplog.text


def test_bulk_save_to_db_reports_a_value_that_does_not_fit_the_column_as_database_data(
        monkeypatch, new_cache, new_connection, make_book):
    """ Test that a DataError (e.g. numeric overflow) is a row-level error too and has its own kind. """
    fake_cache = new_cache(values={
        'book:1': make_book(title='Good', url='https://example.test/1'),
        'book:2': make_book(title='Huge price', url='https://example.test/2'),
    })
    overflow = pg_errors.NumericValueOutOfRange
    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, make_row_error_execute_values({'https://example.test/2'}, overflow, []))
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: new_connection())

    result = tasks.bulk_save_to_db.run(['1', '2'])

    assert result['books'] == 1
    assert [(item['url'], item['kind']) for item in result['skipped']] == [('https://example.test/2', 'database_data')]


def test_bulk_save_to_db_keeps_the_batch_in_the_cache_when_the_database_rejects_every_book(
        monkeypatch, new_cache, new_connection, make_book):
    """ Test the safety valve: if every book is rejected the cause is probably the code or the schema, not the books,
    so nothing is deleted and the task fails as for any database error. """
    fake_cache = new_cache(values={
        'book:1': make_book(url='https://example.test/1'),
        'book:2': make_book(url='https://example.test/2'),
    })
    connections = []

    def fake_connect(**_kwargs):
        connections.append(new_connection())
        return connections[-1]

    not_null = pg_errors.NotNullViolation
    urls = {'https://example.test/1', 'https://example.test/2'}
    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, make_row_error_execute_values(urls, not_null, []))
    monkeypatch.setattr(db.psycopg2, CONNECT, fake_connect)

    with pytest.raises(tasks.psycopg2.IntegrityError):
        tasks.bulk_save_to_db.run(['1', '2'])

    assert not fake_cache.deleted
    assert all(connection.rolled_back and not connection.committed and connection.closed for connection in connections)


def test_bulk_save_to_db_does_not_retry_one_by_one_on_an_error_that_is_not_about_a_row(
        monkeypatch, new_cache, new_connection, make_book):
    """ Test that e.g. a missing table (ProgrammingError) fails the batch at once instead of "rejecting" every book. """
    fake_cache = new_cache(values={'book:1': make_book(), 'book:2': make_book(url='https://example.test/2')})
    calls = []

    def fake_execute_values(cursor, sql, rows, page_size=100, fetch=False):
        calls.append(len(rows))
        _ = (cursor, sql, page_size, fetch)
        raise pg_errors.UndefinedTable('relation "books" does not exist')

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(tasks, EXECUTE_VALUES, fake_execute_values)
    monkeypatch.setattr(db.psycopg2, CONNECT, lambda **kwargs: new_connection())

    with pytest.raises(tasks.psycopg2.ProgrammingError):
        tasks.bulk_save_to_db.run(['1', '2'])

    assert calls == [2]
    assert not fake_cache.deleted


def test_bulk_save_to_db_with_only_bad_cache_entries_cleans_them_without_touching_the_database(monkeypatch, new_cache):
    """ Test that a batch of bad cache entries only is reported and removed, and no connection is opened. """
    fake_cache = new_cache(values={'book:1': '{not-json', 'book:2': '[]'})

    def no_connect(**_kwargs):
        raise AssertionError('the database must not be used')

    monkeypatch.setattr(tasks, 'cache', fake_cache)
    monkeypatch.setattr(db.psycopg2, CONNECT, no_connect)

    result = tasks.bulk_save_to_db.run(['1', '2'])

    assert result['books'] == 0
    assert [item['kind'] for item in result['skipped']] == ['invalid_json', 'invalid_book']
    assert sorted(fake_cache.deleted) == ['book:1', 'book:2']
