"""
Unit tests of the settings classes: defaults, normalization of the environment values and the derived worst-case time.
The settings are built from the environment only (`_env_file=None`), so the real `.env` of the developer is not read.
"""

import pytest
from pydantic import ValidationError

from book_scraper import config
from book_scraper.config import DatabaseSettings, DockerSettings, RedisSettings, ScraperSettings, Selectors

ENV_NAMES = ('BASE_URL', 'MAX_PAGE_PER_CATEGORY', 'CRAWL_MODE', 'CATEGORIES', 'BATCH_SIZE', 'COLLECT_INTERVAL',
             'MAX_RETRIES', 'WORKER_COUNT', 'TASK_TIMEOUT', 'TASK_WAIT_TIMEOUT', 'TASK_POLL_INTERVAL',
             'DB_NAME', 'DB_HOST', 'DB_PORT', 'REDIS_HOST', 'REDIS_PORT', 'REDIS_CACHE_DB',
             'DOCKER_REDIS_PORT', 'DOCKER_FLOWER_PORT', 'DOCKER_DB_PORT')


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """ Remove the settings variables of the developer's environment, so every test starts from the defaults. """
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def scraper_settings(monkeypatch, **env) -> ScraperSettings:
    """ Build ScraperSettings from the given environment variables only. """
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return ScraperSettings(_env_file=None)  # type: ignore[call-arg]


def test_scraper_settings_defaults(monkeypatch):
    """ Test the values used when nothing is set: one page of one listing. """
    settings = scraper_settings(monkeypatch)

    assert settings.max_pages == 1
    assert settings.crawl_mode == 'listing'
    assert settings.categories == []
    assert settings.batch_size == 50
    assert settings.max_retries == 3


@pytest.mark.parametrize('value, expected', [('', None), ('0', None), ('  ', None), ('1', 1), ('25', 25)])
def test_max_pages_empty_or_zero_means_no_limit(monkeypatch, value, expected):
    """ Test that an empty value or 0 turns the limit off (None) and a positive number is kept. """
    assert scraper_settings(monkeypatch, MAX_PAGE_PER_CATEGORY=value).max_pages == expected


@pytest.mark.parametrize('value', ['-1', 'abc', '1.5'])
def test_max_pages_rejects_negative_and_non_numeric_values(monkeypatch, value):
    """ Test that a negative or non-numeric value is a configuration error, not "unlimited". """
    with pytest.raises(ValidationError):
        scraper_settings(monkeypatch, MAX_PAGE_PER_CATEGORY=value)


@pytest.mark.parametrize('value, expected', [('categories', 'categories'), ('CATEGORIES', 'categories'),
                                             (' Listing ', 'listing'), ('', 'listing')])
def test_crawl_mode_is_case_insensitive_and_empty_means_the_default(monkeypatch, value, expected):
    """ Test the normalization of the crawl mode. """
    assert scraper_settings(monkeypatch, CRAWL_MODE=value).crawl_mode == expected


def test_crawl_mode_rejects_an_unknown_mode(monkeypatch):
    """ Test that a mode other than listing / categories is an error. """
    with pytest.raises(ValidationError):
        scraper_settings(monkeypatch, CRAWL_MODE='everything')


@pytest.mark.parametrize('value, expected', [('Travel, Mystery', ['Travel', 'Mystery']), ('', []),
                                             (' , ,Poetry, ', ['Poetry']), ('Sequential Art', ['Sequential Art'])])
def test_categories_are_split_by_commas(monkeypatch, value, expected):
    """ Test that the comma-separated string becomes a list of trimmed names without empty items. """
    assert scraper_settings(monkeypatch, CATEGORIES=value).categories == expected


def test_task_worst_case_adds_every_attempt_and_every_retry_pause(monkeypatch):
    """ Test (retries + 1) x timeout + retries x pause: the time of a task whose every attempt hangs. """
    settings = scraper_settings(monkeypatch, MAX_RETRIES='3', TASK_TIMEOUT='30')

    assert settings.task_worst_case == 4 * 30 + 3 * config.TASK_RETRY_DELAY


def test_task_worst_case_without_retries_is_one_attempt(monkeypatch):
    """ Test that with no retries only one attempt is counted and there is no pause. """
    assert scraper_settings(monkeypatch, MAX_RETRIES='0', TASK_TIMEOUT='12.5').task_worst_case == 12.5


@pytest.mark.parametrize('name', ['TASK_TIMEOUT', 'TASK_WAIT_TIMEOUT', 'TASK_POLL_INTERVAL'])
@pytest.mark.parametrize('value', ['0', '-1'])
def test_time_settings_must_be_positive(monkeypatch, name, value):
    """ Test that a zero or negative timeout / interval is rejected (it would stop waiting at once or spin). """
    with pytest.raises(ValidationError):
        scraper_settings(monkeypatch, **{name: value})


def test_database_and_redis_settings_use_their_prefixes(monkeypatch):
    """ Test the DB_ and REDIS_ prefixes and the defaults of the local mode. """
    monkeypatch.setenv('DB_NAME', 'books')
    monkeypatch.setenv('DB_PORT', '5544')
    monkeypatch.setenv('REDIS_CACHE_DB', '7')

    database = DatabaseSettings(_env_file=None)  # type: ignore[call-arg]
    redis = RedisSettings(_env_file=None)  # type: ignore[call-arg]

    assert (database.name, database.host, database.port) == ('books', 'localhost', 5544)
    assert (redis.host, redis.port, redis.broker_db, redis.backend_db, redis.cache_db) == (
        'localhost', 6379, 0, 1, 7)


def test_docker_settings_treat_a_blank_variable_as_the_default(monkeypatch):
    """ Test that `DOCKER_REDIS_PORT=` (blank, as in .env.example) means the default port, not an error. """
    monkeypatch.setenv('DOCKER_REDIS_PORT', '')
    monkeypatch.setenv('DOCKER_DB_PORT', '5544')

    settings = DockerSettings(_env_file=None)  # type: ignore[call-arg]

    assert (settings.redis_port, settings.flower_port, settings.db_port) == (6380, 5556, 5544)


def test_the_docker_ports_differ_from_the_local_ones():
    """ Test the reason of the separate Docker ports: the two modes must never share a host port. """
    docker = DockerSettings(_env_file=None)  # type: ignore[call-arg]
    assert docker.redis_port != RedisSettings(_env_file=None).port  # type: ignore[call-arg]
    assert docker.db_port != DatabaseSettings(_env_file=None).port  # type: ignore[call-arg]


def test_selectors_are_immutable():
    """ Test that the selectors cannot be changed by accident at run time. """
    with pytest.raises(AttributeError):
        Selectors().title = 'h2'  # type: ignore[misc]
