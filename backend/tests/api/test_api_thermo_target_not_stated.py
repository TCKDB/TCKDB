"""A thermo record that states no thermodynamic target is accepted with a warning, on every route that creates one.

The record is stored with no target and cannot be approved until it states one. A target that contradicts itself is
still refused.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from tckdb_schemas.fragments.identity import SpeciesEntryIdentityPayload

from app.api.error_contract import CodedValueError
from app.db.models.common import EnthalpyReferenceKind, ScientificOriginKind, SubmissionRecordType, ThermoTargetKind
from app.db.models.deposit_warning import DepositWarning
from app.db.models.thermo import Thermo
from app.schemas.entities.thermo import ThermoCreate
from app.services.contribution_bundle_export import export_thermo_bundle
from app.services.species_resolution import resolve_species_entry
from app.services.thermo_declaration_resolution import assert_thermo_declaration_columns
from app.services.thermo_resolution import persist_thermo
from tests.api._thermo_declaration_surfaces import (
    EQUILIBRIUM,
    FORMATION,
    ROUTES,
    STANDALONE_ROUTES,
    post,
    refusal_code,
    thermo_block,
    warning_fields,
)
from tests.services.scientific_read._factories import make_thermo_scalar

pytestmark = pytest.mark.usefixtures("backed_deposits")

NOT_STATED = "thermo_target_not_stated"
HYDROGEN = {"smiles": "[H]", "charge": 0, "multiplicity": 2}


def _thermos(db_session) -> list[Thermo]:
    return list(db_session.scalars(select(Thermo)))


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("omission", ["absent", None], ids=["absent", "null"])
def test_a_thermo_record_without_a_target_is_accepted_with_a_warning(client, db_session, route, omission):
    payload = thermo_block(route, target=omission, reference=FORMATION)

    warnings = post(client, db_session, route, payload)

    assert [w["field"].endswith("thermodynamic_target") for w in warnings if w["code"] == NOT_STATED] == [True]
    assert "thermo_enthalpy_reference_not_stated" not in {w["code"] for w in warnings}
    (warning,) = [w for w in warnings if w["code"] == NOT_STATED]
    assert "never defaulted or inferred" in warning["message"]
    if route == "bundles/dry-run":
        assert _thermos(db_session) == []
        return
    # Nothing is defaulted: the column stays NULL and the read says "not stated".
    (row,) = _thermos(db_session)
    assert row.thermodynamic_target_kind is None
    assert row.target_conformer_group_id is None
    read = client.get(f"/api/v1/scientific/species-entries/{row.species_entry_id}/thermo")
    assert read.status_code == 200, read.text
    assert read.json()["records"][0]["thermodynamic_target"] is None


@pytest.mark.parametrize("route", [r for r in ROUTES if r != "bundles/dry-run"])
def test_the_warning_is_stored_on_the_thermo_record_it_is_about(client, db_session, route):
    post(client, db_session, route, thermo_block(route, reference=FORMATION))

    (row,) = _thermos(db_session)
    (stored,) = db_session.scalars(select(DepositWarning).where(DepositWarning.code == NOT_STATED))
    assert (stored.record_type, stored.record_id) == (SubmissionRecordType.thermo, row.id)
    assert stored.register_entry == 93


@pytest.mark.parametrize("route", ROUTES)
def test_the_same_record_with_a_target_carries_no_warning(client, db_session, route):
    payload = thermo_block(route, target=EQUILIBRIUM, reference=FORMATION)

    warnings = post(client, db_session, route, payload)

    assert warning_fields(warnings, NOT_STATED) == []
    if route != "bundles/dry-run":
        (row,) = _thermos(db_session)
        assert row.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble


#: A target that contradicts itself, or a protocol that cannot be read, with the code each is refused by.
CONTRADICTIONS = {
    "single_conformer_without_group": ({"kind": "single_conformer"}, None, "thermo_target_group_required"),
    "chemkin_format_single_conformer": (
        {"kind": "single_conformer", "conformer_key": "c0", "declared_by": "chemkin_format"},
        None,
        "thermo_declared_by_target_incoherent",
    ),
    "chemkin_format_without_nasa": (
        {"kind": "equilibrium_ensemble", "declared_by": "chemkin_format"},
        None,
        "thermo_declared_by_record_incoherent",
    ),
    "protocol_version_with_no_target": (None, {"version": 2, "recipe": {"name": "g4"}}, "thermo_protocol_version_unsupported"),
}


def _block_of(route: str, payload: dict) -> dict:
    if route == "uploads/computed-species":
        return payload["thermo"]
    if route.endswith("computed-reaction"):
        return payload["species"][0]["thermo"]
    if route.startswith("bundles/"):
        return payload["records"]["thermo_uploads"][0]
    return payload


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", sorted(CONTRADICTIONS))
def test_a_contradictory_declaration_is_still_refused_on_every_route(client, db_session, route, case):
    target, protocol, code = CONTRADICTIONS[case]
    payload = thermo_block(route, target="absent" if target is None else target, reference=FORMATION)
    if protocol is not None:
        _block_of(route, payload)["protocol"] = protocol

    assert refusal_code(client, db_session, route, payload) == code
    assert _thermos(db_session) == []


@pytest.mark.parametrize("route", STANDALONE_ROUTES)
def test_an_ensemble_target_naming_a_group_is_still_refused(client, db_session, route):
    target = {"kind": "equilibrium_ensemble", "conformer_group_ref": "cg_" + "0" * 26}

    payload = thermo_block(route, target=target, reference=FORMATION)

    assert refusal_code(client, db_session, route, payload) == "thermo_target_group_not_allowed"
    assert _thermos(db_session) == []


def test_the_last_stop_accepts_no_target_but_not_a_group_without_one(db_session):
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    columns = {"species_entry_id": entry.id, "protocol_declaration": None}

    assert (
        assert_thermo_declaration_columns(
            db_session, thermodynamic_target_kind=None, target_conformer_group_id=None, **columns
        )
        is None
    )
    with pytest.raises(CodedValueError) as refused:
        assert_thermo_declaration_columns(
            db_session, thermodynamic_target_kind=None, target_conformer_group_id=1, **columns
        )
    assert refused.value.code == "thermo_target_group_not_allowed"


def test_a_resolved_payload_without_a_target_is_stored_with_none(db_session):
    """The last stop before the row is written, for a caller that never ran a workflow."""
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    create = ThermoCreate(
        species_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        enthalpy_reference_kind=EnthalpyReferenceKind.formation_298k,
        h298_kj_mol=-74.6,
    )

    stored = persist_thermo(db_session, create)

    assert stored.thermodynamic_target_kind is None
    assert db_session.scalar(select(func.count()).select_from(Thermo)) == 1


def test_a_stored_row_without_a_target_still_reads_and_is_omitted_from_a_bundle_export(client, db_session):
    """Null reads as not stated, and export names the record it leaves out."""
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    stored = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=None)
    assert stored.thermodynamic_target_kind is None

    read = client.get(f"/api/v1/scientific/species-entries/{entry.id}/thermo")
    assert read.status_code == 200, read.text
    (record,) = read.json()["records"]
    assert record["thermodynamic_target"] is None

    exported = export_thermo_bundle(
        db_session, thermo_ids=[stored.id], title="untargeted", summary="omitted", exporter_label="tester"
    )
    assert exported.bundle is None
    (omission,) = exported.omissions
    assert (omission.action, omission.ref) == ("record_omitted", stored.public_ref)
    assert "states no thermodynamic_target" in omission.detail
