# Multi-stage Dockerfile for Book Scraper
# Многоэтапный Dockerfile для Book Scraper
#
# Targets used by docker-compose.yml and CI / Цели, которые используют docker-compose.yml и CI:
#   runtime-base  - Beat, Flower, migrations (no browser) / Beat, Flower, миграции (без браузера)
#   runtime-heavy - Worker, Scraper (with Chromium) / Worker, Scraper (с Chromium)
# CI publishes them as ${REGISTRY}/${IMAGE_NAME}/base and ${REGISTRY}/${IMAGE_NAME}/heavy; docker-compose.yml uses the
# same names for the images it builds. / CI публикует их как ${REGISTRY}/${IMAGE_NAME}/base и
# ${REGISTRY}/${IMAGE_NAME}/heavy; docker-compose.yml даёт те же имена образам, которые собирает.
#
# The image is self-contained: the code lives in /app/src (docker-compose.yml does not mount the project folder), so
# after a change of the code the image must be rebuilt (`docker compose up -d --build`, the launcher does it).
# Образ самодостаточен: код лежит в /app/src (docker-compose.yml не монтирует папку проекта), поэтому после правки
# кода образ нужно пересобрать (`docker compose up -d --build`, launcher делает это сам).
#
# Image size and build cache / Размер образа и кэш сборки:
#   - the stages are ordered from the rarely changing to the often changing: dependencies -> Chromium -> code, so a
#     change of the code does not reinstall Chromium; / этапы идут от редко меняющегося к часто меняющемуся:
#     зависимости -> Chromium -> код, поэтому правка кода не переустанавливает Chromium;
#   - the owner of files is set with `COPY --chown`, never with `chown -R` after the copy: `chown -R` writes every
#     file again into a new layer and doubles the size (it was +216 MB for the venv and +1 GB for Chromium);
#     / владелец файлов задаётся через `COPY --chown`, а не `chown -R` после копирования: `chown -R` записывает
#     каждый файл заново в новый слой и удваивает размер (это было +216 МБ на venv и +1 ГБ на Chromium);
#   - only src, alembic.ini and migrations are copied, not the whole project folder. / копируются только src,
#     alembic.ini и migrations, а не вся папка проекта.

# ==========================================
# Stage 1: Builder (dependencies and the project in a virtual environment)
# Этап 1: Builder (зависимости и проект в виртуальном окружении)
# ==========================================
FROM python:3.14-slim AS builder

WORKDIR /app

# Install Poetry (the version is pinned by hand: keep it equal to the version in poetry.lock and in
# .github/actions/setup-python-poetry/action.yaml)
# Установка Poetry (версия закреплена вручную: держите её равной версии в poetry.lock и в
# .github/actions/setup-python-poetry/action.yaml)
RUN pip install --no-cache-dir poetry==2.5.1

# Copy poetry files
COPY pyproject.toml poetry.lock* ./

# Create virtual environment and install dependencies
RUN poetry config virtualenvs.in-project true && \
    poetry install --no-interaction --no-ansi --no-root --without dev && \
    rm -rf /root/.cache/pip

# Copy the package sources and install the project itself (adds the book-scraper commands to the venv)
COPY src ./src
RUN poetry install --no-interaction --no-ansi --without dev && \
    rm -rf /root/.cache/pip

# ==========================================
# Stage 2: System base (user, virtual environment, no code yet)
# Этап 2: Системная основа (пользователь, виртуальное окружение, кода ещё нет)
# ==========================================
FROM python:3.14-slim AS system-base

WORKDIR /app

# Non-root user and the folder for logs (docker-compose.yml mounts ./logs/docker over it)
# Пользователь без root и папка для логов (docker-compose.yml монтирует поверх неё ./logs/docker)
RUN groupadd -r appuser && useradd -m -r -g appuser appuser && \
    mkdir /app/logs && chown appuser:appuser /app/logs

# Virtual environment from the builder, owned by appuser at once (no `chown -R`)
# Виртуальное окружение из builder, сразу с владельцем appuser (без `chown -R`)
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# ==========================================
# Stage 3: Browser (system base + Chromium; no code, so it stays cached while the code changes)
# Этап 3: Браузер (системная основа + Chromium; кода нет, поэтому кэш живёт, пока меняется код)
# ==========================================
FROM system-base AS browser

USER root

# Chromium is installed by root into a shared folder; the files are readable by every user, so no `chown` is needed.
# `--only-shell` installs only the headless shell: the code launches the browser with `headless=True`, which uses it,
# and the full Chromium (about 390 MB) would stay unused.
# Chromium ставит root в общую папку; файлы читаются любым пользователем, поэтому `chown` не нужен.
# `--only-shell` ставит только headless shell: код запускает браузер с `headless=True`, а он использует именно его;
# полный Chromium (около 390 МБ) остался бы неиспользованным.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && \
    playwright install-deps chromium && \
    rm -rf /var/lib/apt/lists/* && \
    playwright install --only-shell chromium

# ==========================================
# Stage 4: Runtime base (Beat, Flower, migrations: no browser)
# Этап 4: Runtime base (Beat, Flower, миграции: без браузера)
# ==========================================
FROM system-base AS runtime-base

# The code: the package, the Alembic config and the migrations
# Код: пакет, конфигурация Alembic и миграции
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser alembic.ini ./
COPY --chown=appuser:appuser migrations ./migrations

USER appuser

EXPOSE 5555

# ==========================================
# Stage 5: Runtime heavy (Worker, Scraper: with Chromium)
# Этап 5: Runtime heavy (Worker, Scraper: с Chromium)
# ==========================================
FROM browser AS runtime-heavy

COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser alembic.ini ./
COPY --chown=appuser:appuser migrations ./migrations

USER appuser

# Default command: run the scraper (docker-compose.yml sets the command of every service)
# Команда по умолчанию: запуск скрейпера (docker-compose.yml задаёт команду каждого сервиса)
CMD ["book-scraper"]

# Commands of the services (see docker-compose.yml) / Команды сервисов (см. docker-compose.yml):
#   alembic upgrade head                               migrations (runtime-base)
#   celery -A book_scraper.celery_app worker ...       worker (runtime-heavy)
#   celery -A book_scraper.celery_app beat ...         Beat (runtime-base)
#   celery -A book_scraper.celery_app flower ...       Flower (runtime-base)
#   book-scraper                                       scraper (runtime-heavy)
