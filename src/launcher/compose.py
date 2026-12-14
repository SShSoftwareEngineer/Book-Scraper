"""
Calls of `docker compose` for the launchers, with a clear hint when the call fails
Вызовы `docker compose` для launcher'ов с понятной подсказкой при ошибке

The launchers run from the project root, where `docker-compose.yml` and `.env` are (compose reads both from there).
Launcher'ы запускаются из корня проекта, где лежат `docker-compose.yml` и `.env` (compose читает оба оттуда).
"""

import shutil
import subprocess
import sys


def docker_available() -> bool:
    """
    Check that the `docker` command is installed
    Проверяет, что команда `docker` установлена

    Returns:
        bool: True if `docker` is found in PATH
    """
    return shutil.which('docker') is not None


def explain_compose_error(output: str) -> str | None:
    """
    Turn the error output of `docker compose` into a hint for the user
    Превращает вывод ошибки `docker compose` в подсказку для пользователя

    Args:
        output: Text that `docker compose` printed to the error stream
    Returns:
        str | None: The hint, or None if the error is not a known one
    """
    text = output.lower()
    if 'is already in use by container' in text or 'conflict. the container name' in text:
        return ('A container with this name already exists (probably created outside docker compose). '
                'Remove it in Docker Desktop or with `docker rm <name>` and run again')
    if any(sign in text for sign in ('port is already allocated', 'ports are not available', 'address already in use',
                                     'only one usage of each socket address')):
        return ('A host port is already taken by another program or container. Stop it or change the port '
                '(REDIS_PORT, FLOWER_PORT or the DOCKER_* ports in .env)')
    if any(sign in text for sign in ('error during connect', 'cannot connect to the docker daemon',
                                     'docker daemon is not running', 'pipe/docker')):
        return 'Docker is not running. Start Docker Desktop and run again'
    if 'migrate' in text and ("didn't complete successfully" in text or 'dependency failed to start' in text):
        return 'The database migration failed: see `docker compose logs migrate` (check the DB_* settings in .env)'
    if 'dependency failed to start' in text or "didn't complete successfully" in text:
        return 'A service failed to start: see `docker compose logs <service>` for the reason'
    return None


def _echo(line: str) -> None:
    """
    Print a line of the compose output; characters the console cannot show are replaced
    Печатает строку вывода compose; символы, которые консоль не может показать, заменяются

    Args:
        line: Line of the output, with its line break
    """
    encoding = sys.stdout.encoding or 'utf-8'
    sys.stdout.write(line.encode(encoding, errors='replace').decode(encoding, errors='replace'))
    sys.stdout.flush()


def _run_compose(args: list[str]) -> tuple[int, str]:
    """
    Run `docker compose <args>`, show its output as it comes and keep it for the error hint
    Запускает `docker compose <args>`, показывает вывод по мере появления и сохраняет его для подсказки при ошибке

    Args:
        args: Arguments after `docker compose`
    Returns:
        tuple[int, str]: Return code and the text compose printed (progress and errors go to the error stream)
    """
    lines: list[str] = []
    with subprocess.Popen(['docker', 'compose', *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding='utf-8', errors='replace') as proc:
        if proc.stdout is not None:
            for line in proc.stdout:
                lines.append(line)
                _echo(line)
        return proc.wait(), ''.join(lines)


def _run_checked(args: list[str]) -> bool:
    """
    Run `docker compose <args>`; on failure print the hint (if the error is known) and return False
    Запускает `docker compose <args>`; при ошибке печатает подсказку (если ошибка известна) и возвращает False

    Args:
        args: Arguments after `docker compose`
    Returns:
        bool: True if compose finished with exit code 0
    """
    try:
        code, output = _run_compose(args)
    except OSError as err:
        print(f'Could not run docker compose: {err}')
        return False
    if code == 0:
        return True
    print(f'`docker compose {" ".join(args)}` failed (exit code {code})')
    hint = explain_compose_error(output)
    if hint:
        print(f'Hint: {hint}')
    return False


def compose_up(services: list[str], build: bool = False, wait: bool = True) -> bool:
    """
    Start the services in the background (`up -d`), by default also wait until they are healthy (`--wait`)
    Запускает сервисы в фоне (`up -d`), по умолчанию ещё и ждёт, пока они станут healthy (`--wait`)

    Args:
        services: Names of the compose services (a service of a profile starts when it is named); empty = all
        build: Build the images before the start
        wait: Wait until the services are healthy (not for a stack with one-shot services: they exit by design)
    Returns:
        bool: True if the services are up (and healthy, if waited for)
    """
    args = ['up', '-d']
    if wait:
        args.append('--wait')
    if build:
        args.append('--build')
    return _run_checked([*args, *services])


def compose_stop(services: list[str]) -> bool:
    """
    Stop the services (the containers stay, so the next start is fast)
    Останавливает сервисы (контейнеры остаются, поэтому следующий запуск быстрый)

    Args:
        services: Names of the compose services
    Returns:
        bool: True if the services are stopped
    """
    return _run_checked(['stop', *services])


def compose_remove(services: list[str]) -> bool:
    """
    Remove the stopped containers of the services (a running container is left alone)
    Удаляет остановленные контейнеры сервисов (работающий контейнер не трогает)

    Args:
        services: Names of the compose services
    Returns:
        bool: True if the call succeeded
    """
    return _run_checked(['rm', '-f', *services])


def _query(command: list[str]) -> list[str] | None:
    """
    Run a `docker` command quietly and return the non-empty lines of its output, None if it failed
    Выполняет команду `docker` без вывода и возвращает непустые строки её вывода, None при ошибке

    Args:
        command: The command with its arguments
    Returns:
        list[str] | None: Stripped non-empty lines of the output, None if the command failed
    """
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                check=False)
    except OSError as err:
        print(f'Could not run docker: {err}')
        return None
    if result.returncode != 0:
        print(f'`{" ".join(command)}` failed (exit code {result.returncode})')
        _echo(result.stderr)
        hint = explain_compose_error(result.stderr)
        if hint:
            print(f'Hint: {hint}')
        return None
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def compose_services() -> set[str] | None:
    """
    Names of all services of the stack that start without a profile (the `redis-local` service is not among them)
    Имена всех сервисов стека, которые стартуют без профиля (службы `redis-local` среди них нет)

    Returns:
        set[str] | None: The names, None if compose failed (e.g. Docker is not running or `.env` lacks a variable)
    """
    lines = _query(['docker', 'compose', 'config', '--services'])
    return None if lines is None else set(lines)


def compose_running_services() -> set[str] | None:
    """
    Names of the services that are running now
    Имена сервисов, которые работают сейчас

    Returns:
        set[str] | None: The names, None if compose failed
    """
    lines = _query(['docker', 'compose', 'ps', '--services', '--status', 'running'])
    return None if lines is None else set(lines)


def follow_logs(service: str) -> int:
    """
    Show the logs of a service as they appear; returns when the container of the service exits
    Показывает логи сервиса по мере появления; возвращается, когда контейнер сервиса завершается

    Args:
        service: Name of the compose service
    Returns:
        int: Exit code of `docker compose logs`
    """
    return subprocess.run(['docker', 'compose', 'logs', '--follow', '--no-log-prefix', service], check=False).returncode


def container_exit_code(service: str) -> int | None:
    """
    Exit code of the (stopped) container of a service
    Код возврата (остановленного) контейнера сервиса

    Args:
        service: Name of the compose service
    Returns:
        int | None: The exit code, None if the container is not found or still running
    """
    ids = _query(['docker', 'compose', 'ps', '--all', '--quiet', service])
    if not ids:
        return None
    states = _query(['docker', 'inspect', '--format', '{{.State.Status}} {{.State.ExitCode}}', ids[0]])
    if not states:
        return None
    status, _, code = states[0].partition(' ')
    return int(code) if status == 'exited' and code.lstrip('-').isdigit() else None
