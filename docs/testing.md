# Testing

How to run the tests of the project and what each kind of test needs.

## Test suites at a glance

| Suite | Folder | Marker | Run | Needs | Count (approx.) | Time |
|---|---|---|---|---|---|---|
| Unit | `tests/unit/` | none | `poetry run pytest` | Python dependencies only | 322 | ~3 s |
| Integration | `tests/integration/` | `integration` | `poetry run pytest -m integration` | Chromium for Playwright; Docker (Redis and PostgreSQL in containers) | 46 | ~45 s |
| Live | `tests/live/` | `live` | `poetry run pytest -m live` | Chromium **and** internet access to books.toscrape.com | 1 | ~6 s |

A plain `poetry run pytest` runs **only the unit tests**: `pyproject.toml` excludes the markers `integration` and
`live` by default (`addopts = --strict-markers -m 'not integration and not live'`). The marker of a folder is set
automatically by the `conftest.py` of that folder, so a test needs no decorator.

The unit tests never touch Redis, PostgreSQL, a browser or the network: Redis, the database connection and Playwright
are replaced by stand-ins (see [Fixtures](#fixtures)). The integration tests use the real thing: Chromium and, in
Docker containers, Redis and PostgreSQL.

## What you need

| Requirement | For | How |
|---|---|---|
| Python 3.14 and Poetry with the dev group | everything | `poetry install` (the dev group has pytest, pytest-cov, pylint, mypy) |
| Chromium for Playwright | integration (parser tests), live | `poetry run playwright install chromium` (on a clean Linux machine add `--with-deps`) |
| Internet access | live only | the test opens https://books.toscrape.com; if the site is unreachable the test is **skipped**, not failed |
| Docker (running, reachable by the current user) | integration (database, migrations, Redis, pipeline tests) | nothing to install: [testcontainers](https://testcontainers-python.readthedocs.io/) starts `postgres:17-alpine` and `redis:8-alpine` (the versions of `docker-compose.yml`) on random ports, once per session, and removes them afterwards; the first run pulls the images (about a minute). The parser tests use Chromium only and never start Docker |

No `.env` file is needed: the settings tests build the settings from the environment only, the unit tests replace the
cache and the database, and the integration tests point the application at their own containers.

If Docker is not available an integration test that needs a container **fails** with `Cannot start the container ...`
(it is deliberately not skipped, so a green run always means that the checks were made). Pick the tests that do not
need Docker with `-k parser_html`.

## Commands

```powershell
poetry run pytest                              # unit tests (the default run)
poetry run pytest -m integration               # integration tests: real Chromium on saved HTML, no network
poetry run pytest -m live                      # canary test on the real site
poetry run pytest -m "not live"                # unit + integration (everything that works offline)
poetry run pytest -m "live or not live"        # absolutely everything

poetry run pytest tests/unit/book_scraper/test_bulk_save_to_db.py                       # one file
poetry run pytest tests/unit/book_scraper/test_cli.py::test_main_returns_ok_when_every_book_was_parsed_and_saved
poetry run pytest -k "browser_context"         # by a part of the name

# coverage (pytest-cov): the settings are in pyproject.toml, the report lists the lines that are not covered
poetry run pytest -m "not live" --cov
poetry run pytest --cov                        # unit tests only: the coverage is the same, 95%
```

**Coverage threshold.** `[tool.coverage.report] fail_under = 95` in `pyproject.toml` (measured 95.28%, branches
included; `__main__.py` is omitted). It is enforced only when the run has `--cov`; the plain `pytest` measures nothing.
The unit tests alone already reach it, the integration tests check the same code against real services.

The last `-m` on the command line wins over the one in `addopts`, which is why `-m integration` runs the integration
tests only (and not unit + integration). To run several kinds together use an expression such as `-m "not live"`.

Static checks that CI runs as well:

```powershell
poetry run pylint src tests migrations
poetry run mypy src tests migrations
```

On a Windows console with the cp1251 code page `pylint` can fail with `UnicodeEncodeError` when a message contains the
`£` sign; set `PYTHONUTF8=1` before running it. Linux and CI are not affected.

## What each suite checks

### Unit (`tests/unit/`, mirrors `src/`)

| File | Covers |
|---|---|
| `book_scraper/test_models.py` | `parse_price`, `parse_rating`, `parse_available`, `parse_count`, `parse_product_info`, `build_book`, the cache JSON round trip, `explain_invalid_book` |
| `book_scraper/test_config.py` | settings classes: defaults, `MAX_PAGE_PER_CATEGORY`, `CRAWL_MODE`, `CATEGORIES`, `task_worst_case`, positive timeouts, Docker ports |
| `book_scraper/test_parsers.py` | parser logic on a fake Playwright page: HTTP status classification, retries, pagination, `MAX_PAGE_PER_CATEGORY`, partial results, categories, the choice of the crawl by `CRAWL_MODE` |
| `book_scraper/test_parse_book.py` | retry rules of the `parse_book` task (permanent / temporary / unknown errors, retry limit, `TASK_TIMEOUT`); runs in the Celery eager mode, no broker |
| `book_scraper/test_browser_context.py` | `get_browser_context` and helpers on Playwright stand-ins: reuse, replacement of a closed browser, clean-up after a failed start |
| `book_scraper/test_collect_and_save.py` | `collect_and_save`: scan of the cache and splitting into batches |
| `book_scraper/test_bulk_save_to_db.py` | `bulk_save_to_db`: upsert, newest scrape wins, bad cache entries, database rejections, rollback (cache and connection are stand-ins) |
| `book_scraper/test_db.py` | `db_connection`: commit, rollback, close |
| `book_scraper/test_cli.py` | `wait_for_tasks` (fake clock), `evaluate_run`, `check_wait_settings`, `main`, summary of skipped books |
| `book_scraper/test_compat.py` | the Windows setup (`is_windows`, event loop policy, Celery variable): the system is faked, so both branches are checked on any OS and the coverage does not depend on it |
| `launcher/test_launcher.py`, `test_docker_run.py`, `test_launcher_tools.py` | the launchers of both run modes (start and stop of services, exit codes, Ctrl+C) and their helpers |
| `test_alembic_config.py` | `alembic.ini` is ASCII-only |
| `test_docstring_style.py` | every module, class and function of `src/` has an EN + RU docstring (opening quotes on their own line, no blank lines between sections) and type hints; the checker itself is tested on a compliant and a broken source (rules: `docs/docstring-style.md`) |

### Integration (`tests/integration/`)

| File | Needs | Checks |
|---|---|---|
| `test_parser_html.py` | Chromium | the real JavaScript (`EXTRACT_BOOK_JS`) and the CSS selectors on saved HTML; HTTP error classification of a real response |
| `test_database.py` | Docker (PostgreSQL) | `db_connection`: commit, rollback, closing of the connection, an unreachable server |
| `test_migrations.py` | Docker (PostgreSQL) | `alembic upgrade head` (columns, types, constraints, index), the CHECK rules reject bad rows, upgrade twice, `downgrade base` and `upgrade` again; Alembic runs as a separate process like in the launcher |
| `test_bulk_save_postgres.py` | Docker (PostgreSQL, Redis) | `bulk_save_to_db` on the real upsert: typed columns, the newest scrape wins, duplicates in a batch, a value that does not fit a column, a broken constraint, every book rejected, a missing table, bad cache entries |
| `test_cache_redis.py` | Docker (Redis) | `collect_and_save` on a real SCAN: only `book:*` keys, every key once, batches of `BATCH_SIZE` |
| `test_pipeline.py` | Docker (PostgreSQL, Redis) | `parse_book` -> cache (with TTL) -> `collect_and_save` -> database -> empty cache, a repeated run with newer and with older scrapes; the browser is replaced, Celery runs eagerly (no broker) |

The database tests share one PostgreSQL for the whole session: the schema is created once by `alembic upgrade head`,
every test starts with an empty `books` table, and the migration tests get a brand new database of their own.

#### HTML fixtures of the parser tests

Chromium never reaches the network: `page.route` answers every request from the saved HTML of `tests/fixtures/html/`.

| File | What it is |
|---|---|
| `book_real.html` | unchanged snapshot of a real book page (A Light in the Attic) |
| `listing_real.html` | unchanged snapshot of a real category page (Poetry) with the sidebar |
| `book_minimal.html` | template of a small book page for the border cases (no description, no image, no rating, another currency, missing or extra table rows); filled in by `render_book()` in the test |

HTTP errors (404, 410, 429, 503) are served the same way, so the classification of a real browser response is checked
too.

If the site changes its markup, these tests keep passing (they use the saved pages); the **live** test is the one
that fails. Then refresh the snapshots and fix the parser:

```powershell
curl -o tests/fixtures/html/book_real.html "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
curl -o tests/fixtures/html/listing_real.html "https://books.toscrape.com/catalogue/category/books/poetry_23/index.html"
```

### Live (`tests/live/test_live_site.py`)

A canary on the real site: the first listing page, the category sidebar and the first three books must be read and
normalized into valid books. A failure means that the site changed (or the parser broke); an unreachable site only
skips the test (`pytest -rs` shows the reason). It is never part of a normal run.

## Fixtures

| Fixture | File | What it gives |
|---|---|---|
| `make_book`, `make_book_model`, `now` | `tests/conftest.py` | factories of sample books (JSON string as in the cache / `Book` object) and the fixed `scraped_at` moment (unit and integration) |
| `new_cache`, `new_connection` | `tests/unit/conftest.py` | stand-ins of the Redis cache and the database connection (`new_connection(known_urls=...)`) |
| `product_info`, `make_raw` | `tests/unit/conftest.py` | raw "Product Information" table and raw book values as the browser returns them |
| `run_in_browser` | `tests/conftest.py` | runs an async action on a page of a real headless Chromium; with `pages={url: (status, html)}` it serves saved HTML without a network |
| `postgres_server`, `redis_server` | `tests/integration/conftest.py` | session-wide containers (started on first use) |
| `database`, `insert_book` | `tests/integration/conftest.py` | the test database for one test: the application is pointed at it, `books` is empty; a factory of existing rows |
| `empty_database` | `tests/integration/conftest.py` | a brand new database without tables (migration tests), dropped afterwards |
| `redis_cache` | `tests/integration/conftest.py` | an empty Redis database used by the tasks instead of the default cache client |
| `eager_celery` | `tests/integration/conftest.py` | Celery runs `.delay()` in this process, no broker |

## Layout

```
tests/
├── conftest.py              # sample books (make_book, ...), run_in_browser (Chromium)
├── unit/                    # no Redis, PostgreSQL, browser or network
│   ├── conftest.py          # cache and connection stand-ins, raw book values
│   ├── book_scraper/        # tests of src/book_scraper
│   ├── launcher/            # tests of src/launcher
│   ├── test_alembic_config.py
│   └── test_docstring_style.py
├── integration/             # marker `integration` is set by its conftest.py (which also starts the containers)
│   ├── test_parser_html.py
│   ├── test_database.py, test_migrations.py
│   ├── test_bulk_save_postgres.py, test_cache_redis.py
│   └── test_pipeline.py
├── live/                    # marker `live` is set by its conftest.py
│   └── test_live_site.py
└── fixtures/html/           # saved pages used by the integration tests
```

## CI

`.github/workflows/ci-cd.yaml` (on push and pull request to main/master/develop, on a release, by hand) runs these jobs
on `ubuntu-24.04`:

| Job | What it does | Needs |
|---|---|---|
| `lint` | `poetry check --lock`, `pylint` and `mypy` on `src tests migrations` | - |
| `unit` | `pytest --cov` (the unit tests) | no Docker, no Chromium |
| `integration` | `pytest -m integration --cov` (includes the migration test: upgrade, downgrade, upgrade) | Chromium (installed by the job, cached by the Playwright version) and Docker (preinstalled on the runner; the containers are started by testcontainers, no `services:`) |
| `coverage` | combines the data files of `unit` and `integration`, writes the table to the job summary and checks `fail_under` from `pyproject.toml` | `unit`, `integration` |
| `docker-build` | builds both Dockerfile targets without pushing (also on pull requests) and smoke-tests the images: `book-scraper --help`, `alembic --version`, not root, Chromium in `heavy` and no browser in `base` | Docker (preinstalled) |
| `build-and-push` | builds and pushes the two images `<registry>/<owner>/book-scraper/base` and `/heavy` with the tags `latest` (main/master), `sha-<commit>` and the version of a GitHub Release (only on main/master or a release) | all of the above |

`lint`, `unit`, `integration` and `docker-build` run in parallel; `docker-build` and `build-and-push` share the build
cache (one scope per target). The first publication creates the packages as private: make them public once in the
package settings on GitHub (a workflow cannot do it). The `unit` and `integration` jobs run with `--cov-fail-under=0`
(neither set covers the code alone) and upload their data files (`.coverage.unit`, `.coverage.integration`, with
`relative_files = true` in `pyproject.toml`) as artifacts; the single threshold check is in `coverage`. To get the same
number locally: run both suites with `COVERAGE_FILE=.coverage.unit` / `.coverage.integration`, then
`poetry run coverage combine` and `poetry run coverage report`.

The environment of every job is prepared by the composite action `.github/actions/setup-python-poetry` (Python 3.14,
Poetry 2.5.1, the `.venv` cache keyed by `poetry.lock`, `poetry install`, optionally Chromium). A new push to a pull
request cancels its previous run.

The Poetry version is pinned by hand: the `version:` of `snok/install-poetry` in that action and `poetry==X` in the
`builder` stage of the `Dockerfile` must both equal the version in the first line of `poetry.lock`. When Poetry is
upgraded and `poetry.lock` is regenerated, raise both in the same commit.

`.github/workflows/live.yaml` runs `pytest -m live -rs` every Monday at 06:00 UTC and by hand. It is a separate
workflow, so a failure (the site changed its markup) never blocks a pull request; GitHub sends an e-mail about it. An
unreachable site only skips the test (the reason is in the log). GitHub switches scheduled workflows off after 60 days
without activity in the repository.

## Troubleshooting

- `'pytest' is not recognized` after `poetry run pytest`: the environment is out of date, run `poetry install`
  (or use `poetry run python -m pytest`).
- `Executable doesn't exist ... playwright install` in an integration or live test: run
  `poetry run playwright install chromium`.
- `Cannot start the container ...` in an integration test: Docker is not running or not reachable (start Docker
  Desktop / the daemon). If the Ryuk helper container cannot start in your environment, set
  `TESTCONTAINERS_RYUK_DISABLED=true` (the containers are then removed by the fixtures only).
- `pytest -m integration` runs fewer tests than expected: `-m` replaces the default filter, so it selects the
  integration tests only; use `-m "not live"` for unit + integration.
- A live test is skipped: the site is not reachable from this machine; see the reason with `pytest -m live -rs`.
