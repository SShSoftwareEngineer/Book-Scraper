"""
The module contains setting classes and constants for a web scraping or data parsing
Application configuration using Pydantic v2 BaseSettings
Reads from .env file and environment variables
"""
from dataclasses import dataclass
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict  # type: ignore[import-not-found]

BASE_MODEL_CONFIG: SettingsConfigDict = {
    'env_file': '.env',
    'env_file_encoding': 'utf-8',
    'extra': 'ignore'}


# pylint: disable=too-few-public-methods
class ScraperSettings(BaseSettings):
    """ Class for storing project system settings from environment variables """
    base_url: str = Field(default='', description='Base URL for scraping')
    max_pages: int | None = Field(default=1, ge=1, validation_alias='MAX_PAGE_PER_CATEGORY',
                                  description='Maximum pages to scrape per category, None = unlimited')
    batch_size: int = Field(default=50, description='Batch size for database writes')
    collect_interval: float = Field(default=60.0, description='Interval between automatic database writes, sec.')
    max_retries: int = Field(default=3, description='Maximum task retries')
    worker_count: int = Field(default=3, description='Worker count')
    services_stop_timeout: float = Field(default=120.0, description='Timeout until services are stopped, sec.')
    task_check_timeout: float = Field(default=10.0, description='Task completion check timeout, sec.')

    model_config = SettingsConfigDict(**BASE_MODEL_CONFIG)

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


# pylint: disable=too-many-instance-attributes
@dataclass(frozen=True)
class Selectors:
    """ Class for storing selectors used in the data parsing from environment variables """
    url_containers: str = '.image_container a'
    next_page: str = '.next a'
    go_to_next_page = 'article.product_pod'
    title: str = 'h1'
    price: str = '.product_main .price_color'
    rating: str = '.product_main .star-rating'
    available: str = '.product_main .availability'
    image_url: str = '.item.active img'
    description: str = '#product_description ~ p'
    info_rows: str = 'table.table-striped tr'
    category: str = '.breadcrumb li'


# Create instances of settings for use in the project
scraper_settings = ScraperSettings()
db_settings = DatabaseSettings()
redis_settings = RedisSettings()
logging_settings = LoggingSettings()
flower_settings = FlowerSettings()
selectors = Selectors()
