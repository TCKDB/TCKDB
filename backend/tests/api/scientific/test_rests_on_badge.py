"""The rests-on summary on a product record's review badge, on every product read that turns it on."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import event

from app.db.models.calculation import Calculation
from app.db.models.common import RecordReviewStatus, ScientificOriginKind
from app.db.models.network_pdep import NetworkSolveTransport
from tests._approval_sources_world import T, approve, approve_calculations, entry, linked_calculations, reaction_world
from tests.services.scientific_read._factories import (
    make_calculation,
    make_kinetics,
    make_literature,
    make_network,
    make_network_solve,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific"
MARKER = "rests_on_edge"
COUNT_KEYS = {"approved", "under_review", "not_reviewed", "rejected", "deprecated", "withheld"}


@contextmanager
def marked_statements(session):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        if MARKER in statement:
            seen.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", hook)


def _thermo_url(thermo, suffix: str = "") -> str:
    return f"{BASE}/species-entries/{thermo.species_entry.public_ref}/thermo{suffix}"


def _rests_on(response) -> dict:
    assert response.status_code == 200, response.text[:800]
    (record,) = response.json()["records"]
    return record["review"]["rests_on"]


def _thermo_missing_freq(db_session):
    """A thermo whose freq calculation is the one source not reviewed: ``(thermo, freq calculation)``."""
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session))
    (freq_id,) = approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    return thermo, db_session.get(Calculation, freq_id)


def test_thermo_with_unreviewed_freq_reads_one_required_gap(client, db_session):
    thermo, _ = _thermo_missing_freq(db_session)

    rests_on = _rests_on(client.get(_thermo_url(thermo)))

    assert rests_on["not_approved_required"] == 1
    assert rests_on["required"]["not_reviewed"] == 1
    assert rests_on["required"]["approved"] >= 1
    assert rests_on["sources_withdrawn"] is False
    assert set(rests_on["required"]) == COUNT_KEYS
    assert rests_on["required"]["withheld"] == 0


def test_thermo_reads_zero_once_sources_approved(client, db_session):
    thermo, _ = _thermo_missing_freq(db_session)
    approve_calculations(db_session, T.thermo, thermo.id)

    rests_on = _rests_on(client.get(_thermo_url(thermo)))

    assert rests_on["not_approved_required"] == 0
    assert rests_on["required"]["not_reviewed"] == 0


def _withdrawn_world(db_session):
    thermo, freq = _thermo_missing_freq(db_session)
    approve(db_session, T.thermo, thermo.id)
    set_review(db_session, record_type=T.calculation, record_id=freq.id, status=RecordReviewStatus.rejected)
    return thermo, freq


def test_rejected_source_sets_withdrawn_exploratory(client, db_session):
    thermo, _ = _withdrawn_world(db_session)

    rests_on = _rests_on(client.get(_thermo_url(thermo)))

    assert rests_on["required"]["rejected"] == 1
    assert rests_on["required"]["withheld"] == 1
    assert rests_on["sources_withdrawn"] is True
    assert rests_on["not_approved_required"] == 1


def test_curated_shows_withheld_count_and_no_ref(client, db_session):
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    (freq_id,) = approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    approve(db_session, T.statmech, statmech.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)
    freq = db_session.get(Calculation, freq_id)

    response = client.get(f"{BASE}/statmech/{statmech.public_ref}?profile=curated")
    assert response.status_code == 200, response.text[:800]
    rests_on = _review_holder(response.json()["record"])["review"]["rests_on"]

    assert rests_on["required"]["withheld"] == 1
    assert rests_on["required"]["rejected"] is None
    assert rests_on["required"]["deprecated"] is None
    assert rests_on["identities"]["withheld"] == 0
    assert rests_on["sources_withdrawn"] is True
    assert freq.public_ref not in response.text


def test_solve_reference_tier_lj_is_identity_not_gap(client, db_session):
    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    literature = make_literature(db_session, title="Library of transport values")
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("RSO")))
    library = make_transport(
        db_session,
        species_entry=lj_entry,
        scientific_origin=ScientificOriginKind.estimated,
        literature_id=literature.id,
        backed=False,
    )
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=library.id))
    db_session.flush()

    response = client.get(f"{BASE}/network-solves/{solve.public_ref}")
    assert response.status_code == 200, response.text[:800]
    rests_on = _review_holder(response.json()["record"])["review"]["rests_on"]

    calculations = {c for c, _ in linked_calculations(db_session, T.network_solve, solve.id)}
    assert calculations
    assert rests_on["not_approved_required"] == len(calculations)
    assert sum(v or 0 for v in rests_on["required"].values()) == len(calculations)
    assert rests_on["identities"]["not_reviewed"] == 2
    assert library.public_ref not in json.dumps(rests_on)


def test_non_product_reads_have_no_rests_on(client, db_session):
    calculation = make_calculation(db_session, species_entry_id=entry(db_session).id)
    db_session.flush()

    response = client.get(f"{BASE}/calculations/{calculation.public_ref}")

    assert response.status_code == 200, response.text[:800]
    assert response.json()["record"]["calculation"]["review"]["rests_on"] is None


def _page_world(db_session, kind: str):
    """``(url, count)``: a read of ``count`` records of ``kind`` taking ``?limit=``."""
    count = 5
    if kind == "thermo":
        owner = entry(db_session)
        for _ in range(count):
            make_thermo_scalar(db_session, species_entry=owner)
        return f"{BASE}/species-entries/{owner.public_ref}/thermo", count
    if kind == "kinetics":
        reaction_entry, _ts, _tse = reaction_world(db_session)
        for _ in range(count):
            make_kinetics(db_session, reaction_entry=reaction_entry)
        return f"{BASE}/reaction-entries/{reaction_entry.public_ref}/kinetics", count
    if kind == "statmech":
        owner = entry(db_session)
        for _ in range(count):
            make_statmech(db_session, species_entry=owner)
        return f"{BASE}/statmech/search?species_entry_ref={owner.public_ref}", count
    if kind == "species_statmech":
        owner = entry(db_session)
        for _ in range(count):
            make_statmech(db_session, species_entry=owner)
        return f"{BASE}/species-entries/{owner.public_ref}/statmech", count
    if kind == "transport":
        owner = entry(db_session)
        for _ in range(count):
            make_transport(db_session, species_entry=owner)
        return f"{BASE}/transport/search?species_entry_ref={owner.public_ref}", count
    if kind == "species_transport":
        owner = entry(db_session)
        for _ in range(count):
            make_transport(db_session, species_entry=owner)
        return f"{BASE}/species-entries/{owner.public_ref}/transport", count
    network = make_network(db_session)
    for _ in range(count):
        make_network_solve(db_session, network=network)
    return f"{BASE}/network-solves/search?network_ref={network.public_ref}", count


@pytest.mark.parametrize(
    "kind", ["thermo", "kinetics", "statmech", "species_statmech", "transport", "species_transport", "solves"]
)
def test_statement_count_constant_in_page_size(client, db_session, kind):
    url, count = _page_world(db_session, kind)
    joiner = "&" if "?" in url else "?"
    counted = {}
    for limit in (1, count):
        with marked_statements(db_session) as seen:
            response = client.get(f"{url}{joiner}limit={limit}")
        assert response.status_code == 200, response.text[:800]
        records = response.json()["records"]
        assert len(records) == limit
        assert all(r["review"]["rests_on"] is not None for r in (_review_holder(rec) for rec in records))
        counted[limit] = len(seen)
    assert counted[1] == counted[count] == 1


def _review_holder(record: dict) -> dict:
    """The part of a record that carries its review badge: the record itself or its one named block."""
    return record if "review" in record else next(v for v in record.values() if isinstance(v, dict) and "review" in v)


def test_thermo_search_attaches_once_per_page(client, db_session):
    species = make_species(db_session, inchi_key=next_inchi_key("RST"))
    for label in ("A", "B", "C"):
        make_thermo_scalar(db_session, species_entry=make_species_entry(db_session, species, term_symbol=label))

    with marked_statements(db_session) as seen:
        response = client.get(f"{BASE}/thermo/search?species_ref={species.public_ref}")

    assert response.status_code == 200, response.text[:800]
    records = response.json()["records"]
    assert len(records) == 3
    assert all(r["thermo"]["review"]["rests_on"] is not None for r in records)
    assert len(seen) == 1


def test_kinetics_search_attaches_once_per_page(client, db_session):
    first, _, _ = reaction_world(db_session)
    second, _, _ = reaction_world(db_session)
    for reaction_entry in (first, second):
        make_kinetics(db_session, reaction_entry=reaction_entry)

    with marked_statements(db_session) as seen:
        response = client.get(f"{BASE}/kinetics/search?reaction_entry_ref={first.public_ref}")
    assert response.status_code == 200, response.text[:800]
    assert len(seen) == 1


def test_detail_reads_carry_rests_on(client, db_session):
    owner = entry(db_session)
    statmech = make_statmech(db_session, species_entry=owner)
    transport = make_transport(db_session, species_entry=owner)
    solve = make_network_solve(db_session, network=make_network(db_session))

    for url in (
        f"{BASE}/statmech/{statmech.public_ref}",
        f"{BASE}/transport/{transport.public_ref}",
        f"{BASE}/network-solves/{solve.public_ref}",
    ):
        response = client.get(url)
        assert response.status_code == 200, response.text[:800]
        assert _review_holder(response.json()["record"])["review"]["rests_on"] is not None, url


def test_legacy_entity_reads_are_unchanged(client, db_session):
    owner = entry(db_session)
    statmech = make_statmech(db_session, species_entry=owner)
    transport = make_transport(db_session, species_entry=owner)

    for url in (f"/api/v1/statmech/{statmech.id}", f"/api/v1/transport/{transport.id}"):
        with marked_statements(db_session) as seen:
            response = client.get(url)

        assert response.status_code == 200, response.text[:800]
        assert seen == [], url
        assert "rests_on" not in response.text, url


def test_species_entry_badge_has_no_rests_on(client, db_session):
    species = make_species(db_session, inchi_key=next_inchi_key("RSE"))
    make_thermo_scalar(db_session, species_entry=make_species_entry(db_session, species))

    response = client.get(f"{BASE}/thermo/search?species_ref={species.public_ref}")

    assert response.status_code == 200, response.text[:800]
    (record,) = response.json()["records"]
    assert record["species"]["species_entry_review"]["rests_on"] is None
    assert record["thermo"]["review"]["rests_on"] is not None
