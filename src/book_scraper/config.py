"""
The module contains setting classes and constants for a web scraping or data parsing
Application configuration using Pydantic v2 BaseSettings
Reads from .env file and environment variables
"""
from dataclasses import dataclass
from typing import Annotated, Literal
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict  # type: ignore[import-not-found]

BASE_MODEL_CONFIG: SettingsConfigDict = {
    'env_file': '.env',
    'env_file_encoding': 'utf-8',
    'extra': 'ignore'}

# Pause between retries of a failed parse_book task, sec. (used by the task and by the wait time check)
# Пауза между повторами упавшей задачи parse_book, с (используется задачей и проверкой времени ожидания)
TASK_RETRY_DELAY = 5


# pylint: disable=too-few-public-methods
class ScraperSettings(BaseSettings):
    """ Class for storing project system settings from environment variables """
    base_url: str = Field(default='', description='Base URL for scraping')
    max_pages: int | None = Field(default=1, ge=1, validation_alias='MAX_PAGE_PER_CATEGORY',
                                  description='Maximum pages to scrape per category, None = unlimited')
    crawl_mode: Literal['categories', 'listing'] = Field(
        default='listing', description="Crawl mode: 'listing' - one listing from BASE_URL, 'categories' - by category")
    categories: Annotated[list[str], NoDecode] = Field(
        default_factory=list, description='Category names to crawl in the categories mode, empty = all categories')
    batch_size: int = Field(default=50, description='Batch size for database writes')
    collect_interval: float = Field(default=60.0, description='Interval between automatic database writes, sec.')
    max_retries: int = Field(default=3, description='Maximum task retries')
    worker_count: int = Field(default=3, description='Worker count')
    task_timeout: float = Field(
        default=30.0, gt=0, description='Time limit of one parse_book attempt, sec. (the attempt is retried)')
    task_wait_timeout: float = Field(
        default=180.0, gt=0, description='Stop waiting for tasks when none of them has finished for this long, sec.')
    task_poll_interval: float = Field(default=2.0, gt=0, description='Interval between task state checks, sec.')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG)

    @property
    def task_worst_case(self) -> float:
        """
        Longest time one parse_book task can take when every attempt hangs until its time limit, sec.
        Самое долгое время одной задачи parse_book, если каждая попытка зависает до своего лимита, с
        """
        return (self.max_retries + 1) * self.task_timeout + self.max_retries * TASK_RETRY_DELAY

    @field_validator('max_pages', mode='before')
    @classmethod
    def _no_limit_to_none(cls, value):
        """
        Treat an empty value or 0 as "no limit" (None); other values are validated as usual (>= 1)
        Пустое значение или 0 означает «без лимита» (None); остальные значения проверяются как обычно (>= 1)
        """
        if value is None or str(value).strip() in ('', '0'):
            return None
        return value

    @field_validator('crawl_mode', mode='before')
    @classmethod
    def _normalize_crawl_mode(cls, value):
        """
        Empty value means the default mode; the value is case-insensitive
        Пустое значение означает режим по умолчанию; регистр значения не важен
        """
        if isinstance(value, str):
            value = value.strip().lower()
            return value or 'listing'
        return value

    @field_validator('categories', mode='before')
    @classmethod
    def _split_categories(cls, value):
        """
        Split a comma-separated string ('Travel, Mystery') into a list of names; empty string -> empty list
        Разбивает строку через запятую ('Travel, Mystery') на список имён; пустая строка -> пустой список
        """
        if isinstance(value, str):
            return [name.strip() for name in value.split(',') if name.strip()]
        return value


# pylint: disable=too-few-public-methods
class DatabaseSettings(BaseSettings):
    """ Class for storing database settings from environment variables """
    name: str = Field(default='', description='Database name')
    host: str = Field(default='localhost', description='Database host')
    port: int = Field(default=5432, description='Database port')
    user: str = Field(default='', description='Database user')
    password: str = Field(default='', description='Database password')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG, env_prefix='DB_')


# pylint: disable=too-few-public-methods
class RedisSettings(BaseSettings):
    """ Class for storing Redis settings """
    host: str = Field(default='localhost', description='Redis host')
    port: int = Field(default=6379, description='Redis port')
    broker_db: int = Field(default=0, description='Redis DB for task broker')
    backend_db: int = Field(default=1, description='Redis DB for task results')
    cache_db: int = Field(default=2, description='Redis DB for parsed books cache')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG, env_prefix='REDIS_')


# pylint: disable=too-few-public-methods
class LoggingSettings(BaseSettings):
    """ Class for storing logging settings """
    scraper: str = Field(default='INFO', description='Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')
    worker: str = Field(default='INFO', description='Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')
    beat: str = Field(default='INFO', description='Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')
    flower: str = Field(default='INFO', description='Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG, env_prefix='LOG_LEVEL_')


# pylint: disable=too-few-public-methods
class FlowerSettings(BaseSettings):
    """ Class for storing flower settings """
    port: int = Field(default=5555, validation_alias='FLOWER_PORT', description='Flower web UI port')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG)


# pylint: disable=too-few-public-methods
class DockerSettings(BaseSettings):
    """
    Host ports of the Docker mode: they differ from the ports of the local mode, so the two modes do not interfere
    Порты хоста Docker-режима: они отличаются от портов локального режима, поэтому режимы не мешают друг другу
    """
    redis_port: int = Field(default=6380, description='Host port of the Docker mode Redis')
    flower_port: int = Field(default=5556, description='Host port of the Docker mode Flower web UI')
    db_port: int = Field(default=5433, description='Host port of the Docker mode PostgreSQL')

    # env_ignore_empty: a blank `DOCKER_REDIS_PORT=` in .env (as in .env.example) means "use the default"
    # env_ignore_empty: пустое `DOCKER_REDIS_PORT=` в .env (как в .env.example) означает «взять значение по умолчанию»
    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG, env_prefix='DOCKER_', env_ignore_empty=True)


# pylint: disable=too-many-instance-attributes
@dataclass(frozen=True)
class Selectors:
    """ Class for storing selectors used in the data parsing from environment variables """
    url_containers: str = '.image_container a'
    next_page: str = '.next a'
    title: str = 'h1'
    price: str = '.product_main .price_color'
    rating: str = '.product_main .star-rating'
    image_url: str = '.item.active img'
    description: str = '#product_description ~ p'
    info_rows: str = 'table.table-striped tr'
    category: str = '.breadcrumb li'
    categories: str = '.side_categories ul ul li a'


# Create instances of settings for use in the project
scraper_settings = ScraperSettings()
db_settings = DatabaseSettings()
redis_settings = RedisSettings()
logging_settings = LoggingSettings()
flower_settings = FlowerSettings()
docker_settings = DockerSettings()
selectors = Selectors()
