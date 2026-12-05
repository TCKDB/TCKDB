"""The four-branch thermodynamic-target rule and the structural rotor count it reads."""

from __future__ import annotations

import pytest

pytest.importorskip("rdkit")

from rdkit import Chem  # noqa: E402

from tckdb_schemas.chemistry import (  # noqa: E402
    BRANCH_RIGID_ACYCLIC,
    BRANCH_RING,
    BRANCH_ROTORS_UNUSED,
    BRANCH_SCAN_USED,
    ROTOR_TREATMENTS,
    SOURCE_PRODUCER_FACTS,
    SOURCE_STRUCTURE,
    RotorFacts,
    resonance_forms,
    structural_rotor_count,
    thermo_target_from_structure,
)

ENSEMBLE, SINGLE = "equilibrium_ensemble", "single_conformer"


@pytest.mark.parametrize(
    "smiles,facts,branch,kind,source",
    [
        ("CCCC", RotorFacts(3, 3), BRANCH_SCAN_USED, ENSEMBLE, SOURCE_PRODUCER_FACTS),
        ("C", RotorFacts(1, 0), BRANCH_SCAN_USED, ENSEMBLE, SOURCE_PRODUCER_FACTS),
        ("CC", RotorFacts(0, 1), BRANCH_ROTORS_UNUSED, SINGLE, SOURCE_PRODUCER_FACTS),
        ("C[CH]C", RotorFacts(0, 0), BRANCH_ROTORS_UNUSED, SINGLE, SOURCE_STRUCTURE),
        ("C[CH]C", None, BRANCH_ROTORS_UNUSED, SINGLE, SOURCE_STRUCTURE),
        ("CC1CC1", None, BRANCH_ROTORS_UNUSED, SINGLE, SOURCE_STRUCTURE),
        ("C", None, BRANCH_RIGID_ACYCLIC, ENSEMBLE, SOURCE_STRUCTURE),
        ("C#CC", RotorFacts(0, 0), BRANCH_RIGID_ACYCLIC, ENSEMBLE, SOURCE_STRUCTURE),
        ("[CH2]C=C", None, BRANCH_RIGID_ACYCLIC, ENSEMBLE, SOURCE_STRUCTURE),
        ("C1CC1", None, BRANCH_RING, SINGLE, SOURCE_STRUCTURE),
        ("[CH2]c1ccccc1", RotorFacts(0, 0), BRANCH_RING, SINGLE, SOURCE_STRUCTURE),
    ],
)
def test_each_branch_gives_its_target_and_names_what_decided_it(smiles, facts, branch, kind, source):
    target = thermo_target_from_structure(smiles, rotor_facts=facts)
    assert (target.branch, target.kind, target.source) == (branch, kind, source)


def test_a_used_rotor_decides_before_the_structure_is_read():
    assert thermo_target_from_structure("C", rotor_facts=RotorFacts(rotors_used=1, rotor_scans=0)).kind == ENSEMBLE


def test_rotors_the_statmech_left_unused_give_a_single_conformer():
    target = thermo_target_from_structure("CCCC", rotor_facts=RotorFacts(rotors_used=0, rotor_scans=3))
    assert target.kind == SINGLE and target.branch == BRANCH_ROTORS_UNUSED


def test_a_molecule_and_its_smiles_give_the_same_target():
    mol = Chem.MolFromSmiles("CCO")
    assert thermo_target_from_structure(mol) == thermo_target_from_structure("CCO")
    assert thermo_target_from_structure(Chem.AddHs(mol)) == thermo_target_from_structure("CCO")


@pytest.mark.parametrize("bad", ["not a smiles", ""])
def test_an_unparsable_smiles_is_refused(bad):
    with pytest.raises(ValueError, match="does not parse"):
        thermo_target_from_structure(bad)


@pytest.mark.parametrize(
    "smiles,rotors",
    [("CC", 1), ("C#CC", 0), ("C=CC=C", 1), ("[CH2]C=C", 0), ("C=C[CH]C=C", 0), ("[CH2]C=O", 0)],
)
def test_the_structural_rotor_count(smiles, rotors):
    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles(smiles))) == rotors


def test_the_resonance_forms_of_allyl_are_two():
    forms, capped = resonance_forms(Chem.AddHs(Chem.MolFromSmiles("[CH2]C=C")))
    assert len(forms) == 2 and not capped


def test_a_scan_on_a_delocalised_bond_leaves_the_structure_to_decide():
    target = thermo_target_from_structure("[CH2]C=C", rotor_facts=RotorFacts(0, 1, delocalised_scans=1))
    assert (target.kind, target.branch, target.source) == (ENSEMBLE, BRANCH_RIGID_ACYCLIC, SOURCE_STRUCTURE)


def test_a_scan_the_structure_does_not_call_delocalised_decides_the_second_branch():
    target = thermo_target_from_structure("[CH2]C=C", rotor_facts=RotorFacts(0, 1))
    assert (target.kind, target.branch, target.source) == (SINGLE, BRANCH_ROTORS_UNUSED, SOURCE_PRODUCER_FACTS)


def test_a_delocalised_scan_leaves_a_remaining_scan_to_decide():
    target = thermo_target_from_structure("[CH2]C=C", rotor_facts=RotorFacts(0, 2, delocalised_scans=1))
    assert (target.kind, target.source) == (SINGLE, SOURCE_PRODUCER_FACTS)


def test_a_used_rotor_decides_whatever_the_scans_say():
    assert thermo_target_from_structure("[CH2]C=C", rotor_facts=RotorFacts(1, 1, delocalised_scans=1)).kind == ENSEMBLE


def test_a_zero_facts_object_is_the_same_as_none():
    for smiles in ("C", "CC", "C1CC1", "[CH2]C=C"):
        assert thermo_target_from_structure(smiles, rotor_facts=RotorFacts(0, 0)) == thermo_target_from_structure(smiles)


@pytest.mark.parametrize(
    "args",
    [(0, 1, 2), (0, 0, 1), (-1, 0), (0, -1), (0, 0, -1), (1.0, 0), (0, "1"), (True, 0)],
)
def test_facts_that_are_not_counts_are_refused(args):
    with pytest.raises(ValueError):
        RotorFacts(*args)


@pytest.mark.parametrize("bad", [None, 3, b"CC", ["CC"]])
def test_an_input_that_is_neither_a_smiles_nor_a_molecule_is_a_type_error(bad):
    with pytest.raises(TypeError):
        thermo_target_from_structure(bad)


def test_every_torsion_treatment_is_classified():
    """A new ``TorsionTreatmentKind`` value must be decided here, as a rotor the statmech used or not."""
    from tckdb_schemas.enums import TorsionTreatmentKind

    not_a_rotor = {"rigid_top"}
    kinds = {kind.value for kind in TorsionTreatmentKind}
    assert ROTOR_TREATMENTS | not_a_rotor == kinds
    assert not ROTOR_TREATMENTS & not_a_rotor
    assert ROTOR_TREATMENTS == {"hindered_rotor", "free_rotor", "hindered_rotor_dos"}
