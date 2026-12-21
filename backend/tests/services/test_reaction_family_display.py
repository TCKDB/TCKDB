"""Display names for RMG reaction-family identifiers.

Every canonical family has a curated, sentence-case name, or is on the named
list of families shown as their raw identifier. The table is checked for
completeness, uniqueness and a single naming convention, and a sample of
families is pinned to names checked against their recipe.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.chemistry.reaction_family_display import (
    REACTION_FAMILY_NAMES,
    UNRESOLVED_FAMILIES,
    is_unresolved_reaction_family,
    reaction_family_display_name,
)
from app.db.models.reaction import ReactionFamily
from app.schemas.reaction_family import CANONICAL_REACTION_FAMILIES

# Families shown as their raw identifier because their recipe does not settle
# what they do. Anything added here must be added deliberately.
EXPECTED_UNRESOLVED_FAMILIES: frozenset[str] = frozenset()

# RMG shorthand that must never survive into a display name as a whole word.
RMG_SHORTHAND_TOKENS = frozenset(
    {
        "Birad",
        "Intra",
        "Add",
        "Disprop",
        "Bimolec",
        "vdW",
        "vdWBidentate",
        "COm",
        "CSm",
        "Cd",
        "Val6",
        "shiftC",
        "shiftS",
        "cat",
        "step1",
        "step2",
        "2F",
        "ExoTetCyclic",
        "EleyRideal",
        "MultipleBond",
        "PeroxyRadical",
        "LiR",
        "RH",
        "ROR",
        "RSR",
        "XY",
        "Ketoenol",
        "Retroene",
        "SubstitutionS",
    }
)

# Capitalised words allowed after the first word: proper nouns, and formulas.
PROPER_NOUNS = frozenset({"Diels", "Alder", "Baeyer", "Villiger", "Eley", "Rideal", "Korcek", "Criegee", "Russell", "Waals"})
FORMULA = re.compile(r"^(?:[A-Z][a-z]?\d*)+(?:-(?:[A-Z][a-z]?\d*)+)*$")

MAX_NAME_LENGTH = 80


def _words(name: str) -> list[str]:
    return [w.strip("()[],:") for w in name.split()]


# ---------------------------------------------------------------------------
# Completeness
# ---------------------------------------------------------------------------


def test_every_canonical_family_is_named_or_listed_unresolved():
    assert len(CANONICAL_REACTION_FAMILIES) == 134
    named = set(REACTION_FAMILY_NAMES)
    assert named | UNRESOLVED_FAMILIES == set(CANONICAL_REACTION_FAMILIES)
    assert not named & UNRESOLVED_FAMILIES


def test_unresolved_families_is_the_named_list():
    assert UNRESOLVED_FAMILIES == EXPECTED_UNRESOLVED_FAMILIES
    for identifier in UNRESOLVED_FAMILIES:
        assert is_unresolved_reaction_family(identifier)
        assert reaction_family_display_name(identifier) == identifier


def test_named_families_are_not_unresolved():
    for identifier in REACTION_FAMILY_NAMES:
        assert not is_unresolved_reaction_family(identifier)


def test_every_seeded_family_row_renders(db_session):
    """The display name has to survive the seeded rows, not just the constant."""
    names = list(db_session.scalars(select(ReactionFamily.name)))
    assert len(names) == 134
    assert set(names) == set(CANONICAL_REACTION_FAMILIES)
    for name in names:
        assert reaction_family_display_name(name)


def test_blank_name_is_rejected():
    with pytest.raises(ValueError):
        reaction_family_display_name("   ")


# ---------------------------------------------------------------------------
# Table properties
# ---------------------------------------------------------------------------


def test_names_are_unique():
    folded = [name.casefold() for name in REACTION_FAMILY_NAMES.values()]
    assert len(set(folded)) == len(folded)


def test_no_name_keeps_an_underscore_or_rmg_token():
    for identifier, name in REACTION_FAMILY_NAMES.items():
        assert "_" not in name, f"{identifier}: {name!r}"
        leaked = RMG_SHORTHAND_TOKENS & set(_words(name))
        assert not leaked, f"{identifier}: {name!r} keeps {sorted(leaked)}"


def test_names_follow_the_convention():
    for identifier, name in REACTION_FAMILY_NAMES.items():
        where = f"{identifier}: {name!r}"
        assert name.isascii(), where
        assert name == name.strip() and "  " not in name, where
        assert not name.endswith("."), where
        assert len(name) <= MAX_NAME_LENGTH, where
        first_letter = next(ch for ch in name if ch.isalpha())
        assert first_letter.isupper(), where
        words = _words(name)
        lead = next(i for i, w in enumerate(words) if any(ch.isalpha() for ch in w))
        for index, word in enumerate(words[lead:]):
            parts = word.split("-")
            for part_index, part in enumerate(parts):
                if not part or not part[0].isupper():
                    continue
                if index == 0 and not any(ch.isalpha() for p in parts[:part_index] for ch in p):
                    continue  # the sentence-initial capital
                assert FORMULA.match(part) or part in PROPER_NOUNS, f"{where} part {part!r} of {word!r}"


# ---------------------------------------------------------------------------
# Names checked against each family's recipe
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "identifier, expected",
    [
        ("Birad_R_Recombination", "Biradical-radical recombination"),
        ("Birad_recombination", "Intramolecular biradical recombination (ring closure)"),
        ("Li_Abstraction", "Fluorine or chlorine abstraction by a lithium atom"),
        ("Ketoenol", "Keto-enol tautomerism"),
        ("Intra_2+2_cycloaddition_Cd", "Electrocyclic ring closure of a 1,3-diene to a cyclobutene (4-pi)"),
        ("Intra_Diels_alder_monocyclic", "Electrocyclic ring closure of a hexatriene to a cyclohexadiene (6-pi)"),
        ("1,2_NH3_elimination", "1,1-Elimination of NH3 from a hydrazine-type N-N bond"),
        ("1,2_Insertion_CO", "1,2-Insertion of carbon monoxide or carbon monosulfide into a single bond"),
        ("CO_Disproportionation", "Disproportionation of a formyl or thioformyl radical to CO or CS"),
        ("HO2_Elimination_from_PeroxyRadical", "HO2 elimination from a peroxy radical"),
        ("R_Addition_COm", "Radical addition to carbon monoxide"),
        ("R_Addition_MultipleBond", "Radical addition to a multiple bond"),
        ("Intra_R_Add_Exocyclic", "Intramolecular radical addition (exocyclic)"),
        ("1,2_Insertion_carbene", "1,2-Insertion of a singlet carbene into a single bond"),
        ("Peroxyl_Termination", "Peroxy radical termination (Russell mechanism)"),
        ("H2_Loss", "H2 elimination from a 1,4-cyclohexadiene"),
        ("H_Abstraction", "Hydrogen abstraction"),
        ("intra_H_migration", "Intramolecular hydrogen migration"),
        ("Surface_Carbonate_2F_Decomposition", "Surface removal of two fluorine atoms from a cyclic carbonate"),
    ],
)
def test_recipe_verified_names(identifier, expected):
    assert reaction_family_display_name(identifier) == expected


# ---------------------------------------------------------------------------
# Identifiers outside the table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["Zzz_Abstraction", "  Zzz_Abstraction "])
def test_unknown_identifier_is_returned_verbatim(raw):
    assert reaction_family_display_name(raw) == "Zzz_Abstraction"
    assert is_unresolved_reaction_family(raw)


def test_surrounding_whitespace_is_ignored_for_a_known_identifier():
    assert reaction_family_display_name("  H_Abstraction ") == "Hydrogen abstraction"
