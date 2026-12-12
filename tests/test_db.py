"""
Unit tests for the database connection helper (no real PostgreSQL needed).
"""

import pytest

from book_scraper import db


class FakeConnection:
    """ Mock database connection that records what was done with it. """

    def __init__(self):
        """ Initialize the tracking flags. """
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def commit(self):
        """ Mark the transaction as committed. """
        self.committed = True

    def rollback(self):
        """ Mark the transaction as rolled back. """
        self.rolled_back = True

    def close(self):
        """ Mark the connection as closed. """
        self.closed = True


def test_db_connection_commits_and_closes_on_success(monkeypatch):
    """ Test that the work is committed and the connection is closed when no error happens. """
    connection = FakeConnection()
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with db.db_connection() as opened:
        assert opened is connection
        assert connection.closed is False

    assert connection.committed is True
    assert connection.rolled_back is False
    assert connection.closed is True


def test_db_connection_rolls_back_and_closes_on_error(monkeypatch):
    """ Test that an error inside the block is rolled back, passed on and the connection is still closed. """
    connection = FakeConnection()
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with pytest.raises(RuntimeError):
        with db.db_connection():
            raise RuntimeError('boom')

    assert connection.committed is False
    assert connection.rolled_back is True
    assert connection.closed is True


def test_db_connection_closes_even_if_rollback_fails(monkeypatch):
    """ Test that a failing rollback (broken connection) does not hide the original error or skip the close. """
    connection = FakeConnection()

    def broken_rollback():
        raise db.psycopg2.OperationalError('connection lost')

    connection.rollback = broken_rollback
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with pytest.raises(RuntimeError, match='boom'):
        with db.db_connection():
            raise RuntimeError('boom')

    assert connection.closed is True


def test_db_connection_opens_a_new_connection_per_call(monkeypatch):
    """ Test that every call opens its own connection with the configured settings and a connect timeout. """
    opened = []

    def fake_connect(**kwargs):
        opened.append(kwargs)
        return FakeConnection()

    monkeypatch.setattr(db.psycopg2, 'connect', fake_connect)

    with db.db_connection():
        pass
    with db.db_connection():
        pass

    assert len(opened) == 2
    assert opened[0]['dbname'] == db.db_settings.name
    assert opened[0]['host'] == db.db_settings.host
    assert opened[0]['connect_timeout'] == db.CONNECT_TIMEOUT
