"""
Integration tests of `tasks.collect_and_save` on a real Redis (container): the scan of the cache keys and the
splitting into batches. The write tasks are replaced by a recorder (the database is covered by other tests).
Интеграционные тесты `tasks.collect_and_save` на настоящем Redis (контейнер): сканирование ключей кэша и разбиение на
батчи. Задачи записи заменены регистратором (базу покрывают другие тесты).
"""

from types import SimpleNamespace
from typing import Any

import pytest

from book_scraper import tasks


def record_batches(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """
    Replace `bulk_save_to_db.delay` by a recorder of the batches it is given
    Заменяет `bulk_save_to_db.delay` регистратором переданных ему батчей

    Returns:
        The list that receives every batch passed to the replaced `delay`
    """
    batches: list[list[str]] = []

    def fake_delay(batch: list[str]) -> SimpleNamespace:
        """
        Record the batch and return a stand-in with a task id
        Запоминает батч и возвращает заглушку с id задачи
        """
        batches.append(batch)
        return SimpleNamespace(id=f'batch-{len(batches)}')

    monkeypatch.setattr(tasks.bulk_save_to_db, 'delay', fake_delay)
    return batches


def test_collect_and_save_with_an_empty_cache_sends_nothing(redis_cache: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that a Redis without books gives an empty list and no write task
    Проверяет, что Redis без книг даёт пустой список и ни одной задачи записи
    """
    batches = record_batches(monkeypatch)

    assert tasks.collect_and_save.run() == []
    assert not batches
    assert redis_cache.dbsize() == 0


def test_collect_and_save_takes_only_book_keys_and_covers_every_one_exactly_once(
        redis_cache: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test the real SCAN: 250 books (more than one scan page) are all found, foreign keys are ignored, and the
    batches of BATCH_SIZE together hold every task id once
    Проверяет настоящий SCAN: все 250 книг (больше одной страницы сканирования) найдены, чужие ключи игнорируются,
    а батчи по BATCH_SIZE вместе содержат каждый id задачи ровно один раз
    """
    for number in range(250):
        redis_cache.set(f'book:{number}', '{}')
    redis_cache.set('celery-task-meta-1', 'x')
    redis_cache.set('other:1', 'x')
    monkeypatch.setattr(tasks.scraper_settings, 'batch_size', 100)
    batches = record_batches(monkeypatch)

    batch_ids = tasks.collect_and_save.run()

    assert batch_ids == ['batch-1', 'batch-2', 'batch-3']
    assert sorted(len(batch) for batch in batches) == [50, 100, 100]
    collected = [task_id for batch in batches for task_id in batch]
    assert sorted(collected, key=int) == [str(number) for number in range(250)]


def test_collect_and_save_does_not_touch_the_cache(redis_cache: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that collecting only reads: the entries are removed by the write task after the commit, not before
    Проверяет, что сбор только читает: записи удаляет задача записи после фиксации, а не раньше
    """
    redis_cache.set('book:1', '{}')
    record_batches(monkeypatch)

    tasks.collect_and_save.run()

    assert redis_cache.keys('book:*') == ['book:1']
