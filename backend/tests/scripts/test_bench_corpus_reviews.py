"""The benchmark corpus writes review rows the database accepts: a basis on every product row, no unbacked approval."""

from __future__ import annotations

import random
import re
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    CalculationType,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
)
from app.services.evidence_basis import PRODUCT_RECORD_TYPES
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    make_calculation,
    make_species,
    make_species_entry,
    make_statmech,
    set_review,
)

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "scripts"))

from bench import build_corpus

from tests.services.scientific_read._factories import bare as bare_factory

make_statmech = bare_factory(make_statmech)


def _rows():
    reviewable = [(name, list(range(1, 201))) for name in ("species_entry", "calculation", "statmech", "thermo", "kinetics", "transport")]
    return build_corpus.plan_review_rows(
        random.Random(7), reviewable, budget=1200, curator_ids=[1, 2], base_time=datetime(2024, 1, 1)
    )


def test_the_product_types_are_the_applications() -> None:
    assert build_corpus.PRODUCT_REVIEW_TYPES == {kind.value for kind in PRODUCT_RECORD_TYPES}


def test_product_rows_carry_a_basis_and_are_never_written_approved() -> None:
    rows, intended = _rows()
    columns = build_corpus.REVIEW_COLUMNS
    assert columns[-2:] == ["evidence_basis", "evidence_gaps"]
    products = [dict(zip(columns, row, strict=True)) for row in rows if row[1] in build_corpus.PRODUCT_REVIEW_TYPES]
    others = [dict(zip(columns, row, strict=True)) for row in rows if row[1] not in build_corpus.PRODUCT_REVIEW_TYPES]

    assert len(products) == 800
    assert {row["evidence_basis"] for row in products} == {"none"}
    assert {tuple(row["evidence_gaps"]) for row in products} == {()}
    assert {row["evidence_gaps"] for row in others} == {None}
    assert "approved" not in {row["status"] for row in products}
    assert {row["evidence_basis"] for row in others} == {None}
    assert "approved" in {row["status"] for row in others}
    # The approvals the mix drew for product rows are handed on, not dropped.
    assert set(intended) == {"statmech", "thermo", "kinetics", "transport"}
    drawn = {(name, record_id) for name, entries in intended.items() for record_id, _ in entries}
    assert len(drawn) > 50
    assert {row["status"] for row in products if (row["record_type"], row["record_id"]) in drawn} == {"not_reviewed"}


def test_only_a_backed_drawn_approval_is_made_and_every_product_row_is_stamped(db_session) -> None:
    curator = AppUser(username="bench-curator", role=AppUserRole.curator)
    db_session.add(curator)
    entry = make_species_entry(db_session, make_species(db_session))
    backed, unbacked, undrawn, blocked = (make_statmech(db_session, species_entry=entry) for _ in range(4))
    calculations: dict[int, list[int]] = {}
    for statmech in (backed, undrawn, blocked):
        for role in ("sp", "freq"):
            calc = make_calculation(db_session, type=CalculationType(role), species_entry_id=entry.id)
            attach_statmech_source_calculation(
                db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole(role)
            )
            attach_artifact(db_session, calculation=calc)
            calculations.setdefault(statmech.id, []).append(calc.id)
    # One source of ``blocked`` was rejected: it cannot be approved, so the approval drawn for ``blocked`` cannot be made.
    set_review(
        db_session, record_type=SubmissionRecordType.calculation, record_id=calculations[blocked.id][0],
        status=RecordReviewStatus.rejected,
    )
    db_session.flush()
    # The rows as the corpus loads them: not reviewed, basis ``none``.
    for statmech in (backed, unbacked, undrawn, blocked):
        db_session.execute(
            text(
                "INSERT INTO record_review (record_type, record_id, status, evidence_basis, evidence_gaps) "
                "VALUES ('statmech', :id, 'not_reviewed', 'none', '{}')"
            ),
            {"id": statmech.id},
        )

    report = build_corpus.stamp_product_reviews(
        db_session,
        {"statmech": [(backed.id, curator.id), (unbacked.id, curator.id), (blocked.id, curator.id)]},
    )

    assert report["statmech"] == {
        "approvals_drawn": 3,
        "approvals_made": 1,
        "approvals_left_out_not_backed": 1,
        "approvals_left_out_sources_not_approvable": 1,
        "sources_approved": 2,
    }
    assert report["thermo"] == {
        "approvals_drawn": 0,
        "approvals_made": 0,
        "approvals_left_out_not_backed": 0,
        "approvals_left_out_sources_not_approvable": 0,
        "sources_approved": 0,
    }
    stored = {
        row.record_id: (row.status, row.evidence_basis)
        for row in db_session.execute(
            text(
                "SELECT record_id, status::text AS status, evidence_basis::text AS evidence_basis FROM record_review "
                "WHERE record_type = 'statmech' AND record_id = ANY(:ids)"
            ),
            {"ids": [backed.id, unbacked.id, undrawn.id, blocked.id]},
        )
    }
    assert stored == {
        backed.id: ("approved", "calculations_with_outputs"),
        unbacked.id: ("not_reviewed", "none"),
        undrawn.id: ("not_reviewed", "calculations_with_outputs"),
        blocked.id: ("not_reviewed", "calculations_with_outputs"),
    }
    calculation_status = {
        row.record_id: row.status
        for row in db_session.execute(
            text(
                "SELECT record_id, status::text AS status FROM record_review WHERE record_type = 'calculation' "
                "AND record_id = ANY(:ids)"
            ),
            {"ids": [c for ids in calculations.values() for c in ids]},
        )
    }
    # The backed record's sources were approved; the left-out record's other source was left as it was.
    assert {calculation_status[c] for c in calculations[backed.id]} == {"approved"}
    assert calculation_status[calculations[blocked.id][0]] == "rejected"
    assert calculation_status.get(calculations[blocked.id][1]) != "approved"
    assert not any(calculation_status.get(c) == "approved" for c in calculations[undrawn.id])


def test_every_copy_into_record_review_names_the_basis_column() -> None:
    """``COPY`` is invisible to the writer scans, so each bulk load of review rows is checked here."""
    found = 0
    for root in ("app", "scripts"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for match in re.finditer(r"COPY\s+record_review\s*\(([^)]*)\)", source):
                found += 1
                assert "evidence_basis" in match.group(1) and "evidence_gaps" in match.group(1), path
            for match in re.finditer(r"_copy\(\s*conn,\s*\"record_review\",\s*([A-Za-z_\[][^,\n]*)", source):
                found += 1
                assert match.group(1).strip() == "REVIEW_COLUMNS", path
    assert found == 1
    assert SubmissionRecordType.statmech.value in build_corpus.PRODUCT_REVIEW_TYPES
