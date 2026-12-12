"""
Data model of a scraped book and pure normalization functions for its raw string fields
Модель данных скрапленной книги и чистые функции нормализации её сырых строковых полей

parse_price(text) -> (Decimal, str): price text such as '£51.77' to amount and ISO currency code.
parse_rating(text) -> int: star rating word ('One'..'Five') to 1..5.
parse_available(text) -> int: availability text such as 'In stock (22 available)' to the number of copies.
parse_count(text) -> int: a plain count such as the 'Number of reviews' value ('0') to an integer.
parse_product_info(info) -> ProductInfo: the whole "Product Information" table to typed fields; unknown rows go
   to extra_info.
Book: a scraped book; Category: a category from the site sidebar; ListingResult: the outcome of crawling one listing.
SkippedBook: a book that was not saved and why; explain_invalid_book(error) -> (kind, reason) for a bad cache entry.
"""

import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

# Currency symbol -> ISO 4217 code (the site uses only pounds, new symbols must be added explicitly)
# Символ валюты -> код ISO 4217 (сайт использует только фунты, новые символы нужно добавлять явно)
CURRENCY_BY_SYMBOL: dict[str, str] = {'£': 'GBP'}

RATING_BY_WORD: dict[str, int] = {'One': 1, 'Two': 2, 'Three': 3, 'Four': 4, 'Five': 5}

# Rows of the "Product Information" table the site always has (the header text is the key)
# Строки таблицы "Product Information", которые на сайте есть всегда (ключ - текст заголовка)
PRODUCT_INFO_KEYS: tuple[str, ...] = ('UPC', 'Product Type', 'Price (excl. tax)', 'Price (incl. tax)', 'Tax',
                                      'Availability', 'Number of reviews')

_PRICE_RE = re.compile(r'^(?P<symbol>\D+?)\s*(?P<amount>\d+(?:\.\d+)?)$')
_AVAILABLE_RE = re.compile(r'\((?P<count>\d+)\s+available\)')
_COUNT_RE = re.compile(r'^\d+$')


def parse_price(text: str) -> tuple[Decimal, str]:
    """
    Split a price text into amount and ISO currency code
    Разбирает текст цены на сумму и код валюты ISO

    Args:
        text: Raw price text, e.g. '£51.77'

    Returns:
        tuple[Decimal, str]: Amount and currency code, e.g. (Decimal('51.77'), 'GBP')

    Raises:
        ValueError: If the format or the currency symbol is unknown
    """
    match = _PRICE_RE.match(text.strip())
    if match is None:
        raise ValueError(f'Unexpected price format: {text!r}')
    symbol = match['symbol'].strip()
    if symbol not in CURRENCY_BY_SYMBOL:
        raise ValueError(f'Unknown currency symbol {symbol!r} in price {text!r}')
    return Decimal(match['amount']), CURRENCY_BY_SYMBOL[symbol]


def parse_rating(text: str) -> int:
    """
    Convert a star rating word to a number
    Переводит слово рейтинга в число

    Args:
        text: Rating word, 'One'..'Five'

    Returns:
        int: Rating from 1 to 5

    Raises:
        ValueError: If the word is not a known rating
    """
    rating = RATING_BY_WORD.get(text.strip())
    if rating is None:
        raise ValueError(f'Unknown rating: {text!r}')
    return rating


def parse_available(text: str) -> int:
    """
    Extract the number of available copies from the availability text
    Извлекает число доступных экземпляров из текста наличия

    Args:
        text: Raw availability text, e.g. 'In stock (22 available)'

    Returns:
        int: Number of available copies

    Raises:
        ValueError: If the text contains no count
    """
    match = _AVAILABLE_RE.search(text)
    if match is None:
        raise ValueError(f'Unexpected availability format: {text!r}')
    return int(match['count'])


def parse_count(text: str) -> int:
    """
    Convert a plain count text to a number
    Переводит текст с обычным числом в int

    Args:
        text: Raw count text, e.g. '0'

    Returns:
        int: The count

    Raises:
        ValueError: If the text is not a non-negative integer
    """
    stripped = text.strip()
    if _COUNT_RE.match(stripped) is None:
        raise ValueError(f'Unexpected count format: {text!r}')
    return int(stripped)


class ProductInfo(BaseModel):
    """
    "Product Information" table of a book page converted to typed fields
    Таблица "Product Information" страницы книги, переведённая в типизированные поля

    Attributes:
        upc: Universal product code.
        product_type: Product type, e.g. 'Books'.
        price_excl_tax: Price without tax.
        price_incl_tax: Price with tax.
        tax: Tax amount.
        currency: ISO 4217 currency code shared by all three amounts.
        available: Number of available copies.
        reviews_count: Number of reviews.
        extra_info: Rows of the table this code does not know yet (header -> value), usually empty.
    """
    model_config = ConfigDict(frozen=True)

    upc: str
    product_type: str
    price_excl_tax: Decimal
    price_incl_tax: Decimal
    tax: Decimal
    currency: str
    available: int
    reviews_count: int
    extra_info: dict[str, str]


def parse_product_info(info: dict[str, str]) -> ProductInfo:
    """
    Convert the raw "Product Information" table to typed fields; rows not listed in PRODUCT_INFO_KEYS are kept
    unchanged in extra_info so that new rows of the site are not lost
    Переводит сырую таблицу "Product Information" в типизированные поля; строки вне PRODUCT_INFO_KEYS сохраняются
    без изменений в extra_info, чтобы новые строки сайта не терялись

    Args:
        info: Raw table, header -> value

    Returns:
        ProductInfo: Typed table

    Raises:
        ValueError: If an expected row is missing, a value has an unexpected format or the amounts have
            different currencies
    """
    missing = [key for key in PRODUCT_INFO_KEYS if key not in info]
    if missing:
        raise ValueError(f'Product Information has no rows: {", ".join(missing)}')
    price_excl_tax, currency = parse_price(info['Price (excl. tax)'])
    price_incl_tax, currency_incl = parse_price(info['Price (incl. tax)'])
    tax, currency_tax = parse_price(info['Tax'])
    if not currency == currency_incl == currency_tax:
        raise ValueError(f'Different currencies in Product Information: {currency}, {currency_incl}, {currency_tax}')
    return ProductInfo(
        upc=info['UPC'].strip(),
        product_type=info['Product Type'].strip(),
        price_excl_tax=price_excl_tax,
        price_incl_tax=price_incl_tax,
        tax=tax,
        currency=currency,
        available=parse_available(info['Availability']),
        reviews_count=parse_count(info['Number of reviews']),
        extra_info={key: value for key, value in info.items() if key not in PRODUCT_INFO_KEYS},
    )


class Category(BaseModel):
    """
    Category found in the site sidebar
    Категория, найденная в боковой панели сайта

    Attributes:
        name: Category name as shown on the site.
        url: URL of the first page of the category listing.
    """
    name: str
    url: str


class ListingResult(BaseModel):
    """
    Result of crawling one listing (a paginated list of books): collected URLs and how the crawl ended
    Результат обхода одного листинга (списка книг с пагинацией): собранные URL и чем закончился обход

    Attributes:
        name: Category name, None for a plain listing (single-listing mode).
        start_url: URL of the first listing page (None for a requested category that was not found on the site).
        urls: Book URLs collected so far (everything read before a failure is kept).
        pages_read: Number of listing pages read successfully.
        complete: True if the listing was read to the requested depth (all pages or MAX_PAGE_PER_CATEGORY),
            False if the crawl was stopped by an error.
        stopped_at_page: Number of the page that could not be loaded (None if complete).
        failed_url: URL of the page that could not be loaded (None if complete).
        attempts: Number of attempts made to load the failed page.
        error: Reason of the stop (None if complete).
    """
    name: str | None = None
    start_url: str | None = None
    urls: list[str] = []  # pydantic copies mutable defaults for every instance
    pages_read: int = 0
    complete: bool = True
    stopped_at_page: int | None = None
    failed_url: str | None = None
    attempts: int = 0
    error: str | None = None


class Book(BaseModel):
    """
    Scraped book with normalized fields
    Скрапленная книга с нормализованными полями

    Attributes:
        title: Book title.
        category: Category name.
        price: Price amount.
        currency: ISO 4217 currency code of all the amounts.
        rating: Rating from 1 to 5.
        available: Number of available copies.
        image_url: Absolute cover image URL.
        description: Book description, may be empty.
        upc: Universal product code.
        product_type: Product type, e.g. 'Books'.
        price_excl_tax: Price without tax from the "Product Information" table.
        price_incl_tax: Price with tax from the "Product Information" table.
        tax: Tax amount from the "Product Information" table.
        reviews_count: Number of reviews.
        extra_info: Rows of "Product Information" unknown to the code (header -> value), usually empty.
        url: Book page URL.
        scraped_at: Moment the book was scraped (UTC), set when the Book is created.
    """
    model_config = ConfigDict(frozen=True)

    title: str
    category: str
    price: Decimal = Field(ge=0)
    currency: str
    rating: int = Field(ge=1, le=5)
    available: int = Field(ge=0)
    image_url: str | None
    description: str
    upc: str = Field(min_length=1)
    product_type: str = Field(min_length=1)
    price_excl_tax: Decimal = Field(ge=0)
    price_incl_tax: Decimal = Field(ge=0)
    tax: Decimal = Field(ge=0)
    reviews_count: int = Field(ge=0)
    extra_info: dict[str, str]
    url: str
    scraped_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


# Kinds of the reasons why a book was skipped while saving (SkippedBook.kind)
# Виды причин, по которым книга пропущена при сохранении (SkippedBook.kind)
KIND_INVALID_JSON = 'invalid_json'  # the cache entry is not JSON / запись кэша не JSON
KIND_INVALID_BOOK = 'invalid_book'  # JSON, but not a valid Book (old format, wrong values) / JSON, но не Book
KIND_DATABASE_CONSTRAINT = 'database_constraint'  # rejected by CHECK / NOT NULL / отвергнута CHECK / NOT NULL
KIND_DATABASE_DATA = 'database_data'  # a value does not fit the column type / значение не влезло в тип колонки


class SkippedBook(TypedDict):
    """
    A book that was not saved and the reason (a plain dict, so that it survives the Celery JSON result)
    Книга, которая не сохранена, и причина (обычный dict, чтобы пройти через JSON-результат Celery)

    Keys:
        task_id: Id of the parse task (the cache key) for a bad cache entry, None for a book the database rejected.
        url: Book URL, None if it cannot be read (e.g. the entry is not JSON).
        kind: One of the KIND_* values.
        reason: Human-readable details.
    """
    task_id: str | None
    url: str | None
    kind: str
    reason: str


def explain_invalid_book(error: ValidationError) -> tuple[str, str]:
    """
    Tell why a cache entry is not a Book: broken JSON, missing fields (an old format) or wrong values
    Определяет, почему запись кэша не является Book: битый JSON, нет полей (старый формат) или неверные значения

    Args:
        error: Error of Book.model_validate_json

    Returns:
        tuple[str, str]: KIND_INVALID_JSON or KIND_INVALID_BOOK and the details
    """
    problems = error.errors()
    if any(problem['type'] == 'json_invalid' for problem in problems):
        return KIND_INVALID_JSON, problems[0]['msg']
    missing = [str(problem['loc'][-1]) for problem in problems if problem['type'] == 'missing']
    details = [f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
               for problem in problems if problem['type'] != 'missing']
    if missing:
        details.insert(0, f"missing fields: {', '.join(missing)}")
    return KIND_INVALID_BOOK, '; '.join(details)
