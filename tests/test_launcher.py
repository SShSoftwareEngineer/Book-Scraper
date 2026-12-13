"""
Unit tests for the local launcher (no real processes, containers or Redis are used).
"""

import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from book_scraper.exit_codes import EXIT_FAILED, EXIT_INTERRUPTED, EXIT_OK, EXIT_PARTIAL
from launcher import local_run, runner
from launcher.local_run import LocalServices, ServiceError


class FakeProcess:
    """ Stand-in for subprocess.Popen: remembers what was done to it """

    def __init__(self, exit_code=None, hangs=False):
        self.pid = 4242
        self.returncode = exit_code  # None = still running
        self.hangs = hangs  # does not stop on terminate(), only on kill()
        self.calls = []

    def poll(self):
        """ Still running (None) or the exit code """
        return self.returncode

    def terminate(self):
        """ Stops at once, unless the process was made to ignore it """
        self.calls.append('terminate')
        if not self.hangs:
            self.returncode = 0

    def wait(self, timeout=None):
        """ Returns the exit code, or times out while the process is still running """
        if self.returncode is None:
            self.calls.append('wait-timeout')
            raise subprocess.TimeoutExpired('fake', timeout)
        return self.returncode

    def kill(self):
        """ Stops the process for good """
        self.calls.append('kill')
        self.returncode = -9


@pytest.fixture(name='env')
def fixture_env(monkeypatch, tmp_path):
    """ Fake everything the launcher touches; returns the recorders for the assertions """
    env = SimpleNamespace(commands=[], processes=[], compose_calls=[], redis_answers=[True], port_in_use=False,
                          migrations_ok=True, docker_ok=True, compose_up_ok=True, process_factory=FakeProcess)

    def fake_popen(command, **_kwargs):
        env.commands.append(command)
        proc = env.process_factory()
        env.processes.append(proc)
        return proc

    def fake_ping(_host, _port):
        # the last answer is repeated when the list is used up / последний ответ повторяется, когда список кончился
        return env.redis_answers.pop(0) if len(env.redis_answers) > 1 else env.redis_answers[0]

    monkeypatch.setattr(local_run, 'LOGS_DIR', tmp_path / 'logs' / 'local')
    monkeypatch.setattr(local_run.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(local_run.subprocess, 'Popen', fake_popen)
    monkeypatch.setattr(local_run, 'is_port_in_use', lambda _port: env.port_in_use)
    monkeypatch.setattr(local_run, 'ping_redis', fake_ping)
    monkeypatch.setattr(local_run, 'run_migrations', lambda: env.migrations_ok)
    monkeypatch.setattr(local_run, 'docker_available', lambda: env.docker_ok)
    monkeypatch.setattr(local_run, 'compose_up',
                        lambda services: env.compose_calls.append(('up', services)) or env.compose_up_ok)
    monkeypatch.setattr(local_run, 'compose_stop',
                        lambda services: env.compose_calls.append(('stop', services)) or True)
    return env


# ---------------------------------------------------------------- run_migrations / run_scraper

def test_run_migrations_runs_alembic_upgrade_head(monkeypatch):
    """ Test that the launcher calls `alembic upgrade head` with the launcher's Python and reports success. """
    calls = []

    def fake_run(command, check):
        calls.append((command, check))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(local_run.subprocess, 'run', fake_run)

    assert local_run.run_migrations() is True
    assert calls == [([sys.executable, '-m', 'alembic', 'upgrade', 'head'], False)]


def test_run_migrations_reports_failure_on_nonzero_exit_code(monkeypatch, capsys):
    """ Test that a failed migration (e.g. PostgreSQL is down) is reported as False with a message. """
    monkeypatch.setattr(local_run.subprocess, 'run', lambda command, check: SimpleNamespace(returncode=1))

    assert local_run.run_migrations() is False
    assert 'Database migration failed' in capsys.readouterr().out


def test_run_migrations_reports_failure_when_alembic_cannot_start(monkeypatch, capsys):
    """ Test that an OS error while starting the process is reported as False instead of crashing the launcher. """

    def fake_run(command, check):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(local_run.subprocess, 'run', fake_run)

    assert local_run.run_migrations() is False
    assert 'Could not start alembic' in capsys.readouterr().out


@pytest.mark.parametrize('code', [0, 1, 2])
def test_run_scraper_returns_the_scraper_exit_code(monkeypatch, code):
    """ Test that the scraper runs as `python -m book_scraper` and its exit code is returned as it is. """
    calls = []

    def fake_run(command, check):
        calls.append((command, check))
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(local_run.subprocess, 'run', fake_run)

    assert local_run.run_scraper() == code
    assert calls == [([sys.executable, '-m', 'book_scraper'], False)]


def test_run_scraper_fails_when_it_cannot_start(monkeypatch):
    """ Test that an OS error while starting the scraper gives EXIT_FAILED instead of an exception. """

    def fake_run(command, check):
        raise PermissionError(command[0])

    monkeypatch.setattr(local_run.subprocess, 'run', fake_run)

    assert local_run.run_scraper() == EXIT_FAILED


# ---------------------------------------------------------------- LocalServices: start

def test_start_runs_worker_beat_and_flower_with_the_launcher_python(env):
    """ Test that the three Celery services start in order from the launcher's Python, logs go to logs/local. """
    with LocalServices() as services:
        assert list(services.processes) == ['Celery Worker', 'Celery Beat', 'Flower']

    worker, beat, flower = env.commands
    for command in env.commands:
        assert command[:5] == [sys.executable, '-m', 'celery', '-A', 'book_scraper.celery_app']
    assert worker[5] == 'worker'
    assert '--pool=threads' in worker
    assert any(arg.startswith('--logfile=') and arg.endswith('local/worker.log') for arg in worker)
    assert beat[5] == 'beat'
    assert any(arg.startswith('--logfile=') and arg.endswith('local/beat.log') for arg in beat)
    assert flower[5] == 'flower'
    assert any(arg.startswith('--port=') for arg in flower)


def test_start_creates_the_log_folder(env, tmp_path):
    """ Test that logs/local is created when the launcher starts (not when the module is imported). """
    assert not (tmp_path / 'logs').exists()
    with LocalServices():
        pass
    assert (tmp_path / 'logs' / 'local').is_dir()
    assert env.commands


def test_running_redis_is_used_and_not_stopped(env):
    """ Test that a Redis that already answers is neither started nor stopped by the launcher. """
    env.redis_answers = [True]

    with LocalServices() as services:
        assert services.redis_started is False

    assert env.compose_calls == []


def test_redis_container_is_started_and_stopped_when_redis_does_not_answer(env):
    """ Test that the redis-local container is started when Redis is down and stopped at the end. """
    env.redis_answers = [False, True]  # down before the start, answers after it

    with LocalServices() as services:
        assert services.redis_started is True
        assert env.compose_calls == [('up', ['redis-local'])]

    assert env.compose_calls == [('up', ['redis-local']), ('stop', ['redis-local'])]


def test_missing_docker_is_reported_when_redis_is_down(env):
    """ Test that Redis down + no `docker` command gives a clear error and nothing is started. """
    env.redis_answers = [False]
    env.docker_ok = False

    with pytest.raises(ServiceError, match='docker'):
        with LocalServices():
            pass

    assert not env.commands
    assert env.compose_calls == []


def test_failed_redis_container_start_is_an_error_and_is_cleaned_up(env):
    """ Test that a failed `compose up` is an error and the half-started container is stopped. """
    env.redis_answers = [False]
    env.compose_up_ok = False

    with pytest.raises(ServiceError, match='redis-local'):
        with LocalServices():
            pass

    assert env.compose_calls == [('up', ['redis-local']), ('stop', ['redis-local'])]
    assert not env.commands


def test_redis_container_that_does_not_answer_is_an_error(env):
    """ Test that a started container with a Redis that still does not answer (wrong REDIS_PORT) is an error. """
    env.redis_answers = [False]

    with pytest.raises(ServiceError, match='REDIS_PORT'):
        with LocalServices():
            pass

    assert ('stop', ['redis-local']) in env.compose_calls


def test_busy_flower_port_stops_the_start_before_anything_is_started(env):
    """ Test that a taken Flower port is reported at once, with nothing started. """
    env.port_in_use = True

    with pytest.raises(ServiceError, match='Flower port'):
        with LocalServices():
            pass

    assert not env.commands
    assert env.compose_calls == []


def test_failed_migrations_stop_the_start(env):
    """ Test that a failed migration is an error and no Celery service is started. """
    env.migrations_ok = False

    with pytest.raises(ServiceError, match='PostgreSQL'):
        with LocalServices():
            pass

    assert not env.commands


def test_service_that_exits_right_away_is_an_error_and_the_started_ones_are_stopped(env):
    """ Test that a service which dies at the start (e.g. Beat) fails the start and the worker is stopped. """
    created = []

    def factory():
        proc = FakeProcess(exit_code=3 if len(created) == 1 else None)  # the second one (Beat) dies
        created.append(proc)
        return proc

    env.process_factory = factory

    with pytest.raises(ServiceError, match='Celery Beat'):
        with LocalServices():
            pass

    worker = created[0]
    assert 'terminate' in worker.calls
    assert len(created) == 2  # Flower was not started


# ---------------------------------------------------------------- LocalServices: stop

def test_stop_terminates_started_processes_in_reverse_order(env):
    """ Test that the services are stopped in the reverse order of the start. """
    order = []
    env.process_factory = lambda: SimpleNamespace(
        pid=1, poll=lambda: None, wait=lambda timeout=None: 0, kill=lambda: None,
        terminate=lambda: order.append(len(order)))

    with LocalServices():
        pass

    assert order == [0, 1, 2]
    assert len(env.processes) == 3


def test_stop_runs_once_even_if_called_again(env):
    """ Test that a second stop() does nothing: nothing is terminated twice and Redis is not stopped twice. """
    env.redis_answers = [False, True]

    with LocalServices() as services:
        pass
    services.stop()
    services.stop()

    assert [proc.calls for proc in env.processes] == [['terminate']] * 3
    assert env.compose_calls.count(('stop', ['redis-local'])) == 1


def test_stop_runs_when_the_body_raises(env):
    """ Test that the services are stopped also when the code inside `with` fails or is interrupted. """
    for error in (RuntimeError('boom'), KeyboardInterrupt()):
        env.processes.clear()
        with pytest.raises(type(error)):
            with LocalServices():
                raise error
        assert [proc.calls for proc in env.processes] == [['terminate']] * 3


def test_stop_kills_a_process_that_does_not_terminate(env):
    """ Test that a process which ignores terminate() is killed after the timeout. """
    env.process_factory = lambda: FakeProcess(hangs=True)

    with LocalServices():
        pass

    assert all(proc.calls == ['terminate', 'wait-timeout', 'kill'] for proc in env.processes)


def test_stop_ignores_ctrl_c_while_stopping(env, monkeypatch):  # pylint: disable=unused-argument
    """ Test that SIGINT is ignored during the stop and the previous handler is restored afterwards. """
    changes = []
    monkeypatch.setattr(runner.signal, 'signal',
                        lambda signum, handler: changes.append((signum, handler)) or 'previous-handler')

    with LocalServices():
        pass

    assert changes == [(signal.SIGINT, signal.SIG_IGN), (signal.SIGINT, 'previous-handler')]


# ---------------------------------------------------------------- main

class FakeServices:
    """ Stand-in for LocalServices in the tests of main(): records the stop, can fail at the start """
    start_error: BaseException | None = None
    instances: list['FakeServices'] = []

    def __init__(self):
        self.stopped = False
        FakeServices.instances.append(self)

    def __enter__(self):
        if FakeServices.start_error:
            raise FakeServices.start_error
        return self

    def __exit__(self, *_args):
        self.stopped = True

    def print_status(self):
        """ The real one prints the status table """


@pytest.fixture(name='main_env')
def fixture_main_env(monkeypatch):
    """ Fake the services, the scraper and the signals for main() """
    FakeServices.start_error = None
    FakeServices.instances = []
    handlers = {}
    state = SimpleNamespace(scraper_result=EXIT_OK, handlers=handlers, drain_calls=[])

    def fake_scraper():
        if isinstance(state.scraper_result, BaseException):
            raise state.scraper_result
        return state.scraper_result

    monkeypatch.setattr(local_run, 'LocalServices', FakeServices)
    monkeypatch.setattr(local_run, 'run_scraper', fake_scraper)
    monkeypatch.setattr(local_run, 'wait_for_cache_drain', lambda *args, **kwargs: state.drain_calls.append(args))

    def fake_signal(signum, handler):
        handlers[signum] = handler

    monkeypatch.setattr(runner.signal, 'signal', fake_signal)
    return state


@pytest.mark.parametrize('code', [EXIT_OK, EXIT_FAILED, EXIT_PARTIAL])
def test_main_returns_the_scraper_exit_code(main_env, code):
    """ Test that the launcher exits with the exit code of the scraper (0, 1 or 2) and waits for the cache. """
    main_env.scraper_result = code

    assert local_run.main() == code
    assert FakeServices.instances[0].stopped is True
    assert len(main_env.drain_calls) == 1


def test_main_returns_failed_when_a_service_does_not_start(main_env, capsys):
    """ Test that a start error is printed and gives EXIT_FAILED, and the scraper is not run. """
    FakeServices.start_error = ServiceError('Flower port 5555 is already in use')
    main_env.scraper_result = RuntimeError('the scraper must not run')

    assert local_run.main() == EXIT_FAILED
    assert 'Flower port 5555 is already in use' in capsys.readouterr().out
    assert not main_env.drain_calls


def test_main_returns_130_on_ctrl_c_and_still_stops_the_services(main_env):
    """ Test that Ctrl+C during the scraper gives EXIT_INTERRUPTED (130) and the services are stopped. """
    main_env.scraper_result = KeyboardInterrupt()

    assert local_run.main() == EXIT_INTERRUPTED == 130
    assert FakeServices.instances[0].stopped is True


def test_sigterm_is_handled_like_ctrl_c(main_env):
    """ Test that SIGTERM is turned into KeyboardInterrupt, so the stop runs the same way. """
    local_run.main()

    handler = main_env.handlers[signal.SIGTERM]
    with pytest.raises(KeyboardInterrupt):
        handler(signal.SIGTERM, None)
