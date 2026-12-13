"""
Unit tests for the scraper orchestration helpers: how the skipped books are collected, logged and turned into the exit
code (no Celery, Redis or database needed).
"""

from types import SimpleNamespace

from book_scraper import cli
from book_scraper.models import ListingResult, SkippedBook


class FakeResult:  # pylint: disable=too-few-public-methods
    """ Mock Celery AsyncResult that is already finished. """

    def __init__(self, result, state='SUCCESS'):
        """ Remember the state and the return value (or the error text) of the mock task. """
        self.state = state
        self.result = result


def skipped_book(kind='database_constraint', url='https://example.test/1', task_id=None, reason='boom') -> SkippedBook:
    """ Sample skipped book. """
    return SkippedBook(task_id=task_id, url=url, kind=kind, reason=reason)


def parsing_ok(total=3):
    """ A parsing result where every task succeeded. """
    return cli.WaitResult(total=total, succeeded=total)


def test_wait_for_tasks_collects_the_results_of_successful_tasks():
    """ Test that the return values of the finished tasks are kept (the skipped books travel in them). """
    items = [('a', FakeResult({'books': 1})), ('b', FakeResult('boom', state='FAILURE')),
             ('c', FakeResult({'books': 2}))]

    outcome = cli.wait_for_tasks(items, idle_timeout=1, poll_interval=0.01)

    assert outcome.results == [{'books': 1}, {'books': 2}]
    assert outcome.succeeded == 2
    assert outcome.failed == [('b', 'boom')]


def test_summarize_skipped_counts_the_books_by_kind():
    """ Test the one-line summary of the reasons. """
    skipped = [skipped_book('invalid_json'), skipped_book('invalid_json'), skipped_book('database_constraint')]

    assert cli.summarize_skipped(skipped) == '2 invalid JSON in the cache, 1 rejected by a database constraint'


def test_log_skipped_books_logs_a_summary_and_every_book_without_a_limit(caplog):
    """ Test that every skipped book gets its own WARNING with the url (or the task id) and the reason. """
    skipped = [skipped_book(url=f'https://example.test/{number}', reason=f'reason {number}') for number in range(30)]
    skipped.append(skipped_book('invalid_json', url=None, task_id='abc', reason='Invalid JSON'))

    with caplog.at_level('WARNING'):
        cli.log_skipped_books(skipped)

    assert '31 book(s) skipped while saving: 30 rejected by a database constraint, 1 invalid JSON in the cache' \
           in caplog.text
    assert caplog.text.count('Book not saved') == 31
    assert 'https://example.test/29: reason 29' in caplog.text
    assert 'cache entry of task abc: Invalid JSON' in caplog.text


def test_log_skipped_books_is_silent_when_nothing_was_skipped(caplog):
    """ Test that a clean run adds no log lines. """
    with caplog.at_level('WARNING'):
        cli.log_skipped_books([])

    assert not caplog.text


def test_flush_cache_to_db_collects_the_skipped_books_of_all_batches(monkeypatch):
    """ Test that the skipped books of every write batch are gathered into the save result. """
    batch_results = {
        'b1': {'books': 49, 'skipped': [skipped_book(url='https://example.test/bad')]},
        'b2': {'books': 50, 'skipped': []},
        'b3': 7,  # a result of an older task version (a plain number) is ignored
    }
    monkeypatch.setattr(cli, 'collect_and_save', SimpleNamespace(delay=lambda: FakeResult(['b1', 'b2', 'b3'])))
    monkeypatch.setattr(cli, 'AsyncResult', lambda task_id, app: FakeResult(batch_results[task_id]))

    saved = cli.flush_cache_to_db()

    assert saved.ok is True
    assert [item['url'] for item in saved.skipped] == ['https://example.test/bad']


def test_flush_cache_to_db_is_not_ok_when_a_write_batch_failed(monkeypatch):
    """ Test that a failed write task makes the save result not ok. """
    monkeypatch.setattr(cli, 'collect_and_save', SimpleNamespace(delay=lambda: FakeResult(['b1'])))
    monkeypatch.setattr(cli, 'AsyncResult', lambda task_id, app: FakeResult('db is down', state='FAILURE'))

    saved = cli.flush_cache_to_db()

    assert saved.ok is False
    assert not saved.skipped


def test_evaluate_run_is_ok_when_everything_was_saved():
    """ Test the happy path. """
    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), cli.SaveResult(ok=True))

    assert (code, reasons) == (cli.EXIT_OK, [])


def test_evaluate_run_is_partial_when_books_were_skipped_while_saving():
    """ Test that skipped books give the partial exit code with the reason and the counts by kind. """
    saved = cli.SaveResult(ok=True, skipped=[skipped_book(), skipped_book('invalid_book')])

    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), saved)

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['2 book(s) skipped while saving (1 rejected by a database constraint, '
                       '1 not a valid book in the cache)']


def test_evaluate_run_failed_wins_over_skipped_books():
    """ Test that a failed database write is fatal even if some books were skipped as well. """
    saved = cli.SaveResult(ok=False, skipped=[skipped_book()])

    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), saved)

    assert code == cli.EXIT_FAILED
    assert reasons[0] == 'database write failed or did not finish'
    assert len(reasons) == 2
