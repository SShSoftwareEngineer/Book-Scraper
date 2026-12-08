"""
Book scraper for books.toscrape.com: Playwright + Celery + Redis + PostgreSQL.
Скрейпер books.toscrape.com: Playwright + Celery + Redis + PostgreSQL.
"""

from book_scraper._compat import setup_celery_environment, setup_event_loop_policy

# Must run on the first import of the package, before any module creates an event loop or imports Playwright
# Должно выполниться при первом импорте пакета, до того как любой модуль создаст цикл событий или импортирует Playwright
setup_event_loop_policy()
setup_celery_environment()
