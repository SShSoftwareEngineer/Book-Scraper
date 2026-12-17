# Book Scraper

Distributed scraper for [books.toscrape.com](https://books.toscrape.com): Playwright, Celery, Redis and PostgreSQL. It runs
locally, in Docker Compose or in CI, and every run ends with a summary and an exit code.

[![CI/CD](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/ci-cd.yaml/badge.svg)](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/ci-cd.yaml)
[![Live site check](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/live.yaml/badge.svg)](https://github.com/SShSoftwareEngineer/Book-Scraper/actions/workflows/live.yaml)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

![Playwright](https://img.shields.io/badge/Playwright-2EAD33?logo=playwright&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-37814A?logo=celery&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-FF4438?logo=redis&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Poetry](https://img.shields.io/badge/Poetry-60A5FA?logo=poetry&logoColor=white)

**Contents:** [Features](#features) | [Architecture](#architecture) | [Quick Start](#quick-start) | [Demo](#demo) |
[Docker images](#docker-images) | [Development](#development) | [Documentation](#documentation) |
[Roadmap](#roadmap) | [License](#license)

<p align="center">
  <img src="docs/images/flower-tasks.jpg" alt="Flower: history of the Celery tasks of one run" width="900">
</p>

## Features

- **Playwright scraper.** Walks the listing pages (one listing or every category), takes every field of a book page,
  including the whole "Product Information" table, and normalizes it into a typed pydantic model.
- **Celery with a threads pool.** Every worker thread has its own Chromium. Temporary errors are retried, permanent ones
  (404, unexpected page data) are not; a dead browser is replaced on the next task.
- **Safe database writes.** Books go through a Redis cache and are written to PostgreSQL in batches with an upsert: the
  newest scrape of a URL wins, a repeated run changes nothing, and one bad book does not lose its batch.
- **Schema under Alembic.** Typed columns (`NUMERIC` prices, `SMALLINT` rating, `JSONB` for unknown fields) with
  `NOT NULL` and `CHECK` rules.
- **Three ways to run.** Docker Compose, a local mode (only Redis in Docker) and GitHub Actions, with launchers that
  start and stop the services; the scraper exits with `0` (OK), `1` (failed) or `2` (partial).
- **Hardened containers.** A non-root user, a read-only filesystem, healthchecks and a fixed start order.
- **Tested.** Unit tests, integration tests (real Chromium, Redis and PostgreSQL in Docker), a live canary on the real
  site; coverage about 95%.
- **CI/CD.** Lint, tests and coverage gate, then two Docker images are published to GHCR.

## Architecture

```mermaid
flowchart LR
    CLI["Scraper (CLI)"] -->|"1. parse_book x N"| Q
    CLI -->|"3. collect_and_save"| Q
    CLI -.->|"polls task states"| S
    subgraph R["Redis"]
        Q[("DB 0: broker<br/>task queue")]
        S[("DB 1: results<br/>task states")]
        C[("DB 2: cache<br/>book:task_id")]
    end
    Q --> W["Celery worker (threads)<br/>parse_book: Playwright"]
    W -->|"2. book JSON"| C
    W -.->|states| S
    Q --> CS["collect_and_save<br/>scan book:*, split into batches"]
    CS -->|"4. bulk_save_to_db(ids)"| Q
    Q --> BS["bulk_save_to_db<br/>read cache, upsert, delete keys"]
    C --> BS
    BS --> DB[(PostgreSQL)]
    Beat["Celery Beat<br/>safety net"] -.-> Q
```

1. The scraper walks the listing pages with Playwright and sends one `parse_book` task per book to the Celery queue.
2. The worker threads scrape the pages and put every book into the Redis cache as JSON.
3. When all parsing tasks have finished, the scraper starts `collect_and_save`. It scans the cache and hands the ids to
   `bulk_save_to_db` in batches; that task validates the books, upserts them into PostgreSQL and deletes the cache keys.
4. Celery Beat runs `collect_and_save` every minute as a safety net for books left in the cache (for example after a
   crashed scraper). [Flower](https://flower.readthedocs.io) shows the workers and the tasks.

One Redis server serves three logical databases: the broker (0), the task results (1) and the book cache (2). The
reasons behind the design (threads pool, cache between parsing and writing, retries, browser recovery): [docs/architecture.md](docs/architecture.md).

## Quick Start

| Way to run | What runs where | What you need | Command |
|---|---|---|---|
| **Docker mode** | everything in Docker: Redis, PostgreSQL, migrations, worker, Beat, Flower, scraper | Docker | `docker compose up -d --build` |
| **Local mode** | only Redis in Docker; PostgreSQL, worker, Beat, Flower and scraper on your machine | Docker, Python 3.14, Poetry, PostgreSQL, Chromium | `poetry run book-scraper-local` |
| **CI/CD** | GitHub Actions: lint, tests, image build and publish | a GitHub fork or push access | runs by itself on a push and on a pull request |

### Docker mode

```bash
git clone https://github.com/SShSoftwareEngineer/Book-Scraper.git
cd Book-Scraper
cp .env.example .env                     # demo values, they work as they are
mkdir -p logs/docker                     # PowerShell: New-Item -ItemType Directory -Force logs/docker
docker compose up -d --build             # the first start builds the images, it takes a few minutes
docker compose logs -f scraper           # the scraper runs once; the last lines are the run summary
```

To skip the build, download the published images first: run `docker compose pull`, then `docker compose up -d`.

- Flower (workers and tasks): <http://localhost:5556>
- The data: `docker exec -it postgres-book-scraper psql -U postgres -d book_scraper`, then `SELECT count(*) FROM books;`
- Stop (the data stays in the volumes): `docker compose stop`

The containers run the code of the images, so after changing the code run `docker compose up -d --build` again.

### Local mode

Needs PostgreSQL on your machine (`DB_*` in `.env`) and Chromium for Playwright:

```bash
poetry install
poetry run playwright install chromium
cp .env.example .env                     # then set DB_* to your PostgreSQL (the database DB_NAME must exist)
poetry run book-scraper-local
```

### Launchers

`book-scraper-docker` and `book-scraper-local` do the whole run for you: they start the services in the right order, show
the scraper log, wait until the cache is saved, stop what they started and exit with the exit code of the scraper
(`0`, `1`, `2`; `130` on Ctrl+C). They need Python and Poetry; `poetry run book-scraper-docker` is the same Docker mode as
`docker compose up -d --build`. Step by step, the ports of both modes and the run by parts: [docs/run-modes.md](docs/run-modes.md).

## Demo

A run in the categories mode takes about a minute. The settings of this one (in `.env`): `CRAWL_MODE=categories`,
`CATEGORIES=Travel, Mystery, Classics, Science Fiction, Poetry`, `MAX_PAGE_PER_CATEGORY=1`. The scraper found 85 books in
five categories, parsed them with three worker threads and saved them to PostgreSQL. While the stack runs, Flower shows
the workers and every task (<http://localhost:5556> in the Docker mode):

<p align="center">
  <img src="docs/images/flower-workers.jpg" alt="Flower: the Celery worker and the task counters" width="900">
</p>

A sample of the `books` table:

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
<summary>Scraper log of the run (shortened)</summary>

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

The worker log of the same run (`logs/docker/worker.log`) shows the batches of the database write:

```
bulk_save_to_db: Saved 50 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
bulk_save_to_db: Saved 33 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
bulk_save_to_db: Saved 2 new and 0 updated books to database (0 already up to date, 0 duplicates, 0 skipped)
```

</details>

<details>
<summary>SQL queries on the saved data</summary>

Connect with `docker exec -it postgres-book-scraper psql -U postgres -d book_scraper`. The results below are from the run
above, after it was repeated once.

Books per category:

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

Average, lowest and highest price per category (prices are `NUMERIC`, so the arithmetic is exact):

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

The five cheapest books with the top rating:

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

Books per rating (the rating is a number from 1 to 5):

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

A repeated run does not add rows: a known URL is updated only when the new scrape is newer, so after the second run the
table still has 85 books and `scraped_at` has moved on (the worker log of the second run says `Saved 0 new and 50 updated
books`, ...):

```sql
SELECT count(*) AS books, count(DISTINCT url) AS urls, max(scraped_at) AS last_scraped FROM books;
```
```
 books | urls |         last_scraped
-------+------+-------------------------------
    85 |   85 | 2026-12-16 17:21:44.749939+00
```

</details>

## Docker images

CI builds two images and publishes them to GitHub Container Registry. The same names are used by `docker-compose.yml`.

| Image | Contents | Used by |
|---|---|---|
| `ghcr.io/sshsoftwareengineer/book-scraper/base` | Python environment and the code | `migrate`, Celery Beat, Flower |
| `ghcr.io/sshsoftwareengineer/book-scraper/heavy` | the same plus Chromium | Celery worker, scraper |

Tags: `latest` (the `main` branch), `sha-<commit>` for every build on `main` and the version of a GitHub Release.
Layers, sizes and the build cache rules: [docs/docker-images.md](docs/docker-images.md).

## Development

```bash
poetry install                           # dependencies, including the dev group
poetry run playwright install chromium
poetry run pytest                        # unit tests: no Redis, PostgreSQL, browser or network needed
poetry run pytest -m integration         # real Chromium, Redis and PostgreSQL in Docker (testcontainers)
poetry run pytest -m live                # canary on the real site
poetry run pylint src tests migrations
poetry run mypy src tests migrations
```

The same commands are available as short ones: `make help` lists them (`make install`, `make test`, `make lint`,
`make check`, `make up`, ...). They need GNU make; on Windows install it with `winget install GnuWin32.Make` or
`choco install make`. If another `make` comes first in your `PATH` (for example the one from Delphi), call GNU make by
its full path or move it up in `PATH`. Without make the commands above do the same.

What each suite checks, what it needs and how coverage is measured: [docs/testing.md](docs/testing.md).

**CI** (`.github/workflows/ci-cd.yaml`): `lint`, `unit`, `integration` and `docker-build` run in parallel, `coverage`
checks the threshold (95%), then `build-and-push` publishes the images. The live canary
(`.github/workflows/live.yaml`) runs weekly and by hand, separately from the main pipeline.

<p align="center">
  <img src="docs/images/github-actions.jpg" alt="GitHub Actions: a successful run of the pipeline" width="900">
</p>

**Poetry is pinned by hand in two places**: `version:` of `snok/install-poetry` in
`.github/actions/setup-python-poetry/action.yaml` (CI) and `pip install poetry==X` in the `builder` stage of the
`Dockerfile` (the images). Both must equal the version in the first line of `poetry.lock` (`generated by Poetry X`).
When you upgrade Poetry and regenerate the lock file, raise both in the same commit.

<details>
<summary>Project structure</summary>

```
src/book_scraper/       the scraper
  cli.py                entry point (book-scraper), run summary and exit codes
  parsers.py            Playwright parsing, HTTP status classification
  tasks.py              Celery tasks: parse_book, collect_and_save, bulk_save_to_db
  models.py             pydantic Book model and normalization of the page data
  db.py                 PostgreSQL connection per unit of work
  celery_app.py         Celery configuration and the shared Redis cache client
  config.py             settings from the environment (.env)
  exceptions.py         permanent / temporary scraping errors
  exit_codes.py         exit codes of the scraper and the launchers
  _compat.py            Windows event loop setup (applied in __init__.py)
src/launcher/           launchers of the run modes (local_run, docker_run, runner, redis_tools, compose, ports)
migrations/, alembic.ini   database schema (Alembic)
tests/                  unit, integration and live tests
docs/                   reference documentation
Dockerfile, docker-compose.yml   images and the Docker mode stack
.github/                CI/CD workflows and the setup action
```

</details>

## Documentation

| File | What is in it |
|------|---------------|
| [docs/run-modes.md](docs/run-modes.md) | What the launchers do step by step, the order of the Docker stack, run by parts, host ports of both modes |
| [docs/architecture.md](docs/architecture.md) | Windows compatibility, async and threads, saving results to the database, fault tolerance |
| [docs/error-handling.md](docs/error-handling.md) | Permanent and temporary errors, database write errors, exit codes |
| [docs/docker-images.md](docs/docker-images.md) | Layers and sizes of the images, the rules of the build cache |
| [docs/testing.md](docs/testing.md) | How to run each test suite, what it needs, coverage, CI |

## Roadmap

Ideas that are not done yet:

- **SQLAlchemy.** Replace raw `psycopg2` with SQLAlchemy on top of Alembic: models next to the schema, generated
  migrations, easier tests. The cost is a rewrite of `bulk_save_to_db`, where the bulk upsert gets harder.
- **HTML parsing in Python.** Take `page.content()` and parse it with a plain function on `beautifulsoup4` instead of
  JavaScript inside the browser, so the parser can be tested without Chromium.

## License

Released under the [MIT License](LICENSE).
