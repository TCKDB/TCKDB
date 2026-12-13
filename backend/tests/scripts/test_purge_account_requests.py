"""``scripts/purge_account_requests.py`` purges decided requests and prints a count, never personal data."""

from __future__ import annotations

import contextlib
import importlib.util
import pathlib

import pytest

from app.db.models.common import AccountRequestStatus
from tests.services.test_account_requests_service import _purged, _request

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "purge_account_requests.py"


@pytest.fixture
def cli(monkeypatch, db_session):
    spec = importlib.util.spec_from_file_location("purge_account_requests_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class _Engine:
        def dispose(self) -> None:
            pass

    class _Session:
        def __init__(self, engine) -> None:
            pass

        def __enter__(self):
            return db_session

        def __exit__(self, *exc) -> bool:
            return False

    monkeypatch.setattr(module, "create_engine", lambda url: _Engine())
    monkeypatch.setattr(module, "Session", _Session)
    monkeypatch.setattr(db_session, "begin", lambda: contextlib.nullcontext(), raising=False)
    return module


def test_a_run_purges_and_prints_only_a_count(cli, db_session, capsys):
    row = _request(db_session, AccountRequestStatus.declined, age_days=400, n=1)
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "1" in out
    assert "example.org" not in out and "Full Name" not in out
    db_session.refresh(row)
    assert _purged(row)


def test_dry_run_counts_without_writing(cli, db_session, capsys):
    row = _request(db_session, AccountRequestStatus.declined, age_days=400, n=1)
    assert cli.main(["--dry-run"]) == 0
    assert "1" in capsys.readouterr().out
    db_session.refresh(row)
    assert row.email is not None and not _purged(row)
