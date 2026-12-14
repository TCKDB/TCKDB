"""The species identity key: the FixedH InChI of a molecule's bond-free skeleton.

The key itself is computed in :mod:`tckdb_schemas.chemistry.species_identity`, the code producers import. The backend
adds the fallback for a structure InChI cannot encode, which needs the display form.
"""

from __future__ import annotations

from rdkit import Chem
from tckdb_schemas.chemistry.constitution import constitution_mol
from tckdb_schemas.chemistry.species_identity import (
    ELECTRON_IDENTITY_KEY,
    identity_constitution,
    skeleton_identity_key,
)

__all__ = ["ELECTRON_IDENTITY_KEY", "identity_key_of_smiles", "species_identity_key", "stored_identity_key"]


def species_identity_key(constitution: Chem.Mol) -> str:
    """The identity key of an isotope-free, stereo-free molecule.

    A structure InChI cannot encode is keyed on the canonical SMILES of its display form's constitution, prefixed
    ``smiles:``, so two drawings with one display form share the key.
    """

    key = skeleton_identity_key(constitution)
    if key is None:
        # InChI cannot encode every structure: the display form is the key, never "".
        from app.chemistry.resonance import resonance_representative

        return "smiles:" + Chem.MolToSmiles(constitution_mol(resonance_representative(constitution)))
    return key


def identity_key_of_smiles(smiles: str) -> str:
    """The identity key a SMILES resolves to, or ``""`` when it cannot be read: a query that matches nothing."""

    try:
        return species_identity_key(identity_constitution(smiles))
    except ValueError:
        return ""


def stored_identity_key(kind: str, smiles: str) -> str:
    """The key of a stored species row: its structure's key, the electron's, or the stored label for anything else."""

    if kind == "electron":
        return ELECTRON_IDENTITY_KEY
    if kind != "molecule":
        return smiles
    return identity_key_of_smiles(smiles) or smiles
