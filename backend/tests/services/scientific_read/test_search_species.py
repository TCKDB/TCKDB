"""Service-layer tests for search_species (/scientific/species/search)."""

from __future__ import annotations

import pytest
from tckdb_schemas.coded_error import CodedValidationError

from app.api.error_contract import CodedValueError
from app.db.models.common import (
    RecordReviewStatus,
    SpeciesEntryStateKind,
    SubmissionRecordType,
)
from app.schemas.reads.scientific_species import SpeciesSearchRequest
from app.services.scientific_read.species import search_species
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
    unique_smiles,
)

# ---------------------------------------------------------------------------
# Identity matching
# ---------------------------------------------------------------------------


def test_search_by_smiles_returns_canonical_species(db_session):
    species = make_species(db_session, smiles="[CH2]C", multiplicity=2)
    make_species_entry(db_session, species)

    response = search_species(db_session, SpeciesSearchRequest(smiles="[CH2]C"))

    assert len(response.records) == 1
    assert response.records[0].canonical_smiles == "[CH2]C"
    assert response.records[0].species_id == species.id


def test_search_by_inchi_key_matches(db_session):
    inchi_key = next_inchi_key("INCHI1")
    species = make_species(db_session, inchi_key=inchi_key)
    make_species_entry(db_session, species)

    response = search_species(
        db_session, SpeciesSearchRequest(inchi_key=inchi_key)
    )

    assert len(response.records) == 1
    assert response.records[0].inchi_key == inchi_key


def test_multiple_consistent_identifiers_and_combine(db_session):
    inchi_key = next_inchi_key("AND1")
    species = make_species(db_session, smiles="CCO", inchi_key=inchi_key)
    make_species_entry(db_session, species)

    response = search_species(
        db_session,
        SpeciesSearchRequest(smiles="CCO", inchi_key=inchi_key),
    )

    assert len(response.records) == 1


def test_multiple_inconsistent_identifiers_return_empty(db_session):
    inchi_key = next_inchi_key("BAD1")
    species = make_species(db_session, smiles="CCO", inchi_key=inchi_key)
    make_species_entry(db_session, species)

    response = search_species(
        db_session,
        SpeciesSearchRequest(smiles="CCO", inchi_key="ZZZZZZZZZZZZZZZZZZZZZZZZZZZ"),
    )

    assert response.records == []
    assert response.pagination.total == 0


def test_no_identifier_raises(db_session):
    with pytest.raises(ValueError, match="missing_identifier"):
        search_species(db_session, SpeciesSearchRequest())


# ---------------------------------------------------------------------------
# Formula filter (RDKit cartridge derived) — regression coverage for the
# "formula silently returns everything" bug.
# ---------------------------------------------------------------------------


def test_search_by_formula_returns_water_and_excludes_cyclopropane(db_session):
    water = make_species(db_session, smiles="O", inchi_key=next_inchi_key("H2O"))
    make_species_entry(db_session, water)
    cyclopropane = make_species(
        db_session, smiles="C1CC1", inchi_key=next_inchi_key("C3H6")
    )
    make_species_entry(db_session, cyclopropane)

    response = search_species(db_session, SpeciesSearchRequest(formula="H2O"))

    species_ids = {rec.species_id for rec in response.records}
    assert water.id in species_ids
    assert cyclopropane.id not in species_ids
    assert len(response.records) == 1


def test_search_by_formula_nonexistent_returns_empty(db_session):
    water = make_species(db_session, smiles="O", inchi_key=next_inchi_key("H2ONF"))
    make_species_entry(db_session, water)

    response = search_species(
        db_session, SpeciesSearchRequest(formula="XeF99999")
    )

    assert response.records == []
    assert response.pagination.total == 0


def test_search_by_formula_matches_charged_ion_suffix(db_session):
    hydroxide = make_species(
        db_session, smiles="[OH-]", charge=-1, inchi_key=next_inchi_key("OHION")
    )
    make_species_entry(db_session, hydroxide)
    water = make_species(db_session, smiles="O", inchi_key=next_inchi_key("H2OION"))
    make_species_entry(db_session, water)

    response = search_species(db_session, SpeciesSearchRequest(formula="HO-"))

    species_ids = {rec.species_id for rec in response.records}
    assert hydroxide.id in species_ids
    assert water.id not in species_ids


def test_search_by_formula_finds_hydrazine_and_methanol_however_written(db_session):
    hydrazine = make_species(db_session, smiles="NN", inchi_key=next_inchi_key("SRCHN2H4"))
    make_species_entry(db_session, hydrazine)
    methanol = make_species(db_session, smiles="CO", inchi_key=next_inchi_key("SRCHCH3OH"))
    make_species_entry(db_session, methanol)

    by_n2h4 = {r.species_id for r in search_species(db_session, SpeciesSearchRequest(formula="N2H4")).records}
    by_ch3oh = {r.species_id for r in search_species(db_session, SpeciesSearchRequest(formula="CH3OH")).records}

    assert hydrazine.id in by_n2h4 and methanol.id not in by_n2h4
    assert methanol.id in by_ch3oh and hydrazine.id not in by_ch3oh


def test_search_echoes_the_formula_it_searched_for(db_session):
    response = search_species(db_session, SpeciesSearchRequest(formula="CH3OH"))

    assert response.request.filter["formula"] == "CH3OH"
    assert response.request.filter["formula_searched"] == "CH4O"


def test_search_echoes_the_formula_searched_when_the_ref_resolves_to_nothing(db_session):
    """The empty-response path builds its own echo."""
    response = search_species(
        db_session,
        SpeciesSearchRequest(formula="N2H4", species_ref="spc_" + "a" * 26),
    )

    assert response.records == []
    assert response.request.filter["formula_searched"] == "H4N2"


@pytest.mark.parametrize("typed", ["ch4", "Xx", "C(H4", "D2O"])
def test_search_refuses_a_formula_that_does_not_parse(db_session, typed):
    with pytest.raises(CodedValidationError) as caught:
        search_species(db_session, SpeciesSearchRequest(formula=typed))

    assert caught.value.code == "invalid_formula"


# ---------------------------------------------------------------------------
# Formula on the served record. The filter and the field are one SQL
# expression, so a record found by formula must carry that same formula;
# a record served with `formula: null` after being *found by* that formula
# is the defect these cover.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("smiles", "charge", "multiplicity", "formula", "tag"),
    [
        ("O", 0, 1, "H2O", "SERVEH2O"),
        ("[CH3]", 0, 2, "CH3", "SERVECH3"),
        ("[OH-]", -1, 1, "HO-", "SERVEOHM"),
        ("[NH4+]", 1, 1, "H4N+", "SERVENH4P"),
    ],
)
def test_formula_searched_is_the_formula_served(
    db_session, smiles, charge, multiplicity, formula, tag
):
    """The string a caller filtered on comes back on the record they matched."""
    species = make_species(
        db_session,
        smiles=smiles,
        charge=charge,
        multiplicity=multiplicity,
        inchi_key=next_inchi_key(tag),
    )
    make_species_entry(db_session, species)

    response = search_species(db_session, SpeciesSearchRequest(formula=formula))

    served = {rec.species_id: rec.formula for rec in response.records}
    assert species.id in served, "the formula filter did not match its own species"
    assert served[species.id] == formula


def test_formula_is_served_when_the_search_was_not_by_formula(db_session):
    """It is a derived field of the record, not an echo of the filter.

    Searching by SMILES exercises a code path where nothing in the request
    mentions a formula, so a record that still carries one can only have
    got it from the species row.
    """
    benzene = make_species(
        db_session, smiles="c1ccccc1", inchi_key=next_inchi_key("SERVEBENZ")
    )
    make_species_entry(db_session, benzene)

    response = search_species(db_session, SpeciesSearchRequest(smiles="c1ccccc1"))

    served = {rec.species_id: rec.formula for rec in response.records}
    assert served[benzene.id] == "C6H6"


def test_formula_is_null_only_when_the_smiles_will_not_parse(db_session):
    """The one honest null: no molecule, so no formula — and no 500 either.

    ``mol_from_smiles()`` returns SQL NULL rather than raising, which is why
    the field stays ``str | None``. Reached by ``species_ref`` because the
    formula filter itself would exclude such a row.
    """
    broken = make_species(
        db_session, smiles="not-a-smiles", inchi_key=next_inchi_key("SERVEBROKEN")
    )
    make_species_entry(db_session, broken)

    response = search_species(
        db_session, SpeciesSearchRequest(species_ref=broken.public_ref)
    )

    served = {rec.species_id: rec.formula for rec in response.records}
    assert served[broken.id] is None


# ---------------------------------------------------------------------------
# InChI filter — no stored/derivable column, so every supplied InChI must
# fail closed rather than being ignored, including alongside supported filters.
# ---------------------------------------------------------------------------


def test_search_by_inchi_only_is_rejected(db_session):
    species_a = make_species(db_session, smiles="O", inchi_key=next_inchi_key("INCHIONLY1"))
    make_species_entry(db_session, species_a)
    species_b = make_species(db_session, smiles="C1CC1", inchi_key=next_inchi_key("INCHIONLY2"))
    make_species_entry(db_session, species_b)

    with pytest.raises(CodedValueError) as exc_info:
        search_species(
            db_session,
            SpeciesSearchRequest(inchi="InChI=1S/H2O/h1H2"),
        )

    assert exc_info.value.code == "unsupported_filter"
    assert exc_info.value.context == {
        "endpoint": "/scientific/species/search",
        "filters": ["inchi"],
    }


def test_search_by_inchi_with_smiles_is_rejected(db_session):
    species = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("INCHIWS"))
    make_species_entry(db_session, species)

    with pytest.raises(CodedValueError) as exc_info:
        search_species(
            db_session,
            SpeciesSearchRequest(smiles="CCO", inchi="InChI=1S/C2H6O/..."),
        )

    assert exc_info.value.code == "unsupported_filter"
    assert exc_info.value.context == {
        "endpoint": "/scientific/species/search",
        "filters": ["inchi"],
    }


# ---------------------------------------------------------------------------
# Default trust posture
# ---------------------------------------------------------------------------


def test_default_excludes_rejected_and_deprecated(db_session):
    species = make_species(db_session, smiles="C", inchi_key=next_inchi_key("REJ"))
    e_approved = make_species_entry(db_session, species)
    e_rejected = make_species_entry(
        db_session, species, electronic_state_kind=SpeciesEntryStateKind.excited
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=e_approved.id,
        status=RecordReviewStatus.approved,
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=e_rejected.id,
        status=RecordReviewStatus.rejected,
    )

    response = search_species(db_session, SpeciesSearchRequest(smiles="C"))

    assert len(response.records) == 1
    entry_ids = [e.species_entry_id for e in response.records[0].entries]
    assert e_approved.id in entry_ids
    assert e_rejected.id not in entry_ids


def test_include_rejected_surfaces_rejected_entries(db_session):
    species = make_species(db_session, smiles="N", inchi_key=next_inchi_key("REJINC"))
    e_rejected = make_species_entry(db_session, species)
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=e_rejected.id,
        status=RecordReviewStatus.rejected,
    )

    response = search_species(
        db_session, SpeciesSearchRequest(smiles="N", include_rejected=True)
    )

    entry_ids = [e.species_entry_id for e in response.records[0].entries]
    assert e_rejected.id in entry_ids


def test_min_review_status_approved_filters_to_approved(db_session):
    species = make_species(db_session, smiles="O", inchi_key=next_inchi_key("MIN"))
    e_approved = make_species_entry(db_session, species)
    e_under = make_species_entry(
        db_session, species, electronic_state_kind=SpeciesEntryStateKind.excited
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=e_approved.id,
        status=RecordReviewStatus.approved,
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=e_under.id,
        status=RecordReviewStatus.under_review,
    )

    response = search_species(
        db_session,
        SpeciesSearchRequest(smiles="O", min_review_status=RecordReviewStatus.approved),
    )

    entry_ids = [e.species_entry_id for e in response.records[0].entries]
    assert e_approved.id in entry_ids
    assert e_under.id not in entry_ids


def test_min_review_status_excluding_every_entry_still_returns_the_species(db_session):
    """The search-side contrast with browse's drop rule.

    Search names the species by identifier, so a species whose entries
    *all* fail the review filter is still returned -- with ``entries: []``
    -- rather than being dropped from the result or from
    ``pagination.total``. "CH3 exists but has no approved entries" is a
    defensible answer when the caller named CH3 by identifier; the
    inverse is true on ``/species/browse`` (see
    ``species.py::_browse_entry_filter_supplied``, which is the *only*
    caller of the zero-visible-entries drop this pins search never
    receives).
    """
    # The search below is by SMILES alone, so the SMILES must be one no committed row already has.
    species = make_species(
        db_session, smiles=unique_smiles(db_session), inchi_key=next_inchi_key("MINNONE")
    )
    entry = make_species_entry(db_session, species)
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=entry.id,
        status=RecordReviewStatus.under_review,
    )

    response = search_species(
        db_session,
        SpeciesSearchRequest(
            smiles=species.smiles, min_review_status=RecordReviewStatus.approved
        ),
    )

    assert len(response.records) == 1
    assert response.records[0].species_id == species.id
    assert response.records[0].entries == []
    assert response.pagination.total == 1


# ---------------------------------------------------------------------------
# Empty result, pagination, sort
# ---------------------------------------------------------------------------


def test_empty_result_returns_empty_records_not_404(db_session):
    response = search_species(
        db_session, SpeciesSearchRequest(smiles="THIS_DOES_NOT_EXIST_SMILES")
    )
    assert response.records == []
    assert response.pagination.total == 0
    assert response.pagination.returned == 0


def test_pagination_default_limit(db_session):
    species = make_species(db_session, smiles="P", inchi_key=next_inchi_key("PAG"))
    make_species_entry(db_session, species)

    response = search_species(db_session, SpeciesSearchRequest(smiles="P"))

    assert response.pagination.offset == 0
    assert response.pagination.limit == 50


def test_sort_is_deterministic_across_two_calls(db_session):
    inchi_key = next_inchi_key("SORT")
    species = make_species(db_session, smiles="S", inchi_key=inchi_key)
    make_species_entry(db_session, species)

    r1 = search_species(db_session, SpeciesSearchRequest(smiles="S"))
    r2 = search_species(db_session, SpeciesSearchRequest(smiles="S"))

    assert r1.model_dump() == r2.model_dump()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_client_supplied_sort_rejected(db_session):
    with pytest.raises(ValueError, match="client_sort_not_supported"):
        search_species(db_session, SpeciesSearchRequest(smiles="X", sort="anything"))


def test_unknown_include_token_rejected(db_session):
    with pytest.raises(ValueError, match="unknown_include_token"):
        search_species(
            db_session, SpeciesSearchRequest(smiles="X", include=["banana"])
        )


def test_limit_above_the_cap_is_rejected(db_session):
    """``limit_too_large``, not ``invalid_pagination``.

    The request schema puts no upper bound on ``limit``, so a POST body
    reaches this branch against the shipped configuration -- unlike a GET,
    where ``Query(le=200)`` refuses it first.
    """
    with pytest.raises(ValueError, match="limit_too_large"):
        search_species(db_session, SpeciesSearchRequest(smiles="X", limit=999))


def test_a_malformed_limit_is_still_invalid_pagination(db_session):
    """The code that stayed. A limit below one is a caller bug, not policy."""
    with pytest.raises(ValueError, match="invalid_pagination"):
        search_species(db_session, SpeciesSearchRequest(smiles="X", limit=0))


# ---------------------------------------------------------------------------
# Availability + include sections
# ---------------------------------------------------------------------------


def test_availability_reports_thermo_when_attached(db_session):
    species = make_species(db_session, smiles="CCC", inchi_key=next_inchi_key("AV"))
    entry = make_species_entry(db_session, species)
    make_thermo_scalar(db_session, species_entry=entry)

    response = search_species(db_session, SpeciesSearchRequest(smiles="CCC"))

    avail = response.records[0].entries[0].availability
    assert avail.has_thermo is True
    assert avail.has_statmech is False


def test_include_thermo_populates_thermo_summary_with_refs(db_session):
    species = make_species(
        db_session, smiles="CCCC", inchi_key=next_inchi_key("INCT")
    )
    entry = make_species_entry(db_session, species)
    thermo = make_thermo_scalar(db_session, species_entry=entry)

    response = search_species(
        db_session,
        SpeciesSearchRequest(smiles="CCCC", include=["thermo"]),
    )

    summary = response.records[0].entries[0].thermo_summary
    assert summary is not None
    assert summary.refs == [thermo.public_ref]


# ---------------------------------------------------------------------------
# Collapse / pagination total semantics
# ---------------------------------------------------------------------------


def test_a_smiles_search_matches_every_multiplicity_and_the_generator_skips_taken_smiles(
    db_session, monkeypatch
):
    """Why a leftover row breaks a test that searches by a generated SMILES, and the check that prevents it.

    The search matches the identity key and the drawn charge, at every multiplicity unless ``multiplicity`` is
    supplied. So a committed row with the same SMILES at another multiplicity is a second, correct hit.
    ``unique_smiles(session)`` therefore skips a SMILES any row has.

    Kills: a generator that hands out a SMILES a committed row already holds.
    """
    from tests.services.scientific_read import _factories

    taken = unique_smiles()
    monkeypatch.setattr(_factories, "_SMILES_COUNTER", _factories._SMILES_COUNTER - 1)  # the next call would repeat it
    leftover = make_species(db_session, smiles=taken, charge=0, multiplicity=3, inchi_key=next_inchi_key("LEFTOVR"))
    assert unique_smiles(db_session) != taken
    mine = make_species(db_session, smiles=taken, inchi_key=next_inchi_key("MINE"))
    both = search_species(db_session, SpeciesSearchRequest(smiles=taken))
    assert {r.species_id for r in both.records} == {leftover.id, mine.id}
    only_mine = search_species(db_session, SpeciesSearchRequest(smiles=taken, charge=0, multiplicity=1))
    assert [r.species_id for r in only_mine.records] == [mine.id]


def test_generated_smiles_stay_within_the_request_bound_and_distinct(monkeypatch):
    """A long run must not outgrow the 2048-character SMILES bound of the search request.

    Kills: ``"C" * n`` for every n (the failure that depended on how many species earlier tests had made).

    The generated string for every n over the range is checked as plain text (bound, distinctness, unequal arms, which
    is what keeps two n from canonicalising to one species). ``unique_smiles`` itself, which canonicalises with RDKit
    and costs time on a long chain, runs on the values where the scheme changes: the switch away from the linear
    chains, each rollover of the right arm, the longest value, and the last.
    """
    from tests.services.scientific_read import _factories

    limit = _factories._LINEAR_LIMIT
    ns = range(limit - 2, limit + 2498)
    raw = [_factories._smiles_for(n) for n in ns]
    assert len(set(raw)) == len(raw)
    assert max(len(v) for v in raw) <= 2048
    for n, value in zip(ns, raw, strict=True):
        if n > limit:
            left, right = value.split("[Si]")
            assert set(left) == {"C"} and set(right) == {"C"}
            assert len(left) < len(right), (n, "equal or swapped arms canonicalise to one species")

    longest = max(ns, key=lambda n: len(_factories._smiles_for(n)))
    sampled = {
        *range(limit - 3, limit + 4),
        *range(limit + 995, limit + 1003),
        *range(limit + 1995, limit + 2003),
        longest,
        ns[-1],
    } & set(ns)
    produced = {}
    for n in sorted(sampled):
        monkeypatch.setattr(_factories, "_SMILES_COUNTER", n - 1)
        produced[n] = unique_smiles()
    assert len(set(produced.values())) == len(produced)
    assert max(len(v) for v in produced.values()) <= 2048
    for n, value in produced.items():
        assert len(value) == len(_factories._smiles_for(n)), (n, "the canonical form is as long as the raw one")
    SpeciesSearchRequest(smiles=produced[ns[-1]])
    SpeciesSearchRequest(smiles=produced[longest])
