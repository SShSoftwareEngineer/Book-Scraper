"""
Unit tests for the local launcher helpers (no processes are started).
"""

from types import SimpleNamespace

from book_scraper import launcher


def test_run_migrations_runs_alembic_upgrade_head(monkeypatch):
    """ Test that the launcher calls `alembic upgrade head` with the launcher's Python and reports success. """
    calls = []

    def fake_run(command, check):
        calls.append((command, check))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(launcher.subprocess, 'run', fake_run)

    assert launcher.run_migrations() is True
    assert calls == [([launcher.PYTHON_EXE_PATH, '-m', 'alembic', 'upgrade', 'head'], False)]


def test_run_migrations_reports_failure_on_nonzero_exit_code(monkeypatch, capsys):
    """ Test that a failed migration (e.g. PostgreSQL is down) is reported as False with a message. """
    monkeypatch.setattr(launcher.subprocess, 'run', lambda command, check: SimpleNamespace(returncode=1))

    assert launcher.run_migrations() is False
    assert 'Database migration failed' in capsys.readouterr().out


def test_run_migrations_reports_failure_when_alembic_cannot_start(monkeypatch, capsys):
    """ Test that an OS error while starting the process is reported as False instead of crashing the launcher. """

    def fake_run(command, check):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(launcher.subprocess, 'run', fake_run)

    assert launcher.run_migrations() is False
    assert 'Could not start alembic' in capsys.readouterr().out
