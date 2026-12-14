"""
Database access: a connection per unit of work
Доступ к базе данных: соединение на каждую единицу работы
"""

import contextlib
from collections.abc import Iterator

import psycopg2  # pylint: disable=import-error
from psycopg2.extensions import connection as Connection  # pylint: disable=import-error

from book_scraper.config import db_settings

# Seconds to wait for a connection, so that an unreachable database does not hang the worker thread
# Секунды ожидания соединения, чтобы недоступная БД не подвешивала поток воркера
CONNECT_TIMEOUT = 10


@contextlib.contextmanager
def db_connection() -> Iterator[Connection]:
    """
    Open a database connection for one unit of work: commit on success, rollback on an error, always close.
    A new connection per call is thread-safe (threads never share a cursor or a transaction) and it recovers by itself
    after a database restart. The tables are created by Alembic migrations (see migrations/), not by this code.
    Открывает соединение с БД на одну единицу работы: commit при успехе, rollback при ошибке, закрытие всегда.
    Новое соединение на каждый вызов потокобезопасно (потоки не делят курсор и транзакцию) и само восстанавливается
    после перезапуска БД. Таблицы создают миграции Alembic (см. migrations/), а не этот код.

    Yields:
        connection: Open psycopg2 connection
    Raises:
        psycopg2.DatabaseError: If the connection, the work or the commit fails (the transaction is rolled back)
        BaseException: Any error raised inside the `with` block is passed on after the rollback
    """
    connection = psycopg2.connect(
        dbname=db_settings.name, host=db_settings.host, port=db_settings.port,
        user=db_settings.user, password=db_settings.password, connect_timeout=CONNECT_TIMEOUT,
    )
    try:
        yield connection
        connection.commit()
    except BaseException:
        # A broken connection may fail to roll back too; the original error is the one to report
        # Сломанное соединение может не выполнить и rollback; сообщать нужно исходную ошибку
        with contextlib.suppress(psycopg2.Error):
            connection.rollback()
        raise
    finally:
        with contextlib.suppress(psycopg2.Error):
            connection.close()
