# ROADMAP

Рабочий план приведения проекта в порядок. Правила ведения - в `CLAUDE.md`. Каждый пункт сначала обсуждается,
потом делается. Выполненное отмечается `[x]` и дополняется записью о принятых решениях и результате.

**Цель:** профессионально выглядящий проект для портфолио (скрейпер books.toscrape.com на Playwright + Celery + Redis +
PostgreSQL) с тремя рабочими способами запуска: локально, в Docker, через CI/CD.

**Решения пользователя (общие):**
- Объём: ошибки логики + чистка + реструктуризация в пакет `src/book_scraper/`.
- Три режима работы (локально, Docker, CI/CD) сохраняются.
- Миграции БД - Alembic; `price` и `rating` хранить числами (см. 4.1).
- Нужны нормальные тесты вместо единственного формального.
- Комментарии и docstring двуязычные (EN / RU), образец даст пользователь.
- Ветка и отдельный чат на каждый этап (схема в 0.1). Коммитит только пользователь.

## Этап 0. Подготовка

- [x] 0.1 Выбрать схему названий веток. Решение пользователя: ветка на каждый этап, каждый этап - отдельный чат,
  название `<type>/stage-<N>-<slug>`, где type - тип коммита (`feat`, `fix`, `refactor`, `test`, `docs`, `build`).
  Ветки: 0 `docs/stage-0-roadmap`, 1 `refactor/stage-1-package-layout`, 2 `refactor/stage-2-parser`,
  3 `fix/stage-3-celery-reliability`, 4 `feat/stage-4-alembic`, 5 `refactor/stage-5-run-modes`,
  6 `test/stage-6-tests`, 7 `docs/stage-7-docstrings`, 8 `build/stage-8-ci-cd`, 9 `docs/stage-9-readme`.
  Ветки создаются от свежей `main`. Результат: локальная `main` обновлена (`5830130`), ветка этапа 0 создаётся
  пользователем перед первым коммитом.

- [x] 0.2 Определить судьбу `non_celery_code.py`: в индексе git он числится добавленным, на диске его нет, копия лежит
  в `Notes/` (в `.gitignore`). Решение пользователя: оставить в истории, если нет отрицательных последствий.
  Результат проверки: файла нет ни в индексе, ни в истории git (`git ls-files`, `git log --all`), других упоминаний в
  коде, Dockerfile и CI нет. Решение пользователя: закрыть без действий; копия остаётся локально в `Notes/`.

- [x] 0.3 Получить образец двуязычного docstring (формат Google / NumPy / reST, порядок EN и RU) - можно к этапу 7.
  Решение пользователя: стиль Google, порядок EN затем RU. Финальный образец утверждается в 7.1.
  Образцы пользователя (уточняют решение: русская строка идёт сразу под английской, без пустой строки и без
  отдельных блоков; секции Google - `Attributes:`, `Args:` и т.п. - пишутся один раз, по-английски, после описания):

  ```python
  """
  The module contains classes and functions for working with Telegram (Telethon): dialogs, messages, files, filters.
  Модуль содержит классы и функции для работы с Telegram (Telethon): диалоги, сообщения, файлы, фильтры.
  """

  """
  Sets a filter by dialog name
  Устанавливает фильтр по названию диалогов
  Attributes:
      value (str): form data
  """

  # The date stays in UTC as Telegram gives it; the local time is only for display and file names (`to_local`)
  # Дата остается в UTC, как ее отдает Telegram; локальное время - только для показа и имен файлов (`to_local`)
  ```

  Комментарии `#`: та же схема, EN-строка, под ней RU-строка. Решение пользователя: описания внутри секций (`Args`,
  `Returns` и т.п.) не переводить, только EN.

## Этап 1. Каркас пакета и конфигурация

- [x] 1.1 Структура `src/book_scraper/` (`config`, `celery_app`, `parsers`, `tasks`, `cli` - бывший `book_scraper.py`,
  `launcher` - бывший `run.py`), `[project.scripts]` в `pyproject.toml`, обновить импорты и `pythonpath` для pytest.
  Обсуждение: (1) импорты внутри пакета абсолютные (`from book_scraper.config import ...`) - решение пользователя;
  (2) консольная команда запуска launcher - `book-scraper-run` (файл модуля `launcher.py`, дефис в имени модуля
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

## Этап 2. Парсер: корректность и тестируемость

- [ ] 2.1 Разделить загрузку страницы и разбор HTML на чистые функции (тестируются на HTML-фикстурах без браузера).

- [ ] 2.2 Исправить сборку URL картинки (`lstrip("../")` убирает символы, а не префикс) и `MAX_PAGE_PER_CATEGORY`
  (`0` / пусто = без лимита, как написано в `.env.example`).

- [ ] 2.3 Ввести модель данных `Book` (pydantic или dataclass) и нормализацию полей: цена - число + валюта, рейтинг
  `One..Five` - 1..5, наличие «In stock (22 available)» - число. Перед фиксацией формата проверить сайт на исключения.

## Этап 3. Celery-задачи и надёжность

- [ ] 3.1 Убрать двойной финальный flush в бывшем `book_scraper.py` (`collect_and_save.delay()` вызывается дважды).

- [ ] 3.2 Заменить последовательный `task.get(timeout=30)` и `inspect().active()` на корректное ожидание всех задач
  (учитывать и задачи в очереди).

- [ ] 3.3 Разделить постоянные ошибки (404) и временные: retry только для временных.

- [ ] 3.4 Заменить `print` на `logging`, согласовать лимиты времени (в `run.py` 300/240, в `celery_app.py` 600/550).

## Этап 4. База данных и Alembic

- [ ] 4.1 Проверить данные сайта (валюты, форматы рейтинга) и спроектировать схему: числовые типы для цены и
  рейтинга, валюта, длины полей. Решение пользователя: числовые, если формат позволяет.

- [ ] 4.2 Первая миграция Alembic; убрать создание таблицы из `DatabaseTask`; закрывать соединения.

- [ ] 4.3 Запуск `alembic upgrade head` во всех режимах (локально, Docker, CI). Обсудить upsert вместо
  `ON CONFLICT DO NOTHING`.

## Этап 5. Три режима запуска

- [ ] 5.1 Локально: упростить launcher, убрать `docker compose stop` из `cleanup` (вызывается трижды), убрать
  хардкод `Scripts/python.exe`, единая точка входа через `[project.scripts]`.

- [ ] 5.2 Docker: убрать `.:/app` из production-сервисов, привести в порядок `read_only`/права на логи, применить
  `common-security` к scraper, healthcheck воркера, шаг миграций, почистить устаревшие комментарии в compose.

- [ ] 5.3 Проверить, что оба режима действительно работают end-to-end на живом сайте.

## Этап 6. Тесты

- [ ] 6.1 Структура `tests/unit` и `tests/integration`; перенести и переписать текущие тесты `tasks`.

- [ ] 6.2 Unit-тесты: парсер на HTML-фикстурах, конфиг, нормализация цены и рейтинга, `collect_and_save`,
  `bulk_save_to_db`, логика ожидания задач.

- [ ] 6.3 Integration-тесты с реальными Redis и Postgres (контейнеры); покрытие с порогом.

## Этап 7. Документация в коде

- [ ] 7.1 Утвердить формат двуязычного docstring по образцу пользователя.

- [ ] 7.2 Привести docstring и комментарии во всех модулях к единому стилю, type hints везде.

## Этап 8. CI/CD

- [ ] 8.1 Исправить lint (pylint только по `src` и `tests`, mypy), убрать установку Playwright из job тестов.

- [ ] 8.2 Тесты в CI с Postgres и Redis как services, покрытие, проверка миграций, кэш зависимостей.

- [ ] 8.3 Сборка и публикация Docker-образов: проверить после реструктуризации.

## Этап 9. README и оформление для портфолио

- [ ] 9.1 Переписать README под реальное состояние (архитектура, три режима запуска, примеры вывода и запросов к БД,
  скриншот Flower); исправить бейдж (`ci-cd.yaml`) и ссылку на отсутствующий `LICENSE`.

- [ ] 9.2 Добавить `LICENSE`, короткие команды (`Makefile` или аналог), раздел Roadmap в README.

## Перспективные решения

Идеи, которые сейчас не делаем, но можем вернуться к ним.

- **SQLAlchemy.** Заменить сырой `psycopg2` на SQLAlchemy (ORM или Core) поверх Alembic. Плюсы: модели вместе со
  схемой, автогенерация миграций, удобнее тесты. Минусы: лишний слой, переписывание `bulk_save_to_db`, массовая вставка
  сложнее. Решение пользователя: записать как перспективное, без прямой просьбы схему и модели не менять.
