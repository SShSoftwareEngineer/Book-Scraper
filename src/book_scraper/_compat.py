"""
Windows compatibility setup (asyncio event loop policy, Celery environment), applied once on package import.
Настройка совместимости с Windows (политика цикла asyncio, окружение Celery), применяется при импорте пакета.
"""

import asyncio
import os
import platform
import warnings


def is_windows() -> bool:
    """
    Check whether the code runs on Windows.
    Проверяет, что код запущен на Windows.

    Returns:
        bool: True on Windows, False otherwise.
    """
    return platform.system() in ('Windows', 'win32')


def setup_event_loop_policy() -> None:
    """
    Set WindowsProactorEventLoopPolicy on Windows (does nothing on other systems).
    Устанавливает WindowsProactorEventLoopPolicy на Windows (на других системах ничего не делает).
    """
    if not is_windows():
        return
    # Playwright starts its driver as a subprocess, which needs the Proactor loop. The Celery CLI imports tornado
    # (through flower), and tornado switches the policy to WindowsSelectorEventLoopPolicy: without this call the worker
    # fails with NotImplementedError in asyncio.create_subprocess_exec (reproduced on Python 3.14.2, Windows).
    # Playwright запускает свой драйвер подпроцессом, для этого нужен Proactor-цикл. CLI Celery импортирует tornado
    # (через flower), а tornado переключает политику на WindowsSelectorEventLoopPolicy: без этого вызова worker падает
    # с NotImplementedError в asyncio.create_subprocess_exec (воспроизведено на Python 3.14.2, Windows).
    # TODO: the policy classes are deprecated since Python 3.14 and will be removed in Python 3.16; find a replacement.
    # TODO: классы политик устарели с Python 3.14 и будут удалены в Python 3.16; найти замену.
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=DeprecationWarning)
        # pylint: disable=deprecated-class
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())  # type: ignore[attr-defined]


def setup_celery_environment() -> None:
    """
    Set the Celery environment variable needed on Windows (does nothing on other systems).
    Задаёт переменную окружения Celery, нужную на Windows (на других системах ничего не делает).
    """
    if is_windows():
        os.environ['FORKED_BY_MULTIPROCESSING'] = '1'
