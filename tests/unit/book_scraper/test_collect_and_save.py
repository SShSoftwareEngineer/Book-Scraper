"""
Unit tests of `tasks.collect_and_save`: scanning of the cache and splitting of the task ids into batches.
Unit-тесты `tasks.collect_and_save`: сканирование кэша и разбиение id задач на батчи.
"""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from book_scraper import tasks


def test_collect_and_save_returns_empty_list_when_cache_is_empty(
        monkeypatch: pytest.MonkeyPatch, new_cache: Callable[..., Any]) -> None:
    """
    Test that `collect_and_save` returns an empty list when no keys exist in cache
    Проверяет, что `collect_and_save` возвращает пустой список, если в кэше нет ключей
    """
    monkeypatch.setattr(tasks, 'cache', new_cache(keys=[]))

    assert tasks.collect_and_save.run() == []


def test_collect_and_save_splits_task_ids_into_configured_batches(
        monkeypatch: pytest.MonkeyPatch, new_cache: Callable[..., Any]) -> None:
    """
    Test that `collect_and_save` splits task IDs into batches based on configuration
    Проверяет, что `collect_and_save` разбивает ID задач на батчи согласно настройкам
    """
    submitted_batches: list[list[str]] = []

    def fake_delay(batch: list[str]) -> SimpleNamespace:
        """
        Record a submitted batch and return a stand-in for the Celery result
        Запоминает отправленный батч и возвращает заглушку результата Celery
        """
        submitted_batches.append(batch)
        return SimpleNamespace(id=f'batch-{len(submitted_batches)}')

    monkeypatch.setattr(tasks, 'cache', new_cache(keys=['book:1', 'book:2', 'book:3']))
    monkeypatch.setattr(tasks.scraper_settings, 'batch_size', 2)
    delay_method = 'delay'
    monkeypatch.setattr(tasks.bulk_save_to_db, delay_method, fake_delay)

    assert tasks.collect_and_save.run() == ['batch-1', 'batch-2']
    assert submitted_batches == [['1', '2'], ['3']]
