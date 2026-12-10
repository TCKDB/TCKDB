"""Name search and structure search leave out entries that exist only for reference records.

A species entry is reference-only when it owns thermo, statmech or transport records, none of them scientific, and no
calculation of its own. Both routes drop such entries by default under both profiles, count them
(``request.reference_tier``, ``counted: entries``) and, with ``include_reference=true``, list them apart under
``reference_entries``. An entry with no product records at all is not reference-only and stays listed.
"""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.api.scientific._reference_entry_worlds import TERMS, make_entries, make_named_species
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific/species"
NAME_URL = f"{BASE}/name-search"
STRUCTURE_URL = f"{BASE}/structure-search"
ENTRY_ECHO = {"include_with": "include_reference=true", "counted": "entries"}
PROFILES = ["exploratory", "curated"]


def _refs(body, key="matches"):
    return [m["species_ref"] for m in body[key]]


# --- name search ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("match", ["exact", "prefix"])
def test_name_search_leaves_reference_only_species_out(client, db_session, match, profile):
    """Kills: name search that lists a species whose only entry is reference-only."""
    sci = make_named_species(db_session, "wallq quartz", "s", profile=profile)
    ref = make_named_species(db_session, "wallq quartz", "r", profile=profile)
    body = client.get(NAME_URL, params={"q": "wallq quartz", "match": match, "profile": profile}).json()
    assert _refs(body) == [sci.public_ref]
    assert ref.public_ref not in _refs(body)
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}


def test_name_search_counts_reference_only_entries(client, db_session):
    """Kills: a count that is always zero, or that counts species instead of entries."""
    make_named_species(db_session, "wallc scientific", "s")
    make_named_species(db_session, "wallc reference", "r")
    mixed = make_named_species(db_session, "wallc mixed", "sr")
    make_named_species(db_session, "wallc double", "rr")

    def tier(q):
        return client.get(NAME_URL, params={"q": q}).json()["request"]["reference_tier"]

    assert tier("wallc scientific") == {"not_shown": 0, **ENTRY_ECHO}
    assert tier("wallc reference") == {"not_shown": 1, **ENTRY_ECHO}
    assert tier("wallc mixed") == {"not_shown": 1, **ENTRY_ECHO}
    assert tier("wallc double") == {"not_shown": 2, **ENTRY_ECHO}
    listed = client.get(NAME_URL, params={"q": "wallc mixed"}).json()
    assert _refs(listed) == [mixed.public_ref]


def test_name_search_counts_every_name_match_not_only_the_page(client, db_session):
    for i in range(3):
        make_named_species(db_session, f"walln {i} ref", "r")
    make_named_species(db_session, "walln 9 sci", "s")
    body = client.get(NAME_URL, params={"q": "walln", "match": "prefix", "limit": 1}).json()
    assert len(body["matches"]) == 1
    assert body["request"]["reference_tier"]["not_shown"] == 3


@pytest.mark.parametrize("profile", PROFILES)
def test_name_search_switch_lists_reference_only_species_apart(client, db_session, profile):
    """Kills: reference-only species lost under the switch, or merged into ``matches``."""
    sci = make_named_species(db_session, "wallq switch", "s", profile=profile)
    ref = make_named_species(db_session, "wallq switch", "r", profile=profile)
    off = client.get(NAME_URL, params={"q": "wallq switch", "profile": profile}).json()
    on = client.get(NAME_URL, params={"q": "wallq switch", "profile": profile, "include_reference": "true"}).json()
    assert on["matches"] == off["matches"]
    assert _refs(on) == [sci.public_ref]
    assert _refs(on, "reference_entries") == [ref.public_ref]
    assert all(item["tier"] == "reference" for item in on["reference_entries"])
    assert on["reference_truncated"] is False
    assert on["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}


def test_name_search_species_with_both_kinds_of_entry_is_in_both_lists(client, db_session):
    """A species with a listed entry and a reference-only entry is in ``matches`` and in ``reference_entries``."""
    mixed = make_named_species(db_session, "wallb both", "sr")
    body = client.get(NAME_URL, params={"q": "wallb both", "include_reference": "true"}).json()
    assert _refs(body) == [mixed.public_ref]
    assert _refs(body, "reference_entries") == [mixed.public_ref]
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}


def test_name_search_without_the_switch_has_no_reference_keys(client, db_session):
    make_named_species(db_session, "wallk keys", "r")
    body = client.get(NAME_URL, params={"q": "wallk keys"}).json()
    assert "reference_entries" not in body and "reference_truncated" not in body
    assert "reference_pagination" not in body


def test_name_search_page_is_full_when_reference_only_names_sort_first(client, db_session):
    """Kills: a wall applied to the fetched page, which would return a short page and a wrong ``truncated``."""
    for i in (1, 2, 3):
        make_named_species(db_session, f"wallpage a{i}", "r")
    sci = [make_named_species(db_session, f"wallpage b{i}", "s") for i in (1, 2, 3)]
    params = {"q": "wallpage", "match": "prefix"}

    two = client.get(NAME_URL, params={**params, "limit": 2}).json()
    assert [m["name"] for m in two["matches"]] == ["wallpage b1", "wallpage b2"] and two["truncated"] is True
    three = client.get(NAME_URL, params={**params, "limit": 3}).json()
    assert _refs(three) == [s.public_ref for s in sci] and three["truncated"] is False

    on = client.get(NAME_URL, params={**params, "limit": 2, "include_reference": "true"}).json()
    assert [m["name"] for m in on["reference_entries"]] == ["wallpage a1", "wallpage a2"]
    assert on["reference_truncated"] is True
    assert [m["name"] for m in on["matches"]] == ["wallpage b1", "wallpage b2"] and on["truncated"] is True


def test_name_search_species_with_an_entry_without_product_records_is_listed_as_before(client, db_session):
    """No product record is not reference-only: the species stays listed and nothing is counted."""
    empty = make_named_species(db_session, "walle empty", "e")
    body = client.get(NAME_URL, params={"q": "walle empty", "include_reference": "true"}).json()
    assert _refs(body) == [empty.public_ref]
    assert body["reference_entries"] == []
    assert body["request"]["reference_tier"] == {"not_shown": 0, **ENTRY_ECHO}


# --- structure search -------------------------------------------------------------------------------------------------

#: A structure no other test deposits and with no stereo element, so every search mode finds only the test's entries.
_SMILES = "ClC(Cl)(Cl)C#CC(C)(C)C1CC1"

_QUERIES = {
    "substructure": {"mode": "substructure", "query_smiles": _SMILES},
    "similarity": {"mode": "similarity", "query_smiles": _SMILES, "similarity_threshold": 0.95},
    "exact": {"mode": "exact", "query_smiles": _SMILES},
    "exact_isomeric": {"mode": "exact", "query_smiles": _SMILES, "isomeric": True},
}
_METHODS = ["GET", "POST"]


def _structure_species(db_session):
    return make_species(db_session, smiles=_SMILES, inchi_key=next_inchi_key("SW"))


def _search(client, method, mode, *, profile="exploratory", switch=False, extra=None, query=None):
    """One structure search; the switch and the profile ride the query string on POST, as the route requires."""
    body = {**_QUERIES[mode], **(extra or {})}
    qs = {"profile": profile, **({"include_reference": "true"} if switch else {}), **(query or {})}
    if method == "GET":
        response = client.get(STRUCTURE_URL, params={**body, **qs})
    else:
        response = client.post(STRUCTURE_URL, params=qs, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _entry_refs(body, key="records"):
    return {r["species_entry_ref"] for r in body.get(key, [])}


@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize("mode", list(_QUERIES))
def test_structure_search_leaves_reference_only_entries_out(client, db_session, mode, method):
    """Kills: a structure search that lists a reference-only entry, or counts it as shown."""
    entries = make_entries(db_session, _structure_species(db_session), "ser")
    body = _search(client, method, mode)
    assert _entry_refs(body) == {entries["s"].public_ref, entries["e"].public_ref}
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}
    assert body["pagination"]["total"] == 2 and body["review_summary"]["total"] == 2


@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize("mode", list(_QUERIES))
def test_structure_search_leaves_them_out_under_the_curated_profile(client, db_session, mode, method):
    entries = make_entries(db_session, _structure_species(db_session), "sr", profile="curated")
    body = _search(client, method, mode, profile="curated")
    assert _entry_refs(body) == {entries["s"].public_ref}
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize("mode", list(_QUERIES))
def test_structure_search_switch_lists_reference_only_entries_apart(client, db_session, mode, method, profile):
    """Kills: reference-only entries lost under the switch, or merged into ``records``."""
    entries = make_entries(db_session, _structure_species(db_session), "ser", profile=profile)
    off = _search(client, method, mode, profile=profile)
    on = _search(client, method, mode, profile=profile, switch=True)
    assert on["records"] == off["records"]
    assert _entry_refs(on, "reference_entries") == {entries["r"].public_ref}
    assert all(item["tier"] == "reference" for item in on["reference_entries"])
    assert on["reference_pagination"]["total"] == on["request"]["reference_tier"]["not_shown"] == 1
    assert entries["r"].public_ref not in _entry_refs(on)


def test_structure_search_without_the_switch_has_no_reference_keys(client, db_session):
    make_entries(db_session, _structure_species(db_session), "sr")
    body = _search(client, "GET", "exact")
    assert "reference_entries" not in body and "reference_pagination" not in body


@pytest.mark.parametrize("mode", ["substructure", "similarity", "exact"])
def test_structure_search_page_is_full_when_reference_only_entries_rank_first(client, db_session, mode):
    """Kills: a wall applied to the fetched page, which would return a short page and a wrong total.

    The three reference-only entries are approved and newer, so they rank before the scientific ones.
    """
    sci = _scientific_then_reference(db_session, _structure_species(db_session))
    page = _search(client, "GET", mode, extra={"limit": 2})
    assert len(page["records"]) == 2 and _entry_refs(page) <= sci
    assert page["pagination"]["total"] == 3 and page["pagination"]["returned"] == 2
    assert page["request"]["reference_tier"]["not_shown"] == 3
    walked, cursor = _entry_refs(page), page["next_cursor"]
    assert cursor
    while cursor:
        page = _search(client, "GET", mode, extra={"limit": 2, "cursor": cursor})
        assert _entry_refs(page) <= sci
        walked |= _entry_refs(page)
        cursor = page["next_cursor"]
    assert walked == sci


@pytest.mark.parametrize("mode", ["substructure", "similarity", "exact"])
def test_structure_search_reference_count_is_the_same_on_every_page(client, db_session, mode):
    """Kills: a cursor watermark over the listed entries only, which drops newer reference-only entries from the count.

    The reference-only entries are newer than every scientific one, so a bound at the newest scientific id excludes them.
    """
    _scientific_then_reference(db_session, _structure_species(db_session))
    first = _search(client, "GET", mode, switch=True, extra={"limit": 2})
    second = _search(client, "GET", mode, switch=True, extra={"limit": 2, "cursor": first["next_cursor"]})
    assert second["pagination"]["mode"] == "cursor"
    assert first["request"]["reference_tier"]["not_shown"] == 3
    assert second["request"]["reference_tier"] == first["request"]["reference_tier"]
    assert second["reference_pagination"]["total"] == first["reference_pagination"]["total"] == 3


def _approved_scientific_then_unreviewed_reference(db_session, species) -> None:
    """Three approved scientific entries, then three newer reference-only ones with no review."""
    for i in range(3):
        entry = make_species_entry(db_session, species, term_symbol=TERMS[i])
        make_thermo_scalar(db_session, species_entry=entry, backed=True)
        set_review(
            db_session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=RecordReviewStatus.approved
        )
    for i in range(3, 6):
        entry = make_species_entry(db_session, species, term_symbol=TERMS[i])
        make_thermo_scalar(db_session, species_entry=entry, backed=False)


@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize("mode", list(_QUERIES))
def test_structure_search_curated_reference_count_is_the_same_on_every_page(client, db_session, mode, method):
    """Kills: a snapshot that covers the counted reference-only entries by the profile's visible statuses.

    Under the curated profile the unreviewed reference-only entries are counted but not visible, and they are newer
    than every approved scientific entry.
    """
    _approved_scientific_then_unreviewed_reference(db_session, _structure_species(db_session))
    first = _search(client, method, mode, profile="curated", extra={"limit": 2})
    second = _search(client, method, mode, profile="curated", extra={"limit": 2, "cursor": first["next_cursor"]})
    assert second["pagination"]["mode"] == "cursor"
    assert first["request"]["reference_tier"]["not_shown"] == 3
    assert second["request"]["reference_tier"] == first["request"]["reference_tier"]


def _scientific_then_reference(db_session, species) -> set[str]:
    """Three scientific entries, then three approved reference-only ones. Returns the scientific refs."""
    sci = set()
    for i in range(3):
        entry = make_species_entry(db_session, species, term_symbol=TERMS[i])
        make_thermo_scalar(db_session, species_entry=entry, backed=True)
        sci.add(entry.public_ref)
    for i in range(3, 6):
        entry = make_species_entry(db_session, species, term_symbol=TERMS[i])
        make_thermo_scalar(db_session, species_entry=entry, backed=False)
        set_review(
            db_session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=RecordReviewStatus.approved
        )
    return sci


def test_structure_search_post_accepts_reference_paging_with_the_switch_and_refuses_it_without(client, db_session):
    make_entries(db_session, _structure_species(db_session), "srr")
    paged = _search(client, "POST", "exact", switch=True, query={"reference_limit": 1})
    assert paged["reference_pagination"]["limit"] == 1 and paged["reference_pagination"]["total"] == 2
    assert len(paged["reference_entries"]) == 1 and paged["reference_pagination"]["next_cursor"]
    refused = client.post(
        STRUCTURE_URL, params={"reference_limit": 1}, json=_QUERIES["exact"]
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "reference_paging_requires_include_reference"


@pytest.mark.parametrize("method", _METHODS)
def test_structure_search_entry_without_product_records_is_listed_and_counts_zero(client, db_session, method):
    entries = make_entries(db_session, _structure_species(db_session), "e")
    body = _search(client, method, "exact")
    assert _entry_refs(body) == {entries["e"].public_ref}
    assert body["request"]["reference_tier"] == {"not_shown": 0, **ENTRY_ECHO}
