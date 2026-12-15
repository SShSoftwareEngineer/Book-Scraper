# Run Modes

How the scraper is started locally and in Docker, in detail: what the launchers do, the order of the services, the host
ports. Back to the [README](../README.md).

## Local Mode

Start it with `poetry run book-scraper-local` (what to prepare first: see the README).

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

The exit code of the launcher is the exit code of the scraper (`0`, `1`, `2`, see [Exit Codes](error-handling.md#exit-codes)); `1` is also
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

## Docker Mode

Start it with `poetry run book-scraper-docker` (what to prepare first: see the README).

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
code does not download Chromium again; see [docker-images.md](docker-images.md) for the sizes.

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

The exit code of the launcher is the exit code of the scraper (`0`, `1`, `2`, see [Exit Codes](error-handling.md#exit-codes)); `1` is also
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

## CI/CD

there are no manual steps. The GitHub Actions pipeline (`.github/workflows/ci-cd.yaml`) runs the linters and
the tests, then builds and publishes the two images (`base` and `heavy`, see [docker-images.md](docker-images.md)); it does not use the launchers.

## Run Modes and Ports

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
