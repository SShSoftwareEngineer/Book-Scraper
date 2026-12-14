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
- Этап 6. Тесты - `docs/archive/stage-6-tests.md`.
- Этап 7. Документация в коде - `docs/archive/stage-7-docstrings.md` (итоговые правила стиля - `docs/docstring-style.md`).

## Этап 8. CI/CD

- [x] 8.1 Исправить lint (pylint только по `src` и `tests`, mypy), убрать установку Playwright из job тестов.
  **Уточнение из 6.2:** unit-job остаётся без Playwright; Chromium ставится только в integration-job (см. 6.3 в `docs/archive/stage-6-tests.md`, 8.2).
  **Состояние на начало обсуждения:** CI на `main` зелёный, локально `pylint .`, `mypy .`, `poetry check --lock` чистые; пункт - наведение порядка, не срочная починка. Убрать из workflow шаблонный комментарий `# Укажите вашу директорию с кодом`.
  **Предложения пользователя:**
  (1) решение пользователя: pylint запускается по `src tests migrations` (`migrations/env.py` остаётся под линтом; `migrations/versions` по-прежнему в `ignore-paths`). Корень проекта в lint-job остаётся установленным (`poetry install` без `--no-root`), иначе pylint не увидит `book_scraper` и `launcher`.
  (2) решение пользователя: mypy запускается по тому же списку, `src tests migrations` (один набор путей на оба линтера).
  **Результат:** в `ci-cd.yaml` lint-job запускает `pylint src tests migrations` и `mypy src tests migrations`, шаблонный комментарий удалён, из job `test` убран шаг `playwright install`. Локально: pylint 10.00/10, mypy без замечаний (46 файлов), 312 unit-тестов проходят. Команды обновлены в `CLAUDE.md` и `docs/testing.md`. (3) решение пользователя: версия Poetry в обоих jobs закреплена (`2.5.1`, как в шапке `poetry.lock`) вместо `latest`; при обновлении Poetry версию в workflow поднимать вручную. Незакреплённый `pip install poetry` в `Dockerfile` относится к 8.3.
  **Передано в 8.2:** в job `test` не включён `virtualenvs-in-project`, поэтому кэш `.venv` ничего не хранит; нужен ли параллельный запуск lint и test (сейчас `needs: lint`).

- [x] 8.2 Тесты в CI (Redis и Postgres поднимает `testcontainers` внутри тестов, а не `services:`, см. 6.3 в `docs/archive/stage-6-tests.md`), покрытие, проверка миграций (`upgrade`, `downgrade`, `upgrade`; перенесено из 4.4, см. `docs/archive/stage-4-alembic.md`), кэш зависимостей.
  **Перенесено из 6.2:** integration-job ставит Chromium (`playwright install chromium`, желательно с кэшем); тест с
  маркером `live` запускается отдельным job по расписанию (например, раз в неделю), падение сообщает о смене вёрстки
  сайта, но не блокирует PR.
  **Перенесено из 6.3:** проверка миграций (`upgrade`, `downgrade`, `upgrade`) - это интеграционный тест из 6.3, CI его
  только запускает; покрытие unit + integration со сквозным порогом `fail_under` считается командой `pytest --cov`;
  runner'у нужен Docker (на `ubuntu-24.04` есть).
  **Результат 6.3 для этого пункта:** порог `fail_under = 95` уже в `pyproject.toml` (достаточно `pytest --cov`); unit-job не
  требует ни Docker, ни Chromium; integration-job требует оба (контейнеры поднимает `testcontainers`, `services:` не
  нужны); после первого прогона на Linux сверить измеренное покрытие с порогом (см. результат 6.3 в `docs/archive/stage-6-tests.md`).
  **Решения пользователя:**
  (1) Структура и покрытие: jobs `unit` (`pytest --cov`) и `integration` (`pytest -m integration --cov`) пишут свои
  файлы покрытия (с `--cov-fail-under=0`: порог на неполном наборе не проверяется) и загружают их как artifacts; третий job `coverage` объединяет их (`coverage combine`), проверяет
  порог `fail_under` и пишет таблицу в Job Summary; в конфиг coverage добавляется `relative_files = true`.
  (2) Порядок: `lint`, `unit`, `integration` идут параллельно; `coverage` ждёт `unit` и `integration`;
  `build-and-push` ждёт все четыре. В каждый job добавляется `timeout-minutes`, в workflow - `concurrency` с отменой
  устаревших прогонов одной ветки.
  (3) Кэш: `.venv` (по `poetry.lock` и версии Python), браузер Playwright (`~/.cache/ms-playwright` по версии Playwright;
  при попадании в кэш - только `playwright install-deps chromium`); образы Docker не кэшируются; подготовка окружения
  (Python, Poetry 2.5.1, кэш, `poetry install`) выносится в composite action `.github/actions/setup-python-poetry`.
  (4) Live-тест: отдельный workflow `.github/workflows/live.yaml` (не блокирует PR и не смешивается с основным CI),
  запуск по расписанию раз в неделю (понедельник, 06:00 UTC) и вручную (`workflow_dispatch`); команда
  `pytest -m live -rs` (причины пропусков видны в логе); автоматическое создание issue при падении не делаем.
  (5) Порог покрытия: сначала замерить на Linux в первом прогоне CI (`coverage` job), при тесном запасе снизить
  `fail_under` отдельным коммитом. Тесты на `_compat.py` (подмена `platform.system()`) сейчас не делаем: на Linux
  `_compat.py` строки 38-41 и 50 не выполняются, из-за этого покрытие там ниже, чем на Windows (замер 95.28%).
  **Результат:** создан composite action `.github/actions/setup-python-poetry` (Python 3.14, Poetry 2.5.1, кэш `.venv`
  по `poetry.lock` и версии Python, `poetry install`, вход `chromium` - браузер кэшируется по версии Playwright);
  `ci-cd.yaml` переписан: `lint`, `unit`, `integration` параллельно, `coverage` (combine, таблица в Job Summary, порог),
  `build-and-push` ждёт все четыре; добавлены `timeout-minutes`, `concurrency` (отмена только для pull request) и
  `permissions: contents: read`; создан `live.yaml`; в `pyproject.toml` добавлен `relative_files = true`. Проверено
  локально: unit 312 тестов, integration 46, `coverage combine` объединил оба файла, итог 95%, порог проходит;
  integration отдельно даёт 46%, поэтому `--cov-fail-under=0` в `unit` и `integration` нужен. На Windows непокрыты ветки
  `_compat.py` для не-Windows (строка 29, `49->exit`), на Linux будут непокрыты строки 38-41 и 50: запас порога на
  Linux покажет первый прогон.
  **Первый прогон на GitHub (draft PR):** все jobs зелёные. Покрытие на Linux: 1135 операторов, 46 пропущено
  (на Windows 43), 244 ветви, итог 95% (порог 95 пройден); в `_compat.py` не покрыты строки 38-41 и 50, как и
  ожидалось. Порог не меняем; в `[tool.coverage.report]` добавлен `precision = 2` (запас над порогом виден в
  Job Summary с двумя знаками). Повторный прогон с `precision = 2`: на Linux 95.07% (запас 0.07 п.п.), кэши `.venv` и
  браузера сработали; запас увеличивается в 8.4. Проверка кэшей на повторном прогоне и первый запуск `live.yaml` (возможен только после
  слияния в `main`) остаются на момент слияния.

- [ ] 8.3 Сборка и публикация Docker-образов: проверить после реструктуризации.
  **Состояние на начало обсуждения:** `build-and-push` на `main` проходит; локально обе цели собираются (`runtime-base`
  496 МБ, 82 с; `runtime-heavy` 1.37 ГБ, 126 с с нуля), запуск внутри образов работает (`book-scraper --help`,
  `alembic --version`, пользователь `appuser`, Chromium в `heavy`). Найдено: образы собираются только на `main` и
  release; четыре сборки на две цели с общим кэшем `type=gha`; теги `metadata-action` не используются (опубликованы
  только изменяемые теги `:celery-worker`, `:celery-beat`, `:flower`, `:scraper`); `pip install poetry` без версии;
  в `.env.example` нет `REGISTRY` и `IMAGE_NAME`, которые требует compose.
  **Решения пользователя:**
  (1) Проверка сборки в PR: отдельный job `docker-build`, параллельно с `lint`, `unit`, `integration`, на всех
  событиях; собирает обе цели без публикации и запускает быструю проверку образов (`book-scraper --help`,
  `alembic --version`, пользователь не root, для `heavy` каталог Chromium в `/ms-playwright`); `build-and-push`
  добавляет его в `needs`.
  (2) Структура сборки и теги (схема T4): два образа вместо четырёх, по одному на цель Dockerfile:
  `ghcr.io/<owner>/book-scraper/base` (`runtime-base`: `migrate`, `celery_beat`, `flower`) и
  `ghcr.io/<owner>/book-scraper/heavy` (`runtime-heavy`: `celery_worker`, `scraper`); у каждой сборки свой `scope`
  кэша (`base`, `heavy`), общий для `docker-build` и `build-and-push`; два шага `metadata-action` и две сборки.
  Теги: `latest` (только `main`), `sha-<коммит>` (каждая публикация), версия release (`type=semver`, только на
  GitHub Release). Имена образов `base` и `heavy` выбраны по содержимому образа (стабильнее списка сервисов);
  в `docker-compose.yml` пять строк `image:` меняются на `${REGISTRY}/${IMAGE_NAME}/base:latest` и `.../heavy:latest`,
  обновляются `CLAUDE.md` и README; старые теги `:celery-worker`, `:celery-beat`, `:flower`, `:scraper` пакета
  `book-scraper` в GHCR остаются, удалить их можно вручную.
  (3) В `Dockerfile` Poetry закрепляется: `pip install --no-cache-dir poetry==2.5.1` (как в composite action и
  `poetry.lock`); при обновлении Poetry версию поднимать в обоих местах вручную. Правило и места записаны в
  `CLAUDE.md` (пункт «Poetry version») и в разделе CI `docs/testing.md`; в README - при переписывании в 9.1.
  (4) В `.env.example` добавляются `REGISTRY` и `IMAGE_NAME` пустыми, как все остальные ключи (файл - образец, все
  параметры заполняются своими значениями; в комментарии даётся пример: `ghcr.io` и `<пользователь GitHub>/book-scraper`).
  **Результат (правки внесены, ждёт прогона в PR):** `Dockerfile` - `poetry==2.5.1`; `docker-compose.yml` - пять
  строк `image:` на `base:latest` и `heavy:latest`; `.env.example` - пустые `REGISTRY` и `IMAGE_NAME`; `ci-cd.yaml` -
  job `docker-build` (две сборки с `load: true`, проверка запуска, кэш `scope=base` и `scope=heavy`) и новый
  `build-and-push` (два `metadata-action`, две сборки, `needs` включает `docker-build`); `CLAUDE.md` и
  `docs/testing.md` обновлены. Проверено локально: `docker compose config --images` показывает `base:latest` (3
  сервиса) и `heavy:latest` (2), обе цели собираются с закреплённым Poetry (`base` 496 МБ, `heavy` 1.37 ГБ), проверка
  запуска из `docker-build` проходит. Не проверено: сам job `docker-build` на GitHub (первый прогон PR),
  публикация и теги (только после слияния в `main`; после неё сделать пакеты публичными в настройках GHCR, удалить
  старые теги `:celery-worker`, `:celery-beat`, `:flower`, `:scraper` пакета `book-scraper`); отметить 8.3 `[x]`
  после этих проверок.

- [ ] 8.4 Тесты на `_compat.py`: запас покрытия на Linux.
  **Причина:** на Linux в CI покрытие 95.07% при пороге 95 (запас 0.07 п.п., около одного оператора): строки 38-41 и
  50 `_compat.py` выполняются только на Windows, а тестов на этот модуль нет.
  **Решение пользователя:** писать тесты на `_compat.py` с подменой `platform.system()` (порог 94 отклонён: он
  ослабляет защиту вместо устранения причины).
  **План (на обсуждение):** `tests/unit/book_scraper/test_compat.py`: `is_windows` (`Windows`, `win32`, `Linux`,
  `Darwin`); `setup_event_loop_policy` на Windows вызывает `asyncio.set_event_loop_policy` с
  `WindowsProactorEventLoopPolicy` (вызов и класс подменяются через `monkeypatch`, класс - с `raising=False`, потому
  что на Linux его нет; настоящая политика цикла в тестах не меняется), на других системах ничего не делает;
  `setup_celery_environment` ставит `FORKED_BY_MULTIPROCESSING=1` на Windows и не трогает окружение на других.
  Docstring двуязычные (`docs/docstring-style.md`). Ожидаемый эффект около +0.4 п.п. (проверить измерением),
  порог 95 остаётся. После правок синхронизировать список тестов в `docs/testing.md` и `CLAUDE.md`.
  **Результат:** добавлен `tests/unit/book_scraper/test_compat.py` (10 тестов, 322 unit-теста всего). Подмена класса
  политики сделана через `monkeypatch.setitem(vars(asyncio), ...)`: `setattr` на Windows читает старое значение и
  даёт `DeprecationWarning`, а на Linux класса нет. Окружение восстанавливается (`setenv` перед вызовом). `pylint`
  10.00/10, `mypy` чистый; локально `_compat.py` 100%, unit-покрытие 95.50% (было 95.28% на Windows при замере 6.3);
  на Linux ожидается около 95.5% вместо 95.07%, точное число покажет CI. `docs/testing.md` и `CLAUDE.md` обновлены.
  Пункт отметить `[x]` после зелёного прогона PR.

## Этап 9. README и оформление для портфолио

- [ ] 9.1 Переписать README под реальное состояние (архитектура, три режима запуска, примеры вывода и запросов к БД,
  скриншот Flower); исправить бейдж (`ci-cd.yaml`) и ссылку на отсутствующий `LICENSE`.
  **Из 8.3:** в README описать образы GHCR (`base` и `heavy`, теги `latest`, `sha-<коммит>`, версия) и короткий
  раздел для разработчика: Poetry закреплён вручную в `setup-python-poetry/action.yaml` и `Dockerfile`, версия должна
  совпадать с `poetry.lock` (правило уже есть в `CLAUDE.md` и `docs/testing.md`, README переписывается целиком в 9.1,
  поэтому текст туда переносится при переписывании).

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
  способа на 50-100 живых книгах). Решение пользователя: записать как перспективное, сейчас парсер не менять (см. 6.2 в `docs/archive/stage-6-tests.md`).
