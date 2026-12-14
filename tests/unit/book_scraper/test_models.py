"""
Unit tests for the normalization of scraped values and the "Product Information" table (no browser needed)
Unit-тесты нормализации спарсенных значений и таблицы «Product Information» (браузер не нужен)
"""

from collections.abc import Callable
from datetime import UTC
from decimal import Decimal
from typing import Any

import pytest

from pydantic import ValidationError

from book_scraper import models
from book_scraper.models import (KIND_INVALID_BOOK, KIND_INVALID_JSON, PRODUCT_INFO_KEYS, Book, explain_invalid_book,
                                 parse_available, parse_count, parse_price, parse_product_info, parse_rating)
from book_scraper.parsers import build_book

def test_parse_count_accepts_plain_integers() -> None:
    """
    Test that a count is converted and surrounding whitespace is ignored.
    Проверяет, что число преобразуется, а пробелы вокруг игнорируются.
    """
    assert parse_count('0') == 0
    assert parse_count(' 12 ') == 12


@pytest.mark.parametrize('text', ['', 'many', '-1', '1.5'])
def test_parse_count_rejects_other_formats(text: str) -> None:
    """
    Test that anything but a non-negative integer is a ValueError.
    Проверяет, что всё, кроме неотрицательного целого числа, даёт ValueError.
    """
    with pytest.raises(ValueError):
        parse_count(text)


def test_parse_product_info_converts_every_row(product_info: dict[str, str]) -> None:
    """
    Test that all rows of the table become typed fields and nothing is left in extra_info.
    Проверяет, что все строки таблицы становятся типизированными полями, а в extra_info ничего не остаётся.
    """
    info = parse_product_info(product_info)

    assert info.upc == 'a897fe39b1053632'
    assert info.product_type == 'Books'
    assert info.price_excl_tax == Decimal('51.77')
    assert info.price_incl_tax == Decimal('51.77')
    assert info.tax == Decimal('0.00')
    assert info.currency == 'GBP'
    assert info.available == 22
    assert info.reviews_count == 0
    assert not info.extra_info


def test_parse_product_info_keeps_unknown_rows_in_extra_info(product_info: dict[str, str]) -> None:
    """
    Test that a new row of the site is stored unchanged instead of being lost.
    Проверяет, что новая строка сайта сохраняется без изменений, а не теряется.
    """
    info = parse_product_info({**product_info, 'Publisher': 'Harper'})

    assert info.extra_info == {'Publisher': 'Harper'}


@pytest.mark.parametrize('key', PRODUCT_INFO_KEYS)
def test_parse_product_info_requires_every_known_row(key: str, product_info: dict[str, str]) -> None:
    """
    Test that a missing expected row is a ValueError that names the row.
    Проверяет, что отсутствие ожидаемой строки даёт ValueError с названием строки.
    """
    info = {name: value for name, value in product_info.items() if name != key}

    with pytest.raises(ValueError, match='no rows'):
        parse_product_info(info)


def test_parse_product_info_rejects_different_currencies(monkeypatch: pytest.MonkeyPatch,
                                                         product_info: dict[str, str]) -> None:
    """
    Test that amounts of one table must share the currency (a second currency is added for the test).
    Проверяет, что суммы одной таблицы должны быть в одной валюте (для теста добавляется вторая валюта).
    """
    monkeypatch.setitem(models.CURRENCY_BY_SYMBOL, '$', 'USD')

    with pytest.raises(ValueError, match='Different currencies'):
        parse_product_info({**product_info, 'Price (incl. tax)': '£51.77', 'Tax': '$0.00'})


def test_build_book_fills_fields_from_the_table(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that build_book takes available and the other table rows from Product Information.
    Проверяет, что build_book берёт available и остальные строки таблицы из Product Information.
    """
    book = build_book(make_raw(), 'https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html')

    assert book.price == Decimal('51.77')
    assert book.available == 22
    assert book.upc == 'a897fe39b1053632'
    assert book.reviews_count == 0
    assert book.extra_info == {}
    assert book.scraped_at.tzinfo is not None  # pylint: disable=no-member
    assert book.scraped_at.utcoffset() == UTC.utcoffset(None)  # pylint: disable=no-member


def test_build_book_rejects_currency_that_differs_from_the_table(
        monkeypatch: pytest.MonkeyPatch, make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that the main price and the table must use one currency (a second currency is added for the test).
    Проверяет, что основная цена и таблица должны быть в одной валюте (для теста добавляется вторая валюта).
    """
    monkeypatch.setitem(models.CURRENCY_BY_SYMBOL, '$', 'USD')

    with pytest.raises(ValueError, match='differs'):
        build_book(make_raw(price='$51.77'), 'https://example.test/book')


def test_book_survives_a_round_trip_through_the_cache_json(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that the JSON stored in Redis restores to an equal Book (Decimal and datetime included).
    Проверяет, что JSON из Redis восстанавливается в равную Book (включая Decimal и datetime).
    """
    book = build_book(make_raw(), 'https://example.test/book')

    assert Book.model_validate_json(book.model_dump_json()) == book


def test_explain_invalid_book_tells_broken_json() -> None:
    """
    Test that text that is not JSON gets its own kind.
    Проверяет, что текст, не являющийся JSON, получает свой вид ошибки.
    """
    with pytest.raises(ValidationError) as caught:
        Book.model_validate_json('{not-json')

    kind, reason = explain_invalid_book(caught.value)

    assert kind == KIND_INVALID_JSON
    assert 'JSON' in reason


def test_explain_invalid_book_lists_missing_fields_of_an_old_format() -> None:
    """
    Test that JSON without the new fields is reported with the names of the missing fields.
    Проверяет, что для JSON без новых полей сообщаются названия отсутствующих полей.
    """
    with pytest.raises(ValidationError) as caught:
        Book.model_validate_json('{"title": "Old", "url": "https://example.test/old"}')

    kind, reason = explain_invalid_book(caught.value)

    assert kind == KIND_INVALID_BOOK
    assert reason.startswith('missing fields: ') and 'upc' in reason and 'price' in reason


def test_explain_invalid_book_names_the_field_with_a_wrong_value(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that a value that breaks a rule of the model is reported with the field name.
    Проверяет, что значение, нарушающее правило модели, сообщается с названием поля.
    """
    book = build_book(make_raw(), 'https://example.test/book').model_dump(mode='json')
    book['rating'] = 9

    with pytest.raises(ValidationError) as caught:
        Book.model_validate(book)

    kind, reason = explain_invalid_book(caught.value)

    assert kind == KIND_INVALID_BOOK
    assert reason.startswith('rating: ')


@pytest.mark.parametrize('text, expected', [
    ('£51.77', (Decimal('51.77'), 'GBP')),
    ('  £0.00  ', (Decimal('0.00'), 'GBP')),
    ('£ 10', (Decimal('10'), 'GBP')),
    ('£1000', (Decimal('1000'), 'GBP')),
])
def test_parse_price_splits_amount_and_currency(text: str, expected: tuple[Decimal, str]) -> None:
    """
    Test that the price text becomes an exact Decimal amount and an ISO currency code.
    Проверяет, что текст цены превращается в точную сумму Decimal и ISO-код валюты.
    """
    assert parse_price(text) == expected


@pytest.mark.parametrize('text', ['', '£', '51.77', '£1,234.50', '£-5', '£1.', 'free', '£12 GBP'])
def test_parse_price_rejects_an_unexpected_format(text: str) -> None:
    """
    Test that a text that is not "<symbol><number>" is an error, not a silent zero.
    Проверяет, что текст не вида «<символ><число>» - это ошибка, а не молчаливый ноль.
    """
    with pytest.raises(ValueError, match='Unexpected price format|Unknown currency'):
        parse_price(text)


def test_parse_price_rejects_an_unknown_currency_symbol() -> None:
    """
    Test that a symbol missing from CURRENCY_BY_SYMBOL is reported with the symbol and the text.
    Проверяет, что символ, которого нет в CURRENCY_BY_SYMBOL, сообщается вместе с символом и текстом.
    """
    with pytest.raises(ValueError, match="Unknown currency symbol '\\$'"):
        parse_price('$10.00')


@pytest.mark.parametrize('word, expected', [('One', 1), ('Two', 2), ('Three', 3), ('Four', 4), ('Five', 5),
                                            (' Three ', 3)])
def test_parse_rating_converts_the_word_to_a_number(word: str, expected: int) -> None:
    """
    Test the five known words (spaces around are ignored).
    Проверяет пять известных слов (пробелы вокруг игнорируются).
    """
    assert parse_rating(word) == expected


@pytest.mark.parametrize('word', ['', 'Zero', 'Six', 'three', 'star-rating', '3'])
def test_parse_rating_rejects_an_unknown_word(word: str) -> None:
    """
    Test that anything but the five known words is an error (the match is case-sensitive).
    Проверяет, что всё, кроме пяти известных слов, - ошибка (сравнение чувствительно к регистру).
    """
    with pytest.raises(ValueError, match='Unknown rating'):
        parse_rating(word)


@pytest.mark.parametrize('text, expected', [('In stock (22 available)', 22), ('In stock (1 available)', 1),
                                            ('In stock (0 available)', 0)])
def test_parse_available_takes_the_number_of_copies(text: str, expected: int) -> None:
    """
    Test the number in brackets of the availability text.
    Проверяет число в скобках в тексте наличия.
    """
    assert parse_available(text) == expected


@pytest.mark.parametrize('text', ['', 'In stock', 'Out of stock', 'In stock (many available)'])
def test_parse_available_rejects_a_text_without_a_count(text: str) -> None:
    """
    Test that an availability text without a number is an error.
    Проверяет, что текст наличия без числа - ошибка.
    """
    with pytest.raises(ValueError, match='Unexpected availability format'):
        parse_available(text)
