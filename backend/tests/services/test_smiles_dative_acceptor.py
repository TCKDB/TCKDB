"""An unbracketed dative acceptor whose hydrogen count the dative bond changes is refused."""

from __future__ import annotations

from collections import Counter

import pytest

from app.chemistry.identity_key import stored_identity_key
from app.chemistry.smiles_reading import (
    W_SMILES_DATIVE_ACCEPTOR_HYDROGENS,
    mol_from_smiles,
    refuse_dative_acceptor_hydrogen_change,
)
from app.chemistry.species import (
    canonical_species_identity,
    drawn_identity_mol_from_smiles,
    element_counts_from_smiles,
    species_identity_key_of,
    species_stereo_kinds,
)
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload

REFUSED = [
    "N->B",
    "B<-N",
    "[NH3]->B",
    "CN(C)->B",
    "N->C",
    "N->P",
    "[O-]->B",
    "CS(C)->O",
    "N->P(C)(C)C",
    "[H-]->B",
]

UNAFFECTED = [
    "N->[Fe]",
    "N->[BH3-]",
    "[NH3+][BH3-]",
    "O->[Cu+2]",
    "[NH3]->[Cu]",
    "[H-]->[Fe]",
    "C(=O)->[Ni]",
    "c1ccccc1->[Cr]",
    "CN(C)(C)->O",
    "O<-n1ccccc1",
]

ARROW_FREE = [
    ("C.[Fe]", 1, Counter({"C": 1, "H": 4, "Fe": 1})),
    ("C.[Fe]", 5, Counter({"C": 1, "H": 4, "Fe": 1})),
    ("[H][H].[W]", 1, Counter({"H": 2, "W": 1})),
    ("[Fe]CC", 2, Counter({"C": 2, "H": 5, "Fe": 1})),
]

# Bracketed acceptors RDKit writes without brackets, so the text TCKDB stores reads the same as a refused spelling.
BRACKETED_AS_WRITTEN = [("N->[BH2]", 2), ("N->[CH3]", 2), ("Cl->[BH2]", 2)]


def _payload(smiles: str, charge: int, multiplicity: int) -> SpeciesEntryIdentityPayload:
    return SpeciesEntryIdentityPayload.model_construct(smiles=smiles, charge=charge, multiplicity=multiplicity)


def _refusal(smiles: str):
    with pytest.raises(ValueError) as info:
        refuse_dative_acceptor_hydrogen_change(smiles)
    assert info.value.code == W_SMILES_DATIVE_ACCEPTOR_HYDROGENS
    return info.value


@pytest.mark.parametrize("smiles", REFUSED)
def test_an_unbracketed_acceptor_that_loses_hydrogens_is_refused(smiles: str) -> None:
    error = _refusal(smiles)
    assert W_SMILES_DATIVE_ACCEPTOR_HYDROGENS == "species_smiles_dative_acceptor_hydrogens"
    assert "->" not in error.detail
    assert "<-" not in error.detail
    assert smiles not in error.detail
    assert str(error) == error.detail


@pytest.mark.parametrize(
    ("smiles", "context"),
    [
        ("N->B", {"acceptor_element": "B", "acceptor_hydrogens": 2, "acceptor_hydrogens_without_dative": 3}),
        ("N->C", {"acceptor_element": "C", "acceptor_hydrogens": 3, "acceptor_hydrogens_without_dative": 4}),
        ("N->P(C)(C)C", {"acceptor_element": "P", "acceptor_hydrogens": 1, "acceptor_hydrogens_without_dative": 0}),
        ("[H-]->B", {"acceptor_element": "B", "acceptor_hydrogens": 2, "acceptor_hydrogens_without_dative": 3}),
    ],
)
def test_the_context_holds_the_element_and_both_hydrogen_counts(smiles: str, context: dict) -> None:
    assert _refusal(smiles).context == context


def test_a_count_of_one_is_not_pluralised() -> None:
    assert "reads with 1 hydrogen," in _refusal("N->P(C)(C)C").detail


@pytest.mark.parametrize("smiles", UNAFFECTED)
def test_bracketed_acceptors_and_n_oxides_are_read(smiles: str) -> None:
    refuse_dative_acceptor_hydrogen_change(smiles)
    assert mol_from_smiles(smiles) is not None


@pytest.mark.parametrize("multiplicity", [1, 2])
def test_species_identity_names_the_acceptor_not_the_parity(multiplicity: int) -> None:
    with pytest.raises(ValueError) as info:
        canonical_species_identity(_payload("N->B", 0, multiplicity))
    assert info.value.code == W_SMILES_DATIVE_ACCEPTOR_HYDROGENS


def test_the_charge_separated_spelling_is_accepted() -> None:
    assert canonical_species_identity(_payload("[NH3+][BH3-]", 0, 1)) is not None


@pytest.mark.parametrize(("smiles", "multiplicity", "composition"), ARROW_FREE)
def test_a_hydrogen_contact_left_out_of_the_smiles_is_accepted(smiles: str, multiplicity: int, composition) -> None:
    assert canonical_species_identity(_payload(smiles, 0, multiplicity)) is not None
    assert element_counts_from_smiles(smiles) == composition


@pytest.mark.parametrize(("smiles", "multiplicity"), BRACKETED_AS_WRITTEN)
def test_the_text_stored_for_a_bracketed_acceptor_is_read_again(smiles: str, multiplicity: int) -> None:
    stored, _ = canonical_species_identity(_payload(smiles, 0, multiplicity))
    assert "[" not in stored
    _refusal(stored)
    assert species_stereo_kinds(stored, multiplicity) == ()
    again = drawn_identity_mol_from_smiles(stored)
    assert again.GetNumAtoms() == drawn_identity_mol_from_smiles(smiles).GetNumAtoms()
    assert stored_identity_key("molecule", stored) == species_identity_key_of(_payload(smiles, 0, multiplicity))
    assert element_counts_from_smiles(stored) == element_counts_from_smiles(smiles)


@pytest.mark.parametrize("smiles", REFUSED)
def test_stored_readers_do_not_run_the_depositor_check(smiles: str) -> None:
    assert mol_from_smiles(smiles) is not None
    assert element_counts_from_smiles(smiles)
