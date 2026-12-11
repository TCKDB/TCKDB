"""A thermo record deposited without its target or its enthalpy reference, from upload to approval.

The deposit is accepted with a warning, the record reads with its gap, approval and mechanism export both leave it
alone, and stating the field makes it approvable.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.species import SpeciesEntry
from app.db.models.thermo import Thermo
from app.services.record_review import get_record_review
from tests.api._thermo_declaration_surfaces import EQUILIBRIUM, FORMATION, post, thermo_block
from tests.api.scientific.test_export_thermo_target_guard import (
    _base_world,
    _messages,
    _package,
    _post,
    _thermo_gaps,
    _written,
)
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs

pytestmark = pytest.mark.usefixtures("backed_deposits")

T = SubmissionRecordType
ROUTE = "uploads/thermo"


class _Case:
    """What differs between the two codes."""

    def __init__(self, code, column, stated_value, payload_kwargs, field):
        self.code, self.column, self.stated_value, self.payload_kwargs, self.field = (
            code,
            column,
            stated_value,
            payload_kwargs,
            field,
        )

    def payload(self, *, stated: bool) -> dict:
        kwargs = dict(self.payload_kwargs)
        if stated:
            kwargs[self.field] = EQUILIBRIUM if self.field == "target" else FORMATION
        return thermo_block(ROUTE, content="nasa", **kwargs)


TARGET = _Case(
    "thermo_target_not_stated",
    "thermodynamic_target_kind",
    "equilibrium_ensemble",
    {"reference": FORMATION},
    "target",
)
ENTHALPY = _Case(
    "thermo_enthalpy_reference_not_stated",
    "enthalpy_reference_kind",
    "formation_298k",
    {"target": EQUILIBRIUM},
    "reference",
)


def _rows(db_session, entry_id: int | None = None) -> list[Thermo]:
    stmt = select(Thermo).order_by(Thermo.id)
    if entry_id is not None:
        stmt = stmt.where(Thermo.species_entry_id == entry_id)
    return list(db_session.scalars(stmt))


def _approve(client, thermo):
    return client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})


def _state_in_the_database(db_session, thermo, case) -> None:
    column = case.column
    cast = "thermo_target_kind" if column == "thermodynamic_target_kind" else "enthalpy_reference_kind"
    db_session.execute(
        text(f"UPDATE thermo SET {column} = CAST(:v AS {cast}) WHERE id = :i"),
        {"v": case.stated_value, "i": thermo.id},
    )
    db_session.expire_all()


@pytest.mark.parametrize("case", [TARGET, ENTHALPY], ids=lambda c: c.code)
def test_an_unstated_declaration_is_warned_read_unapprovable_and_left_out_of_a_mechanism(
    client, db_session, login_as, _api_curator_user, _api_test_user, case
) -> None:
    # Accepted, with the warning, and stored with the column empty.
    warnings = post(client, db_session, ROUTE, case.payload(stated=False))
    assert [w["code"] for w in warnings].count(case.code) == 1
    (thermo,) = _rows(db_session)
    assert getattr(thermo, case.column) is None
    entry = db_session.get(SpeciesEntry, thermo.species_entry_id)
    login_as(_api_curator_user)

    # The record reads with its gap and with the warning on the record.
    search = client.get(f"/api/v1/scientific/thermo/search?inchi_key={entry.species.inchi_key}")
    assert search.status_code == 200, search.text
    (record,) = search.json()["records"]
    assert [gap["code"] for gap in record["thermo"]["review"]["evidence_gaps"]] == [case.code]
    detail = client.get(f"/api/v1/scientific/species-entries/{entry.public_ref}/thermo")
    assert detail.status_code == 200, detail.text
    (block,) = [b for b in detail.json()["record_warnings"] if b["record_ref"] == thermo.public_ref]
    assert [item["code"] for item in block["items"]].count(case.code) == 1

    # Approval is refused until the field is stated, even with the evidence behind the record.
    back_with_outputs(db_session, T.thermo, thermo.id)
    refused = _approve(client, thermo)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "evidence_gaps_open"
    assert refused.json()["context"]["evidence_gaps"] == [case.code]
    db_session.expire_all()
    assert get_record_review(db_session, record_type=T.thermo, record_id=thermo.id).status is RecordReviewStatus.not_reviewed

    # A mechanism export leaves the species out and says why.
    reaction = _base_world(db_session)
    files, manifest = _package(
        _post(client, "chemkin", reaction, entry, min_review_status="not_reviewed")
    )
    assert _written("chemkin", files) == ["C2H4", "C2H6"]
    assert [(g["thermo_ref"], g["reason_code"], g["detail"]) for g in _thermo_gaps(manifest)] == [
        (thermo.public_ref, case.code, _messages()[case.code])
    ]

    # Depositing the record again with the field stated makes a new record, which approves; the first stays gapped.
    login_as(_api_test_user)
    post(client, db_session, ROUTE, case.payload(stated=True))
    login_as(_api_curator_user)
    original, restated = _rows(db_session, entry.id)
    assert original.id == thermo.id and getattr(restated, case.column) is not None
    back_with_outputs(db_session, T.thermo, restated.id)
    approve_required_sources(db_session, T.thermo, restated.id)
    assert _approve(client, restated).status_code == 200
    assert _approve(client, original).status_code == 409

    # Stating the field on the original row itself makes that one approvable too.
    _state_in_the_database(db_session, original, case)
    approve_required_sources(db_session, T.thermo, original.id)
    approved = _approve(client, original)
    assert approved.status_code == 200, approved.text
    db_session.expire_all()
    review = get_record_review(db_session, record_type=T.thermo, record_id=original.id)
    assert (review.status, review.evidence_gaps) == (RecordReviewStatus.approved, [])
