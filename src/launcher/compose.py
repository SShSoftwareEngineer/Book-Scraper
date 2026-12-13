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
    return None


def _echo(line: str) -> None:
    """ Print a line of the compose output; characters the console cannot show are replaced """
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
    """ Run `docker compose <args>`; on failure print the hint (if the error is known) and return False """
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


def compose_up(services: list[str], build: bool = False) -> bool:
    """
    Start the services in the background and wait until they are healthy (`up -d --wait`)
    Запускает сервисы в фоне и ждёт, пока они станут healthy (`up -d --wait`)

    Args:
        services: Names of the compose services (a service of a profile starts when it is named)
        build: Build the images before the start
    Returns:
        bool: True if the services are up and healthy
    """
    args = ['up', '-d', '--wait']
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
