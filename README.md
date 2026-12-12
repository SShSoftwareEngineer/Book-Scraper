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

### Local Development (Poetry)

```bash
# Install dependencies
poetry install

# Copy environment file
cp .env.example .env

# Start Redis in Docker
docker run -d -p 6379:6379 --name redis-book-scraper redis:8-alpine

# Terminal 1: Celery Worker
poetry run celery -A book_scraper.celery_app worker --loglevel=INFO --pool=threads

# Terminal 2: Celery Beat (optional safety net: saves the books left in the cache after a crashed scraper)
poetry run celery -A book_scraper.celery_app beat --loglevel=INFO

# Terminal 3: Flower UI (optional)
poetry run flower -A book_scraper.celery_app --port=5555

# Terminal 4: Run scraper
poetry run book-scraper
```

### Docker Compose (Full Stack)

```bash
# Start all services
docker compose up -d

# Check services
docker compose ps

# View Flower UI
open http://localhost:5555

# Stop everything
docker compose down
```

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
     all the time (Docker); the local launcher waits for the cache to drain before stopping the services
   - Writes to PostgreSQL with conflict handling (`ON CONFLICT (url) DO NOTHING`); the log shows how many books were
     really inserted and how many were already in the database
   - Cleanup from Redis cache
   - Details: see "Saving Results to the Database" below

## 🔍 Monitoring

### Flower Web UI
```
http://localhost:5555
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

## 🐳 Docker Multi-Stage Optimization

```dockerfile
Stage 1: Builder
         Creates .venv (150MB)
Stage 2: Base Runtime
         Adds app code (250MB)
Stage 3: Heavy
         Adds Playwright (2GB)
```

- **Celery Beat/Flower** use Stage 2 (250MB each)
- **Celery Worker/Scraper** use Stage 3 (2GB, includes Chromium)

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
                                INSERT ... ON CONFLICT (url) DO NOTHING ──────────────────────► books
                                delete the saved keys (only after the commit) ─► book:<task id>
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
  D duplicates, E errors)` counts the books that were inserted (`N`) and updated (`M`), the ones the database already
  had in the same or a newer state (`K`), the dropped duplicates in the batch (`D`) and the skipped invalid cache
  entries (`E`). A Beat tick that has not started within `COLLECT_INTERVAL` is dropped (`expires`), so ticks do not
  pile up in the queue.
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

### Exit Codes
The scraper (`book-scraper`, `python -m book_scraper`) ends with a code that tells how the run went; the last log line
says the same in words (`Run result: OK / PARTIAL / FAILED` with the reasons).

| Code | Meaning | When |
|------|---------|------|
| `0` | OK | Every book was parsed and saved |
| `1` | Failed | No book URL could be collected; or the database write failed or did not finish (the books stay in the cache); or no book was parsed |
| `2` | Partial | The parsed books are saved, but some books were not parsed (404, timeout after the retries, not finished in time) or some listings / categories were read incompletely |

A fatal problem (`1`) wins over a partial one (`2`). The decision logic is `cli.evaluate_run`. When the scraper runs
in Docker, the completion banner is printed only for code `0`; otherwise a line about the problems is printed instead.
The local launcher shows the code in its final banner; passing it on as the launcher's own exit code is planned
(ROADMAP 5.1). A database write error makes `bulk_save_to_db` fail (the task is shown as `FAILURE` in Flower with the
reason) instead of returning 0, so the scraper can see it.

## 📝 Project Structure

```
book-scraper/
├── src/book_scraper/
│   ├── cli.py               # Scraper entry point (book-scraper)
│   ├── launcher.py          # Local launcher (book-scraper-local)
│   ├── celery_app.py        # Celery configuration
│   ├── tasks.py             # Celery task definitions
│   ├── parsers.py           # Book parsing logic (async), HTTP status classification
│   ├── exceptions.py        # Permanent / temporary scraping errors
│   └── config.py            # Pydantic settings
├── tests/                   # Tests
├── pyproject.toml           # Poetry dependencies
├── Dockerfile               # Multi-stage build
├── docker-compose.yml       # Local deployment
├── .env.example             # Environment template
└── logs/                    # Application logs
```

## 📄 License

MIT License — See LICENSE file

---

**Built for portfolio demonstration of distributed systems, ETL pipelines, and async Python.**
