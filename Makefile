# Short commands for development and the run modes. Requires GNU make.
# Every recipe line is one plain command (no &&, no [ -f ], no cp), so the targets
# work the same in cmd.exe, PowerShell and sh. The full commands are in README.md
# (section "Development") and docs/run-modes.md.

.DEFAULT_GOAL := help
.PHONY: help install test test-integration lint check up stop run-docker run-local

help:
	@echo make TARGET, where TARGET is one of:
	@echo install - install dependencies and Chromium
	@echo test - unit tests
	@echo test-integration - integration tests, need Docker
	@echo lint - pylint and mypy
	@echo check - lint and unit tests
	@echo up - build and start the Docker stack
	@echo stop - stop the Docker stack
	@echo run-docker - run the scraper in Docker mode
	@echo run-local - run the scraper in local mode

install:
	poetry install
	poetry run playwright install chromium

test:
	poetry run pytest

test-integration:
	poetry run pytest -m integration

lint:
	poetry run pylint src tests migrations
	poetry run mypy src tests migrations

check: lint test

up:
	docker compose up -d --build

stop:
	docker compose stop

run-docker:
	poetry run book-scraper-docker

run-local:
	poetry run book-scraper-local
