"""The cation families: their written reactions consume a free electron."""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest
from rdkit import Chem

from app.chemistry.reaction_families import derivation
from app.chemistry.reaction_families.reaction import Derivation, ParticipantInput, derive_reaction
from app.chemistry.reaction_families.structures import prepare_structure

Spec = tuple[str, int, int]  # smiles, charge, multiplicity

LI_CATION: Spec = ("[Li+]", 1, 1)


def electron() -> ParticipantInput:
    return ParticipantInput("[e-]", -1, 2, False, is_electron=True)


def participants(specs: list[Spec], electrons: int = 0) -> list[ParticipantInput]:
    return [ParticipantInput(s, c, m, True) for s, c, m in specs] + [electron() for _ in range(electrons)]


#: One reaction per family: the neutral partner and what it becomes with the lithium cation and one electron.
NAMED: dict[str, tuple[Spec, list[Spec]]] = {
    "Cation_Addition_MultipleBond": (("C=O", 0, 1), [("[CH2]O[Li]", 0, 2)]),
    "Cation_Addition_MultipleBond_Disprop": (("[CH2]COC=O", 0, 2), [("O=CO[Li]", 0, 1), ("C=C", 0, 1)]),
    "Cation_Li_Abstraction": (("C", 0, 1), [("[CH3]", 0, 2), ("[Li][H]", 0, 1)]),
    "Cation_NO_Ring_Opening": (("C1CO1", 0, 1), [("[CH2]CO[Li]", 0, 2)]),
    "Cation_NO_Substitution": (("CO", 0, 1), [("CO[Li]", 0, 1), ("[H]", 0, 2)]),
    "Cation_R_Recombination": (("[CH3]", 0, 2), [("[Li]C", 0, 1)]),
}


def families(result: Derivation) -> set[str]:
    return {m.family for m in result.matches}


def cation_families(result: Derivation) -> set[str]:
    return {name for name in families(result) if name.startswith("Cation_")}


def found(result: Derivation) -> set[tuple[str, str]]:
    return {(m.family, m.direction) for m in result.matches}


@pytest.mark.parametrize("family", sorted(NAMED))
@pytest.mark.parametrize("flipped", [False, True], ids=["as_written", "written_in_reverse"])
def test_a_named_reaction_derives_its_family_in_every_participant_order(family, flipped) -> None:
    partner, products = NAMED[family]
    left = [*participants([partner, LI_CATION]), electron()]
    right = participants(products)
    if flipped:
        left, right = right, left
    direction = "reverse" if flipped else "as_written"
    outputs = set()
    for reactants in itertools.permutations(left):
        for produced in itertools.permutations(right):
            result = derive_reaction(reactants, produced)
            assert result.status == "derived"
            assert found(result) == {(family, direction)}
            assert family in result.checked and family not in result.inconclusive
            outputs.add(tuple(m.evidence for m in result.matches))
    assert len(outputs) == 1
    (evidence,) = next(iter(outputs))
    assert "e-" not in evidence
    for half in evidence.split(">>"):
        assert Chem.MolFromSmiles(half, sanitize=False) is not None


WRONG = {
    "no_electron": lambda partner, products: (participants([partner, LI_CATION]), participants(products)),
    "two_electrons": lambda partner, products: (participants([partner, LI_CATION], 2), participants(products)),
    "neutral_lithium": lambda partner, products: (
        participants([partner, ("[Li]", 0, 2)], 1),
        participants(products),
    ),
    "electron_on_the_wrong_side": lambda partner, products: (
        participants([partner, LI_CATION]),
        participants(products, 1),
    ),
    "electron_on_both_sides": lambda partner, products: (
        participants([partner, LI_CATION], 1),
        participants(products, 1),
    ),
}


@pytest.mark.parametrize("family", sorted(NAMED))
@pytest.mark.parametrize("case", sorted(WRONG))
@pytest.mark.parametrize("flipped", [False, True], ids=["as_written", "written_in_reverse"])
def test_the_wrong_electron_or_partner_gives_no_cation_family(family, case, flipped) -> None:
    left, right = WRONG[case](*NAMED[family])
    if flipped:
        left, right = right, left
    result = derive_reaction(left, right)
    assert result.status == "derived"
    assert cation_families(result) == set()
    assert not {name for name in result.inconclusive if name.startswith("Cation_")}


def test_a_dissociative_recombination_derives_no_family() -> None:
    result = derive_reaction(
        participants([("[CH]#[O+]", 1, 1)], 1), participants([("[H]", 0, 2), ("[C-]#[O+]", 0, 1)])
    )
    assert (result.status, result.matches, result.inconclusive) == ("derived", [], {})


@pytest.mark.parametrize("electrons", [(1, 1), (1, 0), (0, 1)])
def test_a_family_without_electrons_needs_a_reaction_without_a_net_one(electrons) -> None:
    left, right = electrons
    reactants = participants([("[CH3]", 0, 2), ("[CH3]", 0, 2)], left)
    result = derive_reaction(reactants, participants([("CC", 0, 1)], right))
    assert (result.status, result.matches) == ("derived", [])
    assert "R_Recombination" in result.checked


def test_a_pseudo_species_beside_an_electron_still_has_no_structure() -> None:
    pseudo = ParticipantInput(None, 0, 1, False)
    result = derive_reaction([*participants([("C", 0, 1)], 1), pseudo], participants([("CC", 0, 1)]))
    assert (result.status, result.reason) == ("structures_missing", "participant_has_no_structure")


def test_a_side_of_electrons_only_has_no_structure() -> None:
    result = derive_reaction([electron()], participants([("C", 0, 1)]))
    assert (result.status, result.matches) == ("structures_missing", [])


@pytest.mark.parametrize(
    ("family", "drawings"),
    [
        (
            "Cation_Addition_MultipleBond",
            [
                ("O=C1OCCO1", "[Li]O[C]1OCCO1"),
                ("C1COC(=O)O1", "C1O[C](O[Li])OC1"),
                ("[H]C1([H])OC(=O)OC1([H])[H]", "[H]C1([H])O[C]([O][Li])OC1([H])[H]"),
            ],
        ),
        (
            "Cation_Addition_MultipleBond_Disprop",
            [("[CH2]CCC#N", "C=C=N[Li]"), ("N#CCC[CH2]", "[Li]N=C=C")],
        ),
    ],
)
def test_the_drawing_of_a_resonant_partner_does_not_change_the_result(family, drawings) -> None:
    seen = set()
    for partner, product in drawings:
        radical = 2 if "[CH2]" in partner else 1
        products = [(product, 0, 1), ("C=C", 0, 1)] if radical == 2 else [(product, 0, 2)]
        result = derive_reaction(participants([(partner, 0, radical), LI_CATION], 1), participants(products))
        assert result.status == "derived"
        seen.add(tuple((m.family, m.direction) for m in result.matches))
    assert seen == {((family, "as_written"),)}


def test_a_built_graph_whose_charge_does_not_balance_the_electron_is_refused() -> None:
    """With an acceptance that takes any graph, only the charge balance can refuse a recipe that loses a charge too
    many."""
    prepared = derivation.prepare_family("Cation_R_Recombination")
    assert not isinstance(prepared, str)
    unbalanced = replace(prepared, recipe=tuple(a for a in prepared.recipe if a.kind != "LOSE_RADICAL"))
    source = [prepare_structure("[CH3]", 0, 2), prepare_structure("[Li+]", 1, 1)]
    target = [prepare_structure("[Li]C", 0, 1)]
    anything = derivation._Accept(lambda graph, parts: True, lambda graph, parts: True)

    def attempt(family) -> object:
        work = derivation._Work()
        # The unpaired-electron prefilter would skip the altered recipe before any graph is built.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(derivation, "_can_build", lambda *args: True)
            return derivation._try_family(family, source, target, anything, derivation.DEFAULT_LIMITS, work, True)

    assert isinstance(attempt(prepared), tuple)
    assert attempt(unbalanced) is None
