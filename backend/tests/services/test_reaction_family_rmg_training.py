"""The derivation against RMG's training reactions of every family, not only of the families it implements.

The fixture holds a bounded sample of each family's training reactions (RMG-database ``training`` folders) with, for
every reaction, the implemented families RMG-Py itself generates for it, and one reaction RMG-Py generates for each
family that has no training reaction. A family is derived for a reaction only if it fits; so the reactions of the
implemented families must derive their own family and no other, apart from the pairs named below that RMG-Py generates
too. A reaction of a family that consumes a free electron is derived with that electron among its participants.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families.derivation import RMG_IMPLEMENTED_FAMILIES as IMPLEMENTED_FAMILIES
from app.chemistry.reaction_families.reaction import Derivation, ParticipantInput, derive_reaction
from app.chemistry.reaction_families.rmg_groups import manifest
from tests.services._reaction_family_corpus import reactions as corpus_reactions

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_database_training"

#: (folder family, derived family) pairs a reaction genuinely fits both ways: RMG-Py generates the derived family for
#: the reaction as well, for the reason given. Every pair is checked against the fixture's RMG-Py verdict.
ALLOWED_SECOND_FAMILIES: dict[tuple[str, str], str] = {
    ("1,2_shiftC", "1,3_sigmatropic_rearrangement"): "the shifted group also ends a 1,3 shift of the same atoms",
    ("1,2_shiftC", "intra_H_migration"): "the ring product is also reached by a 1,2 hydrogen shift",
    ("Br_Abstraction", "H_Abstraction"): "the same two products arise by moving the H instead of the Br",
    ("Cl_Abstraction", "H_Abstraction"): "the same two products arise by moving the H instead of the Cl",
    ("Cyclic_Ether_Formation", "Intra_R_Add_ExoTetCyclic"): "closing the ring on a peroxide oxygen is both",
    ("Intra_2+2_cycloaddition_Cd", "Intra_RH_Add_Endocyclic"): "the ring also closes with a hydrogen transfer",
    ("Intra_Diels_alder_monocyclic", "Intra_RH_Add_Endocyclic"): "the ring also closes with a hydrogen transfer",
    ("Intra_R_Add_Endocyclic", "Intra_RH_Add_Endocyclic"): "the ring also closes with a hydrogen transfer",
    ("Intra_R_Add_Endocyclic", "Intra_RH_Add_Exocyclic"): "the ring also closes with a hydrogen transfer",
    ("Intra_R_Add_Exocyclic", "Intra_RH_Add_Endocyclic"): "the ring also closes with a hydrogen transfer",
    (
        "Intra_R_Add_Endocyclic",
        "Intra_R_Add_Exocyclic",
    ): "the ring product does not say which end of the double bond closed it",
    (
        "Intra_R_Add_Exocyclic",
        "Intra_R_Add_Endocyclic",
    ): "the ring product does not say which end of the double bond closed it",
    ("Diels_alder_addition_Aromatic", "Diels_alder_addition"): (
        "a Kekule drawing of the aromatic ring holds the diene the Diels-Alder template names"
    ),
    ("H_Abstraction", "Disproportionation"): (
        "the nitrene drawn charge-separated is also what a disproportionation of the two radicals gives"
    ),
    ("Intra_R_Add_Exo_scission", "1,2_shiftC"): "adding and breaking the ring again moves the group by one carbon",
    (
        "Intra_ene_reaction",
        "intra_H_migration",
    ): "the ene transfer of a radical moves one hydrogen, which intra_H_migration also describes",
    ("Li_Abstraction", "Cl_Abstraction"): "the same two products arise by moving the Cl instead of the Li",
    ("Li_Abstraction", "F_Abstraction"): "the same two products arise by moving the F instead of the Li",
    (
        "Li_Addition_MultipleBond",
        "R_Addition_MultipleBond",
    ): "R_Addition_MultipleBond accepts Li as the adding radical atom",
    ("Li_NO_Substitution", "Substitution_O"): "Substitution_O accepts Li as the displacing radical",
    ("Substitution_O", "Li_NO_Substitution"): "the displaced group is NO and the displacing radical Li",
    (
        "R_Addition_MultipleBond_Disprop",
        "Disproportionation",
    ): "the two products are also what a disproportionation of the two reactants gives",
    ("intra_H_migration", "Intra_ene_reaction"): "the hydrogen shift of this radical is also an ene transfer",
    ("intra_substitutionCS_isomerization", "1,2_shiftS"): "moving a sulfur group to the next atom is both",
    ("intra_substitutionS_cyclization", "Cyclic_Thioether_Formation"): "a thioether ring closing on sulfur is both",
    ("intra_substitutionS_cyclization", "Intra_R_Add_ExoTetCyclic"): "a ring closing with a group leaving is both",
    (
        "intra_substitutionS_isomerization",
        "intra_OH_migration",
    ): "intra_OH_migration accepts sulfur for oxygen in the migrating group",
}

#: Families RMG-Py generates for a reaction that are not derived, as (folder family, label, family): why.
RECALL_MISSES: dict[tuple[str, str, str], str] = {
    ("Singlet_Val6_to_triplet", "SO(S) => SO(T)", "1,2-Birad_to_alkene"): (
        "the family is irreversible and RMG-Py generates it from the written products"
    ),
}

#: Reactions whose structures cannot be read as one electronic state, as (folder family, label): why.
UNREADABLE: dict[tuple[str, str], str] = {
    (
        "F_Abstraction",
        "CF2 + H <=> HF + CF",
    ): "CF is a doublet with a lone pair on one carbon; a drawing cannot show it",
}

#: Why a family RMG gives a reaction could be neither derived nor ruled out: a bound. None is in the fixture.
INCONCLUSIVE_REASONS = {"enumeration_limit", "resonance_form_limit", "benzene_bond_change"}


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


def _electron() -> ParticipantInput:
    return ParticipantInput("[e-]", -1, 2, False, is_electron=True)


def _participants(row: dict) -> tuple[list[ParticipantInput], list[ParticipantInput]]:
    """The two sides of a fixture reaction, with the free electrons its family consumes or releases."""
    species = _fixture()["species"]
    electrons = row.get("electrons", 0)

    def side(indices: list[int], electrons: int) -> list[ParticipantInput]:
        members = [species[i] for i in indices]
        return [ParticipantInput(m["smiles"], m["charge"], m["multiplicity"], True) for m in members] + [
            _electron() for _ in range(electrons)
        ]

    return side(row["reactants"], max(0, -electrons)), side(row["products"], max(0, electrons))


@cache
def _cases() -> tuple[Case, ...]:
    return tuple(
        Case(
            r["family"],
            r["label"],
            r["identity"],
            frozenset(r["rmg_families"]),
            derive_reaction(*_participants(r), with_evidence=False),
        )
        for r in _fixture()["reactions"]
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
    empty = set(provenance["families_with_an_empty_training_set"])
    assert set(IMPLEMENTED_FAMILIES) - empty <= folders
    assert {row["family"] for row in _fixture()["constructed"]} == empty
    assert empty <= set(IMPLEMENTED_FAMILIES)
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
    derived_count = generated = found = left_open = 0
    missed: set[tuple[str, str, str]] = set()
    for case in _non_identity():
        if case.result.status != "derived":
            continue
        derived_count += 1
        for family in case.rmg_families:
            generated += 1
            if family in case.derived:
                found += 1
            elif case.result.inconclusive.get(family) in INCONCLUSIVE_REASONS:
                left_open += 1
            else:
                missed.add((*case.key, family))
    assert derived_count >= 900
    assert (generated, found, left_open) == (1040, 1039, 0)
    assert missed == set(RECALL_MISSES), (sorted(missed - set(RECALL_MISSES)), sorted(set(RECALL_MISSES) - missed))


def test_reactions_of_the_implemented_families_derive_their_own_family() -> None:
    own = [
        c
        for c in _non_identity()
        if c.result.status == "derived" and c.family in IMPLEMENTED_FAMILIES and c.family in c.rmg_families
    ]
    derived = [c for c in own if c.family in c.derived]
    assert len(derived) >= 850
    for case in own:
        assert (
            case.family in case.derived
            or case.result.inconclusive.get(case.family) in INCONCLUSIVE_REASONS
            or (*case.key, case.family) in RECALL_MISSES
        ), case.key


CATION_ROWS = [r for r in _fixture()["reactions"] if r["family"].startswith("Cation_")]


def test_the_fixture_records_one_consumed_electron_for_the_cation_families_and_none_elsewhere() -> None:
    assert len(CATION_ROWS) == 40 and len({r["family"] for r in CATION_ROWS}) == 6
    for row in _fixture()["reactions"]:
        assert row.get("electrons", 0) == (-1 if row["family"].startswith("Cation_") else 0), row["label"]
    assert not any("electrons" in row for row in _fixture()["constructed"])


@pytest.mark.parametrize("row", CATION_ROWS, ids=lambda row: row["label"])
def test_a_cation_reaction_derives_its_own_family_alone_written_either_way(row) -> None:
    left, right = _participants(row)
    for reactants, products, direction in ((left, right, "as_written"), (right, left, "reverse")):
        result = derive_reaction(reactants, products, with_evidence=False)
        assert result.status == "derived"
        assert [(m.family, m.direction) for m in result.matches] == [(row["family"], direction)]
        assert result.inconclusive == {}
    assert row["rmg_families"] == [row["family"]]


@pytest.mark.parametrize("row", _fixture()["constructed"], ids=lambda row: row["family"])
def test_a_family_without_training_reactions_is_derived_for_a_reaction_rmg_generates(row) -> None:
    def side(members: list[dict]) -> list[ParticipantInput]:
        return [ParticipantInput(m["smiles"], m["charge"], m["multiplicity"], True) for m in members]

    result = derive_reaction(side(row["reactants"]), side(row["products"]), with_evidence=False)
    assert row["family"] in row["rmg_families"]
    assert {m.family for m in result.matches} == set(row["rmg_families"])


def test_a_three_reactant_family_is_derived_in_any_participant_order() -> None:
    (case, *_) = [c for c in _cases() if c.family == "Baeyer-Villiger_step1_cat" and c.family in c.derived]
    data = _fixture()
    (row,) = [r for r in data["reactions"] if (r["family"], r["label"]) == case.key]

    def side(indices: list[int]) -> list[ParticipantInput]:
        members = [data["species"][i] for i in indices]
        return [ParticipantInput(m["smiles"], m["charge"], m["multiplicity"], True) for m in members]

    assert len(row["reactants"]) == 3
    for order in itertools.permutations(row["reactants"]):
        result = derive_reaction(side(list(order)), side(row["products"]), with_evidence=False)
        assert case.family in {m.family for m in result.matches}, order


def _outcome(result: Derivation) -> tuple:
    return result.status, [(m.family, m.direction) for m in result.matches]


def test_turning_the_prefilter_off_gives_the_same_matches_on_the_fixture_and_the_corpus(monkeypatch) -> None:
    data = _fixture()

    pairs = [_participants(r) for r in data["reactions"]]
    pairs += [
        (
            [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in r.reactants],
            [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in r.products],
        )
        for r in corpus_reactions()
    ]
    filtered = [derive_reaction(*pair, with_evidence=False) for pair in pairs]
    monkeypatch.setattr(derivation_module, "_can_build", lambda *args: True)
    unfiltered = [derive_reaction(*pair, with_evidence=False) for pair in pairs]
    assert len(pairs) > 2000
    for with_filter, without in zip(filtered, unfiltered, strict=True):
        assert _outcome(with_filter) == _outcome(without)
        assert set(with_filter.inconclusive) <= set(without.inconclusive)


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
    assert all(c.derived == {c.family} for c in co + cs)
    carbene = [c for c in cases.values() if c.family == "halocarbene_recombination"]
    assert len(carbene) >= 5 and all(c.family in c.derived for c in carbene)
    insertion = [c for c in cases.values() if c.family == "1,2_Insertion_carbene"]
    assert len(insertion) >= 10 and all("1,2_Insertion_carbene" in c.derived for c in insertion)
    assert "Disproportionation" not in _derived_for("Disproportionation", "HO2-3 + H2N <=> H3N + O2-2")
