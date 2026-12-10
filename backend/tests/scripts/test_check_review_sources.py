"""The read-only count of approved product records whose required sources are not approved."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from sqlalchemy import text

from app.db.models.common import RecordReviewStatus
from tests._approval_sources_world import T, approve_calculations, entry, linked_calculations
from tests.services.scientific_read._factories import make_thermo_scalar, set_review

_SCRIPT = Path(__file__).parents[2] / "scripts" / "check_review_sources.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_review_sources", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _approved_thermo(session, *, freq: RecordReviewStatus | None):
    """An approved thermo whose freq calculation holds ``freq`` (its other calculations are approved)."""
    thermo = make_thermo_scalar(session, species_entry=entry(session))
    left = approve_calculations(session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    if freq is not None:
        for calculation_id in left:
            set_review(session, record_type=T.calculation, record_id=calculation_id, status=freq)
    set_review(session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.approved)
    return thermo, left


def _world(session):
    clean, _ = _approved_thermo(session, freq=RecordReviewStatus.approved)
    missing, (missing_freq,) = _approved_thermo(session, freq=None)
    rejected, (rejected_freq,) = _approved_thermo(session, freq=RecordReviewStatus.rejected)
    reopened, (reopened_freq,) = _approved_thermo(session, freq=RecordReviewStatus.under_review)
    return clean, (missing, missing_freq), (rejected, rejected_freq), (reopened, reopened_freq)


def test_list_counts_a_seeded_world(db_session) -> None:
    module = _load()
    clean, (missing, _), (rejected, _), (reopened, _) = _world(db_session)

    report = module.build_report(db_session)

    thermo = report["by_record_type"]["thermo"]
    assert thermo["approved"] == 4
    assert thermo["with_unapproved_sources"] == 3
    assert thermo["by_source_status"] == {"not_reviewed": 1, "rejected": 1, "under_review": 1}
    assert report["by_record_type"]["statmech"]["with_unapproved_sources"] == 0
    by_ref = {row["record_ref"]: row for row in report["records"]}
    assert set(by_ref) == {missing.public_ref, rejected.public_ref, reopened.public_ref}
    assert clean.public_ref not in by_ref
    for row, status in ((by_ref[missing.public_ref], "not_reviewed"), (by_ref[rejected.public_ref], "rejected")):
        (source,) = row["unapproved_sources"]
        assert (source["record_type"], source["role"], source["review_status"]) == ("calculation", "freq", status)
        assert source["record_ref"].startswith("calc_")
        assert set(source) == {"record_type", "record_ref", "role", "review_status"}


def test_the_report_names_no_row_ids(db_session) -> None:
    module = _load()
    _world(db_session)

    report = module.build_report(db_session)

    def ids(value):
        if isinstance(value, dict):
            return [v for k, v in value.items() if k.endswith("id") and isinstance(v, int)] + [
                i for v in value.values() for i in ids(v)
            ]
        if isinstance(value, list):
            return [i for v in value for i in ids(v)]
        return []

    assert ids(report["records"]) == []


def test_the_report_writes_nothing(db_session) -> None:
    module = _load()
    thermo, (freq,) = _approved_thermo(db_session, freq=RecordReviewStatus.rejected)
    sql = "SELECT count(*), max(id) FROM record_review"
    before = tuple(db_session.execute(text(sql)).one())

    module.build_report(db_session)

    assert tuple(db_session.execute(text(sql)).one()) == before
    assert db_session.scalar(
        text("SELECT status::text FROM record_review WHERE record_type = 'thermo' AND record_id = :i"), {"i": thermo.id}
    ) == "approved"
    assert freq in [c for c, _ in linked_calculations(db_session, T.thermo, thermo.id)]


def test_an_empty_database_reports_nothing(db_session) -> None:
    module = _load()

    report = module.build_report(db_session)

    assert sorted(report["by_record_type"]) == ["kinetics", "network_solve", "statmech", "thermo", "transport"]
    assert all(counts["with_unapproved_sources"] == 0 for counts in report["by_record_type"].values())
    assert report["records"] == []


class _Session:
    """The test session standing in for the script's own: not closed and not rolled back by the script."""

    def __init__(self, session):
        self._session = session

    def __enter__(self):
        return self._session

    def __exit__(self, *exc):
        return False

    def __call__(self):
        return self


def test_main_prints_the_list_and_exits_zero(db_session, monkeypatch, capsys) -> None:
    module = _load()
    rejected = _world(db_session)[2][0]
    monkeypatch.setattr("app.api.deps.SessionLocal", _Session(db_session))

    code = module.main(["--list"])

    out = capsys.readouterr().out
    assert code == 0
    assert "thermo" in out and rejected.public_ref in out and "rejected" in out


def test_main_json_is_the_report(db_session, monkeypatch, capsys) -> None:
    module = _load()
    _world(db_session)
    monkeypatch.setattr("app.api.deps.SessionLocal", _Session(db_session))

    code = module.main(["--json"])

    assert code == 0
    assert json.loads(capsys.readouterr().out)["by_record_type"]["thermo"]["with_unapproved_sources"] == 3
