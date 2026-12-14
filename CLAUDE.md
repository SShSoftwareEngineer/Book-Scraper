# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Scraper for https://books.toscrape.com built on Playwright + Celery + Redis + PostgreSQL. It started as a test task and grew Celery, Docker and CI/CD layers; the same code is run in three ways: locally (`book-scraper-local`), in Docker Compose (`book-scraper-docker`), and in GitHub Actions. Keep all three working. Python 3.14, dependencies managed by Poetry. The scraper package lives in `src/book_scraper/` (src layout, absolute imports such as `from book_scraper.tasks import ...`); the launchers of the run modes live in the separate package `src/launcher/` (`local_run.py`, `docker_run.py`, `runner.py` (shared: `ServiceStack` context manager, `run_mode`), `redis_tools.py`, `compose.py`, `ports.py`), which depends on `book_scraper` and not the other way round. `pyproject.toml` sets `pythonpath = ["src"]` for pytest, lists both packages in `[tool.poetry] packages` and declares the console scripts `book-scraper` (`book_scraper.cli:main`) `book-scraper-local` (`launcher.local_run:main`) and `book-scraper-docker` (`launcher.docker_run:main`); after changing them run `poetry install` again. `python -m book_scraper` also runs the scraper, `python -m launcher.local_run` / `python -m launcher.docker_run` the launchers.

## Commands

```powershell
poetry install                         # incl. dev group (pylint, mypy, pytest); flower is a main dependency
poetry run alembic upgrade head       # create/upgrade the DB schema (DB_* from .env); launcher and compose do it themselves
poetry run pytest                      # unit tests (tests/unit); integration and live tests are excluded by `addopts`
poetry run pytest -m integration       # integration tests (tests/integration): Chromium on saved HTML + Redis/PostgreSQL in Docker (testcontainers)
poetry run pytest -m "not live" --cov   # unit + integration with the coverage report and the threshold (fail_under in pyproject.toml)
poetry run pytest -m live              # canary on the real site books.toscrape.com (tests/live), skipped when it is unreachable
poetry run pytest tests/unit/book_scraper/test_bulk_save_to_db.py::test_bulk_save_to_db_skips_invalid_json   # single test
poetry run pylint .                    # CI runs this on the whole repo
poetry run mypy .                      # CI runs this too (python_version 3.14)

cp .env.example .env                   # then fill in values (all keys are empty by default)
poetry run book-scraper-docker           # Docker: `docker compose up -d --build`, follows the `scraper` logs, exit code of its container, waits for the cache to drain, `docker compose stop` of what it started
poetry run book-scraper-local            # local: Redis (redis-local container if none answers), migrations, worker+beat+flower, scraper, then stops what it started
docker compose up -d --build           # full stack; `scraper` service runs `book-scraper` once
poetry run book-scraper [--loglevel DEBUG] [--logfile logs/scraper.log]   # scraper only (worker must be running)
poetry run celery -A book_scraper.celery_app worker --pool=threads --concurrency=3 --loglevel=INFO
```

Redis must be reachable (local mode: `docker compose up -d --wait redis-local`, host port `REDIS_PORT`, default 6379); PostgreSQL is needed for the DB write phase (local mode: installed on the host, `DB_PORT`).

The local and the Docker mode are separated (item 5.1 of `docs/archive/stage-5-run-modes.md`): the local mode runs only Redis in Docker (compose service `redis-local`, profile `local`, no volume), the Docker mode has its own `redis`, `postgres` and Flower. Host ports of the Docker mode come from `DOCKER_REDIS_PORT` (6380), `DOCKER_DB_PORT` (5433) and `DOCKER_FLOWER_PORT` (5556) (`config.DockerSettings`), so the two modes never share a broker and can run at the same time; Docker services write logs to `logs/docker/`, the local launcher to `logs/local/`. The Docker launcher (`launcher.docker_run`) starts the whole compose stack, does not use `--wait` (the one-shot `migrate` and `scraper` exit by design; compose itself waits for the healthy dependencies and returns an error if `migrate` fails), follows `docker compose logs scraper`, reads the exit code of the `scraper` container and stops (`stop`, never `down`) the services that were not running before it; it creates `logs/docker/` and removes the old `scraper` container first so a new one shows fresh logs and its own exit code.

## Architecture

Pipeline, spread across several files:

1. `cli.py` (entry point, `book-scraper`) calls `parsers.book_urls_parser()`, which drives Playwright through the listing pagination (`goto` by the "next" `href`; `MAX_PAGE_PER_CATEGORY` limits pages per listing) and returns a `models.ListingResult` per listing. `CRAWL_MODE` selects one listing from `BASE_URL` (`listing`, default) or every sidebar category (`categories`, optionally filtered by `CATEGORIES`, falls back to one listing if the site has no categories). A page that still fails after `MAX_RETRIES` retries stops only its own listing (partial URLs and the reason are kept); `cli.py` removes duplicate URLs and logs a summary with a detailed WARNING per problem.
2. Each URL becomes a `tasks.parse_book` Celery task. A worker thread scrapes the page with `parsers.parse_book_page` (raw fields extracted by one `page.evaluate`, normalized into the pydantic `models.Book`: price `Decimal` + currency code, rating 1..5, the whole "Product Information" table as typed fields via `models.parse_product_info`, unknown table rows in `extra_info`, `scraped_at` set at creation) and stores its JSON in the Redis **cache DB** under `book:<celery task id>` (TTL 3600 s). The cache key is the task id, not the URL.
3. `tasks.collect_and_save` (Celery name `book_scraper.tasks.collect_and_save`) scans `book:*`, splits the ids into `BATCH_SIZE` chunks and queues `tasks.bulk_save_to_db` per chunk, which validates every cache entry as a `Book` (an invalid or old-format entry is skipped with a warning) and upserts them into `books` (`INSERT ... ON CONFLICT (url) DO UPDATE ... WHERE EXCLUDED.scraped_at > books.scraped_at RETURNING id, url`: the newest scrape of a url wins; duplicates of a url inside a batch are reduced to the newest one and the rows are sorted by `url` against deadlocks; the log shows new / updated / already up to date books, told apart by a `SELECT url` before the write) and deletes the cache keys. A book that cannot be saved is skipped, not retried: a bad cache entry (`invalid_json`, `invalid_book`) or a book the database rejects with `IntegrityError`/`DataError` (`database_constraint`, `database_data`): then the batch is rolled back and rewritten one by one, each book in its own `SAVEPOINT`; if every book of the batch is rejected the task fails and the cache is kept (the cause is probably a code/schema mismatch). `bulk_save_to_db` returns `{'books': N, 'skipped': [SkippedBook, ...]}`, `cli.flush_cache_to_db` gathers the skipped books (`SaveResult`), logs a summary and a WARNING per book, and `evaluate_run` turns them into `EXIT_PARTIAL`. `cli.py` calls it explicitly at the end and waits for the writes: this is the main way to save and the only one that reports the result. Celery Beat runs it every `COLLECT_INTERVAL` seconds (default 60) only as a safety net for books left in the cache (e.g. after a crashed scraper); the beat schedule sets `expires` = the interval so stale ticks are dropped instead of piling up behind the parse tasks in the FIFO queue. `launcher.redis_tools.wait_for_cache_drain` gives Beat a chance to save leftovers before the local services are stopped. Both can process the same keys (at-least-once, harmless: the `scraped_at` guard makes a repeated write a no-op).
4. `celery_app.py` (`book_scraper.celery_app`) configures Celery and also exposes the shared `cache` Redis client. Redis uses three logical DBs: broker (0), result backend (1), cache (2).

Things that are easy to get wrong:

- **Threads pool + asyncio.** Workers use `--pool=threads`. Each thread keeps its own Playwright browser/context in `tasks._thread_local` and its own event loop (`get_event_loop()`); `parse_book` drives the async scraper with `loop.run_until_complete`. Don't share Playwright objects between threads.
- **Error classification and retries.** `parsers.check_response_status` maps a page response to `exceptions.PermanentScrapeError` (4xx except 408/429, unexpected page data: not retried) or `TemporaryScrapeError` (no response, 5xx, 408, 429); Playwright timeouts/network errors and anything unknown count as temporary. `tasks.parse_book` retries everything except `PermanentScrapeError` (`autoretry_for` / `dont_autoretry_for`); `parsers.load_listing_page` follows the same rule. Parsers raise instead of returning `None`, so the real reason reaches the task result. The exception classes are markers only; the decision logic is in those places and is described in the README section "Error Handling and Retries": keep it in sync when the rules change.
- **Waiting for tasks.** `cli.wait_for_tasks` polls task states (`PENDING`/`STARTED`/`RETRY` = not finished) and gives up only after `TASK_WAIT_TIMEOUT` seconds without any task finishing; `TASK_POLL_INTERVAL` is the poll step. It is used for the parse tasks, the `collect_and_save` task and the DB write batches. `TASK_WAIT_TIMEOUT` must stay above `ScraperSettings.task_worst_case` (the longest possible time of one parse task); `cli.check_wait_settings` warns at start if it does not.
- **Exit codes.** The constants live in `book_scraper/exit_codes.py`. `cli.main` returns `EXIT_OK` (0), `EXIT_FAILED` (1: no URLs, nothing parsed, database write failed) or `EXIT_PARTIAL` (2: some books were not parsed or skipped while saving, or some listings skipped), decided by `cli.evaluate_run` and logged by `log_run_result`; `cli.py` and `__main__.py` call `sys.exit(main())`. `bulk_save_to_db` re-raises `DatabaseError` (the task fails, the books stay in the cache) so the scraper sees a failed write. Both launchers exit with that code; they return `EXIT_FAILED` when a service does not start (a port taken, no Redis/Docker, migrations failed) and `EXIT_INTERRUPTED` (130, 128 + SIGINT) on Ctrl+C. Keep the README section "Exit Codes" in sync when the rules change.
- **Task time limit.** Celery time limits (`task_time_limit`, `--time-limit`) and `worker_max_tasks_per_child` do NOT work with `--pool=threads` (the thread pool ignores them), so do not add them back. One `parse_book` attempt is limited inside the task by `asyncio.wait_for(..., TASK_TIMEOUT)`; a timeout is a temporary error and is retried. The pause between retries is `config.TASK_RETRY_DELAY`.
- **Browser recovery.** `tasks.get_browser_context` returns the cached context only if `browser.is_connected()`; otherwise it logs a WARNING, calls `reset_thread_browser()` (removes the objects from `_thread_local` before any `await`, then `close_browser()` closes browser and driver with errors suppressed) and launches a new Chromium. Without this a dead Chromium makes every task of the thread fail with `TargetClosedError` until the worker restarts. There is no periodic browser restart (memory is flat: about 130 MB per browser over 100 books).
- **Logging.** Worker code (`tasks.py`, `parsers.py`) uses `logger`, not `print`; the Docker completion banner in `cli.py` and the output of the launchers are intentionally `print` (user-facing, English, no emoji).
- **Windows event loop policy** (`WindowsProactorEventLoopPolicy`) and the Celery env var `FORKED_BY_MULTIPROCESSING` are set once in `book_scraper/__init__.py` through `book_scraper/_compat.py`, so any import of the package applies them before async code or Playwright. Do not remove the policy: the Celery CLI imports tornado (via flower), which switches Windows to the Selector loop, and Playwright then fails with `NotImplementedError` in worker threads.
- **Configuration** lives only in `config.py` (pydantic-settings, reads `.env`/env vars). Settings classes use env prefixes `DB_`, `REDIS_`, `LOG_LEVEL_`; `ScraperSettings` has no prefix (`BASE_URL`, `CRAWL_MODE`, `CATEGORIES` (comma-separated string split into a list), `BATCH_SIZE`, `COLLECT_INTERVAL`, `MAX_RETRIES`, `WORKER_COUNT`, `TASK_TIMEOUT`, `TASK_WAIT_TIMEOUT`, ...) and `MAX_PAGE_PER_CATEGORY` maps to `max_pages` (`None` = unlimited, empty or `0`). CSS selectors are in the `Selectors` dataclass.
- **DB schema and connections.** The `books` table is created by Alembic (`alembic.ini`, `migrations/`; revision `0001`), not by the code: `poetry run alembic upgrade head` is run by `launcher.local_run.run_migrations()` (local mode) and by the one-shot `migrate` service of `docker-compose.yml` (the worker, beat and scraper wait for it); CI will check migrations in ROADMAP 8.2; a bare `book-scraper` needs the manual command. `migrations/env.py` builds the URL from `db_settings`; `alembic.ini` must stay ASCII-only (English comments; Alembic reads it in the system locale encoding, so UTF-8 breaks `alembic` on a Russian Windows), its Russian copy lives in the docstring of `migrations/env.py`, and `tests/test_alembic_config.py` enforces it; migrations are written by hand (no SQLAlchemy models, no autogenerate); the docstring of a revision has the English message as its first paragraph (it goes to `alembic history` and the `upgrade` log) and the Russian translation in the second one (`docs/docstring-style.md`). Columns are typed (`NUMERIC(10,2)` prices, `SMALLINT` rating, `TIMESTAMPTZ scraped_at`, `JSONB extra_info` for unknown "Product Information" rows) with `NOT NULL`/`CHECK` that repeat the pydantic `Book` rules; a violation by one book does not lose the batch (it is rewritten one by one, see Architecture step 3). `db.db_connection()` opens a connection per unit of work (commit on success, rollback on error, always close): never share a connection or cursor between threads.
- **Docker.** `Dockerfile` stages (item 5.4 of `docs/archive/stage-5-run-modes.md`): `builder` (venv) → `system-base` (user, venv with `COPY --chown`, no code) → `browser` (+ Chromium, no code) and the two targets that CI and compose use: `runtime-base` (system-base + code; beat, flower, migrate) and `runtime-heavy` (browser + code; worker, scraper). The image is self-contained: only `src`, `alembic.ini` and `migrations` are copied (not `COPY . .`) and `docker-compose.yml` does NOT mount the project folder, so a change of the code needs a rebuild (`docker compose up -d --build`; the Docker launcher always builds). Only `./logs/docker:/app/logs` is mounted (the launcher creates the folder first: on Linux Docker would create it as root); the rest of the filesystem is `read_only`. Keep the cache order dependencies → Chromium → code, and never set owners with `chown -R` after a copy (it duplicates the layer: it made the images 780 MB / 2.25 GB); use `COPY --chown`. Order of the stack: `redis`, `postgres` healthy → `migrate` (one-shot) → `celery_worker` (has a Celery `ping` healthcheck), `celery_beat` → `flower`; `scraper` (one-shot, `common-security`) waits for the worker to be healthy, so `up` fails at once if the worker does not start. Values are passed via `.env`; compose requires `REGISTRY`, `IMAGE_NAME` and the `REDIS_*_DB`, `DB_*`, `LOG_LEVEL_*` variables to be defined.
- **CI** (`.github/workflows/ci-cd.yaml`): lint (pylint, mypy, `poetry check --lock`) → pytest → build/push four GHCR images (only on main/master or release). Images are built with `poetry install --without dev`; `redis` comes from `poetry.lock` (no forced reinstall).

## Tests

How to run each suite and what it needs: `docs/testing.md` (keep it in sync when the test layout, markers or requirements change).

`tests/unit/` mirrors `src/`: `tests/unit/book_scraper/` and `tests/unit/launcher/` (file names are unique, there are no `__init__.py`), `tests/unit/test_alembic_config.py` checks that `alembic.ini` is ASCII-only, `tests/unit/test_docstring_style.py` that every module, class and function of `src/` has a bilingual docstring and type hints (mypy `disallow_untyped_defs` is on for `book_scraper` and `launcher`, pylint loads `pylint.extensions.docparams` in the consistency-only mode). `tests/unit/conftest.py` holds the shared stand-ins as fixtures (factories `make_book`, `make_book_model`, `new_cache`, `new_connection`, and `now`). `test_collect_and_save.py` and `test_bulk_save_to_db.py` cover `tasks.collect_and_save` and `tasks.bulk_save_to_db`, `test_db.py` covers `db.db_connection`, `test_models.py` the normalization functions (`parse_price`, `parse_rating`, `parse_product_info`, `parsers.build_book`), `test_config.py` the settings classes, `test_parsers.py` the parser logic on a fake Playwright page (status classification, retries, pagination, categories, crawl mode), `test_parse_book.py` the retry rules of the `parse_book` task (eager mode, no broker), `test_browser_context.py` `get_browser_context` and its helpers on Playwright stand-ins, `test_cli.py` `wait_for_tasks` (fake clock), `evaluate_run`, `check_wait_settings`, `main` and the skipped-books summary; `launcher/test_launcher.py` covers `launcher.local_run` (start and stop of the services, exit codes, Ctrl+C, `run_migrations`), `launcher/test_docker_run.py` covers `launcher.docker_run` (ports, what is stopped, exit code of the container, Ctrl+C) and `launcher/test_launcher_tools.py` the helpers (`ports`, `compose`, `redis_tools`); all use monkeypatched fake cache/DB objects (no real Redis or Postgres). `tests/integration/` is for tests that need something outside the Python process; `tests/integration/conftest.py` marks every test there as `integration` and holds the container fixtures. `test_parser_html.py` runs the real JavaScript and selectors in Chromium on the saved pages of `tests/fixtures/html/` (`book_real.html` and `listing_real.html` are unchanged snapshots of the site, `book_minimal.html` is a template for the border cases, built by `render_book`); the pages are served by `page.route`, so no network is needed, but Chromium must be installed (`playwright install chromium`). The other files need Docker: Redis (`redis:8-alpine`) and PostgreSQL (`postgres:17-alpine`, the versions of `docker-compose.yml`) are started by testcontainers once per session and only when a test asks for them (fixtures `postgres_server`, `redis_server`); the schema is created by a real `alembic upgrade head` in a subprocess, `database` points the application (`db_settings`) at it with an empty `books` table, `redis_cache` replaces `tasks.cache`, `eager_celery` runs the tasks in the test process (no broker). If Docker is unavailable the test fails with a clear message, it is not skipped. `test_database.py` (`db_connection`), `test_migrations.py` (upgrade, CHECK rules, downgrade, upgrade again, on a fresh database), `test_bulk_save_postgres.py` (the real upsert and the rejections of the database), `test_cache_redis.py` (`collect_and_save` on a real SCAN) and `test_pipeline.py` (`parse_book` -> cache -> `collect_and_save` -> database) cover the code that the unit tests can only check on stand-ins. `tests/live/` (marked `live` by its `conftest.py`) holds the canary test on the real site: a failure means that the site changed its markup. `tests/conftest.py` holds the sample books (`make_book`, `make_book_model`, `now`) and the fixture `run_in_browser`. Markers `integration` and `live` are registered in `pyproject.toml` (`--strict-markers`) and excluded by default (`addopts = -m 'not integration and not live'`); `pytest -m integration` / `pytest -m live` runs them (the last `-m` wins). Coverage: `pytest-cov` is a dev dependency, `[tool.coverage.*]` in `pyproject.toml` (branches on, `__main__.py` omitted) with `fail_under = 95` (measured 95.28%), enforced only with `--cov`; keep `docs/testing.md` in sync.

## Local-only files

`Notes/`, `logs/`, `.env`, `celerybeat-schedule*` are git-ignored. `Notes/non_celery_code.py` is the pre-Celery version of the scraper, kept for reference.

## Working rules
- One session = one item or stage of `ROADMAP.md`. Read `ROADMAP.md`, do only your own item, mark it `[x]` and write the
  decisions and result under it. Do items in number order (numbers = execution order; the stage order already accounts
  for dependencies); deviate only when the user asks.
- Items: first discuss the solution with the user (option, place in the interface, format), then implement.
- Do not change business logic, the DB schema or migrations without an explicit request.
- Explain every change in 1-2 sentences: what and why.
- Do not commit or push: the user commits in PyCharm. At the end of a step give a ready commit message.

## Discussion process
- Discuss a stage item by item, in number order, never all items at once. Take one item, discuss it, record the
  decision in `ROADMAP.md`, and only then move to the next. Do not present proposals for later items of the stage
  before the current one is settled.
- When items are interdependent, carry the discussion or its results over explicitly: name the other item by number,
  record the carried-over decision in both items (or in the one it belongs to, with a reference by number from the
  other), and say so to the user. Do not silently pre-decide a later item while discussing the current one.
- User suggestions arrive one at a time: append them to the `ROADMAP.md` item as (1), (2), (3)... Change code only after
  the whole set is agreed.
- Do not just apply the user's edits: propose alternative ideas with pros and cons for discussion and state your own
  recommendation explicitly.
- Record an accepted decision in the item text marked "решение пользователя".
- Put related work into its own item, do not smear it across the current one.
- Write a new idea down as an item (and stage) in the plan first; do not implement it right away.
- Stage order is determined by dependencies.

## Plan and document maintenance
- All `*.md` files may be updated without asking.
- `ROADMAP.md` is the working plan only; completed work moves to `docs/archive/` (archives may use their own numbering).
- The plan structure may vary: the project has had steps, stages and blocks with letter and number numbering and a
  varying number of levels and items. Do not assume a fixed scheme; follow the current `ROADMAP.md`.
- A blank line before every `[ ]` item (in `ROADMAP.md` and archives).
- After renumbering, verify with a script: no gaps or duplicates, every `<n>` reference points to an existing item;
  replace relative references ("next", "above") with explicit numbers.
- Renaming or moving items must be synchronized everywhere: `ROADMAP.md`, `CLAUDE.md`, `README.md` (Roadmap section),
  archives, code comments.

## Git, language and format
- Each stage is done in its own chat and its own branch named `<type>/stage-<N>-<slug>` (e.g.
  `refactor/stage-1-package-layout`), created from a fresh `main`; the full list is in item 0.1 of `docs/archive/stage-0-preparation.md`.
- The user works with git: a branch per stage, a PR, after merging `git switch main`, `git pull`,
  `git branch -d`, `git fetch --prune`. Provide the needed information and a commit message, including for
  documentation-only changes. "Let's commit" = commit message text only.
- Communicate with the user and write plan contents in Russian; commit messages in English. `CLAUDE.md` is in English,
  `ROADMAP.md` in Russian.
- Commit format: `type: short summary` in English, imperative mood (`feat`, `fix`, `refactor`, `chore`, `docs`,
  `build`, `test`), as in the project history.
- One-off scripts and temporary files go to the scratchpad, not into the project.
- The repository is public: never add `.env*`, `*.db`, `*.session` or other confidential data to git.

## Key facts
- Code comments and docstrings are bilingual (EN / RU), in `src/` and in `tests/`: keep this style, PEP 8, line length
  120. Full rules and a sample: `docs/docstring-style.md` (decided in item 7.1 of `docs/archive/stage-7-docstrings.md`). In short: Google style, the opening
  `"""` is always on its own line, the EN text comes first with the RU text directly under it (no blank line), then one
  blank line and the Google sections (`Args:`, `Returns:`, `Yields:`, `Raises:`; none between sections, English only,
  written when there is something to say). A module docstring is only the EN + RU pair. A `#` comment is `# EN / RU`
  when it fits in one line, otherwise two lines: `# EN`, then `# RU`.
- Planned next: SQLAlchemy is only a prospective decision (see "Перспективные решения" in `ROADMAP.md`); the DB layer is
  currently raw `psycopg2`.
