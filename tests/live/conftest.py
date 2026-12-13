"""
Live tests: they open the real site books.toscrape.com, so a failure may mean that the site changed its markup
Живые тесты: открывают настоящий сайт books.toscrape.com, поэтому падение может означать, что сайт сменил вёрстку

Every test of this folder gets the `live` marker automatically; by default `pytest` skips them, run them with
`pytest -m live`.
Каждый тест этой папки автоматически получает маркер `live`; по умолчанию `pytest` их пропускает, запуск:
`pytest -m live`.
"""

from pathlib import Path

import pytest

LIVE_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """
    Mark every test collected from this folder as `live` (the hook sees the tests of the whole session)
    Помечает маркером `live` каждый тест из этой папки (хук видит тесты всей сессии)

    Args:
        items: Collected test items of the session
    """
    for item in items:
        if LIVE_DIR in item.path.parents:
            item.add_marker(pytest.mark.live)
