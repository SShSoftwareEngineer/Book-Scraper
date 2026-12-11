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
    │  Celery Beat         │  (periodic tasks)
    │  (collect_and_save)  │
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

# Terminal 2: Celery Beat (optional)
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
   - Periodic `collect_and_save` task batches cached results
   - Writes to PostgreSQL with conflict handling
   - Cleanup from Redis cache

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
