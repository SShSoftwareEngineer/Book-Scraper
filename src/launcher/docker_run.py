"""
Launcher of the Docker mode (`book-scraper-docker`): the whole stack runs in containers of docker-compose.yml
Launcher Docker-режима (`book-scraper-docker`): весь стек работает в контейнерах docker-compose.yml

Steps: check Docker and the host ports -> `docker compose up -d --build` (the `migrate` service applies the database
migrations, the others wait for it) -> follow the logs of the `scraper` service -> exit code of its container -> wait
until the cache is empty -> stop what was started.
Шаги: проверка Docker и портов хоста -> `docker compose up -d --build` (миграции БД применяет служба `migrate`,
остальные её ждут) -> логи службы `scraper` -> код возврата её контейнера -> ожидание пустого кэша -> остановка
запущенного.

Run it from the project root (`docker-compose.yml` and `.env` are looked up there).
Запускайте из корня проекта (там ищутся `docker-compose.yml` и `.env`).
"""

import sys
from pathlib import Path

from book_scraper.config import docker_settings, redis_settings, scraper_settings
from book_scraper.exit_codes import EXIT_FAILED
from launcher.compose import (compose_remove, compose_running_services, compose_services, compose_stop, compose_up,
                              container_exit_code, docker_available, follow_logs)
from launcher.ports import is_port_in_use
from launcher.redis_tools import wait_for_cache_drain
from launcher.runner import LINE, ServiceError, ServiceStack, run_mode

SCRAPER_SERVICE = 'scraper'  # the one-shot service that runs the scraper / одноразовая служба со скрейпером
LOGS_DIR = Path('logs') / 'docker'  # logs of the Docker services on the host / логи Docker-сервисов на хосте
# The published ports of the containers are on this host / Порты контейнеров опубликованы на этом хосте
HOST = 'localhost'


def published_ports() -> dict[str, tuple[str, int]]:
    """
    Host ports of the stack: compose service -> (name for messages, port)
    Порты хоста стека: служба compose -> (имя для сообщений, порт)

    Returns:
        dict[str, tuple[str, int]]: The ports come from the DOCKER_* settings, like in docker-compose.yml
    """
    return {
        'redis': ('Redis', docker_settings.redis_port),
        'postgres': ('PostgreSQL', docker_settings.db_port),
        'flower': ('Flower', docker_settings.flower_port),
    }


class DockerServices(ServiceStack):
    """
    Services of the Docker mode as a context manager: `with` starts them and always stops what was started, once,
    also on Ctrl+C or an error. The containers stay (`stop`, not `down`), so the next start is fast and the data
    in the volumes is kept.
    Сервисы Docker-режима как контекстный менеджер: `with` запускает их и всегда один раз останавливает запущенное,
    в том числе при Ctrl+C или ошибке. Контейнеры остаются (`stop`, а не `down`), поэтому следующий запуск быстрый,
    а данные в томах целы.

    Attributes:
        services: All services of the stack (known after start)
        running_before: Services that were already running before this launcher started (they are not stopped)
        touched: True once the launcher began to start the stack (so `stop` has something to do)
    """

    def __init__(self) -> None:
        """
        Create the services state: nothing is known and nothing is started yet
        Создаёт состояние сервисов: ничего не известно и ничего ещё не запущено
        """
        super().__init__()
        self.services: set[str] = set()
        self.running_before: set[str] = set()
        self.touched = False  # True once the launcher began to start the stack / True, как только начат запуск стека

    def start(self) -> None:
        """
        Start the whole stack
        Запускает весь стек

        Raises:
            ServiceError: If Docker is not available, a port is taken or compose could not start the stack
        """
        if not docker_available():
            raise ServiceError('The `docker` command was not found: install Docker Desktop')
        print('Checking Docker...')
        services = compose_services()
        running = compose_running_services()
        if services is None or running is None:
            raise ServiceError('Could not read the compose project (see the messages above): check that Docker is '
                               'running, .env exists and the launcher runs from the project root')
        self.services = services
        self.running_before = running
        self.check_ports()
        # Create the logs folder as the user of the host: otherwise Docker creates it (as root on Linux) and the
        # containers, which run as a non-root user, cannot write the logs into it
        # Создаём папку логов от имени пользователя хоста: иначе её создаст Docker (на Linux от root), и контейнеры,
        # работающие не от root, не смогут писать в неё логи
        LOGS_DIR.mkdir(parents=True, exist_ok=True)

        print('Starting the Docker stack (the first start builds the images, it can take a few minutes)...')
        # Set before the calls: a failed start may leave containers that must be stopped
        # Ставим до вызовов: неудачный запуск может оставить контейнеры, которые нужно остановить
        self.touched = True
        # A finished scraper container of the previous run would show its old logs and exit code: start a new one
        # Завершённый контейнер скрейпера прошлого запуска показал бы его старые логи и код: создаём новый
        if not compose_remove([SCRAPER_SERVICE]):
            raise ServiceError('Could not remove the old scraper container (see the messages above)')
        # No --wait: the one-shot services (migrate, scraper) exit by design; compose itself waits for the healthy
        # dependencies and returns an error if `migrate` fails
        # Без --wait: одноразовые службы (migrate, scraper) завершаются штатно; здоровых зависимостей compose
        # дожидается сам и возвращает ошибку, если `migrate` упал
        if not compose_up([], build=True, wait=False):
            raise ServiceError('Could not start the Docker stack (see the messages above)')
        print('Docker stack is up\n')

    def check_ports(self) -> None:
        """
        Make sure the host ports of the services that are not running yet are free: compose would fail on them
        Убеждается, что порты хоста у ещё не запущенных сервисов свободны: иначе compose упадёт на них

        Raises:
            ServiceError: If a port is taken
        """
        for service, (name, port) in published_ports().items():
            if service in self.running_before or service not in self.services:
                continue  # our own container already holds its port / порт держит наш же контейнер
            if is_port_in_use(port):
                raise ServiceError(
                    f'{name} port {port} is already in use by another program or container. Stop it or change '
                    f'the DOCKER_* ports in .env')

    def print_status(self) -> None:
        """
        Print where the services are and where to look at them
        Печатает, где находятся сервисы и где на них посмотреть
        """
        print(LINE)
        print('SERVICES STATUS')
        print(LINE)
        print(f'Redis:         {HOST}:{docker_settings.redis_port}')
        print(f'PostgreSQL:    {HOST}:{docker_settings.db_port}')
        print(LINE + '\n')
        print('Access URLs:')
        print(f'   - Flower UI:  http://{HOST}:{docker_settings.flower_port}')
        print(f'   - Logs:       ./{LOGS_DIR.as_posix()}/\n')

    def has_started(self) -> bool:
        """
        True once the launcher began to start the stack
        True, как только launcher начал запускать стек

        Returns:
            bool: True if there is something to stop
        """
        return self.touched

    def stop_services(self) -> None:
        """
        Stop what this launcher started: the services that were not running before it, and always the scraper
        Останавливает то, что запустил этот launcher: сервисы, которые не работали до него, и всегда скрейпер
        """
        to_stop = sorted((self.services - self.running_before) | {SCRAPER_SERVICE})
        print(f'Stopping: {", ".join(to_stop)}')
        compose_stop(to_stop)
        kept = sorted(self.running_before - {SCRAPER_SERVICE})
        if kept:
            print(f'Left running (they were started before this launcher): {", ".join(kept)}')
        print('Stopped')


def run_scraper() -> int:
    """
    Follow the logs of the `scraper` service until its container exits, then return the exit code of the container
    Показывает логи службы `scraper`, пока её контейнер не завершится, и возвращает код возврата контейнера

    Returns:
        int: Exit code of the scraper (0, 1 or 2), EXIT_FAILED if it could not be found out
    """
    print(LINE)
    print('Book scraper logs (service `scraper`)')
    print(LINE + '\n')
    try:
        follow_logs(SCRAPER_SERVICE)
    except OSError as err:
        print(f'Could not read the scraper logs: {err}')
        return EXIT_FAILED
    code = container_exit_code(SCRAPER_SERVICE)
    if code is None:
        print('Could not find out the exit code of the scraper container')
        return EXIT_FAILED
    return code


def main() -> int:
    """
    Run the Docker mode: start the stack, follow the scraper, stop what was started
    Запускает Docker-режим: поднимает стек, ведёт логи скрейпера, останавливает запущенное

    Returns:
        int: Exit code of the scraper (0, 1 or 2); EXIT_FAILED if the stack did not start; EXIT_INTERRUPTED on Ctrl+C
    """
    return run_mode(
        'BOOK SCRAPER: DOCKER MODE', DockerServices(), run_scraper,
        lambda: wait_for_cache_drain(HOST, docker_settings.redis_port, redis_settings.cache_db,
                                     timeout=scraper_settings.collect_interval + 15))


if __name__ == '__main__':
    sys.exit(main())
