"""Species browse leaves out entries that hold no data, and says how many.

A bare entry is a species entry with no calculation, no conformer group and no thermo, statmech or transport record of
any tier. Naming it in a reaction is not data. Browse leaves it out unless ``include_without_data=true``;
``request.without_data`` counts what was left out. Lookup by identifier is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from sqlalchemy import event

from app.db.models.common import (
    CalculationType,
    RecordReviewStatus,
    SpeciesEntryStateKind,
    StationaryPointKind,
    SubmissionRecordType,
)
from tests.api.scientific._reference_routes import BASE
from tests.services.scientific_read._factories import (
    make_calculation,
    make_chem_reaction,
    make_conformer_group,
    make_lot,
    make_reaction_entry,
    make_software_release,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    make_workflow_tool_release,
    next_inchi_key,
    set_review,
)

BROWSE = f"{BASE}/species/browse"
PROFILES = ["exploratory", "curated"]
ECHO_TAIL = {"include_with": "include_without_data=true", "counted": "entries"}


def _entries_of(body: dict, key: str = "records") -> dict[str, dict]:
    return {entry["species_entry_ref"]: entry for record in body[key] for entry in record["entries"]}


def _review(session, entry, status: RecordReviewStatus = RecordReviewStatus.approved) -> None:
    set_review(session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=status)


@dataclass
class World:
    entries: dict[str, object] = field(default_factory=dict)
    species: dict[str, object] = field(default_factory=dict)

    def ref(self, key: str) -> str:
        return self.entries[key].public_ref

    def refs(self, *keys: str) -> set[str]:
        return {self.ref(k) for k in keys}

    @property
    def all_refs(self) -> set[str]:
        return {e.public_ref for e in self.entries.values()}


def build_world(session) -> World:
    """Bare entries of several species, and one entry of every kind that holds data.

    Bare entries: ``a_bare``, ``a_bare_x`` (excited) and ``a_bare_v`` (van der Waals) on species A, which also has a
    data entry ``a_sci`` with a calculation at b3lyp; ``b_bare`` (a radical) and ``c_bare`` (a cation, not reviewed)
    each alone on their species; ``e_bare`` alone on a species, rejected. ``z`` is a species with no entry at all.
    ``r_ref`` holds only a reference-tier thermo record. Every entry but ``c_bare`` and ``e_bare`` is approved.
    ``a_bare`` and ``b_bare`` are named by a reaction.
    """
    w = World()

    def add(key: str, species, status=RecordReviewStatus.approved, **kwargs):
        entry = make_species_entry(session, species, **kwargs)
        w.entries[key] = entry
        if status is not None:
            _review(session, entry, status)
        return entry

    sp_a = make_species(session, smiles="CCCCCCS", inchi_key=next_inchi_key("BWA"))
    sp_b = make_species(session, smiles="[CH2]CCCCCS", inchi_key=next_inchi_key("BWB"))
    sp_c = make_species(session, smiles="CCCCC[NH3+]", charge=1, inchi_key=next_inchi_key("BWC"))
    sp_e = make_species(session, smiles="CCCCCCCCS", inchi_key=next_inchi_key("BWE"))
    w.species.update(a=sp_a, b=sp_b, c=sp_c, e=sp_e, z=make_species(session, inchi_key=next_inchi_key("BWZ")))

    add("a_bare", sp_a)
    add("a_bare_x", sp_a, electronic_state_kind=SpeciesEntryStateKind.excited, term_symbol="1B")
    add("a_bare_v", sp_a, kind=StationaryPointKind.vdw_complex, term_symbol="3A")
    a_sci = add("a_sci", sp_a, term_symbol="1A")
    make_thermo_scalar(session, species_entry=a_sci)
    lot = make_lot(session, method="b3lyp", basis="def2tzvp")
    software = make_software_release(session, name="gaussian", version="16")
    tool = make_workflow_tool_release(session, name="ARC", version="1.1")
    make_calculation(
        session,
        type=CalculationType.opt,
        species_entry_id=a_sci.id,
        lot_id=lot.id,
        software_release_id=software.id,
        workflow_tool_release_id=tool.id,
    )
    add("b_bare", sp_b)
    # An entry whose only data is a reference-tier record is not bare.
    sp_r = make_species(session, smiles="CCCCCCCCCS", inchi_key=next_inchi_key("BWR"))
    make_thermo_scalar(session, species_entry=add("r_ref", sp_r), backed=False)
    add("c_bare", sp_c, status=None)
    add("e_bare", sp_e, status=RecordReviewStatus.rejected)

    # An entry named only by a reaction has no data of its own.
    reaction = make_chem_reaction(session, reactants=[sp_a], products=[sp_b])
    make_reaction_entry(
        session, reaction=reaction, reactant_entries=[w.entries["a_bare"]], product_entries=[w.entries["b_bare"]]
    )
    session.flush()
    return w


@dataclass
class DataWorld:
    """One entry per kind of data, each on a species of its own, each approved."""

    entries: dict[str, object] = field(default_factory=dict)
    species: dict[str, object] = field(default_factory=dict)
    bare: object = None

    def ref(self, key: str) -> str:
        return self.entries[key].public_ref


def build_data_world(session) -> DataWorld:
    w = DataWorld()
    for key in ("conformer", "calculation", "statmech", "transport", "thermo", "reference", "bare"):
        species = make_species(session, inchi_key=next_inchi_key("BWD"))
        entry = make_species_entry(session, species)
        _review(session, entry)
        w.entries[key] = entry
        w.species[key] = species
    make_conformer_group(session, w.entries["conformer"])
    make_calculation(session, type=CalculationType.opt, species_entry_id=w.entries["calculation"].id)
    make_statmech(session, species_entry=w.entries["statmech"])
    make_transport(session, species_entry=w.entries["transport"])
    make_thermo_scalar(session, species_entry=w.entries["thermo"], backed=True)
    make_thermo_scalar(session, species_entry=w.entries["reference"], backed=False)
    session.flush()
    return w


def _tail(body: dict) -> dict:
    return {k: v for k, v in body["request"]["without_data"].items() if k != "not_shown"}


# ---------------------------------------------------------------------------
# the default and the switch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES)
def test_a_reaction_only_participant_is_left_out_by_default_and_listed_with_the_switch(client, db_session, profile):
    """Kills: a browse that lists an entry named only by a reaction, or that ignores the switch."""
    w = build_world(db_session)
    off = client.get(BROWSE, params={"profile": profile, "limit": 200}).json()
    on = client.get(BROWSE, params={"profile": profile, "limit": 200, "include_without_data": "true"}).json()
    assert w.ref("a_bare") not in _entries_of(off)
    assert w.ref("b_bare") not in _entries_of(off)
    assert w.ref("a_sci") in _entries_of(off)
    assert w.ref("a_bare") in _entries_of(on) and w.ref("b_bare") in _entries_of(on)
    assert off["request"]["without_data"]["not_shown"] >= 2
    assert _tail(off) == ECHO_TAIL == _tail(on)


@pytest.mark.parametrize("profile", PROFILES)
def test_the_echo_is_exact_and_counts_entries(client, db_session, profile):
    """Kills: an echo with the wrong shape or one that counts species."""
    w = build_world(db_session)
    body = client.get(BROWSE, params={"profile": profile, "formula": "C6H14S", "limit": 200}).json()
    assert body["request"]["without_data"] == {"not_shown": 3, **ECHO_TAIL}  # a_bare, a_bare_x, a_bare_v
    assert w.ref("a_bare") not in _entries_of(body)


def test_the_switch_is_echoed_in_the_filter_and_absent_when_off(client, db_session):
    build_world(db_session)
    off = client.get(BROWSE, params={"limit": 5}).json()
    on = client.get(BROWSE, params={"limit": 5, "include_without_data": "true"}).json()
    assert "include_without_data" not in off["request"]["filter"]
    assert on["request"]["filter"]["include_without_data"] is True


@pytest.mark.parametrize("key", ["conformer", "calculation", "statmech", "transport", "thermo"])
def test_an_entry_with_any_kind_of_data_is_listed_by_default(client, db_session, key):
    """Kills: a bare test that ignores one of the five kinds of data."""
    w = build_data_world(db_session)
    body = client.get(BROWSE, params={"limit": 200}).json()
    assert w.ref(key) in _entries_of(body)
    assert w.ref("bare") not in _entries_of(body)


@pytest.mark.parametrize("profile", PROFILES)
def test_a_reference_only_entry_is_not_bare(client, db_session, profile):
    """Kills: treating reference-tier data as no data."""
    w = build_data_world(db_session)
    params = {"profile": profile, "limit": 200}
    body = client.get(BROWSE, params=params).json()
    assert w.ref("reference") not in _entries_of(body)
    assert w.ref("bare") not in _entries_of(body)
    without = body["request"]["without_data"]["not_shown"]
    reference = body["request"]["reference_tier"]["not_shown"]
    on = client.get(BROWSE, params={**params, "include_without_data": "true"}).json()
    assert without == len(_entries_of(on).keys() - _entries_of(body).keys())
    # The switch adds the bare entry and not the reference-only one, which stays behind its own switch.
    assert w.ref("bare") in _entries_of(on) and w.ref("reference") not in _entries_of(on)
    assert on["request"]["reference_tier"]["not_shown"] == reference
    assert on["request"]["without_data"]["not_shown"] == without
    both = client.get(BROWSE, params={**params, "include_reference": "true"}).json()
    assert w.ref("reference") in _entries_of(both, "reference_entries")
    assert w.ref("bare") not in _entries_of(both, "reference_entries")
    assert both["request"]["without_data"]["not_shown"] == without


def test_a_bare_entry_reads_as_an_entry_with_nothing(client, db_session):
    w = build_data_world(db_session)
    body = client.get(BROWSE, params={"limit": 200, "include_without_data": "true"}).json()
    entry = _entries_of(body)[w.ref("bare")]
    assert entry["availability"] == {
        "has_thermo": False,
        "has_statmech": False,
        "has_transport": False,
        "has_conformers": False,
        "calculation_count": 0,
        "thermo_count": 0,
        "statmech_count": 0,
        "energy_levels": [],
        "energy_levels_more": 0,
    }


# ---------------------------------------------------------------------------
# species with more than one entry, and species with none
# ---------------------------------------------------------------------------


def test_a_species_with_one_bare_and_one_data_entry_lists_only_the_data_entry(client, db_session):
    """Kills: a wall that drops the species, or one that keeps its bare entry."""
    w = build_world(db_session)
    params = {"formula": "C6H14S", "limit": 200}
    off = client.get(BROWSE, params=params).json()
    assert _entries_of(off).keys() == w.refs("a_sci")
    on = client.get(BROWSE, params={**params, "include_without_data": "true"}).json()
    assert _entries_of(on).keys() == w.refs("a_sci", "a_bare", "a_bare_x", "a_bare_v")


def test_a_species_whose_entries_are_all_bare_is_absent_by_default(client, db_session):
    w = build_world(db_session)
    params = {"multiplicity": 2, "elements": "S", "max_heavy_atoms": 7, "min_heavy_atoms": 7, "limit": 200}
    off = client.get(BROWSE, params=params).json()
    assert w.species["b"].public_ref not in {r["species_ref"] for r in off["records"]}
    on = client.get(BROWSE, params={**params, "include_without_data": "true"}).json()
    assert w.species["b"].public_ref in {r["species_ref"] for r in on["records"]}
    assert on["pagination"]["total"] == off["pagination"]["total"] + 1


def test_a_species_with_no_entry_is_listed_as_before(client, db_session):
    w = build_world(db_session)
    body = client.get(BROWSE, params={"limit": 200}).json()
    assert w.species["z"].public_ref in {r["species_ref"] for r in body["records"]}


def test_an_all_bare_match_still_reports_the_count(client, db_session):
    """Kills: a count lost on the path that returns an empty page."""
    build_world(db_session)
    body = client.get(BROWSE, params={"charge": 1, "limit": 50}).json()
    assert [e for r in body["records"] for e in r["entries"]] == []
    assert body["pagination"]["total"] == 0
    assert body["request"]["without_data"] == {"not_shown": 1, **ECHO_TAIL}


# ---------------------------------------------------------------------------
# the count agrees with the switch under every filter and both profiles
# ---------------------------------------------------------------------------

_APPROVED = {"a_bare", "a_bare_x", "a_bare_v", "b_bare"}

#: (id, params, bare entries of this world the exploratory read leaves out, the curated read leaves out)
COUNT_CASES = [
    ("no-filter", {}, _APPROVED | {"c_bare"}, _APPROVED),
    ("formula", {"formula": "C6H14S"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("formula-excludes", {"formula": "C9H99"}, set(), set()),
    ("charge", {"charge": 1}, {"c_bare"}, set()),
    ("multiplicity", {"multiplicity": 2}, {"b_bare"}, {"b_bare"}),
    ("elements", {"elements": "N"}, {"c_bare"}, set()),
    ("elements-any", {"elements": "S,N", "elem_mode": "any"}, _APPROVED | {"c_bare"}, _APPROVED),
    ("min-heavy", {"min_heavy_atoms": 7}, _APPROVED, _APPROVED),
    ("max-heavy", {"max_heavy_atoms": 6}, {"c_bare"}, set()),
    ("structure-exact", {"query_smiles": "CCCCCCS", "mode": "exact"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("structure-sub", {"query_smiles": "CN", "mode": "substructure"}, {"c_bare"}, set()),
    ("method", {"method": "b3lyp"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("method-excludes", {"method": "no-such-method"}, set(), set()),
    ("software", {"software": "gaussian", "software_version": "16"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("workflow-tool", {"workflow_tool": "ARC"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("method-family", {"method_family": "dft"}, {"a_bare", "a_bare_x", "a_bare_v"}, {"a_bare", "a_bare_x", "a_bare_v"}),
    ("method-family-excludes", {"method_family": "wavefunction"}, set(), set()),
    ("state-excited", {"electronic_state_kind": "excited"}, {"a_bare_x"}, {"a_bare_x"}),
    ("state-ground", {"electronic_state_kind": "ground"}, {"a_bare", "a_bare_v", "b_bare", "c_bare"}, {"a_bare", "a_bare_v", "b_bare"}),
    ("kind-vdw", {"species_entry_kind": "vdw_complex"}, {"a_bare_v"}, {"a_bare_v"}),
    ("min-review", {"min_review_status": "approved"}, _APPROVED, _APPROVED),
    ("include-rejected", {"include_rejected": "true"}, _APPROVED | {"c_bare", "e_bare"}, _APPROVED),
]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("case", COUNT_CASES, ids=[c[0] for c in COUNT_CASES])
def test_not_shown_equals_what_the_switch_adds(client, db_session, profile, case):
    """Kills: counting before the filters, counting over the wrong visible set, and a count that is not the switch's."""
    _, params, exploratory, curated = case
    w = build_world(db_session)
    expected = exploratory if profile == "exploratory" else curated
    query = {"profile": profile, "limit": 200, **params}
    off = client.get(BROWSE, params=query)
    on = client.get(BROWSE, params={**query, "include_without_data": "true"})
    assert off.status_code == 200, off.text
    assert on.status_code == 200, on.text
    off, on = off.json(), on.json()
    added = _entries_of(on).keys() - _entries_of(off).keys()
    assert _entries_of(off).keys() <= _entries_of(on).keys()
    assert off["request"]["without_data"]["not_shown"] == on["request"]["without_data"]["not_shown"] == len(added)
    assert added & w.all_refs == w.refs(*expected)


def test_the_count_ignores_the_page_it_is_asked_for(client, db_session):
    build_world(db_session)
    first = client.get(BROWSE, params={"limit": 1}).json()
    whole = client.get(BROWSE, params={"limit": 200}).json()
    assert first["request"]["without_data"] == whole["request"]["without_data"]


# ---------------------------------------------------------------------------
# lookup by identifier is unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("by", ["species_entry_ref", "species_ref", "smiles", "inchi_key", "formula"])
def test_identifier_search_still_returns_a_bare_entry(client, db_session, by):
    w = build_world(db_session)
    species = w.species["b"]
    value = {
        "species_entry_ref": w.ref("b_bare"),
        "species_ref": species.public_ref,
        "smiles": species.smiles,
        "inchi_key": species.inchi_key,
        "formula": "C6H13S",
    }[by]
    body = client.get(f"{BASE}/species/search", params={by: value, "limit": 200}).json()
    assert w.ref("b_bare") in _entries_of(body)
    assert "without_data" not in body["request"]


def test_the_search_route_does_not_take_the_switch(client, db_session):
    w = build_world(db_session)
    response = client.get(
        f"{BASE}/species/search", params={"species_ref": w.species["b"].public_ref, "include_without_data": "true"}
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# cost and cursors
# ---------------------------------------------------------------------------


def _count_statements(db_session, call):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        out = call()
    finally:
        event.remove(bind, "before_cursor_execute", hook)
    return out, len(seen)


def test_the_statement_count_does_not_grow_with_the_page_size(client, db_session):
    """Kills: a bare check run once per row."""
    for _ in range(25):
        species = make_species(db_session, inchi_key=next_inchi_key("BWP"))
        entry = make_species_entry(db_session, species)
        _review(db_session, entry)
    for _ in range(25):
        species = make_species(db_session, inchi_key=next_inchi_key("BWQ"))
        entry = make_species_entry(db_session, species)
        _review(db_session, entry)
        make_thermo_scalar(db_session, species_entry=entry)
    db_session.flush()
    small, small_count = _count_statements(db_session, lambda: client.get(BROWSE, params={"limit": 2}).json())
    large, large_count = _count_statements(db_session, lambda: client.get(BROWSE, params={"limit": 20}).json())
    assert len(small["records"]) == 2 and len(large["records"]) == 20
    assert "without_data" in small["request"] and "without_data" in large["request"]
    assert small_count == large_count


def test_the_bare_count_is_exactly_one_statement(client, db_session, monkeypatch):
    """Kills: a second extra statement per request, such as a per-species lookup."""
    from app.services.scientific_read import species as species_service

    for _ in range(3):
        species = make_species(db_session, inchi_key=next_inchi_key("BWR"))
        entry = make_species_entry(db_session, species)
        _review(db_session, entry)
        make_thermo_scalar(db_session, species_entry=entry)
    db_session.flush()
    with_count, with_count_n = _count_statements(db_session, lambda: client.get(BROWSE, params={"limit": 2}).json())
    monkeypatch.setattr(species_service, "_count_bare_entries", lambda *args, **kwargs: 0)
    _, without_count_n = _count_statements(db_session, lambda: client.get(BROWSE, params={"limit": 2}).json())
    assert with_count["request"]["without_data"]["not_shown"] == 0
    assert with_count_n - without_count_n == 1


def test_a_cursor_from_one_switch_state_is_refused_in_the_other(client, db_session):
    for _ in range(4):
        species = make_species(db_session, inchi_key=next_inchi_key("BWK"))
        entry = make_species_entry(db_session, species)
        _review(db_session, entry)
        make_thermo_scalar(db_session, species_entry=entry)
    db_session.flush()
    first = client.get(BROWSE, params={"limit": 2}).json()
    assert first["next_cursor"]
    same = client.get(BROWSE, params={"limit": 2, "cursor": first["next_cursor"]})
    assert same.status_code == 200, same.text
    other = client.get(BROWSE, params={"limit": 2, "cursor": first["next_cursor"], "include_without_data": "true"})
    assert other.status_code == 422 and other.json()["code"] == "cursor_query_mismatch"
