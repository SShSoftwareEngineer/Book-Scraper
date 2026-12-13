"""
Unit tests of `tasks.collect_and_save`: scanning of the cache and splitting of the task ids into batches.
Unit-тесты `tasks.collect_and_save`: сканирование кэша и разбиение id задач на батчи.
"""

from types import SimpleNamespace

from book_scraper import tasks


def test_collect_and_save_returns_empty_list_when_cache_is_empty(monkeypatch, new_cache):
    """ Test that `collect_and_save` returns an empty list when no keys exist in cache. """
    monkeypatch.setattr(tasks, 'cache', new_cache(keys=[]))

    assert tasks.collect_and_save.run() == []


def test_collect_and_save_splits_task_ids_into_configured_batches(monkeypatch, new_cache):
    """ Test that `collect_and_save` splits task IDs into batches based on configuration. """
    submitted_batches = []

    def fake_delay(batch):
        submitted_batches.append(batch)
        return SimpleNamespace(id=f'batch-{len(submitted_batches)}')

    monkeypatch.setattr(tasks, 'cache', new_cache(keys=['book:1', 'book:2', 'book:3']))
    monkeypatch.setattr(tasks.scraper_settings, 'batch_size', 2)
    delay_method = 'delay'
    monkeypatch.setattr(tasks.bulk_save_to_db, delay_method, fake_delay)

    assert tasks.collect_and_save.run() == ['batch-1', 'batch-2']
    assert submitted_batches == [['1', '2'], ['3']]
