"""
Unit tests for the database connection helper (no real PostgreSQL needed)
Unit-тесты помощника соединения с БД (настоящий PostgreSQL не нужен)
"""

from typing import Any

import pytest

from book_scraper import db


class FakeConnection:
    """
    Mock database connection that records what was done with it
    Заглушка соединения с БД: запоминает, что с ним делали
    """

    def __init__(self) -> None:
        """
        Initialize the tracking flags
        Создаёт флаги состояния
        """
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def commit(self) -> None:
        """
        Mark the transaction as committed
        Отмечает транзакцию как зафиксированную
        """
        self.committed = True

    def rollback(self) -> None:
        """
        Mark the transaction as rolled back
        Отмечает транзакцию как откатанную
        """
        self.rolled_back = True

    def close(self) -> None:
        """
        Mark the connection as closed
        Отмечает соединение как закрытое
        """
        self.closed = True


def test_db_connection_commits_and_closes_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that the work is committed and the connection is closed when no error happens
    Проверяет, что работа фиксируется, а соединение закрывается, если ошибок нет
    """
    connection = FakeConnection()
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with db.db_connection() as opened:
        assert opened is connection
        assert connection.closed is False

    assert connection.committed is True
    assert connection.rolled_back is False
    assert connection.closed is True


def test_db_connection_rolls_back_and_closes_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that an error inside the block is rolled back, passed on and the connection is still closed
    Проверяет, что ошибка внутри блока откатывается, передаётся дальше, а соединение всё равно закрывается
    """
    connection = FakeConnection()
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with pytest.raises(RuntimeError):
        with db.db_connection():
            raise RuntimeError('boom')

    assert connection.committed is False
    assert connection.rolled_back is True
    assert connection.closed is True


def test_db_connection_closes_even_if_rollback_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that a failing rollback (broken connection) does not hide the original error or skip the close
    Проверяет, что сбой отката (сломанное соединение) не скрывает исходную ошибку и не пропускает закрытие
    """
    connection: Any = FakeConnection()

    def broken_rollback() -> None:
        """
        Fail like a broken connection does
        Падает так же, как сломанное соединение
        """
        raise db.psycopg2.OperationalError('connection lost')

    connection.rollback = broken_rollback
    monkeypatch.setattr(db.psycopg2, 'connect', lambda **kwargs: connection)

    with pytest.raises(RuntimeError, match='boom'):
        with db.db_connection():
            raise RuntimeError('boom')

    assert connection.closed is True


def test_db_connection_opens_a_new_connection_per_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that every call opens its own connection with the configured settings and a connect timeout
    Проверяет, что каждый вызов открывает своё соединение с заданными настройками и таймаутом подключения
    """
    opened: list[dict[str, Any]] = []

    def fake_connect(**kwargs: Any) -> FakeConnection:
        """
        Record the connection arguments and return a mock connection
        Запоминает аргументы подключения и возвращает заглушку соединения
        """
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
