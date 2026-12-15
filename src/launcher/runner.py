"""
What both launchers share: the context manager that stops what was started, console setup and the final banner
Общее для обоих launcher'ов: контекстный менеджер, останавливающий запущенное, настройка консоли и итоговый баннер
"""

import signal
import sys
from abc import ABC, abstractmethod
from collections.abc import Callable
from types import FrameType, TracebackType
from typing import Self

from book_scraper.exit_codes import EXIT_FAILED, EXIT_INTERRUPTED, EXIT_OK

LINE = '=' * 70


class ServiceError(Exception):
    """
    A service of a run mode could not be started (the message tells the user why)
    Сервис режима запуска не удалось запустить (сообщение объясняет пользователю причину)
    """


class ServiceStack(ABC):
    """
    Services of a run mode as a context manager: `with` starts them and always stops what was started, once, also on
    Ctrl+C or an error; Ctrl+C during the stop does not interrupt it. A subclass says how to start and how to stop.
    Сервисы режима запуска как контекстный менеджер: `with` запускает их и всегда один раз останавливает запущенное,
    в том числе при Ctrl+C или ошибке; Ctrl+C во время остановки её не прерывает. Подкласс говорит, как запускать и
    как останавливать.
    """

    def __init__(self) -> None:
        """
        Create the stack that has not been stopped yet
        Создаёт стек, который ещё не останавливали
        """
        self._stopped = False

    def __enter__(self) -> Self:
        """
        Start the services; if the start fails, stop what was started and pass the error on
        Запускает сервисы; если запуск не удался, останавливает запущенное и пробрасывает ошибку

        Returns:
            Self: The stack itself
        """
        try:
            self.start()
        except BaseException:
            self.stop()  # __exit__ is not called when __enter__ fails / __exit__ не вызывается, если упал __enter__
            raise
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        """
        Stop the services when the block is left, also on an error
        Останавливает сервисы при выходе из блока, в том числе при ошибке
        """
        self.stop()

    @abstractmethod
    def start(self) -> None:
        """
        Start everything the mode needs
        Запускает всё, что нужно режиму

        Raises:
            ServiceError: With the reason, if something cannot be started
        """

    @abstractmethod
    def print_status(self) -> None:
        """
        Print the state of the services and where to look at them
        Печатает состояние сервисов и где на них посмотреть
        """

    @abstractmethod
    def has_started(self) -> bool:
        """
        True if something was started (or may have been, after a failed call), so `stop_services` has work
        True, если что-то было запущено (или могло, после неудачного вызова), то есть у `stop_services` есть работа

        Returns:
            bool: True if there is something to stop
        """

    @abstractmethod
    def stop_services(self) -> None:
        """
        Stop what this launcher started (it runs once, and only if `has_started` is True)
        Останавливает то, что запустил этот launcher (вызывается один раз и только если `has_started` равно True)
        """

    def stop(self) -> None:
        """
        Stop what was started; the second call does nothing, and Ctrl+C during the stop does not interrupt it
        Останавливает запущенное; повторный вызов ничего не делает, а Ctrl+C во время остановки её не прерывает
        """
        if self._stopped:
            return
        self._stopped = True
        if not self.has_started():
            return  # nothing was started / ничего не было запущено
        previous_handler = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            print('\n' + LINE)
            print('STOPPING SERVICES')
            print(LINE)
            self.stop_services()
        finally:
            signal.signal(signal.SIGINT, previous_handler)


def _raise_keyboard_interrupt(_signum: int, _frame: FrameType | None) -> None:
    """
    SIGTERM handler: stop the same way as on Ctrl+C
    Обработчик SIGTERM: остановка так же, как при Ctrl+C
    """
    raise KeyboardInterrupt


def start_console(title: str) -> None:
    """
    Prepare the console of a launcher and print its title; SIGTERM is handled like Ctrl+C
    Готовит консоль launcher'а и печатает заголовок; SIGTERM обрабатывается как Ctrl+C

    Args:
        title: Title of the run mode
    """
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
    # Line buffering keeps the order of our messages and of the output of the child processes when stdout is a pipe
    # (an IDE console, a file); on a terminal it is line-buffered anyway
    # Построчная буферизация сохраняет порядок наших сообщений и вывода дочерних процессов, когда stdout - канал
    # (консоль IDE, файл); на терминале он и так построчный
    reconfigure = getattr(sys.stdout, 'reconfigure', None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)
    print('\n' + LINE)
    print(title)
    print(LINE + '\n')


def print_result(exit_code: int) -> None:
    """
    Print the final banner with the exit code of the scraper
    Печатает итоговый баннер с кодом возврата скрейпера

    Args:
        exit_code: Exit code of the scraper (0, 1 or 2)
    """
    print('\n' + LINE)
    if exit_code == EXIT_OK:
        print(f'SCRAPER COMPLETED (exit code {exit_code})')
    else:
        # 1 = failed, 2 = partial (see "Exit Codes" in docs/error-handling.md)
        # 1 - сбой, 2 - частично (см. "Exit Codes" в docs/error-handling.md)
        print(f'SCRAPER FINISHED WITH PROBLEMS (exit code {exit_code}), see the log above')
    print(LINE)


def run_mode(title: str, services: ServiceStack, run_scraper: Callable[[], int],
             wait_for_drain: Callable[[], None]) -> int:
    """
    Run a mode: start the services, run the scraper, wait for the cache to drain, stop what was started
    Запускает режим: поднимает сервисы, запускает скрейпер, ждёт опустошения кэша, останавливает запущенное

    Args:
        title: Title of the run mode
        services: The services of the mode (a context manager)
        run_scraper: Runs the scraper and returns its exit code
        wait_for_drain: Gives Beat (the safety net) a chance to save the books left in the cache, e.g. after a
            crashed scraper
    Returns:
        int: Exit code of the scraper (0, 1 or 2); EXIT_FAILED if a service did not start; EXIT_INTERRUPTED on Ctrl+C
    """
    start_console(title)
    exit_code = EXIT_FAILED
    try:
        with services as stack:
            stack.print_status()
            exit_code = run_scraper()
            wait_for_drain()
    except ServiceError as err:
        print(f'\nError: {err}')
        return EXIT_FAILED
    except KeyboardInterrupt:
        print('\nInterrupted by user')
        return EXIT_INTERRUPTED
    print_result(exit_code)
    return exit_code
