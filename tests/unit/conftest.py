"""
Shared fixtures of the unit tests: stand-ins for the Redis cache and the database connection, raw book values
(the sample books are in tests/conftest.py)
Общие фикстуры unit-тестов: заглушки кэша Redis и соединения с БД, сырые значения книги
(образцы книг - в tests/conftest.py)

Fixtures return factories (`new_cache`, `make_raw`, ...), so a test builds as many objects as it needs.
Фикстуры возвращают фабрики (`new_cache`, `make_raw`, ...), поэтому тест создаёт столько объектов, сколько нужно.
"""

from collections.abc import Callable, Iterable, Iterator
from typing import Any, Literal

import pytest


class FakeCache:
    """
    Mock Redis cache interface for simulating key-value storage in unit tests
    Заглушка интерфейса кэша Redis: имитирует хранилище «ключ-значение» в unit-тестах
    """

    def __init__(self, values: dict[str, str] | None = None, keys: list[str] | None = None) -> None:
        """
        Initialize FakeCache with predefined keys and values
        Создаёт FakeCache с заданными ключами и значениями

        Args:
            values (dict, optional): Mapping of cache keys to serialized JSON strings.
            keys (list, optional): List of cache keys available for scanning.
        """
        self.values = values or {}
        self.keys = keys or []
        self.deleted: tuple[str, ...] = ()

    def get(self, key: str) -> str | None:
        """
        Retrieve a value by key from the mock cache
        Возвращает значение по ключу из заглушки кэша

        Args:
            key (str): The cache key to look up.
        Returns:
            str | None: The cached value if found, otherwise None.
        """
        return self.values.get(key)

    def delete(self, *keys: str) -> None:
        """
        Record deleted cache keys
        Запоминает удалённые ключи кэша

        Args:
            *keys: Variable length list of cache keys to delete.
        """
        self.deleted = keys

    def scan_iter(self, match: str | None = None, count: int | None = None) -> Iterator[str]:
        """
        Iterate over mock cache keys
        Перебирает ключи заглушки кэша

        Args:
            match (str, optional): Key pattern matching parameter (ignored in mock).
            count (int, optional): Batch size parameter for scanning (ignored in mock).
        Returns:
            Iterator: An iterator over the configured cache keys.
        """
        _ = (match, count)
        return iter(self.keys)


class FakeCursor:
    """
    Mock database cursor that can be used in a `with` block and answers the "known urls" query
    Заглушка курсора БД: работает в блоке `with` и отвечает на запрос «известных url»
    """

    def __init__(self, known_urls: Iterable[str] = ()) -> None:
        """
        Initialize the cursor
        Создаёт курсор

        Args:
            known_urls (iterable, optional): URLs the mock database already holds.
        """
        self.known_urls = list(known_urls)
        self.executed: list[tuple[str, Any]] = []

    def __enter__(self) -> 'FakeCursor':
        """
        Enter the `with` block
        Входит в блок `with`
        """
        return self

    def __exit__(self, *exc_info: object) -> Literal[False]:
        """
        Leave the `with` block without hiding errors
        Выходит из блока `with`, не скрывая ошибок
        """
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        """
        Record an executed statement
        Запоминает выполненный запрос
        """
        self.executed.append((sql, params))

    def fetchall(self) -> list[tuple[str]]:
        """
        Return the known urls as database rows
        Возвращает известные url как строки БД
        """
        return [(url,) for url in self.known_urls]


class FakeConnection:
    """
    Mock database connection object for tracking transaction states
    Заглушка соединения с БД: отслеживает состояния транзакции
    """

    def __init__(self, known_urls: Iterable[str] = ()) -> None:
        """
        Initialize FakeConnection tracking flags
        Создаёт FakeConnection с флагами состояния
        """
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.fake_cursor = FakeCursor(known_urls)

    def cursor(self) -> FakeCursor:
        """
        Return the mock cursor
        Возвращает заглушку курсора
        """
        return self.fake_cursor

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


@pytest.fixture(name='new_cache')
def fixture_new_cache() -> type[FakeCache]:
    """
    Factory of mock Redis caches: `new_cache(values=..., keys=...)`
    Фабрика заглушек кэша Redis: `new_cache(values=..., keys=...)`
    """
    return FakeCache


@pytest.fixture(name='new_connection')
def fixture_new_connection() -> type[FakeConnection]:
    """
    Factory of mock database connections: `new_connection(known_urls=...)`
    Фабрика заглушек соединений с БД: `new_connection(known_urls=...)`
    """
    return FakeConnection


@pytest.fixture(name='product_info')
def fixture_product_info() -> dict[str, str]:
    """
    The raw "Product Information" table of a book page as the browser returns it (a fresh copy every time)
    Сырая таблица «Product Information» страницы книги в том виде, как её отдаёт браузер (каждый раз новая копия)
    """
    return {
        'UPC': 'a897fe39b1053632',
        'Product Type': 'Books',
        'Price (excl. tax)': '£51.77',
        'Price (incl. tax)': '£51.77',
        'Tax': '£0.00',
        'Availability': 'In stock (22 available)',
        'Number of reviews': '0',
    }


@pytest.fixture(name='make_raw')
def fixture_make_raw(product_info: dict[str, str]) -> Callable[..., dict[str, Any]]:
    """
    Factory of the raw book values as `fetch_book_raw` returns them; the arguments replace fields
    Фабрика сырых значений книги в том виде, как их отдаёт `fetch_book_raw`; аргументы заменяют поля
    """

    def make_raw(**changes: Any) -> dict[str, Any]:
        """
        Raw values of a valid page (the first book of the site); `changes` replace fields
        Сырые значения корректной страницы (первая книга сайта); `changes` заменяют поля
        """
        raw: dict[str, Any] = {
            'title': 'A Light in the Attic',
            'price': '£51.77',
            'rating_class': 'star-rating Three',
            'image_src': '../../media/cache/fe/72/image.jpg',
            'description': 'It is hard to imagine a world without A Light in the Attic.',
            'product_info': dict(product_info),
            'category': 'Poetry',
        }
        raw.update(changes)
        return raw

    return make_raw
