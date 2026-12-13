"""
Fixtures shared by the tests that drive a real Chromium (tests/integration and tests/live)
Фикстуры, общие для тестов с настоящим Chromium (tests/integration и tests/live)
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import pytest
from playwright.async_api import Page, Route, async_playwright  # pylint: disable=import-error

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
