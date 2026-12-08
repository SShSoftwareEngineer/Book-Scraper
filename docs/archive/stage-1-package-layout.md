# Архив: этап 1. Каркас пакета и конфигурация

Выполнен в ветке `refactor/stage-1-package-layout` (4 коммита, по одному на пункт). Перенесено из `ROADMAP.md` как
есть; номера пунктов и ссылки на другие пункты (`5.1`, `9.1` и т.п.) относятся к нумерации `ROADMAP.md` на момент
переноса.

## Этап 1

- [x] 1.1 Структура `src/book_scraper/` (`config`, `celery_app`, `parsers`, `tasks`, `cli` - бывший `book_scraper.py`,
  `launcher` - бывший `run.py`), `[project.scripts]` в `pyproject.toml`, обновить импорты и `pythonpath` для pytest.
  Обсуждение: (1) импорты внутри пакета абсолютные (`from book_scraper.config import ...`) - решение пользователя;
  (2) консольная команда запуска launcher - сначала `book-scraper-run`, затем заменена на `book-scraper-local` (см. (4)) (файл модуля `launcher.py`, дефис в имени модуля
  невозможен) - решение пользователя; (3) Docker: пакет ставится в builder через `poetry install` в два шага
  (зависимости с `--no-root` ради кэша слоёв, затем пакет) - решение пользователя. Нужно также поднять `poetry-core`
  в `build-system` до `>=2.0,<3.0` (PEP 621 `[project]` в 1.x не поддерживается), добавить
  `[tool.poetry] packages = [{include = "book_scraper", from = "src"}]`, имя Celery-задачи в beat-расписании и
  `include` в `celery_app.py`, команды `-A book_scraper.celery_app` в launcher, compose, Dockerfile, CLAUDE.md.
  (4) консольные команды: `book-scraper` (cli) и `book-scraper-local` (launcher); добавлен `__main__.py`
  (`python -m book_scraper`) - решение пользователя.
  Результат: файлы перенесены `git mv` в `src/book_scraper/` (`cli.py`, `launcher.py`, `__init__.py`, `__main__.py`);
  импорты абсолютные; Celery-задачи теперь `book_scraper.tasks.*` (beat и `include` обновлены); launcher запускает
  скрейпер через `python -m book_scraper`; `pyproject.toml`: `poetry-core>=2.0`, `packages` (src), `[project.scripts]`,
  `pythonpath = ["src"]`; Dockerfile ставит пакет вторым шагом, `CMD ["book-scraper"]`; compose, README (команды и
  структура), CLAUDE.md обновлены. Проверено: pytest 5 passed, pylint src tests 10/10, mypy чисто,
  `poetry check --lock`. Не проверено: сборка Docker-образа (Docker не запущен).

- [x] 1.2 Почистить зависимости: убрать `booktype`, `python-dotenv`, принудительную переустановку `redis` в
  Dockerfile и CI (решить конфликт версий через `pyproject.toml`); `requires-python` привести к 3.14; flower и
  dev-группа - что нужно в runtime-образе.
  Обсуждение: (1) `booktype` и `python-dotenv` убираем - решение пользователя; (2) `--force-reinstall redis` когда-то
  добавлен, потому что Docker и CI ставили старый redis; причина в истории не записана (коммит `64092c5`), в
  `poetry.lock` сейчас `redis 8.1.0`, `pip check` локально чист. Нужен эксперимент: собрать образ и прогнать CI без
  принудительной переустановки, посмотреть `pip list`/`pip check`; если старая версия вернётся - найти, кто её тянет
  (`pipdeptree -r -p redis`), и решить через `pyproject.toml`; (3) CI не страдает от переноса `flower` в основные
  зависимости: lint и test ставят все группы, `--without dev` только в Dockerfile; (4) эксперимент с redis по плану -
  решение пользователя; перенос `flower` в основные зависимости и `--without dev` в Dockerfile (вариант A вопроса 4) -
  решение пользователя (подтверждено после реализации).
  Результат: из `pyproject.toml` убраны `booktype` (вместе с транзитивными django, asgiref, sqlparse, simplejson,
  setuptools, tomli, async-timeout, exceptiongroup в `poetry.lock`) и `python-dotenv` (остаётся транзитивно через
  pydantic-settings); `requires-python = ">=3.14,<4.0"`; `flower` перенесён в основные зависимости; Dockerfile ставит
  `--without dev`; удалены `--force-reinstall redis` в Dockerfile и шаг `Restore clean redis` в CI. Эксперимент: до
  правки в образе была `redis 8.2.0` (принудительная переустановка ставила последнюю, а не версию из лока), после -
  `redis 8.1.0` из `poetry.lock`, `pip check` чисто, в образе нет pylint/pytest/mypy. Конфликта `kombu[redis]` нет, т.к.
  extra не подключён. Проверено: pytest 5 passed, pylint 10/10, mypy чисто, `poetry check --lock`. Не проверено: CI на
  GitHub (будет видно в PR; если там снова окажется старый redis - искать виновника через `pipdeptree -r -p redis`).

- [x] 1.3 Вынести установку политики event loop для Windows (сейчас повторяется в трёх файлах) в одно место.
  Обсуждение: (1) вариант A - функция в отдельном модуле (`_compat.py`), вызывается из `book_scraper/__init__.py`;
  туда же `FORKED_BY_MULTIPROCESSING` - решение пользователя; (2) вариант C (убрать политику совсем) раньше не
  прошёл; причину не записали - перед реализацией воспроизвести (без политики запустить Playwright в потоке worker),
  записать ошибку и версию Python в комментарий модуля - решение пользователя («я не против»).
  Результат: проверка воспроизведена на Python 3.14.2 / Windows. Сам по себе Playwright работает и без явной
  политики (дефолт на Windows уже Proactor, проверено в главном потоке и в рабочем потоке). Но worker без политики
  падает: `NotImplementedError` в `asyncio.create_subprocess_exec` при запуске драйвера Playwright. Причина: CLI
  Celery (`celery.bin.celery`) импортирует `tornado` (через flower), а tornado на Windows ставит
  `WindowsSelectorEventLoopPolicy`; поэтому политику надо ставить уже после этого импорта, то есть при загрузке
  приложения (`-A book_scraper.celery_app` импортирует пакет). Реализация: `_compat.py`
  (`is_windows`, `setup_event_loop_policy`, `setup_celery_environment`), вызов из `__init__.py`; дубли в
  `celery_app.py`, `parsers.py`, `cli.py` и `wrong-import-position` убраны, причина записана комментарием в
  `_compat.py`. Проверено: pytest 5 passed, pylint 10/10, mypy чисто; worker (threads) на Windows с поднятым Redis
  обработал `parse_book` без ошибок. Не проверено: Docker (Linux, функции Windows там ничего не делают).

- [x] 1.4 Убрать мусор: алиас `const`, пустые `if __name__ == '__main__': pass`, устаревшие комментарии/TODO.
  Обновить `CLAUDE.md` под новую структуру.
  Обсуждение: (1) пустые `if __name__ == '__main__': pass` ни на что не влияют при импорте - убираем; код уровня
  модуля (настройки, `app`, `cache`) остаётся - решение пользователя.
  Результат: алиас `const` удалён, везде используется `scraper_settings` (`cli`, `launcher`, `parsers`, `tasks`,
  тест); удалены пустые `if __name__ == '__main__': pass` в `config`, `celery_app`, `parsers`, `tasks` (в `cli` и
  `launcher` блоки с вызовом `main()` остаются); удалён закомментированный код (`cli`, `launcher`, тест); TODO про
  Windows уже перенесён в `_compat.py` (1.3). CLAUDE.md обновлён под новую структуру в пунктах 1.1-1.4.
  Проверено: pytest 5 passed, pylint 10/10, mypy чисто.
