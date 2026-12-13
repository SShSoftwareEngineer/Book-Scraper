"""
Unit tests for the helpers of the launchers: ports, `docker compose` calls and Redis (no real Docker or Redis).
"""

import socket
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from launcher import compose, redis_tools
from launcher.ports import is_port_in_use


# ---------------------------------------------------------------- ports

def test_is_port_in_use_sees_a_listening_socket():
    """ Test that a port with a listener is reported as taken and a closed one as free. """
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        server.listen()
        port = server.getsockname()[1]
        assert is_port_in_use(port) is True

    assert is_port_in_use(port) is False


# ---------------------------------------------------------------- compose

@pytest.mark.parametrize('output, expected', [
    ('Error response from daemon: Conflict. The container name "/redis-local-book-scraper" is already in use by '
     'container "abc"', 'already exists'),
    ('Bind for 0.0.0.0:6379 failed: port is already allocated', 'host port'),
    ('listen tcp4 0.0.0.0:6379: bind: Only one usage of each socket address', 'host port'),
    ('error during connect: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file', 'Docker Desktop'),
    ('Cannot connect to the Docker daemon at unix:///var/run/docker.sock', 'Docker Desktop'),
])
def test_explain_compose_error_recognizes_known_errors(output, expected):
    """ Test that name conflicts, taken ports and a stopped Docker give a hint. """
    hint = compose.explain_compose_error(output)

    assert hint is not None
    assert expected in hint


def test_explain_compose_error_returns_none_for_unknown_errors():
    """ Test that an unknown error has no hint (the compose output itself is shown anyway). """
    assert compose.explain_compose_error('something unexpected') is None


def test_docker_available_checks_path(monkeypatch):
    """ Test that docker_available follows shutil.which. """
    monkeypatch.setattr(compose.shutil, 'which', lambda name: 'C:/docker.exe' if name == 'docker' else None)
    assert compose.docker_available() is True

    monkeypatch.setattr(compose.shutil, 'which', lambda name: None)
    assert compose.docker_available() is False


class FakeComposeProcess:
    """ Stand-in for the `docker compose` process: a context manager with an output stream """
    commands: list[list[str]] = []
    output = ''
    code = 0

    def __init__(self, command, **_kwargs):
        FakeComposeProcess.commands.append(command)
        self.stdout = iter(FakeComposeProcess.output.splitlines(keepends=True))

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    @staticmethod
    def wait():
        """ Exit code of the process """
        return FakeComposeProcess.code


@pytest.fixture(name='fake_compose')
def fixture_fake_compose(monkeypatch):
    """ Replace the `docker compose` process and reset its state """
    FakeComposeProcess.commands = []
    FakeComposeProcess.output = ''
    FakeComposeProcess.code = 0
    monkeypatch.setattr(compose.subprocess, 'Popen', FakeComposeProcess)
    return FakeComposeProcess


def test_compose_up_waits_for_healthy_services(fake_compose, capsys):
    """ Test the command of compose_up and that the compose output is shown to the user. """
    fake_compose.output = ' Container redis-local-book-scraper  Started\n'

    assert compose.compose_up(['redis-local']) is True
    assert fake_compose.commands == [['docker', 'compose', 'up', '-d', '--wait', 'redis-local']]
    assert 'redis-local-book-scraper  Started' in capsys.readouterr().out


def test_compose_up_can_build_images(fake_compose):
    """ Test that build=True adds --build. """
    compose.compose_up(['scraper'], build=True)

    assert fake_compose.commands == [['docker', 'compose', 'up', '-d', '--wait', '--build', 'scraper']]


def test_compose_up_failure_prints_the_hint(fake_compose, capsys):
    """ Test that a failed call returns False and prints the hint for a known error. """
    fake_compose.code = 1
    fake_compose.output = 'Bind for 0.0.0.0:6379 failed: port is already allocated\n'

    assert compose.compose_up(['redis-local']) is False
    out = capsys.readouterr().out
    assert 'failed (exit code 1)' in out
    assert 'Hint:' in out


def test_compose_stop_runs_stop_for_the_services(fake_compose):
    """ Test the command of compose_stop. """
    assert compose.compose_stop(['redis-local']) is True
    assert fake_compose.commands == [['docker', 'compose', 'stop', 'redis-local']]


def test_compose_up_without_wait_for_the_whole_stack(fake_compose):
    """ Test that wait=False drops --wait and an empty service list starts the whole stack. """
    assert compose.compose_up([], build=True, wait=False) is True
    assert fake_compose.commands == [['docker', 'compose', 'up', '-d', '--build']]


def test_compose_remove_removes_only_stopped_containers(fake_compose):
    """ Test the command of compose_remove (`rm -f` leaves a running container alone). """
    assert compose.compose_remove(['scraper']) is True
    assert fake_compose.commands == [['docker', 'compose', 'rm', '-f', 'scraper']]


@pytest.mark.parametrize('output', [
    'service "migrate" didn\'t complete successfully: exit 1',
    'dependency failed to start: container migrate-book-scraper exited (1)',
])
def test_explain_compose_error_points_to_the_migrate_logs(output):
    """ Test that a failed migrate service gives the hint with the command that shows the reason. """
    hint = compose.explain_compose_error(output)

    assert hint is not None
    assert 'docker compose logs migrate' in hint


def test_explain_compose_error_handles_other_failed_dependencies():
    """ Test that another failed service gives the general hint. """
    hint = compose.explain_compose_error('service "redis" didn\'t complete successfully: exit 1')

    assert hint is not None
    assert 'logs <service>' in hint


class FakeRun:  # pylint: disable=too-few-public-methods
    """ Stand-in for subprocess.run: answers the prepared (code, stdout, stderr) per command """

    def __init__(self, answers):
        self.answers = answers
        self.commands = []

    def __call__(self, command, **_kwargs):
        self.commands.append(command)
        code, out, err = self.answers.pop(0)
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)


def test_compose_services_lists_the_services(monkeypatch):
    """ Test that `config --services` output is turned into a set of names. """
    run = FakeRun([(0, 'redis\npostgres\n\nscraper\n', '')])
    monkeypatch.setattr(compose.subprocess, 'run', run)

    assert compose.compose_services() == {'redis', 'postgres', 'scraper'}
    assert run.commands == [['docker', 'compose', 'config', '--services']]


def test_compose_running_services_asks_only_for_running_ones(monkeypatch):
    """ Test the command of compose_running_services. """
    run = FakeRun([(0, 'redis\n', '')])
    monkeypatch.setattr(compose.subprocess, 'run', run)

    assert compose.compose_running_services() == {'redis'}
    assert run.commands == [['docker', 'compose', 'ps', '--services', '--status', 'running']]


def test_compose_query_failure_prints_the_hint_and_returns_none(monkeypatch, capsys):
    """ Test that a failed query (Docker is down) gives None and the hint. """
    monkeypatch.setattr(compose.subprocess, 'run',
                        FakeRun([(1, '', 'error during connect: open //./pipe/dockerDesktopLinuxEngine')]))

    assert compose.compose_services() is None
    out = capsys.readouterr().out
    assert 'failed (exit code 1)' in out
    assert 'Docker Desktop' in out


def test_compose_query_reports_missing_docker(monkeypatch, capsys):
    """ Test that a missing `docker` command in a query gives None, not an exception. """

    def fake_run(command, **_kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(compose.subprocess, 'run', fake_run)

    assert compose.compose_running_services() is None
    assert 'Could not run docker' in capsys.readouterr().out


@pytest.mark.parametrize('state, expected', [('exited 2', 2), ('exited 0', 0), ('running 0', None),
                                             ('exited -1', -1)])
def test_container_exit_code_reads_the_state_of_the_container(monkeypatch, state, expected):
    """ Test that the exit code is returned for a stopped container only (a running one has none yet). """
    run = FakeRun([(0, 'abc123\n', ''), (0, state + '\n', '')])
    monkeypatch.setattr(compose.subprocess, 'run', run)

    assert compose.container_exit_code('scraper') == expected
    assert run.commands[0] == ['docker', 'compose', 'ps', '--all', '--quiet', 'scraper']
    assert run.commands[1][:2] == ['docker', 'inspect']


def test_container_exit_code_is_none_without_a_container(monkeypatch):
    """ Test that a service without a container (ps prints nothing) has no exit code. """
    monkeypatch.setattr(compose.subprocess, 'run', FakeRun([(0, '', '')]))

    assert compose.container_exit_code('scraper') is None


def test_follow_logs_runs_compose_logs_follow(monkeypatch):
    """ Test the command of follow_logs: follow, without the service prefix. """
    run = FakeRun([(0, '', '')])
    monkeypatch.setattr(compose.subprocess, 'run', run)

    assert compose.follow_logs('scraper') == 0
    assert run.commands == [['docker', 'compose', 'logs', '--follow', '--no-log-prefix', 'scraper']]


def test_compose_reports_missing_docker_instead_of_crashing(monkeypatch, capsys):
    """ Test that a missing `docker` command is reported as a failure, not as an exception. """

    def fake_popen(command, **_kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(compose.subprocess, 'Popen', fake_popen)

    assert compose.compose_stop(['redis-local']) is False
    assert 'Could not run docker compose' in capsys.readouterr().out


# ---------------------------------------------------------------- redis_tools

class FakeRedis:
    """ Stand-in for redis.Redis: answers PING or fails, and lists the cache keys that are left """
    ping_error = None
    keys_per_scan = [0]

    def __init__(self, **_kwargs):
        pass

    def ping(self):
        """ Answers PING or raises the prepared error """
        if FakeRedis.ping_error:
            raise FakeRedis.ping_error
        return True

    def scan_iter(self, match, count):  # pylint: disable=unused-argument
        """ Yields as many keys as the prepared list says for this check """
        left = FakeRedis.keys_per_scan.pop(0) if len(FakeRedis.keys_per_scan) > 1 else FakeRedis.keys_per_scan[0]
        return iter(range(left))


@pytest.fixture(name='fake_redis')
def fixture_fake_redis(monkeypatch):
    """ Replace redis.Redis and the pause between the checks """
    FakeRedis.ping_error = None
    FakeRedis.keys_per_scan = [0]
    monkeypatch.setattr(redis_tools.redis, 'Redis', FakeRedis)
    monkeypatch.setattr(redis_tools.time, 'sleep', lambda _seconds: None)
    return FakeRedis


def test_ping_redis_true_when_redis_answers(fake_redis):  # pylint: disable=unused-argument
    """ Test that an answering Redis is reported as available. """
    assert redis_tools.ping_redis('localhost', 6379) is True


def test_ping_redis_false_when_connection_fails(fake_redis):
    """ Test that a refused connection and an OS error are reported as False, not raised. """
    fake_redis.ping_error = RedisConnectionError('refused')
    assert redis_tools.ping_redis('localhost', 6379) is False

    fake_redis.ping_error = OSError('network down')
    assert redis_tools.ping_redis('localhost', 6379) is False


def test_wait_for_cache_drain_does_not_wait_for_an_empty_cache(fake_redis, capsys):
    """ Test that an empty cache means no waiting and no message. """
    fake_redis.keys_per_scan = [0]

    redis_tools.wait_for_cache_drain('localhost', 6379, 2, timeout=10)

    assert capsys.readouterr().out == ''


def test_wait_for_cache_drain_waits_until_the_books_are_saved(fake_redis, capsys):
    """ Test that the launcher waits while books are in the cache and reports when it is empty. """
    fake_redis.keys_per_scan = [3, 2, 0]

    redis_tools.wait_for_cache_drain('localhost', 6379, 2, timeout=10)

    out = capsys.readouterr().out
    assert '3 book(s) left in the cache' in out
    assert 'Cache is empty, all books are saved' in out


def test_wait_for_cache_drain_gives_up_after_the_timeout(fake_redis, capsys):
    """ Test that books still in the cache after the timeout are reported, not waited for forever. """
    fake_redis.keys_per_scan = [3]

    redis_tools.wait_for_cache_drain('localhost', 6379, 2, timeout=0)

    assert '3 book(s) are still in the cache' in capsys.readouterr().out


def test_wait_for_cache_drain_reports_a_redis_error(monkeypatch, capsys):
    """ Test that a Redis error while checking the cache is printed and does not crash the launcher. """

    def broken_redis(**_kwargs):
        raise OSError('network down')

    monkeypatch.setattr(redis_tools.redis, 'Redis', broken_redis)

    redis_tools.wait_for_cache_drain('localhost', 6379, 2, timeout=10)

    assert 'Could not check the cache' in capsys.readouterr().out
