"""The three reaction families TCKDB defines, and the rule that an RMG family is derived first."""

from __future__ import annotations

import pytest

from app.chemistry.reaction_families.derivation import Limits
from app.chemistry.reaction_families.reaction import (
    AtomMapInput,
    MapGeometry,
    ParticipantInput,
    derive_reaction,
)

H2_11 = "TCKDB_1,1_H2_elimination"
H2_12 = "TCKDB_1,2_H2_elimination"
SHIFT = "TCKDB_1,2_H_shift"
TCKDB = {H2_11, H2_12, SHIFT}

H2 = ("[H][H]", 1)


def side(*specs: tuple[str, int]) -> list[ParticipantInput]:
    return [ParticipantInput(smiles, 0, multiplicity, True) for smiles, multiplicity in specs]


def derive(reactants, products, **kwargs):
    return derive_reaction(side(*reactants), side(*products), with_evidence=False, **kwargs)


def names(result) -> set[str]:
    return {m.family for m in result.matches}


REQUIRED = [
    ([("NN", 1)], [H2, ("[N-]=[NH2+]", 1)], {H2_11}),
    ([("[NH-][NH3+]", 1)], [H2, ("N=N", 1)], {H2_11}),
    ([("[N-][NH3+]", 2)], [H2, ("[N]=N", 2)], {H2_11}),
    ([("NN", 1)], [H2, ("N=N", 1)], {H2_12}),
    ([("NN", 1)], [("[NH-][NH3+]", 1)], {SHIFT}),
]


@pytest.mark.parametrize("reactants,products,expected", REQUIRED, ids=lambda v: str(v))
@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
def test_a_required_reaction_derives_exactly_its_family(reactants, products, expected, reverse) -> None:
    left, right = (products, reactants) if reverse else (reactants, products)
    result = derive(left, right)
    assert result.status == "derived"
    assert names(result) == expected, (result.matches, result.inconclusive)


@pytest.mark.parametrize(
    "reactants,products,expected",
    [
        ([("NO", 1)], [H2, ("N=O", 1)], {H2_12}),
        ([("[SiH4]", 1)], [H2, ("[SiH2]", 1)], {H2_11}),
        ([("[C-]#[NH+]", 1)], [("C#N", 1)], {SHIFT}),
        ([("NO", 1)], [("[NH3+][O-]", 1)], {SHIFT}),
        ([("CC", 1)], [("C=C", 1), H2], {H2_12}),
        ([("CC", 1)], [("C[CH]", 1), H2], {H2_11}),
    ],
    ids=["hydroxylamine_12", "silane_11", "isocyanide_shift", "ammonia_oxide_shift", "ethene", "ethylidene"],
)
def test_the_families_are_general_rules_not_the_five_reactions(reactants, products, expected) -> None:
    result = derive(reactants, products)
    assert names(result) == expected, (result.matches, result.inconclusive)


def test_a_triplet_carbene_from_methane_fits_no_family() -> None:
    result = derive([("C", 1)], [("[CH2]", 3), H2])
    assert names(result) == set()


RMG_FIRST = [
    ([("CC[CH2]", 2)], [("C[CH]C", 2)], "intra_H_migration"),
    ([("C[O]", 2)], [("[CH2]O", 2)], "intra_H_migration"),
    ([("[NH]N", 2)], [("[N-][NH3+]", 2)], "intra_H_migration"),
    ([("C=CO", 1)], [("CC=O", 1)], "Ketoenol"),
    ([("CCCl", 1)], [("C=C", 1), ("Cl", 1)], "XY_Addition_MultipleBond"),
    ([("C", 1)], [("[CH2]", 1), H2], "1,2_Insertion_carbene"),
    ([("C=O", 1)], [("[C-]#[O+]", 1), H2], "1,2_Insertion_CO"),
    ([("O=CO", 1)], [("O=C=O", 1), H2], "1,3_Insertion_CO2"),
    ([("C1=CCC=CC1", 1)], [("c1ccccc1", 1), H2], None),
    ([("[C]=C", 1)], [("C#C", 1)], None),
    ([("C[CH]", 1)], [("C=C", 1)], None),
]


@pytest.mark.parametrize("reactants,products,family", RMG_FIRST, ids=lambda v: str(v))
def test_a_reaction_rmg_covers_gets_no_tckdb_family(reactants, products, family) -> None:
    result = derive(reactants, products)
    assert result.status == "derived"
    assert names(result), (reactants, result.inconclusive)
    assert not names(result) & TCKDB, names(result)
    if family is not None:
        assert family in names(result)


# Methane -> singlet methylene + H2: RMG's carbene insertion, and the shape of the TCKDB 1,1-elimination too.
CH4 = "C 0 0 0|H .63 .63 .63|H -.63 -.63 .63|H -.63 .63 -.63|H .63 -.63 -.63"
CH2 = "C 0 0 0|H .63 .63 .63|H -.63 -.63 .63"
MOL_H2 = "H 0 0 0|H 0 0 .74"


def _geometry(side_name: str, index: int, text: str) -> MapGeometry:
    rows = [line.split() for line in text.split("|")]
    return MapGeometry(
        side=side_name,
        participant_index=index,
        atom_indices=tuple(range(1, len(rows) + 1)),
        elements=tuple(r[0] for r in rows),
        coordinates=tuple((float(r[1]), float(r[2]), float(r[3])) for r in rows),
    )


def _map(reactant_texts, product_texts, reactant_ts, product_ts, key: int = 1) -> AtomMapInput:
    geometries, pairs = [], []
    for side_name, texts, numbers in (("reactant", reactant_texts, reactant_ts), ("product", product_texts, product_ts)):
        for index, (text, ts) in enumerate(zip(texts, numbers, strict=True), start=1):
            geometries.append(_geometry(side_name, index, text))
            pairs += [(side_name, index, atom, number) for atom, number in enumerate(ts, start=1)]
    return AtomMapInput(key, tuple(geometries), tuple(pairs))


def test_a_map_of_a_reaction_rmg_covers_gives_no_tckdb_match() -> None:
    atom_map = _map([CH4], [CH2, MOL_H2], [[1, 2, 3, 4, 5]], [[1, 2, 3], [4, 5]])
    result = derive([("C", 1)], [("[CH2]", 1), H2], maps=[atom_map])
    assert [m.status for m in result.maps] == ["used"]
    assert {(m.family, m.route) for m in result.matches} == {
        ("1,2_Insertion_carbene", "product_match"),
        ("1,2_Insertion_carbene", "atom_map"),
    }
    assert names(result) == names(derive([("C", 1)], [("[CH2]", 1), H2]))


# H2N-NH (radical) -> H2 + HN=N (radical). The two eliminations build the same products from different atoms.
N2H3 = "N 0 0 0|H -.34 .95 0|N 1.45 0 0|H 1.79 .95 0|H 1.79 -.48 .82"
N2H = "N 0 0 0|N 1.25 0 0|H 1.6 .95 0"
# saddle-point numbering: 1 = radical N, 2 = its H, 3 = the NH2 nitrogen, 4 and 5 = that nitrogen's H
N2H3_TS = [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "h2_ts,n2h_text,n2h_ts,family",
    [
        # both H of the NH2 nitrogen leave: the other nitrogen keeps its H
        ([4, 5], N2H, [3, 1, 2], H2_11),
        # one H from each nitrogen leaves: the NH2 nitrogen keeps one
        ([2, 4], N2H, [1, 3, 5], H2_12),
    ],
    ids=["one_one", "one_two"],
)
def test_an_ambiguous_reaction_lists_both_and_the_map_says_which_atoms_moved(h2_ts, n2h_text, n2h_ts, family) -> None:
    # N2H product is written N(bare)-N(H) with the H on the second nitrogen.
    atom_map = _map([N2H3], [MOL_H2, n2h_text], [N2H3_TS], [h2_ts, n2h_ts])
    result = derive([("[NH]N", 2)], [H2, ("[N]=N", 2)], maps=[atom_map])
    assert [m.status for m in result.maps] == ["used"]
    assert {m.family for m in result.matches if m.route == "product_match"} == {H2_11, H2_12}
    assert {m.family for m in result.matches if m.route == "atom_map"} == {family}


def test_an_rmg_family_searched_to_the_end_leaves_the_tckdb_one_and_nothing_open() -> None:
    """RMG-Py gives 1,2-dihydronaphthalene to naphthalene and H2 no family, so the TCKDB elimination is listed."""
    result = derive([("C1=Cc2ccccc2CC1", 1)], [("c1ccc2ccccc2c1", 1), H2])
    assert names(result) == {H2_12}
    assert result.inconclusive == {}


def test_an_inconclusive_rmg_family_does_not_hide_the_tckdb_one() -> None:
    result = derive(
        [("C1=Cc2ccccc2CC1", 1)],
        [("c1ccc2ccccc2c1", 1), H2],
        families=("Retroene", H2_12),
        limits=Limits(max_forms=1),
    )
    assert names(result) == {H2_12}
    assert result.inconclusive == {"Retroene": "resonance_form_limit"}


def test_withheld_families_are_named_for_the_declared_check() -> None:
    result = derive([("C", 1)], [("[CH2]", 1), H2])
    assert result.withheld == {H2_11}


@pytest.mark.parametrize(
    "reactants,products",
    [([("CC[CH2]", 2)], [("C[CH]C", 2)]), ([("C[O]", 2)], [("[CH2]O", 2)]), ([("[NH]N", 2)], [("[N-][NH3+]", 2)])],
    ids=["alkyl", "alkoxy", "hydrazinyl"],
)
def test_the_shift_template_does_not_describe_a_radical_shift(reactants, products) -> None:
    assert names(derive(reactants, products, families=(SHIFT,))) == set()


def test_an_elimination_across_a_benzene_ring_bond_is_read_from_the_aryne() -> None:
    result = derive([("c1ccccc1", 1)], [("C1#CC=CC=C1", 1), H2])
    assert names(result) == {H2_12}
