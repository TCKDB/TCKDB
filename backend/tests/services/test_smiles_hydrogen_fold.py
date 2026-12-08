"""The shared SMILES reader refuses a text whose default RDKit reading drops a hydrogen's stated charge or bond."""

from __future__ import annotations

import pytest
from rdkit import Chem

from app.chemistry.smiles_reading import (
    W_SMILES_HYDROGEN_DATIVE_DONOR,
    W_SMILES_HYDROGEN_FOLDED,
    mol_from_smiles,
)
from app.chemistry.species import (
    canonical_species_identity,
    derive_unmapped_smiles,
    display_identity,
    drawn_identity_mol_from_smiles,
    element_counts_from_smiles,
    formal_charge,
    species_identity_key_of,
)
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload

FOLDED = [
    "C[H+]",
    "[H+]C",
    "C([H+2])[H-2]",
    "[H]->[Fe]",
    "[H]->O",
    "[CH3:1][H+:2]",
    "N->[H]",
    "O->[H+]",
    "C=[H]",
    "[H]=C",
    "C:[H]",
    "[H-].C=[H]",
    "[Na+].[H-].C=[H]",
]

ACCEPTED = [
    "C",
    "[H][H]",
    "[H+]",
    "[H-]",
    "[H]",
    "[2H][2H]",
    "[2H-]C",
    "[FeH]",
    "O->[Cu+2]",
    "CN(C)(C)->O",
    "O<-n1ccccc1",
    "[CH3]",
    "[OH]",
    "[NH4+]",
    "[O-]C",
    "c1ccccc1",
    "c1ccncc1",
    "c1ccccc1:[H]",
    "[H]C([H])([H])[H]",
    "[H-]->[Fe]",
    "[NH3]->[Cu]",
]

# Hydrogen atoms that carry an isotope label keep the text from folding until the label is removed.
ISOTOPE_REFOLDED = ["[2H+]C", "[3H+]C", "[2H+]O"]

# A dative bond donated by a hydrogen with no lone pair.
DATIVE_DONOR = ["[2H]->O", "[H]->[H]", "C[H]->O", "[3H]->O", "[2H+]->O", "C[H]->[Fe]", "[H][H]->[W]"]

UNREADABLE = ["C[H]O", "[H]=[H]", "[OH2]->[H+]", "C("]


def _refusal(smiles: str):
    with pytest.raises(ValueError) as info:
        mol_from_smiles(smiles)
    assert info.value.code == W_SMILES_HYDROGEN_FOLDED
    return info.value


@pytest.mark.parametrize("smiles", FOLDED)
def test_a_folded_hydrogen_is_refused(smiles: str) -> None:
    error = _refusal(smiles)
    assert W_SMILES_HYDROGEN_FOLDED == "species_smiles_hydrogen_folded"
    assert str(error) == error.detail
    assert "[" not in error.detail
    assert smiles not in error.detail
    assert smiles not in repr(error.context)


def test_the_refusal_context_describes_what_was_lost() -> None:
    assert _refusal("C[H+]").context == {
        "readable_with_hydrogens": True,
        "hydrogen_charges": [1],
        "hydrogen_bonds": [],
        "hydrogen_atoms_dropped": 0,
        "isotope_blind": False,
    }
    assert _refusal("C([H+2])[H-2]").context["hydrogen_charges"] == [-2, 2]
    assert _refusal("[H]->O").context["hydrogen_bonds"] == ["dative"]
    assert _refusal("N->[H]").context["hydrogen_atoms_dropped"] == 1
    double = _refusal("C=[H]").context
    assert double["readable_with_hydrogens"] is False
    assert double["hydrogen_bonds"] == ["double"]


def test_the_message_names_the_lost_bond_with_the_right_article() -> None:
    assert "drops an aromatic bond to a hydrogen atom" in _refusal("C:[H]").detail
    assert "drops a double bond to a hydrogen atom" in _refusal("C=[H]").detail
    assert "drops a dative bond to a hydrogen atom" in _refusal("[H]->O").detail


@pytest.mark.parametrize("smiles", ["[H-].C=[H]", "[Na+].[H-].C=[H]"])
def test_an_isolated_charged_hydrogen_is_not_reported_as_lost(smiles: str) -> None:
    error = _refusal(smiles)
    assert error.context["hydrogen_charges"] == []
    assert error.context["hydrogen_bonds"] == ["double"]
    assert "formal charge" not in error.detail


@pytest.mark.parametrize("smiles", ACCEPTED)
def test_an_unfolded_text_returns_the_default_reading_unchanged(smiles: str) -> None:
    mol = mol_from_smiles(smiles)
    assert mol is not None
    assert Chem.MolToSmiles(mol) == Chem.MolToSmiles(Chem.MolFromSmiles(smiles))


@pytest.mark.parametrize("smiles", UNREADABLE)
def test_an_unreadable_text_stays_unreadable(smiles: str) -> None:
    assert mol_from_smiles(smiles) is None


def _payload(smiles: str, charge: int = 0) -> SpeciesEntryIdentityPayload:
    return SpeciesEntryIdentityPayload.model_construct(smiles=smiles, charge=charge, multiplicity=1)


@pytest.mark.parametrize("smiles", ["C[H+]", "[H+]C", "C([H+2])[H-2]", "[H]->[Fe]", "[H]->O"])
def test_species_identity_refuses_instead_of_resolving_to_the_folded_molecule(smiles: str) -> None:
    for call in (canonical_species_identity, species_identity_key_of):
        with pytest.raises(ValueError) as info:
            call(_payload(smiles))
        assert info.value.code == W_SMILES_HYDROGEN_FOLDED
    with pytest.raises(ValueError):
        drawn_identity_mol_from_smiles(smiles)


def test_the_other_species_readers_refuse_too() -> None:
    for call in (derive_unmapped_smiles, element_counts_from_smiles):
        for smiles in ("[CH3:1][H+:2]", "C[H+]"):
            with pytest.raises(ValueError) as info:
                call(smiles)
            assert info.value.code == W_SMILES_HYDROGEN_FOLDED


def test_an_unreadable_species_text_keeps_its_message() -> None:
    with pytest.raises(ValueError, match="RDKit failed to parse"):
        derive_unmapped_smiles("C[H]O")
    with pytest.raises(ValueError, match="RDKit failed to parse"):
        element_counts_from_smiles("C(")


def _donor_refusal(smiles: str):
    with pytest.raises(ValueError) as info:
        mol_from_smiles(smiles)
    assert info.value.code == W_SMILES_HYDROGEN_DATIVE_DONOR
    return info.value


@pytest.mark.parametrize("smiles", DATIVE_DONOR)
def test_a_dative_bond_donated_by_a_hydrogen_is_refused(smiles: str) -> None:
    error = _donor_refusal(smiles)
    assert W_SMILES_HYDROGEN_DATIVE_DONOR == "species_smiles_hydrogen_dative_donor"
    assert error.context == {"hydrogen_donor_charges": [0 if "+" not in smiles else 1]}
    assert "[" not in error.detail
    assert "single bond" not in error.detail
    assert smiles not in error.detail
    assert str(error) == error.detail


def test_a_dative_bond_to_a_hydrogen_acceptor_keeps_the_fold_code() -> None:
    assert _refusal("[H]->O").context["hydrogen_bonds"] == ["dative"]
    assert _refusal("[H]->[Fe]").context["hydrogen_bonds"] == ["dative"]


@pytest.mark.parametrize("smiles", ISOTOPE_REFOLDED)
def test_an_isotopologue_whose_isotope_free_form_folds_is_refused(smiles: str) -> None:
    error = _refusal(smiles)
    assert error.context["isotope_blind"] is True
    assert error.context["hydrogen_charges"] == [1]
    assert "[" not in error.detail
    assert smiles not in error.detail


@pytest.mark.parametrize("smiles", ISOTOPE_REFOLDED)
def test_species_identity_refuses_a_charged_isotopologue(smiles: str) -> None:
    for call in (canonical_species_identity, species_identity_key_of, display_identity):
        arg = _payload(smiles, 1) if call is not display_identity else smiles
        with pytest.raises(ValueError) as info:
            call(arg)
        assert info.value.code == W_SMILES_HYDROGEN_FOLDED


@pytest.mark.parametrize("smiles", ACCEPTED)
def test_an_accepted_text_is_stored_with_the_charge_it_states(smiles: str) -> None:
    """The display SMILES of every accepted text has the formal charge of the identity molecule."""

    drawn = drawn_identity_mol_from_smiles(smiles)
    display, _ = display_identity(smiles)
    stored = Chem.MolFromSmiles(display)
    assert stored is not None
    assert formal_charge(stored) == formal_charge(drawn)
