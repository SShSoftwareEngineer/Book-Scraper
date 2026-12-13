# 📚 Book Scraper — Distributed Web Scraping Pipeline

Professional-grade data extraction system demonstrating ETL principles, async processing, and distributed task queue architecture using Celery + Redis.

[![BookScraper CI/CD Pipeline](https://github.com/SShSoftwareEngineer/BookScraper/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/SShSoftwareEngineer/BookScraper/actions)

## 🏗️ Architecture

```
┌─────────────────────┐
│  Main Scraper       │
│  (URL extraction)   │
└──────────┬──────────┘
           │
           ▼
    ┌──────────────┐
    │  Redis Queue │  (Task broker)
    └──────┬───────┘
           │
    ┌──────▼────────────────────┐
    │  Celery Workers × N       │
    │  (async Playwright)       │
    │  (parse books in parallel)│
    └──────┬────────────────────┘
           │
           ▼
    ┌──────────────┐
    │  Redis Cache │  (intermediate storage)
    └──────┬───────┘
           │
           ▼
    ┌──────────────────────┐
    │  collect_and_save    │  (scraper at the end;
    │  (+ Celery Beat as   │   Beat as a safety net)
    │   a safety net)      │
    └──────┬───────────────┘
           │
           ▼
    ┌──────────────────┐
    │  PostgreSQL DB   │  (final storage)
    └──────────────────┘
```

## ✨ Key Features

- **Async Scraping** — Playwright + asyncio for parallel URL extraction
- **Distributed Tasks** — Celery workers process parsing jobs in parallel
- **Fault Tolerance** — Automatic retry logic, per-attempt task timeout
- **Real-time Monitoring** — Flower UI for task tracking and worker status
- **Production-Ready** — Docker multi-stage builds, health checks, logging
- **Windows Compatible** — ProactorEventLoopPolicy for async subprocess handling

## 🛠️ Technology Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| **Scraping** | Playwright 1.59+ | Browser automation |
| **Async** | asyncio, aiohttp | Non-blocking I/O |
| **Task Queue** | Celery 5.4+ | Distributed task processing |
| **Message Broker** | Redis 8.0+ | Task queue storage |
| **Database** | PostgreSQL 17 | Persistent data storage |
| **Monitoring** | Flower 2.0+ | Web UI for task tracking |
| **Containerization** | Docker, docker-compose | Reproducible environments |
| **Config** | Pydantic v2 | Type-safe settings |

## 🚀 Quick Start

### Local Mode (Poetry)

Only Redis runs in Docker; PostgreSQL, the Celery services and the scraper run on the host.

**Before the first run:** Docker Desktop (for Redis only), PostgreSQL on the host (`DB_*` in `.env`, port 5432 by
default), `poetry install`, `poetry run playwright install chromium`, a filled `.env` (`cp .env.example .env`).

**Run everything with the launcher** (from the project root):

```bash
poetry run book-scraper-local
# the same without the console script (the file is src/launcher/local_run.py):
poetry run python -m launcher.local_run
```

The launcher does these steps and stops what it started at the end, also on Ctrl+C or an error:

1. Checks that the Flower port (`FLOWER_PORT`, 5555) is free.
2. Checks Redis on `REDIS_HOST:REDIS_PORT`. If it answers, uses it as it is (the launcher does not stop it); if not,
   starts the `redis-local` container (`docker compose up -d --wait redis-local`).
3. Applies the database migrations (`alembic upgrade head`), which also proves that PostgreSQL is reachable.
4. Starts the Celery worker, Celery Beat and Flower (all three are required; logs of the worker and Beat are in
   `logs/local/`, Flower prints to the console).
5. Runs the scraper (`python -m book_scraper`; its log level and settings come from `.env`).
6. Waits until the books left in the cache are saved (up to `COLLECT_INTERVAL` + 15 s, no wait when the cache is
   empty).
7. Stops Flower, Beat and the worker, then the `redis-local` container if the launcher started it.

The exit code of the launcher is the exit code of the scraper (`0`, `1`, `2`, see "Exit Codes"); `1` is also
returned when a service could not be started (Flower port taken, no Docker, migrations failed), and `130` when the run
was interrupted with Ctrl+C.

**Run the parts yourself** (for debugging):

```bash
# Install dependencies
poetry install

# Copy environment file
cp .env.example .env

# Start Redis of the local mode in Docker (the only container of this mode; port 6379)
docker compose up -d --wait redis-local

# Terminal 1: Celery Worker
poetry run celery -A book_scraper.celery_app worker --loglevel=INFO --pool=threads

# Terminal 2: Celery Beat (optional safety net: saves the books left in the cache after a crashed scraper)
poetry run celery -A book_scraper.celery_app beat --loglevel=INFO

# Terminal 3: Flower UI (optional)
poetry run flower -A book_scraper.celery_app --port=5555

# Terminal 4: Run scraper
poetry run book-scraper
```

### Docker Mode (Docker Compose, full stack)

Everything runs in containers: Redis, PostgreSQL, the database migrations (the one-shot `migrate` service), the Celery
worker, Celery Beat, Flower and the scraper (the one-shot `scraper` service).

**Order of work in the stack** (set by `depends_on` in `docker-compose.yml`):

1. `redis` and `postgres` start and become healthy.
2. `migrate` applies the database migrations (`alembic upgrade head`) and exits. If it fails, nothing after it starts.
3. `celery_worker` and `celery_beat` start after `migrate`, `flower` after the worker.
4. `scraper` starts when the worker is **healthy** (it answers a Celery `ping`), scrapes once and exits. If the worker
   does not start, `docker compose up` fails at once instead of the scraper waiting for tasks nobody takes.

**The containers run the code of the image.** The project folder is not mounted, so after a change of the code (or of
the dependencies) the images must be rebuilt: the launcher always runs `docker compose up -d --build`, without the
launcher use the same command (plain `docker compose up -d` would start the old image). The images are the same as the
ones CI builds. Only `./logs/docker` is mounted into the containers (the logs); the rest of the container filesystem is
read-only. The images are built in an order that keeps the cache: dependencies -> Chromium -> code, so a change of the
code does not download Chromium again; see "Docker Image Layout" below for the sizes.

**Before the first run:** Docker Desktop and a filled `.env` (`cp .env.example .env`; compose needs `REGISTRY`,
`IMAGE_NAME` and the `DB_*`, `REDIS_*_DB`, `LOG_LEVEL_*` values). Poetry is needed only for the launcher command
(`poetry install`); the first start builds the images, which can take a few minutes.

**Run everything with the launcher** (from the project root):

```bash
poetry run book-scraper-docker
# the same without the console script (the file is src/launcher/docker_run.py):
poetry run python -m launcher.docker_run
```

The launcher does these steps and stops what it started at the end, also on Ctrl+C or an error:

1. Checks that Docker is available and that the host ports of the services that are not running yet are free
   (`DOCKER_REDIS_PORT` 6380, `DOCKER_DB_PORT` 5433, `DOCKER_FLOWER_PORT` 5556).
2. Creates the `logs/docker/` folder (as your user: on Linux Docker would create it as root, and the containers, which
   run as a non-root user, could not write the logs), removes the old finished `scraper` container (a new one shows
   fresh logs and its own exit code) and starts the whole stack with `docker compose up -d --build` (compose prints the
   progress; the first start builds the images, a start after a change of the code rebuilds only the code layers).
   The order of the services is described above. If `migrate` fails, the launcher prints a hint (`docker compose logs
   migrate`), stops what it started and exits with `1`; the same for an unhealthy worker (`docker compose logs
   celery_worker`).
3. Shows the logs of the `scraper` service until its container exits (the other services log to `logs/docker/`).
4. Takes the exit code of the `scraper` container.
5. Waits until the books left in the cache are saved (up to `COLLECT_INTERVAL` + 15 s, Redis is read on the host port
   `DOCKER_REDIS_PORT`; no wait when the cache is empty).
6. Stops the services that were not running before the launcher (`docker compose stop`: the containers and the volumes
   stay, so the next start is fast). To remove the containers, use Docker Desktop or `docker compose down`.

The exit code of the launcher is the exit code of the scraper (`0`, `1`, `2`, see "Exit Codes"); `1` is also
returned when the stack could not be started (no Docker, a port or a container name is taken, migrations failed), and
`130` when the run was interrupted with Ctrl+C.

**Run it without the launcher:**

```bash
# Create the logs folder yourself (as your user; on Linux Docker would create it as root and the containers could not
# write into it), then start all services (the scraper starts together with them and runs once)
mkdir -p logs/docker
docker compose up -d --build

# Check services, follow the scraper
docker compose ps
docker compose logs -f scraper

# Flower UI (the Docker mode uses its own host ports, see the table below)
open http://localhost:5556

# Stop everything (the data stays in the volumes)
docker compose stop

# Optional, once after updating from a version that mounted the project folder: remove the unused anonymous volumes
docker volume prune
```

**CI/CD:** there are no manual steps. The GitHub Actions pipeline (`.github/workflows/ci-cd.yaml`) runs the linters and
the tests, then builds and publishes the four images; it does not use the launchers.

### Run Modes and Ports

The local mode and the Docker mode are separated: each has its own Redis, PostgreSQL, Flower and log folder, so
a Docker worker never takes the tasks of a local run and the two modes can run at the same time.

| | Local mode | Docker mode |
|---|---|---|
| What runs in Docker | only Redis (`redis-local` service, profile `local`) | everything: Redis, PostgreSQL, migrations, worker, Beat, Flower, scraper |
| What runs on the host | PostgreSQL, worker, Beat, Flower, scraper | nothing |
| Redis (host port) | `6379` (`REDIS_PORT`) | `6380` (`DOCKER_REDIS_PORT`) |
| PostgreSQL (host port) | `5432` (`DB_PORT`, installed on the host) | `5433` (`DOCKER_DB_PORT`) |
| Flower (host port) | `5555` (`FLOWER_PORT`) | `5556` (`DOCKER_FLOWER_PORT`) |
| Logs | `logs/local/` | `logs/docker/` |

Inside the Docker network the containers always use the standard ports (`redis:6379`, `postgres:5432`, Flower
`5555`); the `DOCKER_*` variables change only the ports published on the host and are optional (the defaults are
shown). `redis-local` has no volume: its data (cache and task results live 3600 s) is needed only while a run lasts,
to reset it remove the container.

## 📊 How It Works

1. **URL Extraction Phase**
   - `book_scraper.cli` extracts book URLs from website
   - Uses async Playwright for fast parallel scraping
   
2. **Task Distribution Phase**
   - Each URL becomes a Celery task
   - Tasks pushed to Redis queue
   - Workers pick up jobs (concurrency=3 by default)

3. **Parsing Phase**
   - 3 Celery worker threads process tasks in parallel
   - Each thread runs async Playwright in isolated event loop
   - Results cached in Redis
   
4. **Database Write Phase**
   - At the end of its run the scraper calls `collect_and_save`, which batches the cached results, and waits for the
     writes to finish: this is the main way to save the books and the only one that reports the result
   - Celery Beat runs the same task every `COLLECT_INTERVAL` seconds (60 by default) as a **safety net**: it saves the
     books left in the cache, e.g. after a crashed scraper. A tick that has not started within the interval is
     dropped (`expires`), so ticks do not pile up behind the parsing tasks. It works where the worker and Beat run
     all the time (Docker); the launchers wait for the cache to drain before stopping the services
   - Writes to PostgreSQL with conflict handling (`ON CONFLICT (url) DO NOTHING`); the log shows how many books were
     really inserted and how many were already in the database
   - Cleanup from Redis cache
   - Details: see "Saving Results to the Database" below

## 🔍 Monitoring

### Flower Web UI
```
http://localhost:5555    # local mode
http://localhost:5556    # Docker mode
```
- Real-time task status
- Worker availability
- Task history and statistics
- Rate limiting controls

### PostgreSQL
```bash
# Connect to database
docker exec postgres-book-scraper psql -U postgres -d book_scraper

# Count saved books
SELECT COUNT(*) FROM books;
```

## 🐳 Docker Image Layout

```
builder       Poetry installs the dependencies and the project into /app/.venv
system-base   non-root user + the venv (COPY --chown, no code yet)
browser       system-base + Chromium headless shell + its system libraries (no code)
runtime-base  system-base + the code            -> migrate, Celery Beat, Flower     (496 MB)
runtime-heavy browser + the code                -> Celery Worker, Scraper          (1.37 GB)
```

- **Cache order: dependencies -> Chromium -> code.** The code is copied last (only `src`, `alembic.ini` and
  `migrations`, not the whole project folder), so a change of the code rebuilds just the code layers (a few seconds) and
  never downloads Chromium again. A change of `pyproject.toml` / `poetry.lock` rebuilds the dependencies and everything
  after them.
- **Owners are set with `COPY --chown`, not with `chown -R` after the copy.** `chown -R` writes every file again into a
  new layer: it duplicated the venv (+216 MB) and Chromium (+1 GB), which made the images 780 MB and 2.25 GB instead of
  496 MB and 1.37 GB. Keep this in mind when you change the Dockerfile.
- **Only the headless shell of Chromium is installed** (`playwright install --only-shell`): the scraper starts the
  browser with `headless=True`, which uses it; the full Chromium (about 390 MB) would stay unused.
- The Playwright Python package (about 134 MB, it bundles the Node driver) is also in the Beat and Flower images because
  all services share one venv; splitting it would need a second venv, which is not worth it for the size.
- `docker-compose.yml` runs the images as they are (no mount of the project folder), so they are the same as the ones CI
  builds from this Dockerfile. `docker images` shows the size of an image; the four tags share the layers (Beat, Flower
  and `migrate` are one image under different tags).

## 🔧 Key Design Decisions

### Windows Compatibility
- `--pool=threads` instead of prefork (Windows doesn't support fork())
- `ProactorEventLoopPolicy` for async subprocess handling
- Dockerfile tested on Windows 10/11 with WSL2

### Async + Threads + GIL
- Threads don't block each other on I/O (await releases GIL)
- 3 threads × async Playwright = real parallelism for network operations
- CPU parsing briefly holds GIL, but negligible overhead

### Saving Results to the Database
Parsing and database writing are separate: worker threads only parse and put every book into the Redis cache; a
separate task writes the cached books to PostgreSQL in batches.

```
scraper (cli.py)                worker threads                          Redis cache (DB 2)      PostgreSQL
─────────────────               ───────────────                         ──────────────────      ──────────
crawl listings
submit parse_book × N  ───────► parse_book (Playwright)  ─────────────► book:<task id>
                                                                        (kept for 1 hour)
wait for all parsing tasks
collect_and_save.delay() ─────► collect_and_save: scan book:*, split into BATCH_SIZE chunks
                                bulk_save_to_db (per chunk) ◄── read ── book:<task id>
                                INSERT ... ON CONFLICT (url) DO UPDATE (newest scrape wins) ───► books
                                delete the saved and skipped keys (only after the commit) ─► book:<task id>
wait for the writes, log the summary
```

| Mechanism | When it runs | What it does | Why it exists |
|-----------|--------------|--------------|---------------|
| `parse_book` task | For every book URL, on a worker thread | Parses the page and stores the book JSON in the cache under `book:<task id>` for 1 hour | Separates scraping from database writes, so books can be inserted in batches |
| **Final flush** (`cli.flush_cache_to_db`) | Once, when all parsing tasks have finished (also after the idle timeout `TASK_WAIT_TIMEOUT`) | Runs `collect_and_save`, waits for every batch write and logs the result | **The main way to save.** The only mechanism that knows when the writing is done and can report it |
| **Beat safety net** (`collect_and_save` every `COLLECT_INTERVAL`, 60 s by default) | Periodically, while the worker and Beat are running | Runs the same `collect_and_save` task | A safety net for books left in the cache, e.g. when the scraper crashed before its final flush. A normal run does not need it |

Details:
- **Books are written after the parsing, not during it.** The scraper submits all parsing tasks at once and the queue
  is FIFO, so the collecting and writing tasks (including Beat ticks) wait behind the parsing tasks. Writing in
  portions during the parsing is not planned (item 3.8 in `docs/archive/stage-3-celery-reliability.md`).
- **A cache key is deleted only after the database commit.** If the write fails, the books stay in the cache and are
  saved by the next final flush or Beat tick; after 1 hour the keys expire (the books can be scraped again).
- **Repeated writes are harmless (upsert by `url`).** The final flush and a Beat tick may take the same keys, and a
  later run may scrape a known book again. A new book is inserted; a known one is updated only if the incoming scrape
  is newer (`ON CONFLICT (url) DO UPDATE ... WHERE EXCLUDED.scraped_at > books.scraped_at`), so the last scrape wins
  whatever the order of the batches and writing the same entry twice changes nothing. Several cache entries with the
  same `url` in one batch are reduced to the newest one and the rows are sent sorted by `url` (parallel batches then
  cannot deadlock on shared rows). The log line `Saved N new and M updated books to database (K already up to date,
  D duplicates, S skipped)` counts the books that were inserted (`N`) and updated (`M`), the ones the database already
  had in the same or a newer state (`K`), the dropped duplicates in the batch (`D`) and the books that could not be
  saved (`S`, see the next item). A Beat tick that has not started within `COLLECT_INTERVAL` is dropped (`expires`), so ticks do not
  pile up in the queue.
- **A book that cannot be saved is skipped, not retried.** Two kinds of problems: a cache entry that is not a valid
  `Book` (broken JSON, an entry of an older format, wrong values) and a book the database rejects (`CHECK`/`NOT NULL`
  violation, or a value that does not fit the column type, e.g. a price of 10^8 or more). The first INSERT of the
  batch is unchanged; if the database rejects a book, the batch is rolled back and the books are written one by one,
  each in its own `SAVEPOINT`, so only the bad ones are lost. If the database rejects *every* book of a batch, the
  cause is probably the code or the schema, not the books: nothing is removed from the cache and the task fails. Every
  skipped entry is removed from the cache and reported: the worker log has a line per book, and the scraper logs a
  summary by reason (`invalid_json`, `invalid_book`, `database_constraint`, `database_data`) and a `WARNING` with the
  URL and the reason for each book. Such a run ends with exit code `2`. All the causes and what the application does in
  each case are in the section "Database Write Errors".
- **After a crashed scraper** the leftover books are saved by a Beat tick (Docker: worker and Beat run all the time)
  or, at the latest, by the final flush of the next run, which takes every `book:*` key.
- **Local launcher** (`book-scraper-local`) stops Beat together with the other services; if the cache still holds
  books after the scraper, it first waits up to `COLLECT_INTERVAL` + 15 s for Beat to save them (no wait when the
  cache is empty).
- **Docker**: the `scraper` service runs once and exits; the worker and Beat keep running, so a Beat tick runs every
  `COLLECT_INTERVAL` seconds and does nothing while the cache is empty.

### Fault Tolerance
- `task_acks_late=True` — requeue tasks if worker dies
- `TASK_TIMEOUT` (default 30 s) — time limit of one book parsing attempt. It is applied inside `tasks.parse_book`
  with `asyncio.wait_for`: a hung attempt (no answer from the site, a stuck page script) is cancelled, the thread is
  freed and the task is retried as a temporary error. It must be longer than the first attempt of a worker thread,
  which also starts Chromium (about 2-3 s).
- Celery's own `task_time_limit` / `--time-limit` and `worker_max_tasks_per_child` are **not used**: they do not work
  with the threads pool (Celery passes the limits to the pool, and the thread pool ignores them because a thread
  cannot be stopped from outside). That is why the limit lives in the task code. A synchronous blocking call in the
  task would not be interrupted by `wait_for`; the scraper code has none.
- `TASK_WAIT_TIMEOUT` (default 180 s) — how long the scraper waits when no task finishes. Keep it above the longest
  possible task time `(MAX_RETRIES + 1) × TASK_TIMEOUT + MAX_RETRIES × 5 s` (135 s with the defaults); the scraper
  warns at start if it is not.
- **Browser recovery.** Each worker thread keeps its own Chromium between tasks. Before every task
  `tasks.get_browser_context` checks `browser.is_connected()`; if the browser died (killed, out of memory, crashed),
  the thread closes the dead Playwright objects, logs `Browser of this thread was closed, starting a new one` (WARNING)
  and launches a new Chromium. The task that met the dead browser fails with `TargetClosedError`, which is a temporary
  error, so Celery retries it and the retry gets the new browser. Without this check every task of that thread would
  fail until the worker is restarted. A pooled Chromium does not grow in memory: 100 books through one browser
  changed its memory by about 3 MB (about 130 MB in total), so there is no periodic browser restart.

Who restores what (the "process manager" of the assignment is spread over three levels):

| What fails | Who restores it |
|---|---|
| One parsing attempt (page error, timeout) | Celery retry of the task (`parse_book`, `TASK_TIMEOUT`, `MAX_RETRIES`) |
| Chromium (or the Playwright driver) of a worker thread | The thread starts a new browser on its next task (`tasks.get_browser_context`) |
| The whole worker process | Docker (`restart` policy) and `task_acks_late` + `task_reject_on_worker_lost`: the task returns to the queue |

### Error Handling and Retries
A failed page load is either **permanent** (repeating cannot help) or **temporary** (it may pass on its own).
A permanent error fails the task at once, without retries, and the real reason reaches the scraper summary
(`HTTP 404: <url>`). A temporary error is retried up to `MAX_RETRIES` times (5 s pause between book retries, 1 s
between listing retries). Only errors known to be permanent stop the retries: everything else is retried, so a rare
failure does not lose a book.

| Situation | Class | Retried |
|-----------|-------|---------|
| HTTP 2xx | success | — |
| HTTP 4xx except 408 and 429 (404, 403, 410, ...) | permanent | no |
| Book page data in an unexpected format (unknown currency, rating outside `One`..`Five`, availability without a number, `Book` validation error) | permanent | no |
| No response | temporary | yes |
| HTTP 5xx, 408, 429 | temporary | yes |
| Any other HTTP status (1xx, 3xx without a redirect) | temporary | yes |
| Playwright timeout, network error (`net::ERR_*`), browser error | temporary | yes |
| Attempt longer than `TASK_TIMEOUT` (`Timed out after N s: <url>`) | temporary | yes |
| Redis write error or any other unexpected exception | temporary | yes |

A book that still fails after the last retry (or fails permanently) is not saved; it is reported with its URL and
the reason in the final summary of the scraper run.

**Where the decision logic lives**

| Decision | Place |
|----------|-------|
| HTTP status → permanent / temporary | `parsers.check_response_status` (the status table above; `TEMPORARY_CLIENT_ERRORS` = 408, 429) |
| Unexpected page data → permanent | `parsers.parse_book_page`: the `ValueError` from the normalization in `models.py` (price, rating, availability, `Book` validation) is re-raised as `PermanentScrapeError` |
| Exception types | `exceptions.py`: `PermanentScrapeError`, `TemporaryScrapeError`; they are only markers and contain no logic. `TemporaryScrapeError` is not checked anywhere: retrying is the default for everything that is not permanent |
| Book task: retry or fail | `tasks.parse_book` decorator: `autoretry_for=(Exception,)`, `dont_autoretry_for=(PermanentScrapeError,)`, `max_retries=MAX_RETRIES`, `default_retry_delay=config.TASK_RETRY_DELAY` (5 s); the attempt time limit is `asyncio.wait_for(..., TASK_TIMEOUT)` in the body of `parse_book` |
| Listing page: retry or stop | `parsers.load_listing_page`: `except PermanentScrapeError: raise` (no retries), any other error is retried `MAX_RETRIES` times with `RETRY_PAUSE` |
| Failed tasks in the run summary | `cli.wait_for_tasks` and `cli.log_wait_result`: one WARNING with the URL and the reason per failed book |

To change what counts as permanent, edit `check_response_status` (statuses) or `parse_book_page` (page data); to
change how many times and how often a book is retried, change `MAX_RETRIES` and `config.TASK_RETRY_DELAY`.

### Database Write Errors
A write can go wrong in two different ways, and the application treats them differently: a problem of **one book** (the
other books of the batch are still saved) and a problem of **the whole batch** (nothing is saved and nothing is
deleted from the cache). Neither is retried by Celery: a failed batch is saved later by the next final flush or Beat
tick, as long as its cache keys live (1 hour).

**A problem of one book: the book is skipped, the rest of the batch is saved**

| Cause | Where it is caught | Kind in the report | What the application does |
|-------|--------------------|--------------------|---------------------------|
| The cache entry is not JSON | `tasks.read_cached_books` (before the database) | `invalid_json` | The entry is skipped and deleted from the cache; its URL is unknown, so the report names the task id |
| The entry is JSON but not a valid `Book`: an older format (missing fields), a value outside the rules (e.g. rating 9) | `tasks.read_cached_books` | `invalid_book` | The entry is skipped and deleted; the report has the URL (if readable) and the fields at fault |
| The database rejects a book: `CHECK` or `NOT NULL` violation (`psycopg2.IntegrityError`) | `tasks.write_batch` | `database_constraint` | The batch INSERT fails and is rolled back; the batch is rewritten book by book, each in its own `SAVEPOINT`; only the rejected book is skipped (the constraint name is in the reason) |
| A value does not fit the column type, e.g. a price of 10^8 or more for `NUMERIC(10,2)` (`psycopg2.DataError`) | `tasks.write_batch` | `database_data` | The same: row-by-row rewrite, only that book is skipped |

Every skipped book is deleted from the cache (it would fail again and again), logged by the worker (`ERROR` for a
database rejection, `WARNING` for a bad cache entry) and returned in the `skipped` list of `bulk_save_to_db`. The
scraper logs a summary by kind and one `WARNING` with the URL and the reason per book, and the run ends with exit
code `2`.

**A problem of the whole batch: the task fails, the books stay in the cache**

| Cause | Typical error | What the application does |
|-------|---------------|---------------------------|
| PostgreSQL is not reachable (stopped, wrong host or port, network) | `OperationalError` (the connection attempt is limited to 10 s) | The batch is not written, the task fails (`FAILURE` in Flower), the books stay in the cache |
| The schema does not match the code: no `books` table (migrations were not applied), a missing column | `ProgrammingError` (`UndefinedTable`, `UndefinedColumn`) | The same. Fix: `poetry run alembic upgrade head` |
| The database rejects **every** book of the batch | `IntegrityError` / `DataError` for each book | Probably the code and the schema disagree (not the books), so nothing is deleted and the task fails with the first error. A batch of one book that is really bad also ends here and fails until its key expires |
| Deadlock between parallel batches | `DeadlockDetected` | Should not happen: the rows are sent sorted by `url`, so batches take the row locks in the same order. If it does, the batch fails like the others and is saved by the next flush |
| Any other database error | any `psycopg2.DatabaseError` | The same: rolled back, logged (`Database write error, N books not saved`), re-raised |

The scraper sees the failed write task and ends with exit code `1`. The books are saved by the next run's final flush
or by a Beat tick once the cause is fixed; after 1 hour the keys expire and the books have to be scraped again.

### Exit Codes
The scraper (`book-scraper`, `python -m book_scraper`) ends with a code that tells how the run went; the last log line
says the same in words (`Run result: OK / PARTIAL / FAILED` with the reasons).

| Code | Meaning | When |
|------|---------|------|
| `0` | OK | Every book was parsed and saved |
| `1` | Failed | No book URL could be collected; or the database write failed or did not finish (the books stay in the cache); or no book was parsed |
| `2` | Partial | The parsed books are saved, but some books were not parsed (404, timeout after the retries, not finished in time), some books were skipped while saving (a bad cache entry or a book the database rejected) or some listings / categories were read incompletely |

A fatal problem (`1`) wins over a partial one (`2`). The decision logic is `cli.evaluate_run`. When the scraper runs
in Docker, the completion banner is printed only for code `0`; otherwise a line about the problems is printed instead.
The launchers (`book-scraper-local`, `book-scraper-docker`) exit with the code of the scraper; a launcher returns `1`
when a service could not be started (a port taken, Docker or Redis not available, migrations failed) and `130` when it
was interrupted with Ctrl+C (the convention 128 + SIGINT: "stopped by the user", not a failure). The constants are in
`book_scraper/exit_codes.py`. A database write error makes `bulk_save_to_db` fail (the task is shown as `FAILURE` in Flower with the
reason) instead of returning a result, so the scraper can see it (see "Database Write Errors").

## 📝 Project Structure

```
book-scraper/
├── src/book_scraper/
│   ├── cli.py               # Scraper entry point (book-scraper)
│   ├── exit_codes.py        # Exit codes of the scraper and of the launchers
│   ├── celery_app.py        # Celery configuration
│   ├── tasks.py             # Celery task definitions
│   ├── parsers.py           # Book parsing logic (async), HTTP status classification
│   ├── exceptions.py        # Permanent / temporary scraping errors
│   └── config.py            # Pydantic settings
├── src/launcher/            # Launchers of the run modes
│   ├── local_run.py         # Local mode (book-scraper-local)
│   ├── docker_run.py        # Docker mode (book-scraper-docker)
│   ├── runner.py            # What both launchers share: stop of what was started, console, result banner
│   ├── redis_tools.py       # Redis check, waiting until the cache is empty
│   ├── compose.py           # `docker compose` calls with hints for errors
│   └── ports.py             # Check of the host ports
├── tests/                   # Tests: unit / integration / live (see docs/testing.md)
├── docs/                    # testing.md - how to run the tests and what they need
├── pyproject.toml           # Poetry dependencies
├── Dockerfile               # Multi-stage build (the image contains the code, no project folder mount)
├── docker-compose.yml       # Docker mode stack (services, order of start, healthchecks)
├── .env.example             # Environment template
└── logs/                    # Application logs (logs/local/ - local mode, logs/docker/ - Docker mode)
```

## 🧪 Testing

```bash
poetry run pytest                 # unit tests (default), no Redis / PostgreSQL / browser / network needed
poetry run pytest -m integration  # real Chromium (playwright install chromium) + Redis/PostgreSQL in Docker containers
poetry run pytest -m live         # canary on the real site (needs Chromium and internet access)
```

What every suite checks, what it needs, coverage and troubleshooting: [docs/testing.md](docs/testing.md).

## 📄 License

MIT License — See LICENSE file

---

**Built for portfolio demonstration of distributed systems, ETL pipelines, and async Python.**
