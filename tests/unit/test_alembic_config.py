"""
Checks of the Alembic configuration files that cannot be seen in code review
Проверки конфигурационных файлов Alembic, которые не видны при code review
"""

from pathlib import Path

ALEMBIC_INI = Path(__file__).resolve().parents[2] / 'alembic.ini'


def test_alembic_ini_is_ascii_only() -> None:
    """
    Test that alembic.ini has no non-ASCII characters: Alembic reads it in the system locale encoding, so Cyrillic
    comments in UTF-8 break `alembic` on a Russian Windows (UnicodeDecodeError). Put translations into
    migrations/env.py instead.
    Проверяет, что в alembic.ini нет не-ASCII символов: Alembic читает его в кодировке системной локали, поэтому
    кириллица в UTF-8 ломает `alembic` на русской Windows (UnicodeDecodeError). Переводы кладите в
    migrations/env.py.
    """
    text = ALEMBIC_INI.read_bytes().decode('ascii')

    assert '[alembic]' in text
