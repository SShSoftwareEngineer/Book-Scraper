"""
Fixtures shared by all the tests: sample books (unit and integration) and a real Chromium (integration and live)
Фикстуры, общие для всех тестов: образцы книг (unit и integration) и настоящий Chromium (integration и live)

Fixtures return factories (`make_book`, ...), so a test builds as many objects as it needs.
Фикстуры возвращают фабрики (`make_book`, ...), поэтому тест создаёт столько объектов, сколько нужно.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from playwright.async_api import Page, Route, async_playwright  # pylint: disable=import-error

from book_scraper.models import Book

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

# A served page: (HTTP status, body). Pages are matched by the full URL.
# Отдаваемая страница: (HTTP-статус, тело). Страницы ищутся по полному URL.
Served = tuple[int, str]


@pytest.fixture(name='run_in_browser')
def fixture_run_in_browser() -> Callable[..., Any]:
    """
    Run an async action on a page of a real headless Chromium. With `pages` the browser never reaches the network:
    every request is answered from the mapping (a url missing there gets 404), so a test serves saved HTML.
    Запускает async-действие на странице настоящего headless Chromium. С `pages` браузер не обращается в сеть: на
    каждый запрос отвечает словарь (url, которого в нём нет, получает 404), так тест отдаёт сохранённый HTML.
    """

    def run_in_browser(action: Callable[[Page], Awaitable[Any]], pages: Mapping[str, Served] | None = None) -> Any:
        async def scenario() -> Any:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
                try:
                    page = await browser.new_page()
                    if pages is not None:
                        async def serve(route: Route) -> None:
                            status, body = pages.get(route.request.url, (404, 'not found'))
                            await route.fulfill(status=status, body=body, content_type='text/html; charset=utf-8')

                        await page.route('**/*', serve)
                    return await action(page)
                finally:
                    await browser.close()

        return asyncio.run(scenario())

    return run_in_browser


@pytest.fixture(name='now')
def fixture_now() -> datetime:
    """ The fixed moment used as the default `scraped_at` of the sample books. """
    return NOW


@pytest.fixture(name='make_book_model')
def fixture_make_book_model() -> Callable[..., Book]:
    """ Factory of valid sample `Book` objects. """

    def make_book_model(title='Book', url='https://example.test/book', scraped_at=NOW) -> Book:
        """
        Create a valid sample `Book`.

        Args:
            title (str, optional): The title of the book. Defaults to 'Book'.
            url (str, optional): The URL of the book. Defaults to 'https://example.test/book'.
            scraped_at (datetime, optional): The moment of the scrape. Defaults to `NOW`.
        Returns:
            Book: A valid book.
        """
        return Book(
            title=title, category='Fiction', price=Decimal('10.00'), currency='GBP', rating=3, available=5,
            image_url='https://example.test/image.jpg', description='Description', upc='abc123',
            product_type='Books', price_excl_tax=Decimal('10.00'), price_incl_tax=Decimal('10.00'),
            tax=Decimal('0.00'), reviews_count=0, extra_info={}, url=url, scraped_at=scraped_at,
        )

    return make_book_model


@pytest.fixture(name='make_book')
def fixture_make_book(make_book_model: Callable[..., Book]) -> Callable[..., str]:
    """ Factory of sample books as the JSON string that `parse_book` stores in the cache. """

    def make_book(title='Book', url='https://example.test/book', scraped_at=NOW) -> str:
        """
        Create a sample book as the JSON string that `parse_book` stores in the cache.

        Returns:
            str: JSON of a valid `Book` (arguments as in `make_book_model`).
        """
        return make_book_model(title, url, scraped_at).model_dump_json()

    return make_book
