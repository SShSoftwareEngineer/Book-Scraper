"""
Exit codes of the scraper (`book-scraper`) and of the launchers (`book-scraper-local`, `book-scraper-docker`)
Коды возврата скрейпера (`book-scraper`) и launcher'ов (`book-scraper-local`, `book-scraper-docker`)
"""

EXIT_OK = 0  # everything is parsed and saved / всё разобрано и сохранено
EXIT_FAILED = 1  # fatal: no URLs, nothing parsed, the database write failed or a service did not start / фатально
EXIT_PARTIAL = 2  # parsed books are saved, but some books or listings were skipped / частично
EXIT_INTERRUPTED = 130  # interrupted by the user with Ctrl+C (128 + SIGINT) / прервано пользователем (Ctrl+C)
