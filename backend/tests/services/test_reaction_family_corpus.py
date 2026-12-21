"""The derivation finds the family RMG itself labelled, on the reactions of a published RMG model."""

from __future__ import annotations

import collections

import pytest
from rdkit import Chem

from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES
from app.chemistry.reaction_families.reaction import ParticipantInput, derive_reaction
from tests.services._reaction_family_corpus import CorpusReaction, _species_from_adjacency_list, reactions

SAMPLE_PER_FAMILY = 20

#: Reactions whose RMG family is reached only through another resonance form of a reactant, or that RMG labels
#: with an electronic state the stored drawing cannot show. Named by equation; a new miss is a failure.
KNOWN_MISSES = {
    "OH(5) + [O][C]1OO1(213) <=> OH(5) + CO3(212)",
    "HOCO(13) + C2O3(232) <=> CO2(12) + C2HO3(214)",
    "OCHO(64) + C2O3(232) <=> CO2(12) + C2HO3(214)",
    "HOCO(13) + [O]C#C[O](225) <=> CO2(12) + OCHCO(60)",
    "OCHO(64) + [O]C#C[O](225) <=> CO2(12) + OCHCO(60)",
}


#: Reactions whose structures cannot be read as one electronic state (a drawing that needs a spin the SMILES cannot
#: show), so no family is derived. Named by equation; a new unreadable reaction is a failure.
KNOWN_UNREADABLE = {
    "C(30) + HOCO(13) <=> CO2(12) + CH(20)",
    "C(30) + OCHO(64) <=> CO2(12) + CH(20)",
    "HO2(8) + C(30) <=> O2(2) + CH(20)",
    "OH(5) + CH2(S)(19) <=> H2O(7) + CH(20)",
}

#: (RMG's label, another derived family) pairs the model's reactions genuinely fit, and RMG-Py generates both. Any
#: other family derived for a reaction is a false match. An O atom taking the H of a hydroperoxide gives the same
#: products as an O atom displacing the peroxy radical.
ALLOWED_EXTRA_FAMILIES: set[tuple[str, str]] = {("H_Abstraction", "Substitution_O")}

#: The reactions that pair was checked on.
SUBSTITUTION_O_REACTIONS = 6


def _sample() -> list[CorpusReaction]:
    by_family: dict[str, list[CorpusReaction]] = collections.defaultdict(list)
    for reaction in sorted(reactions(), key=lambda r: r.equation):
        if reaction.family in IMPLEMENTED_FAMILIES:
            by_family[reaction.family].append(reaction)
    chosen: list[CorpusReaction] = []
    for family in sorted(by_family):
        members = by_family[family]
        step = max(1, len(members) // SAMPLE_PER_FAMILY)
        chosen.extend(members[::step][:SAMPLE_PER_FAMILY])
    return chosen


def _participants(species) -> list[ParticipantInput]:
    return [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in species]


SAMPLE = _sample()


def test_the_sample_covers_every_implemented_family_that_the_model_has() -> None:
    families = {r.family for r in SAMPLE}
    assert {
        "H_Abstraction",
        "Disproportionation",
        "R_Recombination",
        "R_Addition_MultipleBond",
        "intra_H_migration",
        "intra_OH_migration",
        "CO_Disproportionation",
        "Birad_R_Recombination",
    } <= families
    assert len(SAMPLE) >= 100


def test_rmgs_own_family_is_derived_for_the_sampled_reactions() -> None:
    misses: list[str] = []
    unreadable: list[str] = []
    hits: collections.Counter[str] = collections.Counter()
    for reaction in SAMPLE:
        result = derive_reaction(
            _participants(reaction.reactants), _participants(reaction.products), with_evidence=False
        )
        if result.status != "derived":
            unreadable.append(reaction.equation)
            continue
        if reaction.family in {m.family for m in result.matches}:
            hits[reaction.family] += 1
        else:
            misses.append(reaction.equation)
    assert set(misses) <= KNOWN_MISSES, sorted(set(misses) - KNOWN_MISSES)
    assert set(unreadable) <= KNOWN_UNREADABLE, sorted(set(unreadable) - KNOWN_UNREADABLE)
    assert all(hits[f] >= 5 for f in ("H_Abstraction", "Disproportionation", "CO_Disproportionation")), hits
    assert sum(hits.values()) >= 100


def test_no_family_is_derived_beyond_the_one_rmg_labelled() -> None:
    """Precision on every reaction of an implemented family: the derived list is RMG's family and nothing else."""
    extras: set[tuple[str, str, str]] = set()
    unreadable: set[str] = set()
    derived = 0
    second: set[str] = set()
    for reaction in reactions():
        if reaction.family not in IMPLEMENTED_FAMILIES:
            continue
        result = derive_reaction(
            _participants(reaction.reactants), _participants(reaction.products), with_evidence=False
        )
        if result.status != "derived":
            unreadable.add(reaction.equation)
            continue
        derived += 1
        if reaction.family == "H_Abstraction" and "Substitution_O" in {m.family for m in result.matches}:
            second.add(reaction.equation)
        extras |= {
            (reaction.family, m.family, reaction.equation)
            for m in result.matches
            if m.family != reaction.family and (reaction.family, m.family) not in ALLOWED_EXTRA_FAMILIES
        }
    assert not extras, sorted(extras)[:10]
    assert len(second) == SUBSTITUTION_O_REACTIONS, second
    assert unreadable <= KNOWN_UNREADABLE, sorted(unreadable - KNOWN_UNREADABLE)
    assert derived >= 1000


@pytest.mark.parametrize(
    "family,reactants,products",
    [("H_Abstraction", "HOCHO(1) + OH(5)", "H2O(7) + OCHO(64)")],
)
def test_a_reaction_is_not_given_a_family_it_does_not_have(family, reactants, products) -> None:
    named = {s.name: s for r in reactions() for s in (*r.reactants, *r.products)}
    left = [named[n.strip()] for n in reactants.split(" + ")]
    right = [named[n.strip()] for n in products.split(" + ")]
    result = derive_reaction(_participants(left), _participants(right), with_evidence=False)
    assert family in {m.family for m in result.matches}
    assert "R_Recombination" not in {m.family for m in result.matches}


def test_the_model_has_no_reaction_of_a_family_that_is_not_derived() -> None:
    assert {r.family for r in reactions()} <= set(IMPLEMENTED_FAMILIES)


@pytest.mark.parametrize("family", ["R_Addition_COm", "1,2-Birad_to_alkene", "Birad_recombination"])
def test_the_reactions_of_a_family_the_sample_may_skip_derive_it(family) -> None:
    members = [r for r in reactions() if r.family == family]
    assert members
    for reaction in members:
        result = derive_reaction(
            _participants(reaction.reactants), _participants(reaction.products), with_evidence=False
        )
        assert family in {m.family for m in result.matches}, reaction.equation


CF2 = """1    F u0 p3 c0 {3,S}
2    F u0 p3 c0 {3,S}
3 *2 C u0 p1 c0 {1,S} {2,S}"""

CH3 = """1 C u1 p0 c0 {2,S} {3,S} {4,S}
2 H u0 p0 c0 {1,S}
3 H u0 p0 c0 {1,S}
4 H u0 p0 c0 {1,S}"""

BENZENE = """1 C u0 p0 c0 {2,B} {6,B} {7,S}
2 C u0 p0 c0 {1,B} {3,B} {8,S}
3 C u0 p0 c0 {2,B} {4,B} {9,S}
4 C u0 p0 c0 {3,B} {5,B} {10,S}
5 C u0 p0 c0 {4,B} {6,B} {11,S}
6 C u0 p0 c0 {1,B} {5,B} {12,S}
7 H u0 p0 c0 {1,S}
8 H u0 p0 c0 {2,S}
9 H u0 p0 c0 {3,S}
10 H u0 p0 c0 {4,S}
11 H u0 p0 c0 {5,S}
12 H u0 p0 c0 {6,S}"""


def test_a_singlet_carbene_without_a_multiplicity_line_is_read_as_a_singlet() -> None:
    assert _species_from_adjacency_list("CF2", CF2).multiplicity == 1
    assert _species_from_adjacency_list("CF2", "multiplicity 3\n" + CF2).multiplicity == 3
    assert _species_from_adjacency_list("CH3", CH3).multiplicity == 2


def test_an_aromatic_adjacency_list_is_read() -> None:
    benzene = _species_from_adjacency_list("benzene", BENZENE)
    assert Chem.MolToSmiles(Chem.RemoveHs(Chem.MolFromSmiles(benzene.smiles))) == "c1ccccc1"
    assert (benzene.charge, benzene.multiplicity) == (0, 1)


NAPHTHALENE = """1     C u0 p0 c0 {2,B} {3,B} {4,B}
2     C u0 p0 c0 {1,B} {5,B} {6,B}
3     C u0 p0 c0 {1,B} {7,B} {11,S}
4     C u0 p0 c0 {1,B} {9,B} {14,S}
5     C u0 p0 c0 {2,B} {8,B} {15,S}
6     C u0 p0 c0 {2,B} {10,B} {17,S}
7     C u0 p0 c0 {3,B} {8,B} {12,S}
8     C u0 p0 c0 {5,B} {7,B} {13,S}
9     C u0 p0 c0 {4,B} {10,B} {16,S}
10    C u0 p0 c0 {6,B} {9,B} {18,S}
11    H u0 p0 c0 {3,S}
12    H u0 p0 c0 {7,S}
13    H u0 p0 c0 {8,S}
14    H u0 p0 c0 {4,S}
15    H u0 p0 c0 {5,S}
16    H u0 p0 c0 {9,S}
17    H u0 p0 c0 {6,S}
18    H u0 p0 c0 {10,S}"""


def test_a_fused_aromatic_adjacency_list_is_read() -> None:
    species = _species_from_adjacency_list("naphthalene", NAPHTHALENE)
    assert Chem.MolToSmiles(Chem.RemoveHs(Chem.MolFromSmiles(species.smiles))) == "c1ccc2ccccc2c1"
    assert species.multiplicity == 1
