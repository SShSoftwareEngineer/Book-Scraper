"""
Data model of a scraped book and pure normalization functions for its raw string fields
Модель данных скрапленной книги и чистые функции нормализации её сырых строковых полей

parse_price(text) -> (Decimal, str): price text such as '£51.77' to amount and ISO currency code.
parse_rating(text) -> int: star rating word ('One'..'Five') to 1..5.
parse_available(text) -> int: availability text such as 'In stock (22 available)' to the number of copies.
Book: a scraped book; Category: a category from the site sidebar; ListingResult: the outcome of crawling one listing.
"""

import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

# Currency symbol -> ISO 4217 code (the site uses only pounds, new symbols must be added explicitly)
# Символ валюты -> код ISO 4217 (сайт использует только фунты, новые символы нужно добавлять явно)
CURRENCY_BY_SYMBOL: dict[str, str] = {'£': 'GBP'}

RATING_BY_WORD: dict[str, int] = {'One': 1, 'Two': 2, 'Three': 3, 'Four': 4, 'Five': 5}

_PRICE_RE = re.compile(r'^(?P<symbol>\D+?)\s*(?P<amount>\d+(?:\.\d+)?)$')
_AVAILABLE_RE = re.compile(r'\((?P<count>\d+)\s+available\)')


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
        currency: ISO 4217 currency code.
        rating: Rating from 1 to 5.
        available: Number of available copies.
        image_url: Absolute cover image URL.
        description: Book description, may be empty.
        product_info: Raw "Product Information" table (header -> value).
        url: Book page URL.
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
    product_info: dict[str, str]
    url: str
