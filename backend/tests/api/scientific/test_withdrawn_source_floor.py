"""Under ``profile=curated`` an approved product record with a rejected or deprecated required source is not listed."""

from __future__ import annotations

import json
import warnings
from contextlib import contextmanager

import pytest
from sqlalchemy import event
from sqlalchemy.exc import SAWarning

from app.db.models.calculation import Calculation
from app.db.models.common import RecordReviewStatus, ScientificOriginKind, ThermoTargetKind
from app.db.models.kinetics import KineticsInterpretationAssignment
from app.db.models.network_pdep import NetworkSolveTransport
from app.db.models.record_review import RecordReview
from tests._approval_sources_world import T, approve, approve_calculations, entry, reaction_world
from tests.services.scientific_read._factories import (
    attach_conformer_selection,
    make_chem_reaction,
    make_conformer_group,
    make_kinetics,
    make_literature,
    make_network,
    make_network_solve,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific"
MARKER = "withdrawn_source"
WITHDRAWN = (RecordReviewStatus.rejected, RecordReviewStatus.deprecated)


@contextmanager
def marked_statements(session, marker=MARKER):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        if marker in statement:
            seen.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", hook)


def _approve_identities(session, *records):
    """Approve the identities a curated read of a product record needs to reach it."""
    for owner in records:
        approve(session, T.species_entry, owner.id)
        approve(session, T.species, owner.species_id)


def _withdrawn_thermo(session, status=RecordReviewStatus.rejected):
    """An approved thermo whose freq calculation was never approved and is now ``status``: ``(thermo, freq)``."""
    owner = entry(session)
    thermo = make_thermo_scalar(session, species_entry=owner)
    (freq_id,) = approve_calculations(session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    approve(session, T.thermo, thermo.id)
    _approve_identities(session, owner)
    set_review(session, record_type=T.calculation, record_id=freq_id, status=status)
    return thermo, session.get(Calculation, freq_id)


def _thermo_url(thermo, profile: str) -> str:
    return f"{BASE}/species-entries/{thermo.species_entry.public_ref}/thermo?profile={profile}"


@pytest.mark.parametrize("status", WITHDRAWN, ids=lambda s: s.value)
def test_curated_list_omits_thermo_with_withdrawn_source(client, db_session, status):
    thermo, freq = _withdrawn_thermo(db_session, status)

    body = client.get(_thermo_url(thermo, "curated")).json()

    assert body["records"] == []
    assert body["pagination"]["total"] == 0
    assert body["review_summary"]["total"] == 0
    assert freq.public_ref not in json.dumps(body)


def test_curated_list_keeps_thermo_whose_sources_are_approved(client, db_session):
    thermo, freq = _withdrawn_thermo(db_session)
    approve(db_session, T.calculation, freq.id)

    body = client.get(_thermo_url(thermo, "curated")).json()

    assert [r["thermo_ref"] for r in body["records"]] == [thermo.public_ref]
    assert body["records"][0]["review"]["rests_on"]["sources_withdrawn"] is False


def test_exploratory_lists_it_with_sources_withdrawn(client, db_session):
    thermo, _ = _withdrawn_thermo(db_session)

    response = client.get(_thermo_url(thermo, "exploratory"))

    (record,) = response.json()["records"]
    assert record["review"]["rests_on"]["sources_withdrawn"] is True
    assert record["review"]["rests_on"]["required"]["rejected"] == 1
    assert response.json()["pagination"]["total"] == 1


def test_curated_thermo_search_omits_it(client, db_session):
    thermo, freq = _withdrawn_thermo(db_session)

    response = client.get(f"{BASE}/thermo/search?species_ref={thermo.species_entry.species.public_ref}&profile=curated")

    assert response.status_code == 200, response.text[:800]
    assert response.json()["records"] == []
    assert freq.public_ref not in response.text


def test_legacy_thermo_list_curated_omits(client, db_session):
    thermo, _ = _withdrawn_thermo(db_session)
    other = make_thermo_scalar(db_session, species_entry=entry(db_session))
    approve_calculations(db_session, T.thermo, other.id)
    approve(db_session, T.thermo, other.id)

    curated = client.get("/api/v1/thermo?profile=curated")
    exploratory = client.get("/api/v1/thermo?profile=exploratory")

    assert curated.status_code == exploratory.status_code == 200, curated.text[:800]
    curated_ids = {item["id"] for item in curated.json()["items"]}
    assert other.id in curated_ids and thermo.id not in curated_ids
    assert thermo.id in {item["id"] for item in exploratory.json()["items"]}


def test_curated_kinetics_list_omits_it(client, db_session):
    reaction_entry, _ts, _tse = reaction_world(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    left = approve_calculations(db_session, T.kinetics, kinetics.id, leave_roles=frozenset({"freq"}))
    approve(db_session, T.kinetics, kinetics.id)
    approve(db_session, T.reaction_entry, reaction_entry.id)
    approve(db_session, T.reaction, reaction_entry.reaction_id)
    for calculation_id in left:
        set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.rejected)
    assert left, "the world has a freq calculation to withdraw"
    url = f"{BASE}/reaction-entries/{reaction_entry.public_ref}/kinetics"

    curated = client.get(f"{url}?profile=curated")
    exploratory = client.get(f"{url}?profile=exploratory")

    assert curated.json()["records"] == []
    assert [r["kinetics_ref"] for r in exploratory.json()["records"]] == [kinetics.public_ref]
    legacy = client.get("/api/v1/kinetics?profile=curated")
    assert kinetics.id not in {item["id"] for item in legacy.json()["items"]}


def _withdrawn_statmech(session):
    owner = entry(session)
    statmech = make_statmech(session, species_entry=owner)
    left = approve_calculations(session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    approve(session, T.statmech, statmech.id)
    _approve_identities(session, owner)
    for calculation_id in left:
        set_review(session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.rejected)
    return statmech, [session.get(Calculation, i) for i in left]


def test_curated_statmech_lists_omit_it_and_detail_serves_it_with_the_flag(client, db_session):
    statmech, calculations = _withdrawn_statmech(db_session)
    assert calculations

    searched = client.get(f"{BASE}/statmech/search?species_entry_ref={statmech.species_entry.public_ref}&profile=curated")
    per_entry = client.get(f"{BASE}/species-entries/{statmech.species_entry.public_ref}/statmech?profile=curated")
    detail = client.get(f"{BASE}/statmech/{statmech.public_ref}?profile=curated")

    for listed in (searched, per_entry):
        assert listed.status_code == 200, listed.text[:800]
        assert listed.json()["records"] == []
        assert listed.json()["pagination"]["total"] == 0
    assert detail.status_code == 200, detail.text[:800]
    rests_on = _review_holder(detail.json()["record"])["review"]["rests_on"]
    assert rests_on["sources_withdrawn"] is True
    assert rests_on["required"]["withheld"] >= 1
    assert rests_on["required"]["rejected"] is None
    assert all(c.public_ref not in detail.text for c in calculations)


def test_curated_transport_list_omits_it(client, db_session):
    owner = entry(db_session)
    transport = make_transport(db_session, species_entry=owner)
    left = approve_calculations(db_session, T.transport, transport.id, leave_roles=frozenset({"full_transport"}))
    approve(db_session, T.transport, transport.id)
    _approve_identities(db_session, owner)
    for calculation_id in left:
        set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.rejected)
    if not left:
        pytest.skip("the transport factory cites no full_transport calculation")

    searched = client.get(f"{BASE}/transport/search?species_entry_ref={owner.public_ref}&profile=curated")
    per_entry = client.get(f"{BASE}/species-entries/{owner.public_ref}/transport?profile=curated")

    assert searched.json()["records"] == [] and per_entry.json()["records"] == []


def test_curated_solve_search_omits_a_solve_with_a_withdrawn_calculation(client, db_session):
    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    assert approve_calculations(db_session, T.network_solve, solve.id) == []
    approve(db_session, T.network_solve, solve.id)
    approve(db_session, T.network, network.id)
    calculation_id = _calculations(db_session, solve)[0]
    set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.deprecated)
    url = f"{BASE}/network-solves/search?network_ref={network.public_ref}"

    curated = client.get(f"{url}&profile=curated")
    exploratory = client.get(f"{url}&profile=exploratory")

    assert curated.json()["records"] == []
    assert len(exploratory.json()["records"]) == 1


def _calculations(session, solve):
    from tests._approval_sources_world import linked_calculations

    return sorted({c for c, _ in linked_calculations(session, T.network_solve, solve.id)})


def test_solve_with_rejected_transport_is_not_withdrawn(client, db_session):
    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    literature = make_literature(db_session, title="Library of transport values")
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("WSX")))
    library = make_transport(
        db_session,
        species_entry=lj_entry,
        scientific_origin=ScientificOriginKind.estimated,
        literature_id=literature.id,
        backed=False,
    )
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=library.id))
    db_session.flush()
    approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.network_solve, solve.id)
    approve(db_session, T.network, network.id)
    set_review(db_session, record_type=T.transport, record_id=library.id, status=RecordReviewStatus.rejected)

    response = client.get(f"{BASE}/network-solves/search?network_ref={network.public_ref}&profile=curated")

    assert response.status_code == 200, response.text[:800]
    (record,) = response.json()["records"]
    assert _review_holder(record)["review"]["rests_on"]["sources_withdrawn"] is False


def _review_holder(record: dict) -> dict:
    return record if "review" in record else next(v for v in record.values() if isinstance(v, dict) and "review" in v)


def test_curated_responses_name_no_withheld_ref(client, db_session):
    thermo, freq = _withdrawn_thermo(db_session)
    statmech, calculations = _withdrawn_statmech(db_session)

    bodies = [
        client.get(_thermo_url(thermo, "curated")).text,
        client.get(f"{BASE}/statmech/{statmech.public_ref}?profile=curated").text,
        client.get(f"{BASE}/statmech/search?species_entry_ref={statmech.species_entry.public_ref}&profile=curated").text,
    ]

    banned = [freq.public_ref, *(c.public_ref for c in calculations)]
    for body in bodies:
        for ref in banned:
            assert ref not in body


def test_floor_costs_one_statement_per_page(client, db_session):
    owner = entry(db_session)
    for _ in range(5):
        thermo = make_thermo_scalar(db_session, species_entry=owner)
        approve_calculations(db_session, T.thermo, thermo.id)
        approve(db_session, T.thermo, thermo.id)
    _approve_identities(db_session, owner)
    url = f"{BASE}/species-entries/{owner.public_ref}/thermo?profile=curated"

    counts = {}
    for limit in (1, 5):
        with marked_statements(db_session) as seen:
            response = client.get(f"{url}&limit={limit}")
        assert response.status_code == 200, response.text[:800]
        assert len(response.json()["records"]) == limit
        counts[limit] = len(seen)

    assert counts[1] == counts[5] == 1


def test_exploratory_runs_no_withdrawn_statement(client, db_session):
    thermo, _ = _withdrawn_thermo(db_session)

    with marked_statements(db_session) as seen:
        client.get(_thermo_url(thermo, "exploratory"))

    assert seen == []


def test_the_review_status_of_a_record_is_not_touched(client, db_session):
    thermo, _ = _withdrawn_thermo(db_session)
    client.get(_thermo_url(thermo, "curated"))

    db_session.expire_all()
    review = db_session.query(RecordReview).filter_by(record_type=T.thermo, record_id=thermo.id).one()
    assert review.status is RecordReviewStatus.approved


def _curated_profile():
    from app.db.models.common import ProfileRecommendation, ReadProfile
    from app.services.scientific_read.profile import ResolvedReadProfile

    return ResolvedReadProfile(profile=ReadProfile.curated, recommendation=ProfileRecommendation.approved_floor_only)


def test_curated_export_selection_leaves_it_out_and_exploratory_keeps_it(db_session):
    from app.db.models.thermo import Thermo
    from app.services.scientific_read.export import select_candidate_ids, streamed_roots
    from app.services.scientific_read.profile import EXPLORATORY

    thermo, _ = _withdrawn_thermo(db_session)
    sound = make_thermo_scalar(db_session, species_entry=thermo.species_entry)
    approve_calculations(db_session, T.thermo, sound.id)
    approve(db_session, T.thermo, sound.id)
    roots = [("thermo", thermo.id), ("thermo", sound.id)]

    def candidates(profile):
        ids, _status = select_candidate_ids(
            db_session,
            model=Thermo,
            parent_column=Thermo.species_entry_id,
            parent_id=thermo.species_entry_id,
            record_type=T.thermo,
            min_review_status=None,
            profile=profile,
        )
        return set(ids)

    curated = _curated_profile()
    assert {i for _kind, i in streamed_roots(db_session, roots, min_review_status=None, profile=curated)} == {sound.id}
    assert candidates(curated) == {sound.id}
    assert {i for _kind, i in streamed_roots(db_session, roots, min_review_status=None, profile=EXPLORATORY)} == {
        thermo.id,
        sound.id,
    }
    assert candidates(EXPLORATORY) == {thermo.id, sound.id}


def test_curated_species_availability_does_not_name_a_withdrawn_thermo(client, db_session):
    thermo, freq = _withdrawn_thermo(db_session)
    url = f"{BASE}/species/search?species_entry_ref={thermo.species_entry.public_ref}&include=thermo"

    curated = client.get(f"{url}&profile=curated")
    exploratory = client.get(f"{url}&profile=exploratory")

    assert curated.status_code == exploratory.status_code == 200, curated.text[:800]
    (curated_entry,) = curated.json()["records"][0]["entries"]
    (exploratory_entry,) = exploratory.json()["records"][0]["entries"]
    assert curated_entry["availability"]["has_thermo"] is False
    assert curated_entry["thermo_summary"]["refs"] == []
    assert thermo.public_ref not in curated.text and freq.public_ref not in curated.text
    assert exploratory_entry["availability"]["has_thermo"] is True
    assert exploratory_entry["thermo_summary"]["refs"] == [thermo.public_ref]


@pytest.mark.parametrize("surface", ["entry-list", "search", "legacy-list"])
def test_the_floor_predicate_raises_no_sqlalchemy_warning(client, db_session, surface):
    """The EXISTS per edge is joined in its own FROM: the cartesian-product linter has nothing to report."""
    thermo, _ = _withdrawn_thermo(db_session)
    urls = {
        "entry-list": _thermo_url(thermo, "curated"),
        "search": f"{BASE}/thermo/search?species_ref={thermo.species_entry.species.public_ref}&profile=curated",
        "legacy-list": "/api/v1/thermo?profile=curated",
    }

    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        response = client.get(urls[surface])

    assert response.status_code == 200, response.text[:800]


def _export_text(client, thermo, profile: str) -> str:
    response = client.get(
        f"{BASE}/export/ndjson",
        params={"species_ref": thermo.species_entry.public_ref, "min_review_status": "not_reviewed", "profile": profile},
    )
    assert response.status_code == 200, response.text[:500]
    return response.text


def test_a_curated_export_drops_a_thermo_with_a_withdrawn_source(client, db_session, login_as, _api_curator_user):
    thermo, freq = _withdrawn_thermo(db_session)
    login_as(_api_curator_user)

    curated = _export_text(client, thermo, "curated")
    exploratory = _export_text(client, thermo, "exploratory")

    assert thermo.public_ref in exploratory, "the record is exported when nothing is floored"
    assert thermo.public_ref not in curated
    assert freq.public_ref not in curated


def test_a_curated_export_keeps_a_thermo_whose_source_is_approved(client, db_session, login_as, _api_curator_user):
    thermo, freq = _withdrawn_thermo(db_session)
    approve(db_session, T.calculation, freq.id)
    login_as(_api_curator_user)

    assert thermo.public_ref in _export_text(client, thermo, "curated")


def _usage_refs(client, owner, profile: str) -> str:
    response = client.get(f"{BASE}/species-entries/{owner.public_ref}/conformer-usage?profile={profile}")
    assert response.status_code == 200, response.text[:500]
    return json.dumps(response.json())


def test_conformer_usage_names_no_thermo_with_a_withdrawn_source(client, db_session):
    owner = entry(db_session)
    group = make_conformer_group(db_session, owner)
    thermo = make_thermo_scalar(db_session, species_entry=owner)
    thermo.thermodynamic_target_kind = ThermoTargetKind.single_conformer
    thermo.target_conformer_group_id = group.id
    left = approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    approve(db_session, T.conformer_group, group.id)
    approve(db_session, T.thermo, thermo.id)
    _approve_identities(db_session, owner)
    assert thermo.public_ref in _usage_refs(client, owner, "curated"), "named while its sources stand"
    for calculation_id in left:
        set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.rejected)
    assert left, "the world has a freq calculation to withdraw"

    assert thermo.public_ref not in _usage_refs(client, owner, "curated")
    assert thermo.public_ref in _usage_refs(client, owner, "exploratory")


def test_conformer_usage_names_no_kinetics_with_a_withdrawn_source(client, db_session):
    owner, other, product = entry(db_session), entry(db_session), entry(db_session)
    reaction = make_chem_reaction(db_session, reactants=[owner.species, other.species], products=[product.species])
    reaction_entry = make_reaction_entry(
        db_session, reaction=reaction, reactant_entries=[owner, other], product_entries=[product]
    )
    group = make_conformer_group(db_session, owner)
    selection = attach_conformer_selection(db_session, conformer_group=group)
    statmech = make_statmech(db_session, species_entry=owner)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    db_session.add(
        KineticsInterpretationAssignment(
            kinetics_id=kinetics.id,
            subject_key="reactant:1",
            role="reactant",
            statmech_id=statmech.id,
            conformer_selection_id=selection.id,
            ensemble_policy="lowest_energy_conformer",
            standard_state_convention="ideal_gas_1_bar",
            degeneracy_interpretation="reaction_path_degeneracy",
        )
    )
    db_session.flush()
    approve_calculations(db_session, T.statmech, statmech.id)
    approve(db_session, T.statmech, statmech.id)
    left = approve_calculations(db_session, T.kinetics, kinetics.id, leave_roles=frozenset({"freq"}))
    approve(db_session, T.conformer_group, group.id)
    approve(db_session, T.kinetics, kinetics.id)
    approve(db_session, T.reaction_entry, reaction_entry.id)
    approve(db_session, T.reaction, reaction_entry.reaction_id)
    _approve_identities(db_session, owner)
    assert kinetics.public_ref in _usage_refs(client, owner, "curated"), "named while its sources stand"
    for calculation_id in left:
        set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=RecordReviewStatus.rejected)
    assert left, "the world has a freq calculation to withdraw"

    assert kinetics.public_ref not in _usage_refs(client, owner, "curated")
    assert kinetics.public_ref in _usage_refs(client, owner, "exploratory")


def test_lookup_thermo_does_not_find_a_thermo_with_a_withdrawn_source(client, db_session):
    thermo, _freq = _withdrawn_thermo(db_session)
    params = {"species_entry_id": thermo.species_entry_id}

    curated = client.get("/api/v1/lookup/thermo", params={**params, "profile": "curated"})
    exploratory = client.get("/api/v1/lookup/thermo", params={**params, "profile": "exploratory"})

    assert curated.status_code == exploratory.status_code == 200, curated.text[:500]
    assert curated.json()["match"]["status"] == "none"
    assert [r for r in curated.json()["results"] if r["resource_type"] == "thermo"] == []
    assert exploratory.json()["match"]["status"] == "exact"
    assert [r["id"] for r in exploratory.json()["results"] if r["resource_type"] == "thermo"] == [thermo.id]


#: The length of the next alkane: each species of a world has a SMILES of its own.
_CHAIN = [0]


def _mechanism_world(session, size: int, on_kinetics=None) -> list[str]:
    """``size`` approved reactions, each with two approved species and one approved kinetics: their reaction entry refs.

    ``on_kinetics(session, kinetics)`` runs before the kinetics is approved."""
    from app.db.models.common import ThermoTargetKind
    from tests.services.scientific_read._factories import attach_thermo_nasa, make_chem_reaction

    refs = []
    for _ in range(size):
        _CHAIN[0] += 1
        species_entries = []
        for smiles in ("C" * _CHAIN[0], "C" * _CHAIN[0] + "O"):
            species = make_species(session, smiles=smiles, inchi_key=next_inchi_key("MECH"))
            owner = make_species_entry(session, species)
            thermo = make_thermo_scalar(session, species_entry=owner)
            thermo.phase = "gas"
            thermo.reference_pressure_bar = 1.01325
            thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
            attach_thermo_nasa(session, thermo=thermo)
            approve_calculations(session, T.thermo, thermo.id)
            approve(session, T.thermo, thermo.id)
            _approve_identities(session, owner)
            species_entries.append(owner)
        reaction = make_chem_reaction(
            session, reactants=[species_entries[0].species], products=[species_entries[1].species]
        )
        reaction_entry = make_reaction_entry(
            session, reaction=reaction, reactant_entries=[species_entries[0]], product_entries=[species_entries[1]]
        )
        kinetics = make_kinetics(session, reaction_entry=reaction_entry, direction="forward")
        if on_kinetics:
            on_kinetics(session, kinetics)
        approve_calculations(session, T.kinetics, kinetics.id)
        approve(session, T.kinetics, kinetics.id)
        approve(session, T.reaction_entry, reaction_entry.id)
        approve(session, T.reaction, reaction_entry.reaction_id)
        refs.append(reaction_entry.public_ref)
    return refs


def test_curated_chemkin_export_costs_the_same_extra_statements_for_any_number_of_records(
    client, db_session, login_as, _api_curator_user
):
    """The floor adds no statement per record: curated minus exploratory is the same for 2 and 10 reactions."""
    login_as(_api_curator_user)
    extra = {}
    for size in (2, 10):
        refs = _mechanism_world(db_session, size)
        body = {"seed": {"reaction_refs": refs}, "min_review_status": "not_reviewed"}
        counts = {}
        for profile in ("curated", "exploratory"):
            assert client.post(f"{BASE}/export/chemkin", params={"profile": profile}, json=body).status_code == 200
            with marked_statements(db_session, "SELECT") as seen:
                response = client.post(f"{BASE}/export/chemkin", params={"profile": profile}, json=body)
            assert response.status_code == 200, response.text[:500]
            counts[profile] = len(seen)
        extra[size] = counts["curated"] - counts["exploratory"]

    assert extra[2] == extra[10], extra


class _OneReaction:
    """One reaction between two species, grown by entries that differ only in their term symbol."""

    def __init__(self, session):
        self.session = session
        self.species = [make_species(session, smiles=smiles, inchi_key=next_inchi_key("ONE")) for smiles in ("CC", "CCO")]
        self.reaction = make_chem_reaction(session, reactants=[self.species[0]], products=[self.species[1]])
        self.count = 0

    def grow(self, size: int, on_kinetics=None) -> None:
        from app.db.models.common import ThermoTargetKind
        from tests.services.scientific_read._factories import attach_thermo_nasa

        for _ in range(size):
            self.count += 1
            entries = [
                make_species_entry(self.session, species, term_symbol=f"S{self.count}") for species in self.species
            ]
            for owner in entries:
                thermo = make_thermo_scalar(self.session, species_entry=owner)
                thermo.phase = "gas"
                thermo.reference_pressure_bar = 1.01325
                thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
                attach_thermo_nasa(self.session, thermo=thermo)
                approve_calculations(self.session, T.thermo, thermo.id)
                approve(self.session, T.thermo, thermo.id)
                _approve_identities(self.session, owner)
            reaction_entry = make_reaction_entry(
                self.session, reaction=self.reaction, reactant_entries=[entries[0]], product_entries=[entries[1]]
            )
            kinetics = make_kinetics(self.session, reaction_entry=reaction_entry, direction="forward")
            if on_kinetics:
                on_kinetics(self.session, kinetics)
            approve_calculations(self.session, T.kinetics, kinetics.id)
            approve(self.session, T.kinetics, kinetics.id)
            approve(self.session, T.reaction_entry, reaction_entry.id)
            approve(self.session, T.reaction, reaction_entry.reaction_id)


def _floor_statements(client, db_session, path: str, params: dict) -> int:
    """Statements the withdrawn-source floor costs on a curated GET of ``path`` (the other curated cost is not its)."""
    for _ in range(2):  # the second read is the measured one
        with marked_statements(db_session) as seen:
            response = client.get(f"{BASE}{path}", params={**params, "profile": "curated", "limit": 100})
        assert response.status_code == 200, response.text[:500]
    assert response.json()["records"], "the search matches something"
    return len(seen)


@pytest.mark.parametrize("path,scope", [("/thermo/search", "species_ref"), ("/kinetics/search", "reaction_ref")])
def test_a_curated_search_costs_the_same_extra_statements_for_any_number_of_entries(
    client, db_session, login_as, _api_curator_user, path, scope
):
    """The floor costs the same statements for 2 and 10 matched entries."""
    login_as(_api_curator_user)
    world = _OneReaction(db_session)
    world.grow(2)
    params = {scope: world.species[0].public_ref if scope == "species_ref" else world.reaction.public_ref}
    small = _floor_statements(client, db_session, path, params)
    world.grow(8)
    large = _floor_statements(client, db_session, path, params)

    assert small == large, {"2 entries": small, "10 entries": large}
