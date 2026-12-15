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

The launcher starts Redis (in Docker), applies the migrations, starts the Celery worker, Beat and Flower, runs the scraper
and stops what it started. Step by step, the exit codes and the run by parts: [docs/run-modes.md](docs/run-modes.md).

### Docker Mode (Docker Compose, full stack)

Everything runs in containers: Redis, PostgreSQL, the database migrations (the one-shot `migrate` service), the Celery
worker, Celery Beat, Flower and the scraper (the one-shot `scraper` service).

**Before the first run:** Docker Desktop and a filled `.env` (`cp .env.example .env`; compose needs `REGISTRY`,
`IMAGE_NAME` and the `DB_*`, `REDIS_*_DB`, `LOG_LEVEL_*` values). Poetry is needed only for the launcher command
(`poetry install`); the first start builds the images, which can take a few minutes.

**Run everything with the launcher** (from the project root):

```bash
poetry run book-scraper-docker
# the same without the console script (the file is src/launcher/docker_run.py):
poetry run python -m launcher.docker_run
```

The order of the services, the run without the launcher, the host ports of both modes (the Docker mode has its own
Redis, PostgreSQL and Flower, so the two modes can run at the same time) and CI/CD: [docs/run-modes.md](docs/run-modes.md).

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
   - Details: see [Saving Results to the Database](docs/architecture.md#saving-results-to-the-database)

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

## 📚 Documentation

| File | What is in it |
|------|---------------|
| [docs/run-modes.md](docs/run-modes.md) | What the launchers do step by step, the order of the Docker stack, run without a launcher, host ports of both modes |
| [docs/architecture.md](docs/architecture.md) | Windows compatibility, async + threads, saving results to the database, fault tolerance |
| [docs/error-handling.md](docs/error-handling.md) | Permanent and temporary errors, database write errors, exit codes |
| [docs/docker-images.md](docs/docker-images.md) | Layers and sizes of the images, the rules of the build cache |
| [docs/testing.md](docs/testing.md) | How to run each test suite, what it needs, coverage, CI |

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
├── docs/                    # run-modes, architecture, error-handling, docker-images, testing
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
