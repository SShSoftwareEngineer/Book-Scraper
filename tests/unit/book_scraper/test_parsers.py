"""
Unit tests of the parser logic on a fake Playwright page (no browser): the classification of the page errors, the
retries, the pagination of a listing, the categories and the dispatch of the crawl mode. The JavaScript and the
selectors are checked on real HTML by the integration tests.
"""

import asyncio
from types import SimpleNamespace

import pytest

from book_scraper import parsers
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError
from book_scraper.models import Category, ListingResult
from book_scraper.parsers import (check_response_status, crawl_categories, crawl_listing, fetch_book_raw,
                                  get_categories, load_listing_page, parse_book_page, select_categories)

SITE = 'https://example.test'
BOOK_URL = f'{SITE}/catalogue/a-light-in-the-attic_1000/index.html'


def run(coroutine):
    """ Run a coroutine to the end (the tests are plain functions, no pytest-asyncio). """
    return asyncio.run(coroutine)


class FakeLocator:
    """ Locator of the fake page: knows the three queries the parser makes. """

    def __init__(self, page, selector):
        """ Remember the page and the CSS selector that was asked for. """
        self.page = page
        self.selector = selector

    async def evaluate_all(self, _script):
        """ The book links of the current listing page, or the [name, href] pairs of the sidebar. """
        if self.selector == parsers.selectors.categories:
            return [[name, href] for name, href in self.page.categories]
        return list(self.page.listing[self.page.url]['urls'])

    async def count(self):
        """ 1 if the current listing page has a "next" link, else 0. """
        return 1 if self.page.listing.get(self.page.url, {}).get('next') else 0

    @property
    def first(self):
        """ The first match: it only knows the href of the "next" link. """
        page = self.page

        async def get_attribute(_name):
            return page.listing[page.url]['next']

        return SimpleNamespace(get_attribute=get_attribute)


class FakePage:
    """
    Fake Playwright page: `outcomes` maps a url to what `goto` does on each visit (an HTTP status, None for "no
    response" or an exception to raise); the last outcome repeats. `listing` maps a url to the book links of that
    listing page and its "next" href.
    """

    def __init__(self, outcomes=None, listing=None, categories=(), raw=None):
        """ Store the scripted site. A url without an outcome answers 200. """
        self.outcomes = {url: list(value) if isinstance(value, list) else [value]
                         for url, value in (outcomes or {}).items()}
        self.listing = listing or {}
        self.categories = list(categories)
        self.raw = raw
        self.url = ''
        self.visits = []
        self.evaluated = 0

    async def goto(self, url, timeout=None, wait_until=None):
        """ Visit the url: raise, return no response, or return a response with the scripted status. """
        _ = (timeout, wait_until)
        self.visits.append(url)
        outcomes = self.outcomes.get(url, [200])
        outcome = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is None:
            return None
        self.url = url
        return SimpleNamespace(status=outcome)

    async def evaluate(self, _script, _selectors):
        """ The raw fields of the book page (what the JavaScript of the real browser would return). """
        self.evaluated += 1
        return self.raw

    def locator(self, selector):
        """ A locator for the given selector. """
        return FakeLocator(self, selector)


@pytest.fixture(autouse=True)
def no_retry_pause(monkeypatch):
    """ Do not sleep between the attempts to load a page. """
    monkeypatch.setattr(parsers, 'RETRY_PAUSE', 0)


@pytest.fixture(name='settings')
def fixture_settings(monkeypatch):
    """ Set the crawl settings used by the listing tests: 2 retries, no page limit, one site. """
    monkeypatch.setattr(parsers.scraper_settings, 'max_retries', 2)
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', None)
    monkeypatch.setattr(parsers.scraper_settings, 'base_url', f'{SITE}/index.html')
    monkeypatch.setattr(parsers.scraper_settings, 'categories', [])
    return parsers.scraper_settings


def listing_pages(count, per_page=2, prefix='p'):
    """ A listing of `count` pages: page 1 is `{SITE}/{prefix}-1.html`, every page links to the next one. """
    pages = {}
    for number in range(1, count + 1):
        pages[f'{SITE}/{prefix}-{number}.html'] = {
            'urls': [f'{SITE}/{prefix}/book-{number}-{index}' for index in range(per_page)],
            'next': f'{prefix}-{number + 1}.html' if number < count else None,
        }
    return pages


# ---------------------------------------------------------------------------------------------------------------------
# check_response_status
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('status', [200, 201, 204, 299])
def test_check_response_status_accepts_2xx(status):
    """ Test that every 2xx status is a success. """
    check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [400, 401, 403, 404, 410, 451])
def test_check_response_status_treats_client_errors_as_permanent(status):
    """ Test that a 4xx error will not change on a repeat, so it is permanent (not retried). """
    with pytest.raises(PermanentScrapeError, match=f'HTTP {status}'):
        check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [408, 429, 500, 502, 503, 504])
def test_check_response_status_treats_timeouts_rate_limits_and_server_errors_as_temporary(status):
    """ Test that 408, 429 and 5xx may go away on their own, so they are temporary (retried). """
    with pytest.raises(TemporaryScrapeError, match=f'HTTP {status}'):
        check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [100, 301, 304])
def test_check_response_status_retries_the_unknown_statuses(status):
    """ Test that a status outside 2xx / 4xx / 5xx is not treated as final. """
    with pytest.raises(TemporaryScrapeError):
        check_response_status(status, BOOK_URL)


def test_check_response_status_treats_no_response_as_temporary():
    """ Test that a missing response is temporary and names the url. """
    with pytest.raises(TemporaryScrapeError, match='No response: ' + BOOK_URL):
        check_response_status(None, BOOK_URL)


# ---------------------------------------------------------------------------------------------------------------------
# fetch_book_raw, parse_book_page
# ---------------------------------------------------------------------------------------------------------------------

def test_fetch_book_raw_returns_what_the_browser_extracted(make_raw):
    """ Test that the page is opened once and the raw values of the single extraction call are returned. """
    page = FakePage(raw=make_raw())

    assert run(fetch_book_raw(page, BOOK_URL)) == make_raw()
    assert page.visits == [BOOK_URL]
    assert page.evaluated == 1


@pytest.mark.parametrize('outcome, error', [(404, PermanentScrapeError), (503, TemporaryScrapeError),
                                            (None, TemporaryScrapeError)])
def test_fetch_book_raw_does_not_extract_from_a_failed_page(outcome, error, make_raw):
    """ Test that a bad response raises the matching error before anything is read from the page. """
    page = FakePage(outcomes={BOOK_URL: outcome}, raw=make_raw())

    with pytest.raises(error):
        run(fetch_book_raw(page, BOOK_URL))

    assert page.evaluated == 0


def test_parse_book_page_builds_a_normalized_book(make_raw):
    """ Test the whole path: the status check, the raw values and the normalization to a Book. """
    book = run(parse_book_page(FakePage(raw=make_raw()), BOOK_URL))

    assert (book.title, book.category, book.rating, book.available) == ('A Light in the Attic', 'Poetry', 3, 22)
    assert str(book.price) == '51.77' and book.currency == 'GBP'
    assert book.image_url == f'{SITE}/media/cache/fe/72/image.jpg'
    assert book.url == BOOK_URL


def test_parse_book_page_treats_unexpected_page_data_as_permanent(make_raw):
    """ Test that a page whose values cannot be normalized (e.g. a new rating word) is not retried: a repeat would
    read the same data. The reason of the problem stays in the message. """
    page = FakePage(raw=make_raw(rating_class='star-rating Zero'))

    with pytest.raises(PermanentScrapeError, match='Unexpected page data: .*Unknown rating'):
        run(parse_book_page(page, BOOK_URL))


def test_parse_book_page_passes_the_page_errors_on(make_raw):
    """ Test that the classification of the page status reaches the caller (the task decides on retries). """
    with pytest.raises(PermanentScrapeError):
        run(parse_book_page(FakePage(outcomes={BOOK_URL: 404}, raw=make_raw()), BOOK_URL))
    with pytest.raises(TemporaryScrapeError):
        run(parse_book_page(FakePage(outcomes={BOOK_URL: 500}, raw=make_raw()), BOOK_URL))


# ---------------------------------------------------------------------------------------------------------------------
# load_listing_page
# ---------------------------------------------------------------------------------------------------------------------

def test_load_listing_page_loads_a_good_page_once():
    """ Test that a page that loads is visited exactly once. """
    page = FakePage()

    run(load_listing_page(page, f'{SITE}/p-1.html', retries=3))

    assert page.visits == [f'{SITE}/p-1.html']


def test_load_listing_page_retries_a_temporary_failure_until_it_works():
    """ Test that 503, a missing response and a network error are retried within the allowed attempts. """
    url = f'{SITE}/p-1.html'
    page = FakePage(outcomes={url: [503, None, TimeoutError('slow'), 200]})

    run(load_listing_page(page, url, retries=3))

    assert page.visits == [url] * 4


def test_load_listing_page_does_not_retry_a_permanent_failure():
    """ Test that a 404 is raised at once, without a second attempt. """
    url = f'{SITE}/p-1.html'
    page = FakePage(outcomes={url: 404})

    with pytest.raises(PermanentScrapeError):
        run(load_listing_page(page, url, retries=3))

    assert page.visits == [url]


def test_load_listing_page_raises_the_last_error_when_the_attempts_run_out():
    """ Test that `retries` extra attempts are made (retries + 1 in total) and then the last error is raised. """
    url = f'{SITE}/p-1.html'
    page = FakePage(outcomes={url: [500, 502, 503]})

    with pytest.raises(TemporaryScrapeError, match='HTTP 503'):
        run(load_listing_page(page, url, retries=2))

    assert len(page.visits) == 3


# ---------------------------------------------------------------------------------------------------------------------
# crawl_listing
# ---------------------------------------------------------------------------------------------------------------------

def test_crawl_listing_follows_the_next_links_to_the_last_page(settings):
    """ Test that all pages are read in order when there is no page limit, and the relative links are resolved. """
    page = FakePage(listing=listing_pages(3))
    assert settings.max_pages is None

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert page.visits == [f'{SITE}/p-1.html', f'{SITE}/p-2.html', f'{SITE}/p-3.html']
    assert len(result.urls) == 6
    assert (result.complete, result.pages_read, result.error, result.name) == (True, 3, None, None)


def test_crawl_listing_stops_at_the_page_limit(settings):
    """ Test that MAX_PAGE_PER_CATEGORY limits the pages read and the crawl is still complete. """
    settings.max_pages = 2
    page = FakePage(listing=listing_pages(5))

    result = run(crawl_listing(page, f'{SITE}/p-1.html', name='Poetry'))

    assert len(page.visits) == 2
    assert (result.complete, result.pages_read, len(result.urls), result.name) == (True, 2, 4, 'Poetry')


def test_crawl_listing_keeps_the_urls_read_before_a_temporary_failure(settings):
    """ Test the partial result: page 2 fails after all attempts, the urls of page 1 are kept and the stop is
    described. """
    page = FakePage(listing=listing_pages(3), outcomes={f'{SITE}/p-2.html': 503})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert result.complete is False
    assert (result.pages_read, result.stopped_at_page, result.failed_url) == (1, 2, f'{SITE}/p-2.html')
    assert result.attempts == settings.max_retries + 1
    assert result.error is not None and result.error.startswith('TemporaryScrapeError: HTTP 503')
    assert len(result.urls) == 2
    assert page.visits.count(f'{SITE}/p-2.html') == 3


def test_crawl_listing_stops_at_once_on_a_permanent_failure(settings):
    """ Test that a 404 page is tried once (attempts = 1), not retried. """
    page = FakePage(listing=listing_pages(3), outcomes={f'{SITE}/p-2.html': 404})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert (result.complete, result.attempts, result.stopped_at_page) == (False, 1, 2)
    assert page.visits.count(f'{SITE}/p-2.html') == 1
    assert settings.max_retries > 0


def test_crawl_listing_reports_a_failed_first_page_with_no_urls(settings):
    """ Test that nothing was read: no urls, no pages, stopped at page 1. """
    page = FakePage(listing=listing_pages(2), outcomes={f'{SITE}/p-1.html': ConnectionError('down')})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert (result.complete, result.pages_read, result.stopped_at_page, result.urls) == (False, 0, 1, [])
    assert result.error == 'ConnectionError: down'
    assert result.attempts == settings.max_retries + 1


# ---------------------------------------------------------------------------------------------------------------------
# categories
# ---------------------------------------------------------------------------------------------------------------------

CATEGORIES = [Category(name='Travel', url=f'{SITE}/travel/index.html'),
              Category(name='Poetry', url=f'{SITE}/poetry/index.html'),
              Category(name='Sequential Art', url=f'{SITE}/art/index.html')]


def test_select_categories_returns_everything_when_nothing_was_asked():
    """ Test that an empty wanted list means all categories and nothing unknown. """
    assert select_categories(CATEGORIES, []) == (CATEGORIES, [])


def test_select_categories_ignores_the_case_and_keeps_the_sidebar_order():
    """ Test that names are matched without case and the result follows the sidebar, not the request. """
    selected, unknown = select_categories(CATEGORIES, ['sequential art', 'TRAVEL'])

    assert [category.name for category in selected] == ['Travel', 'Sequential Art']
    assert unknown == []


def test_select_categories_reports_unknown_names_as_the_user_wrote_them():
    """ Test that a name missing from the site is returned in its original spelling. """
    selected, unknown = select_categories(CATEGORIES, ['Poetry', 'Cooking Books'])

    assert [category.name for category in selected] == ['Poetry']
    assert unknown == ['Cooking Books']


def test_get_categories_reads_the_sidebar_in_order(settings):
    """ Test that the sidebar becomes Category objects and an empty sidebar an empty list. """
    page = FakePage(categories=[('Travel', f'{SITE}/travel/index.html'), ('Poetry', f'{SITE}/poetry/index.html')])

    found = run(get_categories(page, settings.base_url))

    assert found == CATEGORIES[:2]
    assert run(get_categories(FakePage(), settings.base_url)) == []


def category_site(**extra):
    """ A site with two categories of two listing pages each. """
    listing = {**listing_pages(2, prefix='travel'), **listing_pages(2, prefix='poetry')}
    return FakePage(listing=listing, categories=[('Travel', f'{SITE}/travel-1.html'),
                                                 ('Poetry', f'{SITE}/poetry-1.html')], **extra)


def test_crawl_categories_crawls_the_wanted_ones_and_reports_the_unknown(settings):
    """ Test that the selected category is crawled and a requested one that does not exist is an incomplete result
    that names the available categories. """
    settings.categories = ['poetry', 'Cooking']
    page = category_site()

    results = run(crawl_categories(page))

    assert [result.name for result in results] == ['Poetry', 'Cooking']
    assert results[0].complete and len(results[0].urls) == 4
    assert results[1].complete is False and results[1].start_url is None
    assert results[1].error == 'Category not found on the site. Available categories: Travel, Poetry'


def test_crawl_categories_goes_on_after_a_failed_category(settings):
    """ Test that one category that fails does not stop the next one. """
    page = category_site(outcomes={f'{SITE}/travel-1.html': 404})

    results = run(crawl_categories(page))

    assert [(result.name, result.complete) for result in results] == [('Travel', False), ('Poetry', True)]
    assert settings.categories == []


def test_crawl_categories_falls_back_to_one_listing_when_the_site_has_no_categories(settings, caplog):
    """ Test the fallback: no categories in the sidebar means a crawl of the single listing at BASE_URL. """
    page = FakePage(listing=listing_pages(1, prefix='index'), categories=[])
    settings.base_url = f'{SITE}/index-1.html'

    with caplog.at_level('WARNING'):
        results = run(crawl_categories(page))

    assert [(result.name, result.complete, len(result.urls)) for result in results] == [(None, True, 2)]
    assert 'No categories found' in caplog.text


def test_crawl_categories_lets_the_single_crawl_report_an_unreadable_start_page(settings):
    """ Test that a start page that cannot be read gives one incomplete listing with the reason. """
    settings.base_url = f'{SITE}/index-1.html'
    page = FakePage(outcomes={settings.base_url: 500})

    results = run(crawl_categories(page))

    assert [(result.name, result.complete) for result in results] == [(None, False)]
    assert results[0].error is not None and 'HTTP 500' in results[0].error


# ---------------------------------------------------------------------------------------------------------------------
# book_urls_parser_async: the choice of the crawl by CRAWL_MODE and the closing of the browser
# ---------------------------------------------------------------------------------------------------------------------

class FakeBrowser:
    """ Fake browser that remembers that it was closed. """

    def __init__(self):
        """ Not closed yet. """
        self.closed = False

    async def new_page(self):
        """ A page object (the crawls are replaced, so its content does not matter). """
        return 'page'

    async def close(self):
        """ Remember the close. """
        self.closed = True


def install_fake_playwright(monkeypatch, browser):
    """ Replace `async_playwright` with a context manager that starts the given fake browser. """
    async def launch(**_kwargs):
        return browser

    class FakeContextManager:
        """ Stand-in for `async_playwright()`. """

        async def __aenter__(self):
            """ Give the object that has `chromium.launch`. """
            return SimpleNamespace(chromium=SimpleNamespace(launch=launch))

        async def __aexit__(self, *exc_info):
            """ Do not hide errors. """
            return False

    monkeypatch.setattr(parsers, 'async_playwright', FakeContextManager)


@pytest.mark.parametrize('mode, expected', [('categories', 'by categories'), ('listing', 'single listing')])
def test_book_urls_parser_async_chooses_the_crawl_by_the_mode(monkeypatch, settings, mode, expected):
    """ Test that CRAWL_MODE selects the category crawl or the single-listing crawl and the browser is closed. """
    browser = FakeBrowser()
    install_fake_playwright(monkeypatch, browser)

    async def fake_categories(_page):
        return [ListingResult(name='by categories')]

    async def fake_listing(_page, url):
        assert url == settings.base_url
        return ListingResult(name='single listing')

    monkeypatch.setattr(settings, 'crawl_mode', mode)
    monkeypatch.setattr(parsers, 'crawl_categories', fake_categories)
    monkeypatch.setattr(parsers, 'crawl_listing', fake_listing)

    results = run(parsers.book_urls_parser_async())

    assert [result.name for result in results] == [expected]
    assert browser.closed is True


def test_book_urls_parser_async_closes_the_browser_when_the_crawl_fails(monkeypatch, settings):
    """ Test that an unexpected error of the crawl still closes the browser and reaches the caller. """
    browser = FakeBrowser()
    install_fake_playwright(monkeypatch, browser)

    async def broken_listing(_page, _url):
        raise RuntimeError('boom')

    monkeypatch.setattr(settings, 'crawl_mode', 'listing')
    monkeypatch.setattr(parsers, 'crawl_listing', broken_listing)

    with pytest.raises(RuntimeError, match='boom'):
        run(parsers.book_urls_parser_async())

    assert browser.closed is True
