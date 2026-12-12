"""
Alembic environment: builds the database URL from the project settings and runs the migrations
Окружение Alembic: собирает адрес БД из настроек проекта и запускает миграции

Migrations are written by hand (there are no SQLAlchemy models), so target_metadata is None and autogenerate is off.
Миграции пишутся вручную (моделей SQLAlchemy нет), поэтому target_metadata = None и автогенерация выключена.

About alembic.ini (its comments are English only, the Russian copy is here):
   - the database URL is not stored in alembic.ini, this module builds it from the DB_* settings (.env / environment);
   - alembic.ini must stay ASCII-only: Alembic reads it in the system locale encoding (cp1251 on a Russian Windows)
     and fails with UnicodeDecodeError on UTF-8 text; tests/test_alembic_config.py checks this.
Про alembic.ini (комментарии в нём только на английском, русская копия - здесь):
   - адрес БД в alembic.ini не хранится, этот модуль собирает его из настроек DB_* (.env / окружение);
   - alembic.ini должен оставаться только ASCII: Alembic читает его в кодировке системной локали (cp1251 на русской
     Windows) и падает с UnicodeDecodeError на тексте в UTF-8; это проверяет tests/test_alembic_config.py.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL

from book_scraper.config import db_settings

config = context.config

if config.config_file_name is not None:
    # Do not disable loggers of the application that may have been created before
    # Не отключать логгеры приложения, созданные до этого
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# URL.create escapes special characters (e.g. '@' or ':') in the password, a plain f-string would not
# URL.create экранирует спецсимволы (например, '@' или ':') в пароле, обычная f-строка - нет
DATABASE_URL = URL.create(
    'postgresql+psycopg2',
    username=db_settings.user,
    password=db_settings.password,
    host=db_settings.host,
    port=db_settings.port,
    database=db_settings.name,
)


def run_migrations_offline() -> None:
    """
    Run migrations without a database connection: the SQL is printed (alembic upgrade head --sql)
    Запускает миграции без подключения к БД: SQL выводится на экран (alembic upgrade head --sql)
    """
    context.configure(
        url=DATABASE_URL.render_as_string(hide_password=False),
        literal_binds=True,
        dialect_opts={'paramstyle': 'named'},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Run migrations on a live database; the connection is closed afterwards
    Запускает миграции на работающей БД; соединение потом закрывается
    """
    engine = create_engine(DATABASE_URL, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
