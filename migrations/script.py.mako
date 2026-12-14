"""
${message}

TODO: add the Russian translation of the message

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# revision identifiers, used by Alembic / идентификаторы ревизии, их использует Alembic
revision: str = ${repr(up_revision)}
down_revision: str | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    """
    Upgrade schema
    Применяет изменения схемы
    """
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """
    Downgrade schema
    Откатывает изменения схемы
    """
    ${downgrades if downgrades else "pass"}
