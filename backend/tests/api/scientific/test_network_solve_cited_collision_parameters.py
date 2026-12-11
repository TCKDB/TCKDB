"""A network solve's read lists every collision (Lennard-Jones) record it cites, reference tier or not.

The records are inputs the solve was run with, like its level of theory; they are not results offered on their own. The
reference-tier wall still applies to the transport record's own reads.
"""

from __future__ import annotations

import pytest

from app.db.models.common import (
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.network_pdep import NetworkSolveTransport
from tests.services.scientific_read._factories import (
    make_literature,
    make_network,
    make_network_solve,
    make_species,
    make_species_entry,
    make_transport,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific"
SOLVES = f"{BASE}/network-solves"
INCLUDE = "include=collision_parameters"


class World:
    """One solve citing a library value (reference tier) and a computed value (calculation-backed)."""


def _world(
    db_session, *, reference: bool = True, computed: bool = True, reference_review: bool | None = False
) -> World:
    w = World()
    network = make_network(db_session)
    w.solve = make_network_solve(db_session, network=network)
    w.literature = make_literature(db_session, title="Library of transport values")
    w.reference_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CPR")))
    w.computed_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CPC")))
    w.reference = w.computed = None
    if reference:
        w.reference = make_transport(
            db_session,
            species_entry=w.reference_entry,
            scientific_origin=ScientificOriginKind.estimated,
            sigma_angstrom=4.1,
            epsilon_over_k_k=250.0,
            literature_id=w.literature.id,
            note="taken from the library table",
            backed=reference_review,
        )
        db_session.add(
            NetworkSolveTransport(
                solve_id=w.solve.id, species_entry_id=w.reference_entry.id, transport_id=w.reference.id
            )
        )
    if computed:
        w.computed = make_transport(
            db_session,
            species_entry=w.computed_entry,
            scientific_origin=ScientificOriginKind.computed,
            sigma_angstrom=3.3,
            epsilon_over_k_k=90.0,
            note="from a calculation",
        )
        db_session.add(
            NetworkSolveTransport(solve_id=w.solve.id, species_entry_id=w.computed_entry.id, transport_id=w.computed.id)
        )
    db_session.flush()
    return w


def _approve_solve(db_session, w: World) -> None:
    set_review(
        db_session,
        record_type=SubmissionRecordType.network_solve,
        record_id=w.solve.id,
        status=RecordReviewStatus.approved,
    )


def _served(client, w: World, *, search: bool, query: str = "", profile: str = "exploratory") -> dict:
    extra = f"&{query}" if query else ""
    if search:
        response = client.get(
            f"{SOLVES}/search?network_solve_ref={w.solve.public_ref}&{INCLUDE}&profile={profile}{extra}"
        )
        assert response.status_code == 200, response.text[:800]
        (record,) = response.json()["records"]
        return {"record": record, "text": response.text, "body": response.json()}
    response = client.get(f"{SOLVES}/{w.solve.public_ref}?{INCLUDE}&profile={profile}{extra}")
    assert response.status_code == 200, response.text[:800]
    return {"record": response.json()["record"], "text": response.text, "body": response.json()}


SEARCH = pytest.mark.parametrize("search", [False, True], ids=["detail", "search"])
PROFILE = pytest.mark.parametrize("profile", ["exploratory", "curated"])


@SEARCH
@PROFILE
def test_the_solve_lists_a_reference_tier_record_it_cites_and_marks_its_tier(client, db_session, search, profile):
    w = _world(db_session)
    _approve_solve(db_session, w)
    record = _served(client, w, search=search, profile=profile)["record"]

    assert record["available_sections"]["has_collision_parameters"] is True
    rows = {row["transport_ref"]: row for row in record["collision_parameters"]}
    assert set(rows) == {w.reference.public_ref, w.computed.public_ref}

    reference = rows[w.reference.public_ref]
    assert reference["tier"] == "reference"
    assert reference["species_entry_ref"] == w.reference_entry.public_ref
    assert (reference["sigma_angstrom"], reference["epsilon_over_k_k"]) == (4.1, 250.0)
    assert reference["scientific_origin"] == "estimated"
    assert reference["note"] == "taken from the library table"
    assert reference["literature"]["literature_ref"] == w.literature.public_ref

    computed = rows[w.computed.public_ref]
    assert computed["tier"] == "scientific"
    assert computed["scientific_origin"] == "computed"
    assert computed["literature"] is None


@SEARCH
def test_a_solve_citing_only_reference_tier_records_still_has_collision_parameters(client, db_session, search):
    w = _world(db_session, computed=False)
    record = _served(client, w, search=search)["record"]
    assert record["available_sections"]["has_collision_parameters"] is True
    assert [row["transport_ref"] for row in record["collision_parameters"]] == [w.reference.public_ref]
    assert record["collision_parameters"][0]["tier"] == "reference"


@SEARCH
def test_the_switch_changes_nothing_about_the_cited_records(client, db_session, search):
    w = _world(db_session)
    plain = _served(client, w, search=search)["record"]["collision_parameters"]
    with_switch = _served(client, w, search=search, query="include_reference=true")["record"]["collision_parameters"]
    assert plain == with_switch
    assert len(plain) == 2


@SEARCH
def test_the_cited_inputs_are_not_counted_as_hidden_records(client, db_session, search):
    w = _world(db_session)
    served = _served(client, w, search=search)
    echo = served["body"]["request"].get("reference_tier")
    assert not echo or echo["not_shown"] == 0


@SEARCH
def test_without_the_section_requested_the_flag_still_reflects_every_cited_record(client, db_session, search):
    w = _world(db_session, computed=False)
    base = f"{SOLVES}/search?network_solve_ref={w.solve.public_ref}" if search else f"{SOLVES}/{w.solve.public_ref}"
    body = client.get(base).json()
    record = body["records"][0] if search else body["record"]
    assert record["available_sections"]["has_collision_parameters"] is True
    assert record.get("collision_parameters") is None


# ---------------------------------------------------------------------------
# The wall elsewhere is unchanged
# ---------------------------------------------------------------------------


def test_the_transport_record_itself_is_still_a_reference_tier_404_without_the_switch(client, db_session):
    w = _world(db_session)
    _served(client, w, search=False)  # the solve cites it, and that changes nothing below
    response = client.get(f"{BASE}/transport/{w.reference.public_ref}")
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == "record_is_reference_tier"
    assert body["context"]["include_with"] == "include_reference=true"

    served = client.get(f"{BASE}/transport/{w.reference.public_ref}?include_reference=true")
    assert served.status_code == 200
    assert served.json()["record"] is None
    assert w.reference.public_ref in str(served.json()["reference_record"])


def test_transport_search_still_leaves_the_reference_tier_record_out(client, db_session):
    w = _world(db_session)
    body = client.get(f"{BASE}/transport/search?species_entry_ref={w.reference_entry.public_ref}").json()
    assert body["records"] == []
    assert w.reference.public_ref not in str(body["records"])
    listed = client.get(f"{BASE}/transport/search?species_entry_ref={w.computed_entry.public_ref}").json()["records"]
    assert [r["transport"]["transport_ref"] for r in listed] == [w.computed.public_ref]


# ---------------------------------------------------------------------------
# Hidden records stay hidden
# ---------------------------------------------------------------------------


@SEARCH
@pytest.mark.parametrize("kind", ["reference", "computed"])
@pytest.mark.parametrize(
    "statuses",
    [(RecordReviewStatus.rejected,), (RecordReviewStatus.deprecated,)],
    ids=["rejected", "deprecated"],
)
def test_a_cited_record_that_was_rejected_or_deprecated_is_not_leaked_under_curated(
    client, db_session, search, kind, statuses
):
    w = _world(db_session)
    _approve_solve(db_session, w)
    hidden = getattr(w, kind)
    kept = w.computed if kind == "reference" else w.reference
    for status in statuses:
        set_review(db_session, record_type=SubmissionRecordType.transport, record_id=hidden.id, status=status)

    exploratory = _served(client, w, search=search)["record"]
    rows = {row["transport_ref"]: row for row in exploratory["collision_parameters"]}
    assert set(rows) == {w.reference.public_ref, w.computed.public_ref}
    # Hiding must not change the tier: the reference record stays reference tier once hidden.
    assert rows[w.reference.public_ref]["tier"] == "reference"
    assert rows[w.computed.public_ref]["tier"] == "scientific"

    served = _served(client, w, search=search, profile="curated")
    assert [row["transport_ref"] for row in served["record"]["collision_parameters"]] == [kept.public_ref]
    assert hidden.public_ref not in served["text"]
    assert served["record"]["available_sections"]["has_collision_parameters"] is True


@SEARCH
@pytest.mark.parametrize("status", [RecordReviewStatus.rejected, RecordReviewStatus.deprecated])
def test_a_solve_whose_only_cited_record_is_hidden_reads_empty_under_curated(client, db_session, search, status):
    w = _world(db_session, computed=False)
    _approve_solve(db_session, w)
    set_review(
        db_session,
        record_type=SubmissionRecordType.transport,
        record_id=w.reference.id,
        status=status,
    )
    served = _served(client, w, search=search, profile="curated")
    assert served["record"]["collision_parameters"] == []
    assert served["record"]["available_sections"]["has_collision_parameters"] is False
    assert w.reference.public_ref not in served["text"]


@SEARCH
def test_a_cited_record_with_no_review_row_is_listed_as_reference_tier_without_naming_a_basis(
    client, db_session, search
):
    w = _world(db_session, computed=False, reference_review=None)

    (row,) = _served(client, w, search=search)["record"]["collision_parameters"]
    assert row["tier"] == "reference"
    assert "evidence_basis" not in row
