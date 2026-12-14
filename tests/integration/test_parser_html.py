"""
Integration tests of the parser on saved HTML in a real Chromium: the JavaScript of `EXTRACT_BOOK_JS` and the CSS
selectors are run on a real page of the site and on small variants for the border cases. The site is never reached:
the pages are served from `tests/fixtures/html` (see the `run_in_browser` fixture).
Интеграционные тесты парсера на сохранённом HTML в настоящем Chromium: JavaScript `EXTRACT_BOOK_JS` и CSS-селекторы
выполняются на настоящей странице сайта и на небольших вариантах для граничных случаев. К сайту обращений нет:
страницы отдаются из `tests/fixtures/html` (см. фикстуру `run_in_browser`).
"""

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from book_scraper import parsers
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError
from book_scraper.models import Book
from book_scraper.parsers import crawl_listing, get_categories, parse_book_page

HTML_DIR = Path(__file__).resolve().parents[1] / 'fixtures' / 'html'

SITE = 'https://books.toscrape.com'
REAL_BOOK_URL = f'{SITE}/catalogue/a-light-in-the-attic_1000/index.html'
REAL_LISTING_URL = f'{SITE}/catalogue/category/books/poetry_23/index.html'
MINIMAL_URL = 'https://example.test/catalogue/minimal_1/index.html'

MINIMAL_ROWS = {
    'UPC': 'abc123', 'Product Type': 'Books', 'Price (excl. tax)': '£10.00', 'Price (incl. tax)': '£12.00',
    'Tax': '£2.00', 'Availability': 'In stock (5 available)', 'Number of reviews': '3',
}


def read_html(name: str) -> str:
    """
    Text of a saved page
    Текст сохранённой страницы
    """
    return (HTML_DIR / name).read_text(encoding='utf-8')


def render_book(rows: dict[str, str] | None = None, **changes: str) -> str:
    """
    A small book page with the same structure as the real one (see book_minimal.html); `changes` replace the parts:
    title, price, rating, image, description, category_crumb. `rows` is the "Product Information" table.
    Небольшая страница книги с той же структурой, что у настоящей (см. book_minimal.html); `changes` заменяют части:
    title, price, rating, image, description, category_crumb. `rows` - таблица «Product Information».
    """
    parts = {
        'title': 'Minimal Book',
        'price': '£10.00',
        'rating': '<p class="star-rating Four"><i class="icon-star"></i></p>',
        'image': '<img src="../../media/cache/aa/bb/cover.jpg" alt="Minimal Book" />',
        'description': '<div id="product_description" class="sub-header"><h2>Product Description</h2></div>'
                       '<p>A short description.</p>',
        'category_crumb': '\n    <li><a href="../category/books/poetry_23/index.html">Poetry</a></li>',
    }
    parts.update(changes)
    table = MINIMAL_ROWS if rows is None else rows
    parts['rows'] = '\n'.join(f'<tr><th>{key}</th><td>{value}</td></tr>' for key, value in table.items())
    return read_html('book_minimal.html').format(**parts)


def parse(run_in_browser: Callable[..., Any], html: str, url: str = MINIMAL_URL, status: int = 200) -> Book:
    """
    Parse the book page `html` served at `url` with the given HTTP status
    Разбирает страницу книги `html`, отданную по `url` с заданным HTTP-статусом
    """
    return run_in_browser(lambda page: parse_book_page(page, url), {url: (status, html)})


# ---------------------------------------------------------------------------------------------------------------------
# A saved real page of the site / Сохранённая настоящая страница сайта
# ---------------------------------------------------------------------------------------------------------------------

def test_real_book_page_is_parsed_into_a_complete_book(run_in_browser: Callable[..., Any]) -> None:
    """
    Test the JavaScript and the selectors on a real, unchanged page of the site (a light in the attic)
    Проверяет JavaScript и селекторы на настоящей, неизменённой странице сайта (книга «A Light in the Attic»)
    """
    book = parse(run_in_browser, read_html('book_real.html'), REAL_BOOK_URL)

    assert book.title == 'A Light in the Attic'
    assert book.category == 'Poetry'
    assert (book.price, book.currency, book.rating, book.available) == (Decimal('51.77'), 'GBP', 3, 22)
    assert (book.price_excl_tax, book.price_incl_tax, book.tax) == (Decimal('51.77'), Decimal('51.77'), Decimal('0.00'))
    assert (book.upc, book.product_type, book.reviews_count) == ('a897fe39b1053632', 'Books', 0)
    assert book.image_url == f'{SITE}/media/cache/fe/72/fe72f0532301ec28892ae79a629a293c.jpg'
    assert book.description.startswith("It's hard to imagine a world without A Light in the Attic.")
    assert book.extra_info == {}
    assert book.url == REAL_BOOK_URL


def test_real_listing_page_gives_the_book_links_and_the_end_of_the_listing(
        run_in_browser: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test the `.image_container a` and `.next a` selectors on a real listing page: all links, resolved to
    absolute urls, and the crawl ends at the last page
    Проверяет селекторы `.image_container a` и `.next a` на настоящей странице листинга: все ссылки, приведённые к
    абсолютным url, а обход заканчивается на последней странице
    """
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', None)

    result = run_in_browser(lambda page: crawl_listing(page, REAL_LISTING_URL, 'Poetry'),
                            {REAL_LISTING_URL: (200, read_html('listing_real.html'))})

    assert (result.complete, result.pages_read, len(result.urls)) == (True, 1, 19)
    assert result.urls[0] == f'{SITE}/catalogue/a-light-in-the-attic_1000/index.html'
    assert all(url.startswith(f'{SITE}/catalogue/') and url.endswith('/index.html') for url in result.urls)


def test_real_sidebar_gives_the_categories(run_in_browser: Callable[..., Any]) -> None:
    """
    Test the `.side_categories` selector on a real page: the categories of the site without "Books" itself
    Проверяет селектор `.side_categories` на настоящей странице: категории сайта без самой «Books»
    """
    found = run_in_browser(lambda page: get_categories(page, REAL_LISTING_URL),
                           {REAL_LISTING_URL: (200, read_html('listing_real.html'))})

    names = [category.name for category in found]
    assert len(found) == 50 and 'Books' not in names
    assert names[0] == 'Travel' and 'Poetry' in names
    poetry = next(category for category in found if category.name == 'Poetry')
    assert poetry.url == REAL_LISTING_URL


# ---------------------------------------------------------------------------------------------------------------------
# Small variants for the border cases / Небольшие варианты для граничных случаев
# ---------------------------------------------------------------------------------------------------------------------

def test_minimal_book_page_is_parsed(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that the small page, built like the real one, gives the expected book (the base of the variants)
    Проверяет, что небольшая страница, собранная как настоящая, даёт ожидаемую книгу (основа вариантов)
    """
    book = parse(run_in_browser, render_book())

    assert (book.title, book.category, book.price, book.rating, book.available) == (
        'Minimal Book', 'Poetry', Decimal('10.00'), 4, 5)
    assert (book.price_incl_tax, book.tax, book.reviews_count) == (Decimal('12.00'), Decimal('2.00'), 3)
    assert book.image_url == 'https://example.test/media/cache/aa/bb/cover.jpg'
    assert book.description == 'A short description.'


def test_book_without_a_description_has_an_empty_one(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a page with no description block is still a valid book
    Проверяет, что страница без блока описания остаётся корректной книгой
    """
    book = parse(run_in_browser, render_book(description=''))

    assert book.description == ''


def test_book_without_an_image_has_no_image_url(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a missing cover gives None, not an error
    Проверяет, что отсутствие обложки даёт None, а не ошибку
    """
    book = parse(run_in_browser, render_book(image=''))

    assert book.image_url is None


def test_book_without_the_category_crumb_takes_the_crumb_before_the_title(
        run_in_browser: Callable[..., Any]) -> None:
    """
    Test that the category is the crumb before the title: with Home / Books / <title> it is "Books"
    Проверяет, что категория - это крошка перед заголовком: при Home / Books / <title> это «Books»
    """
    book = parse(run_in_browser, render_book(category_crumb=''))

    assert book.category == 'Books'


def test_extra_row_of_the_table_is_kept_in_extra_info(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a row the code does not know yet is not lost
    Проверяет, что строка, которую код ещё не знает, не теряется
    """
    book = parse(run_in_browser, render_book(rows={**MINIMAL_ROWS, 'Publisher': 'Harper'}))

    assert book.extra_info == {'Publisher': 'Harper'}


def test_book_without_a_rating_is_a_permanent_error(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a page with no star rating is unexpected data (a repeat would read the same page)
    Проверяет, что страница без звёздного рейтинга - неожиданные данные (повтор прочитал бы ту же страницу)
    """
    with pytest.raises(PermanentScrapeError, match='Unexpected page data'):
        parse(run_in_browser, render_book(rating=''))


def test_book_with_another_currency_in_the_table_is_a_permanent_error(
        run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a price in pounds with a table in dollars is not saved with a guessed currency
    Проверяет, что цена в фунтах с таблицей в долларах не сохраняется с угаданной валютой
    """
    with pytest.raises(PermanentScrapeError, match='currency'):
        parse(run_in_browser, render_book(rows={**MINIMAL_ROWS, 'Price (excl. tax)': '$10.00',
                                              'Price (incl. tax)': '$12.00', 'Tax': '$2.00'}))


def test_book_with_a_missing_table_row_is_a_permanent_error(run_in_browser: Callable[..., Any]) -> None:
    """
    Test that a table without the availability row is unexpected data
    Проверяет, что таблица без строки наличия - неожиданные данные
    """
    rows = {key: value for key, value in MINIMAL_ROWS.items() if key != 'Availability'}

    with pytest.raises(PermanentScrapeError, match='Availability'):
        parse(run_in_browser, render_book(rows=rows))


@pytest.mark.parametrize('status, error', [(404, PermanentScrapeError), (410, PermanentScrapeError),
                                           (429, TemporaryScrapeError), (503, TemporaryScrapeError)])
def test_http_errors_are_classified_by_a_real_browser_response(
        run_in_browser: Callable[..., Any], status: int, error: type[Exception]) -> None:
    """
    Test that the status of a real response reaches `check_response_status`: 404 is not retried, 503 is
    Проверяет, что статус настоящего ответа доходит до `check_response_status`: 404 не повторяется, 503 повторяется
    """
    with pytest.raises(error, match=f'HTTP {status}'):
        parse(run_in_browser, 'error page', status=status)


def listing_html(urls: list[str], next_href: str | None = None) -> str:
    """
    A small listing page: the book links and an optional "next" link
    Небольшая страница листинга: ссылки на книги и необязательная ссылка «next»
    """
    books = ''.join(f'<article><div class="image_container"><a href="{url}">cover</a></div></article>' for url in urls)
    pager = f'<ul class="pager"><li class="next"><a href="{next_href}">next</a></li></ul>' if next_href else ''
    return f'<html><body><section>{books}</section>{pager}</body></html>'


def test_listing_is_followed_through_the_next_links(
        run_in_browser: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test the pagination in a real browser: a relative "next" link is resolved against the current page
    Проверяет пагинацию в настоящем браузере: относительная ссылка «next» разрешается относительно текущей страницы
    """
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', None)
    base = 'https://example.test/catalogue/category/books/travel_2'
    pages = {
        f'{base}/index.html': (200, listing_html(['../../../b-1/index.html', '../../../b-2/index.html'],
                                                 'page-2.html')),
        f'{base}/page-2.html': (200, listing_html(['../../../b-3/index.html'], 'page-3.html')),
        f'{base}/page-3.html': (200, listing_html(['../../../b-4/index.html'])),
    }

    result = run_in_browser(lambda page: crawl_listing(page, f'{base}/index.html'), pages)

    assert result.complete and result.pages_read == 3
    assert result.urls == [f'https://example.test/catalogue/b-{number}/index.html' for number in (1, 2, 3, 4)]


def test_listing_stops_at_the_page_limit(run_in_browser: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that MAX_PAGE_PER_CATEGORY ends the crawl before the last page
    Проверяет, что MAX_PAGE_PER_CATEGORY завершает обход до последней страницы
    """
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', 1)
    first = 'https://example.test/c/index.html'
    pages = {first: (200, listing_html(['b-1'], 'page-2.html')),
             'https://example.test/c/page-2.html': (200, listing_html(['b-2']))}

    result = run_in_browser(lambda page: crawl_listing(page, first), pages)

    assert result.complete and result.pages_read == 1
    assert result.urls == ['https://example.test/c/b-1']
