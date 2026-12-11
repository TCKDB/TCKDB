"""``normalize_literature_titles.py``: dry run, apply, idempotence, scope, deployed-database guard. No network."""

from __future__ import annotations

import contextlib
import importlib.util
import pathlib
import sys

import pytest

from app.db.models.common import LiteratureTitleSource
from app.db.models.literature import Literature

_SCRIPT = pathlib.Path(__file__).parents[2] / "scripts" / "ops" / "normalize_literature_titles.py"

CROSSREF = "the N\n    <sub>2</sub>\n    H\n    <sub>3</sub>\n    potential energy surface"
STORED = "the N<sub>2</sub>H<sub>3</sub> potential energy surface"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("normalize_literature_titles", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _SessionProxy:
    def __init__(self, session) -> None:
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def begin(self):
        return contextlib.nullcontext()


def _run(script, monkeypatch, db_session, argv, *, db_name="tckdb_test_normalize"):
    import app.api.deps as deps
    from app.api.config import settings

    monkeypatch.setattr("sys.argv", ["normalize_literature_titles.py", *argv], raising=False)
    monkeypatch.setattr(deps, "SessionLocal", _SessionProxy(db_session))
    monkeypatch.setattr(settings, "db_name", db_name)
    return script.main()


def _lit(session, doi, title, source) -> Literature:
    row = Literature(kind="article", title=title, doi=doi, title_source=source)
    session.add(row)
    session.flush()
    return row


def test_dry_run_writes_nothing(script, monkeypatch, db_session, capsys) -> None:
    row = _lit(db_session, "10.1000/dry", CROSSREF, LiteratureTitleSource.resolved_metadata)

    assert _run(script, monkeypatch, db_session, ["--ref", row.public_ref]) == 0

    db_session.refresh(row)
    assert row.title == CROSSREF
    out = capsys.readouterr().out
    assert f"{row.public_ref}  would normalise" in out and "Dry run" in out
    assert "<sub>" not in out  # refs only, never titles


def test_apply_changes_the_title_only(script, monkeypatch, db_session) -> None:
    row = _lit(db_session, "10.1000/up", CROSSREF, LiteratureTitleSource.resolved_metadata)
    ref, doi, source = row.public_ref, row.doi, row.title_source

    assert _run(script, monkeypatch, db_session, ["--apply", "--ref", ref]) == 0

    db_session.refresh(row)
    assert row.title == STORED
    assert (row.public_ref, row.doi, row.title_source) == (ref, doi, source)


def test_a_second_apply_changes_nothing(script, monkeypatch, db_session, capsys) -> None:
    row = _lit(db_session, "10.1000/twice", CROSSREF, LiteratureTitleSource.resolved_metadata)
    assert _run(script, monkeypatch, db_session, ["--apply", "--ref", row.public_ref]) == 0
    capsys.readouterr()

    assert _run(script, monkeypatch, db_session, ["--apply", "--ref", row.public_ref]) == 0

    assert "0 changed" in capsys.readouterr().out
    db_session.refresh(row)
    assert row.title == STORED


def test_depositor_typed_and_unrecorded_titles_are_never_rewritten(script, monkeypatch, db_session) -> None:
    typed = _lit(db_session, "10.1000/typed", CROSSREF, LiteratureTitleSource.depositor_supplied)
    unknown = _lit(db_session, "10.1000/unknown", CROSSREF, None)

    assert _run(script, monkeypatch, db_session, ["--apply"]) == 0

    db_session.refresh(typed)
    db_session.refresh(unknown)
    assert typed.title == CROSSREF and unknown.title == CROSSREF


def test_a_title_of_nothing_but_markup_is_left_alone(script, monkeypatch, db_session) -> None:
    row = _lit(db_session, "10.1000/empty", "<script></script>", LiteratureTitleSource.resolved_metadata)

    assert _run(script, monkeypatch, db_session, ["--apply", "--ref", row.public_ref]) == 0

    db_session.refresh(row)
    assert row.title == "<script></script>"


def test_apply_on_a_deployed_looking_database_is_refused_without_the_flag(script, monkeypatch, db_session) -> None:
    row = _lit(db_session, "10.1000/guard", CROSSREF, LiteratureTitleSource.resolved_metadata)

    assert _run(script, monkeypatch, db_session, ["--apply", "--ref", row.public_ref], db_name="tckdb_prod") == 2

    db_session.refresh(row)
    assert row.title == CROSSREF
    assert _run(
        script, monkeypatch, db_session, ["--apply", "--i-know-this-is-deployed", "--ref", row.public_ref], db_name="tckdb_prod"
    ) == 0
    db_session.refresh(row)
    assert row.title == STORED
