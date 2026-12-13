"""
Shared fixtures of the unit tests: sample books and stand-ins for the Redis cache and the database connection
Общие фикстуры unit-тестов: образцы книг и заглушки кэша Redis и соединения с БД

Fixtures return factories (`make_book`, `new_cache`, ...), so a test builds as many objects as it needs.
Фикстуры возвращают фабрики (`make_book`, `new_cache`, ...), поэтому тест создаёт столько объектов, сколько нужно.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from book_scraper.models import Book

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class FakeCache:
    """ Mock Redis cache interface for simulating key-value storage in unit tests. """

    def __init__(self, values=None, keys=None):
        """
        Initialize FakeCache with predefined keys and values.

        Args:
            values (dict, optional): Mapping of cache keys to serialized JSON strings.
            keys (list, optional): List of cache keys available for scanning.
        """
        self.values = values or {}
        self.keys = keys or []
        self.deleted = ()

    def get(self, key):
        """
        Retrieve a value by key from the mock cache.

        Args:
            key (str): The cache key to look up.
        Returns:
            str | None: The cached value if found, otherwise None.
        """
        return self.values.get(key)

    def delete(self, *keys):
        """
        Record deleted cache keys.

        Args:
            *keys: Variable length list of cache keys to delete.
        """
        self.deleted = keys

    def scan_iter(self, match=None, count=None):
        """
        Iterate over mock cache keys.

        Args:
            match (str, optional): Key pattern matching parameter (ignored in mock).
            count (int, optional): Batch size parameter for scanning (ignored in mock).
        Returns:
            Iterator: An iterator over the configured cache keys.
        """
        _ = (match, count)
        return iter(self.keys)


class FakeCursor:
    """ Mock database cursor that can be used in a `with` block and answers the "known urls" query. """

    def __init__(self, known_urls=()):
        """
        Initialize the cursor.

        Args:
            known_urls (iterable, optional): URLs the mock database already holds.
        """
        self.known_urls = list(known_urls)
        self.executed = []

    def __enter__(self):
        """ Enter the `with` block. """
        return self

    def __exit__(self, *exc_info):
        """ Leave the `with` block without hiding errors. """
        return False

    def execute(self, sql, params=None):
        """ Record an executed statement. """
        self.executed.append((sql, params))

    def fetchall(self):
        """ Return the known urls as database rows. """
        return [(url,) for url in self.known_urls]


class FakeConnection:
    """ Mock database connection object for tracking transaction states. """

    def __init__(self, known_urls=()):
        """ Initialize FakeConnection tracking flags. """
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.fake_cursor = FakeCursor(known_urls)

    def cursor(self):
        """ Return the mock cursor. """
        return self.fake_cursor

    def commit(self):
        """ Mark the transaction as committed. """
        self.committed = True

    def rollback(self):
        """ Mark the transaction as rolled back. """
        self.rolled_back = True

    def close(self):
        """ Mark the connection as closed. """
        self.closed = True


@pytest.fixture(name='now')
def fixture_now() -> datetime:
    """ The fixed moment used as the default `scraped_at` of the sample books. """
    return NOW


@pytest.fixture(name='make_book_model')
def fixture_make_book_model() -> Callable[..., Book]:
    """ Factory of valid sample `Book` objects. """

    def make_book_model(title='Book', url='https://example.test/book', scraped_at=NOW) -> Book:
        """
        Create a valid sample `Book`.

        Args:
            title (str, optional): The title of the book. Defaults to 'Book'.
            url (str, optional): The URL of the book. Defaults to 'https://example.test/book'.
            scraped_at (datetime, optional): The moment of the scrape. Defaults to `NOW`.
        Returns:
            Book: A valid book.
        """
        return Book(
            title=title, category='Fiction', price=Decimal('10.00'), currency='GBP', rating=3, available=5,
            image_url='https://example.test/image.jpg', description='Description', upc='abc123',
            product_type='Books', price_excl_tax=Decimal('10.00'), price_incl_tax=Decimal('10.00'),
            tax=Decimal('0.00'), reviews_count=0, extra_info={}, url=url, scraped_at=scraped_at,
        )

    return make_book_model


@pytest.fixture(name='make_book')
def fixture_make_book(make_book_model: Callable[..., Book]) -> Callable[..., str]:
    """ Factory of sample books as the JSON string that `parse_book` stores in the cache. """

    def make_book(title='Book', url='https://example.test/book', scraped_at=NOW) -> str:
        """
        Create a sample book as the JSON string that `parse_book` stores in the cache.

        Returns:
            str: JSON of a valid `Book` (arguments as in `make_book_model`).
        """
        return make_book_model(title, url, scraped_at).model_dump_json()

    return make_book


@pytest.fixture(name='new_cache')
def fixture_new_cache() -> type[FakeCache]:
    """ Factory of mock Redis caches: `new_cache(values=..., keys=...)`. """
    return FakeCache


@pytest.fixture(name='new_connection')
def fixture_new_connection() -> type[FakeConnection]:
    """ Factory of mock database connections: `new_connection(known_urls=...)`. """
    return FakeConnection


@pytest.fixture(name='product_info')
def fixture_product_info() -> dict[str, str]:
    """ The raw "Product Information" table of a book page as the browser returns it (a fresh copy every time). """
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
def fixture_make_raw(product_info: dict[str, str]) -> Callable[..., dict]:
    """ Factory of the raw book values as `fetch_book_raw` returns them; the arguments replace fields. """

    def make_raw(**changes) -> dict:
        """ Raw values of a valid page (the first book of the site); `changes` replace fields. """
        raw = {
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
