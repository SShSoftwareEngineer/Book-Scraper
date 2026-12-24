# Error Handling and Exit Codes

What counts as a permanent or a temporary error, what happens when a book cannot be saved, and what the exit codes
mean. Back to the [README](../README.md).

## Error Handling and Retries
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

## Database Write Errors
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

## Exit Codes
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
