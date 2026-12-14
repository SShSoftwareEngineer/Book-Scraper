"""
Unit tests for the Windows compatibility setup: the operating system is replaced, so both branches are checked on
every system (Windows, Linux, macOS) and the real event loop policy and environment are never changed
Unit-тесты настройки совместимости с Windows: операционная система подменяется, поэтому обе ветки проверяются на
любой системе (Windows, Linux, macOS), а настоящая политика цикла и окружение не меняются
"""

import asyncio
import os

import pytest

from book_scraper import _compat

CELERY_VARIABLE = 'FORKED_BY_MULTIPROCESSING'


class FakePolicy:  # pylint: disable=too-few-public-methods
    """
    Stand-in for `asyncio.WindowsProactorEventLoopPolicy` (the real class exists only on Windows)
    Заменитель `asyncio.WindowsProactorEventLoopPolicy` (настоящий класс есть только на Windows)
    """


def pretend_system(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """
    Make `platform.system()` return the given name
    Заставляет `platform.system()` возвращать указанное имя
    """
    monkeypatch.setattr(_compat.platform, 'system', lambda: name)


def record_policy_calls(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """
    Replace `asyncio.set_event_loop_policy` and the Windows policy class; return the list of the policies that were set
    Заменяет `asyncio.set_event_loop_policy` и класс политики Windows; возвращает список установленных политик
    """
    policies: list[object] = []
    monkeypatch.setattr(asyncio, 'set_event_loop_policy', policies.append)
    # The module dict is changed directly: on Linux and macOS the class does not exist, and on Windows reading the old
    # attribute (what `setattr` does) raises a DeprecationWarning
    # Меняется словарь модуля напрямую: на Linux и macOS такого класса нет, а на Windows чтение старого атрибута
    # (его делает `setattr`) даёт DeprecationWarning
    monkeypatch.setitem(vars(asyncio), 'WindowsProactorEventLoopPolicy', FakePolicy)
    return policies


@pytest.mark.parametrize(('system', 'expected'), [
    ('Windows', True),
    ('win32', True),
    ('Linux', False),
    ('Darwin', False),
])
def test_is_windows_recognizes_the_system(monkeypatch: pytest.MonkeyPatch, system: str, expected: bool) -> None:
    """
    Test that only the names of Windows count as Windows
    Проверяет, что Windows считаются только имена Windows
    """
    pretend_system(monkeypatch, system)

    assert _compat.is_windows() is expected


def test_event_loop_policy_is_set_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that the Proactor event loop policy is set on Windows
    Проверяет, что на Windows устанавливается политика цикла событий Proactor
    """
    pretend_system(monkeypatch, 'Windows')
    policies = record_policy_calls(monkeypatch)

    _compat.setup_event_loop_policy()

    assert len(policies) == 1
    assert isinstance(policies[0], FakePolicy)


@pytest.mark.parametrize('system', ['Linux', 'Darwin'])
def test_event_loop_policy_is_left_alone_on_other_systems(monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    """
    Test that the event loop policy is not touched outside Windows
    Проверяет, что вне Windows политика цикла событий не трогается
    """
    pretend_system(monkeypatch, system)
    policies = record_policy_calls(monkeypatch)

    _compat.setup_event_loop_policy()

    assert not policies


def test_celery_environment_is_set_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that the Celery variable is set on Windows (the old value is put back after the test)
    Проверяет, что переменная Celery задаётся на Windows (старое значение возвращается после теста)
    """
    pretend_system(monkeypatch, 'Windows')
    monkeypatch.setenv(CELERY_VARIABLE, '0')

    _compat.setup_celery_environment()

    assert os.environ[CELERY_VARIABLE] == '1'


@pytest.mark.parametrize('system', ['Linux', 'Darwin'])
def test_celery_environment_is_left_alone_on_other_systems(monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    """
    Test that the Celery variable is not changed outside Windows
    Проверяет, что вне Windows переменная Celery не меняется
    """
    pretend_system(monkeypatch, system)
    monkeypatch.setenv(CELERY_VARIABLE, 'unchanged')

    _compat.setup_celery_environment()

    assert os.environ[CELERY_VARIABLE] == 'unchanged'
