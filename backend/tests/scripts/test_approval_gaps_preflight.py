"""The read-only count of approved records that carry a named gap or a lower evidence basis."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from tests.services.scientific_read._backing import back_with_outputs, review_basis
from tests.services.scientific_read._factories import (
    _ensure_reviewer,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    set_review,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_thermo_scalar = bare_factory(make_thermo_scalar)

T = SubmissionRecordType
_SCRIPT = Path(__file__).parents[2] / "scripts" / "ops" / "approval_gaps_preflight.py"


def _load():
    spec = importlib.util.spec_from_file_location("approval_gaps_preflight", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _entry(session):
    return make_species_entry(session, make_species(session))


def _approved_thermo(session, *, target: bool, backed: bool):
    """A thermo approved on its output logs; the preflight reads what it carries now, so ``target=False`` and
    ``backed=False`` leave out what an edit outside the API would have taken away."""
    thermo = make_thermo_scalar(session, species_entry=_entry(session))
    back_with_outputs(session, T.thermo, thermo.id)
    if not target:
        session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": thermo.id})
        session.expire_all()
    session.add(
        RecordReview(
            record_type=T.thermo,
            record_id=thermo.id,
            status=RecordReviewStatus.approved,
            reviewed_by=_ensure_reviewer(session),
            reviewed_at=datetime.now(timezone.utc),
            **review_basis(session, T.thermo, thermo.id, backed=False),
        )
    )
    session.flush()
    if not backed:
        session.execute(
            text(
                "DELETE FROM calculation_artifact WHERE calculation_id IN "
                "(SELECT calculation_id FROM thermo_source_calculation WHERE thermo_id = :i)"
            ),
            {"i": thermo.id},
        )
    return thermo


def test_the_report_counts_each_approved_record_once_by_what_it_carries(db_session) -> None:
    module = _load()
    clean = _approved_thermo(db_session, target=True, backed=True)
    gapped = _approved_thermo(db_session, target=False, backed=True)
    lower = _approved_thermo(db_session, target=True, backed=False)
    both = _approved_thermo(db_session, target=False, backed=False)
    unapproved = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    set_review(db_session, record_type=T.thermo, record_id=unapproved.id, status=RecordReviewStatus.under_review)

    report = module.build_report(db_session)

    assert report["by_record_type"]["thermo"] == {
        "approved": 4,
        "with_gaps": 2,
        "with_lower_basis": 2,
        "either": 3,
        "by_gap": {"thermo_target_not_stated": 2},
    }
    assert report["by_record_type"]["statmech"]["approved"] == 0
    assert {(row["record_ref"], row["evidence_basis"], tuple(row["evidence_gaps"])) for row in report["records"]} == {
        (gapped.public_ref, "calculations_with_outputs", ("thermo_target_not_stated",)),
        (lower.public_ref, "calculations", ()),
        (both.public_ref, "calculations", ("thermo_target_not_stated",)),
    }
    assert clean.public_ref not in {row["record_ref"] for row in report["records"]}


def test_the_report_writes_nothing(db_session) -> None:
    module = _load()
    gapped = _approved_thermo(db_session, target=False, backed=True)
    before = db_session.execute(
        text("SELECT status::text, evidence_basis::text, evidence_gaps FROM record_review WHERE record_id = :i"),
        {"i": gapped.id},
    ).one()
    db_session.execute(text("UPDATE record_review SET evidence_gaps = '{}' WHERE record_id = :i"), {"i": gapped.id})

    module.build_report(db_session)

    after = db_session.execute(
        text("SELECT status::text, evidence_basis::text, evidence_gaps FROM record_review WHERE record_id = :i"),
        {"i": gapped.id},
    ).one()
    assert before.status == after.status == "approved"
    assert after.evidence_gaps == []


def test_an_empty_database_reports_nothing_and_exits_zero(db_session) -> None:
    module = _load()

    report = module.build_report(db_session)

    assert all(counts["either"] == 0 for counts in report["by_record_type"].values())
    assert sorted(report["by_record_type"]) == ["kinetics", "network_solve", "statmech", "thermo", "transport"]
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


def test_the_command_exits_one_and_names_an_approved_record_with_a_gap(db_session, monkeypatch, capsys) -> None:
    module = _load()
    gapped = _approved_thermo(db_session, target=False, backed=True)
    monkeypatch.setattr("app.api.deps.SessionLocal", _Session(db_session))

    code = module.main(["--list"])

    out = capsys.readouterr().out
    assert code == 1
    assert "thermo: approved 1, with gaps 1, with a lower basis 0, either 1" in out
    assert "  thermo_target_not_stated: 1" in out
    assert f"thermo {gapped.public_ref}: basis calculations_with_outputs, gaps thermo_target_not_stated" in out


def test_the_command_exits_zero_on_a_database_with_nothing_to_count(db_session, monkeypatch, capsys) -> None:
    module = _load()
    _approved_thermo(db_session, target=True, backed=True)
    monkeypatch.setattr("app.api.deps.SessionLocal", _Session(db_session))

    code = module.main([])

    assert code == 0
    assert "standing selections in draft releases with a gap: 0" in capsys.readouterr().out
