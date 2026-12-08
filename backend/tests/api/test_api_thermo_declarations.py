"""Thermo target and protocol declarations over HTTP: every route that carries thermo.

``/uploads/thermo``, ``/uploads/computed-species`` and ``/uploads/computed-reaction``
each build the row themselves, so each is asserted against the database and
read back through the scientific thermo endpoint. A record that declares
nothing must read ``null`` for both, and a deposit that omits the fields must
keep working exactly as before.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from tckdb_schemas.fragments.identity import SpeciesEntryIdentityPayload

from app.db.models.app_user import AppUser
from app.db.models.calculation import Calculation
from app.db.models.common import AppUserRole, SubmissionRecordType, ThermoTargetKind
from app.db.models.species import ConformerGroup, ConformerObservation
from app.db.models.thermo import Thermo
from app.schemas.workflows.contribution_bundle import ContributionBundle
from app.services.contribution_bundle_export import export_thermo_bundle
from app.services.species_resolution import resolve_species_entry
from app.workflows.contribution_bundle_submit import submit_contribution_bundle
from tests.api.test_api_bundle_thermo_and_scf_provenance import _reaction_bundle, _species_bundle
from tests.services.scientific_read._factories import make_conformer_group

pytestmark = pytest.mark.usefixtures("backed_deposits")

THERMO = "/api/v1/uploads/thermo"
SPECIES = "/api/v1/uploads/computed-species"
REACTION = "/api/v1/uploads/computed-reaction"
HYDROGEN = {"smiles": "[H]", "charge": 0, "multiplicity": 2}
G4_PROTOCOL = {
    "version": 1,
    "recipe": {"name": "g4", "recipe_version": "Curtiss 2007"},
    "formation_reference": {"derivation": "atomization", "reference_data_source": "atct"},
    "thermal_approximation": {"ensemble_representation": "lowest_conformer", "internal_motion": "harmonic"},
    "departures": [],
}
SOFTWARE = {"name": "Gaussian", "version": "16"}
LOT = {"method": "wb97xd", "basis": "def2tzvp"}


EQUILIBRIUM = {"kind": "equilibrium_ensemble"}


def _standalone(**extra) -> dict:
    return {
        "species_entry": HYDROGEN,
        "scientific_origin": "computed",
        "h298_kj_mol": 217.998,
        "enthalpy_reference_kind": "formation_298k",
        "thermodynamic_target": EQUILIBRIUM,
        **extra,
    }


def _bundle_thermo(**extra) -> dict:
    return {
        "h298_kj_mol": 217.998,
        "enthalpy_reference_kind": "formation_298k",
        "thermodynamic_target": EQUILIBRIUM,
        **extra,
    }


def _read(client, species_entry_id: int) -> list[dict]:
    response = client.get(f"/api/v1/scientific/species-entries/{species_entry_id}/thermo")
    assert response.status_code == 200, response.text
    return response.json()["records"]


def _stated(value):
    """What a read states: nulls are "not said", so drop them (and an empty supporting list)."""
    if isinstance(value, dict):
        return {
            k: _stated(v)
            for k, v in value.items()
            if v is not None and not (k == "supporting_calculations" and v == [])
        }
    if isinstance(value, list):
        return [_stated(v) for v in value]
    return value


def _only_thermo(db_session) -> Thermo:
    return db_session.scalars(select(Thermo)).one()


def _code(response, status: int = 422) -> str:
    assert response.status_code == status, response.text
    return response.json()["code"]


# ---------------------------------------------------------------------------
# A deposit that states only its target
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("route", ["thermo", "computed-species", "computed-reaction"])
def test_a_deposit_that_states_only_its_target_reads_a_null_protocol(client, db_session, route):
    if route == "thermo":
        response = client.post(THERMO, json=_standalone())
    elif route == "computed-species":
        response = client.post(SPECIES, json=_species_bundle(thermo=_bundle_thermo()))
    else:
        bundle = _reaction_bundle()
        bundle["species"][0]["thermo"] = _bundle_thermo()
        response = client.post(REACTION, json=bundle)
    assert response.status_code == 201, response.text

    row = _only_thermo(db_session)
    assert (row.thermodynamic_target_kind, row.target_conformer_group_id, row.protocol_declaration) == (
        ThermoTargetKind.equilibrium_ensemble,
        None,
        None,
    )
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"]["kind"] == "equilibrium_ensemble"
    # Present and null: "not stated", never "standard".
    assert "protocol" in record and record["protocol"] is None


# ---------------------------------------------------------------------------
# /uploads/thermo
# ---------------------------------------------------------------------------


def test_standalone_equilibrium_target_and_protocol_round_trip(client, db_session):
    response = client.post(
        THERMO, json=_standalone(thermodynamic_target={"kind": "equilibrium_ensemble"}, protocol=G4_PROTOCOL)
    )
    assert response.status_code == 201, response.text

    row = _only_thermo(db_session)
    assert row.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble
    assert row.protocol_declaration == G4_PROTOCOL
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"] == {"kind": "equilibrium_ensemble", "conformer_group_ref": None, "declared_by": "depositor"}
    assert _stated(record["protocol"]) == G4_PROTOCOL
    # "No departures" is a statement and survives the read; omitted would read null.
    assert record["protocol"]["departures"] == []


def test_standalone_single_conformer_target_reads_back_its_group_ref(client, db_session):
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    group = make_conformer_group(db_session, entry)
    response = client.post(
        THERMO,
        json=_standalone(thermodynamic_target={"kind": "single_conformer", "conformer_group_ref": group.public_ref, "declared_by": "depositor"}),
    )
    assert response.status_code == 201, response.text
    row = _only_thermo(db_session)
    assert row.target_conformer_group_id == group.id
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"] == {"kind": "single_conformer", "conformer_group_ref": group.public_ref, "declared_by": "depositor"}
    # A public ref, never a row id.
    assert str(group.id) != record["thermodynamic_target"]["conformer_group_ref"]


def test_a_group_of_another_species_entry_is_refused_and_nothing_is_stored(client, db_session):
    other = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(smiles="CC", charge=0, multiplicity=1))
    foreign = make_conformer_group(db_session, other)
    response = client.post(
        THERMO,
        json=_standalone(thermodynamic_target={"kind": "single_conformer", "conformer_group_ref": foreign.public_ref}),
    )
    assert _code(response) == "thermo_target_group_owner_mismatch"
    assert response.json()["context"]["field"] == "thermodynamic_target.conformer_group_ref"
    # No ids in a refusal body.
    assert str(foreign.id) not in response.text.replace(foreign.public_ref, "")
    assert db_session.scalars(select(Thermo)).all() == []


@pytest.mark.parametrize(
    "target,code,status",
    [
        ({"kind": "single_conformer"}, "thermo_target_group_required", 422),
        ({"kind": "equilibrium_ensemble", "conformer_group_ref": "cg_" + "a" * 26}, "thermo_target_group_not_allowed", 422),
        ({"kind": "single_conformer", "conformer_group_ref": "cg_" + "a" * 26}, "unknown_conformer_group_ref", 404),
    ],
    ids=["single_without_group", "equilibrium_with_group", "unknown_group"],
)
def test_target_refusals_carry_codes(client, db_session, target, code, status):
    assert _code(client.post(THERMO, json=_standalone(thermodynamic_target=target)), status) == code
    assert db_session.scalars(select(Thermo)).all() == []


def test_a_conformer_key_is_not_accepted_on_the_standalone_route(client):
    response = client.post(
        THERMO, json=_standalone(thermodynamic_target={"kind": "single_conformer", "conformer_key": "c0"})
    )
    assert response.status_code == 422, response.text


def test_unknown_protocol_fields_and_versions_are_refused(client, db_session):
    unknown_field = client.post(THERMO, json=_standalone(protocol={**G4_PROTOCOL, "basis_quality": "high"}))
    assert unknown_field.status_code == 422, unknown_field.text
    unknown_version = client.post(THERMO, json=_standalone(protocol={**G4_PROTOCOL, "version": 2}))
    assert _code(unknown_version) == "thermo_protocol_version_unsupported"
    assert db_session.scalars(select(Thermo)).all() == []


def test_protocol_supporting_calculations_resolve_by_key_and_by_ref(client, db_session):
    first = client.post(
        THERMO,
        json=_standalone(
            calculations=[
                {
                    "key": "opt0",
                    "calculation": {
                        "type": "opt",
                        "software_release": SOFTWARE,
                        "level_of_theory": LOT,
                        "opt_result": {"converged": True},
                    },
                }
            ],
            protocol={"version": 1, "supporting_calculations": [{"calculation_key": "opt0"}]},
        ),
    )
    assert first.status_code == 201, first.text
    calc = db_session.scalars(select(Calculation)).one()
    row = db_session.scalars(select(Thermo)).one()
    assert row.protocol_declaration["supporting_calculations"] == [{"calculation_ref": calc.public_ref}]

    by_ref = client.post(
        THERMO,
        json=_standalone(
            protocol={"version": 1, "supporting_calculations": [{"calculation_ref": calc.public_ref}]}
        ),
    )
    assert by_ref.status_code == 201, by_ref.text

    undeclared = client.post(
        THERMO,
        json=_standalone(protocol={"version": 1, "supporting_calculations": [{"calculation_key": "nope"}]}),
    )
    assert _code(undeclared) == "calculation_key_undeclared"
    missing = client.post(
        THERMO,
        json=_standalone(
            protocol={"version": 1, "supporting_calculations": [{"calculation_ref": "calc_" + "a" * 26}]}
        ),
    )
    assert _code(missing, 404) == "unknown_calculation_ref"


# ---------------------------------------------------------------------------
# /uploads/computed-species
# ---------------------------------------------------------------------------


def test_species_bundle_round_trips_target_by_conformer_key_and_protocol_by_calculation_key(client, db_session):
    thermo = _bundle_thermo(
        thermodynamic_target={"kind": "single_conformer", "conformer_key": "c0"},
        protocol={**G4_PROTOCOL, "supporting_calculations": [{"calculation_key": "opt0"}]},
    )
    response = client.post(SPECIES, json=_species_bundle(thermo=thermo))
    assert response.status_code == 201, response.text

    row = _only_thermo(db_session)
    group = db_session.scalars(select(ConformerGroup).where(ConformerGroup.species_entry_id == row.species_entry_id)).one()
    calc = db_session.scalars(select(Calculation).where(Calculation.species_entry_id == row.species_entry_id)).one()
    assert row.thermodynamic_target_kind is ThermoTargetKind.single_conformer
    assert row.target_conformer_group_id == group.id
    assert row.protocol_declaration == {**G4_PROTOCOL, "supporting_calculations": [{"calculation_ref": calc.public_ref}]}
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"]["conformer_group_ref"] == group.public_ref
    assert record["protocol"]["supporting_calculations"] == [{"calculation_ref": calc.public_ref}]


def test_a_target_named_by_conformer_key_follows_a_basin_merge_made_by_a_later_conformer(client, db_session):
    """c0 (0 degrees) and c1 (36) are two basins; c2 (18) links them, so the younger group is merged into the older.

    The thermo names c1 by key. It must point at the group c1 lives in NOW, not at the one c1 was filed under first.
    """
    from tests.services.test_basin_matching import with_dihedral

    def conformer(key: str, degrees: float) -> dict:
        atoms = with_dihedral("CCCC", "[CH3][CH2][CH2][CH3]", degrees)
        xyz = "\n".join([str(len(atoms)), key] + [f"{s} {x:.6f} {y:.6f} {z:.6f}" for s, x, y, z in atoms])
        return {
            "key": key,
            "geometry": {"xyz_text": xyz},
            "primary_calculation": {
                "key": f"opt_{key}", "type": "opt", "software_release": SOFTWARE, "level_of_theory": LOT,
                "opt_result": {"converged": True},
            },
        }

    bundle = _species_bundle(
        species_entry={"smiles": "CCCC", "charge": 0, "multiplicity": 1},
        conformers=[conformer("c0", 0.0), conformer("c1", 36.0), conformer("c2", 18.0)],
        thermo=_bundle_thermo(thermodynamic_target={"kind": "single_conformer", "conformer_key": "c1"}),
    )
    response = client.post(SPECIES, json=bundle)
    assert response.status_code == 201, response.text

    row = _only_thermo(db_session)
    holding = {o.conformer_group_id for o in db_session.scalars(select(ConformerObservation))}
    assert len(holding) == 1, "the three optimised structures are one basin"
    assert row.target_conformer_group_id == holding.pop()
    groups = db_session.scalars(
        select(ConformerGroup).where(ConformerGroup.species_entry_id == row.species_entry_id).order_by(ConformerGroup.id)
    ).all()
    assert len(groups) == 2 and groups[1].merged_into_conformer_group_id == groups[0].id  # the emptied row is kept
    assert row.target_conformer_group_id == groups[0].id
    # the review of the basin belongs to the group that holds the observations, not to the row the first conformer
    # was filed under before a later one merged it away
    from app.db.models.record_review import RecordReview

    reviewed = set(
        db_session.scalars(
            select(RecordReview.record_id).where(RecordReview.record_type == SubmissionRecordType.conformer_group)
        )
    )
    assert groups[0].id in reviewed and groups[1].id not in reviewed


def test_species_bundle_refuses_a_conformer_or_calculation_nothing_declared(client, db_session):
    bad_conformer = _bundle_thermo(thermodynamic_target={"kind": "single_conformer", "conformer_key": "c9"})
    response = client.post(SPECIES, json=_species_bundle(thermo=bad_conformer))
    assert _code(response) == "conformer_key_undeclared"
    assert response.json()["context"]["declared_keys"] == ["c0"]

    bad_calc = _bundle_thermo(protocol={"version": 1, "supporting_calculations": [{"calculation_key": "nope"}]})
    assert _code(client.post(SPECIES, json=_species_bundle(thermo=bad_calc))) == "calculation_key_undeclared"
    assert db_session.scalars(select(Thermo)).all() == []


def test_a_bundle_refuses_public_refs_where_it_wants_keys(client):
    by_ref = _bundle_thermo(
        thermodynamic_target={"kind": "single_conformer", "conformer_group_ref": "cg_" + "a" * 26}
    )
    assert client.post(SPECIES, json=_species_bundle(thermo=by_ref)).status_code == 422
    calc_ref = _bundle_thermo(
        protocol={"version": 1, "supporting_calculations": [{"calculation_ref": "calc_" + "a" * 26}]}
    )
    assert client.post(SPECIES, json=_species_bundle(thermo=calc_ref)).status_code == 422


def test_species_bundle_equilibrium_with_a_group_is_refused(client):
    bad = _bundle_thermo(thermodynamic_target={"kind": "equilibrium_ensemble", "conformer_key": "c0"})
    assert _code(client.post(SPECIES, json=_species_bundle(thermo=bad))) == "thermo_target_group_not_allowed"


# ---------------------------------------------------------------------------
# /uploads/computed-reaction
# ---------------------------------------------------------------------------


def test_reaction_bundle_round_trips_target_and_protocol(client, db_session):
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo(
        thermodynamic_target={"kind": "single_conformer", "conformer_key": "h-conf"},
        protocol={**G4_PROTOCOL, "supporting_calculations": [{"calculation_key": "h-opt"}, {"calculation_key": "h-sp"}]},
    )
    response = client.post(REACTION, json=bundle)
    assert response.status_code == 201, response.text

    row = db_session.get(Thermo, response.json()["thermo_ids"][0])
    group = db_session.scalars(select(ConformerGroup).where(ConformerGroup.species_entry_id == row.species_entry_id)).one()
    keys = response.json()["calculation_keys"]
    refs = [db_session.get(Calculation, keys[key]).public_ref for key in ("h-opt", "h-sp")]
    assert row.thermodynamic_target_kind is ThermoTargetKind.single_conformer
    assert row.target_conformer_group_id == group.id
    assert row.protocol_declaration["supporting_calculations"] == [{"calculation_ref": ref} for ref in refs]
    assert row.protocol_declaration["recipe"] == {"name": "g4", "recipe_version": "Curtiss 2007"}
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"] == {"kind": "single_conformer", "conformer_group_ref": group.public_ref, "declared_by": "depositor"}


def test_reaction_bundle_a_siblings_conformer_is_out_of_scope(client, db_session):
    """Conformer keys are scoped to the species that declared them."""
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo(
        thermodynamic_target={"kind": "single_conformer", "conformer_key": "h2-conf"}
    )
    response = client.post(REACTION, json=bundle)
    assert _code(response) == "conformer_key_undeclared"
    assert response.json()["context"]["declared_keys"] == ["h-conf"]
    assert db_session.scalars(select(Thermo)).all() == []


def test_reaction_bundle_a_siblings_calculation_is_refused_on_ownership(client, db_session):
    """Calculation keys span the bundle, so the ownership check is the workflow's."""
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo(
        protocol={"version": 1, "supporting_calculations": [{"calculation_key": "h2-opt"}]}
    )
    response = client.post(REACTION, json=bundle)
    assert _code(response) == "thermo_protocol_calculation_owner_mismatch"
    assert db_session.scalars(select(Thermo)).all() == []


def test_reaction_bundle_undeclared_protocol_calculation_is_refused(client):
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo(
        protocol={"version": 1, "supporting_calculations": [{"calculation_key": "nope"}]}
    )
    assert _code(client.post(REACTION, json=bundle)) == "calculation_key_undeclared"


# ---------------------------------------------------------------------------
# Contribution bundles: export then import
# ---------------------------------------------------------------------------


def _import(db_session, bundle: ContributionBundle) -> Thermo:
    reloaded = ContributionBundle.model_validate(bundle.model_dump(mode="json"))
    actor = AppUser(username=f"decl-{uuid4().hex[:10]}", role=AppUserRole.user)
    db_session.add(actor)
    db_session.flush()
    submitted = submit_contribution_bundle(db_session, reloaded, actor=actor)
    [thermo_id] = [r.record_id for r in submitted.records if r.record_type.value == SubmissionRecordType.thermo.value]
    db_session.flush()
    return db_session.get(Thermo, thermo_id)


def test_contribution_bundle_export_then_import_carries_equilibrium_target_and_protocol(client, db_session):
    assert client.post(
        THERMO, json=_standalone(thermodynamic_target={"kind": "equilibrium_ensemble"}, protocol=G4_PROTOCOL)
    ).status_code == 201
    source = _only_thermo(db_session)

    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="declarations", summary="round trip", exporter_label="tester"
    )
    assert exported.omissions == []
    (upload,) = exported.bundle.records.thermo_uploads
    assert upload.thermodynamic_target.kind.value == ThermoTargetKind.equilibrium_ensemble.value
    assert upload.protocol.model_dump(mode="json", exclude_none=True, exclude_defaults=True) == G4_PROTOCOL

    imported = _import(db_session, exported.bundle)
    assert imported.id != source.id
    assert imported.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble
    assert imported.protocol_declaration == G4_PROTOCOL


def test_contribution_bundle_export_omits_a_single_conformer_record(client, db_session):
    """Its group cannot travel and its target is never replaced, so the record is named and left out."""
    entry = resolve_species_entry(db_session, SpeciesEntryIdentityPayload(**HYDROGEN))
    group = make_conformer_group(db_session, entry)
    assert client.post(
        THERMO,
        json=_standalone(
            thermodynamic_target={"kind": "single_conformer", "conformer_group_ref": group.public_ref, "declared_by": "depositor"},
        ),
    ).status_code == 201
    source = _only_thermo(db_session)

    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="portable", summary="record left out", exporter_label="tester"
    )
    assert exported.bundle is None
    (omission,) = exported.omissions
    assert (omission.action, omission.ref) == ("record_omitted", source.public_ref)
    assert "single_conformer" in omission.detail and "never replaced" in omission.detail


def test_contribution_bundle_export_leaves_out_what_a_portable_bundle_cannot_carry(client, db_session):
    assert client.post(
        THERMO,
        json=_standalone(
            calculations=[
                {
                    "key": "opt0",
                    "calculation": {
                        "type": "opt",
                        "software_release": SOFTWARE,
                        "level_of_theory": LOT,
                        "opt_result": {"converged": True},
                    },
                }
            ],
            protocol={**G4_PROTOCOL, "supporting_calculations": [{"calculation_key": "opt0"}]},
        ),
    ).status_code == 201
    source = _only_thermo(db_session)

    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="portable", summary="refs left out", exporter_label="tester"
    )
    (omission,) = exported.omissions
    assert omission.action == "declaration_pruned"
    assert omission.ref == source.public_ref
    assert "supporting calculations" in omission.detail
    (upload,) = exported.bundle.records.thermo_uploads
    assert upload.thermodynamic_target.kind.value == "equilibrium_ensemble"
    assert upload.protocol.supporting_calculations == []
    assert upload.protocol.recipe.name.value == "g4"

    imported = _import(db_session, exported.bundle)
    assert imported.thermodynamic_target_kind is ThermoTargetKind.equilibrium_ensemble
    assert imported.target_conformer_group_id is None
    assert "supporting_calculations" not in imported.protocol_declaration
    assert imported.protocol_declaration["recipe"] == {"name": "g4", "recipe_version": "Curtiss 2007"}


def test_a_stored_row_with_no_target_is_omitted_from_an_export_and_named(client, db_session):
    assert client.post(THERMO, json=_standalone()).status_code == 201
    source = _only_thermo(db_session)
    # A row stored before the target was required.
    source.thermodynamic_target_kind = None
    db_session.flush()
    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="legacy", summary="no target", exporter_label="tester"
    )
    assert exported.bundle is None
    (omission,) = exported.omissions
    assert (omission.action, omission.ref) == ("record_omitted", source.public_ref)
    assert "states no thermodynamic_target" in omission.detail


def test_export_leaves_a_protocol_with_only_calculation_refs_out_entirely(client, db_session):
    assert client.post(
        THERMO,
        json=_standalone(
            calculations=[
                {
                    "key": "opt0",
                    "calculation": {
                        "type": "opt",
                        "software_release": SOFTWARE,
                        "level_of_theory": LOT,
                        "opt_result": {"converged": True},
                    },
                }
            ],
            protocol={"version": 1, "supporting_calculations": [{"calculation_key": "opt0"}]},
        ),
    ).status_code == 201
    source = _only_thermo(db_session)
    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="refs only", summary="nothing portable", exporter_label="tester"
    )
    (omission,) = exported.omissions
    assert omission.action == "declaration_pruned"
    (upload,) = exported.bundle.records.thermo_uploads
    assert upload.protocol is None


# ---------------------------------------------------------------------------
# Observations the groups come from
# ---------------------------------------------------------------------------


def test_the_bundle_target_resolves_to_the_group_of_that_conformers_observation(client, db_session):
    thermo = _bundle_thermo(thermodynamic_target={"kind": "single_conformer", "conformer_key": "c0"})
    response = client.post(SPECIES, json=_species_bundle(thermo=thermo))
    assert response.status_code == 201, response.text
    row = _only_thermo(db_session)
    observation = db_session.scalars(select(ConformerObservation)).one()
    assert row.target_conformer_group_id == observation.conformer_group_id


# ---------------------------------------------------------------------------
# Read resilience
# ---------------------------------------------------------------------------


def test_a_stored_protocol_that_no_longer_validates_does_not_take_the_listing_down(client, db_session, caplog):
    """Written outside the upload path (raw SQL passes the database CHECK): the record is served, marked unreadable."""
    assert client.post(THERMO, json=_standalone(protocol=G4_PROTOCOL)).status_code == 201
    assert client.post(THERMO, json=_standalone(thermodynamic_target={"kind": "equilibrium_ensemble"})).status_code == 201
    broken, healthy = db_session.scalars(select(Thermo).order_by(Thermo.id)).all()
    db_session.execute(
        text("UPDATE thermo SET protocol_declaration = CAST(:p AS jsonb) WHERE id = :id"),
        {"p": '{"version": 1, "recipe": {"name": "g5"}}', "id": broken.id},
    )
    db_session.flush()
    db_session.expire_all()  # the read must see the raw write, not the identity map

    with caplog.at_level("WARNING"):
        records = _read(client, broken.species_entry_id)

    by_ref = {record["thermo_ref"]: record for record in records}
    assert set(by_ref) == {broken.public_ref, healthy.public_ref}
    unreadable = by_ref[broken.public_ref]
    assert unreadable["protocol"] is None and unreadable["protocol_unreadable"] is True
    assert unreadable["h298_kj_mol"] == 217.998  # the rest of the record is still served
    assert by_ref[healthy.public_ref]["protocol_unreadable"] is False
    assert by_ref[healthy.public_ref]["thermodynamic_target"]["kind"] == "equilibrium_ensemble"
    assert broken.public_ref in caplog.text


def test_a_record_with_no_protocol_is_not_marked_unreadable(client, db_session):
    assert client.post(THERMO, json=_standalone()).status_code == 201
    (record,) = _read(client, _only_thermo(db_session).species_entry_id)
    assert record["protocol"] is None and record["protocol_unreadable"] is False


def test_a_listed_recipe_declared_as_other_is_refused_over_http(client, db_session):
    response = client.post(
        THERMO, json=_standalone(protocol={"version": 1, "recipe": {"name": "other", "other_name": "G4(MP2)"}})
    )
    assert _code(response) == "thermo_recipe_name_listed"
    assert response.json()["context"]["recipe_name"] == "g4mp2"
    assert db_session.scalars(select(Thermo)).all() == []


@pytest.mark.parametrize("version", [True, "1", 1.0])
def test_an_inexact_version_is_refused_over_http(client, version):
    response = client.post(THERMO, json=_standalone(protocol={**G4_PROTOCOL, "version": version}))
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# declared_by: chemkin_format
# ---------------------------------------------------------------------------

NASA = {
    "t_low": 300.0, "t_mid": 1000.0, "t_high": 5000.0,
    **{f"a{i}": 1.0 + i / 10 for i in range(1, 8)},
    **{f"b{i}": 2.0 + i / 10 for i in range(1, 8)},
}
CHEMKIN_TARGET = {"kind": "equilibrium_ensemble", "declared_by": "chemkin_format"}


def _chemkin_thermo(**extra) -> dict:
    return {"phase": "gas", "nasa": NASA, **extra}


def _post_chemkin(client, route: str, **thermo_extra):
    thermo = _chemkin_thermo(**thermo_extra)
    if route == "thermo":
        return client.post(THERMO, json=_standalone(**thermo))
    if route == "computed-species":
        return client.post(SPECIES, json=_species_bundle(thermo=_bundle_thermo(**thermo)))
    bundle = _reaction_bundle()
    bundle["species"][0]["thermo"] = _bundle_thermo(**thermo)
    return client.post(REACTION, json=bundle)


@pytest.mark.parametrize("route", ["thermo", "computed-species", "computed-reaction"])
def test_chemkin_format_declared_by_is_stored_and_read_back_on_every_upload_route(client, db_session, route):
    response = _post_chemkin(client, route, thermodynamic_target=CHEMKIN_TARGET)
    assert response.status_code == 201, response.text
    row = _only_thermo(db_session)
    assert row.thermodynamic_target_declared_by.value == "chemkin_format"
    (record,) = _read(client, row.species_entry_id)
    assert record["thermodynamic_target"] == {
        "kind": "equilibrium_ensemble",
        "conformer_group_ref": None,
        "declared_by": "chemkin_format",
    }


def test_chemkin_format_declared_by_survives_a_contribution_bundle_export_and_import(client, db_session):
    assert _post_chemkin(client, "thermo", thermodynamic_target=CHEMKIN_TARGET).status_code == 201
    source = _only_thermo(db_session)
    exported = export_thermo_bundle(
        db_session, thermo_ids=[source.id], title="declared by", summary="round trip", exporter_label="tester"
    )
    (upload,) = exported.bundle.records.thermo_uploads
    assert upload.thermodynamic_target.declared_by.value == "chemkin_format"
    imported = _import(db_session, exported.bundle)
    assert imported.thermodynamic_target_declared_by.value == "chemkin_format"


def test_a_declaration_that_omits_declared_by_is_the_depositors(client, db_session):
    assert client.post(THERMO, json=_standalone(thermodynamic_target={"kind": "equilibrium_ensemble"})).status_code == 201
    assert _only_thermo(db_session).thermodynamic_target_declared_by.value == "depositor"


@pytest.mark.parametrize("route", ["thermo", "computed-species", "computed-reaction"])
@pytest.mark.parametrize(
    "extra, code",
    [
        ({"phase": "liquid"}, "thermo_declared_by_record_incoherent"),
        ({"phase": None}, "thermo_declared_by_record_incoherent"),
        ({"nasa": None}, "thermo_declared_by_record_incoherent"),
    ],
    ids=["liquid", "phase_unknown", "no_nasa"],
)
def test_chemkin_format_needs_a_gas_phase_record_with_a_nasa_block(client, db_session, route, extra, code):
    response = _post_chemkin(client, route, thermodynamic_target=CHEMKIN_TARGET, **extra)
    assert _code(response) == code
    assert db_session.scalars(select(Thermo)).all() == []


@pytest.mark.parametrize("route", ["thermo", "computed-species", "computed-reaction"])
def test_chemkin_format_target_must_be_the_equilibrium_ensemble(client, db_session, route):
    target = {"kind": "single_conformer", "conformer_group_ref": "cg_x", "declared_by": "chemkin_format"}
    if route != "thermo":
        target = {"kind": "single_conformer", "conformer_key": "c0", "declared_by": "chemkin_format"}
    response = _post_chemkin(client, route, thermodynamic_target=target)
    assert _code(response) == "thermo_declared_by_target_incoherent"
    assert db_session.scalars(select(Thermo)).all() == []


def test_the_thermo_entity_read_gives_declared_by_only_with_a_target(client, db_session):
    assert client.post(THERMO, json=_standalone()).status_code == 201
    row = _only_thermo(db_session)
    # A row stored before the target was required.
    row.thermodynamic_target_kind = None
    db_session.flush()
    body = client.get(f"/api/v1/thermo/{row.id}").json()
    assert body["thermodynamic_target_kind"] is None
    assert body["thermodynamic_target_declared_by"] is None

    row.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
    db_session.flush()
    body = client.get(f"/api/v1/thermo/{row.id}").json()
    assert (body["thermodynamic_target_kind"], body["thermodynamic_target_declared_by"]) == (
        "equilibrium_ensemble",
        "depositor",
    )
