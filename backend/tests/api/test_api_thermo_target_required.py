"""A thermo record must state its thermodynamic target, on every route that creates one."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tckdb_schemas.fragments.identity import SpeciesEntryIdentityPayload

from app.api.error_contract import CodedValueError
from app.db.models.common import EnthalpyReferenceKind, ScientificOriginKind, ThermoTargetKind
from app.db.models.thermo import Thermo
from app.db.models.upload_job import UploadJob
from app.schemas.entities.thermo import ThermoCreate
from app.services.contribution_bundle_export import export_thermo_bundle
from app.services.species_resolution import resolve_species_entry
from app.services.thermo_resolution import persist_thermo
from tests.api.test_api_bundle_thermo_and_scf_provenance import _reaction_bundle, _species_bundle
from tests.services.scientific_read._factories import make_thermo_scalar

EQUILIBRIUM = {"kind": "equilibrium_ensemble"}
HYDROGEN = {"smiles": "[H]", "charge": 0, "multiplicity": 2}
EXAMPLE_BUNDLE = Path(__file__).resolve().parents[3] / "examples" / "bundles" / "thermo-bundle.json"


def _standalone() -> dict:
    """A standalone thermo upload that states everything but its target."""
    return {
        "species_entry": HYDROGEN,
        "scientific_origin": "computed",
        "h298_kj_mol": 217.998,
        "enthalpy_reference_kind": "formation_298k",
    }


def _bundle_thermo() -> dict:
    """A bundle thermo block that states everything but its target."""
    return {"h298_kj_mol": 217.998, "enthalpy_reference_kind": "formation_298k"}


def _species_payload() -> dict:
    return _species_bundle(thermo=_bundle_thermo())


def _reaction_payload() -> dict:
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo()
    return bundle


def _contribution_bundle() -> dict:
    bundle = json.loads(EXAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bundle["records"]["thermo_uploads"][0].pop("thermodynamic_target", None)
    return bundle


ROUTES = {
    "uploads/thermo": _standalone,
    "uploads/computed-species": _species_payload,
    "uploads/computed-reaction": _reaction_payload,
    "jobs/thermo": _standalone,
    "jobs/computed-reaction": _reaction_payload,
    "bundles/dry-run": _contribution_bundle,
    "bundles/submit": _contribution_bundle,
}


def _state_target(route: str, payload: dict, target: dict | None) -> dict:
    """The payload with ``target`` written where the route's thermo block lives."""
    payload = copy.deepcopy(payload)
    if route.endswith("computed-species"):
        block = payload["thermo"]
    elif route.endswith("computed-reaction"):
        block = payload["species"][0]["thermo"]
    elif route.startswith("bundles/"):
        block = payload["records"]["thermo_uploads"][0]
    else:
        block = payload
    block["thermodynamic_target"] = target
    return payload


def _counts(db_session) -> tuple[int, int]:
    return (
        db_session.scalar(select(func.count()).select_from(Thermo)),
        db_session.scalar(select(func.count()).select_from(UploadJob)),
    )


@pytest.mark.parametrize("route", sorted(ROUTES))
@pytest.mark.parametrize("omission", ["absent", "null"])
def test_a_thermo_record_without_a_target_is_refused_on_every_route(client, db_session, route, omission):
    payload = ROUTES[route]()
    if omission == "null":
        payload = _state_target(route, payload, None)

    response = client.post(f"/api/v1/{route}", json=payload)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "thermo_target_required"
    assert body["context"]["field"] == "thermodynamic_target"
    assert "never defaulted or inferred" in response.text
    # Nothing is written and nothing is queued.
    assert _counts(db_session) == (0, 0)


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_the_same_payload_with_a_target_is_accepted(client, db_session, route):
    payload = _state_target(route, ROUTES[route](), EQUILIBRIUM)

    response = client.post(f"/api/v1/{route}", json=payload)

    assert response.status_code in {200, 201, 202}, response.text
    if route.startswith("uploads/") or route == "bundles/submit":
        row = db_session.scalars(select(Thermo)).one()
        assert row.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble


def test_a_payload_built_without_validation_is_refused_by_the_workflow(db_session):
    """``model_construct`` skips the schema, so the workflow rule is what refuses."""
    from app.schemas.workflows.thermo_upload import ThermoUploadRequest
    from app.workflows.thermo import persist_thermo_upload

    valid = ThermoUploadRequest.model_validate({**_standalone(), "thermodynamic_target": EQUILIBRIUM})
    unvalidated = ThermoUploadRequest.model_construct(
        **{**{name: getattr(valid, name) for name in ThermoUploadRequest.model_fields}, "thermodynamic_target": None}
    )

    with pytest.raises(CodedValueError) as refused:
        persist_thermo_upload(db_session, unvalidated)

    assert refused.value.code == "thermo_target_required"
    assert refused.value.context == {"field": "thermodynamic_target"}
    assert db_session.scalar(select(func.count()).select_from(Thermo)) == 0


def test_a_resolved_payload_without_a_target_is_refused_before_the_row_is_written(db_session):
    """The last stop: a caller that never ran a workflow."""
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    create = ThermoCreate(
        species_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        enthalpy_reference_kind=EnthalpyReferenceKind.formation_298k,
        h298_kj_mol=-74.6,
    )

    with pytest.raises(CodedValueError) as refused:
        persist_thermo(db_session, create)

    assert refused.value.code == "thermo_target_required"
    assert refused.value.context == {"field": "thermodynamic_target"}
    assert db_session.scalar(select(func.count()).select_from(Thermo)) == 0


def test_a_stored_row_without_a_target_still_reads_and_is_omitted_from_a_bundle_export(client, db_session):
    """Existing rows are untouched: null reads as not stated, and export names the record it leaves out."""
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
