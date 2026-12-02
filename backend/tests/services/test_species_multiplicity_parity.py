"""A species' multiplicity must have the parity its electron count allows."""

from __future__ import annotations

import pytest

from app.chemistry.species import (
    W_SPECIES_MULTIPLICITY_PARITY_MISMATCH,
    W_SPECIES_SMILES_CHARGE_MISMATCH,
    canonical_species_identity,
)
from app.db.models.common import MoleculeKind
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload


def _payload(smiles: str, charge: int, multiplicity: int, **extra) -> SpeciesEntryIdentityPayload:
    return SpeciesEntryIdentityPayload.model_construct(
        smiles=smiles, charge=charge, multiplicity=multiplicity, molecule_kind=MoleculeKind.molecule, **extra
    )


# (smiles, charge, multiplicity, electron count)
REFUSED = [
    ("C", 0, 2, 10),
    ("[CH3]", 0, 1, 9),
    ("[OH]", 0, 1, 9),
    ("O", 0, 2, 10),
    ("O", 0, 4, 10),
]

ACCEPTED = [
    ("[CH2]", 0, 1),
    ("[CH2]", 0, 3),
    ("O=O", 0, 1),
    ("O=O", 0, 3),
    ("[CH3]", 0, 2),
    ("[H]", 0, 2),
    ("[Fe]", 0, 5),
    ("O", 0, 3),
    ("CN(C)(C)->O", 0, 1),
    ("O<-n1ccccc1", 0, 1),
    ("O->[Cu+2]", 2, 2),
    ("[2H]C", 0, 1),
    ("[Fe+3]", 3, 6),
    ("[NH3]->[Cu]", 0, 2),
]


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "electrons"), REFUSED)
def test_a_parity_mismatch_is_refused(smiles: str, charge: int, multiplicity: int, electrons: int) -> None:
    with pytest.raises(ValueError) as info:
        canonical_species_identity(_payload(smiles, charge, multiplicity))
    error = info.value
    assert error.code == W_SPECIES_MULTIPLICITY_PARITY_MISMATCH == "species_multiplicity_parity_mismatch"
    assert error.context == {"electron_count": electrons, "multiplicity": multiplicity}
    assert str(error) == error.detail
    assert smiles not in error.detail
    assert "[" not in error.detail
    assert str(electrons) in error.detail


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), ACCEPTED)
def test_a_parity_valid_multiplicity_is_accepted(smiles: str, charge: int, multiplicity: int) -> None:
    display, _ = canonical_species_identity(_payload(smiles, charge, multiplicity))
    assert display


def test_a_charge_mismatch_is_reported_before_parity() -> None:
    with pytest.raises(ValueError) as info:
        canonical_species_identity(_payload("[OH-]", 0, 1))
    assert info.value.code == W_SPECIES_SMILES_CHARGE_MISMATCH


def test_a_pseudo_species_is_exempt() -> None:
    payload = SpeciesEntryIdentityPayload.model_construct(
        smiles="LUMP", charge=0, multiplicity=2, molecule_kind=MoleculeKind.pseudo
    )
    assert canonical_species_identity(payload)[0] == "LUMP"


def test_the_electron_is_exempt() -> None:
    payload = SpeciesEntryIdentityPayload.model_construct(
        smiles="[e-]", charge=-1, multiplicity=2, molecule_kind=MoleculeKind.electron
    )
    canonical_species_identity(payload)
