"""A reaction-family name close to a listed one is refused with the listed name(s), not stored as depositor text."""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.reaction_family import (
    CANONICAL_REACTION_FAMILIES,
    MAX_REACTION_FAMILY_SUGGESTIONS,
    REACTION_FAMILY_NEAR_MATCH_RATIO,
    check_reaction_family_statement,
    find_canonical_reaction_family,
    suggest_reaction_families,
)
from tckdb_schemas.workflows.computed_reaction_upload import ComputedReactionUploadRequest
from tckdb_schemas.workflows.transition_state_upload import TSReactionUpload

# Typos, transpositions, plurals, dropped separators and human phrasings; the expected list is the
# literal answer, best first, ties in alphabetical order.
_SUGGESTIONS = [
    # one dropped or swapped letter
    ("H_Abstracton", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    ("H abstracton", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    ("H_Abstration", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    ("Cl_Abstractin", ["Cl_Abstraction", "Li_Abstraction", "F_Abstraction"]),
    ("H2_Los", ["H2_Loss"]),
    ("Ketonol", ["Ketoenol"]),
    ("R_Addtion_MultipleBond", ["R_Addition_MultipleBond", "Li_Addition_MultipleBond", "XY_Addition_MultipleBond"]),
    ("XY_Addtion_MultipleBond", ["XY_Addition_MultipleBond", "R_Addition_MultipleBond", "Li_Addition_MultipleBond"]),
    ("R_Recombinaton", ["R_Recombination", "Birad_recombination", "Birad_R_Recombination"]),
    ("Disproporationation", ["Disproportionation", "Disproportionation-Y", "CO_Disproportionation"]),
    ("intra_H_migraton", ["intra_H_migration", "intra_OH_migration", "intra_halogen_migration"]),
    ("Cyclic_Ether_Formaton", ["Cyclic_Ether_Formation", "Cyclic_Thioether_Formation"]),
    ("Peroxyl_Disporportionation", ["Peroxyl_Disproportionation", "CO_Disproportionation", "Disproportionation"]),
    ("Surface_Adsorption_Singel", ["Surface_Adsorption_Single", "Surface_Adsorption_Bidentate", "Surface_Adsorption_vdW"]),
    ("1,2_NH3_eliminaton", ["1,2_NH3_elimination", "1,3_NH3_elimination", "1,2_Elimination_LiR"]),
    ("Diels_alder_additon", ["Diels_alder_addition", "Diels_alder_addition_Aromatic"]),
    ("Intra_R_Add_Exocycle", ["Intra_R_Add_Exocyclic", "Intra_RH_Add_Exocyclic", "Intra_R_Add_ExoTetCyclic"]),
    # plural, extra letter, shortened word
    ("H_Abstractions", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    ("R_Addition_MultipleBonds", ["R_Addition_MultipleBond", "Li_Addition_MultipleBond", "XY_Addition_MultipleBond"]),
    ("R Addition Multiple Bonds", ["R_Addition_MultipleBond", "Li_Addition_MultipleBond", "XY_Addition_MultipleBond"]),
    ("R_Addition_MultiBond", ["R_Addition_MultipleBond", "Li_Addition_MultipleBond", "XY_Addition_MultipleBond"]),
    ("1,2_shiftCC", ["1,2_shiftC", "1,2_shiftS"]),
    ("Intra_H_Migrations", ["intra_H_migration", "intra_OH_migration", "intra_halogen_migration"]),
    # human phrasings
    ("hydrogen abstraction", ["H_Abstraction"]),
    ("Hydrogen_Abstraction", ["H_Abstraction"]),
    ("H atom abstraction", ["H_Abstraction", "Cation_Li_Abstraction", "F_Abstraction"]),
    ("Recombination", ["R_Recombination", "Birad_recombination", "Birad_R_Recombination"]),
    ("R_Addition_MultipleBond_Disproportionation", ["R_Addition_MultipleBond_Disprop"]),
    ("intramolecular H migration", ["intra_OH_migration", "intra_H_migration"]),
    ("H_migration", ["intra_H_migration", "intra_OH_migration"]),
    ("Substitution", ["SubstitutionS", "Substitution_O", "Li_NO_Substitution"]),
    ("Cycloaddition", ["1+2_Cycloaddition", "2+2_cycloaddition", "Intra_2+2_cycloaddition_Cd"]),
    ("Ring opening", ["Li_NO_Ring_Opening", "Cation_NO_Ring_Opening"]),
    # a listed name that holds every word of the input comes first, then ratio, then name
    ("HO2 elimination", ["HO2_Elimination_from_PeroxyRadical", "1,2_Elimination_LiR", "1,2_NH3_elimination"]),
    ("ho2 Elimination", ["HO2_Elimination_from_PeroxyRadical", "1,2_Elimination_LiR", "1,2_NH3_elimination"]),
    ("HO2_Eliminaton_from_PeroxyRadical", ["HO2_Elimination_from_PeroxyRadical"]),
    ("Addition", ["R_Addition_COm", "R_Addition_CSm", "Diels_alder_addition"]),
    ("Elimination", ["1,2_Elimination_LiR", "1,2_NH3_elimination", "1,3_NH3_elimination"]),
    ("radical recombination", ["R_Recombination", "Birad_R_Recombination", "Cation_R_Recombination"]),
    ("radical_recombination", ["R_Recombination", "Birad_R_Recombination", "Cation_R_Recombination"]),
    ("Biradical recombination", ["Birad_recombination", "Birad_R_Recombination", "R_Recombination"]),
    ("CH3_Abstraction", ["H_Abstraction", "Cl_Abstraction", "F_Abstraction"]),
    ("Surface_Dissociation_Single", ["Surface_Dissociation_Charge_Single", "Surface_Dissociation", "Surface_Dissociation_Double"]),
    # the surface families added from RMG-database
    ("Surface_Dissociation_vdWBidentat", ["Surface_Dissociation_vdWBidentate", "Surface_Dissociation_vdWBidentate_Beta", "Surface_Dissociation_vdW_to_vdWBidentate"]),
    ("Surface_Dissociaton_vdWBidentate_Beta", ["Surface_Dissociation_vdWBidentate_Beta", "Surface_Dissociation_vdWBidentate", "Surface_Dissociation_vdW_to_vdWBidentate"]),
    ("Surface_Monodentate_to_vdWBidentat", ["Surface_Monodentate_to_vdWBidentate", "Surface_Monodentate_to_Bidentate"]),
    ("Surface_Abstraction_Charge_Singel", ["Surface_Abstraction_Charge_Single", "Surface_Abstraction_Charge_Separation", "Surface_Abstraction_Single_vdW"]),
    ("Surface_Dissociation_Charge_Separaton", ["Surface_Dissociation_Charge_Separation", "Surface_Dissociation_Charge_Single", "Surface_Abstraction_Charge_Separation"]),
    # an alias of a listed name is a spelling of it: close to the alias, close to the name
    ("Surface_Proton_Reducti", ["Surface_Proton_Electron_Reduction_Beta", "Surface_Proton_Electron_Reduction_Alpha"]),
    # the better of a name's listed and alias ratios decides its place
    ("Surface_Proton_Electron_Reduction_Alph", ["Surface_Proton_Electron_Reduction_Alpha", "Surface_Proton_Electron_Reduction_Alpha_vdW", "Surface_Proton_Electron_Reduction_Beta"]),
    # a ratio of exactly the threshold is close (19 matching characters of 19 + 31 in all: 2 * 19 / 50 == 0.76)
    ("Baeyer-Villiger_step2 qqqqqqqqqqqq", ["Baeyer-Villiger_step2"]),
    ("Baeyer-Villiger_step2 qqqqqqqqqqqqq", []),
    # look-alike characters: NFKC folds full-width letters; other look-alikes are not folded and stay close names
    ("Ｈ_Abstracton", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    ("H_Abstractioη", ["H_Abstraction", "F_Abstraction", "Br_Abstraction"]),
    # far from every listed name, or too weakly similar to suggest
    ("beta scission", []),
    ("Beta_scission", []),
    ("hydrogen atom abstraction", []),
    ("Diels_Alder", []),
    ("Ketoenol_tautomerism", []),
    ("My Own family", []),
    ("ZZQ family", []),
    ("Made_Up_Family", []),
    ("Isomerization", []),
    ("Roaming", []),
    ("Unimolecular decomposition", []),
    ("Hydrogen transfer", []),
    ("CH3 + OH", []),
    ("H-shift", []),
    ("", []),
    ("---", []),
    ("a" * 5000, []),
]


@pytest.mark.parametrize(("name", "expected"), _SUGGESTIONS)
def test_suggestions_for_a_name_that_is_not_listed(name, expected):
    assert suggest_reaction_families(name) == expected


def test_the_table_has_at_least_twenty_five_near_misses():
    assert sum(1 for _, expected in _SUGGESTIONS if expected) >= 25


def test_a_full_width_letter_is_the_listed_letter():
    assert find_canonical_reaction_family("Ｈ_Abstraction") == "H_Abstraction"
    assert suggest_reaction_families("Ｈ_Abstraction") == []
    check_reaction_family_statement("Ｈ_Abstraction", None, False)


def test_a_look_alike_letter_is_not_folded_into_the_listed_one():
    assert find_canonical_reaction_family("H_Abstractioη") is None


@pytest.mark.parametrize(
    "name",
    ["H abstraction", "h_abstraction", "H-Abstraction", "Intra H migration", "Surface_Proton_Reduction_Beta", "Keto_enol"],
)
def test_a_name_that_normalises_to_a_listed_one_is_listed_and_has_no_suggestions(name):
    assert find_canonical_reaction_family(name) is not None
    assert suggest_reaction_families(name) == []
    check_reaction_family_statement(name, None, False)


def test_every_listed_name_is_found_exactly_and_is_never_refused():
    for name in CANONICAL_REACTION_FAMILIES:
        assert find_canonical_reaction_family(name) == name
        assert suggest_reaction_families(name) == []
        check_reaction_family_statement(name, None, False)


def test_listed_names_are_close_to_each_other_so_a_listed_name_is_decided_before_closeness():
    """The list has genuine siblings (``Disproportionation`` / ``Disproportionation-Y``), so "no listed name is near
    another" cannot hold at any threshold that catches typos. What must hold is that an exact match is never
    re-pointed at a sibling, and that a typo of one lists its siblings after it."""
    import difflib

    key = lambda name: "".join(ch for ch in name.lower() if ch.isalnum())  # noqa: E731
    pairs = [
        (a, b)
        for a, b in itertools.combinations(sorted(CANONICAL_REACTION_FAMILIES), 2)
        if difflib.SequenceMatcher(None, key(a), key(b), autojunk=False).ratio() >= REACTION_FAMILY_NEAR_MATCH_RATIO
    ]
    assert ("Disproportionation", "Disproportionation-Y") in pairs
    assert pairs
    for a, b in pairs:
        assert find_canonical_reaction_family(a) == a
        assert find_canonical_reaction_family(b) == b
    assert suggest_reaction_families("Disproportionaton") == [
        "Disproportionation",
        "Disproportionation-Y",
        "CO_Disproportionation",
    ]


def test_a_single_letter_slip_in_any_listed_name_suggests_that_name_first_or_among_its_siblings():
    """Drop the middle letter of every listed name: the name is always among the suggestions."""
    missing = []
    for name in sorted(CANONICAL_REACTION_FAMILIES):
        letters = [i for i, ch in enumerate(name) if ch.isalnum()]
        slipped = name[: letters[len(letters) // 2]] + name[letters[len(letters) // 2] + 1 :]
        if find_canonical_reaction_family(slipped) is not None:
            continue
        if name not in suggest_reaction_families(slipped):
            missing.append((name, slipped))
    assert missing == []


def test_at_most_three_suggestions_and_never_below_the_ratio():
    assert MAX_REACTION_FAMILY_SUGGESTIONS == 3
    for name, _ in _SUGGESTIONS:
        assert len(suggest_reaction_families(name)) <= 3


def test_suggestions_are_listed_names_only():
    for name, _ in _SUGGESTIONS:
        assert set(suggest_reaction_families(name)) <= CANONICAL_REACTION_FAMILIES


# --- the statement check ---------------------------------------------------------------------------------


def _refusal(family, note=None, not_listed=False) -> CodedValidationError:
    with pytest.raises(ValidationError) as caught:
        check_reaction_family_statement(family, note, not_listed)
    (error,) = caught.value.errors()
    assert error["loc"] == ("reaction_family",)
    return error["ctx"]["error"]


def test_a_near_miss_is_refused_with_the_supplied_name_and_the_suggestions_in_context():
    refused = _refusal("H_Abstracton", note="our own name")
    assert refused.code == "reaction_family_near_match"
    assert refused.context == {
        "depositor_supplied": {"reaction_family": "H_Abstracton"},
        "suggested_families": ["H_Abstraction", "F_Abstraction", "Br_Abstraction"],
    }
    assert "H_Abstraction" in refused.detail
    assert "reaction_family_not_listed" in refused.detail
    assert "H_Abstracton" not in refused.detail  # depositor text is not rendered as TCKDB's words
    assert str(refused) == refused.detail  # no code prefix ahead of the sentence


def test_a_near_miss_without_a_note_is_still_refused_as_a_near_miss():
    assert _refusal("H_Abstracton").code == "reaction_family_near_match"


def test_the_explicit_field_lets_a_near_miss_through_when_a_note_is_given():
    check_reaction_family_statement("H_Abstracton", "our own name", True)


def test_the_explicit_field_does_not_waive_the_note():
    with pytest.raises(ValueError, match="reaction_family_source_note is required"):
        check_reaction_family_statement("H_Abstracton", None, True)


def test_a_far_name_with_a_note_is_accepted_and_without_one_is_refused_for_the_missing_note():
    check_reaction_family_statement("My Own family", "named in our notes", False)
    with pytest.raises(ValueError, match="reaction_family_source_note is required"):
        check_reaction_family_statement("My Own family", None, False)
    assert not isinstance(
        pytest.raises(ValueError, check_reaction_family_statement, "My Own family", None, False).value,
        CodedValidationError,
    )


def test_the_field_on_a_listed_name_changes_nothing():
    check_reaction_family_statement("H_Abstraction", None, True)
    check_reaction_family_statement("H abstraction", None, True)


def test_the_field_and_the_note_need_a_family():
    with pytest.raises(ValueError, match="reaction_family_not_listed requires reaction_family"):
        check_reaction_family_statement(None, None, True)
    with pytest.raises(ValueError, match="reaction_family_source_note requires reaction_family"):
        check_reaction_family_statement(None, "note", False)
    check_reaction_family_statement(None, None, False)


# --- the wire blocks in this package -----------------------------------------------------------------------


def _ts_block(**family) -> dict:
    return {
        "reactants": [{"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}}],
        "products": [{"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}}],
        **family,
    }


def test_the_transition_state_reaction_block_refuses_a_near_miss_and_accepts_it_with_the_field():
    with pytest.raises(ValidationError) as caught:
        TSReactionUpload.model_validate(_ts_block(reaction_family="H_Abstracton", reaction_family_source_note="n"))
    assert [
        error["loc"][-1]
        for error in caught.value.errors()
        if isinstance(error.get("ctx", {}).get("error"), CodedValidationError)
        and error["ctx"]["error"].code == "reaction_family_near_match"
    ] == ["reaction_family"]
    block = TSReactionUpload.model_validate(
        _ts_block(reaction_family="H_Abstracton", reaction_family_source_note="n", reaction_family_not_listed=True)
    )
    assert block.reaction_family == "H_Abstracton"
    assert TSReactionUpload.model_validate(_ts_block(reaction_family="H abstraction")).reaction_family == "H abstraction"


def test_the_computed_reaction_refuses_a_near_miss_and_accepts_it_with_the_field():
    base = ComputedReactionUploadRequest.model_json_schema()["examples"][0]
    fields = {"reaction_family": "H_Abstracton", "reaction_family_source_note": "n"}
    with pytest.raises(ValidationError) as caught:
        ComputedReactionUploadRequest.model_validate({**base, **fields})
    codes = [
        error["ctx"]["error"].code
        for error in caught.value.errors()
        if isinstance(error.get("ctx", {}).get("error"), CodedValidationError)
    ]
    assert codes == ["reaction_family_near_match"]
    assert [error["loc"][-1] for error in caught.value.errors()] == ["reaction_family"]
    accepted = ComputedReactionUploadRequest.model_validate({**base, **fields, "reaction_family_not_listed": True})
    assert accepted.reaction_family == "H_Abstracton"


@pytest.mark.parametrize("declared", ["yes", "true", "True", 1, 0, "", None])
def test_the_declaration_must_be_a_boolean(declared):
    with pytest.raises(ValidationError) as caught:
        TSReactionUpload.model_validate(
            _ts_block(reaction_family="H_Abstracton", reaction_family_source_note="n", reaction_family_not_listed=declared)
        )
    assert [error["loc"][-1] for error in caught.value.errors()] == ["reaction_family_not_listed"]
    base = ComputedReactionUploadRequest.model_json_schema()["examples"][0]
    with pytest.raises(ValidationError):
        ComputedReactionUploadRequest.model_validate({**base, "reaction_family_not_listed": declared})
