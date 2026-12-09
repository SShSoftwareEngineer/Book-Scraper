"""
Data model of a scraped book and pure normalization functions for its raw string fields
Модель данных скрапленной книги и чистые функции нормализации её сырых строковых полей

parse_price(text) -> (Decimal, str): price text such as '£51.77' to amount and ISO currency code.
parse_rating(text) -> int: star rating word ('One'..'Five') to 1..5.
parse_available(text) -> int: availability text such as 'In stock (22 available)' to the number of copies.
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
