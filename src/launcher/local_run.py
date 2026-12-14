"""
Launcher of the local mode (`book-scraper-local`): only Redis runs in Docker, everything else runs on the host
Launcher локального режима (`book-scraper-local`): в Docker работает только Redis, всё остальное - на хосте

Steps: check the Flower port -> Redis (use the running one or start the `redis-local` container) -> database
migrations -> Celery worker, Beat, Flower -> scraper -> wait until the cache is empty -> stop what was started.
Шаги: проверка порта Flower -> Redis (взять работающий или поднять контейнер `redis-local`) -> миграции БД ->
Celery worker, Beat, Flower -> скрейпер -> ожидание пустого кэша -> остановка запущенного.

Run it from the project root (`alembic.ini`, `docker-compose.yml`, `.env` and `logs/` are looked up there).
Запускайте из корня проекта (там ищутся `alembic.ini`, `docker-compose.yml`, `.env` и `logs/`).
"""

import subprocess
import sys
import time
from pathlib import Path

from book_scraper.config import flower_settings, logging_settings, redis_settings, scraper_settings
from book_scraper.exit_codes import EXIT_FAILED
from launcher.compose import compose_stop, compose_up, docker_available
from launcher.ports import is_port_in_use
from launcher.redis_tools import ping_redis, wait_for_cache_drain
from launcher.runner import LINE, ServiceError, ServiceStack, run_mode

LOGS_DIR = Path('logs') / 'local'  # logs of the local mode / логи локального режима
REDIS_SERVICE = 'redis-local'  # compose service with the Redis of the local mode / служба Redis локального режима
STOP_TIMEOUT = 5  # how long a service may take to stop before it is killed, sec. / время на остановку, с


def run_migrations() -> bool:
    """
    Bring the database schema up to date (alembic upgrade head); it also proves that PostgreSQL is reachable
    Приводит схему БД к актуальной (alembic upgrade head); заодно подтверждает, что PostgreSQL доступен

    Alembic compares only the revision stored in the database, so an up-to-date schema costs one quick query.
    It reads alembic.ini from the current directory (the project root), like the other paths of this launcher.
    Alembic сравнивает только ревизию, записанную в БД, поэтому актуальная схема стоит одного быстрого запроса.
    Он читает alembic.ini из текущей папки (корень проекта), как и остальные пути этого launcher.

    Returns:
        bool: True if the schema is up to date, False if the migration failed
    """
    print('Applying database migrations...')
    try:
        result = subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], check=False)
    except OSError as err:
        print(f'Could not start alembic: {err}\n')
        return False
    if result.returncode != 0:
        print('Database migration failed (see the error above)\n')
        return False
    print('Database schema is up to date\n')
    return True


def run_scraper() -> int:
    """
    Run the scraper (`python -m book_scraper`) as a separate process and wait for it
    Запускает скрейпер (`python -m book_scraper`) отдельным процессом и ждёт его

    Returns:
        int: Exit code of the scraper, EXIT_FAILED if it could not be started
    """
    print('\n' + LINE)
    print('Starting book scraper...')
    print(LINE + '\n')
    try:
        return subprocess.run([sys.executable, '-m', 'book_scraper'], check=False).returncode
    except OSError as err:
        print(f'Could not start the scraper: {err}')
        return EXIT_FAILED


class LocalServices(ServiceStack):
    """
    Services of the local mode as a context manager: `with` starts them and always stops what was started, once,
    also on Ctrl+C or an error
    Сервисы локального режима как контекстный менеджер: `with` запускает их и всегда один раз останавливает
    запущенное, в том числе при Ctrl+C или ошибке

    Attributes:
        processes: Started local processes by name, in the order of the start
        redis_started: True if this launcher started the Redis container (and so stops it)
    """

    def __init__(self) -> None:
        """
        Create the services state: no process and no container is started yet
        Создаёт состояние сервисов: ни процессы, ни контейнер ещё не запущены
        """
        super().__init__()
        self.processes: dict[str, subprocess.Popen] = {}
        self.redis_started = False

    def start(self) -> None:
        """
        Start everything the local mode needs
        Запускает всё, что нужно локальному режиму

        Raises:
            ServiceError: If something could not be started
        """
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self.check_flower_port()
        self.ensure_redis()
        if not run_migrations():
            raise ServiceError('Check that PostgreSQL is running and the DB_* settings in .env are correct '
                               '(run the launcher from the project root: alembic.ini is read from there)')
        self.start_service(
            'Celery Worker',
            ['worker', f'--loglevel={logging_settings.worker}', f'--concurrency={scraper_settings.worker_count}',
             '--pool=threads', f'--logfile={(LOGS_DIR / "worker.log").as_posix()}'],
            startup_delay=2)
        self.start_service(
            'Celery Beat',
            ['beat', f'--loglevel={logging_settings.beat}', f'--logfile={(LOGS_DIR / "beat.log").as_posix()}',
             '--scheduler=celery.beat:PersistentScheduler'],
            startup_delay=1)
        self.start_service(
            'Flower', ['flower', f'--port={flower_settings.port}', f'--loglevel={logging_settings.flower}'],
            startup_delay=2)

    def check_flower_port(self) -> None:
        """
        Make sure the Flower port is free: a taken port would stop Flower, and so the whole run, a few seconds later
        Убеждается, что порт Flower свободен: занятый порт остановил бы Flower, а с ним и запуск, через пару секунд

        Raises:
            ServiceError: If the port is taken
        """
        port = flower_settings.port
        if is_port_in_use(port):
            raise ServiceError(
                f'Flower port {port} is already in use: a previous run that was not stopped (look for leftover '
                f'celery processes) or another program. Stop it or change FLOWER_PORT in .env')

    def ensure_redis(self) -> None:
        """
        Use the Redis that already answers (it is neither started nor stopped by the launcher), otherwise start
        the `redis-local` container
        Использует Redis, который уже отвечает (launcher его не запускает и не останавливает), иначе поднимает
        контейнер `redis-local`

        Raises:
            ServiceError: If Redis is not available and could not be started
        """
        host, port = redis_settings.host, redis_settings.port
        print('Checking Redis...')
        if ping_redis(host, port):
            print(f'Redis is running on {host}:{port} and responding (the launcher does not stop it)\n')
            return
        if not docker_available():
            raise ServiceError(f'Redis does not answer on {host}:{port} and the `docker` command was not found: '
                               f'install Docker Desktop or start Redis yourself')
        print(f'Redis does not answer on {host}:{port}, starting the {REDIS_SERVICE} container...')
        # Set before the call: a failed start may leave a container that must be stopped
        # Ставим до вызова: неудачный запуск может оставить контейнер, который нужно остановить
        self.redis_started = True
        if not compose_up([REDIS_SERVICE]):
            raise ServiceError(f'Could not start the {REDIS_SERVICE} container (see the messages above)')
        if not ping_redis(host, port):
            raise ServiceError(f'The {REDIS_SERVICE} container is up, but Redis does not answer on {host}:{port}: '
                               f'check REDIS_HOST and REDIS_PORT in .env')
        print('Redis is running and responding\n')

    def start_service(self, name: str, celery_args: list[str], startup_delay: float) -> None:
        """
        Start a Celery service (`python -m celery -A book_scraper.celery_app ...`) and check that it stays alive
        Запускает сервис Celery (`python -m celery -A book_scraper.celery_app ...`) и проверяет, что он не упал

        Args:
            name: Name for messages and for `processes`
            celery_args: Celery command and its options
            startup_delay: How long to wait before the "still running" check, sec.
        Raises:
            ServiceError: If the process could not be started or exited right away
        """
        print(f'Starting {name}...')
        command = [sys.executable, '-m', 'celery', '-A', 'book_scraper.celery_app', *celery_args]
        try:
            proc = subprocess.Popen(command)  # pylint: disable=consider-using-with
        except OSError as err:
            raise ServiceError(f'Could not start {name}: {err}') from err
        # Registered first, so that stop() also stops a process that hangs at the start
        # Регистрируем сразу, чтобы stop() остановил и процесс, который завис при старте
        self.processes[name] = proc
        time.sleep(startup_delay)
        if proc.poll() is not None:
            raise ServiceError(f'{name} exited right after the start (exit code {proc.returncode}), '
                               f'see the messages above and the logs in {LOGS_DIR.as_posix()}/')
        print(f'{name} started (PID: {proc.pid})\n')

    def print_status(self) -> None:
        """
        Print the state of the services and where to look at them
        Печатает состояние сервисов и где на них посмотреть
        """
        print(LINE)
        print('SERVICES STATUS')
        print(LINE)
        print(f'Redis:         {redis_settings.host}:{redis_settings.port}')
        for name, proc in self.processes.items():
            print(f'{name + ":":<14} {"Running" if proc.poll() is None else "Not running"}')
        print(LINE + '\n')
        print('Access URLs:')
        print(f'   - Flower UI:  http://localhost:{flower_settings.port}')
        print(f'   - Logs:       ./{LOGS_DIR.as_posix()}/\n')

    def has_started(self) -> bool:
        """
        True if a process or the Redis container was started
        True, если запущен процесс или контейнер Redis

        Returns:
            bool: True if there is something to stop
        """
        return bool(self.processes) or self.redis_started

    def stop_services(self) -> None:
        """
        Stop what this launcher started: the processes in reverse order, then the Redis container
        Останавливает то, что запустил этот launcher: процессы в обратном порядке, затем контейнер Redis
        """
        for name, proc in reversed(self.processes.items()):
            self._stop_process(name, proc)
        if self.redis_started:
            print(f'Stopping the {REDIS_SERVICE} container...')
            compose_stop([REDIS_SERVICE])
        print('All services stopped')

    @staticmethod
    def _stop_process(name: str, proc: subprocess.Popen) -> None:
        """
        Stop one process: ask it to terminate, kill it if it does not stop in time
        Останавливает один процесс: просит завершиться, при задержке убивает

        Args:
            name: Name for messages
            proc: The process to stop
        """
        if proc.poll() is not None:
            return
        print(f'Stopping {name} (PID: {proc.pid})...')
        try:
            proc.terminate()
            try:
                proc.wait(timeout=STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                print(f'{name} did not stop, killing it...')
                proc.kill()
                proc.wait()
        except OSError as err:
            print(f'Error stopping {name}: {err}')


def main() -> int:
    """
    Run the local mode: start the services, run the scraper, stop the services
    Запускает локальный режим: поднимает сервисы, запускает скрейпер, останавливает сервисы

    Returns:
        int: Exit code of the scraper (0, 1 or 2); EXIT_FAILED if a service did not start; EXIT_INTERRUPTED on Ctrl+C
    """
    return run_mode(
        'BOOK SCRAPER: LOCAL MODE', LocalServices(), run_scraper,
        lambda: wait_for_cache_drain(redis_settings.host, redis_settings.port, redis_settings.cache_db,
                                     timeout=scraper_settings.collect_interval + 15))


if __name__ == '__main__':
    sys.exit(main())
