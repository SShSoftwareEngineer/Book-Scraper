"""
Unit tests for the scraper orchestration helpers: how the skipped books are collected, logged and turned into the exit
code (no Celery, Redis or database needed).
"""

from types import SimpleNamespace

import pytest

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


# ---------------------------------------------------------------------------------------------------------------------
# wait_for_tasks: polling of the task states (the clock and the pause are replaced, no real waiting)
# ---------------------------------------------------------------------------------------------------------------------

class ScriptedResult:  # pylint: disable=too-few-public-methods
    """ Mock AsyncResult whose state changes with every poll: the states are given in the order of the polls. """

    def __init__(self, states, result=None):
        """ `states`: state of the 1st, 2nd, ... poll (the last one repeats); `result`: value or error text. """
        self.states = list(states)
        self.result = result
        self.polls = 0

    @property
    def state(self):
        """ State at this poll. """
        state = self.states[min(self.polls, len(self.states) - 1)]
        self.polls += 1
        return state


class FakeClock:
    """ Clock that only moves when the code "sleeps", so the waiting is instant and exactly measurable. """

    def __init__(self):
        """ Start at second 0 with no pauses made. """
        self.now = 0.0
        self.pauses = 0

    def sleep(self, seconds):
        """ Replacement of time.sleep: moves the clock. """
        self.now += seconds
        self.pauses += 1

    def __call__(self):
        """ Replacement of time.monotonic. """
        return self.now


def wait(items, clock, idle_timeout=10, poll_interval=2):
    """ Run `wait_for_tasks` on the fake clock. """
    return cli.wait_for_tasks(items, idle_timeout, poll_interval, sleep=clock.sleep, clock=clock)


def test_wait_for_tasks_waits_for_queued_started_and_retried_tasks():
    """ Test that PENDING, STARTED and RETRY are "not finished": the task is waited for until it succeeds. """
    clock = FakeClock()
    task = ScriptedResult(['PENDING', 'STARTED', 'RETRY', 'STARTED', 'SUCCESS'], result='done')

    outcome = wait([('a', task)], clock)

    assert (outcome.succeeded, outcome.results, outcome.failed, outcome.unfinished) == (1, ['done'], [], [])
    assert clock.pauses == 4


def test_wait_for_tasks_reports_a_failed_task_with_a_short_one_line_error():
    """ Test that the error text of a failed task is collapsed to one line and the other tasks are not affected. """
    clock = FakeClock()
    items = [('bad', ScriptedResult(['FAILURE'], result=RuntimeError('line one\n  line two'))),
             ('good', ScriptedResult(['SUCCESS'], result=1))]

    outcome = wait(items, clock)

    assert outcome.failed == [('bad', 'line one line two')]
    assert (outcome.succeeded, outcome.total) == (1, 2)


def test_wait_for_tasks_stops_when_no_task_finishes_for_the_idle_timeout(caplog):
    """ Test that a stuck task is reported as unfinished exactly `idle_timeout` seconds after the last progress. """
    clock = FakeClock()

    with caplog.at_level('WARNING'):
        outcome = wait([('stuck', ScriptedResult(['STARTED']))], clock, idle_timeout=10, poll_interval=2)

    assert outcome.unfinished == ['stuck']
    assert (outcome.succeeded, outcome.failed) == (0, [])
    assert clock.now == 10
    assert 'Stopped waiting for tasks: no task finished for 10 s, 1 of 1 not finished' in caplog.text


def test_wait_for_tasks_restarts_the_idle_timer_when_a_task_finishes():
    """ Test that the idle time is counted from the last finished task, not from the start: waiting goes on while
    the tasks keep finishing. """
    clock = FakeClock()
    first = ScriptedResult(['PENDING', 'PENDING', 'PENDING', 'SUCCESS'], result='a')  # finishes at second 6
    stuck = ScriptedResult(['STARTED'])

    outcome = wait([('first', first), ('stuck', stuck)], clock, idle_timeout=10, poll_interval=2)

    assert outcome.succeeded == 1
    assert outcome.unfinished == ['stuck']
    assert clock.now == 16  # 6 s until the progress + 10 s of idle time


def test_wait_for_tasks_with_no_tasks_returns_at_once():
    """ Test that an empty list is not waited for. """
    clock = FakeClock()

    outcome = wait([], clock)

    assert (outcome.total, outcome.succeeded, outcome.failed, outcome.unfinished) == (0, 0, [], [])
    assert clock.pauses == 0


def test_wait_for_tasks_logs_the_progress_only_when_it_changes(caplog):
    """ Test that tasks finishing at the same poll give one progress line, not one per poll. """
    clock = FakeClock()
    items = [('a', ScriptedResult(['PENDING', 'SUCCESS'], result=1)),
             ('b', ScriptedResult(['PENDING', 'SUCCESS'], result=2))]

    with caplog.at_level('INFO'):
        wait(items, clock)

    progress = [line for line in caplog.messages if line.startswith('Progress:')]
    assert progress == ['Progress: 2/2 tasks finished (2 successful, 0 failed)']


def test_short_error_collapses_whitespace_and_cuts_a_long_text():
    """ Test the one-line form of an error text. """
    assert cli.short_error('a\n\n  b\tc') == 'a b c'
    assert cli.short_error('x' * 20, limit=10) == 'xxxxxxx...'
    assert cli.short_error('x' * 10, limit=10) == 'xxxxxxxxxx'


# ---------------------------------------------------------------------------------------------------------------------
# unique_urls, log_wait_result, check_wait_settings
# ---------------------------------------------------------------------------------------------------------------------

def test_unique_urls_keeps_the_first_occurrence_and_counts_the_duplicates():
    """ Test the merge of the listings: order is kept, every repeated url is removed and counted. """
    listings = [ListingResult(urls=['u1', 'u2']), ListingResult(urls=['u2', 'u3', 'u1'])]

    assert cli.unique_urls(listings) == (['u1', 'u2', 'u3'], 2)


def test_log_wait_result_lists_a_limited_number_of_unfinished_tasks(caplog):
    """ Test that only `show_unfinished` tasks are named and the rest is counted. """
    outcome = cli.WaitResult(total=5, succeeded=1, failed=[('f', 'boom')], unfinished=['u1', 'u2', 'u3'])

    with caplog.at_level('INFO'):
        cli.log_wait_result('Parsing', 'Book not parsed', outcome, show_unfinished=2)

    assert 'Book not parsed: f: boom' in caplog.text
    assert 'Not finished in time: u1' in caplog.text and 'Not finished in time: u2' in caplog.text
    assert 'Not finished in time: u3' not in caplog.text
    assert '...and 1 more not finished' in caplog.text
    assert 'Parsing complete: 1 successful, 1 failed, 3 not finished (of 5)' in caplog.text


def test_check_wait_settings_warns_when_the_wait_is_shorter_than_the_worst_task(monkeypatch, caplog):
    """ Test the start-up warning: TASK_WAIT_TIMEOUT below the longest possible time of one task. """
    monkeypatch.setattr(cli.scraper_settings, 'max_retries', 3)
    monkeypatch.setattr(cli.scraper_settings, 'task_timeout', 30)
    monkeypatch.setattr(cli.scraper_settings, 'task_wait_timeout', 100)  # the worst case is 135 s

    with caplog.at_level('WARNING'):
        cli.check_wait_settings()

    assert 'TASK_WAIT_TIMEOUT (100 s) is shorter than the longest possible task time 135 s' in caplog.text


def test_check_wait_settings_is_silent_when_the_wait_is_long_enough(monkeypatch, caplog):
    """ Test that there is no warning when the wait covers the worst case. """
    monkeypatch.setattr(cli.scraper_settings, 'max_retries', 3)
    monkeypatch.setattr(cli.scraper_settings, 'task_timeout', 30)
    monkeypatch.setattr(cli.scraper_settings, 'task_wait_timeout', 135)

    with caplog.at_level('WARNING'):
        cli.check_wait_settings()

    assert not caplog.records


# ---------------------------------------------------------------------------------------------------------------------
# evaluate_run: the branches of the exit code (item 3.6 of the stage 3 archive)
# ---------------------------------------------------------------------------------------------------------------------

def test_evaluate_run_is_failed_when_no_book_was_parsed():
    """ Test that tasks were sent but none succeeded: fatal, with the counts. """
    parsing = cli.WaitResult(total=3, failed=[('a', 'x'), ('b', 'y')], unfinished=['c'])

    code, reasons = cli.evaluate_run([ListingResult()], parsing, cli.SaveResult(ok=True))

    assert code == cli.EXIT_FAILED
    assert reasons == ['no book was parsed (2 failed, 1 not finished)']


def test_evaluate_run_is_ok_when_there_was_nothing_to_parse():
    """ Test that zero tasks is not "no book was parsed" (main reports an empty URL list on its own). """
    code, reasons = cli.evaluate_run([ListingResult()], cli.WaitResult(total=0), cli.SaveResult(ok=True))

    assert (code, reasons) == (cli.EXIT_OK, [])


def test_evaluate_run_is_partial_when_some_books_failed_or_did_not_finish():
    """ Test that a part of the books not parsed is the partial code, failed and unfinished counted together. """
    parsing = cli.WaitResult(total=10, succeeded=7, failed=[('a', 'x'), ('b', 'y')], unfinished=['c'])

    code, reasons = cli.evaluate_run([ListingResult()], parsing, cli.SaveResult(ok=True))

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['3 of 10 book(s) not parsed (2 failed, 1 not finished)']


def test_evaluate_run_is_partial_when_a_listing_was_read_incompletely():
    """ Test that a listing stopped by an error makes the run partial even if every book was saved. """
    listings = [ListingResult(), ListingResult(complete=False), ListingResult(complete=False)]

    code, reasons = cli.evaluate_run(listings, parsing_ok(), cli.SaveResult(ok=True))

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['2 of 3 listing(s) read incompletely']


def test_evaluate_run_failed_lists_the_partial_reasons_after_the_fatal_one():
    """ Test that a fatal run still reports every partial problem, the fatal reason first. """
    parsing = cli.WaitResult(total=2, failed=[('a', 'x'), ('b', 'y')])
    listings = [ListingResult(complete=False)]

    code, reasons = cli.evaluate_run(listings, parsing, cli.SaveResult(ok=False))

    assert code == cli.EXIT_FAILED
    assert reasons == ['database write failed or did not finish', 'no book was parsed (2 failed, 0 not finished)',
                       '1 of 1 listing(s) read incompletely']


# ---------------------------------------------------------------------------------------------------------------------
# main: the exit codes of the whole run (everything outside the logic is replaced)
# ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture(name='run_env')
def fixture_run_env(monkeypatch):
    """ Replace the command line, logging, the crawl, Celery and the cache flush of `cli.main` with simple fakes. """
    env = SimpleNamespace(
        listings=[ListingResult(urls=['https://example.test/1', 'https://example.test/2'])],
        saved=cli.SaveResult(ok=True), sent=[], task_state='SUCCESS')

    def fake_delay(url):
        env.sent.append(url)
        return FakeResult(url, state=env.task_state)

    monkeypatch.setattr(cli, 'parse_args', lambda: SimpleNamespace(loglevel='INFO', logfile=None))
    monkeypatch.setattr(cli, 'configure_logging', lambda loglevel, logfile=None: None)
    monkeypatch.setattr(cli, 'check_wait_settings', lambda: None)
    monkeypatch.setattr(cli, 'book_urls_parser', lambda: env.listings)
    monkeypatch.setattr(cli.parse_book, 'delay', fake_delay)
    monkeypatch.setattr(cli, 'flush_cache_to_db', lambda: env.saved)
    monkeypatch.setattr(cli.scraper_settings, 'task_poll_interval', 0.01)
    return env


def test_main_returns_ok_when_every_book_was_parsed_and_saved(run_env):
    """ Test the happy path: one task per unique url and exit code 0. """
    assert cli.main() == cli.EXIT_OK
    assert run_env.sent == ['https://example.test/1', 'https://example.test/2']


def test_main_returns_failed_when_the_crawl_raises(monkeypatch, run_env):
    """ Test that an error of the URL extraction is fatal and nothing is sent to the workers. """
    def crawl_fails():
        raise RuntimeError('browser did not start')

    monkeypatch.setattr(cli, 'book_urls_parser', crawl_fails)

    assert cli.main() == cli.EXIT_FAILED
    assert not run_env.sent


def test_main_returns_failed_when_no_url_was_collected(run_env):
    """ Test that an empty crawl result is fatal. """
    run_env.listings = [ListingResult(complete=False, error='HTTP 404')]

    assert cli.main() == cli.EXIT_FAILED
    assert not run_env.sent


def test_main_returns_failed_when_every_parse_task_failed(run_env):
    """ Test that tasks that all fail give the fatal code. """
    run_env.task_state = 'FAILURE'

    assert cli.main() == cli.EXIT_FAILED


def test_main_returns_failed_when_the_database_write_failed(run_env):
    """ Test that a failed flush is fatal even though the books were parsed. """
    run_env.saved = cli.SaveResult(ok=False)

    assert cli.main() == cli.EXIT_FAILED


def test_main_returns_partial_when_a_listing_was_read_incompletely(run_env):
    """ Test the partial code: the books of the readable part were parsed and saved. """
    run_env.listings.append(ListingResult(name='Travel', complete=False, error='HTTP 500'))

    assert cli.main() == cli.EXIT_PARTIAL
