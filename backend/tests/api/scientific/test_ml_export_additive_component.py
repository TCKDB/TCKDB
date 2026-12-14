"""The ML reaction export never writes an additive kinetics component as a reaction's rate.

An additive component is one term of a rate that is a sum of records, so on its own it is a partial rate.
"""

from __future__ import annotations

import json

from app.db.models.common import KineticsDirection, RecordReviewStatus, SubmissionRecordType
from app.services.scientific_read.ml_dataset import MLFilters, iter_ml_reactions_ndjson
from tests.api.scientific._export_reference_world import build_world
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

COUNT = "kinetics_additive_components_left_out"


def _approve(session, record_type, record_id):
    set_review(session, record_type=record_type, record_id=record_id, status=RecordReviewStatus.approved)


def _entry(session, reactant="C", product="CO"):
    entries = [
        make_species_entry(session, make_species(session, smiles=s, inchi_key=next_inchi_key("MC")))
        for s in (reactant, product)
    ]
    chem = make_chem_reaction(session, reactants=[entries[0].species], products=[entries[1].species])
    entry = make_reaction_entry(session, reaction=chem, reactant_entries=[entries[0]], product_entries=[entries[1]])
    _approve(session, SubmissionRecordType.reaction_entry, entry.id)
    return entry


def _component(session, entry, *, determination=None, a=7.0e-13):
    k = make_additive_component(
        session, reaction_entry=entry, determination=determination, direction=KineticsDirection.forward, a=a
    )
    _approve(session, SubmissionRecordType.kinetics, k.id)
    return k


def _export(session, entry, **filters):
    lines = [json.loads(x) for x in iter_ml_reactions_ndjson(
        session, reaction_refs=[entry.public_ref], filters=MLFilters(**filters) if filters else None
    )]
    (record,) = [p for p in lines if p["record_type"] == "ml_reaction"]
    (summary,) = [p for p in lines if p["record_type"] == "export_summary"]
    return record, summary


def test_a_component_beside_a_complete_rate_is_left_out_and_counted(db_session):
    entry = _entry(db_session)
    complete = make_kinetics(db_session, reaction_entry=entry, direction=KineticsDirection.forward)
    _approve(db_session, SubmissionRecordType.kinetics, complete.id)
    _component(db_session, entry)

    record, summary = _export(db_session, entry)

    assert [k["kinetics_ref"] for k in record["kinetics"]] == [complete.public_ref]
    assert all("representation_role" in k for k in record["kinetics"])
    assert record["kinetics"][0]["representation_role"] is None
    assert summary["counts"][COUNT] == 1


def test_a_reaction_with_only_components_has_no_rate(db_session):
    entry = _entry(db_session)
    first = _component(db_session, entry, a=2.0e-13)
    _component(db_session, entry, determination=first.determination, a=3.0e-13)

    record, summary = _export(db_session, entry)

    assert record["kinetics"] == []
    assert summary["counts"][COUNT] == 2


def test_a_reference_tier_component_is_counted_as_a_component_not_as_reference_tier(db_session):
    world = build_world(db_session)
    _approve(db_session, SubmissionRecordType.reaction_entry, world.r2.id)
    # r2 holds reference-tier records only, a complete kinetics record among them.
    _, before = _export(db_session, world.r2, min_review_status=RecordReviewStatus.not_reviewed)
    assert before["counts"][COUNT] == 0 and before["reference_tier"]["not_shown"] > 0

    make_additive_component(
        db_session, reaction_entry=world.r2, direction=KineticsDirection.forward, a=7.0e-13, backed=False
    )
    record, after = _export(db_session, world.r2, min_review_status=RecordReviewStatus.not_reviewed)

    assert record["kinetics"] == []
    assert after["counts"][COUNT] == 1
    assert after["reference_tier"] == before["reference_tier"]
