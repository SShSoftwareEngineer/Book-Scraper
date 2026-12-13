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

## Этап 5. Три режима запуска

**Решения пользователя (общие для этапа 5, обсуждены 2026-12-12):**
- Два режима, у каждого свой набор ресурсов. Локальный: в Docker только Redis (под Windows нативного Redis нет), всё
  остальное (PostgreSQL, worker, Beat, Flower, скрейпер) работает локально. Docker: весь стек в контейнерах.
- Режимы изолированы по портам и логам: Redis 6379 / 6380, PostgreSQL 5432 / 5433, Flower 5555 / 5556, каталоги логов
  `logs/local/` и `logs/docker/` (локальный / Docker). Подробности - в 5.1.
- Запуск каждого режима - отдельная команда (launcher): `book-scraper-local` и `book-scraper-docker`. Оба launcher'а
  поднимают и останавливают то, что нужно режиму, и возвращают наружу код результата.
- Код launcher'ов - пакет `src/launcher/` (на одном уровне с `book_scraper`, зависимость только `launcher` ->
  `book_scraper`): `local_run.py` (локальный), `docker_run.py` (Docker), `redis_tools.py` (проверка Redis,
  `wait_for_cache_drain`), `compose.py` (вызовы `docker compose` и подсказки при конфликтах). Коды возврата выносятся в
  `book_scraper/exit_codes.py` (`EXIT_OK`, `EXIT_FAILED`, `EXIT_PARTIAL` из `cli.py` и новый `EXIT_INTERRUPTED = 130`).
  Консольные команды объявлены в `[project.scripts]` (`launcher.local_run:main`, `launcher.docker_run:main`); в
  `pyproject.toml` пакет `launcher` добавляется в `packages`. Запуск возможен и файлом: `python -m launcher.local_run`.
  Пакет создаётся в 5.2 (вместе с переносом `book_scraper/launcher.py`), `docker_run.py` добавляет 5.3.
- README: схему разделения и таблицу портов пишет 5.1, цепочку шагов и «что запускать» локального режима - 5.2,
  Docker-режима - 5.3; общую переработку README делает 9.1 (эмодзи в заголовках README остаются как оформление,
  убираются только эмодзи и символы-модификаторы из кода программы).

- [x] 5.1 Раздельные ресурсы режимов (Redis, порты, логи).
  Разбор: Redis сейчас один на оба режима: локальный launcher подключается к службе `redis` compose (хост-порт
  `REDIS_PORT`), а worker Docker-стека (`restart: unless-stopped`) ходит в тот же контейнер, поэтому забирает задачи
  локального запуска и пишет книги в PostgreSQL контейнера. Кроме того, Flower и логи (`./logs/worker.log`,
  `beat.log`, `scraper.log`) у режимов общие.
  Решения пользователя: (1) Вариант A, по аналогии с PostgreSQL (локальный 5432, Docker 5433): полностью разделить
  ресурсы. Отклонены: B (один Redis, разные номера БД Redis: изоляция неполная, общий контейнер) и охранная проверка
  «запущен ли Docker-стек» (пользователь отказался). (2) compose: новая служба `redis-local` (профиль `local`,
  `container_name: redis-local-book-scraper`, хост-порт `${REDIS_PORT}`, healthcheck как у `redis`, без тома: данные
  нужны только на время запуска, ключи кэша и результаты Celery живут 3600 с (`result_expires` уже 3600), сброс -
  удалением контейнера). Служба `redis` Docker-стека публикуется на `${DOCKER_REDIS_PORT}`, Flower - на
  `${DOCKER_FLOWER_PORT}`, PostgreSQL - на `${DOCKER_DB_PORT}`. (3) Переменные с умолчаниями в compose:
  `DOCKER_REDIS_PORT=6380`, `DOCKER_FLOWER_PORT=5556`, `DOCKER_DB_PORT=5433`; класс `DockerSettings` в `config.py` (по
  нему Docker launcher проверяет Redis с хоста, 5.3); ключи в `.env.example`. (4) Логи: Docker-сервисы монтируют
  `./logs/docker:/app/logs`, локальный launcher пишет в `logs/local/` (это делает 5.2). (5) Проверить на живом Docker:
  служба из профиля стартует по явному имени (`docker compose up -d --wait redis-local`). (6) README: схема
  разделения и таблица портов (режим / Redis / PostgreSQL / Flower / логи).
  **Результат:** `docker-compose.yml` - служба `redis-local` (профиль `local`, `redis-local-book-scraper`, порт
  `${REDIS_PORT:-6379}`, healthcheck, без тома, сеть `book-scraper-network`); `redis` публикуется на
  `${DOCKER_REDIS_PORT:-6380}`, `postgres` - на `${DOCKER_DB_PORT:-5433}`, `flower` - на `${DOCKER_FLOWER_PORT:-5556}`;
  у worker, Beat, Flower и scraper том логов `./logs/docker:/app/logs`. `config.py` - класс `DockerSettings`
  (префикс `DOCKER_`, поля `redis_port`, `flower_port`, `db_port`) и экземпляр `docker_settings`; `.env.example` -
  раздел «Docker mode: host ports» и пояснения к ключам локального режима; README - раздел «Run Modes and Ports» с
  таблицей, Flower 5555 / 5556, `docker compose up -d --wait redis-local` вместо `docker run` в Quick Start;
  CLAUDE.md - описание разделения режимов. Проверено: `docker compose config` без ошибок; без профиля `redis-local`
  не входит в список служб, с профилем входит; `docker compose up -d --wait redis-local` по явному имени поднимает
  только его (healthy, PONG с хоста на 6379), `stop` и `down` отрабатывают (тестовые контейнер и сеть удалены);
  значения по умолчанию и переопределение `DOCKER_REDIS_PORT` в `DockerSettings` работают; 53 теста, pylint 10/10,
  mypy чисто. Не проверено: полный запуск Docker-стека с новыми портами и `logs/docker/` (это 5.3 и 5.5);
  `DOCKER_*` в локальном `.env` пользователя не добавлялись (работают значения по умолчанию). Локальный launcher пока
  по-прежнему пишет логи в `logs/` и ждёт Redis на 6379 (`logs/local/` и запуск `redis-local` - в 5.2).

- [x] 5.2 Локальный launcher (`src/launcher/local_run.py`, команда `book-scraper-local`).
  Исходные задачи: упростить launcher, убрать `docker compose stop` из `cleanup` (вызывается трижды), убрать хардкод
  `Scripts/python.exe`, единая точка входа через `[project.scripts]`. Из 3.5 (архив этапа 3): в `launcher.py` добавлена
  `wait_for_cache_drain` (ожидание перед остановкой сервисов, пока Beat сохранит остатки кэша); сохранить её при
  упрощении `launcher`. Из 3.6 (архив этапа 3): `launcher` только показывает код скрейпера в баннере; передать его наружу
  (`sys.exit(exit_code)`), переделав `cleanup` (вызывается трижды и всегда выходит с 0).
  Разбор: `cleanup` заканчивается `sys.exit(0)` и вызывается из обработчика сигнала, из `try`, из `except` и из
  `finally`, поэтому даже `sys.exit(1)` (Redis, БД или воркер недоступны) превращается в 0; `docker compose stop`
  останавливает весь compose-проект, а не то, что запустил launcher, и падает с `FileNotFoundError`, если нет
  `docker`; `PYTHON_EXE_PATH` содержит мёртвое условие `'Windows'`; три почти одинаковые функции запуска сервисов;
  `print_status` берёт процессы по индексу; `Path('logs').mkdir` выполняется при импорте; в сообщениях смесь русского
  и английского, остался символ-модификатор U+FE0F (остаток эмодзи).
  Решения пользователя: (1) Цепочка шагов: проверка Docker и порта Flower -> ping Redis (отвечает - берём как есть,
  не запускаем и в конце не останавливаем) -> иначе `docker compose up -d --wait redis-local` -> миграции
  (`alembic upgrade head`, как сейчас) -> worker, Beat, Flower -> скрейпер -> `wait_for_cache_drain` -> остановка
  локальных процессов -> `docker compose stop redis-local`, если запущен нами. Останавливается только то, что запущено
  этим launcher'ом. (2) Остановка - контекстный менеджер (класс `LocalServices`: `__enter__` запускает, `__exit__`
  один раз останавливает запущенное, в том числе при Ctrl+C и ошибке). `cleanup` с `sys.exit(0)` и `docker compose
  stop` всех контейнеров удаляется; SIGTERM превращается в `KeyboardInterrupt`; повторный Ctrl+C во время остановки её
  не прерывает. Отклонён вариант 1 (ручной `try/finally` с идемпотентной остановкой). (3) Код возврата: `main() -> int`
  и `sys.exit(main())`: ошибка запуска (нет `docker`, Redis, миграции, сервис не поднялся, порт Flower занят) -
  `EXIT_FAILED` (1), иначе код скрейпера (0/1/2), Ctrl+C - `EXIT_INTERRUPTED` (130, конвенция 128 + SIGINT:
  «прервано пользователем», а не сбой). Константы - в `book_scraper/exit_codes.py`, `cli.py` импортирует их оттуда.
  (4) Worker, Beat и Flower обязательны (сбой любого: остановка всего, код 1), единообразно с Docker. (5) Перед стартом
  порт Flower проверяется сокетом, при занятости понятная причина (Docker-стек или остатки аварийного выхода); у Beat
  и worker портов нет, их дубли не проверяются (безвредны: запись защищена `scraped_at`). (6) Конфликты контейнеров и
  портов: понятная подсказка (имя занято - `docker rm ...`, порт занят, `docker` не найден). (7) Python:
  `sys.executable`, константа `PYTHON_EXE_PATH` и условие `'Windows'` удаляются. Скрейпер - подпроцесс
  `[sys.executable, '-m', 'book_scraper']`; аргументы командной строки launcher'а не пробрасываются (уровни логов
  берутся из `.env`), флагов у launcher'а нет. Отклонён запуск `cli.main()` в том же процессе (Playwright и event loop
  в процессе, управляющем остановкой). Celery и Flower - `sys.executable -m celery`. (8) Структура кода: одна
  `start_service(...)` вместо трёх функций, процессы в словаре «имя -> Popen» (статус строится из него), каталог
  `logs/local/` создаётся в `main()`. (9) Вывод - `print`, только английский, без эмодзи и символов-модификаторов, в
  launcher и в баннере Docker в `cli.py` (простой текст). (10) Тесты: `tests/test_launcher.py` на заглушках
  `Popen`/`subprocess`: код возврата наружу, остановка ровно один раз, ошибки запуска дают 1, Ctrl+C даёт 130,
  проверка порта, подсказки; 6.2 это не покрывает. (11) README: цепочка шагов и «что запускать» (`poetry run
  book-scraper-local` из `[project.scripts]` или `poetry run python -m launcher.local_run`, файл
  `src/launcher/local_run.py`; заранее: Docker Desktop, локальный PostgreSQL 5432, `poetry install`, Chromium для
  Playwright, заполненный `.env`). Обновить README (Exit Codes: фраза «передача кода запланирована»), CLAUDE.md
  (launcher, Redis через compose вместо `docker run`).
  **Результат:** `book_scraper/launcher.py` перенесён `git mv` в пакет `src/launcher/` и переписан: `local_run.py`
  (`LocalServices` - контекстный менеджер, `ServiceError`, `run_migrations`, `run_scraper`, `main() -> int`),
  `redis_tools.py` (`ping_redis`, `wait_for_cache_drain` с параметрами), `compose.py` (`docker_available`,
  `compose_up`, `compose_stop`, `explain_compose_error`: вывод compose показывается по мере появления, подсказки для
  занятого имени контейнера, занятого порта и остановленного Docker), `ports.py` (`is_port_in_use`);
  `book_scraper/exit_codes.py` (`EXIT_OK/FAILED/PARTIAL` перенесены из `cli.py`, новый `EXIT_INTERRUPTED = 130`);
  `pyproject.toml` - пакет `launcher` в `packages`, скрипт `launcher.local_run:main` (после изменения нужен повторный
  `poetry install`). Удалены `cleanup`, `docker compose stop` всех контейнеров, `PYTHON_EXE_PATH`, три функции
  запуска сервисов, `check_redis`/`print_status` по индексам, `mkdir` при импорте; логи пишутся в `logs/local/`;
  Beat и Flower обязательны; SIGTERM превращается в `KeyboardInterrupt`; во время остановки Ctrl+C игнорируется;
  процессы останавливаются в порядке, обратном запуску; `sys.stdout` переводится в построчную буферизацию (иначе при
  выводе в канал, например в консоль IDE, порядок сообщений launcher'а и дочерних процессов путался). Вывод - `print`,
  английский, без эмодзи и U+FE0F (launcher и баннер Docker в `cli.py`). Попутно: `cli.py` пишет в лог порт Flower
  по режиму (5555 локально, `DOCKER_FLOWER_PORT` в контейнере) вместо зашитого 5555; `DockerSettings` читает пустое
  `DOCKER_*=` из `.env` как «значение по умолчанию» (`env_ignore_empty`: в `.env.example` теперь пустые значения).
  Тесты: `tests/test_launcher.py` переписан (заглушки `Popen`: порядок и параметры запуска, Redis уже работает /
  поднимается контейнер / нет Docker / сбой контейнера, занятый порт Flower, сбой миграций, сервис упал при старте,
  обратный порядок и однократность остановки, остановка при исключении и `KeyboardInterrupt`, `kill` после тайм-аута,
  игнор SIGINT при остановке, коды 0/1/2/130, SIGTERM) и новый `tests/test_launcher_tools.py` (порты на настоящем
  сокете, `compose`, `redis_tools`): 97 тестов, pylint 10/10, mypy чисто. README (Local Mode: шаги launcher'а, команды,
  «что запускать», Exit Codes, структура, таблица портов) и CLAUDE.md обновлены. Проверено вживую (`book-scraper-local`,
  Redis-контейнера не было, листинг из 20 книг на books.toscrape.com): `redis-local` поднят и остановлен, миграции,
  worker, Beat, Flower, скрейпер (20 из 20 разобраны и записаны), код 0, процессов Celery и Chromium после остановки
  нет, логи в `logs/local/`; с уже работающим `redis-local` launcher его использует и не останавливает; с занятым
  портом 5555 сразу выходит с кодом 1 и сообщением, ничего не запустив. Не проверено вживую: Ctrl+C (покрыт тестами),
  нет Docker, остановленный Docker Desktop, сбой миграций (покрыты тестами).
  Замечание: Dockerfile содержит устаревшие комментарии с `docker run ... book-scraper-local` - в 5.4.

- [x] 5.3 Docker launcher (`src/launcher/docker_run.py`, команда `book-scraper-docker`).
  Разбор: `docker compose up --abort-on-container-exit --exit-code-from scraper` одним вызовом не подходит: одноразовая
  служба `migrate` завершается сама, и остановка сработает слишком рано (проверить при реализации).
  Решения пользователя: (1) Цепочка шагов: проверка Docker и портов (`DOCKER_REDIS_PORT`, `DOCKER_FLOWER_PORT`,
  `DOCKER_DB_PORT`) -> `docker compose up -d --build` (сообщения о запуске сервисов печатает сам compose) ->
  `docker compose logs -f scraper` (подробные логи только по скрейперу) -> код возврата контейнера `scraper` ->
  `wait_for_cache_drain` (Redis с хоста по `DOCKER_REDIS_PORT`) -> `docker compose stop`. (2) Останавливается только
  запущенное этим запуском (сравнение списка запущенных служб до и после `up`; `scraper` всегда). (3) `stop` по
  умолчанию (быстрый следующий запуск, данные в томах целы); флага `--recreate` нет (пользователь не любит флаги,
  старые контейнеры можно удалить в Docker Desktop); `down` не используется. (4) Миграции делает служба `migrate`
  compose (worker, Beat и scraper ждут её), launcher их не запускает; при падении `migrate` `up` возвращает ошибку,
  launcher печатает подсказку (`docker compose logs migrate`), останавливает запущенное и возвращает 1. (5) Код
  возврата: код скрейпера (0/1/2), ошибка запуска - 1, Ctrl+C - 130 (остановка запущенного выполняется и при Ctrl+C,
  повторный Ctrl+C её не прерывает). (6) Контекстный менеджер `DockerServices`, общий код - `compose.py` и
  `redis_tools.py` из 5.2; `print`, английский без эмодзи, аргументов командной строки нет. (7) Конфликты: подсказки при
  занятых портах и именах контейнеров. (8) Тесты на заглушках `subprocess`. (9) README: цепочка шагов и «что
  запускать» (`poetry run book-scraper-docker` или `poetry run python -m launcher.docker_run`; без launcher:
  `docker compose up -d --build`, остановка `docker compose stop`; заранее: Docker Desktop и заполненный `.env`; Poetry
  нужен только для команды launcher). Описать и CI: ручных шагов нет, всё делает pipeline.
  **Результат:** `src/launcher/docker_run.py` (`DockerServices`, `run_scraper`, `main() -> int`, команда
  `book-scraper-docker` в `pyproject.toml`; после изменения нужен повторный `poetry install`). Цепочка: `docker` и
  `docker compose config --services` / `ps --status running` (список служб и работающих до запуска) -> проверка
  портов `DOCKER_REDIS_PORT`, `DOCKER_DB_PORT`, `DOCKER_FLOWER_PORT` только у служб, которые ещё не запущены (порт
  работающего нашего контейнера не считается конфликтом) -> `docker compose rm -f scraper` (завершённый контейнер
  прошлого запуска показал бы старые логи и старый код) -> `docker compose up -d --build` -> `docker compose logs
  --follow --no-log-prefix scraper` -> код контейнера (`docker compose ps --all --quiet` + `docker inspect`) ->
  `wait_for_cache_drain` (Redis с хоста, `DOCKER_REDIS_PORT`) -> `docker compose stop` служб, которые не работали до
  запуска, и `scraper` (работавшее до launcher'а остаётся, об этом пишется строка). Отступление от решений: `up`
  без `--wait` (одноразовые `migrate` и `scraper` завершаются штатно; здоровых зависимостей compose дожидается сам и
  возвращает ошибку, если `migrate` упал; `--abort-on-container-exit` не нужен); `compose_up` получил параметр
  `wait`. Общий код вынесен в `launcher/runner.py` (требование pylint к дублированию): `ServiceStack` (контекстный
  менеджер: однократная остановка, игнор Ctrl+C во время остановки, `print_status`/`has_started`/`stop_services` у
  наследника), `ServiceError`, `start_console` (SIGTERM -> `KeyboardInterrupt`, построчная буферизация),
  `print_result`, `run_mode` (весь `main()`); `LocalServices` из 5.2 переведён на него без изменения поведения.
  `compose.py`: `compose_remove`, `compose_services`, `compose_running_services`, `follow_logs`,
  `container_exit_code`, подсказка при сбое `migrate` (`didn't complete successfully` -> `docker compose logs
  migrate`) и при другой упавшей зависимости. README: раздел «Docker Mode» (цепочка, «что запускать», без launcher'а,
  CI без ручных шагов), Exit Codes, структура; CLAUDE.md. Тесты: `tests/test_docker_run.py` (старт без `--wait`,
  занятые порты, порт уже работающей службы, сбой `up` и подчистка, что останавливается, однократность, Ctrl+C и
  SIGTERM, код контейнера 0/1/2/неизвестен, `main`) и дополнения `tests/test_launcher_tools.py`: 138 тестов, pylint
  10/10 (код 0), mypy чисто. Проверено вживую (Docker 29.6.1, листинг из 20 книг): первый запуск со сборкой образов
  (около 6 минут), код 0, 20 из 20 книг, все службы остановлены; повторный запуск с уже работающим `redis` (остался
  работать, строка «Left running»); занятый порт 5556 - сообщение и код 1 без запуска и остановки; сбой миграций
  (неверный `DB_PASSWORD` в окружении) - `up` вернул ошибку, запущенное остановлено, код 1; после рефакторинга оба
  launcher'а (Docker и локальный) отработали с кодом 0, портов 5555/5556/6379/6380 никто не слушает. Не проверено
  вживую: Ctrl+C (покрыт тестами). Замечания: при первой сборке compose печатает весь вывод сборки (около тысячи
  строк; `--quiet-build` скрыл бы и причину сбоя сборки, поэтому не добавлен); баннер скрейпера в контейнере советует
  `docker-compose down` (текст не менялся: для запуска без launcher'а он подходит).

- [x] 5.4 Docker: образ самодостаточен (без `.:/app`), размеры образов и слои Dockerfile, `common-security` для
  scraper, healthcheck worker'а, права на логи, комментарии. Исходная заметка: вместе с `.:/app` исчезает анонимный том
  `/app/.venv`, из-за которого после смены зависимостей контейнер мог получать старое окружение; каталог логов
  `logs/docker/` и порты - из 5.1.
  Разбор: (a) `COPY . .` стоит в `runtime-base` до установки Chromium в `runtime-heavy`, поэтому любая правка в
  репозитории (даже README или ROADMAP) сбрасывает кэш, и `--build` launcher'а заново ставит `apt` и качает Chromium
  (около 185 МБ); (b) размеры образов раздуты дублированием слоёв: `chown -R appuser /app` копирует `.venv` отдельным
  слоем (+216 МБ), `chown -R appuser /ms-playwright` после установки Chromium делает то же с браузером (слой 1,04 ГБ);
  итого `runtime-base` (beat, flower, migrate) 780 МБ, `runtime-heavy` (worker, scraper) 2,25 ГБ; (c) `.:/app` и
  анонимный `/app/.venv` в compose скрывают содержимое образа: после аварийной перезагрузки образ оказался с
  повреждённым файлом `sqlalchemy/sql/schema.py` (0 байт), и `migrate` упал сразу, как только монтирования убрали; (d)
  у `scraper` нет `common-security`; (e) в compose и Dockerfile устаревшие комментарии (`Uncomment to run automatically
  on startup`, `SCRAPER_DELAY`, `docker run ... book-scraper-local`, русский без английского).
  Решения пользователя: (1) Убрать `.:/app` и `/app/.venv` у `migrate`, worker, Beat и scraper: контейнер запускает
  код образа (то, что собирает CI); после правки кода нужна пересборка (launcher делает `--build`, при запуске без
  launcher'а - `docker compose up -d --build`; записать в README). Старые анонимные тома остаются мусором: один раз
  `docker volume prune`. (2) Логи: каталог `./logs/docker:/app/logs` остаётся монтированием; launcher создаёт
  `logs/docker/` до `up` (иначе на Linux Docker создал бы его от root, и `appuser` не смог бы писать); в README заметка
  для Linux. У Flower монтирование логов убирается (у него нет `--logfile`). Остальная часть `/app` read-only.
  (3) `common-security` для scraper (`read_only`, tmpfs, `cap_drop`, лимиты). (4) Healthcheck worker'а:
  `celery -A book_scraper.celery_app inspect ping -d celery@$$HOSTNAME`, интервал 30 с, `timeout` 10 с (проба занимает
  около 5 с), `start_period` 30 с; `scraper` ждёт `celery_worker: service_healthy`, поэтому при упавшем worker'е `up`
  сразу возвращает ошибку, а не ждёт `TASK_WAIT_TIMEOUT`; у Beat проверки нет (подходящей пробы нет). (5) Комментарии
  в compose и Dockerfile - EN/RU, устаревшее убирается. (6) Dockerfile делается в 5.4 (не отдельным пунктом): в образ
  копируются только `src`, `alembic.ini`, `migrations` (не `COPY . .`), права через `COPY --chown` без рекурсивного
  `chown`, Chromium без `chown` и до копирования кода; два финальных этапа поверх общей основы, имена целей
  `runtime-base` и `runtime-heavy` сохраняются (их использует CI). Размеры образов проверить до и после (пользователь:
  часть образов раньше была по 2 ГБ из-за копирования в каждый, на размеры надо обратить внимание).

  **Результат:** `Dockerfile` переписан: этапы `builder` -> `system-base` (пользователь, venv через `COPY
  --chown`, кода нет) -> `browser` (Chromium, кода нет) и две цели для CI и compose: `runtime-base` (system-base + код)
  и `runtime-heavy` (browser + код); в образ копируются только `src`, `alembic.ini`, `migrations`, рекурсивных `chown`
  нет, Chromium ставится `playwright install --only-shell` (код запускает браузер с `headless=True`, полный Chromium
  был лишним, около 390 МБ); комментарии EN/RU. Размеры (`docker images`): `runtime-base` (beat, flower, migrate) 780
  -> 496 МБ, `runtime-heavy` (worker, scraper) 2,25 -> 1,37 ГБ. Проверено на копии проекта: после правки файла в `src`
  слой Chromium берётся из кэша (`CACHED`), пересобираются только слои с кодом (секунды). `docker-compose.yml`:
  убраны `.:/app` и `/app/.venv` у `migrate`, worker, Beat и scraper (у Flower убрано и монтирование логов), у worker
  healthcheck (`celery inspect ping`, 30 с / 10 с / `start_period` 30 с), `scraper` под `common-security`,
  `restart: "no"` и `depends_on: celery_worker: service_healthy`; в начале файла описан порядок работы стека;
  комментарии EN/RU, убраны устаревшие (`Uncomment to run automatically on startup`, `SCRAPER_DELAY`). Launcher
  создаёт `logs/docker/` до `up` (тест). README: порядок работы стека, правило «код берётся из образа, после правки
  пересобрать», `mkdir -p logs/docker` и `docker volume prune` для запуска без launcher'а, раздел «Docker Image Layout»
  вместо «Docker Multi-Stage Optimization» (цифры в нём были неверные); CLAUDE.md - пункт Docker. Проверено вживую:
  стек без `.:/app` с `scraper` под `read_only`/2 ГБ и healthcheck worker'а (`healthy` через 20 с, проба около 5 с) -
  код 0, 20 из 20 книг; после аварийной перезагрузки компьютера образ оказался повреждён (`sqlalchemy/sql/schema.py` 0
  байт), `migrate` упал сразу, как только монтирование убрали, пересборка без кэша всё исправила (раньше такой дефект
  скрывал анонимный том `/app/.venv`); итоговый прогон `book-scraper-docker` на новых образах - код 0, 20 из 20
  книг, всё остановлено. 139 тестов, pylint 10/10 (код 0), mypy чисто. Не проверено вживую: Ctrl+C (тесты), права на
  `logs/docker/` на Linux (на Windows права не ограничивают), поведение при упавшем worker'е (`up` должен вернуть
  ошибку по `depends_on`). Пользователю: после получения изменений `docker volume prune` (старые анонимные тома
  `/app/.venv`) и первая сборка образов займёт несколько минут.

- [x] 5.5 Проверить, что оба режима (оба launcher'а) действительно работают end-to-end на живом сайте, в том числе
  одновременно (порты, Redis и логи не пересекаются, см. 5.1).
  **Результат:** проверено на живом сайте books.toscrape.com (`MAX_PAGE_PER_CATEGORY=10`, 200 книг на режим).
  Каждый launcher по отдельности отработал в 5.2, 5.3 и 5.4 (код 0). Одновременный запуск (Docker, через 5 с
  локальный): оба с кодом 0, `Run result: OK`, 200 книг разобрано и записано; фазы скрейпинга пересеклись (Docker
  17:25:41-17:27:31 UTC, локальный 17:26:23-17:28:24 UTC, общих около 68 с). В середине прогона: заняты шесть разных
  портов (5555, 6379, 5432 - локальный режим; 5556, 6380, 5433 - Docker), оба Flower отвечают 200, два отдельных
  Redis (контейнеры `redis-local-book-scraper` и `redis-book-scraper`) с разными наборами ключей кэша (145 и 57), в БД
  каждого режима после прогона по 200 книг (локальная PostgreSQL 5432 и контейнер 5433). Worker каждого режима обработал
  ровно 200 задач `parse_book` (не 400: задач друг друга они не берут), логи разделены (`logs/local/` и
  `logs/docker/`). После завершения никаких контейнеров и слушающих портов 5555/5556/6379/6380/5433 не осталось.
  Первый параллельный прогон (60 книг) фазы скрейпинга не пересёк (Docker закончил раньше, чем стартовал локальный
  скрейпер), поэтому его повторили с 200 книгами и почти одновременным стартом. Не проверено: Ctrl+C вживую (тесты),
  Linux. Этап 5 закрыт; перенос в `docs/archive/` - отдельным шагом.

## Этап 6. Тесты

- [ ] 6.1 Структура `tests/unit` и `tests/integration`; перенести и переписать текущие тесты `tasks`.

- [ ] 6.2 Unit-тесты: парсер на HTML-фикстурах, конфиг, нормализация цены и рейтинга, `collect_and_save`,
  `bulk_save_to_db`, логика ожидания задач, определение кода возврата (`cli.evaluate_run`, 3.6 из архива этапа 3),
  замена закрытого браузера в `tasks.get_browser_context` (на заглушках Playwright, 3.7 из архива этапа 3).

- [ ] 6.3 Integration-тесты с реальными Redis и Postgres (контейнеры); покрытие с порогом.

## Этап 7. Документация в коде

- [ ] 7.1 Утвердить формат двуязычного docstring по образцу пользователя.

- [ ] 7.2 Привести docstring и комментарии во всех модулях к единому стилю, type hints везде.

## Этап 8. CI/CD

- [ ] 8.1 Исправить lint (pylint только по `src` и `tests`, mypy), убрать установку Playwright из job тестов.

- [ ] 8.2 Тесты в CI с Postgres и Redis как services, покрытие, проверка миграций (`upgrade`, `downgrade`, `upgrade`; перенесено из 4.4, см. `docs/archive/stage-4-alembic.md`), кэш зависимостей.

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
