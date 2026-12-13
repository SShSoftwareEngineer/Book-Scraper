"""
Integration tests of `tasks.collect_and_save` on a real Redis (container): the scan of the cache keys and the
splitting into batches. The write tasks are replaced by a recorder (the database is covered by other tests).
"""

from types import SimpleNamespace

from book_scraper import tasks


def record_batches(monkeypatch):
    """ Replace `bulk_save_to_db.delay` by a recorder of the batches it is given. """
    batches = []

    def fake_delay(batch):
        batches.append(batch)
        return SimpleNamespace(id=f'batch-{len(batches)}')

    monkeypatch.setattr(tasks.bulk_save_to_db, 'delay', fake_delay)
    return batches


def test_collect_and_save_with_an_empty_cache_sends_nothing(redis_cache, monkeypatch):
    """ Test that a Redis without books gives an empty list and no write task. """
    batches = record_batches(monkeypatch)

    assert tasks.collect_and_save.run() == []
    assert not batches
    assert redis_cache.dbsize() == 0


def test_collect_and_save_takes_only_book_keys_and_covers_every_one_exactly_once(redis_cache, monkeypatch):
    """ Test the real SCAN: 250 books (more than one scan page) are all found, foreign keys are ignored, and the
    batches of BATCH_SIZE together hold every task id once. """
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


def test_collect_and_save_does_not_touch_the_cache(redis_cache, monkeypatch):
    """ Test that collecting only reads: the entries are removed by the write task after the commit, not before. """
    redis_cache.set('book:1', '{}')
    record_batches(monkeypatch)

    tasks.collect_and_save.run()

    assert redis_cache.keys('book:*') == ['book:1']
