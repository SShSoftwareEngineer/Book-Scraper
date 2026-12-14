"""
Redis helpers of the launchers: availability check and waiting until the books left in the cache are saved
Вспомогательные функции launcher'ов для Redis: проверка доступности и ожидание сохранения книг из кэша
"""

import time

import redis  # pylint: disable=import-error
from redis.exceptions import RedisError  # pylint: disable=import-error


def ping_redis(host: str, port: int, timeout: float = 2.0) -> bool:
    """
    Check that Redis answers on the host and port
    Проверяет, что Redis отвечает по указанному адресу

    Args:
        host: Redis host
        port: Redis port
        timeout: Connection and answer timeout, sec.
    Returns:
        bool: True if Redis answered PING, False otherwise
    """
    try:
        client = redis.Redis(host=host, port=port, socket_timeout=timeout,
                             socket_connect_timeout=timeout)  # type: ignore[call-arg]
        return bool(client.ping())  # pylint: disable=no-member
    except (RedisError, OSError):
        return False


def wait_for_cache_drain(host: str, port: int, cache_db: int, timeout: float, poll_interval: float = 2.0) -> None:
    """
    Wait until the books left in the cache are saved, so that stopping the services does not strand them
    (Celery Beat saves them on its next tick; normally the cache is empty and there is no wait)
    Ждёт, пока книги, оставшиеся в кэше, будут сохранены, чтобы остановка сервисов их не бросила
    (Celery Beat сохранит их на следующем тике; обычно кэш пуст и ожидания нет)

    Args:
        host: Redis host
        port: Redis port
        cache_db: Number of the Redis DB with the parsed books cache
        timeout: How long to wait for Beat, sec.
        poll_interval: Pause between the checks, sec.
    """
    try:
        cache = redis.Redis(host=host, port=port, db=cache_db, socket_timeout=2,
                            decode_responses=True)  # type: ignore[call-arg]

        def books_left() -> int:
            """
            Count the book keys in the cache
            Считает ключи книг в кэше

            Returns:
                int: Number of the `book:*` keys
            """
            return sum(1 for _ in cache.scan_iter(match='book:*', count=100))  # pylint: disable=no-member

        remaining = books_left()
        if not remaining:
            return
        print(f'\n{remaining} book(s) left in the cache, waiting up to {timeout:g} s for Celery Beat to save them...')
        deadline = time.monotonic() + timeout
        while remaining and time.monotonic() < deadline:
            time.sleep(poll_interval)
            remaining = books_left()
        print('Cache is empty, all books are saved\n' if not remaining
              else f'{remaining} book(s) are still in the cache, they will be saved on the next run\n')
    except (RedisError, OSError) as err:
        print(f'Could not check the cache: {err}\n')
