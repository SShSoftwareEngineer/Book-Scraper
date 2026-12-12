"""
Unit tests for the normalization of scraped values and the "Product Information" table (no browser needed).
"""

from datetime import UTC
from decimal import Decimal

import pytest

from book_scraper import models
from book_scraper.models import PRODUCT_INFO_KEYS, Book, parse_count, parse_product_info
from book_scraper.parsers import build_book

INFO = {
    'UPC': 'a897fe39b1053632',
    'Product Type': 'Books',
    'Price (excl. tax)': '£51.77',
    'Price (incl. tax)': '£51.77',
    'Tax': '£0.00',
    'Availability': 'In stock (22 available)',
    'Number of reviews': '0',
}


def make_raw(**changes):
    """ Raw values as `fetch_book_raw` returns them; `changes` replace fields. """
    raw = {
        'title': 'A Light in the Attic',
        'price': '£51.77',
        'rating_class': 'star-rating Three',
        'image_src': '../../media/cache/fe/72/image.jpg',
        'description': 'Text',
        'product_info': dict(INFO),
        'category': 'Poetry',
    }
    raw.update(changes)
    return raw


def test_parse_count_accepts_plain_integers():
    """ Test that a count is converted and surrounding whitespace is ignored. """
    assert parse_count('0') == 0
    assert parse_count(' 12 ') == 12


@pytest.mark.parametrize('text', ['', 'many', '-1', '1.5'])
def test_parse_count_rejects_other_formats(text):
    """ Test that anything but a non-negative integer is a ValueError. """
    with pytest.raises(ValueError):
        parse_count(text)


def test_parse_product_info_converts_every_row():
    """ Test that all rows of the table become typed fields and nothing is left in extra_info. """
    info = parse_product_info(INFO)

    assert info.upc == 'a897fe39b1053632'
    assert info.product_type == 'Books'
    assert info.price_excl_tax == Decimal('51.77')
    assert info.price_incl_tax == Decimal('51.77')
    assert info.tax == Decimal('0.00')
    assert info.currency == 'GBP'
    assert info.available == 22
    assert info.reviews_count == 0
    assert not info.extra_info


def test_parse_product_info_keeps_unknown_rows_in_extra_info():
    """ Test that a new row of the site is stored unchanged instead of being lost. """
    info = parse_product_info({**INFO, 'Publisher': 'Harper'})

    assert info.extra_info == {'Publisher': 'Harper'}


@pytest.mark.parametrize('key', PRODUCT_INFO_KEYS)
def test_parse_product_info_requires_every_known_row(key):
    """ Test that a missing expected row is a ValueError that names the row. """
    info = {name: value for name, value in INFO.items() if name != key}

    with pytest.raises(ValueError, match='no rows'):
        parse_product_info(info)


def test_parse_product_info_rejects_different_currencies(monkeypatch):
    """ Test that amounts of one table must share the currency (a second currency is added for the test). """
    monkeypatch.setitem(models.CURRENCY_BY_SYMBOL, '$', 'USD')

    with pytest.raises(ValueError, match='Different currencies'):
        parse_product_info({**INFO, 'Price (incl. tax)': '£51.77', 'Tax': '$0.00'})


def test_build_book_fills_fields_from_the_table():
    """ Test that build_book takes available and the other table rows from Product Information. """
    book = build_book(make_raw(), 'https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html')

    assert book.price == Decimal('51.77')
    assert book.available == 22
    assert book.upc == 'a897fe39b1053632'
    assert book.reviews_count == 0
    assert book.extra_info == {}
    assert book.scraped_at.tzinfo is not None  # pylint: disable=no-member
    assert book.scraped_at.utcoffset() == UTC.utcoffset(None)  # pylint: disable=no-member


def test_build_book_rejects_currency_that_differs_from_the_table(monkeypatch):
    """ Test that the main price and the table must use one currency (a second currency is added for the test). """
    monkeypatch.setitem(models.CURRENCY_BY_SYMBOL, '$', 'USD')

    with pytest.raises(ValueError, match='differs'):
        build_book(make_raw(price='$51.77'), 'https://example.test/book')


def test_book_survives_a_round_trip_through_the_cache_json():
    """ Test that the JSON stored in Redis restores to an equal Book (Decimal and datetime included). """
    book = build_book(make_raw(), 'https://example.test/book')

    assert Book.model_validate_json(book.model_dump_json()) == book
