"""
Unit tests for the scraper orchestration helpers: how the skipped books are collected, logged and turned into the exit
code (no Celery, Redis or database needed).
Unit-тесты помощников оркестрации скрейпера: как пропущенные книги собираются, логируются и превращаются в код
выхода (Celery, Redis и база данных не нужны).
"""

from collections.abc import Iterable, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from book_scraper import cli
from book_scraper.models import ListingResult, SkippedBook


class FakeResult:  # pylint: disable=too-few-public-methods
    """
    Mock Celery AsyncResult that is already finished
    Заглушка Celery AsyncResult, который уже завершён
    """

    def __init__(self, result: Any, state: str = 'SUCCESS') -> None:
        """
        Remember the state and the return value (or the error text) of the mock task
        Запоминает состояние и возвращаемое значение (или текст ошибки) заглушки задачи
        """
        self.state = state
        self.result = result


def skipped_book(kind: str = 'database_constraint', url: str | None = 'https://example.test/1',
                 task_id: str | None = None, reason: str = 'boom') -> SkippedBook:
    """
    Sample skipped book
    Образец пропущенной книги
    """
    return SkippedBook(task_id=task_id, url=url, kind=kind, reason=reason)


def parsing_ok(total: int = 3) -> cli.WaitResult:
    """
    A parsing result where every task succeeded
    Результат разбора, где все задачи прошли успешно
    """
    return cli.WaitResult(total=total, succeeded=total)


def test_wait_for_tasks_collects_the_results_of_successful_tasks() -> None:
    """
    Test that the return values of the finished tasks are kept (the skipped books travel in them)
    Проверяет, что возвращаемые значения завершённых задач сохраняются (в них едут пропущенные книги)
    """
    items: list[tuple[str, Any]] = [('a', FakeResult({'books': 1})), ('b', FakeResult('boom', state='FAILURE')),
                                    ('c', FakeResult({'books': 2}))]

    outcome = cli.wait_for_tasks(items, idle_timeout=1, poll_interval=0.01)

    assert outcome.results == [{'books': 1}, {'books': 2}]
    assert outcome.succeeded == 2
    assert outcome.failed == [('b', 'boom')]


def test_summarize_skipped_counts_the_books_by_kind() -> None:
    """
    Test the one-line summary of the reasons
    Проверяет однострочную сводку причин
    """
    skipped = [skipped_book('invalid_json'), skipped_book('invalid_json'), skipped_book('database_constraint')]

    assert cli.summarize_skipped(skipped) == '2 invalid JSON in the cache, 1 rejected by a database constraint'


def test_log_skipped_books_logs_a_summary_and_every_book_without_a_limit(caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that every skipped book gets its own WARNING with the url (or the task id) and the reason
    Проверяет, что каждая пропущенная книга получает свой WARNING с url (или id задачи) и причиной
    """
    skipped = [skipped_book(url=f'https://example.test/{number}', reason=f'reason {number}') for number in range(30)]
    skipped.append(skipped_book('invalid_json', url=None, task_id='abc', reason='Invalid JSON'))

    with caplog.at_level('WARNING'):
        cli.log_skipped_books(skipped)

    assert '31 book(s) skipped while saving: 30 rejected by a database constraint, 1 invalid JSON in the cache' \
           in caplog.text
    assert caplog.text.count('Book not saved') == 31
    assert 'https://example.test/29: reason 29' in caplog.text
    assert 'cache entry of task abc: Invalid JSON' in caplog.text


def test_log_skipped_books_is_silent_when_nothing_was_skipped(caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that a clean run adds no log lines
    Проверяет, что чистый запуск не добавляет строк в лог
    """
    with caplog.at_level('WARNING'):
        cli.log_skipped_books([])

    assert not caplog.text


def test_flush_cache_to_db_collects_the_skipped_books_of_all_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that the skipped books of every write batch are gathered into the save result
    Проверяет, что пропущенные книги каждого пакета записи собираются в результат сохранения
    """
    batch_results = {
        'b1': {'books': 49, 'skipped': [skipped_book(url='https://example.test/bad')]},
        'b2': {'books': 50, 'skipped': []},
        # A result of an older task version (a plain number) is ignored
        # Результат старой версии задачи (просто число) игнорируется
        'b3': 7,
    }
    monkeypatch.setattr(cli, 'collect_and_save', SimpleNamespace(delay=lambda: FakeResult(['b1', 'b2', 'b3'])))
    monkeypatch.setattr(cli, 'AsyncResult', lambda task_id, app: FakeResult(batch_results[task_id]))

    saved = cli.flush_cache_to_db()

    assert saved.ok is True
    assert [item['url'] for item in saved.skipped] == ['https://example.test/bad']


def test_flush_cache_to_db_is_not_ok_when_a_write_batch_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that a failed write task makes the save result not ok
    Проверяет, что упавшая задача записи делает результат сохранения неуспешным
    """
    monkeypatch.setattr(cli, 'collect_and_save', SimpleNamespace(delay=lambda: FakeResult(['b1'])))
    monkeypatch.setattr(cli, 'AsyncResult', lambda task_id, app: FakeResult('db is down', state='FAILURE'))

    saved = cli.flush_cache_to_db()

    assert saved.ok is False
    assert not saved.skipped


def test_evaluate_run_is_ok_when_everything_was_saved() -> None:
    """
    Test the happy path
    Проверяет благополучный сценарий
    """
    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), cli.SaveResult(ok=True))

    assert (code, reasons) == (cli.EXIT_OK, [])


def test_evaluate_run_is_partial_when_books_were_skipped_while_saving() -> None:
    """
    Test that skipped books give the partial exit code with the reason and the counts by kind
    Проверяет, что пропущенные книги дают частичный код выхода с причиной и счётчиками по видам
    """
    saved = cli.SaveResult(ok=True, skipped=[skipped_book(), skipped_book('invalid_book')])

    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), saved)

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['2 book(s) skipped while saving (1 rejected by a database constraint, '
                       '1 not a valid book in the cache)']


def test_evaluate_run_failed_wins_over_skipped_books() -> None:
    """
    Test that a failed database write is fatal even if some books were skipped as well
    Проверяет, что неудачная запись в БД фатальна, даже если часть книг при этом пропущена
    """
    saved = cli.SaveResult(ok=False, skipped=[skipped_book()])

    code, reasons = cli.evaluate_run([ListingResult()], parsing_ok(), saved)

    assert code == cli.EXIT_FAILED
    assert reasons[0] == 'database write failed or did not finish'
    assert len(reasons) == 2


# ---------------------------------------------------------------------------------------------------------------------
# wait_for_tasks: polling of the task states (the clock and the pause are replaced, no real waiting)
# wait_for_tasks: опрос состояний задач (часы и пауза заменены, реального ожидания нет)
# ---------------------------------------------------------------------------------------------------------------------

class ScriptedResult:  # pylint: disable=too-few-public-methods
    """
    Mock AsyncResult whose state changes with every poll: the states are given in the order of the polls
    Заглушка AsyncResult, чьё состояние меняется с каждым опросом: состояния заданы в порядке опросов
    """

    def __init__(self, states: Iterable[str], result: Any = None) -> None:
        """
        `states`: state of the 1st, 2nd, ... poll (the last one repeats); `result`: value or error text
        `states`: состояние 1-го, 2-го, ... опроса (последнее повторяется); `result`: значение или текст ошибки
        """
        self.states = list(states)
        self.result = result
        self.polls = 0

    @property
    def state(self) -> str:
        """
        State at this poll
        Состояние при этом опросе
        """
        state = self.states[min(self.polls, len(self.states) - 1)]
        self.polls += 1
        return state


class FakeClock:
    """
    Clock that only moves when the code "sleeps", so the waiting is instant and exactly measurable
    Часы, которые идут только когда код «спит», поэтому ожидание мгновенное и точно измеримое
    """

    def __init__(self) -> None:
        """
        Start at second 0 with no pauses made
        Стартует с нулевой секунды, пауз ещё не было
        """
        self.now = 0.0
        self.pauses = 0

    def sleep(self, seconds: float) -> None:
        """
        Replacement of time.sleep: moves the clock
        Замена time.sleep: двигает часы
        """
        self.now += seconds
        self.pauses += 1

    def __call__(self) -> float:
        """
        Replacement of time.monotonic
        Замена time.monotonic
        """
        return self.now


def wait(items: Sequence[tuple[str, Any]], clock: FakeClock, idle_timeout: float = 10,
         poll_interval: float = 2) -> cli.WaitResult:
    """
    Run `wait_for_tasks` on the fake clock
    Запускает `wait_for_tasks` на поддельных часах
    """
    return cli.wait_for_tasks(items, idle_timeout, poll_interval, sleep=clock.sleep, clock=clock)


def test_wait_for_tasks_waits_for_queued_started_and_retried_tasks() -> None:
    """
    Test that PENDING, STARTED and RETRY are "not finished": the task is waited for until it succeeds
    Проверяет, что PENDING, STARTED и RETRY означают «не завершена»: задачу ждут, пока она не завершится успешно
    """
    clock = FakeClock()
    task = ScriptedResult(['PENDING', 'STARTED', 'RETRY', 'STARTED', 'SUCCESS'], result='done')

    outcome = wait([('a', task)], clock)

    assert (outcome.succeeded, outcome.results, outcome.failed, outcome.unfinished) == (1, ['done'], [], [])
    assert clock.pauses == 4


def test_wait_for_tasks_reports_a_failed_task_with_a_short_one_line_error() -> None:
    """
    Test that the error text of a failed task is collapsed to one line and the other tasks are not affected
    Проверяет, что текст ошибки упавшей задачи сворачивается в одну строку, а остальные задачи не затрагиваются
    """
    clock = FakeClock()
    items = [('bad', ScriptedResult(['FAILURE'], result=RuntimeError('line one\n  line two'))),
             ('good', ScriptedResult(['SUCCESS'], result=1))]

    outcome = wait(items, clock)

    assert outcome.failed == [('bad', 'line one line two')]
    assert (outcome.succeeded, outcome.total) == (1, 2)


def test_wait_for_tasks_stops_when_no_task_finishes_for_the_idle_timeout(caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that a stuck task is reported as unfinished exactly `idle_timeout` seconds after the last progress
    Проверяет, что зависшая задача объявляется незавершённой ровно через `idle_timeout` секунд после последнего
    прогресса
    """
    clock = FakeClock()

    with caplog.at_level('WARNING'):
        outcome = wait([('stuck', ScriptedResult(['STARTED']))], clock, idle_timeout=10, poll_interval=2)

    assert outcome.unfinished == ['stuck']
    assert (outcome.succeeded, outcome.failed) == (0, [])
    assert clock.now == 10
    assert 'Stopped waiting for tasks: no task finished for 10 s, 1 of 1 not finished' in caplog.text


def test_wait_for_tasks_restarts_the_idle_timer_when_a_task_finishes() -> None:
    """
    Test that the idle time is counted from the last finished task, not from the start: waiting goes on while
    the tasks keep finishing.
    Проверяет, что время простоя считается от последней завершённой задачи, а не от старта: ожидание продолжается,
    пока задачи продолжают завершаться.
    """
    clock = FakeClock()
    # Finishes at second 6 / Завершается на 6-й секунде
    first = ScriptedResult(['PENDING', 'PENDING', 'PENDING', 'SUCCESS'], result='a')
    stuck = ScriptedResult(['STARTED'])

    outcome = wait([('first', first), ('stuck', stuck)], clock, idle_timeout=10, poll_interval=2)

    assert outcome.succeeded == 1
    assert outcome.unfinished == ['stuck']
    assert clock.now == 16  # 6 s until the progress + 10 s of idle time / 6 с до прогресса + 10 с простоя


def test_wait_for_tasks_with_no_tasks_returns_at_once() -> None:
    """
    Test that an empty list is not waited for
    Проверяет, что пустой список не ждут
    """
    clock = FakeClock()

    outcome = wait([], clock)

    assert (outcome.total, outcome.succeeded, outcome.failed, outcome.unfinished) == (0, 0, [], [])
    assert clock.pauses == 0


def test_wait_for_tasks_logs_the_progress_only_when_it_changes(caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that tasks finishing at the same poll give one progress line, not one per poll
    Проверяет, что задачи, завершившиеся при одном опросе, дают одну строку прогресса, а не по строке на опрос
    """
    clock = FakeClock()
    items = [('a', ScriptedResult(['PENDING', 'SUCCESS'], result=1)),
             ('b', ScriptedResult(['PENDING', 'SUCCESS'], result=2))]

    with caplog.at_level('INFO'):
        wait(items, clock)

    progress = [line for line in caplog.messages if line.startswith('Progress:')]
    assert progress == ['Progress: 2/2 tasks finished (2 successful, 0 failed)']


def test_short_error_collapses_whitespace_and_cuts_a_long_text() -> None:
    """
    Test the one-line form of an error text
    Проверяет однострочную форму текста ошибки
    """
    assert cli.short_error('a\n\n  b\tc') == 'a b c'
    assert cli.short_error('x' * 20, limit=10) == 'xxxxxxx...'
    assert cli.short_error('x' * 10, limit=10) == 'xxxxxxxxxx'


# ---------------------------------------------------------------------------------------------------------------------
# unique_urls, log_wait_result, check_wait_settings: merge of the URLs, wait summary, start-up check of the settings
# unique_urls, log_wait_result, check_wait_settings: слияние URL, итог ожидания, проверка настроек при старте
# ---------------------------------------------------------------------------------------------------------------------

def test_unique_urls_keeps_the_first_occurrence_and_counts_the_duplicates() -> None:
    """
    Test the merge of the listings: order is kept, every repeated url is removed and counted
    Проверяет слияние листингов: порядок сохраняется, каждый повторный url удаляется и считается
    """
    listings = [ListingResult(urls=['u1', 'u2']), ListingResult(urls=['u2', 'u3', 'u1'])]

    assert cli.unique_urls(listings) == (['u1', 'u2', 'u3'], 2)


def test_log_wait_result_lists_a_limited_number_of_unfinished_tasks(caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that only `show_unfinished` tasks are named and the rest is counted
    Проверяет, что названы только `show_unfinished` задач, а остальные посчитаны
    """
    outcome = cli.WaitResult(total=5, succeeded=1, failed=[('f', 'boom')], unfinished=['u1', 'u2', 'u3'])

    with caplog.at_level('INFO'):
        cli.log_wait_result('Parsing', 'Book not parsed', outcome, show_unfinished=2)

    assert 'Book not parsed: f: boom' in caplog.text
    assert 'Not finished in time: u1' in caplog.text and 'Not finished in time: u2' in caplog.text
    assert 'Not finished in time: u3' not in caplog.text
    assert '...and 1 more not finished' in caplog.text
    assert 'Parsing complete: 1 successful, 1 failed, 3 not finished (of 5)' in caplog.text


def test_check_wait_settings_warns_when_the_wait_is_shorter_than_the_worst_task(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """
    Test the start-up warning: TASK_WAIT_TIMEOUT below the longest possible time of one task
    Проверяет предупреждение при старте: TASK_WAIT_TIMEOUT меньше самого долгого возможного времени одной задачи
    """
    monkeypatch.setattr(cli.scraper_settings, 'max_retries', 3)
    monkeypatch.setattr(cli.scraper_settings, 'task_timeout', 30)
    # The worst case is 135 s / Худший случай - 135 с
    monkeypatch.setattr(cli.scraper_settings, 'task_wait_timeout', 100)

    with caplog.at_level('WARNING'):
        cli.check_wait_settings()

    assert 'TASK_WAIT_TIMEOUT (100 s) is shorter than the longest possible task time 135 s' in caplog.text


def test_check_wait_settings_is_silent_when_the_wait_is_long_enough(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """
    Test that there is no warning when the wait covers the worst case
    Проверяет, что предупреждения нет, когда ожидание покрывает худший случай
    """
    monkeypatch.setattr(cli.scraper_settings, 'max_retries', 3)
    monkeypatch.setattr(cli.scraper_settings, 'task_timeout', 30)
    monkeypatch.setattr(cli.scraper_settings, 'task_wait_timeout', 135)

    with caplog.at_level('WARNING'):
        cli.check_wait_settings()

    assert not caplog.records


# ---------------------------------------------------------------------------------------------------------------------
# evaluate_run: the branches of the exit code (item 3.6 of the stage 3 archive)
# evaluate_run: ветви кода выхода (пункт 3.6 архива этапа 3)
# ---------------------------------------------------------------------------------------------------------------------

def test_evaluate_run_is_failed_when_no_book_was_parsed() -> None:
    """
    Test that tasks were sent but none succeeded: fatal, with the counts
    Проверяет, что задачи отправлены, но ни одна не удалась: фатально, со счётчиками
    """
    parsing = cli.WaitResult(total=3, failed=[('a', 'x'), ('b', 'y')], unfinished=['c'])

    code, reasons = cli.evaluate_run([ListingResult()], parsing, cli.SaveResult(ok=True))

    assert code == cli.EXIT_FAILED
    assert reasons == ['no book was parsed (2 failed, 1 not finished)']


def test_evaluate_run_is_ok_when_there_was_nothing_to_parse() -> None:
    """
    Test that zero tasks is not "no book was parsed" (main reports an empty URL list on its own)
    Проверяет, что ноль задач - это не «ни одна книга не разобрана» (пустой список URL main сообщает сам)
    """
    code, reasons = cli.evaluate_run([ListingResult()], cli.WaitResult(total=0), cli.SaveResult(ok=True))

    assert (code, reasons) == (cli.EXIT_OK, [])


def test_evaluate_run_is_partial_when_some_books_failed_or_did_not_finish() -> None:
    """
    Test that a part of the books not parsed is the partial code, failed and unfinished counted together
    Проверяет, что неразобранная часть книг даёт частичный код, упавшие и незавершённые считаются вместе
    """
    parsing = cli.WaitResult(total=10, succeeded=7, failed=[('a', 'x'), ('b', 'y')], unfinished=['c'])

    code, reasons = cli.evaluate_run([ListingResult()], parsing, cli.SaveResult(ok=True))

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['3 of 10 book(s) not parsed (2 failed, 1 not finished)']


def test_evaluate_run_is_partial_when_a_listing_was_read_incompletely() -> None:
    """
    Test that a listing stopped by an error makes the run partial even if every book was saved
    Проверяет, что листинг, остановленный ошибкой, делает запуск частичным, даже если все книги сохранены
    """
    listings = [ListingResult(), ListingResult(complete=False), ListingResult(complete=False)]

    code, reasons = cli.evaluate_run(listings, parsing_ok(), cli.SaveResult(ok=True))

    assert code == cli.EXIT_PARTIAL
    assert reasons == ['2 of 3 listing(s) read incompletely']


def test_evaluate_run_failed_lists_the_partial_reasons_after_the_fatal_one() -> None:
    """
    Test that a fatal run still reports every partial problem, the fatal reason first
    Проверяет, что фатальный запуск всё равно сообщает о каждой частичной проблеме, фатальная причина идёт первой
    """
    parsing = cli.WaitResult(total=2, failed=[('a', 'x'), ('b', 'y')])
    listings = [ListingResult(complete=False)]

    code, reasons = cli.evaluate_run(listings, parsing, cli.SaveResult(ok=False))

    assert code == cli.EXIT_FAILED
    assert reasons == ['database write failed or did not finish', 'no book was parsed (2 failed, 0 not finished)',
                       '1 of 1 listing(s) read incompletely']


# ---------------------------------------------------------------------------------------------------------------------
# main: the exit codes of the whole run (everything outside the logic is replaced)
# main: коды выхода всего запуска (всё, что вне логики, заменено)
# ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture(name='run_env')
def fixture_run_env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """
    Replace the command line, logging, the crawl, Celery and the cache flush of `cli.main` with simple fakes
    Заменяет командную строку, логирование, обход, Celery и сброс кэша в `cli.main` простыми заглушками

    Returns:
        SimpleNamespace: Handles of the fakes: `listings`, `saved`, `sent` (urls sent to Celery) and `task_state`
    """
    env = SimpleNamespace(
        listings=[ListingResult(urls=['https://example.test/1', 'https://example.test/2'])],
        saved=cli.SaveResult(ok=True), sent=[], task_state='SUCCESS')

    def fake_delay(url: str) -> FakeResult:
        """
        Replacement of `parse_book.delay`: remember the url and return a finished task
        Замена `parse_book.delay`: запоминает url и возвращает завершённую задачу
        """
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


def test_main_returns_ok_when_every_book_was_parsed_and_saved(run_env: SimpleNamespace) -> None:
    """
    Test the happy path: one task per unique url and exit code 0
    Проверяет благополучный сценарий: одна задача на уникальный url и код выхода 0
    """
    assert cli.main() == cli.EXIT_OK
    assert run_env.sent == ['https://example.test/1', 'https://example.test/2']


def test_main_returns_failed_when_the_crawl_raises(monkeypatch: pytest.MonkeyPatch, run_env: SimpleNamespace) -> None:
    """
    Test that an error of the URL extraction is fatal and nothing is sent to the workers
    Проверяет, что ошибка извлечения URL фатальна и воркерам ничего не отправляется
    """
    def crawl_fails() -> None:
        """
        Replacement of the crawl that fails at once
        Замена обхода, который сразу падает
        """
        raise RuntimeError('browser did not start')

    monkeypatch.setattr(cli, 'book_urls_parser', crawl_fails)

    assert cli.main() == cli.EXIT_FAILED
    assert not run_env.sent


def test_main_returns_failed_when_no_url_was_collected(run_env: SimpleNamespace) -> None:
    """
    Test that an empty crawl result is fatal
    Проверяет, что пустой результат обхода фатален
    """
    run_env.listings = [ListingResult(complete=False, error='HTTP 404')]

    assert cli.main() == cli.EXIT_FAILED
    assert not run_env.sent


def test_main_returns_failed_when_every_parse_task_failed(run_env: SimpleNamespace) -> None:
    """
    Test that tasks that all fail give the fatal code
    Проверяет, что если все задачи падают, код выхода фатальный
    """
    run_env.task_state = 'FAILURE'

    assert cli.main() == cli.EXIT_FAILED


def test_main_returns_failed_when_the_database_write_failed(run_env: SimpleNamespace) -> None:
    """
    Test that a failed flush is fatal even though the books were parsed
    Проверяет, что неудачный сброс кэша фатален, даже если книги разобраны
    """
    run_env.saved = cli.SaveResult(ok=False)

    assert cli.main() == cli.EXIT_FAILED


def test_main_returns_partial_when_a_listing_was_read_incompletely(run_env: SimpleNamespace) -> None:
    """
    Test the partial code: the books of the readable part were parsed and saved
    Проверяет частичный код: книги читаемой части разобраны и сохранены
    """
    run_env.listings.append(ListingResult(name='Travel', complete=False, error='HTTP 500'))

    assert cli.main() == cli.EXIT_PARTIAL
