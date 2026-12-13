"""
Unit tests for the Docker launcher (no real Docker, containers or Redis are used).
"""

import signal
from types import SimpleNamespace

import pytest

from book_scraper.exit_codes import EXIT_FAILED, EXIT_INTERRUPTED, EXIT_OK, EXIT_PARTIAL
from launcher import docker_run, runner
from launcher.docker_run import DockerServices, ServiceError

ALL_SERVICES = {'redis', 'postgres', 'migrate', 'celery_worker', 'celery_beat', 'flower', 'scraper'}


@pytest.fixture(name='env')
def fixture_env(monkeypatch, tmp_path):
    """ Fake everything the launcher touches; returns the recorders for the assertions """
    env = SimpleNamespace(calls=[], services=set(ALL_SERVICES), running=set(), busy_ports=set(), docker_ok=True,
                          up_ok=True, remove_ok=True, logs_error=None, exit_code=EXIT_OK, drain_calls=[])

    def fake_up(services, build=False, wait=True):
        env.calls.append(('up', services, build, wait))
        return env.up_ok

    def fake_follow(service):
        env.calls.append(('logs', service))
        if env.logs_error:
            raise env.logs_error
        return 0

    monkeypatch.setattr(docker_run, 'LOGS_DIR', tmp_path / 'logs' / 'docker')
    monkeypatch.setattr(docker_run, 'docker_available', lambda: env.docker_ok)
    monkeypatch.setattr(docker_run, 'compose_services', lambda: set(env.services) if env.services is not None else None)
    monkeypatch.setattr(docker_run, 'compose_running_services',
                        lambda: set(env.running) if env.running is not None else None)
    monkeypatch.setattr(docker_run, 'is_port_in_use', lambda port: port in env.busy_ports)
    monkeypatch.setattr(docker_run, 'compose_remove',
                        lambda services: env.calls.append(('rm', services)) or env.remove_ok)
    monkeypatch.setattr(docker_run, 'compose_up', fake_up)
    monkeypatch.setattr(docker_run, 'compose_stop', lambda services: env.calls.append(('stop', services)) or True)
    monkeypatch.setattr(docker_run, 'follow_logs', fake_follow)
    monkeypatch.setattr(docker_run, 'container_exit_code', lambda service: env.exit_code)
    monkeypatch.setattr(docker_run, 'wait_for_cache_drain', lambda *args, **kwargs: env.drain_calls.append(args))
    return env


# ---------------------------------------------------------------- start

def test_start_builds_and_starts_the_whole_stack_without_wait(env):
    """ Test that the old scraper container is removed, then `up -d --build` runs for the whole stack, no --wait. """
    with DockerServices():
        assert env.calls == [('rm', ['scraper']), ('up', [], True, False)]


def test_start_creates_the_log_folder_before_compose_up(env, monkeypatch, tmp_path):  # pylint: disable=unused-argument
    """ Test that logs/docker is created by the launcher (as the host user), before compose could create it as root. """
    created_before_up = []
    fake_up = docker_run.compose_up  # the fake of the `env` fixture

    def checking_up(services, build=False, wait=True):
        created_before_up.append((tmp_path / 'logs' / 'docker').is_dir())
        return fake_up(services, build, wait)

    monkeypatch.setattr(docker_run, 'compose_up', checking_up)

    with DockerServices():
        pass

    assert created_before_up == [True]


def test_missing_docker_is_an_error_and_nothing_is_started(env):
    """ Test that a missing `docker` command gives a clear error and no call. """
    env.docker_ok = False

    with pytest.raises(ServiceError, match='docker'):
        with DockerServices():
            pass

    assert env.calls == []


@pytest.mark.parametrize('broken', ['services', 'running'])
def test_unreadable_compose_project_is_an_error(env, broken):
    """ Test that a failure of `docker compose config`/`ps` (Docker down, bad .env) stops the start. """
    setattr(env, broken, None)

    with pytest.raises(ServiceError, match='compose project'):
        with DockerServices():
            pass

    assert env.calls == []


@pytest.mark.parametrize('port, name', [(6380, 'Redis'), (5433, 'PostgreSQL'), (5556, 'Flower')])
def test_busy_port_stops_the_start_before_anything_is_started(env, monkeypatch, port, name):
    """ Test that a taken host port is reported at once and nothing is started or stopped. """
    monkeypatch.setattr(docker_run, 'docker_settings',
                        SimpleNamespace(redis_port=6380, db_port=5433, flower_port=5556))
    env.busy_ports = {port}

    with pytest.raises(ServiceError, match=f'{name} port {port}'):
        with DockerServices():
            pass

    assert env.calls == []


def test_port_of_a_service_that_already_runs_is_not_checked(env, monkeypatch):
    """ Test that the port held by our own running container is not reported as a conflict. """
    monkeypatch.setattr(docker_run, 'docker_settings',
                        SimpleNamespace(redis_port=6380, db_port=5433, flower_port=5556))
    env.running = {'redis'}
    env.busy_ports = {6380}

    with DockerServices():
        pass

    assert ('up', [], True, False) in env.calls


def test_failed_up_is_an_error_and_the_started_part_is_stopped(env):
    """ Test that a failed `compose up` (e.g. the migration failed) is an error and the stack is stopped. """
    env.up_ok = False

    with pytest.raises(ServiceError, match='Could not start'):
        with DockerServices():
            pass

    assert env.calls[-1] == ('stop', sorted(ALL_SERVICES))


def test_failed_removal_of_the_old_scraper_container_is_an_error(env):
    """ Test that the start stops if the old scraper container cannot be removed. """
    env.remove_ok = False

    with pytest.raises(ServiceError, match='old scraper container'):
        with DockerServices():
            pass

    assert ('up', [], True, False) not in env.calls


# ---------------------------------------------------------------- stop

def test_stop_stops_everything_that_was_not_running_before(env):
    """ Test that all services are stopped at the end when nothing was running before the launcher. """
    with DockerServices():
        pass

    assert env.calls[-1] == ('stop', sorted(ALL_SERVICES))


def test_stop_leaves_services_that_were_already_running(env):
    """ Test that a service that was running before the launcher is not stopped, but the scraper always is. """
    env.running = {'redis', 'scraper'}

    with DockerServices():
        pass

    assert env.calls[-1] == ('stop', sorted(ALL_SERVICES - {'redis'}))


def test_stop_runs_once_even_if_called_again(env):
    """ Test that a second stop() does nothing. """
    with DockerServices() as stack:
        pass
    stack.stop()
    stack.stop()

    assert [call for call in env.calls if call[0] == 'stop'] == [('stop', sorted(ALL_SERVICES))]


def test_stop_runs_when_the_body_raises(env):
    """ Test that the stack is stopped also when the code inside `with` fails or is interrupted. """
    for error in (RuntimeError('boom'), KeyboardInterrupt()):
        env.calls.clear()
        with pytest.raises(type(error)):
            with DockerServices():
                raise error
        assert env.calls[-1] == ('stop', sorted(ALL_SERVICES))


def test_stop_ignores_ctrl_c_while_stopping(env, monkeypatch):  # pylint: disable=unused-argument
    """ Test that SIGINT is ignored during the stop and the previous handler is restored afterwards. """
    changes = []
    monkeypatch.setattr(runner.signal, 'signal',
                        lambda signum, handler: changes.append((signum, handler)) or 'previous-handler')

    with DockerServices():
        pass

    assert changes == [(signal.SIGINT, signal.SIG_IGN), (signal.SIGINT, 'previous-handler')]


# ---------------------------------------------------------------- run_scraper

@pytest.mark.parametrize('code', [0, 1, 2])
def test_run_scraper_returns_the_exit_code_of_the_container(env, code):
    """ Test that the logs of the scraper are followed and the container's exit code is returned. """
    env.exit_code = code

    assert docker_run.run_scraper() == code
    assert env.calls == [('logs', 'scraper')]


def test_run_scraper_fails_when_the_exit_code_is_unknown(env, capsys):
    """ Test that an unknown exit code (container not found) is EXIT_FAILED, not a crash. """
    env.exit_code = None

    assert docker_run.run_scraper() == EXIT_FAILED
    assert 'exit code of the scraper container' in capsys.readouterr().out


def test_run_scraper_fails_when_the_logs_cannot_be_read(env):
    """ Test that an OS error from the logs command gives EXIT_FAILED. """
    env.logs_error = FileNotFoundError('docker')

    assert docker_run.run_scraper() == EXIT_FAILED


# ---------------------------------------------------------------- main

@pytest.fixture(name='main_env')
def fixture_main_env(env, monkeypatch):
    """ Fake the signals for main(); the rest comes from `env` """
    handlers = {}
    monkeypatch.setattr(runner.signal, 'signal', lambda signum, handler: handlers.update({signum: handler}))
    env.handlers = handlers
    return env


@pytest.mark.parametrize('code', [EXIT_OK, EXIT_FAILED, EXIT_PARTIAL])
def test_main_returns_the_scraper_exit_code(main_env, code):
    """ Test that the launcher exits with the exit code of the scraper, waits for the cache and stops the stack. """
    main_env.exit_code = code

    assert docker_run.main() == code
    assert len(main_env.drain_calls) == 1
    assert main_env.calls[-1][0] == 'stop'


def test_main_returns_failed_when_the_stack_does_not_start(main_env, capsys):
    """ Test that a start error is printed and gives EXIT_FAILED, and the scraper logs are not read. """
    main_env.up_ok = False

    assert docker_run.main() == EXIT_FAILED
    assert 'Could not start the Docker stack' in capsys.readouterr().out
    assert ('logs', 'scraper') not in main_env.calls
    assert not main_env.drain_calls


def test_main_returns_130_on_ctrl_c_and_still_stops_the_stack(main_env):
    """ Test that Ctrl+C while following the scraper gives EXIT_INTERRUPTED (130) and the stack is stopped. """
    main_env.logs_error = KeyboardInterrupt()

    assert docker_run.main() == EXIT_INTERRUPTED == 130
    assert main_env.calls[-1][0] == 'stop'


def test_sigterm_is_handled_like_ctrl_c(main_env):
    """ Test that SIGTERM is turned into KeyboardInterrupt, so the stop runs the same way. """
    docker_run.main()

    handler = main_env.handlers[signal.SIGTERM]
    with pytest.raises(KeyboardInterrupt):
        handler(signal.SIGTERM, None)
