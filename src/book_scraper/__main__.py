"""
Entry point for `python -m book_scraper`: runs the scraper (see `book_scraper.cli`) and exits with its exit code.
Точка входа для `python -m book_scraper`: запускает скрейпер (см. `book_scraper.cli`) и завершается с его кодом.
"""

import sys

from book_scraper.cli import main

if __name__ == '__main__':
    sys.exit(main())
