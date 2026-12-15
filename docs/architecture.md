# Architecture and Design Decisions

Why the pipeline is built the way it is: the platform choices, how the books get from the workers to PostgreSQL and
what restores what when something fails. Back to the [README](../README.md).

## Windows Compatibility
- `--pool=threads` instead of prefork (Windows doesn't support fork())
- `ProactorEventLoopPolicy` for async subprocess handling
- Dockerfile tested on Windows 10/11 with WSL2

## Async + Threads + GIL
- Threads don't block each other on I/O (await releases GIL)
- 3 threads × async Playwright = real parallelism for network operations
- CPU parsing briefly holds GIL, but negligible overhead

## Saving Results to the Database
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
  each case are in [Database Write Errors](error-handling.md#database-write-errors).
- **After a crashed scraper** the leftover books are saved by a Beat tick (Docker: worker and Beat run all the time)
  or, at the latest, by the final flush of the next run, which takes every `book:*` key.
- **Local launcher** (`book-scraper-local`) stops Beat together with the other services; if the cache still holds
  books after the scraper, it first waits up to `COLLECT_INTERVAL` + 15 s for Beat to save them (no wait when the
  cache is empty).
- **Docker**: the `scraper` service runs once and exits; the worker and Beat keep running, so a Beat tick runs every
  `COLLECT_INTERVAL` seconds and does nothing while the cache is empty.

## Fault Tolerance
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

Who restores what (process supervision is spread over three levels):

| What fails | Who restores it |
|---|---|
| One parsing attempt (page error, timeout) | Celery retry of the task (`parse_book`, `TASK_TIMEOUT`, `MAX_RETRIES`) |
| Chromium (or the Playwright driver) of a worker thread | The thread starts a new browser on its next task (`tasks.get_browser_context`) |
| The whole worker process | Docker (`restart` policy) and `task_acks_late` + `task_reject_on_worker_lost`: the task returns to the queue |
