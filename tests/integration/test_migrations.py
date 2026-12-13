"""
Integration tests of the Alembic migrations on a real PostgreSQL (container), run through the `alembic` command like
the launcher and the `migrate` service do: the schema, the CHECK constraints and the way back.
"""

import pytest
from psycopg2 import errors as pg_errors  # pylint: disable=import-error

COLUMNS_SQL = ("SELECT column_name, data_type, is_nullable, numeric_precision, numeric_scale FROM "
               "information_schema.columns WHERE table_name = 'books' ORDER BY ordinal_position")
TABLE_EXISTS_SQL = "SELECT count(*) FROM information_schema.tables WHERE table_name = 'books'"
CONSTRAINTS_SQL = "SELECT conname FROM pg_constraint WHERE conrelid = 'books'::regclass ORDER BY conname"
VERSION_SQL = 'SELECT version_num FROM alembic_version'

VALID_ROW = ("INSERT INTO books (title, category, price, currency, rating, available, description, upc, "
             "product_type, price_excl_tax, price_incl_tax, tax, reviews_count, url, scraped_at) VALUES "
             "('T', 'C', {price}, 'GBP', {rating}, {available}, '', 'u', 'Books', 1, 1, 0, 0, 'https://x/{n}', now())")


def migrate(database, *args):
    """ Run alembic and require success; the error text of alembic is the message of a failure. """
    result = database.migrate(*args)
    assert result.returncode == 0, result.stderr
    return result


def test_upgrade_head_creates_the_books_table_with_typed_columns(empty_database):
    """ Test the columns: the types of the numbers, the time with a zone, JSONB, and which columns allow NULL. """
    migrate(empty_database, 'upgrade', 'head')

    columns = {name: (data_type, nullable, precision, scale)
               for name, data_type, nullable, precision, scale in empty_database.rows(COLUMNS_SQL)}
    assert columns['price'] == ('numeric', 'NO', 10, 2)
    assert columns['rating'][0] == 'smallint'
    assert columns['scraped_at'][0] == 'timestamp with time zone'
    assert columns['extra_info'][0] == 'jsonb'
    assert columns['currency'][0] == 'character'
    assert columns['image_url'][1] == 'YES'
    assert [name for name, (_, nullable, _, _) in columns.items() if nullable == 'YES'] == ['image_url']
    assert empty_database.rows(VERSION_SQL) == [('0001',)]


def test_upgrade_head_creates_the_constraints_and_the_index(empty_database):
    """ Test the primary key, the unique url (needed by ON CONFLICT), the CHECK rules and the upc index. """
    migrate(empty_database, 'upgrade', 'head')

    names = {row[0] for row in empty_database.rows(CONSTRAINTS_SQL)}
    assert {'pk_books', 'uq_books_url', 'ck_books_price_non_negative', 'ck_books_rating_range',
            'ck_books_available_non_negative', 'ck_books_tax_non_negative'} <= names
    indexes = {row[0] for row in empty_database.rows("SELECT indexname FROM pg_indexes WHERE tablename = 'books'")}
    assert 'ix_books_upc' in indexes


@pytest.mark.parametrize('values, constraint', [
    ({'price': -1, 'rating': 3, 'available': 1}, 'ck_books_price_non_negative'),
    ({'price': 1, 'rating': 0, 'available': 1}, 'ck_books_rating_range'),
    ({'price': 1, 'rating': 6, 'available': 1}, 'ck_books_rating_range'),
    ({'price': 1, 'rating': 3, 'available': -1}, 'ck_books_available_non_negative'),
])
def test_the_database_rejects_a_row_that_breaks_a_check(empty_database, values, constraint):
    """ Test that the CHECK constraints repeat the rules of the Book model: a bad row is not stored. """
    migrate(empty_database, 'upgrade', 'head')

    with pytest.raises(pg_errors.CheckViolation, match=constraint):
        empty_database.execute(VALID_ROW.format(n=1, **values))


def test_the_database_rejects_a_second_row_with_the_same_url(empty_database):
    """ Test the unique url: it is the key of the upsert. """
    migrate(empty_database, 'upgrade', 'head')
    empty_database.execute(VALID_ROW.format(n=1, price=1, rating=3, available=1))

    with pytest.raises(pg_errors.UniqueViolation):
        empty_database.execute(VALID_ROW.format(n=1, price=1, rating=3, available=1))


def test_upgrade_head_twice_changes_nothing(empty_database):
    """ Test that repeating the upgrade is safe: the launcher and every start of the Docker stack do it. """
    migrate(empty_database, 'upgrade', 'head')
    empty_database.execute(VALID_ROW.format(n=1, price=1, rating=3, available=1))

    migrate(empty_database, 'upgrade', 'head')

    assert empty_database.rows('SELECT count(*) FROM books') == [(1,)]


def test_downgrade_base_removes_the_table_and_upgrade_brings_it_back(empty_database):
    """ Test the way back and forth (upgrade, downgrade, upgrade) that CI is to check. """
    migrate(empty_database, 'upgrade', 'head')
    assert empty_database.rows(TABLE_EXISTS_SQL) == [(1,)]

    migrate(empty_database, 'downgrade', 'base')
    assert empty_database.rows(TABLE_EXISTS_SQL) == [(0,)]

    migrate(empty_database, 'upgrade', 'head')
    assert empty_database.rows(TABLE_EXISTS_SQL) == [(1,)]
    assert empty_database.rows(VERSION_SQL) == [('0001',)]
