"""``mrci_level_merge_preflight.py`` prints what the revision would merge, writes nothing, and exits non-zero on a stop."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

import pytest
from sqlalchemy import select, text

from app.db.models.common import CompositeSchemeKind
from app.db.models.composite_scheme import CompositeScheme
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from tests.services.test_mrci_level_merge import _lot, _state, world  # noqa: F401

_SCRIPT = pathlib.Path(__file__).parents[2] / "scripts" / "ops" / "mrci_level_merge_preflight.py"


@pytest.fixture(scope="module")
def preflight():
    spec = importlib.util.spec_from_file_location("mrci_level_merge_preflight", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _SessionProxy:
    """``SessionLocal`` stand-in over the test session: the test transaction is the only one there is."""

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

    def rollback(self):
        return None


def _main(preflight, monkeypatch, db_session, *argv: str) -> int:
    monkeypatch.setattr("app.api.deps.SessionLocal", _SessionProxy(db_session))
    monkeypatch.setattr(sys, "argv", ["mrci_level_merge_preflight.py", *argv])
    return preflight.main()


def test_the_report_lists_what_the_migration_would_merge_and_writes_nothing(preflight, db_session, world):  # noqa: F811
    before = _state(db_session)

    report = preflight.build_report(db_session)

    assert _state(db_session) == before
    assert report["stops"] == []
    assert report["levels_examined"] == 7
    assert len(report["merges"]) == 3 and len(report["rehashed"]) == 2
    assert report["repaired"] == ["calculation", "thermo"]
    assert report["moved"]["calculation.lot_id"] == 3
    assert db_session.scalar(select(LevelOfTheoryMerge.merged_lot_id).limit(1)) is None


def test_the_script_prints_the_merges_and_exits_1(preflight, monkeypatch, db_session, world, capsys):  # noqa: F811
    assert _main(preflight, monkeypatch, db_session) == 1

    out = capsys.readouterr().out
    assert "merges: 3" in out and world["davidson"].public_ref in out and "stops: 0" in out


def test_the_json_report_is_machine_readable(preflight, monkeypatch, db_session, world, capsys):  # noqa: F811
    _main(preflight, monkeypatch, db_session, "--json")

    assert json.loads(capsys.readouterr().out)["levels_examined"] == 7


def test_the_script_exits_2_when_a_group_would_stop_the_upgrade(preflight, monkeypatch, db_session, capsys):
    _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    db_session.add(
        CompositeScheme(
            kind=CompositeSchemeKind.additive,
            name="scheme citing a spelling",
            definition_hash="0" * 64,
            geometry_level_of_theory_id=spelled.id,
        )
    )
    db_session.flush()

    assert _main(preflight, monkeypatch, db_session) == 2

    out = capsys.readouterr().out
    assert "stops: 1" in out and spelled.public_ref in out


def test_the_script_exits_0_when_there_is_nothing_to_merge(preflight, monkeypatch, db_session, capsys):
    _lot(db_session, "MRCI+Davidson", "cc-pvtz")

    assert _main(preflight, monkeypatch, db_session) == 0
    assert "merges: 0" in capsys.readouterr().out


def test_the_script_exits_0_on_an_empty_database(preflight, monkeypatch, db_session):
    assert db_session.scalar(select(LevelOfTheory.id).where(text("method ILIKE 'mrci%'")).limit(1)) is None
    assert _main(preflight, monkeypatch, db_session) == 0


def test_the_report_counts_the_composite_schemes_it_would_reunite_and_writes_nothing(
    preflight, monkeypatch, db_session, capsys
):
    from tests.services.test_mrci_level_merge_schemes import _scheme_over_legacy_levels

    _scheme_over_legacy_levels(db_session)
    schemes = db_session.scalar(text("SELECT count(*) FROM composite_scheme"))

    report = preflight.build_report(db_session)

    assert report["stops"] == [] and report["schemes_reunited"] == 1
    assert db_session.scalar(text("SELECT count(*) FROM composite_scheme")) == schemes
    assert _main(preflight, monkeypatch, db_session) == 1
    assert "composite schemes reunited: 1" in capsys.readouterr().out
