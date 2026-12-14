"""
Exit codes of the scraper (`book-scraper`) and of the launchers (`book-scraper-local`, `book-scraper-docker`)
Коды возврата скрейпера (`book-scraper`) и launcher'ов (`book-scraper-local`, `book-scraper-docker`)
"""

EXIT_OK = 0  # everything is parsed and saved / всё разобрано и сохранено
# Fatal: no URLs, nothing parsed, the database write failed or a service did not start
# Фатальная ошибка: нет URL, ничего не разобрано, запись в БД не удалась или сервис не запустился
EXIT_FAILED = 1
# Parsed books are saved, but some books or listings were skipped
# Разобранные книги сохранены, но часть книг или листингов пропущена
EXIT_PARTIAL = 2
EXIT_INTERRUPTED = 130  # interrupted by the user with Ctrl+C (128 + SIGINT) / прервано пользователем (Ctrl+C)
