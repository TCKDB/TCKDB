"""The lookup routes list no reference-tier record and fail closed if a query forgets to."""

from __future__ import annotations

import pytest

from app.api.routes import lookup
from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.scientific_read.ref_guard import ReferenceSubjectShown, ScientificSubjectInReferenceList
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)
from tests.services.scientific_read._reference_world import build_reference_world

KINDS = [("thm", "thermo"), ("sm", "statmech"), ("trn", "transport")]


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_lookup_lists_scientific_records_only(client, db_session, kind, path):
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    body = client.get(f"/api/v1/lookup/{path}?species_entry_id={entry.id}").json()
    ids = {item["id"] for item in body["results"] if item["resource_type"] == path}
    assert world.records[f"{kind}_s"].id in ids
    assert world.records[f"{kind}_r"].id not in ids


def test_a_lookup_that_returns_a_reference_record_fails_closed(db_session):
    """Kills: removing the boundary check in the lookup response builder."""
    import dataclasses

    from app.services.scientific_read import ref_guard
    from app.services.scientific_read.profile import (
        EXPLORATORY,
        reset_current_read_profile,
        set_current_read_profile,
    )

    world = build_reference_world(db_session)
    profile_token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True))
    context_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path="/api/v1/lookup/thermo")
    )
    try:
        shown = lookup.LookupResultItem(
            resource_type="thermo", id=world.records["thm_s"].id, links=lookup.ResourceLink(self="x"), summary={}
        )
        lookup._refuse_reference_results([shown])
        leaked = lookup.LookupResultItem(
            resource_type="thermo", id=world.records["thm_r"].id, links=lookup.ResourceLink(self="x"), summary={}
        )
        with pytest.raises(ReferenceSubjectShown):
            lookup._refuse_reference_results([leaked])
    finally:
        ref_guard.reset_ref_guard_context(context_token)
        reset_current_read_profile(profile_token)


@pytest.fixture
def only_reference(db_session):
    """A species entry and a reaction entry whose only product records are reference tier."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("LKR")))
    records = {
        "thermo": make_thermo_scalar(db_session, species_entry=entry, backed=False),
        "statmech": make_statmech(db_session, species_entry=entry, backed=False),
        "transport": make_transport(db_session, species_entry=entry, backed=False),
    }
    other = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("LKS")))
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[entry.species], products=[other.species]),
        reactant_entries=[entry],
        product_entries=[other],
    )
    records["kinetics"] = make_kinetics(db_session, reaction_entry=reaction, backed=False)
    db_session.flush()
    return {"entry": entry, "reaction": reaction, "records": records}


LOOKUPS = [
    ("thermo", "thermo_none", "species_entry_id"),
    ("statmech", "statmech_none", "species_entry_id"),
    ("transport", "transport_none", "species_entry_id"),
    ("kinetics", "kinetics_none", "reaction_entry_id"),
]
ECHO = {"include_with": "include_reference=true", "counted": "records"}


def _lookup(client, only_reference, path, key, extra=""):
    owner = only_reference["reaction" if key == "reaction_entry_id" else "entry"]
    return client.get(f"/api/v1/lookup/{path}?{key}={owner.id}{extra}")


@pytest.mark.parametrize(("path", "none_code", "key"), LOOKUPS)
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_none_carries_the_reference_count(client, only_reference, path, none_code, key, profile):
    """Kills: a ``*_none`` that hides that reference records exist, or that counts none of them."""
    body = _lookup(client, only_reference, path, key, f"&profile={profile}").json()
    assert none_code in body["match"]["detail_codes"]
    assert body["results"] == []
    assert body["reference_tier"] == {"not_shown": 1, **ECHO}
    detail = " ".join(body["match"]["details"])
    assert "1 reference-tier record" in detail and "include_reference=true" in detail
    assert "reference_results" not in body


@pytest.mark.parametrize(("path", "none_code", "key"), LOOKUPS)
def test_the_switch_returns_reference_results(client, only_reference, path, none_code, key):
    """Kills: the switch that echoes the count and returns nothing, or merges the record into ``results``."""
    body = _lookup(client, only_reference, path, key, "&include_reference=true").json()
    assert none_code in body["match"]["detail_codes"]
    assert body["results"] == []
    (item,) = body["reference_results"]
    assert item["resource_type"] == path and item["tier"] == "reference"
    assert item["id"] == only_reference["records"][path].id
    assert item["reported_as"] in {"computed", "experimental", "estimated", "reported"}
    assert item["evidence_basis"] in {"none", "partial_calculations", "calculations", "calculations_with_outputs"}
    assert body["reference_tier"]["not_shown"] == 1


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_lookup_beside_scientific_records_keeps_them_apart(client, db_session, profile):
    world = build_reference_world(db_session)
    set_review(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=world.records["thm_s"].id,
        status=RecordReviewStatus.approved,
    )
    entry = world.extra["species_entry"]
    body = client.get(f"/api/v1/lookup/thermo?species_entry_id={entry.id}&profile={profile}&include_reference=true").json()
    assert [r["id"] for r in body["results"] if r["resource_type"] == "thermo"] == (
        [world.records["thm_s"].id]
    )
    assert [r["id"] for r in body["reference_results"]] == [world.records["thm_r"].id]
    assert body["reference_tier"]["not_shown"] == 1


def test_the_reference_keys_are_absent_without_the_switch(client, db_session):
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    body = client.get(f"/api/v1/lookup/thermo?species_entry_id={entry.id}").json()
    assert "reference_results" not in body
    assert body["reference_tier"]["not_shown"] == 1


def test_a_lookup_with_a_scientific_record_in_the_reference_results_fails_closed(db_session):
    """Kills: removing the reverse check from the lookup response builder."""
    import dataclasses

    from app.services.scientific_read import ref_guard
    from app.services.scientific_read.profile import EXPLORATORY, reset_current_read_profile, set_current_read_profile

    world = build_reference_world(db_session)
    profile_token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True, include_reference=True))
    context_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path="/api/v1/lookup/thermo")
    )
    try:
        item = lookup.LookupReferenceResultItem(
            resource_type="thermo",
            id=world.records["thm_s"].id,
            links=lookup.ResourceLink(self="x"),
            summary={},
            tier="reference",
            reported_as="computed",
            evidence_basis="calculations_with_outputs",
        )
        with pytest.raises(ScientificSubjectInReferenceList):
            lookup._refuse_scientific_reference_results([item])
    finally:
        ref_guard.reset_ref_guard_context(context_token)
        reset_current_read_profile(profile_token)


@pytest.fixture
def one_shot_reference(db_session):
    """A reaction found by SMILES whose only kinetics record is reference tier."""
    reactant = make_species_entry(db_session, make_species(db_session, smiles="CC"))
    product = make_species_entry(db_session, make_species(db_session, smiles="CCC"))
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant.species], products=[product.species]),
        reactant_entries=[reactant],
        product_entries=[product],
    )
    record = make_kinetics(db_session, reaction_entry=reaction, backed=False)
    db_session.flush()
    return record


def _reaction_kinetics(client, extra=None):
    return client.get(
        "/api/v1/lookup/reaction-kinetics", params={"reactants": "CC", "products": "CCC", **(extra or {})}
    ).json()


def test_reaction_kinetics_none_carries_the_reference_count(client, one_shot_reference):
    """Kills: a one-shot lookup that hides that reference kinetics exist."""
    body = _reaction_kinetics(client)
    assert "kinetics_none" in body["match"]["detail_codes"]
    assert body["reference_tier"] == {"not_shown": 1, **ECHO}
    assert "reference_results" not in body
    assert "include_reference=true" in " ".join(body["match"]["details"])


def test_reaction_kinetics_with_the_switch_returns_reference_results(client, one_shot_reference):
    """Kills: a one-shot lookup that tells the caller to set the switch and then returns nothing under it."""
    body = _reaction_kinetics(client, {"include_reference": "true"})
    assert body["results"] == [] or all(r["resource_type"] != "kinetics" for r in body["results"])
    (item,) = body["reference_results"]
    assert item["resource_type"] == "kinetics" and item["tier"] == "reference"
    assert item["id"] == one_shot_reference.id
    assert item["entry_listed"] is True
    assert "include_reference=true" not in " ".join(body["match"]["details"])


@pytest.mark.parametrize(("path", "none_code", "key"), LOOKUPS)
def test_the_none_detail_does_not_ask_for_a_switch_already_set(client, only_reference, path, none_code, key):
    """Kills: a detail that says to repeat with the switch on a request that already carries it."""
    body = _lookup(client, only_reference, path, key, "&include_reference=true").json()
    detail = " ".join(body["match"]["details"])
    assert "reference_results" in detail and "Repeat" not in detail
