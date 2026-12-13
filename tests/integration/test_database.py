"""
Integration tests of `db.db_connection` on a real PostgreSQL (container): commit, rollback and closing of the
connection, and the types the `books` table returns.
"""

import pytest
import psycopg2  # pylint: disable=import-error
from psycopg2 import errors as pg_errors  # pylint: disable=import-error

from book_scraper.db import db_connection

INSERT = ("INSERT INTO books (title, category, price, currency, rating, available, description, upc, product_type, "
          "price_excl_tax, price_incl_tax, tax, reviews_count, url, scraped_at) "
          "VALUES ('T', 'C', 1, 'GBP', 3, 1, '', 'u', 'Books', 1, 1, 0, 0, %s, now())")


def test_db_connection_commits_when_the_block_succeeds(database):
    """ Test that the work of the block is visible to another connection after the block. """
    with db_connection() as connection, connection.cursor() as cursor:
        cursor.execute(INSERT, ('https://example.test/committed',))

    assert database.rows('SELECT url FROM books') == [('https://example.test/committed',)]


def test_db_connection_rolls_back_when_the_block_fails(database):
    """ Test that nothing is saved if the block raises, and the error reaches the caller. """
    with pytest.raises(RuntimeError, match='boom'):
        with db_connection() as connection, connection.cursor() as cursor:
            cursor.execute(INSERT, ('https://example.test/rolled-back',))
            raise RuntimeError('boom')

    assert database.rows('SELECT count(*) FROM books') == [(0,)]


def test_db_connection_rolls_back_the_whole_transaction_after_a_database_error(database):
    """ Test that a database error in the second statement also undoes the first one. """
    with pytest.raises(pg_errors.UniqueViolation):
        with db_connection() as connection, connection.cursor() as cursor:
            cursor.execute(INSERT, ('https://example.test/dup',))
            cursor.execute(INSERT, ('https://example.test/dup',))

    assert database.rows('SELECT count(*) FROM books') == [(0,)]


def test_db_connection_closes_the_connection_in_both_cases(database):
    """ Test that the connection is closed after a successful block and after a failed one. """
    with db_connection() as connection:
        pass
    assert connection.closed

    with pytest.raises(ValueError):
        with db_connection() as failed:
            raise ValueError('x')
    assert failed.closed
    assert database.rows('SELECT 1') == [(1,)]


def test_db_connection_to_an_unreachable_server_fails_with_a_database_error(monkeypatch, database):
    """ Test that a database that does not answer is an OperationalError (a DatabaseError the tasks handle). """
    monkeypatch.setattr('book_scraper.db.db_settings.port', 1)

    with pytest.raises(psycopg2.OperationalError):
        with db_connection():
            pass
    assert database.rows('SELECT 1') == [(1,)]
