"""
Canary test on the real site books.toscrape.com: the parser must still understand its current markup. A failure
here means that the site changed (or the parser broke); an unreachable site only skips the test.
"""

import pytest
from playwright.async_api import Error as PlaywrightError  # pylint: disable=import-error

from book_scraper import parsers
from book_scraper.exceptions import TemporaryScrapeError
from book_scraper.parsers import crawl_listing, get_categories, parse_book_page

START_URL = 'https://books.toscrape.com/index.html'
BOOKS_TO_PARSE = 3


async def read_the_site(page):
    """ Crawl the first listing page, read the sidebar and parse the first books; return the three results. """
    listing = await crawl_listing(page, START_URL)
    categories = await get_categories(page, START_URL)
    books = [await parse_book_page(page, url) for url in listing.urls[:BOOKS_TO_PARSE]]
    return listing, categories, books


def test_the_current_markup_of_the_site_is_understood(run_in_browser, monkeypatch):
    """ Test the whole chain on the live site: the listing links, the categories and the books behind the first
    links (every field is normalized into a valid Book). """
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', 1)

    try:
        listing, categories, books = run_in_browser(read_the_site)
    except (PlaywrightError, TemporaryScrapeError) as err:
        pytest.skip(f'the site is not reachable: {err}')

    if not listing.complete and not listing.urls:
        pytest.skip(f'the site is not reachable: {listing.error}')
    assert listing.complete, listing.error
    assert len(listing.urls) == 20  # the site shows 20 books per page
    assert len(categories) >= 40
    assert len(books) == BOOKS_TO_PARSE
    for book in books:
        assert book.title and book.price > 0 and 1 <= book.rating <= 5 and book.upc
