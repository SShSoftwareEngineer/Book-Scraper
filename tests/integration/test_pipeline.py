"""
Integration test of the whole data path on a real Redis and a real PostgreSQL (containers): `parse_book` puts the
book into the cache, `collect_and_save` sends it to the database writer. Only the browser is replaced; Celery runs the
tasks in this process (eager mode), so the broker is not needed.
"""

from datetime import timedelta

import pytest

from book_scraper import tasks

URLS = [f'https://example.test/book-{number}' for number in (1, 2, 3)]


@pytest.fixture(name='scrape')
def fixture_scrape(monkeypatch, make_book_model, now):
    """ Replace the browser part: every url gives a book with the given title, scraped `minutes` after `now`. """
    state = {'title': 'first scrape', 'minutes': 0}

    async def scrape_book_with_browser(url):
        return make_book_model(title=f"{state['title']} {url[-1]}", url=url,
                               scraped_at=now + timedelta(minutes=state['minutes']))

    monkeypatch.setattr(tasks, 'scrape_book_with_browser', scrape_book_with_browser)
    return state


def parse_all():
    """ Run `parse_book` for every url; return the cache keys of the results. """
    return [f'book:{tasks.parse_book.delay(url).get()}' for url in URLS]


@pytest.mark.usefixtures('eager_celery')
def test_parsed_books_travel_through_the_cache_into_the_database(redis_cache, database, scrape, monkeypatch):
    """ Test the path parse_book -> Redis -> collect_and_save -> bulk_save_to_db -> PostgreSQL. """
    assert scrape['minutes'] == 0
    monkeypatch.setattr(tasks.scraper_settings, 'batch_size', 2)

    keys = parse_all()

    assert sorted(redis_cache.keys('book:*')) == sorted(keys)
    assert all(3500 < redis_cache.ttl(key) <= 3600 for key in keys)  # the entry lives for an hour

    batch_ids = tasks.collect_and_save.delay().get()

    assert len(batch_ids) == 2  # 3 books, 2 per batch
    assert dict(database.rows('SELECT url, title FROM books')) == {
        url: f'first scrape {url[-1]}' for url in URLS}
    assert redis_cache.keys('book:*') == []


@pytest.mark.usefixtures('eager_celery')
def test_a_second_run_with_newer_scrapes_updates_the_stored_books(redis_cache, database, scrape):
    """ Test the repeated run: the same urls scraped later update the rows instead of adding new ones. """
    parse_all()
    tasks.collect_and_save.delay().get()

    scrape.update(title='second scrape', minutes=10)
    parse_all()
    tasks.collect_and_save.delay().get()

    assert database.rows('SELECT count(*) FROM books') == [(3,)]
    assert {title for _, title in database.rows('SELECT url, title FROM books')} == {
        f'second scrape {url[-1]}' for url in URLS}
    assert redis_cache.keys('book:*') == []


@pytest.mark.usefixtures('eager_celery')
def test_a_second_run_with_older_scrapes_keeps_the_stored_books(redis_cache, database, scrape):
    """ Test that an older scrape arriving later (e.g. a delayed batch) does not overwrite a newer row. """
    scrape.update(title='newer', minutes=10)
    parse_all()
    tasks.collect_and_save.delay().get()

    scrape.update(title='older', minutes=0)
    parse_all()
    tasks.collect_and_save.delay().get()

    assert {title for _, title in database.rows('SELECT url, title FROM books')} == {
        f'newer {url[-1]}' for url in URLS}
    assert redis_cache.keys('book:*') == []
