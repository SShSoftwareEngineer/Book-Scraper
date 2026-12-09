"""
The module contains HTML parsing functions - both sync and async versions

book_urls_parser() -> list[ListingResult]: function for extracting book URLs using Playwright, by categories or
   from a single listing (CRAWL_MODE); a failed page stops only its own listing, the collected URLs and the reason
   are returned.
parse_book_page(page, url: str, worker_id: str) -> Book | None: function for parsing single book details using
   Playwright, given a page object, book URL, and worker ID for logging purposes.
"""

import asyncio
import http
import logging
from dataclasses import asdict
from urllib.parse import urljoin
from playwright.async_api import Page, async_playwright  # pylint: disable=import-error
from book_scraper.config import scraper_settings, selectors
from book_scraper.models import Book, Category, ListingResult, parse_available, parse_price, parse_rating

logger = logging.getLogger(__name__)

# Pause between attempts to load a listing page, sec.
# Пауза между попытками загрузить страницу листинга, сек.
RETRY_PAUSE = 1.0


# JS executed inside the browser: collects all raw book fields in ONE call instead of ~20 locator round trips.
# JS, выполняемый в браузере: собирает все сырые поля книги за ОДИН вызов вместо ~20 обращений через locator.
EXTRACT_BOOK_JS = """
(sel) => {
    const text = (el) => (el ? el.innerText : '');
    const ratingEl = document.querySelector(sel.rating);
    const imageEl = document.querySelector(sel.image_url);
    const crumbs = Array.from(document.querySelectorAll(sel.category));
    const productInfo = {};
    document.querySelectorAll(sel.info_rows).forEach((row) => {
        productInfo[text(row.querySelector('th'))] = text(row.querySelector('td'));
    });
    return {
        title: text(document.querySelector(sel.title)),
        price: text(document.querySelector(sel.price)),
        rating_class: ratingEl ? ratingEl.getAttribute('class') : null,
        available: text(document.querySelector(sel.available)),
        image_src: imageEl ? imageEl.getAttribute('src') : null,
        description: text(document.querySelector(sel.description)),
        product_info: productInfo,
        category: crumbs.length > 2 ? text(crumbs[crumbs.length - 2]) : '',
    };
}
"""


async def fetch_book_raw(page, url: str, worker_id: str) -> dict | None:
    """
    Load the book page and extract raw field values in a single browser call
    Загружает страницу книги и извлекает сырые значения полей одним вызовом браузера

    Args:
        page: Playwright page object
        url: Book URL to load
        worker_id: Worker identifier for logging

    Returns:
        dict | None: Raw field values or None if the page could not be loaded (not 200)
    """
    # 'domcontentloaded': do not wait for images/CSS/fonts, all needed data is already in the HTML
    # 'domcontentloaded': не ждём картинки/CSS/шрифты, все нужные данные уже в HTML
    response = await page.goto(url, timeout=10000, wait_until='domcontentloaded')
    match response:
        case None:
            print(f'Worker {worker_id} failed to scrape {url}: No response')
        case response if response.status == http.HTTPStatus.NOT_FOUND:
            print(f'Worker {worker_id}: Page not found: {url}')
        case response if response.status in range(http.HTTPStatus.INTERNAL_SERVER_ERROR, 600):
            print(f'Worker {worker_id}: Server error: {response.status}')
        case response if response.status == http.HTTPStatus.OK:
            return await page.evaluate(EXTRACT_BOOK_JS, asdict(selectors))
    return None


def build_book(raw: dict, url: str) -> Book:
    """
    Pure conversion of raw browser values to a normalized Book (no browser needed)
    Чистое преобразование сырых значений из браузера в нормализованную Book (браузер не нужен)

    Args:
        raw: Raw field values returned by fetch_book_raw
        url: Book URL

    Returns:
        Book: Book with normalized price, currency, rating and availability

    Raises:
        ValueError: If a raw value has an unexpected format (see book_scraper.models)
    """
    rating_class = raw['rating_class']
    image_src = raw['image_src']
    price, currency = parse_price(raw['price'])
    return Book(
        title=raw['title'],
        category=raw['category'].strip(),
        price=price,
        currency=currency,
        rating=parse_rating(rating_class.split()[-1] if rating_class else ''),
        available=parse_available(raw['available']),
        image_url=urljoin(url, image_src) if image_src else None,
        description=raw['description'],
        product_info=raw['product_info'],
        url=url,
    )


async def parse_book_page(page, url: str, worker_id: str) -> Book | None:
    """
    Async parsing of single book details using Playwright (async version for Celery)
    Асинхронный разбор одной книги через Playwright (async-версия для Celery)

    Args:
        page: Playwright page object
        url: Book URL to parse
        worker_id: Worker identifier for logging

    Returns:
        Book | None: Parsed book or None if the page could not be loaded
    """
    try:
        raw = await fetch_book_raw(page, url, worker_id)
        if raw is None:
            return None
        result = build_book(raw, url)
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f'Worker {worker_id} error parsing {url}: {type(e).__name__}: {e!r}')
        raise
    print(f'Worker {worker_id} parsed: {result.title}')
    return result


async def load_listing_page(page: Page, url: str, retries: int) -> None:
    """
    Load a listing page; retry on any failure (HTTP error, timeout, network error)
    Загружает страницу листинга; повторяет при любой ошибке (HTTP-ошибка, таймаут, сетевая ошибка)

    Args:
        page: Playwright page object
        url: Listing page URL
        retries: Number of extra attempts after the first one

    Raises:
        Exception: The error of the last attempt if all attempts failed
    """
    for attempt in range(retries + 1):
        try:
            response = await page.goto(url, timeout=10000, wait_until='domcontentloaded')
            if response is None or not response.ok:
                raise RuntimeError(f'HTTP {response.status if response else "no response"}')
            return
        except Exception as err:  # pylint: disable=broad-exception-caught
            if attempt == retries:
                raise
            logger.debug('Attempt %s/%s to load %s failed: %r', attempt + 1, retries + 1, url, err)
            await asyncio.sleep(RETRY_PAUSE)


async def crawl_listing(page: Page, start_url: str, name: str | None = None) -> ListingResult:
    """
    Collect book URLs from a paginated listing by following the "next" link
    Собирает URL книг из листинга с пагинацией, переходя по ссылке "next"

    A page that cannot be loaded does not raise: the crawl of this listing stops (the link to the next page is
    lost), the collected URLs and the reason are returned.
    Страница, которую не удалось загрузить, не вызывает исключение: обход листинга останавливается (ссылка на
    следующую страницу потеряна), возвращаются собранные URL и причина.

    Args:
        page: Playwright page object
        start_url: URL of the first listing page
        name: Category name (None for a plain listing)

    Returns:
        ListingResult: Collected URLs and how the crawl ended
    """
    result = ListingResult(name=name, start_url=start_url)
    url = start_url
    current_page = 1
    while True:
        try:
            await load_listing_page(page, url, scraper_settings.max_retries)
        except Exception as err:  # pylint: disable=broad-exception-caught
            result.complete = False
            result.stopped_at_page = current_page
            result.failed_url = url
            result.attempts = scraper_settings.max_retries + 1
            result.error = f'{type(err).__name__}: {err}'
            logger.debug('Listing %s: page %s (%s) could not be loaded: %s', name or start_url, current_page, url,
                         result.error)
            return result
        logger.debug('Extracting book URLs from page %s of %s', current_page, name or start_url)
        # Get all book links on current page
        result.urls.extend(await page.locator(selectors.url_containers).evaluate_all(
            'elements => elements.map(el => el.href)'))
        result.pages_read = current_page
        # Stop at the requested depth or on the last page
        max_pages = scraper_settings.max_pages
        if max_pages is not None and current_page >= max_pages:
            return result
        next_link = page.locator(selectors.next_page)
        href = await next_link.first.get_attribute('href') if await next_link.count() else None
        if not href:
            return result
        url = urljoin(page.url, href)
        current_page += 1


async def get_categories(page: Page, url: str) -> list[Category]:
    """
    Read the category list from the sidebar of the page at the given URL
    Читает список категорий из боковой панели страницы по указанному URL

    Args:
        page: Playwright page object
        url: URL of a page with the category sidebar (the site start page)

    Returns:
        list[Category]: Categories in the sidebar order (empty if the site has none)
    """
    await load_listing_page(page, url, scraper_settings.max_retries)
    found = await page.locator(selectors.categories).evaluate_all(
        'elements => elements.map(el => [el.innerText.trim(), el.href])')
    return [Category(name=name, url=href) for name, href in found]


def select_categories(found: list[Category], wanted: list[str]) -> tuple[list[Category], list[str]]:
    """
    Pick the wanted categories among the found ones (case-insensitive); empty wanted list means all
    Выбирает нужные категории среди найденных (без учёта регистра); пустой список wanted означает все

    Args:
        found: Categories found on the site
        wanted: Category names requested in the settings

    Returns:
        tuple[list[Category], list[str]]: Selected categories (sidebar order) and the requested names that were
        not found on the site (as the user wrote them)
    """
    if not wanted:
        return found, []
    by_name = {category.name.casefold(): category for category in found}
    wanted_keys = {name.casefold() for name in wanted}
    selected = [category for category in found if category.name.casefold() in wanted_keys]
    unknown = [name for name in wanted if name.casefold() not in by_name]
    return selected, unknown


async def crawl_categories(page: Page) -> list[ListingResult]:
    """
    Crawl the wanted categories one by one; a failure in one category does not stop the others
    Обходит нужные категории по очереди; сбой в одной категории не останавливает остальные

    Falls back to the single-listing crawl if the site has no categories (or the start page cannot be read, in
    which case that crawl reports the failure).
    Если на сайте нет категорий (или стартовая страница не читается, тогда это сообщит обход листинга),
    переходит к обходу одного листинга.

    Args:
        page: Playwright page object

    Returns:
        list[ListingResult]: One result per category (plus one per requested category not found on the site)
    """
    base_url = scraper_settings.base_url
    try:
        found = await get_categories(page, base_url)
    except Exception as err:  # pylint: disable=broad-exception-caught
        logger.debug('Could not read categories from %s: %r', base_url, err)
        found = []
        read_failed = True
    else:
        read_failed = False
    if not found:
        if not read_failed:
            logger.warning('No categories found on %s, falling back to crawling a single listing', base_url)
        return [await crawl_listing(page, base_url)]
    selected, unknown = select_categories(found, scraper_settings.categories)
    results = [await crawl_listing(page, category.url, category.name) for category in selected]
    available = ', '.join(category.name for category in found)
    results.extend(
        ListingResult(name=name, complete=False,
                      error=f'Category not found on the site. Available categories: {available}')
        for name in unknown)
    return results


async def book_urls_parser_async() -> list[ListingResult]:
    """
    Extract book URLs using async Playwright (by categories or from a single listing, see CRAWL_MODE)
    Извлекает URL книг через async Playwright (по категориям или из одного листинга, см. CRAWL_MODE)

    Returns:
        list[ListingResult]: Results per listing
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
        try:
            page = await browser.new_page()
            if scraper_settings.crawl_mode == 'categories':
                return await crawl_categories(page)
            return [await crawl_listing(page, scraper_settings.base_url)]
        finally:
            await browser.close()


# Sync wrapper for main script
def book_urls_parser() -> list[ListingResult]:
    """Sync wrapper for book_urls_parser_async"""
    return asyncio.run(book_urls_parser_async())
