"""
The module contains HTML parsing functions - both sync and async versions

book_urls_parser() -> list[str]: function for extracting all book URLs using Playwright.
parse_book_page(page, url: str, worker_id: str) -> Book | None: function for parsing single book details using
   Playwright, given a page object, book URL, and worker ID for logging purposes.
"""

import asyncio
import http
from dataclasses import asdict
from urllib.parse import urljoin
from playwright.async_api import async_playwright  # pylint: disable=import-error
from book_scraper.config import scraper_settings, selectors
from book_scraper.models import Book, parse_available, parse_price, parse_rating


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


async def book_urls_parser_async() -> list[str]:
    """
    Extract all book URLs using async Playwright

    Returns:
        list[str]: List of book URLs
    """
    book_urls = []

    async with async_playwright() as pw:

        browser = await pw.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])

        page = await browser.new_page()
        await page.goto(scraper_settings.base_url)

        current_page = 1
        while True:
            print(f'Extracting book URLs from page {current_page}')
            # Get all book links on current page
            page_urls = await page.locator(selectors.url_containers).evaluate_all(
                'elements => elements.map(el => el.href)')
            book_urls.extend(page_urls)
            # Check for next page
            next_button = page.locator(selectors.next_page)
            max_pages = scraper_settings.max_pages
            if (max_pages is not None and current_page >= max_pages) or await next_button.count() == 0:
                break
            # Go to next page
            await next_button.click()

            # await page.wait_for_load_state(state='networkidle')
            await page.wait_for_load_state(state='domcontentloaded', timeout=10000)
            await page.wait_for_selector(selectors.go_to_next_page)

            current_page += 1
        await browser.close()

    return book_urls


# Sync wrapper for main script
def book_urls_parser() -> list[str]:
    """Sync wrapper for book_urls_parser_async"""
    return asyncio.run(book_urls_parser_async())
