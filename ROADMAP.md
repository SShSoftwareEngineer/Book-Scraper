# ROADMAP

Рабочий план приведения проекта в порядок. Правила ведения - в `CLAUDE.md`. Каждый пункт сначала обсуждается,
потом делается. Выполненное отмечается `[x]` и дополняется записью о принятых решениях и результате.

**Цель:** профессионально выглядящий проект для портфолио (скрейпер books.toscrape.com на Playwright + Celery + Redis +
PostgreSQL) с тремя рабочими способами запуска: локально, в Docker, через CI/CD.

**Решения пользователя (общие):**
- Объём: ошибки логики + чистка + реструктуризация в пакет `src/book_scraper/`.
- Три режима работы (локально, Docker, CI/CD) сохраняются.
- Миграции БД - Alembic; `price` и `rating` хранить числами (см. 4.1 в `docs/archive/stage-4-alembic.md`).
- Нужны нормальные тесты вместо единственного формального.
- Комментарии и docstring двуязычные (EN / RU), образец даст пользователь.
- Ветка и отдельный чат на каждый этап (схема веток - в архиве, этап 0, п. 0.1). Коммитит только пользователь.

## Выполненные этапы

- Этап 0. Подготовка - `docs/archive/stage-0-preparation.md` (схема названий веток, образцы docstring).
- Этап 1. Каркас пакета и конфигурация - `docs/archive/stage-1-package-layout.md`.
- Этап 2. Парсер: корректность и тестируемость - `docs/archive/stage-2-parser.md`.
- Этап 3. Celery-задачи и надёжность - `docs/archive/stage-3-celery-reliability.md`.
- Этап 4. База данных и Alembic - `docs/archive/stage-4-alembic.md`.
- Этап 5. Три режима запуска - `docs/archive/stage-5-run-modes.md`.

## Этап 6. Тесты

- [x] 6.1 Структура `tests/unit` и `tests/integration`; перенести и переписать текущие тесты `tasks`.
  **Решения пользователя:** (1) `tests/unit` зеркалит `src`: `tests/unit/book_scraper/` и `tests/unit/launcher/`;
  имена файлов уникальны, `__init__.py` не нужны. (2) `test_tasks.py` режется на `test_collect_and_save.py` и
  `test_bulk_save_to_db.py` (тест замены браузера из 6.2 - отдельным файлом); общие заглушки (`FakeCache`,
  `FakeCursor`, `FakeConnection`, `make_book`) выносятся фикстурами в `tests/unit/conftest.py`; `FakeConnection` из
  `test_db.py` остаётся на месте; поведение тестов не меняется (проверку SQL на реальной БД даст 6.3). (3)
  `tests/integration` - пустой каркас: `conftest.py` и маркер `integration`, который ставится на все тесты папки
  автоматически; `addopts = -m "not integration"` в `pytest.ini_options`, интеграционные запускаются
  `pytest -m integration`; контейнеры и порог покрытия - в 6.3; маркер `live` (см. 6.2, п. 6) исключается там же:
  `addopts = -m "not integration and not live"`. (4) Остальные файлы (`test_alembic_config.py`,
  `test_launcher*.py`, `test_docker_run.py`, `test_cli.py`, `test_db.py`, `test_models.py`) переезжают в `unit/` без
  изменений, кроме импортов и путей.
  **Результат:** 139 тестов перенесены без потерь, `pytest` (по умолчанию только unit), `pylint .` (10.00/10) и `mypy .`
  зелёные. `test_tasks.py` разрезан на `test_collect_and_save.py` (2 теста) и `test_bulk_save_to_db.py` (13 тестов);
  заглушки и фабрики книг вынесены в `tests/unit/conftest.py` фикстурами `make_book`, `make_book_model`, `new_cache`,
  `new_connection`, `now`. `test_alembic_config.py` лежит в `tests/unit/` (путь к `alembic.ini` через `parents[2]`).
  В `pyproject.toml`: `addopts = "--strict-markers -m 'not integration and not live'"`, маркеры `integration` и `live`;
  для mypy добавлены `explicit_package_bases = true` и `mypy_path = "src"` (два `conftest.py` с одним именем без
  `__init__.py`). `tests/integration/conftest.py` ставит маркер `integration` на все тесты папки (проверено временным
  тестом). Папка пока пустая: `pytest -m integration` вернёт код 5 («тестов нет») до пункта 6.2. Отдельная заметка для
  6.3: команда покрытия `-m "integration or not integration"` включит и тесты `live`, их нужно исключить явно.

- [x] 6.2 Unit-тесты: парсер на HTML-фикстурах, конфиг, нормализация цены и рейтинга, `collect_and_save`,
  `bulk_save_to_db`, логика ожидания задач, определение кода возврата (`cli.evaluate_run`, 3.6 из архива этапа 3),
  замена закрытого браузера в `tasks.get_browser_context` (на заглушках Playwright, 3.7 из архива этапа 3).
  **Решения пользователя:** (1) Парсер не переписываем: извлечение полей остаётся на JS (`EXTRACT_BOOK_JS`), боевой
  код не меняется. Разбор HTML на Python (`page.content()` + `beautifulsoup4`) записан в «Перспективные решения».
  (2) Парсер тестируется в три слоя. Слой 1, `tests/unit` (без браузера, фальшивая `page`): `check_response_status`,
  `build_book`, `parse_book_page`, `load_listing_page`, `crawl_listing` (повторы, пагинация, `MAX_PAGE_PER_CATEGORY`,
  остановка листинга с частичным результатом), `get_categories`, `select_categories`, `crawl_categories`;
  классификация ошибок в `tasks.parse_book` (`PermanentScrapeError` не повторяется, остальное повторяется), если её
  можно проверить без брокера, иначе переносится в 6.3. Слой 2, `tests/integration` (маркер `integration`, настоящий
  Chromium): HTML-фикстуры в `tests/fixtures/html/` (один неизменённый снимок реальной страницы книги и минимальные
  варианты: без описания, без рейтинга, другая валюта, лишняя строка в таблице), страница подаётся через
  `page.route`, так проверяются и ответы 404/500. Слой 3, «канарейка»: один тест с маркером `live` открывает
  реальную страницу книги на сайте и пропускает её через `parse_book_page`; в обычный прогон не входит, при
  недоступном сайте пропускается (`skip`); локальный кэш страницы не делаем (расписание в CI, см. 8.2). (3) Остальное:
  `parse_price` и `parse_rating` (таблица входов); конфиг (валидаторы `max_pages`, `crawl_mode`, `categories`,
  `task_worst_case`, настройки из переменных окружения без чтения реального `.env`); `cli.wait_for_tasks` (упавшая
  задача, состояния `PENDING`/`STARTED`/`RETRY`, остановка по простою, сброс таймера при прогрессе, пустой список);
  `cli.evaluate_run` (все ветки 3.6) и `check_wait_settings`; `tasks.get_browser_context` на заглушках Playwright
  (кэш контекста, замена закрытого браузера с WARNING, сброс до `await`, очистка при сбое запуска и `CancelledError`,
  `close_browser`, `scrape_book_with_browser` всегда закрывает страницу; `_thread_local` чистится автофикстурой).
  (4) Async-тесты через `asyncio.run()`, без `pytest-asyncio`. (5) `pytest-cov` добавляется как dev-зависимость
  сейчас, чтобы видеть пробелы по ходу работы; порог покрытия и CI - в 6.3 и 8.2. (6) Маркер `live` регистрируется
  вместе с `integration` и по умолчанию исключается (`addopts`, уточняет 6.1, п. 3).
  **Результат:** 309 тестов (291 unit, 17 integration, 1 live), `pylint .` 10.00/10, `mypy .` чистый. Покрытие
  `book_scraper` + `launcher` (ветви включены) выросло с 73% до 94% на unit + integration + live (замер без порога, порог
  ставится в 6.3). Остались непокрытыми: `cli.parse_args` / `configure_logging` / часть `main`, `__main__.py`, ветки
  `launcher.local_run`, `_compat`. Что сделано:
  - `pytest-cov 7.1.0` добавлен в dev-группу, `poetry.lock` обновлён.
  - `tests/unit/book_scraper/`: `test_models.py` (+ `parse_price`, `parse_rating`, `parse_available`), новые
    `test_config.py`, `test_parsers.py` (фальшивая страница: статусы, повторы, пагинация, категории, режим обхода),
    `test_parse_book.py`, `test_browser_context.py` (заглушки Playwright), `test_cli.py` (+ `wait_for_tasks` на
    поддельных часах, `evaluate_run`, `check_wait_settings`, `main`).
  - Классификация ошибок `tasks.parse_book` проверена без брокера: задача запускается в eager-режиме (`apply`), браузерная
    часть подменена; поэтому из 6.3 этот тест снят.
  - `tests/integration/test_parser_html.py` (17 тестов, настоящий Chromium, сеть не нужна: страницы отдаёт
    `page.route`), фикстура `run_in_browser` в общем `tests/conftest.py`. HTML: `tests/fixtures/html/book_real.html`
    (неизменённый снимок книги) и `listing_real.html` (снимок страницы категории с боковой панелью, добавлен сверх
    плана: проверяет селекторы листинга и категорий). Минимальные варианты (без описания, без картинки, без рейтинга,
    другая валюта, лишняя и недостающая строки, коды 404/410/429/503) собираются из шаблона `book_minimal.html`
    функцией `render_book`, а не лежат отдельными файлами (так короче и читаемее).
  - `tests/live/test_live_site.py` (маркер `live` ставит `tests/live/conftest.py`): листинг, категории и 3 книги на
    настоящем сайте; недоступный сайт даёт `skip`, смена вёрстки - падение. Запуск: `pytest -m live`.
  - В unit-`conftest.py` добавлены фикстуры `product_info` и `make_raw` (общие для `test_models.py` и `test_parsers.py`).
  - Описание запуска и требований к тестам: `docs/testing.md` (ссылка есть в README и `CLAUDE.md`).
  - Замечание для Windows: `pylint` падает с `UnicodeEncodeError` при выводе сообщения с символом `£` в консоли cp1251;
    обходится `PYTHONUTF8=1`, на CI (Linux) не проявляется.

- [x] 6.3 Integration-тесты с реальными Redis и Postgres (контейнеры); покрытие с порогом.
  **Перенесено из 6.2:** в `tests/integration` уже лежат тесты парсера на настоящем Chromium (HTML-фикстуры), поэтому
  integration-окружению нужен Chromium (`playwright install chromium`); порог покрытия считается по `pytest-cov`,
  добавленному в 6.2 (замер после 6.2: 94% на unit + integration + live). Тест классификации ошибок
  `tasks.parse_book` выполнен в 6.2 (unit, eager-режим), сюда не переносится.
  После 6.3 обновить `docs/testing.md`: требование Docker, команды и состав integration-тестов.
  **Решения пользователя:** (1) Redis и Postgres в тестах поднимает `testcontainers-python` (dev-зависимость):
  контейнеры `redis:8-alpine` и `postgres:17-alpine` (версии как в `docker-compose.yml`, закреплены константами),
  случайные порты, один раз на сессию, лениво (только когда тест просит фикстуру: тесты парсера с Chromium Docker не
  запускают). Если Docker недоступен, тест падает с понятным сообщением, а не пропускается. Настройки
  (`db_settings`, клиент `cache`) направляются на контейнеры подменой в фикстурах. Между тестами: `TRUNCATE books` и
  `FLUSHDB`. (2) Состав: `db_connection` на настоящей базе (commit, rollback, закрытие); миграции (`upgrade head`
  создаёт `books` с типами и `CHECK`, затем `downgrade base`, затем снова `upgrade`; перенесено из 4.4 и 8.2, схема
  в остальных тестах создаётся тем же `upgrade head`); `bulk_save_to_db` на Postgres (новая / обновлённая /
  неизменившаяся книга по `scraped_at`, побеждает самая новая версия, нарушение `CHECK` и `DataError` разбираются по
  одной книге через `SAVEPOINT`, если отвергнуты все книги - ключи остаются в кэше); `collect_and_save` на настоящем
  Redis (сканирование `book:*`, батчи, удаление ключей после записи, TTL); один сквозной тест `parse_book` -> кэш ->
  `collect_and_save` -> БД (браузерная часть подменена, задачи в режиме eager). Встроенный Celery-воркер с настоящим
  брокером не делаем (хрупко на Windows с пулом потоков, брокер проверен вручную в 5.5 и самими launcher'ами).
  (3) Покрытие: конфиг в `pyproject.toml` (`source` = `book_scraper` и `launcher`, `branch = true`, исключения для
  `if __name__ == '__main__'` и `pragma: no cover`); порог `fail_under` ставится после замера на уровень чуть ниже
  измеренного (округление вниз); обычный `pytest` идёт без `--cov`, покрытие unit + integration со сквозным порогом
  считает CI (8.2), локально: `pytest -m "integration or not integration" --cov`.
  **Результат:** 46 integration-тестов (17 парсера в Chromium из 6.2 + 29 новых на контейнерах), всего 338 тестов
  (291 unit, 46 integration, 1 live); `pylint .` 10.00/10, `mypy .` чистый. Покрытие 95.28% (ветви включены,
  `__main__.py` исключён); `fail_under = 95` в `pyproject.toml`. Порог проходят и одни unit-тесты (integration проверяют
  тот же код на настоящих сервисах), поэтому unit-job в CI может запускать `pytest --cov`. Что сделано:
  - `testcontainers 4.15.0` в dev-группе (`poetry.lock` обновлён); образы `postgres:17-alpine` и `redis:8-alpine`
    закреплены константами в `tests/integration/conftest.py`; контейнеры сессионные и ленивые; без Docker тест падает
    с сообщением `Cannot start the container ...` (проверено подменой `DOCKER_HOST`).
  - Схема создаётся настоящим `alembic upgrade head` в отдельном процессе (как в launcher и сервисе `migrate`); тесты
    миграций работают на отдельной свежей базе, остальные перед тестом очищают `books` (`TRUNCATE`), Redis - `FLUSHDB`.
  - Файлы: `test_database.py` (5), `test_migrations.py` (9), `test_bulk_save_postgres.py` (9), `test_cache_redis.py` (3),
    `test_pipeline.py` (3). Настоящая БД подтвердила разбор строк: переполнение `NUMERIC(10,2)` даёт `database_data`,
    нарушенный `CHECK` - `database_constraint`, потерянная таблица не ведёт к перебору по одной.
  - Образцы книг (`make_book`, `make_book_model`, `now`) перенесены из `tests/unit/conftest.py` в общий
    `tests/conftest.py`, чтобы их видели и integration-тесты.
  - Документация: `docs/testing.md`, `CLAUDE.md`, README обновлены (Docker, команды, состав, покрытие).
  - Для 8.2: unit-job `pytest --cov` (Docker и Chromium не нужны); integration-job `pytest -m integration` (нужны
    Chromium и Docker); порог 95 стоит на запас 0.28 п.п. и измерен на Windows - после первого прогона на Linux
    сверить и при необходимости снизить; сам порог дублировать в workflow не нужно.

## Этап 7. Документация в коде

- [ ] 7.1 Утвердить формат двуязычного docstring по образцу пользователя.

- [ ] 7.2 Привести docstring и комментарии во всех модулях к единому стилю, type hints везде.

## Этап 8. CI/CD

- [ ] 8.1 Исправить lint (pylint только по `src` и `tests`, mypy), убрать установку Playwright из job тестов.
  **Уточнение из 6.2:** unit-job остаётся без Playwright; Chromium ставится только в integration-job (см. 6.3, 8.2).

- [ ] 8.2 Тесты в CI (Redis и Postgres поднимает `testcontainers` внутри тестов, а не `services:`, см. 6.3), покрытие, проверка миграций (`upgrade`, `downgrade`, `upgrade`; перенесено из 4.4, см. `docs/archive/stage-4-alembic.md`), кэш зависимостей.
  **Перенесено из 6.2:** integration-job ставит Chromium (`playwright install chromium`, желательно с кэшем); тест с
  маркером `live` запускается отдельным job по расписанию (например, раз в неделю), падение сообщает о смене вёрстки
  сайта, но не блокирует PR.
  **Перенесено из 6.3:** проверка миграций (`upgrade`, `downgrade`, `upgrade`) - это интеграционный тест из 6.3, CI его
  только запускает; покрытие unit + integration со сквозным порогом `fail_under` считается командой `pytest --cov`;
  runner'у нужен Docker (на `ubuntu-24.04` есть).
  **Результат 6.3 для этого пункта:** порог `fail_under = 95` уже в `pyproject.toml` (достаточно `pytest --cov`); unit-job не
  требует ни Docker, ни Chromium; integration-job требует оба (контейнеры поднимает `testcontainers`, `services:` не
  нужны); после первого прогона на Linux сверить измеренное покрытие с порогом (см. результат 6.3).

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

- **Разбор HTML на Python.** Вместо `EXTRACT_BOOK_JS` (JS внутри браузера) брать `page.content()` и разбирать
  HTML чистой функцией `extract_book_raw(html)` на `beautifulsoup4` (запасной вариант: `selectolax`, `lxml` после
  проверки колёс под Python 3.14). Плюсы: парсер тестируется без Chromium, unit-job и 8.1 проще. Минусы: правка
  боевого кода, новая зависимость, `innerText` и Python-текст могут расходиться в пробелах (перед слиянием сверить оба
  способа на 50-100 живых книгах). Решение пользователя: записать как перспективное, сейчас парсер не менять (см. 6.2).
