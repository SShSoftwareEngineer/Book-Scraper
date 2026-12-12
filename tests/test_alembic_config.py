"""
Checks of the Alembic configuration files that cannot be seen in code review.
"""

from pathlib import Path

ALEMBIC_INI = Path(__file__).resolve().parent.parent / 'alembic.ini'


def test_alembic_ini_is_ascii_only():
    """
    Test that alembic.ini has no non-ASCII characters: Alembic reads it in the system locale encoding, so Cyrillic
    comments in UTF-8 break `alembic` on a Russian Windows (UnicodeDecodeError). Put translations into
    migrations/env.py instead.
    """
    text = ALEMBIC_INI.read_bytes().decode('ascii')

    assert '[alembic]' in text
