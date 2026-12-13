"""
Unit tests of the `tasks.parse_book` Celery task: which errors are retried and how an attempt is limited in time.
The task runs in the eager mode (in this process, no broker) and the browser part is replaced by a scripted function.
"""

import asyncio

import pytest

from book_scraper import tasks
from book_scraper.exceptions import PermanentScrapeError, TemporaryScrapeError

URL = 'https://example.test/book'


@pytest.fixture(name='scraper')
def fixture_scraper(monkeypatch, make_book_model, new_cache):
    """ Replace the browser part of the task by a script of outcomes and the cache by a recording stand-in. """
    class Scraper:  # pylint: disable=too-few-public-methods
        """ What `scrape_book_with_browser` does on the 1st, 2nd, ... attempt (the last one repeats). """

        def __init__(self):
            """ Succeed by default; `attempts` counts the calls. """
            self.script = []
            self.attempts = 0
            self.stored = {}

        async def __call__(self, url):
            """ Replacement of `scrape_book_with_browser`. """
            self.attempts += 1
            if self.script:
                outcome = self.script[min(self.attempts, len(self.script)) - 1]
                if isinstance(outcome, BaseException):
                    raise outcome
                if outcome is not None:
                    return await outcome()
            return make_book_model(url=url)

    scraper = Scraper()
    cache = new_cache()
    cache.set = lambda key, value, ex=None: scraper.stored.update({key: (value, ex)})  # type: ignore[attr-defined]
    monkeypatch.setattr(tasks, 'scrape_book_with_browser', scraper)
    monkeypatch.setattr(tasks, 'cache', cache)
    return scraper


def test_parse_book_stores_the_book_in_the_cache_under_the_task_id(scraper):
    """ Test the success path: the JSON of the book is cached for an hour under `book:<task id>`. """
    result = tasks.parse_book.apply(args=(URL,), task_id='task-1')

    assert result.successful() and result.result == 'task-1'
    value, ttl = scraper.stored['book:task-1']
    assert URL in value and ttl == 3600
    assert scraper.attempts == 1


def test_parse_book_does_not_retry_a_permanent_error(scraper):
    """ Test that a page that does not exist fails the task at once with the real reason. """
    scraper.script = [PermanentScrapeError('HTTP 404: ' + URL)]

    result = tasks.parse_book.apply(args=(URL,), task_id='task-2')

    assert result.failed() and isinstance(result.result, PermanentScrapeError)
    assert scraper.attempts == 1
    assert not scraper.stored


def test_parse_book_retries_a_temporary_error_and_then_succeeds(scraper):
    """ Test that a temporary error is retried and the retry that works stores the book. """
    scraper.script = [TemporaryScrapeError('HTTP 503'), None]

    result = tasks.parse_book.apply(args=(URL,), task_id='task-3')

    assert result.successful()
    assert scraper.attempts == 2
    assert 'book:task-3' in scraper.stored


def test_parse_book_gives_up_after_the_configured_number_of_retries(scraper):
    """ Test that a task that keeps failing is attempted 1 + MAX_RETRIES times and then fails with the last error. """
    scraper.script = [TemporaryScrapeError('HTTP 503')]

    result = tasks.parse_book.apply(args=(URL,), task_id='task-4')

    assert result.failed() and isinstance(result.result, TemporaryScrapeError)
    assert scraper.attempts == tasks.scraper_settings.max_retries + 1
    assert not scraper.stored


def test_parse_book_retries_an_unknown_error(scraper):
    """ Test that anything that is not a PermanentScrapeError (a browser or network error) counts as temporary. """
    scraper.script = [ConnectionError('reset by peer'), None]

    result = tasks.parse_book.apply(args=(URL,), task_id='task-5')

    assert result.successful()
    assert scraper.attempts == 2


def test_parse_book_turns_a_timeout_into_a_temporary_error(monkeypatch, scraper):
    """ Test the limit of one attempt: a hung attempt is cancelled after TASK_TIMEOUT and reported as temporary (so
    that it is retried), with the time and the url in the message. """
    async def hang():
        await asyncio.sleep(10)

    scraper.script = [hang]
    monkeypatch.setattr(tasks.scraper_settings, 'task_timeout', 0.05)

    with pytest.raises(TemporaryScrapeError, match='Timed out after 0.05 s: ' + URL):
        tasks.parse_book.run(URL)
