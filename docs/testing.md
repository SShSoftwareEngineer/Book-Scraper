# Testing

How to run the tests of the project and what each kind of test needs.

## Test suites at a glance

| Suite | Folder | Marker | Run | Needs | Count (approx.) | Time |
|---|---|---|---|---|---|---|
| Unit | `tests/unit/` | none | `poetry run pytest` | Python dependencies only | 291 | ~3 s |
| Integration | `tests/integration/` | `integration` | `poetry run pytest -m integration` | Chromium for Playwright | 17 | ~15 s |
| Live | `tests/live/` | `live` | `poetry run pytest -m live` | Chromium **and** internet access to books.toscrape.com | 1 | ~6 s |

A plain `poetry run pytest` runs **only the unit tests**: `pyproject.toml` excludes the markers `integration` and
`live` by default (`addopts = --strict-markers -m 'not integration and not live'`). The marker of a folder is set
automatically by the `conftest.py` of that folder, so a test needs no decorator.

The unit tests never touch Redis, PostgreSQL, a browser or the network: Redis, the database connection and Playwright
are replaced by stand-ins (see [Fixtures](#fixtures)).

## What you need

| Requirement | For | How |
|---|---|---|
| Python 3.14 and Poetry with the dev group | everything | `poetry install` (the dev group has pytest, pytest-cov, pylint, mypy) |
| Chromium for Playwright | integration, live | `poetry run playwright install chromium` (on a clean Linux machine add `--with-deps`) |
| Internet access | live only | the test opens https://books.toscrape.com; if the site is unreachable the test is **skipped**, not failed |
| Docker | nothing yet | the tests with real Redis and PostgreSQL in containers are item 6.3 of `ROADMAP.md`; this file will be updated then |

No `.env` file is needed: the settings tests build the settings from the environment only, and the other tests
replace the cache and the database.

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

# coverage (pytest-cov); term-missing lists the lines that are not covered
poetry run pytest -m "not live" --cov=book_scraper --cov=launcher --cov-branch --cov-report=term-missing
```

The last `-m` on the command line wins over the one in `addopts`, which is why `-m integration` runs the integration
tests only (and not unit + integration). To run several kinds together use an expression such as `-m "not live"`.

Static checks that CI runs as well:

```powershell
poetry run pylint .
poetry run mypy .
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
| `launcher/test_launcher.py`, `test_docker_run.py`, `test_launcher_tools.py` | the launchers of both run modes (start and stop of services, exit codes, Ctrl+C) and their helpers |
| `test_alembic_config.py` | `alembic.ini` is ASCII-only |

### Integration (`tests/integration/test_parser_html.py`)

Runs the real JavaScript (`EXTRACT_BOOK_JS`) and the CSS selectors in Chromium. The browser never reaches the network:
`page.route` answers every request from the saved HTML of `tests/fixtures/html/`.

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
| `make_book`, `make_book_model` | `tests/unit/conftest.py` | factories of sample books (JSON string as in the cache / `Book` object) |
| `new_cache`, `new_connection` | `tests/unit/conftest.py` | stand-ins of the Redis cache and the database connection (`new_connection(known_urls=...)`) |
| `now` | `tests/unit/conftest.py` | fixed `scraped_at` moment of the sample books |
| `product_info`, `make_raw` | `tests/unit/conftest.py` | raw "Product Information" table and raw book values as the browser returns them |
| `run_in_browser` | `tests/conftest.py` | runs an async action on a page of a real headless Chromium; with `pages={url: (status, html)}` it serves saved HTML without a network |

## Layout

```
tests/
├── conftest.py              # run_in_browser (shared by integration and live)
├── unit/                    # no Redis, PostgreSQL, browser or network
│   ├── conftest.py          # sample books, cache and connection stand-ins, raw book values
│   ├── book_scraper/        # tests of src/book_scraper
│   ├── launcher/            # tests of src/launcher
│   └── test_alembic_config.py
├── integration/             # marker `integration` is set by its conftest.py
│   └── test_parser_html.py
├── live/                    # marker `live` is set by its conftest.py
│   └── test_live_site.py
└── fixtures/html/           # saved pages used by the integration tests
```

## CI

At the moment CI (`.github/workflows/ci-cd.yaml`) runs lint (pylint, mypy) and then plain `pytest`, i.e. the unit tests
only. Running the integration and live tests in CI and a coverage threshold are planned in items 6.3 and 8.1-8.2 of
`ROADMAP.md`.

## Troubleshooting

- `'pytest' is not recognized` after `poetry run pytest`: the environment is out of date, run `poetry install`
  (or use `poetry run python -m pytest`).
- `Executable doesn't exist ... playwright install` in an integration or live test: run
  `poetry run playwright install chromium`.
- `pytest -m integration` runs fewer tests than expected: `-m` replaces the default filter, so it selects the
  integration tests only; use `-m "not live"` for unit + integration.
- A live test is skipped: the site is not reachable from this machine; see the reason with `pytest -m live -rs`.
