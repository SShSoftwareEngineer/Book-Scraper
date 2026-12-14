"""
create books table

создание таблицы books

Revision ID: 0001
Revises:
Create Date: 2026-12-11
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic / идентификаторы ревизии, их использует Alembic
revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    Create the books table (all columns are NOT NULL except image_url)
    Создаёт таблицу books (все колонки NOT NULL, кроме image_url)
    """
    op.create_table(
        'books',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('category', sa.Text(), nullable=False),
        sa.Column('price', sa.Numeric(10, 2), nullable=False),
        sa.Column('currency', sa.CHAR(3), nullable=False),
        sa.Column('rating', sa.SmallInteger(), nullable=False),
        sa.Column('available', sa.Integer(), nullable=False),
        sa.Column('image_url', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('upc', sa.Text(), nullable=False),
        sa.Column('product_type', sa.Text(), nullable=False),
        sa.Column('price_excl_tax', sa.Numeric(10, 2), nullable=False),
        sa.Column('price_incl_tax', sa.Numeric(10, 2), nullable=False),
        sa.Column('tax', sa.Numeric(10, 2), nullable=False),
        sa.Column('reviews_count', sa.Integer(), nullable=False),
        sa.Column('extra_info', postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('scraped_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_books'),
        sa.UniqueConstraint('url', name='uq_books_url'),
        sa.CheckConstraint('price >= 0', name='ck_books_price_non_negative'),
        sa.CheckConstraint('rating BETWEEN 1 AND 5', name='ck_books_rating_range'),
        sa.CheckConstraint('available >= 0', name='ck_books_available_non_negative'),
        sa.CheckConstraint('price_excl_tax >= 0', name='ck_books_price_excl_tax_non_negative'),
        sa.CheckConstraint('price_incl_tax >= 0', name='ck_books_price_incl_tax_non_negative'),
        sa.CheckConstraint('tax >= 0', name='ck_books_tax_non_negative'),
        sa.CheckConstraint('reviews_count >= 0', name='ck_books_reviews_count_non_negative'),
    )
    # Not UNIQUE: a second unique constraint would break ON CONFLICT (url)
    # Не UNIQUE: второе уникальное ограничение сломало бы ON CONFLICT (url)
    op.create_index('ix_books_upc', 'books', ['upc'])


def downgrade() -> None:
    """
    Drop the books table
    Удаляет таблицу books
    """
    op.drop_index('ix_books_upc', table_name='books')
    op.drop_table('books')
