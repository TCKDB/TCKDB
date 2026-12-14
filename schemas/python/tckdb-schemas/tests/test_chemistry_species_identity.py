"""The species identity key, the SMILES reading before it and the isotope rules, against recorded outputs."""

from __future__ import annotations

import json
import pathlib
import random

import pytest

pytest.importorskip("rdkit")

from rdkit import Chem

from tckdb_schemas.chemistry import (
    acceptor_hydrogen_loss,
    drawn_identity_mol_from_smiles,
    hydrogen_donor_charges,
    identity_key_of_smiles,
    mol_from_smiles,
    normalize_isotope,
    refuse_dative_acceptor_hydrogen_change,
    skeleton_identity_key,
    strip_isotopes,
    validate_isotope,
)
from tckdb_schemas.chemistry.species_identity import SMILES_PROP, identity_constitution
from tckdb_schemas.coded_error import CodedValidationError

GOLDEN = json.loads((pathlib.Path(__file__).parent / "data" / "species_identity_golden.json").read_text())


def _refusal(error: ValueError) -> str:
    code = getattr(error, "code", None)
    if code:
        return str(code)
    return f"ValueError: {error}" if type(error) is ValueError else type(error).__name__


def _drawn(smiles: str) -> tuple[str | None, str | None]:
    try:
        mol = drawn_identity_mol_from_smiles(smiles)
        assert mol.GetProp(SMILES_PROP) == smiles
        identity_constitution(smiles)
    except ValueError as error:
        return None, _refusal(error)
    return Chem.MolToSmiles(mol), None


def test_the_golden_file_is_large_and_holds_every_class() -> None:
    assert len(GOLDEN) >= 1600
    keys = [row["key"] for row in GOLDEN.values()]
    assert any(k.startswith("InChI=1/") for k in keys)
    assert any(k.startswith("smiles:") for k in keys)
    assert any(row["refusal"] for row in GOLDEN.values())
    assert any(row["acceptor"] for row in GOLDEN.values())


def test_the_shared_keys_equal_the_recorded_keys() -> None:
    wrong = {}
    for smiles, row in GOLDEN.items():
        expected = None if row["key"] == "" or row["key"].startswith("smiles:") else row["key"]
        if identity_key_of_smiles(smiles) != expected:
            wrong[smiles] = (identity_key_of_smiles(smiles), expected)
    assert wrong == {}


def _recanonical(smiles: str | None) -> str | None:
    """The recorded canonical SMILES rewritten by the installed RDKit, whose spelling can differ by version."""
    return None if smiles is None else Chem.MolToSmiles(Chem.MolFromSmiles(smiles))


def test_the_shared_drawing_and_refusals_equal_the_recorded_ones() -> None:
    wrong = {}
    for smiles, row in GOLDEN.items():
        got = _drawn(smiles)
        if got != (_recanonical(row["drawn"]), row["refusal"]):
            wrong[smiles] = (got, (row["drawn"], row["refusal"]))
    assert wrong == {}


def test_the_acceptor_check_equals_the_recorded_one() -> None:
    wrong = {}
    for smiles, row in GOLDEN.items():
        try:
            refuse_dative_acceptor_hydrogen_change(smiles)
            got = None
        except ValueError as error:
            got = _refusal(error)
        if got != row["acceptor"]:
            wrong[smiles] = (got, row["acceptor"])
    assert wrong == {}


@pytest.mark.parametrize("smiles", ["C[H+]", "C=[H]"])
def test_a_folded_hydrogen_is_refused_with_its_context(smiles: str) -> None:
    with pytest.raises(CodedValidationError) as raised:
        mol_from_smiles(smiles)
    assert raised.value.code == "species_smiles_hydrogen_folded"
    assert {"hydrogen_charges", "hydrogen_bonds", "hydrogen_atoms_dropped", "isotope_blind"} <= set(
        raised.value.context
    )
    assert smiles not in str(raised.value)


def test_a_hydrogen_dative_donor_is_refused_with_its_charges() -> None:
    with pytest.raises(CodedValidationError) as raised:
        mol_from_smiles("C[H]->[Fe]")
    assert raised.value.code == "species_smiles_hydrogen_dative_donor"
    assert raised.value.context == {"hydrogen_donor_charges": [0]}
    assert hydrogen_donor_charges(Chem.MolFromSmiles("C[H]->[Fe]")) == [0]


def test_a_dative_acceptor_loses_hydrogens_with_its_counts() -> None:
    with pytest.raises(CodedValidationError) as raised:
        refuse_dative_acceptor_hydrogen_change("N->B")
    assert raised.value.code == "species_smiles_dative_acceptor_hydrogens"
    assert raised.value.context == {
        "acceptor_element": "B",
        "acceptor_hydrogens": 2,
        "acceptor_hydrogens_without_dative": 3,
    }
    assert acceptor_hydrogen_loss(Chem.MolFromSmiles("N->B")) == ("B", 2, 3)
    assert acceptor_hydrogen_loss(Chem.MolFromSmiles("CCO")) is None


def test_resonance_drawings_share_a_key_and_tautomers_do_not() -> None:
    assert identity_key_of_smiles("C=C[CH]C") == identity_key_of_smiles("[CH2]C=CC")
    assert identity_key_of_smiles("O=[N+][O-]") == identity_key_of_smiles("[O]N=O")
    assert identity_key_of_smiles("CC=O") != identity_key_of_smiles("C=CO")
    assert identity_key_of_smiles("[Li]C#N") != identity_key_of_smiles("[Li]N#C")


def test_isotopes_and_stereo_do_not_enter_the_key() -> None:
    assert identity_key_of_smiles("C") == identity_key_of_smiles("[13CH4]") == identity_key_of_smiles("[2H]C([2H])([2H])[2H]")
    assert identity_key_of_smiles("F[C@H](Cl)Br") == identity_key_of_smiles("F[C@@H](Cl)Br")
    assert identity_key_of_smiles("C/C=C/C") == identity_key_of_smiles("C/C=C\\C")


def test_the_key_does_not_depend_on_atom_order() -> None:
    rng = random.Random(0)
    for smiles in ["CC(=O)O[CH2]", "c1ccccc1[CH2]", "[NH3+]CC([O-])=O", "C[Si](C)(C)C#N"]:
        mol = Chem.MolFromSmiles(smiles)
        expected = identity_key_of_smiles(smiles)
        for _ in range(5):
            order = list(range(mol.GetNumAtoms()))
            rng.shuffle(order)
            shuffled = Chem.MolToSmiles(Chem.RenumberAtoms(mol, order), canonical=False)
            assert identity_key_of_smiles(shuffled) == expected


def test_a_structure_inchi_cannot_encode_has_no_shared_key() -> None:
    mol = Chem.MolFromSmiles("C" * 1100)
    assert skeleton_identity_key(mol) is None
    assert identity_key_of_smiles("C" * 1100) is None


def test_an_unreadable_or_refused_text_has_no_key() -> None:
    for smiles in ["", "C(", "C[H+]", "*C", "[999C]"]:
        assert identity_key_of_smiles(smiles) is None


def test_strip_isotopes_clears_labels_and_explicit_hydrogens() -> None:
    mol = drawn_identity_mol_from_smiles("[2H]C([2H])([2H])O")
    assert any(a.GetIsotope() for a in mol.GetAtoms())
    bare = strip_isotopes(mol)
    assert not any(a.GetIsotope() for a in bare.GetAtoms())
    assert bare.GetNumAtoms() == 2


def test_the_isotope_rules() -> None:
    assert normalize_isotope("H", 1) is None
    assert normalize_isotope("H", 2) == 2
    assert normalize_isotope("C", None) is None
    validate_isotope("D", 2, context="x")
    with pytest.raises(ValueError, match="999 is not a known isotope"):
        validate_isotope("C", 999, context="x")
