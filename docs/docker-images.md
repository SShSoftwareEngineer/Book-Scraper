# Docker Image Layout

How the two images (`base` and `heavy`) are built and why the Dockerfile is ordered this way. Back to the
[README](../README.md).

## Layers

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
  builds from this Dockerfile. `docker images` shows the size of an image; the services of one image share it (Beat,
  Flower and `migrate` use `base`, the worker and the scraper use `heavy`).
