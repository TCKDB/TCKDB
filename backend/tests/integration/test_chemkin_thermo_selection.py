"""Thermo imported through the CHEMKIN adapter is selectable and reports who declared its target."""

from __future__ import annotations

from collections import Counter

from app.db.models.common import ThermoDeclarationSource, ThermoTargetKind
from app.db.models.thermo import Thermo
from app.schemas.workflows.thermo_upload import ThermoUploadRequest
from app.workflows.thermo import persist_thermo_upload
from tests.integration.test_chemkin_round_trip_real import FORMIC, _import_payloads

EQUILIBRIUM = {"target": {"kind": "equilibrium_ensemble"}}
NOT_SHOWN_ONE = {"not_shown": 1, "counted": "records", "include_reference": "not_applicable"}


def _select(client, row):
    return client.post(
        f"/api/v1/scientific/species-entries/{row.species_entry.public_ref}/thermo/select", json=EQUILIBRIUM
    )


def test_no_formic_acid_species_selects_its_imported_record(db_session, client):
    """An imported record has no calculations behind it: a selection leaves it out, counts it, and selects nothing."""
    _mech, _resolved, _normalized, built = _import_payloads(FORMIC)
    assert len(built.thermo) == 123

    outcomes: Counter[str] = Counter()
    for payload in built.thermo:
        row = persist_thermo_upload(db_session, ThermoUploadRequest(**payload), review_policy=None)
        assert row.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble
        assert row.thermodynamic_target_declared_by is ThermoDeclarationSource.chemkin_format

        response = _select(client, row)
        assert response.status_code == 200, response.text
        body = response.json()
        outcomes[body["outcome"]] += 1
        assert body["selection"] is None
        assert body["candidates"] == []
        assert row.public_ref not in response.text
        assert body["reference_tier"] == NOT_SHOWN_ONE

        manifest = client.post(
            f"/api/v1/scientific/species-entries/{row.species_entry.public_ref}/thermo/select/manifest", json=EQUILIBRIUM
        )
        assert manifest.status_code == 200, manifest.text
        assert manifest.json()["population"]["reference_tier"] == NOT_SHOWN_ONE

    assert outcomes == {"no_applicable_candidate": 123}


def test_an_imported_record_is_reference_tier_and_its_read_says_the_format_declared_the_target(db_session, client):
    _mech, _resolved, _normalized, built = _import_payloads(FORMIC)
    row = persist_thermo_upload(db_session, ThermoUploadRequest(**built.thermo[0]), review_policy=None)

    listing = client.get(f"/api/v1/scientific/species-entries/{row.species_entry.public_ref}/thermo").json()
    assert listing["records"] == []
    assert listing["request"]["reference_tier"]["not_shown"] == 1

    detail = client.get(f"/api/v1/thermo/{row.id}?include_reference=true")
    assert detail.status_code == 200, detail.text
    assert detail.headers["x-tckdb-record-tier"] == "reference"
    body = detail.json()
    assert (body["thermodynamic_target_kind"], body["thermodynamic_target_declared_by"]) == (
        "equilibrium_ensemble",
        "chemkin_format",
    )


def test_a_payload_without_a_target_is_accepted_and_stores_none(db_session):
    _mech, _resolved, _normalized, built = _import_payloads(FORMIC)
    payload = {k: v for k, v in built.thermo[0].items() if k != "thermodynamic_target"}
    row = persist_thermo_upload(db_session, ThermoUploadRequest(**payload), review_policy=None)
    assert row.thermodynamic_target_kind is None


def test_a_target_that_names_no_source_stores_the_default_source(db_session):
    _mech, _resolved, _normalized, built = _import_payloads(FORMIC)
    payload = {**built.thermo[0], "thermodynamic_target": {"kind": "equilibrium_ensemble"}}
    row = persist_thermo_upload(db_session, ThermoUploadRequest(**payload), review_policy=None)
    assert row.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble
    assert db_session.get(Thermo, row.id).thermodynamic_target_declared_by is ThermoDeclarationSource.depositor
