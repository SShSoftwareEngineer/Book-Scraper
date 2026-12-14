"""
Unit tests of the parser logic on a fake Playwright page (no browser): the classification of the page errors, the
retries, the pagination of a listing, the categories and the dispatch of the crawl mode. The JavaScript and the
selectors are checked on real HTML by the integration tests.
Unit-тесты логики парсера на поддельной странице Playwright (без браузера): классификация ошибок страницы, повторы,
пагинация листинга, категории и выбор режима обхода. JavaScript и селекторы проверяются на реальном HTML
интеграционными тестами.
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from types import SimpleNamespace
from typing import Any

import pytest

from book_scraper import parsers
from book_scraper.config import ScraperSettings
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError
from book_scraper.models import Category, ListingResult
from book_scraper.parsers import (check_response_status, crawl_categories, crawl_listing, fetch_book_raw,
                                  get_categories, load_listing_page, parse_book_page, select_categories)

SITE = 'https://example.test'
BOOK_URL = f'{SITE}/catalogue/a-light-in-the-attic_1000/index.html'


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """
    Run a coroutine to the end (the tests are plain functions, no pytest-asyncio)
    Выполняет корутину до конца (тесты - обычные функции, без pytest-asyncio)
    """
    return asyncio.run(coroutine)


class FakeLocator:
    """
    Locator of the fake page: knows the three queries the parser makes
    Локатор поддельной страницы: знает три запроса, которые делает парсер
    """

    def __init__(self, page: 'FakePage', selector: str) -> None:
        """
        Remember the page and the CSS selector that was asked for
        Запоминает страницу и запрошенный CSS-селектор
        """
        self.page = page
        self.selector = selector

    async def evaluate_all(self, _script: str) -> list[Any]:
        """
        The book links of the current listing page, or the [name, href] pairs of the sidebar
        Ссылки на книги текущей страницы листинга или пары [имя, href] боковой панели
        """
        if self.selector == parsers.selectors.categories:
            return [[name, href] for name, href in self.page.categories]
        return list(self.page.listing[self.page.url]['urls'])

    async def count(self) -> int:
        """
        1 if the current listing page has a "next" link, else 0
        1, если на текущей странице листинга есть ссылка "next", иначе 0
        """
        return 1 if self.page.listing.get(self.page.url, {}).get('next') else 0

    @property
    def first(self) -> SimpleNamespace:
        """
        The first match: it only knows the href of the "next" link
        Первое совпадение: оно знает только href ссылки "next"
        """
        page = self.page

        async def get_attribute(_name: str) -> str | None:
            """
            The href of the "next" link of the current listing page
            href ссылки "next" текущей страницы листинга
            """
            return page.listing[page.url]['next']

        return SimpleNamespace(get_attribute=get_attribute)


class FakePage:
    """
    Fake Playwright page: `outcomes` maps a url to what `goto` does on each visit (an HTTP status, None for "no
    response" or an exception to raise); the last outcome repeats. `listing` maps a url to the book links of that
    listing page and its "next" href.
    Поддельная страница Playwright: `outcomes` сопоставляет url с тем, что делает `goto` при каждом визите (HTTP-статус,
    None - "нет ответа" или исключение); последний исход повторяется. `listing` сопоставляет url со ссылками на книги
    этой страницы листинга и её href "next".
    """

    def __init__(self, outcomes: dict[str, Any] | None = None, listing: dict[str, Any] | None = None,
                 categories: Iterable[tuple[str, str]] = (), raw: dict[str, Any] | None = None) -> None:
        """
        Store the scripted site. A url without an outcome answers 200.
        Запоминает сценарий сайта. Url без исхода отвечает 200.
        """
        self.outcomes = {url: list(value) if isinstance(value, list) else [value]
                         for url, value in (outcomes or {}).items()}
        self.listing = listing or {}
        self.categories = list(categories)
        self.raw = raw
        self.url = ''
        self.visits: list[str] = []
        self.evaluated = 0

    async def goto(self, url: str, timeout: float | None = None,
                   wait_until: str | None = None) -> SimpleNamespace | None:
        """
        Visit the url: raise, return no response, or return a response with the scripted status
        Заходит на url: бросает исключение, возвращает "нет ответа" или ответ с заданным статусом
        """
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

    async def evaluate(self, _script: str, _selectors: Any) -> dict[str, Any] | None:
        """
        The raw fields of the book page (what the JavaScript of the real browser would return)
        Сырые поля страницы книги (то, что вернул бы JavaScript настоящего браузера)
        """
        self.evaluated += 1
        return self.raw

    def locator(self, selector: str) -> FakeLocator:
        """
        A locator for the given selector
        Локатор для заданного селектора
        """
        return FakeLocator(self, selector)


@pytest.fixture(autouse=True)
def no_retry_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Do not sleep between the attempts to load a page
    Не спит между попытками загрузить страницу
    """
    monkeypatch.setattr(parsers, 'RETRY_PAUSE', 0)


@pytest.fixture(name='settings')
def fixture_settings(monkeypatch: pytest.MonkeyPatch) -> ScraperSettings:
    """
    Set the crawl settings used by the listing tests: 2 retries, no page limit, one site
    Задаёт настройки обхода для тестов листинга: 2 повтора, без лимита страниц, один сайт

    Returns:
        The patched `parsers.scraper_settings` object
    """
    monkeypatch.setattr(parsers.scraper_settings, 'max_retries', 2)
    monkeypatch.setattr(parsers.scraper_settings, 'max_pages', None)
    monkeypatch.setattr(parsers.scraper_settings, 'base_url', f'{SITE}/index.html')
    monkeypatch.setattr(parsers.scraper_settings, 'categories', [])
    return parsers.scraper_settings


def listing_pages(count: int, per_page: int = 2, prefix: str = 'p') -> dict[str, dict[str, Any]]:
    """
    A listing of `count` pages: page 1 is `{SITE}/{prefix}-1.html`, every page links to the next one
    Листинг из `count` страниц: страница 1 - `{SITE}/{prefix}-1.html`, каждая страница ссылается на следующую
    """
    pages = {}
    for number in range(1, count + 1):
        pages[f'{SITE}/{prefix}-{number}.html'] = {
            'urls': [f'{SITE}/{prefix}/book-{number}-{index}' for index in range(per_page)],
            'next': f'{prefix}-{number + 1}.html' if number < count else None,
        }
    return pages


# ---------------------------------------------------------------------------------------------------------------------
# check_response_status: classification of the page status / классификация статуса страницы
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('status', [200, 201, 204, 299])
def test_check_response_status_accepts_2xx(status: int) -> None:
    """
    Test that every 2xx status is a success.
    Проверяет, что любой статус 2xx - успех.
    """
    check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [400, 401, 403, 404, 410, 451])
def test_check_response_status_treats_client_errors_as_permanent(status: int) -> None:
    """
    Test that a 4xx error will not change on a repeat, so it is permanent (not retried).
    Проверяет, что ошибка 4xx не изменится при повторе, поэтому она постоянная (не повторяется).
    """
    with pytest.raises(PermanentScrapeError, match=f'HTTP {status}'):
        check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [408, 429, 500, 502, 503, 504])
def test_check_response_status_treats_timeouts_rate_limits_and_server_errors_as_temporary(status: int) -> None:
    """
    Test that 408, 429 and 5xx may go away on their own, so they are temporary (retried).
    Проверяет, что 408, 429 и 5xx могут пройти сами, поэтому они временные (повторяются).
    """
    with pytest.raises(TemporaryScrapeError, match=f'HTTP {status}'):
        check_response_status(status, BOOK_URL)


@pytest.mark.parametrize('status', [100, 301, 304])
def test_check_response_status_retries_the_unknown_statuses(status: int) -> None:
    """
    Test that a status outside 2xx / 4xx / 5xx is not treated as final.
    Проверяет, что статус вне 2xx / 4xx / 5xx не считается окончательным.
    """
    with pytest.raises(TemporaryScrapeError):
        check_response_status(status, BOOK_URL)


def test_check_response_status_treats_no_response_as_temporary() -> None:
    """
    Test that a missing response is temporary and names the url.
    Проверяет, что отсутствие ответа - временная ошибка, в сообщении которой есть url.
    """
    with pytest.raises(TemporaryScrapeError, match='No response: ' + BOOK_URL):
        check_response_status(None, BOOK_URL)


# ---------------------------------------------------------------------------------------------------------------------
# fetch_book_raw, parse_book_page: reading and normalizing a book page / чтение и нормализация страницы книги
# ---------------------------------------------------------------------------------------------------------------------

def test_fetch_book_raw_returns_what_the_browser_extracted(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that the page is opened once and the raw values of the single extraction call are returned.
    Проверяет, что страница открывается один раз и возвращаются сырые значения единственного вызова извлечения.
    """
    page: Any = FakePage(raw=make_raw())

    assert run(fetch_book_raw(page, BOOK_URL)) == make_raw()
    assert page.visits == [BOOK_URL]
    assert page.evaluated == 1


@pytest.mark.parametrize('outcome, error', [(404, PermanentScrapeError), (503, TemporaryScrapeError),
                                            (None, TemporaryScrapeError)])
def test_fetch_book_raw_does_not_extract_from_a_failed_page(outcome: int | None, error: type[Exception],
                                                            make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that a bad response raises the matching error before anything is read from the page.
    Проверяет, что плохой ответ вызывает подходящую ошибку до того, как со страницы что-либо прочитано.
    """
    page: Any = FakePage(outcomes={BOOK_URL: outcome}, raw=make_raw())

    with pytest.raises(error):
        run(fetch_book_raw(page, BOOK_URL))

    assert page.evaluated == 0


def test_parse_book_page_builds_a_normalized_book(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test the whole path: the status check, the raw values and the normalization to a Book.
    Проверяет весь путь: проверку статуса, сырые значения и нормализацию в Book.
    """
    page: Any = FakePage(raw=make_raw())

    book = run(parse_book_page(page, BOOK_URL))

    assert (book.title, book.category, book.rating, book.available) == ('A Light in the Attic', 'Poetry', 3, 22)
    assert str(book.price) == '51.77' and book.currency == 'GBP'
    assert book.image_url == f'{SITE}/media/cache/fe/72/image.jpg'
    assert book.url == BOOK_URL


def test_parse_book_page_treats_unexpected_page_data_as_permanent(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that a page whose values cannot be normalized (e.g. a new rating word) is not retried: a repeat would
    read the same data. The reason of the problem stays in the message.
    Проверяет, что страница, значения которой нельзя нормализовать (например, новое слово рейтинга), не повторяется:
    повтор прочитал бы те же данные. Причина проблемы остаётся в сообщении.
    """
    page: Any = FakePage(raw=make_raw(rating_class='star-rating Zero'))

    with pytest.raises(PermanentScrapeError, match='Unexpected page data: .*Unknown rating'):
        run(parse_book_page(page, BOOK_URL))


def test_parse_book_page_passes_the_page_errors_on(make_raw: Callable[..., dict[str, Any]]) -> None:
    """
    Test that the classification of the page status reaches the caller (the task decides on retries).
    Проверяет, что классификация статуса страницы доходит до вызывающего кода (о повторах решает задача).
    """
    not_found: Any = FakePage(outcomes={BOOK_URL: 404}, raw=make_raw())
    server_error: Any = FakePage(outcomes={BOOK_URL: 500}, raw=make_raw())

    with pytest.raises(PermanentScrapeError):
        run(parse_book_page(not_found, BOOK_URL))
    with pytest.raises(TemporaryScrapeError):
        run(parse_book_page(server_error, BOOK_URL))


# ---------------------------------------------------------------------------------------------------------------------
# load_listing_page: loading a listing page with retries / загрузка страницы листинга с повторами
# ---------------------------------------------------------------------------------------------------------------------

def test_load_listing_page_loads_a_good_page_once() -> None:
    """
    Test that a page that loads is visited exactly once.
    Проверяет, что страница, которая загружается, посещается ровно один раз.
    """
    page: Any = FakePage()

    run(load_listing_page(page, f'{SITE}/p-1.html', retries=3))

    assert page.visits == [f'{SITE}/p-1.html']


def test_load_listing_page_retries_a_temporary_failure_until_it_works() -> None:
    """
    Test that 503, a missing response and a network error are retried within the allowed attempts.
    Проверяет, что 503, отсутствие ответа и сетевая ошибка повторяются в пределах разрешённых попыток.
    """
    url = f'{SITE}/p-1.html'
    page: Any = FakePage(outcomes={url: [503, None, TimeoutError('slow'), 200]})

    run(load_listing_page(page, url, retries=3))

    assert page.visits == [url] * 4


def test_load_listing_page_does_not_retry_a_permanent_failure() -> None:
    """
    Test that a 404 is raised at once, without a second attempt.
    Проверяет, что 404 вызывает ошибку сразу, без второй попытки.
    """
    url = f'{SITE}/p-1.html'
    page: Any = FakePage(outcomes={url: 404})

    with pytest.raises(PermanentScrapeError):
        run(load_listing_page(page, url, retries=3))

    assert page.visits == [url]


def test_load_listing_page_raises_the_last_error_when_the_attempts_run_out() -> None:
    """
    Test that `retries` extra attempts are made (retries + 1 in total) and then the last error is raised.
    Проверяет, что делается `retries` дополнительных попыток (всего retries + 1), после чего бросается последняя ошибка.
    """
    url = f'{SITE}/p-1.html'
    page: Any = FakePage(outcomes={url: [500, 502, 503]})

    with pytest.raises(TemporaryScrapeError, match='HTTP 503'):
        run(load_listing_page(page, url, retries=2))

    assert len(page.visits) == 3


# ---------------------------------------------------------------------------------------------------------------------
# crawl_listing: following the pagination / обход пагинации
# ---------------------------------------------------------------------------------------------------------------------

def test_crawl_listing_follows_the_next_links_to_the_last_page(settings: ScraperSettings) -> None:
    """
    Test that all pages are read in order when there is no page limit, and the relative links are resolved.
    Проверяет, что без лимита страниц читаются все страницы по порядку, а относительные ссылки разрешаются.
    """
    page: Any = FakePage(listing=listing_pages(3))
    assert settings.max_pages is None

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert page.visits == [f'{SITE}/p-1.html', f'{SITE}/p-2.html', f'{SITE}/p-3.html']
    assert len(result.urls) == 6
    assert (result.complete, result.pages_read, result.error, result.name) == (True, 3, None, None)


def test_crawl_listing_stops_at_the_page_limit(settings: ScraperSettings) -> None:
    """
    Test that MAX_PAGE_PER_CATEGORY limits the pages read and the crawl is still complete.
    Проверяет, что MAX_PAGE_PER_CATEGORY ограничивает число прочитанных страниц, а обход остаётся полным.
    """
    settings.max_pages = 2
    page: Any = FakePage(listing=listing_pages(5))

    result = run(crawl_listing(page, f'{SITE}/p-1.html', name='Poetry'))

    assert len(page.visits) == 2
    assert (result.complete, result.pages_read, len(result.urls), result.name) == (True, 2, 4, 'Poetry')


def test_crawl_listing_keeps_the_urls_read_before_a_temporary_failure(settings: ScraperSettings) -> None:
    """
    Test the partial result: page 2 fails after all attempts, the urls of page 1 are kept and the stop is
    described.
    Проверяет частичный результат: страница 2 не загрузилась после всех попыток, url страницы 1 сохранены, а остановка
    описана.
    """
    page: Any = FakePage(listing=listing_pages(3), outcomes={f'{SITE}/p-2.html': 503})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert result.complete is False
    assert (result.pages_read, result.stopped_at_page, result.failed_url) == (1, 2, f'{SITE}/p-2.html')
    assert result.attempts == settings.max_retries + 1
    assert result.error is not None and result.error.startswith('TemporaryScrapeError: HTTP 503')
    assert len(result.urls) == 2
    assert page.visits.count(f'{SITE}/p-2.html') == 3


def test_crawl_listing_stops_at_once_on_a_permanent_failure(settings: ScraperSettings) -> None:
    """
    Test that a 404 page is tried once (attempts = 1), not retried.
    Проверяет, что страница с 404 пробуется один раз (attempts = 1) и не повторяется.
    """
    page: Any = FakePage(listing=listing_pages(3), outcomes={f'{SITE}/p-2.html': 404})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert (result.complete, result.attempts, result.stopped_at_page) == (False, 1, 2)
    assert page.visits.count(f'{SITE}/p-2.html') == 1
    assert settings.max_retries > 0


def test_crawl_listing_reports_a_failed_first_page_with_no_urls(settings: ScraperSettings) -> None:
    """
    Test that nothing was read: no urls, no pages, stopped at page 1.
    Проверяет, что ничего не прочитано: нет url, нет страниц, остановка на странице 1.
    """
    page: Any = FakePage(listing=listing_pages(2), outcomes={f'{SITE}/p-1.html': ConnectionError('down')})

    result = run(crawl_listing(page, f'{SITE}/p-1.html'))

    assert (result.complete, result.pages_read, result.stopped_at_page, result.urls) == (False, 0, 1, [])
    assert result.error == 'ConnectionError: down'
    assert result.attempts == settings.max_retries + 1


# ---------------------------------------------------------------------------------------------------------------------
# categories: the sidebar and the choice of categories / боковая панель и выбор категорий
# ---------------------------------------------------------------------------------------------------------------------

CATEGORIES = [Category(name='Travel', url=f'{SITE}/travel/index.html'),
              Category(name='Poetry', url=f'{SITE}/poetry/index.html'),
              Category(name='Sequential Art', url=f'{SITE}/art/index.html')]


def test_select_categories_returns_everything_when_nothing_was_asked() -> None:
    """
    Test that an empty wanted list means all categories and nothing unknown.
    Проверяет, что пустой список нужных означает все категории и ни одной неизвестной.
    """
    assert select_categories(CATEGORIES, []) == (CATEGORIES, [])


def test_select_categories_ignores_the_case_and_keeps_the_sidebar_order() -> None:
    """
    Test that names are matched without case and the result follows the sidebar, not the request.
    Проверяет, что имена сравниваются без учёта регистра, а результат идёт в порядке боковой панели, а не запроса.
    """
    selected, unknown = select_categories(CATEGORIES, ['sequential art', 'TRAVEL'])

    assert [category.name for category in selected] == ['Travel', 'Sequential Art']
    assert unknown == []


def test_select_categories_reports_unknown_names_as_the_user_wrote_them() -> None:
    """
    Test that a name missing from the site is returned in its original spelling.
    Проверяет, что имя, которого нет на сайте, возвращается в исходном написании.
    """
    selected, unknown = select_categories(CATEGORIES, ['Poetry', 'Cooking Books'])

    assert [category.name for category in selected] == ['Poetry']
    assert unknown == ['Cooking Books']


def test_get_categories_reads_the_sidebar_in_order(settings: ScraperSettings) -> None:
    """
    Test that the sidebar becomes Category objects and an empty sidebar an empty list.
    Проверяет, что боковая панель превращается в объекты Category, а пустая панель - в пустой список.
    """
    page: Any = FakePage(categories=[('Travel', f'{SITE}/travel/index.html'), ('Poetry', f'{SITE}/poetry/index.html')])

    found = run(get_categories(page, settings.base_url))

    empty: Any = FakePage()

    assert found == CATEGORIES[:2]
    assert run(get_categories(empty, settings.base_url)) == []


def category_site(**extra: Any) -> Any:
    """
    A site with two categories of two listing pages each
    Сайт с двумя категориями по две страницы листинга в каждой
    """
    listing = {**listing_pages(2, prefix='travel'), **listing_pages(2, prefix='poetry')}
    return FakePage(listing=listing, categories=[('Travel', f'{SITE}/travel-1.html'),
                                                 ('Poetry', f'{SITE}/poetry-1.html')], **extra)


def test_crawl_categories_crawls_the_wanted_ones_and_reports_the_unknown(settings: ScraperSettings) -> None:
    """
    Test that the selected category is crawled and a requested one that does not exist is an incomplete result
    that names the available categories.
    Проверяет, что выбранная категория обходится, а запрошенная несуществующая даёт неполный результат с перечнем
    доступных категорий.
    """
    settings.categories = ['poetry', 'Cooking']
    page = category_site()

    results = run(crawl_categories(page))

    assert [result.name for result in results] == ['Poetry', 'Cooking']
    assert results[0].complete and len(results[0].urls) == 4
    assert results[1].complete is False and results[1].start_url is None
    assert results[1].error == 'Category not found on the site. Available categories: Travel, Poetry'


def test_crawl_categories_goes_on_after_a_failed_category(settings: ScraperSettings) -> None:
    """
    Test that one category that fails does not stop the next one.
    Проверяет, что одна упавшая категория не останавливает следующую.
    """
    page = category_site(outcomes={f'{SITE}/travel-1.html': 404})

    results = run(crawl_categories(page))

    assert [(result.name, result.complete) for result in results] == [('Travel', False), ('Poetry', True)]
    assert settings.categories == []


def test_crawl_categories_falls_back_to_one_listing_when_the_site_has_no_categories(
        settings: ScraperSettings, caplog: pytest.LogCaptureFixture) -> None:
    """
    Test the fallback: no categories in the sidebar means a crawl of the single listing at BASE_URL.
    Проверяет запасной вариант: нет категорий в боковой панели - обход одного листинга по BASE_URL.
    """
    page: Any = FakePage(listing=listing_pages(1, prefix='index'), categories=[])
    settings.base_url = f'{SITE}/index-1.html'

    with caplog.at_level('WARNING'):
        results = run(crawl_categories(page))

    assert [(result.name, result.complete, len(result.urls)) for result in results] == [(None, True, 2)]
    assert 'No categories found' in caplog.text


def test_crawl_categories_lets_the_single_crawl_report_an_unreadable_start_page(settings: ScraperSettings) -> None:
    """
    Test that a start page that cannot be read gives one incomplete listing with the reason.
    Проверяет, что стартовая страница, которую не удалось прочитать, даёт один неполный листинг с причиной.
    """
    settings.base_url = f'{SITE}/index-1.html'
    page: Any = FakePage(outcomes={settings.base_url: 500})

    results = run(crawl_categories(page))

    assert [(result.name, result.complete) for result in results] == [(None, False)]
    assert results[0].error is not None and 'HTTP 500' in results[0].error


# ---------------------------------------------------------------------------------------------------------------------
# book_urls_parser_async: the choice of the crawl by CRAWL_MODE and the closing of the browser
# book_urls_parser_async: выбор обхода по CRAWL_MODE и закрытие браузера
# ---------------------------------------------------------------------------------------------------------------------

class FakeBrowser:
    """
    Fake browser that remembers that it was closed
    Поддельный браузер, который запоминает, что его закрыли
    """

    def __init__(self) -> None:
        """
        Not closed yet
        Ещё не закрыт
        """
        self.closed = False

    async def new_page(self) -> str:
        """
        A page object (the crawls are replaced, so its content does not matter)
        Объект страницы (обходы подменены, поэтому его содержимое не важно)
        """
        return 'page'

    async def close(self) -> None:
        """
        Remember the close
        Запоминает закрытие
        """
        self.closed = True


def install_fake_playwright(monkeypatch: pytest.MonkeyPatch, browser: FakeBrowser) -> None:
    """
    Replace `async_playwright` with a context manager that starts the given fake browser
    Заменяет `async_playwright` менеджером контекста, который запускает заданный поддельный браузер
    """
    async def launch(**_kwargs: Any) -> FakeBrowser:
        """
        Stand-in for `chromium.launch`: give the fake browser
        Замена `chromium.launch`: отдаёт поддельный браузер
        """
        return browser

    class FakeContextManager:
        """
        Stand-in for `async_playwright()`
        Замена `async_playwright()`
        """

        async def __aenter__(self) -> SimpleNamespace:
            """
            Give the object that has `chromium.launch`
            Отдаёт объект с `chromium.launch`
            """
            return SimpleNamespace(chromium=SimpleNamespace(launch=launch))

        async def __aexit__(self, *exc_info: Any) -> bool:
            """
            Do not hide errors
            Не скрывает ошибки
            """
            return False

    monkeypatch.setattr(parsers, 'async_playwright', FakeContextManager)


@pytest.mark.parametrize('mode, expected', [('categories', 'by categories'), ('listing', 'single listing')])
def test_book_urls_parser_async_chooses_the_crawl_by_the_mode(monkeypatch: pytest.MonkeyPatch,
                                                              settings: ScraperSettings, mode: str,
                                                              expected: str) -> None:
    """
    Test that CRAWL_MODE selects the category crawl or the single-listing crawl and the browser is closed.
    Проверяет, что CRAWL_MODE выбирает обход категорий или одного листинга, а браузер закрывается.
    """
    browser = FakeBrowser()
    install_fake_playwright(monkeypatch, browser)

    async def fake_categories(_page: Any) -> list[ListingResult]:
        """
        Stand-in for `crawl_categories`
        Замена `crawl_categories`
        """
        return [ListingResult(name='by categories')]

    async def fake_listing(_page: Any, url: str) -> ListingResult:
        """
        Stand-in for `crawl_listing`: it must get the base url
        Замена `crawl_listing`: она должна получить базовый url
        """
        assert url == settings.base_url
        return ListingResult(name='single listing')

    monkeypatch.setattr(settings, 'crawl_mode', mode)
    monkeypatch.setattr(parsers, 'crawl_categories', fake_categories)
    monkeypatch.setattr(parsers, 'crawl_listing', fake_listing)

    results = run(parsers.book_urls_parser_async())

    assert [result.name for result in results] == [expected]
    assert browser.closed is True


def test_book_urls_parser_async_closes_the_browser_when_the_crawl_fails(monkeypatch: pytest.MonkeyPatch,
                                                                        settings: ScraperSettings) -> None:
    """
    Test that an unexpected error of the crawl still closes the browser and reaches the caller.
    Проверяет, что неожиданная ошибка обхода всё равно закрывает браузер и доходит до вызывающего кода.
    """
    browser = FakeBrowser()
    install_fake_playwright(monkeypatch, browser)

    async def broken_listing(_page: Any, _url: str) -> None:
        """
        Stand-in for `crawl_listing` that fails
        Замена `crawl_listing`, которая падает
        """
        raise RuntimeError('boom')

    monkeypatch.setattr(settings, 'crawl_mode', 'listing')
    monkeypatch.setattr(parsers, 'crawl_listing', broken_listing)

    with pytest.raises(RuntimeError, match='boom'):
        run(parsers.book_urls_parser_async())

    assert browser.closed is True
