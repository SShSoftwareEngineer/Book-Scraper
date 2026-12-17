# Book Scraper

English version: [README.md](../README.md). Справочная документация в `docs/` написана на английском.

Распределённый скрейпер [books.toscrape.com](https://books.toscrape.com): Playwright, Celery, Redis и PostgreSQL. Работает
локально, в Docker Compose или в CI, а каждый запуск заканчивается итоговой сводкой и кодом выхода.

[![CI/CD](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/ci-cd.yaml/badge.svg)](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/ci-cd.yaml)
[![Live site check](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/live.yaml/badge.svg)](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/live.yaml)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](../LICENSE)

![Playwright](https://img.shields.io/badge/Playwright-2EAD33?logo=playwright&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-37814A?logo=celery&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-FF4438?logo=redis&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Poetry](https://img.shields.io/badge/Poetry-60A5FA?logo=poetry&logoColor=white)

**Содержание:** [Возможности](#возможности) | [Архитектура](#архитектура) | [Быстрый старт](#быстрый-старт) | [Демо](#демо) |
[Docker-образы](#docker-образы) | [Разработка](#разработка) | [Документация](#документация) |
[Дорожная карта](#дорожная-карта) | [Лицензия](#лицензия)

<p align="center">
  <img src="images/flower-tasks.jpg" alt="Flower: история задач Celery одного запуска" width="900">
</p>

## Возможности

- **Скрейпер на Playwright.** Обходит страницы списков (один список или все категории), берёт каждое поле страницы книги,
  включая всю таблицу «Product Information», и приводит их к типизированной модели pydantic.
- **Celery с пулом потоков.** У каждого потока воркера свой Chromium. Временные ошибки повторяются, постоянные
  (404, неожиданные данные страницы) нет; упавший браузер заменяется при следующей задаче.
- **Безопасная запись в базу.** Книги проходят через кэш Redis и записываются в PostgreSQL пачками через upsert:
  побеждает самый новый разбор URL, повторный запуск ничего не меняет, а одна плохая книга не теряет всю пачку.
- **Схема под Alembic.** Типизированные колонки (цены `NUMERIC`, рейтинг `SMALLINT`, `JSONB` для неизвестных полей) с
  правилами `NOT NULL` и `CHECK`.
- **Три способа запуска.** Docker Compose, локальный режим (в Docker только Redis) и GitHub Actions; лаунчеры сами
  запускают и останавливают сервисы, а скрейпер завершается с кодом `0` (OK), `1` (сбой) или `2` (частично).
- **Укреплённые контейнеры.** Пользователь без прав root, файловая система только для чтения, healthcheck и
  фиксированный порядок запуска.
- **Тесты.** Unit-тесты, интеграционные тесты (настоящие Chromium, Redis и PostgreSQL в Docker), живой canary на
  настоящем сайте; покрытие около 95%.
- **CI/CD.** Линтеры, тесты и порог покрытия, затем два Docker-образа публикуются в GHCR.

## Архитектура

```mermaid
flowchart LR
    CLI["Скрейпер (CLI)"] -->|"1. parse_book × N"| Q
    CLI -->|"3. collect_and_save"| Q
    CLI -.->|"опрашивает состояния задач"| S
    subgraph R["Redis"]
        Q[("БД 0: брокер<br/>очередь задач")]
        S[("БД 1: результаты<br/>состояния задач")]
        C[("БД 2: кэш<br/>book:task_id")]
    end
    Q --> W["Celery-воркер (потоки)<br/>parse_book: Playwright"]
    W -->|"2. JSON книги"| C
    W -.->|состояния| S
    Q --> CS["collect_and_save<br/>сканирует book:*, делит на пачки"]
    CS -->|"4. bulk_save_to_db(ids)"| Q
    Q --> BS["bulk_save_to_db<br/>читает кэш, upsert, удаляет ключи"]
    C --> BS
    BS --> DB[(PostgreSQL)]
    Beat["Celery Beat<br/>страховка"] -.-> Q
```

1. Скрейпер обходит страницы списков с помощью Playwright и отправляет в очередь Celery по одной задаче `parse_book` на книгу.
2. Потоки воркеров разбирают страницы и кладут каждую книгу в кэш Redis в виде JSON.
3. Когда все задачи разбора завершились, скрейпер запускает `collect_and_save`. Она сканирует кэш и передаёт id в
   `bulk_save_to_db` пачками; эта задача проверяет книги, делает upsert в PostgreSQL и удаляет ключи кэша.
4. Celery Beat запускает `collect_and_save` каждую минуту как страховку для книг, оставшихся в кэше (например, после
   аварии скрейпера). [Flower](https://flower.readthedocs.io) показывает воркеры и задачи.

Один сервер Redis обслуживает три логические базы: брокер (0), результаты задач (1) и кэш книг (2). Причины выбранной
архитектуры (пул потоков, кэш между разбором и записью, повторы, восстановление браузера): [architecture.md](architecture.md).

## Быстрый старт

| Способ запуска | Что и где работает | Что нужно | Команда |
|---|---|---|---|
| **Режим Docker** | всё в Docker: Redis, PostgreSQL, миграции, воркер, Beat, Flower, скрейпер | Docker | `docker compose up -d --build` |
| **Локальный режим** | в Docker только Redis; PostgreSQL, воркер, Beat, Flower и скрейпер на вашей машине | Docker, Python 3.14, Poetry, PostgreSQL, Chromium | `poetry run book-scraper-local` |
| **CI/CD** | GitHub Actions: линтеры, тесты, сборка и публикация образов | форк на GitHub или право на push | запускается сам при push и pull request |

### Режим Docker

```bash
git clone https://github.com/SShSoftwareEngineer/Book-Scraper.git
cd Book-Scraper
cp .env.example .env                     # демо-значения, работают как есть
mkdir -p logs/docker                     # PowerShell: New-Item -ItemType Directory -Force logs/docker
docker compose up -d --build             # первый запуск собирает образы, это занимает несколько минут
docker compose logs -f scraper           # скрейпер работает один раз; последние строки - итоговая сводка
```

Чтобы не собирать образы, сначала скачайте опубликованные: выполните `docker compose pull`, затем `docker compose up -d`.

- Flower (воркеры и задачи): <http://localhost:5556>
- Данные: `docker exec -it postgres-book-scraper psql -U postgres -d book_scraper`, затем `SELECT count(*) FROM books;`
- Остановка (данные остаются в томах): `docker compose stop`

Контейнеры запускают код из образов, поэтому после изменения кода снова выполните `docker compose up -d --build`.

### Локальный режим

Нужны PostgreSQL на вашей машине (`DB_*` в `.env`) и Chromium для Playwright:

```bash
poetry install
poetry run playwright install chromium
cp .env.example .env                     # затем укажите в DB_* свой PostgreSQL (база DB_NAME должна существовать)
poetry run book-scraper-local
```

### Лаунчеры

`book-scraper-docker` и `book-scraper-local` выполняют весь запуск за вас: поднимают сервисы в нужном порядке, показывают
лог скрейпера, ждут, пока кэш будет сохранён, останавливают то, что запустили, и завершаются с кодом выхода скрейпера
(`0`, `1`, `2`; `130` при Ctrl+C). Им нужны Python и Poetry; `poetry run book-scraper-docker` - это тот же режим Docker,
что и `docker compose up -d --build`. По шагам, порты обоих режимов и запуск по частям: [run-modes.md](run-modes.md).

## Демо

Запуск в режиме категорий занимает около минуты. Настройки этого запуска (в `.env`): `CRAWL_MODE=categories`,
`CATEGORIES=Travel, Mystery, Classics, Science Fiction, Poetry`, `MAX_PAGE_PER_CATEGORY=1`. Скрейпер нашёл 85 книг в
пяти категориях, разобрал их тремя потоками воркера и сохранил в PostgreSQL. Пока стек работает, Flower показывает
воркеры и каждую задачу (<http://localhost:5556> в режиме Docker):

<p align="center">
  <img src="images/flower-workers.jpg" alt="Flower: воркер Celery и счётчики задач" width="900">
</p>

Пример таблицы `books`:

```
 title                              | category | price | rating | available
------------------------------------+----------+-------+--------+-----------
 Animal Farm                        | Classics | 57.22 |      3 |         4
 Les Fleurs du Mal                  | Poetry   | 29.04 |      5 |         8
 A Time of Torment (Charlie Parker  | Mystery  | 48.35 |      5 |        14
 1,000 Places to See Before You Die | Travel   | 26.08 |      5 |         1
 Sharp Objects                      | Mystery  | 47.82 |      4 |        20
```

<details>
<summary>Лог скрейпера этого запуска (сокращённый)</summary>

```
[INFO] book_scraper.cli: Extracting book URLs...
[INFO] book_scraper.cli: Crawl finished: 5 of 5 listing(s) read completely, 85 unique URLs (0 duplicates removed)
[INFO] book_scraper.cli: Sending 85 parsing tasks to Celery workers...
[INFO] book_scraper.cli: All 85 parsing tasks submitted to queue
[INFO] book_scraper.cli: Progress: 1/85 parsing tasks finished (1 successful, 0 failed)
...
[INFO] book_scraper.cli: Progress: 85/85 parsing tasks finished (85 successful, 0 failed)
[INFO] book_scraper.cli: Parsing complete: 85 successful, 0 failed, 0 not finished (of 85)
[INFO] book_scraper.cli: Flushing remaining books to database...
[INFO] book_scraper.cli: Database write complete: 1 successful, 0 failed, 0 not finished (of 1)
[INFO] book_scraper.cli: Run result: OK (exit code 0), 85 book(s) parsed and saved
```

Лог воркера того же запуска (`logs/docker/worker.log`) показывает пачки записи в базу:

```
bulk_save_to_db: Saved 50 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
bulk_save_to_db: Saved 33 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
bulk_save_to_db: Saved 2 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
```

</details>

<details>
<summary>SQL-запросы к сохранённым данным</summary>

Подключение: `docker exec -it postgres-book-scraper psql -U postgres -d book_scraper`. Результаты ниже получены после
запуска выше, повторённого один раз.

Книг по категориям:

```sql
SELECT category, count(*) AS books FROM books GROUP BY category ORDER BY books DESC, category;
```
```
    category     | books
-----------------+-------
 Mystery         |    20
 Classics        |    19
 Poetry          |    19
 Science Fiction |    16
 Travel          |    11
```

Средняя, наименьшая и наибольшая цена по категориям (цены хранятся как `NUMERIC`, поэтому арифметика точная):

```sql
SELECT category, round(avg(price), 2) AS avg_price, min(price) AS min_price, max(price) AS max_price
FROM books GROUP BY category ORDER BY avg_price DESC;
```
```
    category     | avg_price | min_price | max_price
-----------------+-----------+-----------+-----------
 Travel          |     39.79 |     23.21 |     56.88
 Classics        |     36.55 |     14.82 |     58.63
 Poetry          |     35.97 |     14.19 |     57.31
 Science Fiction |     33.80 |     10.65 |     54.86
 Mystery         |     32.79 |     10.69 |     59.48
```

Пять самых дешёвых книг с высшим рейтингом:

```sql
SELECT title, category, price FROM books WHERE rating = 5 ORDER BY price, title LIMIT 5;
```
```
                                  title                                   | category | price
--------------------------------------------------------------------------+----------+-------
 The Collected Poems of W.B. Yeats (The Collected Works of W.B. Yeats #1) | Poetry   | 15.42
 Booked                                                                   | Poetry   | 17.49
 What Happened on Beale Street (Secrets of the South Mysteries #2)        | Mystery  | 25.37
 1,000 Places to See Before You Die                                       | Travel   | 26.08
 Les Fleurs du Mal                                                        | Poetry   | 29.04
```

Книг по рейтингам (рейтинг - число от 1 до 5):

```sql
SELECT rating, count(*) AS books FROM books GROUP BY rating ORDER BY rating DESC;
```
```
 rating | books
--------+-------
      5 |    11
      4 |    21
      3 |    13
      2 |    20
      1 |    20
```

Повторный запуск не добавляет строки: известный URL обновляется, только если новый разбор свежее, поэтому после второго
запуска в таблице по-прежнему 85 книг, а `scraped_at` сдвинулся (в логе воркера второго запуска написано
`Saved 0 new and 50 updated books`, ...):

```sql
SELECT count(*) AS books, count(DISTINCT url) AS urls, max(scraped_at) AS last_scraped FROM books;
```
```
 books | urls |         last_scraped
-------+------+-------------------------------
    85 |   85 | 2026-12-16 17:21:44.749939+00
```

</details>

## Docker-образы

CI собирает два образа и публикует их в GitHub Container Registry. Те же имена использует `docker-compose.yml`.

| Образ | Содержимое | Кто использует |
|---|---|---|
| `ghcr.io/sshsoftwareengineer/book-scraper/base` | окружение Python и код | `migrate`, Celery Beat, Flower |
| `ghcr.io/sshsoftwareengineer/book-scraper/heavy` | то же плюс Chromium | воркер Celery, скрейпер |

Теги: `latest` (ветка `main`), `sha-<commit>` для каждой сборки на `main` и версия релиза GitHub.
Слои, размеры и правила кэша сборки: [docker-images.md](docker-images.md).

## Разработка

```bash
poetry install                           # зависимости, включая группу dev
poetry run playwright install chromium
poetry run pytest                        # unit-тесты: не нужны Redis, PostgreSQL, браузер и сеть
poetry run pytest -m integration         # настоящие Chromium, Redis и PostgreSQL в Docker (testcontainers)
poetry run pytest -m live                # canary на настоящем сайте
poetry run pylint src tests migrations
poetry run mypy src tests migrations
```

Те же команды есть в коротком виде: `make help` выводит их список (`make install`, `make test`, `make lint`,
`make check`, `make up`, ...). Нужен GNU make; в Windows его ставят командой `winget install GnuWin32.Make` или
`choco install make`. Если в `PATH` раньше стоит другой `make` (например, из Delphi), вызывайте GNU make по полному пути
или поднимите его выше в `PATH`. Без make те же действия выполняют команды выше.

Что проверяет каждый набор тестов, что ему нужно и как измеряется покрытие: [testing.md](testing.md).

**CI** (`.github/workflows/ci-cd.yaml`): `lint`, `unit`, `integration` и `docker-build` идут параллельно, `coverage`
проверяет порог (95%), затем `build-and-push` публикует образы. Живой canary (`.github/workflows/live.yaml`) запускается
раз в неделю и вручную, отдельно от основного конвейера.

<p align="center">
  <img src="images/github-actions.jpg" alt="GitHub Actions: успешный запуск конвейера" width="900">
</p>

**Версия Poetry закреплена вручную в двух местах**: `version:` у `snok/install-poetry` в
`.github/actions/setup-python-poetry/action.yaml` (CI) и `pip install poetry==X` на стадии `builder` в `Dockerfile`
(образы). Обе должны совпадать с версией в первой строке `poetry.lock` (`generated by Poetry X`). При обновлении Poetry и
перегенерации lock-файла поднимайте обе в одном коммите.

<details>
<summary>Структура проекта</summary>

```
src/book_scraper/       скрейпер
  cli.py                точка входа (book-scraper), итоги запуска и коды выхода
  parsers.py            разбор страниц Playwright, классификация HTTP-статусов
  tasks.py              задачи Celery: parse_book, collect_and_save, bulk_save_to_db
  models.py             модель pydantic Book и нормализация данных страницы
  db.py                 соединение с PostgreSQL на единицу работы
  celery_app.py         настройка Celery и общий клиент кэша Redis
  config.py             настройки из окружения (.env)
  exceptions.py         постоянные / временные ошибки скрейпинга
  exit_codes.py         коды выхода скрейпера и лаунчеров
  _compat.py            настройка цикла событий Windows (применяется в __init__.py)
src/launcher/           лаунчеры режимов запуска (local_run, docker_run, runner, redis_tools, compose, ports)
migrations/, alembic.ini   схема базы данных (Alembic)
tests/                  unit-, интеграционные и live-тесты
docs/                   справочная документация
Dockerfile, docker-compose.yml   образы и стек режима Docker
.github/                workflows CI/CD и action подготовки окружения
```

</details>

## Документация

| Файл | Что в нём |
|------|-----------|
| [run-modes.md](run-modes.md) | Что лаунчеры делают по шагам, порядок стека Docker, запуск по частям, порты хоста обоих режимов |
| [architecture.md](architecture.md) | Совместимость с Windows, async и потоки, сохранение результатов в базу, отказоустойчивость |
| [error-handling.md](error-handling.md) | Постоянные и временные ошибки, ошибки записи в базу, коды выхода |
| [docker-images.md](docker-images.md) | Слои и размеры образов, правила кэша сборки |
| [testing.md](testing.md) | Как запускать каждый набор тестов, что ему нужно, покрытие, CI |

## Дорожная карта

Идеи, которые пока не сделаны:

- **SQLAlchemy.** Заменить сырой `psycopg2` на SQLAlchemy поверх Alembic: модели рядом со схемой, автогенерация
  миграций, проще тесты. Цена - переписывание `bulk_save_to_db`, где массовый upsert усложняется.
- **Разбор HTML на Python.** Брать `page.content()` и разбирать его обычной функцией на `beautifulsoup4` вместо
  JavaScript внутри браузера, чтобы парсер можно было тестировать без Chromium.

## Лицензия

Распространяется по [лицензии MIT](../LICENSE) (юридическую силу имеет английский текст в `LICENSE`).
