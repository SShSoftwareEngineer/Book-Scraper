"""
Integration tests: tests that need something outside the Python process (a real browser, Redis, PostgreSQL)
Интеграционные тесты: тесты, которым нужно что-то вне процесса Python (настоящий браузер, Redis, PostgreSQL)

Every test of this folder gets the `integration` marker automatically. By default `pytest` skips them (see `addopts`
in pyproject.toml); run them with `pytest -m integration`.
Каждый тест этой папки автоматически получает маркер `integration`. По умолчанию `pytest` их пропускает (см. `addopts`
в pyproject.toml); запуск: `pytest -m integration`.

Redis and PostgreSQL run in Docker containers started by testcontainers: once per session, only when a test asks for
them (the tests of the parser use Chromium only and never start Docker). If Docker is not available the test fails
with a message instead of being skipped, so a green run always means that the checks were made.
Redis и PostgreSQL работают в контейнерах Docker, которые запускает testcontainers: один раз на сессию и только когда
тест их просит (тесты парсера используют только Chromium и Docker не запускают). Если Docker недоступен, тест падает с
сообщением, а не пропускается, поэтому зелёный прогон всегда означает, что проверки выполнены.
"""

import os
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg2  # pylint: disable=import-error
import pytest
import redis  # pylint: disable=import-error
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT  # pylint: disable=import-error
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from book_scraper import tasks
from book_scraper.celery_app import app
from book_scraper.config import db_settings, redis_settings

INTEGRATION_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = INTEGRATION_DIR.parents[1]

# The same versions as in docker-compose.yml, so the tests run against what the Docker mode uses
# Те же версии, что в docker-compose.yml, поэтому тесты идут на том, что использует Docker-режим
POSTGRES_IMAGE = 'postgres:17-alpine'
REDIS_IMAGE = 'redis:8-alpine'

DB_NAME = 'books_test'
DB_USER = 'books'
DB_PASSWORD = 'books'


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """
    Mark every test collected from this folder as `integration` (the hook sees the tests of the whole session)
    Помечает маркером `integration` каждый тест из этой папки (хук видит тесты всей сессии)

    Args:
        items: Collected test items of the session
    """
    for item in items:
        if INTEGRATION_DIR in item.path.parents:
            item.add_marker(pytest.mark.integration)


@dataclass(frozen=True)
class Server:
    """
    Address of a started container
    Адрес запущенного контейнера

    Attributes:
        host: Host to connect to.
        port: Host port mapped to the port of the service in the container.
    """
    host: str
    port: int


def start_container(  # pylint: disable=inconsistent-return-statements
        create: Callable[[], Any], image: str) -> tuple[Any, Server]:
    """
    Create and start a container and return it with its address; fail the test with a clear message if Docker
    cannot do it (not installed, not running, no access, the image cannot be pulled)
    Создаёт и запускает контейнер и возвращает его с адресом; роняет тест с понятным сообщением, если Docker не
    справился (не установлен, не запущен, нет доступа, образ не скачивается)

    Args:
        create: Function that makes the testcontainers container object (it already talks to Docker)
        image: Image name for the message
    Returns:
        tuple[Any, Server]: The started container and the host and mapped port of its service
    """
    try:
        container = create()
        container.start()
        return container, Server(container.get_container_host_ip(), int(container.get_exposed_port(container.port)))
    except Exception as err:  # pylint: disable=broad-exception-caught
        pytest.fail(f'Cannot start the container {image}: is Docker running and reachable? ({err})', pytrace=False)


class Database:
    """
    Small helper over one database of the test PostgreSQL: ready-made connections and queries for the checks
    Небольшой помощник над одной базой тестового PostgreSQL: готовые соединения и запросы для проверок
    """

    def __init__(self, server: Server, name: str) -> None:
        """
        Remember where the database is
        Запоминает, где находится база

        Args:
            server: Address of the PostgreSQL container
            name: Name of the database on that server
        """
        self.server = server
        self.name = name

    def connect(self, dbname: str | None = None, autocommit: bool = False) -> psycopg2.extensions.connection:
        """
        Open a new connection (to another database of the same server if `dbname` is given)
        Открывает новое соединение (с другой базой того же сервера, если задан `dbname`)
        """
        connection = psycopg2.connect(host=self.server.host, port=self.server.port, user=DB_USER,
                                      password=DB_PASSWORD, dbname=dbname or self.name)
        if autocommit:
            connection.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
        return connection

    def rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        """
        Run a query in its own connection and return all the rows
        Выполняет запрос в отдельном соединении и возвращает все строки
        """
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                return cursor.fetchall()
        finally:
            connection.close()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        """
        Run a statement in its own connection and commit it
        Выполняет команду в отдельном соединении и фиксирует её
        """
        connection = self.connect(autocommit=True)
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
        finally:
            connection.close()

    def migrate(self, *alembic_args: str) -> subprocess.CompletedProcess[str]:
        """
        Run `alembic <args>` (e.g. `upgrade head`) against this database in a separate process, as the launcher and the
        `migrate` service do; the connection settings are passed through the environment.
        Запускает `alembic <args>` (например, `upgrade head`) для этой базы в отдельном процессе, как лаунчер и
        сервис `migrate`; параметры подключения передаются через переменные окружения.
        """
        env = {**os.environ, 'DB_HOST': self.server.host, 'DB_PORT': str(self.server.port), 'DB_NAME': self.name,
               'DB_USER': DB_USER, 'DB_PASSWORD': DB_PASSWORD}
        return subprocess.run([sys.executable, '-m', 'alembic', *alembic_args], cwd=PROJECT_ROOT, env=env,
                              capture_output=True, text=True, check=False, timeout=120)


@pytest.fixture(scope='session', name='postgres_server')
def fixture_postgres_server() -> Iterator[Server]:
    """
    PostgreSQL in a container for the whole session (started on the first request)
    PostgreSQL в контейнере на всю сессию (запускается при первом запросе)
    """
    container, server = start_container(
        lambda: PostgresContainer(POSTGRES_IMAGE, username=DB_USER, password=DB_PASSWORD, dbname=DB_NAME),
        POSTGRES_IMAGE)
    try:
        yield server
    finally:
        container.stop()


@pytest.fixture(scope='session', name='redis_server')
def fixture_redis_server() -> Iterator[Server]:
    """
    Redis in a container for the whole session (started on the first request)
    Redis в контейнере на всю сессию (запускается при первом запросе)
    """
    container, server = start_container(lambda: RedisContainer(REDIS_IMAGE), REDIS_IMAGE)
    try:
        yield server
    finally:
        container.stop()


@pytest.fixture(scope='session', name='migrated_database')
def fixture_migrated_database(postgres_server: Server) -> Database:
    """
    The main test database with the schema created by `alembic upgrade head` (once per session)
    Основная тестовая база со схемой, созданной `alembic upgrade head` (один раз на сессию)
    """
    database = Database(postgres_server, DB_NAME)
    result = database.migrate('upgrade', 'head')
    assert result.returncode == 0, result.stderr
    return database


def point_db_settings_at(monkeypatch: pytest.MonkeyPatch, database: Database) -> None:
    """
    Make the application connect to the given test database
    Заставляет приложение подключаться к указанной тестовой базе
    """
    for attr, value in (('host', database.server.host), ('port', database.server.port), ('name', database.name),
                        ('user', DB_USER), ('password', DB_PASSWORD)):
        monkeypatch.setattr(db_settings, attr, value)


@pytest.fixture(name='database')
def fixture_database(monkeypatch: pytest.MonkeyPatch, migrated_database: Database) -> Database:
    """
    The test database for one test: the application is pointed at it and the `books` table is empty
    Тестовая база для одного теста: приложение направлено на неё, таблица `books` пуста
    """
    point_db_settings_at(monkeypatch, migrated_database)
    migrated_database.execute('TRUNCATE books RESTART IDENTITY')
    return migrated_database


@pytest.fixture(name='empty_database')
def fixture_empty_database(monkeypatch: pytest.MonkeyPatch, postgres_server: Server) -> Iterator[Database]:
    """
    A brand new database without any table (for the tests of the migrations), dropped after the test
    Совершенно новая база без таблиц (для тестов миграций), удаляется после теста
    """
    name = f'migrations_{uuid.uuid4().hex[:8]}'
    database = Database(postgres_server, name)
    admin = Database(postgres_server, DB_NAME)
    admin.execute(f'CREATE DATABASE {name}')
    point_db_settings_at(monkeypatch, database)
    try:
        yield database
    finally:
        admin.execute(f'DROP DATABASE IF EXISTS {name} WITH (FORCE)')


@pytest.fixture(name='redis_cache')
def fixture_redis_cache(monkeypatch: pytest.MonkeyPatch, redis_server: Server) -> Iterator[redis.Redis]:
    """
    The book cache of one test: an empty Redis database, used by the tasks instead of the default client
    Кэш книг одного теста: пустая база Redis, которую задачи используют вместо клиента по умолчанию
    """
    client = redis.Redis(  # type: ignore[call-arg]
        host=redis_server.host, port=redis_server.port, db=redis_settings.cache_db, decode_responses=True)
    client.flushdb()
    monkeypatch.setattr(tasks, 'cache', client)
    try:
        yield client
    finally:
        client.close()  # pylint: disable=no-member


@pytest.fixture(name='eager_celery')
def fixture_eager_celery(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Run the Celery tasks in this process (`.delay()` executes at once, no broker, errors are raised)
    Выполняет задачи Celery в этом процессе (`.delay()` срабатывает сразу, брокера нет, ошибки пробрасываются)
    """
    monkeypatch.setattr(app.conf, 'task_always_eager', True)
    monkeypatch.setattr(app.conf, 'task_eager_propagates', True)


@pytest.fixture(name='insert_book')
def fixture_insert_book(database: Database) -> Callable[..., None]:
    """
    Factory that puts a valid book row into the test database (for the tests that need existing data)
    Фабрика, которая кладёт корректную строку книги в тестовую базу (для тестов, которым нужны готовые данные)
    """

    def insert_book(url: str = 'https://example.test/book', title: str = 'Old title',
                    scraped_at: str = '2026-01-01') -> None:
        """
        Insert one row with valid values of every column
        Вставляет одну строку с корректными значениями всех столбцов
        """
        database.execute(
            'INSERT INTO books (title, category, price, currency, rating, available, description, upc, product_type, '
            'price_excl_tax, price_incl_tax, tax, reviews_count, url, scraped_at) '
            "VALUES (%s, 'Fiction', 5, 'GBP', 3, 1, '', 'upc', 'Books', 5, 5, 0, 0, %s, %s)",
            (title, url, scraped_at))

    return insert_book
