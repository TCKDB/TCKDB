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
    SOURCE_ARC_FACTS,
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
        ("CCCC", RotorFacts(3, 3), BRANCH_SCAN_USED, ENSEMBLE, SOURCE_ARC_FACTS),
        ("C", RotorFacts(1, 0), BRANCH_SCAN_USED, ENSEMBLE, SOURCE_ARC_FACTS),
        ("CC", RotorFacts(0, 1), BRANCH_ROTORS_UNUSED, SINGLE, SOURCE_ARC_FACTS),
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
