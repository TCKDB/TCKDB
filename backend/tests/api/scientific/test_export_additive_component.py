"""A mechanism export never writes an additive kinetics component as a reaction's rate.

An additive component is one term of a rate that is a sum of records, so on its own it is a partial rate.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from app.db.models.common import KineticsDirection, RecordReviewStatus, SubmissionRecordType
from tests.api.scientific._export_reference_world import build_world
from tests.api.scientific.test_export_never_picks import _approved_thermo
from tests.services.scientific_read._factories import (
    make_additive_component,
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
    set_review,
)

EXPORT = "/api/v1/scientific/export"
FORMATS = pytest.mark.parametrize(("fmt", "mechanism"), [("chemkin", "chem.inp"), ("cantera", "mechanism.yaml")])
#: The A of the complete record (1.2e-12 cm3/molecule/s) and of the component (7.0e-13) as CHEMKIN writes them.
COMPLETE_A, COMPONENT_A = "7.22656891E+11", "4.2154"
GAP_DETAIL = (
    "every qualifying kinetics record is an additive component, one term of a summed rate, not the reaction's "
    "rate: none is written"
)
LEFT_OUT_DETAIL = (
    "1 additive component, terms of a summed rate, was left out: the written rate is the complete record, and the "
    "sum is not written"
)


def _approve(session, kinetics):
    set_review(
        session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id, status=RecordReviewStatus.approved
    )
    return kinetics


def _reaction_entry(session, reactant, product):
    entries = []
    for smiles in (reactant, product):
        entries.append(make_species_entry(session, make_species(session, smiles=smiles, inchi_key=next_inchi_key("AC"))))
        _approved_thermo(session, entries[-1])
    chem = make_chem_reaction(session, reactants=[entries[0].species], products=[entries[1].species])
    return make_reaction_entry(
        session, reaction=chem, reactant_entries=[entries[0]], product_entries=[entries[1]]
    )


def _complete_and_component(session):
    entry = _reaction_entry(session, "C", "CO")
    complete = _approve(session, make_kinetics(session, reaction_entry=entry, direction=KineticsDirection.forward))
    component = _approve(
        session,
        make_additive_component(session, reaction_entry=entry, direction=KineticsDirection.forward, a=7.0e-13),
    )
    return entry, complete, component


def _only_components(session, smiles=("N", "NO")):
    entry = _reaction_entry(session, *smiles)
    first = _approve(
        session,
        make_additive_component(session, reaction_entry=entry, direction=KineticsDirection.forward, a=2.0e-13),
    )
    second = _approve(
        session,
        make_additive_component(
            session,
            reaction_entry=entry,
            determination=first.determination,
            direction=KineticsDirection.forward,
            a=3.0e-13,
        ),
    )
    return entry, first, second


def _writes(fmt, text, kinetics, a):
    """Whether the file holds this record: CHEMKIN prints its A, Cantera names its record in the note."""
    return (a in text) if fmt == "chemkin" else (kinetics.public_ref in text)


def _package(resp, mechanism):
    assert resp.status_code == 200, resp.text
    archive = zipfile.ZipFile(io.BytesIO(resp.content))
    return archive.read(mechanism).decode(), json.loads(archive.read("manifest.json"))


@FORMATS
def test_a_complete_record_is_written_beside_its_additive_component(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    entry, complete, component = _complete_and_component(db_session)
    login_as(_api_curator_user)

    resp = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [entry.public_ref]}})

    text, manifest = _package(resp, mechanism)
    assert resp.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert _writes(fmt, text, complete, COMPLETE_A)
    assert not _writes(fmt, text, component, COMPONENT_A)
    assert not [g for g in manifest["gaps"] if g["kind"] == "kinetics"]
    assert [g for g in manifest["gaps"] if g["kind"] == "kinetics_additive_left_out"] == [
        {
            "kind": "kinetics_additive_left_out",
            "ref": entry.public_ref,
            "detail": LEFT_OUT_DETAIL,
            "reason_code": "additive_component_not_total_rate",
        }
    ]


@FORMATS
def test_a_reaction_with_only_additive_components_is_a_gap_and_writes_no_line(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    kept_entry, complete, _ = _complete_and_component(db_session)
    lone_entry, first, second = _only_components(db_session)
    login_as(_api_curator_user)

    resp = client.post(
        f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [kept_entry.public_ref, lone_entry.public_ref]}}
    )

    text, manifest = _package(resp, mechanism)
    assert resp.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert _writes(fmt, text, complete, COMPLETE_A)
    assert not _writes(fmt, text, first, "1.2044") and not _writes(fmt, text, second, "1.8066")
    assert [g for g in manifest["gaps"] if g["kind"] == "kinetics"] == [
        {
            "kind": "kinetics",
            "ref": lone_entry.public_ref,
            "detail": GAP_DETAIL,
            "reason_code": "additive_component_not_total_rate",
        }
    ]


@FORMATS
def test_naming_an_additive_component_does_not_write_it(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    entry, complete, component = _complete_and_component(db_session)
    login_as(_api_curator_user)

    resp = client.post(
        f"{EXPORT}/{fmt}",
        json={"seed": {"reaction_refs": [entry.public_ref]}, "kinetics_refs": [component.public_ref]},
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "export_ref_unmatched"


def test_the_ndjson_export_still_lists_every_record(client, db_session, login_as, _api_curator_user):
    entry, complete, component = _complete_and_component(db_session)
    login_as(_api_curator_user)

    resp = client.get(f"{EXPORT}/ndjson", params={"reaction_ref": entry.public_ref})

    assert resp.status_code == 200, resp.text
    parsed = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    (reaction,) = [p for p in parsed if p["record_type"] == "reaction"]
    assert sorted(k["kinetics_ref"] for k in reaction["kinetics"]) == sorted([complete.public_ref, component.public_ref])


def test_the_ndjson_export_states_each_kinetics_role(client, db_session, login_as, _api_curator_user):
    from app.db.models.common import KineticsRepresentationRole

    entry, complete, component = _complete_and_component(db_session)
    declared = make_additive_component(
        db_session, reaction_entry=entry, direction=KineticsDirection.forward, a=9.0e-13
    )
    declared.representation_role = KineticsRepresentationRole.complete
    db_session.flush()
    _approve(db_session, declared)
    login_as(_api_curator_user)

    resp = client.get(f"{EXPORT}/ndjson", params={"reaction_ref": entry.public_ref})

    assert resp.status_code == 200, resp.text
    parsed = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    (reaction,) = [p for p in parsed if p["record_type"] == "reaction"]
    roles = {k["kinetics_ref"]: k["representation_role"] for k in reaction["kinetics"]}
    assert roles == {complete.public_ref: None, component.public_ref: "additive_component", declared.public_ref: "complete"}


@FORMATS
def test_a_reference_tier_complete_record_is_still_named_beside_additive_components(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    world = build_world(db_session)
    make_additive_component(
        db_session, reaction_entry=world.r2, direction=KineticsDirection.forward, a=7.0e-13
    )
    login_as(_api_curator_user)

    resp = client.post(
        f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [world.r1.public_ref, world.r2.public_ref]}, "min_review_status": "not_reviewed"}
    )

    _, manifest = _package(resp, mechanism)
    (gap,) = [g for g in manifest["gaps"] if g["kind"] == "kinetics"]
    assert gap["ref"] == world.r2.public_ref
    assert gap["reason_code"] == "only_reference_tier"
    assert "name it in kinetics_refs" in gap["detail"]
    assert gap["detail"].endswith("1 additive component, one term of a summed rate, was also left out.")


LOW = {"min_review_status": "not_reviewed"}
NAME_IT = "name it in kinetics_refs"


def _reference_complete(session, entry):
    return make_kinetics(session, reaction_entry=entry, direction=KineticsDirection.forward, backed=False)


def _reference_component(session, entry, determination=None):
    return make_additive_component(
        session,
        reaction_entry=entry,
        determination=determination,
        direction=KineticsDirection.forward,
        a=7.0e-13,
        backed=False,
    )


def _kinetics_gaps(manifest):
    return [g for g in manifest["gaps"] if g["kind"] == "kinetics"]


@FORMATS
def test_reference_tier_components_alone_are_an_additive_gap_not_a_nameable_record(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    entry = _reaction_entry(db_session, "N", "NO")
    first = _reference_component(db_session, entry)
    _reference_component(db_session, entry, determination=first.determination)
    login_as(_api_curator_user)

    resp = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [entry.public_ref]}, **LOW})

    _, manifest = _package(resp, mechanism)
    assert _kinetics_gaps(manifest) == [
        {"kind": "kinetics", "ref": entry.public_ref, "detail": GAP_DETAIL, "reason_code": "additive_component_not_total_rate"}
    ]
    assert manifest["reference_tier"]["not_shown"] == 0


@FORMATS
def test_reference_tier_components_beside_an_approved_complete_record_are_not_offered(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    entry, complete, _ = _complete_and_component(db_session)
    _reference_component(db_session, entry)
    login_as(_api_curator_user)

    resp = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [entry.public_ref]}, **LOW})

    text, manifest = _package(resp, mechanism)
    assert resp.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert _writes(fmt, text, complete, COMPLETE_A)
    assert not _kinetics_gaps(manifest)
    assert manifest["reference_tier"]["not_shown"] == 0


@FORMATS
def test_a_reference_tier_complete_record_is_still_named_beside_a_reference_tier_component(
    client, db_session, login_as, _api_curator_user, fmt, mechanism
):
    entry = _reaction_entry(db_session, "N", "NO")
    complete = _reference_complete(db_session, entry)
    _reference_component(db_session, entry)
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [entry.public_ref]}, **LOW}

    _, manifest = _package(client.post(f"{EXPORT}/{fmt}", json=body), mechanism)

    (gap,) = _kinetics_gaps(manifest)
    assert gap["reason_code"] == "only_reference_tier" and NAME_IT in gap["detail"]
    assert manifest["reference_tier"]["not_shown"] == 1

    named = client.post(
        f"{EXPORT}/{fmt}", json={**body, "kinetics_refs": [complete.public_ref]}, params={"include_reference": "true"}
    )

    _, manifest = _package(named, mechanism)
    assert not _kinetics_gaps(manifest)
    assert [r["ref"] for r in manifest["reference_records"]] == [complete.public_ref]
    assert manifest["reference_tier"]["not_shown"] == 0
