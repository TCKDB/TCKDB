"""A thermo record with enthalpy values and no enthalpy reference is accepted with a warning, on every route.

The record is stored with no reference and cannot be approved until it states one. A declaration that contradicts
itself is still refused.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models.common import EnthalpyReferenceKind, SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.db.models.thermo import Thermo
from tests.api._thermo_declaration_surfaces import (
    CONTENT,
    EQUILIBRIUM,
    FORMATION,
    ROUTES,
    STANDALONE_ONLY,
    STANDALONE_ROUTES,
    post,
    refusal_code,
    thermo_block,
    warning_fields,
)

pytestmark = pytest.mark.usefixtures("backed_deposits")

NOT_STATED = "thermo_enthalpy_reference_not_stated"
ENTHALPY_CONTENT = [name for name in CONTENT if name != "no_enthalpy"]
#: Every pairing of a route with a content its thermo block can carry.
CASES = [
    pytest.param(route, content, id=f"{content}-{route}")
    for route in ROUTES
    for content in ENTHALPY_CONTENT
    if route in STANDALONE_ROUTES or content not in STANDALONE_ONLY
]


def _thermos(db_session) -> list[Thermo]:
    return list(db_session.scalars(select(Thermo)))


@pytest.mark.parametrize("omission", ["absent", None], ids=["absent", "null"])
@pytest.mark.parametrize(("route", "content"), CASES)
def test_enthalpy_values_without_a_reference_are_accepted_with_a_warning(client, db_session, route, content, omission):
    payload = thermo_block(route, target=EQUILIBRIUM, reference=omission, content=content)

    warnings = post(client, db_session, route, payload)

    (field,) = warning_fields(warnings, NOT_STATED)
    assert field.endswith("enthalpy_reference_kind")
    assert "thermo_target_not_stated" not in {w["code"] for w in warnings}
    (warning,) = [w for w in warnings if w["code"] == NOT_STATED]
    assert "never defaulted or inferred" in warning["message"]
    if route == "bundles/dry-run":
        assert _thermos(db_session) == []
        return
    # Nothing is defaulted: the column stays NULL and the read says "not stated".
    (row,) = _thermos(db_session)
    assert row.enthalpy_reference_kind is None
    read = client.get(f"/api/v1/scientific/species-entries/{row.species_entry_id}/thermo")
    assert read.status_code == 200, read.text
    assert read.json()["records"][0]["enthalpy_reference_kind"] is None


@pytest.mark.parametrize("route", [r for r in ROUTES if r != "bundles/dry-run"])
def test_the_warning_is_stored_on_the_thermo_record_it_is_about(client, db_session, route):
    post(client, db_session, route, thermo_block(route, target=EQUILIBRIUM))

    (row,) = _thermos(db_session)
    (stored,) = db_session.scalars(select(DepositWarning).where(DepositWarning.code == NOT_STATED))
    assert (stored.record_type, stored.record_id) == (SubmissionRecordType.thermo, row.id)
    assert stored.register_entry == 94


@pytest.mark.parametrize("route", ROUTES)
def test_a_declared_reference_carries_no_warning(client, db_session, route):
    payload = thermo_block(route, target=EQUILIBRIUM, reference=FORMATION)

    warnings = post(client, db_session, route, payload)

    assert warning_fields(warnings, NOT_STATED) == []
    if route != "bundles/dry-run":
        (row,) = _thermos(db_session)
        assert row.enthalpy_reference_kind is EnthalpyReferenceKind.formation_298k


@pytest.mark.parametrize("route", ROUTES)
def test_a_record_with_no_enthalpy_needs_no_reference(client, db_session, route):
    payload = thermo_block(route, target=EQUILIBRIUM, content="no_enthalpy")

    warnings = post(client, db_session, route, payload)

    assert warning_fields(warnings, NOT_STATED) == []
    if route != "bundles/dry-run":
        (row,) = _thermos(db_session)
        assert row.enthalpy_reference_kind is None and row.h298_kj_mol is None


#: A declaration that contradicts itself, with the code each is refused by.
CONTRADICTIONS = {
    "declaration_without_content": (FORMATION, "no_enthalpy", "enthalpy_declaration_without_content"),
    "quantity_not_storable_here": ("sensible_increment", "h298", "enthalpy_quantity_not_storable_here"),
    "near_miss_spelling": ("FORMATION_298K ", "h298", "enthalpy_reference_kind_unrecognized"),
}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", sorted(CONTRADICTIONS))
def test_a_contradictory_declaration_is_still_refused_on_every_route(client, db_session, route, case):
    reference, content, code = CONTRADICTIONS[case]
    payload = thermo_block(route, target=EQUILIBRIUM, reference=reference, content=content)

    assert refusal_code(client, db_session, route, payload) == code
    assert _thermos(db_session) == []
