"""The derivation against RMG's training reactions of every family, not only of the families it implements.

The fixture holds a bounded sample of each family's training reactions (RMG-database ``training`` folders) with, for
every reaction, the implemented families RMG-Py itself generates for it. A family is derived for a reaction only if it
fits; so the reactions of the implemented families must derive their own family, and the reactions of every other family
must derive none of the implemented ones, apart from the pairs named below that RMG-Py generates too.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES
from app.chemistry.reaction_families.reaction import Derivation, ParticipantInput, derive_reaction
from app.chemistry.reaction_families.rmg_groups import manifest

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_database_training"

#: (folder family, derived family) pairs a reaction genuinely fits both ways: RMG-Py generates the derived family for
#: the reaction as well, for the reason given. Every pair is checked against the fixture's RMG-Py verdict.
ALLOWED_SECOND_FAMILIES: dict[tuple[str, str], str] = {
    (
        "Li_Addition_MultipleBond",
        "R_Addition_MultipleBond",
    ): "R_Addition_MultipleBond accepts Li as the adding radical atom",
    ("Cl_Abstraction", "H_Abstraction"): "the same two products arise by moving the H instead of the Cl",
    ("Br_Abstraction", "H_Abstraction"): "the same two products arise by moving the H instead of the Br",
    (
        "Intra_ene_reaction",
        "intra_H_migration",
    ): "the ene transfer of a radical moves one hydrogen, which intra_H_migration also describes",
    ("1,2_shiftC", "intra_H_migration"): "the ring product is also reached by a 1,2 hydrogen shift",
    (
        "R_Addition_MultipleBond_Disprop",
        "Disproportionation",
    ): "the two products are also what a disproportionation of the two reactants gives",
    (
        "intra_substitutionS_isomerization",
        "intra_OH_migration",
    ): "intra_OH_migration accepts sulfur for oxygen in the migrating group",
    (
        "Intra_R_Add_Endocyclic",
        "Intra_R_Add_Exocyclic",
    ): "the ring product does not say which end of the double bond closed it",
    (
        "Intra_R_Add_Exocyclic",
        "Intra_R_Add_Endocyclic",
    ): "the ring product does not say which end of the double bond closed it",
}

#: Families RMG-Py generates for a reaction that are not derived, as (folder family, label, family): why.
RECALL_MISSES: dict[tuple[str, str, str], str] = {
    (
        "H_Abstraction",
        label,
        "H_Abstraction",
    ): "HNO2 is drawn charge-separated and NO2 neutral; RMG links them by resonance"
    for label in (
        "HNO2 + CH3_r3 <=> CH4b + NO2_p",
        "HNO2 + H <=> H2_p + NO2_p",
        "HNO2 + NH2_r3 <=> NH3_p23 + NO2_p",
        "HNO2 + OH <=> H2O_p + NO2_p",
        "HNO2 + O_rad <=> OH_p23 + NO2_p",
    )
} | {
    ("H_Abstraction", "NH_r3 + N2H3_r12b <=> NH2_p23 + N2H2(T)_p1", "H_Abstraction"): (
        "N2H3 is drawn charge-separated and N2H2 neutral; RMG links them by resonance"
    ),
    **{
        ("H_Abstraction", label, "Disproportionation"): (
            "H2NN(S) is drawn charge-separated; the family builds the neutral singlet nitrene"
        )
        for label in (
            "N2H3_r12 + CH3_r3 <=> CH4p + H2NN(S)_p23",
            "NH2_r3 + N2H3_r12 <=> NH3_p23 + H2NN(S)_p23",
            "OH + N2H3_r12 <=> H2O_p + H2NN(S)_p23",
        )
    },
}

#: Reactions whose structures cannot be read as one electronic state, as (folder family, label): why.
UNREADABLE: dict[tuple[str, str], str] = {
    (
        "F_Abstraction",
        "CF2 + H <=> HF + CF",
    ): "CF is a doublet with a lone pair on one carbon; a drawing cannot show it",
}

#: Why a family is neither derived nor ruled out: the rewrite touches a benzene ring, or a bound stopped the search.
INCONCLUSIVE_REASONS = {"benzene_bond_change", "enumeration_limit"}


@dataclass(frozen=True)
class Case:
    family: str
    label: str
    identity: bool
    rmg_families: frozenset[str]
    result: Derivation

    @property
    def key(self) -> tuple[str, str]:
        return (self.family, self.label)

    @property
    def derived(self) -> set[str]:
        return {m.family for m in self.result.matches}


@cache
def _fixture() -> dict:
    return json.loads((FIXTURE_DIR / "training_reactions.json").read_text(encoding="utf-8"))


@cache
def _cases() -> tuple[Case, ...]:
    data = _fixture()
    species = data["species"]

    def side(indices: list[int]) -> list[ParticipantInput]:
        return [
            ParticipantInput(species[i]["smiles"], species[i]["charge"], species[i]["multiplicity"], True)
            for i in indices
        ]

    return tuple(
        Case(
            r["family"],
            r["label"],
            r["identity"],
            frozenset(r["rmg_families"]),
            derive_reaction(side(r["reactants"]), side(r["products"]), with_evidence=False),
        )
        for r in data["reactions"]
    )


def _non_identity() -> list[Case]:
    return [c for c in _cases() if not c.identity]


def test_the_fixture_records_where_it_comes_from_and_how_it_was_sampled() -> None:
    provenance = _fixture()["provenance"]
    assert provenance["rmg_database_commit"] == manifest()["copied_from_commit"]
    assert provenance["rmg_database_release"] == manifest()["release_tag"]
    assert provenance["implemented_families"] == list(IMPLEMENTED_FAMILIES)
    assert provenance["rmg_py"] and provenance["sampling"] and provenance["rmg_families"]
    assert "Permission is hereby granted" in (FIXTURE_DIR / "LICENSE.txt").read_text(encoding="utf-8")
    assert (FIXTURE_DIR / "training_reactions.json").stat().st_size < 1_000_000


def test_the_fixture_covers_every_family_that_has_training_reactions() -> None:
    """Every family with training reactions is represented, except the surface families and none other."""
    provenance = _fixture()["provenance"]
    folders = {c.family for c in _cases()}
    training = set(provenance["training_families"])
    assert set(IMPLEMENTED_FAMILIES) <= folders
    assert folders == training, (sorted(training - folders), sorted(folders - training))
    assert provenance["families_without_reactions"] == []
    assert len(training) == 79
    surface = set(provenance["surface_families_excluded"])
    assert len(surface) == 43 and all(name.startswith("Surface_") for name in surface)
    assert not surface & training
    assert provenance["surface_exclusion_reason"]
    assert len(provenance["families_with_an_empty_training_set"]) == 12
    assert provenance["skipped"] == dict.fromkeys(provenance["skipped"], 0)
    assert len(_cases()) >= 900


def test_the_unreadable_reactions_are_the_named_ones() -> None:
    unreadable = {c.key for c in _cases() if c.result.status != "derived"}
    assert unreadable == set(UNREADABLE)


def test_every_family_rmg_generates_is_derived_or_a_named_miss() -> None:
    """Recall: the implemented families RMG-Py generates for the reaction, whichever family's folder it came from."""
    derived_count = 0
    missed: set[tuple[str, str, str]] = set()
    for case in _non_identity():
        if case.result.status != "derived":
            continue
        derived_count += 1
        for family in case.rmg_families:
            if family not in case.derived and case.result.inconclusive.get(family) not in INCONCLUSIVE_REASONS:
                missed.add((*case.key, family))
    assert derived_count >= 800
    assert missed == set(RECALL_MISSES), (sorted(missed - set(RECALL_MISSES)), sorted(set(RECALL_MISSES) - missed))


def test_reactions_of_the_implemented_families_derive_their_own_family() -> None:
    own = [c for c in _non_identity() if c.family in IMPLEMENTED_FAMILIES and c.family in c.rmg_families]
    derived = [c for c in own if c.family in c.derived]
    assert len(derived) >= 250
    for case in own:
        assert (
            case.family in case.derived
            or case.result.inconclusive.get(case.family) in INCONCLUSIVE_REASONS
            or (*case.key, case.family) in RECALL_MISSES
        ), case.key


def test_reactions_of_other_families_derive_none_of_the_implemented_ones_except_named_pairs() -> None:
    others = [c for c in _non_identity() if c.family not in IMPLEMENTED_FAMILIES and c.result.status == "derived"]
    assert len(others) >= 600
    unexpected: set[tuple[str, str, str]] = set()
    for case in others:
        for family in case.derived:
            if (case.family, family) not in ALLOWED_SECOND_FAMILIES:
                unexpected.add((*case.key, family))
    assert not unexpected, sorted(unexpected)


def test_every_derived_family_is_one_rmg_generates_for_the_reaction() -> None:
    for case in _non_identity():
        assert case.derived <= case.rmg_families, (case.key, sorted(case.derived - case.rmg_families))


def test_every_named_second_family_is_used_and_confirmed_by_rmg() -> None:
    used: set[tuple[str, str]] = set()
    for case in _non_identity():
        for family in case.derived - {case.family}:
            pair = (case.family, family)
            assert pair in ALLOWED_SECOND_FAMILIES, (case.key, family)
            assert family in case.rmg_families, (case.key, family)
            used.add(pair)
    assert used == set(ALLOWED_SECOND_FAMILIES)


def test_every_named_miss_is_a_reaction_in_the_fixture_that_misses() -> None:
    present = {(*c.key, f) for c in _non_identity() for f in c.rmg_families if f not in c.derived}
    assert set(RECALL_MISSES) <= present
    assert set(UNREADABLE) <= {c.key for c in _cases()}
    assert all(RECALL_MISSES.values()) and all(UNREADABLE.values()) and all(ALLOWED_SECOND_FAMILIES.values())


def _derived_for(family: str, label: str) -> set[str]:
    (case,) = [c for c in _cases() if c.key == (family, label)]
    assert case.result.status == "derived"
    return case.derived


def test_the_cases_the_rules_were_written_for_are_in_the_fixture_and_decided_right() -> None:
    """Carbon monoxide and carbon monosulfide additions are not C=C additions; carbenes recombine singlet to singlet."""
    cases = {c.key: c for c in _cases()}
    co = [c for c in cases.values() if c.family == "R_Addition_COm" and c.result.status == "derived"]
    cs = [c for c in cases.values() if c.family == "R_Addition_CSm" and c.result.status == "derived"]
    assert len(co) >= 8 and len(cs) >= 2
    assert all(c.derived == set() for c in co + cs)
    carbene = [c for c in cases.values() if c.family == "halocarbene_recombination"]
    assert len(carbene) >= 5 and all(c.derived == set() for c in carbene)
    insertion = [c for c in cases.values() if c.family == "1,2_Insertion_carbene"]
    assert len(insertion) >= 10 and all("1,2_Insertion_carbene" in c.derived for c in insertion)
    assert "Disproportionation" not in _derived_for("Disproportionation", "HO2-3 + H2N <=> H3N + O2-2")
