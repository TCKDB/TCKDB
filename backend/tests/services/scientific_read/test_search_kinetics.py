"""Service-layer tests for search_kinetics (chemistry-first kinetics search)."""

from __future__ import annotations

import pytest

from app.db.models.common import (
    EntryOrientation,
    ReactionOrientationQuery,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.schemas.reads.scientific_kinetics_search import KineticsSearchRequest
from app.schemas.reads.scientific_reactions import (
    ReactionMatchMode,
)
from app.services.scientific_read.kinetics_search import search_kinetics
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
    set_review,
    unbacked,
)

make_kinetics = unbacked(make_kinetics)


def _setup_reaction_with_kinetics(
    db_session,
    *,
    reactant_smiles: str = "A",
    product_smiles: str = "B",
    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed,
):
    rs = make_species(db_session, smiles=reactant_smiles, inchi_key=next_inchi_key("KSR"))
    ps = make_species(db_session, smiles=product_smiles, inchi_key=next_inchi_key("KSP"))
    chem = make_chem_reaction(db_session, reactants=[rs], products=[ps])
    entry = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, rs)],
        product_entries=[make_species_entry(db_session, ps)],
    )
    k = make_kinetics(
        db_session, reaction_entry=entry, scientific_origin=scientific_origin
    )
    return chem, entry, k


# ---------------------------------------------------------------------------
# Identity resolution + composition
# ---------------------------------------------------------------------------


def test_search_returns_kinetics_with_reaction_context(db_session):
    chem, entry, k = _setup_reaction_with_kinetics(
        db_session, reactant_smiles="X1", product_smiles="Y1"
    )

    response = search_kinetics(
        db_session,
        KineticsSearchRequest(reactants=["X1"], products=["Y1"]),
    )

    assert len(response.records) == 1
    rec = response.records[0]
    assert rec.reaction.reaction_id == chem.id
    assert rec.reaction.reaction_entry_id == entry.id
    assert rec.kinetics.kinetics_id == k.id


def test_search_records_carry_entry_orientation(db_session):
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="X2", product_smiles="Y2"
    )

    response = search_kinetics(
        db_session,
        KineticsSearchRequest(
            reactants=["Y2"],
            products=["X2"],
            orientation=ReactionOrientationQuery.any,
        ),
    )

    assert len(response.records) == 1
    assert response.records[0].reaction.entry_orientation == EntryOrientation.opposite


def test_search_returns_empty_when_no_matching_reaction(db_session):
    response = search_kinetics(
        db_session,
        KineticsSearchRequest(reactants=["NEVER_X"], products=["NEVER_Y"]),
    )
    assert response.records == []
    assert response.pagination.total == 0


# ---------------------------------------------------------------------------
# Non-TS-backed kinetics
# ---------------------------------------------------------------------------


def test_non_ts_backed_kinetics_provenance_is_null(db_session):
    _setup_reaction_with_kinetics(
        db_session,
        reactant_smiles="EXP1",
        product_smiles="EXP2",
        scientific_origin=ScientificOriginKind.experimental,
    )

    response = search_kinetics(
        db_session,
        KineticsSearchRequest(reactants=["EXP1"], products=["EXP2"]),
    )

    rec = response.records[0]
    assert rec.kinetics.scientific_origin == ScientificOriginKind.experimental
    p = rec.kinetics.provenance
    assert p.transition_state_entry_id is None
    assert p.ts_opt_calculation_id is None
    assert p.path_search is None


# ---------------------------------------------------------------------------
# Collapse + pagination
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Review (shallow on the kinetics record)
# ---------------------------------------------------------------------------


def test_min_review_status_filters_kinetics_record_only(db_session):
    chem, entry, k = _setup_reaction_with_kinetics(
        db_session, reactant_smiles="REV1", product_smiles="REV2"
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k.id,
        status=RecordReviewStatus.approved,
    )
    k2 = make_kinetics(db_session, reaction_entry=entry, ea_kj_mol=20.0)
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k2.id,
        status=RecordReviewStatus.under_review,
    )

    response = search_kinetics(
        db_session,
        KineticsSearchRequest(
            reactants=["REV1"],
            products=["REV2"],
            min_review_status=RecordReviewStatus.approved,
        ),
    )

    assert [r.kinetics.kinetics_id for r in response.records] == [k.id]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_direction_exact_not_in_v0_enum(db_session):
    """direction=exact is not a legal enum value in v0."""
    with pytest.raises(ValueError):
        KineticsSearchRequest(
            reactants=["A"], products=["B"], direction="exact"
        )


def test_client_supplied_sort_rejected(db_session):
    with pytest.raises(ValueError, match="client_sort_not_supported"):
        search_kinetics(
            db_session,
            KineticsSearchRequest(
                reactants=["A"], products=["B"], sort="anything"
            ),
        )


def test_unknown_include_token_rejected(db_session):
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="IK1", product_smiles="IK2"
    )
    with pytest.raises(ValueError, match="unknown_include_token"):
        search_kinetics(
            db_session,
            KineticsSearchRequest(
                reactants=["IK1"], products=["IK2"], include=["banana"]
            ),
        )


def test_temperature_min_greater_than_max_rejected(db_session):
    with pytest.raises(ValueError, match="invalid_temperature_range"):
        search_kinetics(
            db_session,
            KineticsSearchRequest(
                reactants=["A"],
                products=["B"],
                coverage_temperature_min_k=2000.0,
                coverage_temperature_max_k=300.0,
            ),
        )


def test_sort_is_deterministic_across_calls(db_session):
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="DET1", product_smiles="DET2"
    )

    r1 = search_kinetics(
        db_session, KineticsSearchRequest(reactants=["DET1"], products=["DET2"])
    )
    r2 = search_kinetics(
        db_session, KineticsSearchRequest(reactants=["DET1"], products=["DET2"])
    )
    assert r1.model_dump() == r2.model_dump()


# ---------------------------------------------------------------------------
# match=contains vs match=exact
#
# Reaction identity here is resolved by delegating to ``search_reactions``,
# so the semantics are inherited rather than reimplemented. These tests pin
# that the delegation actually carries ``match`` through — a kinetics search
# that quietly dropped it would fall back to the server default and give a
# different answer than the caller asked for.
# ---------------------------------------------------------------------------


def test_reactants_only_kinetics_search_finds_the_reaction(db_session):
    """"What rate coefficients do we have for reactions consuming X?"."""
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="KCT_A", product_smiles="KCT_B"
    )

    response = search_kinetics(db_session, KineticsSearchRequest(reactants=["KCT_A"]))

    assert len(response.records) == 1


def test_products_only_kinetics_search_finds_the_reaction(db_session):
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="KPO_A", product_smiles="KPO_B"
    )

    response = search_kinetics(db_session, KineticsSearchRequest(products=["KPO_B"]))

    assert len(response.records) == 1


def test_kinetics_match_exact_rejects_a_one_sided_query(db_session):
    """``match=exact`` reaches the reaction service, so it must still bite."""
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="KEX_A", product_smiles="KEX_B"
    )

    partial = search_kinetics(
        db_session,
        KineticsSearchRequest(
            reactants=["KEX_A"], match=ReactionMatchMode.exact
        ),
    )
    whole = search_kinetics(
        db_session,
        KineticsSearchRequest(
            reactants=["KEX_A"],
            products=["KEX_B"],
            match=ReactionMatchMode.exact,
        ),
    )

    assert partial.records == []
    assert len(whole.records) == 1


def test_kinetics_filter_echo_reports_the_match_mode(db_session):
    _setup_reaction_with_kinetics(
        db_session, reactant_smiles="KEC_A", product_smiles="KEC_B"
    )

    response = search_kinetics(db_session, KineticsSearchRequest(reactants=["KEC_A"]))

    assert response.request.filter["match"] == "contains"


def test_search_records_carry_the_entry_deposit_position_beyond_page_one_and_past_an_entry_with_no_visible_record(db_session):
    rs = make_species(db_session, smiles="DP1", inchi_key=next_inchi_key("DPR"))
    ps = make_species(db_session, smiles="DP2", inchi_key=next_inchi_key("DPP"))
    chem = make_chem_reaction(db_session, reactants=[rs], products=[ps])
    reactant_entry = make_species_entry(db_session, rs)
    product_entry = make_species_entry(db_session, ps)
    entries = [
        make_reaction_entry(db_session, reaction=chem, reactant_entries=[reactant_entry], product_entries=[product_entry])
        for _ in range(4)
    ]
    records = [make_kinetics(db_session, reaction_entry=entry) for entry in entries]
    # The second entry has no visible record, so it is absent from the results and leaves a gap in the numbering.
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=records[1].id,
        status=RecordReviewStatus.rejected,
    )

    seen: dict[int, int] = {}
    for offset in (0, 2):
        page = search_kinetics(db_session, KineticsSearchRequest(reactants=["DP1"], products=["DP2"], limit=2, offset=offset))
        assert len(page.records) <= 2
        seen.update({rec.reaction.reaction_entry_id: rec.reaction.deposit_position for rec in page.records})

    assert seen == {entries[0].id: 1, entries[2].id: 3, entries[3].id: 4}
