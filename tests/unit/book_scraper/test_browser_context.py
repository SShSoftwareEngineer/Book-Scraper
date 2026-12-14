"""
Unit tests of the Playwright objects cached per worker thread (`tasks.get_browser_context` and its helpers), on
stand-ins of Playwright: reuse of the context, replacement of a closed browser (item 3.7 of the stage 3 archive),
clean-up after a failed start and closing of the page.
Unit-тесты объектов Playwright, кэшируемых на поток воркера (`tasks.get_browser_context` и его помощники), на заглушках
Playwright: повторное использование контекста, замена закрытого браузера (пункт 3.7 архива этапа 3), очистка после
неудачного запуска и закрытие страницы.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from book_scraper import tasks


def run(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """
    Run a coroutine to the end (the tests are plain functions, no pytest-asyncio)
    Выполняет корутину до конца (тесты - обычные функции, без pytest-asyncio)
    """
    return asyncio.run(coroutine)


class FakeBrowser:  # pylint: disable=too-many-instance-attributes
    """
    Stand-in for a Playwright browser: can be "killed" and records the calls
    Заглушка браузера Playwright: его можно «убить», она записывает вызовы
    """

    def __init__(self, journal: list[str], name: str = 'browser') -> None:
        """
        A running browser; `journal` is the shared list of events, in the order they happened
        Работающий браузер; `journal` - общий список событий в порядке их наступления
        """
        self.journal = journal
        self.name = name
        self.connected = True
        self.closed = False
        self.close_error: BaseException | None = None
        self.new_context_error: BaseException | None = None
        self.close_check: Callable[[], object] | None = None

    def is_connected(self) -> bool:
        """
        False after `kill()` or `close()`
        False после `kill()` или `close()`
        """
        return self.connected

    def kill(self) -> None:
        """
        The browser process died (killed, out of memory, crashed)
        Процесс браузера умер (убит, не хватило памяти, упал)
        """
        self.connected = False

    async def new_context(self) -> SimpleNamespace:
        """
        A context of this browser, or the scripted error
        Контекст этого браузера или заданная ошибка
        """
        if self.new_context_error:
            raise self.new_context_error
        return SimpleNamespace(owner=self.name)

    async def close(self) -> None:
        """
        Record the close; run the check and raise the error a test asked for
        Записывает закрытие; выполняет проверку и поднимает ошибку, которую запросил тест
        """
        self.journal.append(f'{self.name}.close')
        if self.close_check:
            self.close_check()
        self.connected = False
        self.closed = True
        if self.close_error:
            raise self.close_error


class FakePlaywright:  # pylint: disable=too-many-instance-attributes
    """
    Stand-in for the started Playwright driver: launches fake browsers
    Заглушка запущенного драйвера Playwright: запускает поддельные браузеры
    """

    def __init__(self, journal: list[str], name: str = 'playwright') -> None:
        """
        `launch_error` makes the next launch fail; `stop_error` makes `stop` fail
        `launch_error` роняет следующий запуск; `stop_error` роняет `stop`
        """
        self.journal = journal
        self.name = name
        self.launch_error: BaseException | None = None
        self.stop_error: BaseException | None = None
        self.stopped = False
        self.launched: list[FakeBrowser] = []
        self.launch_kwargs: list[dict[str, Any]] = []
        self.new_context_error: BaseException | None = None
        self.chromium = SimpleNamespace(launch=self.launch)

    async def launch(self, **kwargs: Any) -> FakeBrowser:
        """
        Start a fake browser or raise the scripted error
        Запускает поддельный браузер или поднимает заданную ошибку
        """
        self.launch_kwargs.append(kwargs)
        if self.launch_error:
            raise self.launch_error
        browser = FakeBrowser(self.journal, name=f'browser{len(self.launched) + 1}')
        browser.new_context_error = self.new_context_error
        self.launched.append(browser)
        return browser

    async def stop(self) -> None:
        """
        Record that the driver was stopped
        Записывает, что драйвер остановлен
        """
        self.journal.append(f'{self.name}.stop')
        self.stopped = True
        if self.stop_error:
            raise self.stop_error


@pytest.fixture(autouse=True)
def clean_thread_cache() -> Iterator[None]:
    """
    Forget the Playwright objects of this thread before and after every test
    Забывает объекты Playwright этого потока до и после каждого теста
    """
    def clean() -> None:
        """
        Delete the cached objects from the thread-local storage
        Удаляет закэшированные объекты из потокового хранилища
        """
        for attr in ('context', 'browser', 'playwright'):
            if hasattr(tasks._thread_local, attr):  # pylint: disable=protected-access
                delattr(tasks._thread_local, attr)  # pylint: disable=protected-access

    clean()
    yield
    clean()


@pytest.fixture(name='journal')
def fixture_journal() -> list[str]:
    """
    The list of events (closes and stops) in the order they happened
    Список событий (закрытия и остановки) в порядке их наступления
    """
    return []


class Drivers(list):
    """
    The drivers started so far (in the order of the starts); `prepare` queues a driver for the next start
    Драйверы, запущенные к этому моменту (в порядке запусков); `prepare` ставит драйвер в очередь на следующий запуск
    """

    def __init__(self, journal: list[str]) -> None:
        """
        Drivers that are not prepared are created on demand and write to the shared `journal`
        Неподготовленные драйверы создаются по требованию и пишут в общий `journal`
        """
        super().__init__()
        self.journal = journal
        self.queue: list[FakePlaywright] = []

    def prepare(self, driver: FakePlaywright) -> None:
        """
        The next `async_playwright().start()` returns this driver
        Следующий `async_playwright().start()` вернёт этот драйвер
        """
        self.queue.append(driver)

    async def start(self) -> FakePlaywright:
        """
        Replacement of the `start()` of `async_playwright()`
        Замена `start()` у `async_playwright()`
        """
        driver = self.queue.pop(0) if self.queue else FakePlaywright(self.journal, name=f'playwright{len(self) + 1}')
        self.append(driver)
        return driver


@pytest.fixture(name='drivers')
def fixture_drivers(monkeypatch: pytest.MonkeyPatch, journal: list[str]) -> Drivers:
    """
    Replace `async_playwright`: every start gives the next fake driver; the list shows what was started
    Заменяет `async_playwright`: каждый запуск даёт следующий поддельный драйвер; список показывает, что запускалось
    """
    drivers = Drivers(journal)
    monkeypatch.setattr(tasks, 'async_playwright', lambda: SimpleNamespace(start=drivers.start))
    return drivers


def cached() -> dict[str, Any]:
    """
    What the thread has cached right now
    Что поток закэшировал в данный момент
    """
    local = tasks._thread_local  # pylint: disable=protected-access
    return {attr: getattr(local, attr, None) for attr in ('playwright', 'browser', 'context')}


def test_get_browser_context_starts_headless_chromium_and_caches_it(drivers: Drivers) -> None:
    """
    Test the first call: Chromium is launched headless, a context is created and all three objects are cached
    Проверяет первый вызов: Chromium запускается без окна, создаётся контекст, и все три объекта кэшируются
    """
    context: Any = run(tasks.get_browser_context())

    [driver] = drivers
    [browser] = driver.launched
    assert driver.launch_kwargs == [{'headless': True, 'args': ['--disable-dev-shm-usage']}]
    assert context.owner == browser.name
    assert cached() == {'playwright': driver, 'browser': browser, 'context': context}


def test_get_browser_context_reuses_the_context_while_the_browser_lives(drivers: Drivers) -> None:
    """
    Test that the second call returns the same context and does not start another Chromium
    Проверяет, что второй вызов возвращает тот же контекст и не запускает ещё один Chromium
    """
    async def twice() -> tuple[Any, Any]:
        """
        Ask for the context twice in one event loop
        Запрашивает контекст дважды в одном цикле событий
        """
        return await tasks.get_browser_context(), await tasks.get_browser_context()

    first, second = run(twice())

    assert first is second
    assert len(drivers) == 1 and len(drivers[0].launched) == 1


def test_get_browser_context_replaces_a_closed_browser(
        drivers: Drivers, journal: list[str], caplog: pytest.LogCaptureFixture) -> None:
    """
    Test the recovery: a dead Chromium is closed with its driver, a WARNING is logged and a new browser with a
    new context is cached (otherwise every task of the thread would fail until the worker restarts).
    Проверяет восстановление: умерший Chromium закрывается вместе с драйвером, пишется WARNING, а новый браузер с
    новым контекстом кэшируется (иначе каждая задача потока падала бы до перезапуска воркера).
    """
    async def scenario() -> tuple[Any, Any]:
        """
        Get the context, kill its browser and get the context again
        Получает контекст, убивает его браузер и снова получает контекст
        """
        first = await tasks.get_browser_context()
        drivers[0].launched[0].kill()
        return first, await tasks.get_browser_context()

    with caplog.at_level('WARNING'):
        first, second = run(scenario())

    assert first is not second
    assert journal == ['browser1.close', 'playwright1.stop']
    assert len(drivers) == 2
    assert second.owner == 'browser1' and cached()['playwright'] is drivers[1]
    assert cached()['context'] is second
    assert 'Browser of this thread was closed, starting a new one' in caplog.text


def test_reset_thread_browser_forgets_the_objects_before_the_first_await(drivers: Drivers, journal: list[str]) -> None:
    """
    Test that the cache is cleared before anything is awaited: a cancellation while the old browser closes must
    not leave a dead browser in the cache.
    Проверяет, что кэш очищается до первого await: отмена во время закрытия старого браузера не должна оставлять в
    кэше мёртвый браузер.
    """
    seen: dict[str, Any] = {}

    async def scenario() -> None:
        """
        Start a browser, then reset it while recording what the cache holds during the close
        Запускает браузер, затем сбрасывает его, записывая, что лежит в кэше во время закрытия
        """
        await tasks.get_browser_context()
        drivers[0].launched[0].close_check = lambda: seen.update(cached())
        await tasks.reset_thread_browser()

    run(scenario())

    assert seen == {'playwright': None, 'browser': None, 'context': None}
    assert journal == ['browser1.close', 'playwright1.stop']
    assert cached() == {'playwright': None, 'browser': None, 'context': None}


def test_reset_thread_browser_with_nothing_cached_does_nothing(journal: list[str]) -> None:
    """
    Test that a reset of a thread that never started a browser is harmless
    Проверяет, что сброс потока, который ни разу не запускал браузер, безвреден
    """
    run(tasks.reset_thread_browser())

    assert journal == []


def test_close_browser_ignores_the_errors_of_a_dead_browser_and_still_stops_the_driver(journal: list[str]) -> None:
    """
    Test that a browser that cannot close does not stop the driver from being stopped, and nothing is raised
    Проверяет, что браузер, который не закрывается, не мешает остановить драйвер, и ничего не поднимается
    """
    browser: Any = FakeBrowser(journal)
    browser.close_error = RuntimeError('Target closed')
    driver: Any = FakePlaywright(journal)
    driver.stop_error = RuntimeError('driver gone')

    run(tasks.close_browser(browser, driver))

    assert journal == ['browser.close', 'playwright.stop']


def test_close_browser_stops_the_driver_even_when_the_close_is_cancelled(journal: list[str]) -> None:
    """
    Test that a cancellation during the close is not swallowed, but the driver is stopped anyway
    Проверяет, что отмена во время закрытия не проглатывается, но драйвер всё равно останавливается
    """
    browser: Any = FakeBrowser(journal)
    browser.close_error = asyncio.CancelledError()
    driver: Any = FakePlaywright(journal)

    with pytest.raises(asyncio.CancelledError):
        run(tasks.close_browser(browser, driver))

    assert driver.stopped is True


def test_close_browser_accepts_missing_objects() -> None:
    """
    Test that None for the browser and the driver is fine (a start that failed half way)
    Проверяет, что None вместо браузера и драйвера допустим (запуск, упавший на полпути)
    """
    run(tasks.close_browser(None, None))


@pytest.mark.parametrize('error', [RuntimeError('no chromium installed'), asyncio.CancelledError()])
def test_get_browser_context_cleans_up_and_caches_nothing_when_the_launch_fails(
        drivers: Drivers, journal: list[str], error: BaseException) -> None:
    """
    Test that a failed (or cancelled) start stops the driver, leaves no half-built objects in the cache and
    passes the error on, so the next task starts from scratch.
    Проверяет, что неудачный (или отменённый) запуск останавливает драйвер, не оставляет в кэше недостроенных объектов
    и передаёт ошибку дальше, поэтому следующая задача начинает с нуля.
    """
    driver = FakePlaywright(journal)
    driver.launch_error = error
    drivers.prepare(driver)

    with pytest.raises(type(error)):
        run(tasks.get_browser_context())

    assert driver.stopped is True
    assert cached() == {'playwright': None, 'browser': None, 'context': None}


def test_get_browser_context_closes_the_browser_when_the_context_cannot_be_created(
        drivers: Drivers, journal: list[str]) -> None:
    """
    Test that a browser that started but could not give a context is closed together with its driver
    Проверяет, что браузер, который запустился, но не смог дать контекст, закрывается вместе со своим драйвером
    """
    driver = FakePlaywright(journal)
    driver.new_context_error = RuntimeError('out of memory')
    drivers.prepare(driver)

    with pytest.raises(RuntimeError, match='out of memory'):
        run(tasks.get_browser_context())

    assert journal == ['browser1.close', 'playwright.stop']
    assert cached() == {'playwright': None, 'browser': None, 'context': None}


class FakePage:  # pylint: disable=too-few-public-methods
    """
    Stand-in for a Playwright page: records the close, which may fail
    Заглушка страницы Playwright: записывает закрытие, которое может упасть
    """

    def __init__(self, close_error: BaseException | None = None) -> None:
        """
        `close_error`: raised by `close()` like a crashed browser does
        `close_error`: поднимается из `close()`, как это делает упавший браузер
        """
        self.closed = False
        self.close_error = close_error

    async def close(self) -> None:
        """
        Record the close and raise the scripted error
        Записывает закрытие и поднимает заданную ошибку
        """
        self.closed = True
        if self.close_error:
            raise self.close_error


def install_page(monkeypatch: pytest.MonkeyPatch, page: FakePage, parse: Callable[..., Awaitable[Any]]) -> None:
    """
    Replace the browser, the context and the page parser used by `scrape_book_with_browser`
    Заменяет браузер, контекст и разборщик страницы, которые использует `scrape_book_with_browser`
    """
    async def get_context() -> SimpleNamespace:
        """
        Replacement of `get_browser_context`: a context that gives the prepared page
        Замена `get_browser_context`: контекст, выдающий подготовленную страницу
        """
        async def new_page() -> FakePage:
            """
            Give the prepared page
            Выдаёт подготовленную страницу
            """
            return page

        return SimpleNamespace(new_page=new_page)

    monkeypatch.setattr(tasks, 'get_browser_context', get_context)
    monkeypatch.setattr(tasks, 'parse_book_page', parse)


def test_scrape_book_with_browser_returns_the_book_and_closes_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test the success path: the parsed book is returned and the page is closed
    Проверяет успешный путь: разобранная книга возвращается, страница закрывается
    """
    page = FakePage()

    async def parse(_page: Any, url: str) -> str:
        """
        Replacement of `parse_book_page`: a string instead of a book
        Замена `parse_book_page`: строка вместо книги
        """
        return f'book of {url}'

    install_page(monkeypatch, page, parse)

    assert run(tasks.scrape_book_with_browser('https://example.test/b')) == 'book of https://example.test/b'
    assert page.closed is True


def test_scrape_book_with_browser_closes_the_page_when_the_parse_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that the page is closed even if parsing raised, and the parsing error is the one that is reported
    Проверяет, что страница закрывается, даже если разбор упал, и сообщается именно ошибка разбора
    """
    page = FakePage()

    async def parse(_page: Any, _url: str) -> None:
        """
        Replacement of `parse_book_page` that fails
        Замена `parse_book_page`, которая падает
        """
        raise ValueError('bad page')

    install_page(monkeypatch, page, parse)

    with pytest.raises(ValueError, match='bad page'):
        run(tasks.scrape_book_with_browser('https://example.test/b'))

    assert page.closed is True


def test_scrape_book_with_browser_does_not_hide_the_real_error_behind_a_failed_close(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that a crashed browser that cannot close the page does not replace the real error
    Проверяет, что упавший браузер, не сумевший закрыть страницу, не подменяет настоящую ошибку
    """
    page = FakePage(close_error=RuntimeError('Target closed'))

    async def parse(_page: Any, _url: str) -> None:
        """
        Replacement of `parse_book_page` that fails
        Замена `parse_book_page`, которая падает
        """
        raise PermissionError('real reason')

    install_page(monkeypatch, page, parse)

    with pytest.raises(PermissionError, match='real reason'):
        run(tasks.scrape_book_with_browser('https://example.test/b'))


def test_get_event_loop_gives_an_open_loop_and_replaces_a_closed_one() -> None:
    """
    Test that the thread gets a usable event loop: a closed one is replaced by a new one
    Проверяет, что поток получает пригодный цикл событий: закрытый заменяется новым
    """
    closed = asyncio.new_event_loop()
    closed.close()
    asyncio.set_event_loop(closed)
    try:
        loop = tasks.get_event_loop()

        assert loop is not closed and not loop.is_closed()
        assert tasks.get_event_loop() is loop
        loop.close()
    finally:
        asyncio.set_event_loop(None)
