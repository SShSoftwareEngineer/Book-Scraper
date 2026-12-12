"""
Unified launcher for Book Scraper with Celery + Redis + Flower
Optimized for Windows + async Playwright
Uses environment variables from config.py
"""

import sys
import time
import subprocess
import signal
from pathlib import Path

from redis.exceptions import ConnectionError as RedisConnectionError  # pylint: disable=import-error
import redis  # pylint: disable=import-error
from book_scraper.config import redis_settings, logging_settings, flower_settings, scraper_settings

# Create logs directory
Path('logs').mkdir(exist_ok=True)

# Track all started processes
processes: list[subprocess.Popen | None] = []

# Получаем гарантированный путь к python.exe внутри нашей .venv
PYTHON_EXE_PATH = str(Path(sys.prefix) / "Scripts" / "python.exe") if sys.platform in ['Windows',
                                                                                       'win32'] else sys.executable


def check_redis() -> bool | None:
    """
    Check if Redis is running (in Docker or locally)
    Returns True if Redis is available, False otherwise
    """
    # Запуск redis в Docker через терминал
    # docker run -d --name redis-book-scraper -p 6379:6379 redis:8-alpine
    print('Checking Redis...')
    result = None
    try:
        # Подключаемся к Redis на localhost (порт проброшен из Docker)
        client = redis.Redis(
            host=redis_settings.host,
            port=redis_settings.port,
            socket_timeout=2,
            socket_connect_timeout=2,  # type: ignore[call-arg]
            decode_responses=True,  # type: ignore[call-arg]
        )

        if client.ping():
            print('Redis is running and responding\n')
            result = True
    except (RedisConnectionError, OSError) as err:
        print(f'Redis connection failed: {err}\n')
        result = False
    return result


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
        result = subprocess.run([PYTHON_EXE_PATH, '-m', 'alembic', 'upgrade', 'head'], check=False)
    except OSError as err:
        print(f'Could not start alembic: {err}\n')
        return False
    if result.returncode != 0:
        print('Database migration failed (see the error above)\n')
        return False
    print('Database schema is up to date\n')
    return True


def start_celery_worker(concurrency: int = 4) -> subprocess.Popen | None:
    """
    Start Celery worker with async support

    Args:
        concurrency: Number of worker threads (4-8 recommended for Playwright)
    Returns:
        Process object or None if failed
    """
    loglevel = logging_settings.worker
    print(f'Starting Celery Worker (concurrency={concurrency}, loglevel={loglevel})...')

    cmd = [
        PYTHON_EXE_PATH, '-m', 'celery',
        '-A', 'book_scraper.celery_app', 'worker',
        f'--loglevel={loglevel}',
        f'--concurrency={concurrency}',
        '--pool=threads',  # Explicitly use threads for Windows compatibility
        '--logfile=logs/worker.log',
    ]

    try:
        proc = subprocess.Popen(cmd)  # pylint: disable=consider-using-with
        time.sleep(2)  # Give worker time to start

        if proc.poll() is None:  # Process still running
            print(f'Celery Worker started (PID: {proc.pid})\n')
            return proc
        print('Celery Worker failed to start\n')
        return None
    except FileNotFoundError:
        print('Celery not found. Install with: pip install celery\n')
        return None
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f'Error starting worker: {e}\n')
        return None


def start_celery_beat() -> subprocess.Popen | None:
    """
    Start Celery Beat (periodic tasks' scheduler)

    Returns:
        Process object or None if failed
    """
    loglevel = logging_settings.beat
    print(f'Starting Celery Beat (loglevel={loglevel})...')

    cmd = [
        PYTHON_EXE_PATH, '-m', 'celery',
        '-A', 'book_scraper.celery_app', 'beat',
        f'--loglevel={loglevel}',
        '--logfile=logs/beat.log',
        '--scheduler=celery.beat:PersistentScheduler',  # Persistent scheduler
    ]

    try:
        proc = subprocess.Popen(cmd)  # pylint: disable=consider-using-with
        time.sleep(1)

        if proc.poll() is None:
            print(f'Celery Beat started (PID: {proc.pid})\n')
            return proc
        print('Celery Beat failed to start\n')
        return None
    except FileNotFoundError:
        print('Celery not found\n')
        return None
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f'Error starting beat: {e}\n')
        return None


def start_flower() -> subprocess.Popen | None:
    """
    Start Flower (web UI for task monitoring)

    Returns:
        Process object or None if failed
    """
    port = flower_settings.port
    loglevel = logging_settings.flower
    print(f'Starting Flower (http://localhost:{port}, loglevel={loglevel})...')

    cmd = [
        PYTHON_EXE_PATH, '-m', 'celery',
        '-A', 'book_scraper.celery_app', 'flower',
        f'--port={port}',
        f'--loglevel={loglevel}',
    ]

    try:
        proc = subprocess.Popen(cmd)  # pylint: disable=consider-using-with
        time.sleep(2)

        if proc.poll() is None:
            print(f'Flower started (PID: {proc.pid})\n')
            return proc
        print('Flower failed to start\n')
        return None
    except FileNotFoundError:
        print('Flower not found. Install with: pip install flower\n')
        return None
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f'Error starting flower: {e}\n')
        return None


def run_scraper() -> int:
    """
    Run main book scraper script

    Returns:
        Exit code of the scraper (python -m book_scraper)
    """
    print('\n' + '=' * 70)
    print('Starting book scraper...')
    print('=' * 70 + '\n')

    try:
        result = subprocess.run(
            [PYTHON_EXE_PATH, '-m', 'book_scraper'],
            check=False
        )
        return result.returncode
    except FileNotFoundError as e:
        print(f"Error: Не найден запуск 'python -m book_scraper' по указанному пути. [{e}]")
        return 1
    except PermissionError as err:
        print(f"Error: Нет прав на исполнение процесса. [{err}]")
        return 1
    except subprocess.SubprocessError as err:
        print(f"Error running scraper (internal subprocess error): {err}")
        return 1
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f'Error running scraper: {e}')
        return 1


def wait_for_cache_drain() -> None:
    """
    Wait until the books left in the cache are saved, so that stopping the services does not strand them
    (Celery Beat saves them on its next tick; normally the cache is empty and there is no wait)
    Ждёт, пока книги, оставшиеся в кэше, будут сохранены, чтобы остановка сервисов их не бросила
    (Celery Beat сохранит их на следующем тике; обычно кэш пуст и ожидания нет)
    """
    timeout = scraper_settings.collect_interval + 15
    try:
        cache = redis.Redis(host=redis_settings.host, port=redis_settings.port, db=redis_settings.cache_db,
                            socket_timeout=2, decode_responses=True)  # type: ignore[call-arg]

        def books_left() -> int:
            return sum(1 for _ in cache.scan_iter(match='book:*', count=100))  # pylint: disable=no-member

        remaining = books_left()
        if not remaining:
            return
        print(f'\n{remaining} book(s) left in the cache, waiting up to {timeout:g} s for Celery Beat to save them...')
        deadline = time.monotonic() + timeout
        while remaining and time.monotonic() < deadline:
            time.sleep(2)
            remaining = books_left()
        print('Cache is empty, all books are saved\n' if not remaining
              else f'{remaining} book(s) are still in the cache, they will be saved on the next run\n')
    except (RedisConnectionError, OSError) as err:
        print(f'Could not check the cache: {err}\n')


def print_status() -> None:
    """Print current services status"""
    print('\n' + '=' * 70)
    print('SERVICES STATUS')
    print('=' * 70)
    print(f'Redis:          {"Running" if check_redis() else "Not running"}')
    print(f'Celery Worker: '
          f' {"Running" if len(processes) > 0 and processes[0] and processes[0].poll() is None else "Not running"}')
    print(f'Celery Beat:   '
          f' {"Running" if len(processes) > 1 and processes[1] and processes[1].poll() is None else "Not running"}')
    print(f'Flower:        '
          f' {"Running" if len(processes) > 2 and processes[2] and processes[2].poll() is None else "Not running"}')
    print('=' * 70 + '\n')

    print('Access URLs:')
    print(f'   - Flower UI:  http://localhost:{flower_settings.port}')
    print(f'   - Redis:      localhost:{redis_settings.port}')
    print('   - Logs:       ./logs/\n')


def cleanup(_signum=None, _frame=None) -> None:
    """
    Gracefully shutdown all processes
    Called on SIGINT (Ctrl+C) or SIGTERM
    """
    print('\n' + '=' * 70)
    print('SHUTTING DOWN')
    print('=' * 70)

    print('\nStopping all services...')

    # Terminate each process with timeout
    for i, proc in enumerate(processes):
        if proc and proc.poll() is None:  # Process still running
            try:
                print(f'  Stopping process {i + 1} (PID: {proc.pid})...')
                proc.terminate()

                # Wait up to 5 seconds for graceful shutdown
                try:
                    proc.wait(timeout=5)
                    print(f'Process {i + 1} stopped gracefully')
                except subprocess.TimeoutExpired:
                    print(f'Process {i + 1} did not stop, killing...')
                    proc.kill()
                    proc.wait()
                    print(f'Process {i + 1} killed')

            except OSError as err:
                print(f'Error stopping process {i + 1}: {err}')

    print('\nAll services stopped')
    print('\nStopping all Docker containers...\n')
    # Останавливаем контейнеры в Docker
    subprocess.run(['docker', 'compose', 'stop'], check=False)
    print('\nAll Docker containers stopped')
    print('=' * 70)
    sys.exit(0)


# pylint: disable=too-many-statements,too-many-branches
def main():
    """ Main execution flow """

    # Register signal handlers for graceful shutdown
    signal.signal(signal.SIGINT, cleanup)
    signal.signal(signal.SIGTERM, cleanup)

    print('\n' + '=' * 70)
    print('BOOK SCRAPER WITH CELERY + REDIS')
    print('=' * 70 + '\n')

    try:
        # Запуск сервисов
        # Step 1: Check Redis
        if not check_redis():
            print('️   Redis is not available!')
            print('   Make sure Redis is running in Docker:')
            print('   docker run -d --name redis-book-scraper -p 6379:6379 redis:8-alpine')
            print('   Or check: docker ps\n')
            sys.exit(1)

        # Step 2: Bring the database schema up to date (also checks that PostgreSQL is reachable)
        # Шаг 2: Привести схему БД к актуальной (заодно проверяет доступность PostgreSQL)
        if not run_migrations():
            print('   Check that PostgreSQL is running and the DB_* settings in .env are correct')
            print('   Run the launcher from the project root (alembic.ini is read from the current directory)\n')
            sys.exit(1)

        # Step 3: Start Celery services
        worker_proc = start_celery_worker(concurrency=scraper_settings.worker_count)
        if not worker_proc:
            sys.exit(1)
        processes.append(worker_proc)

        beat_proc = start_celery_beat()
        if beat_proc:
            processes.append(beat_proc)
        else:
            print('️  Beat disabled (optional)\n')

        flower_proc = start_flower()
        if flower_proc:
            processes.append(flower_proc)
        else:
            print('️  Flower disabled (optional)\n')

        # Step 4: Print status
        print_status()

        # Step 5: Run scraper
        exit_code = run_scraper()

        # Give Beat (the safety net) a chance to save the books left in the cache, e.g. after a crashed scraper
        # Даём Beat (страховке) шанс сохранить книги, оставшиеся в кэше, например после упавшего скрейпера
        if beat_proc:
            wait_for_cache_drain()

        # Step 6: Stopping all services
        print('\n' + '=' * 70)
        if exit_code == 0:
            print(f'✅ SCRAPER COMPLETED {exit_code=}')
        else:
            # 1 = failed, 2 = partial (see "Exit Codes" in the README)
            print(f'⚠️ SCRAPER FINISHED WITH PROBLEMS {exit_code=}, see the log above')
        print('=' * 70)

        # Останови сервисы автоматически
        print('\nStopping all services...')
        cleanup()


    except KeyboardInterrupt:
        print('\n⏸️ Interrupted by user')
        cleanup()
    except Exception as err:  # pylint: disable=broad-exception-caught
        print(f'\nFatal error: {err}')
    finally:
        cleanup()


if __name__ == '__main__':
    main()
