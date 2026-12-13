"""
Integration tests: tests that need something outside the Python process (a real browser, Redis, PostgreSQL)
Интеграционные тесты: тесты, которым нужно что-то вне процесса Python (настоящий браузер, Redis, PostgreSQL)

Every test of this folder gets the `integration` marker automatically. By default `pytest` skips them (see `addopts`
in pyproject.toml); run them with `pytest -m integration`.
Каждый тест этой папки автоматически получает маркер `integration`. По умолчанию `pytest` их пропускает (см. `addopts`
в pyproject.toml); запуск: `pytest -m integration`.
"""

from pathlib import Path

import pytest

INTEGRATION_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """
    Mark every test collected from this folder as `integration` (the hook sees the tests of the whole session)
    Помечает маркером `integration` каждый тест из этой папки (хук видит тесты всей сессии)

    Args:
        items: Collected test items of the session
    """
    for item in items:
        if INTEGRATION_DIR in item.path.parents:
            item.add_marker(pytest.mark.integration)
