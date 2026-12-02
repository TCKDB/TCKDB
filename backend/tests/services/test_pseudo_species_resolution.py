"""A pseudo-species resolves on its label alone: the label is never read as a structure."""

from __future__ import annotations

import pytest
from rdkit import Chem
from sqlalchemy.orm import Session

from app.chemistry.identity_key import stored_identity_key
from app.chemistry.species import (
    PSEUDO_INCHI_KEY,
    canonical_species_identity,
    species_identity_key_of,
)
from app.db.models.common import MoleculeKind, StereoKind
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import (
    resolve_entry_stereo,
    resolve_species_entry,
    sigma_radical_warning,
)
from app.services.upload_reconciliation import species_identity_warnings, term_symbol_warnings

#: A label that is also valid SMILES, so a silent parse would succeed and could only be caught by a spy.
PARSABLE_LABEL = "CCO"


def _pseudo(label: str = "LUMP", **overrides) -> SpeciesEntryIdentityPayload:
    fields = {"molecule_kind": "pseudo", "smiles": label, "charge": 0, "multiplicity": 2, **overrides}
    return SpeciesEntryIdentityPayload(**fields)


def test_pseudo_identity_is_the_label_and_a_sentinel_key() -> None:
    payload = _pseudo()
    assert canonical_species_identity(payload) == ("LUMP", PSEUDO_INCHI_KEY)
    assert species_identity_key_of(payload) == "LUMP"
    assert species_identity_key_of(payload) == stored_identity_key("pseudo", "LUMP")
    assert len(PSEUDO_INCHI_KEY) == 27


def test_the_pseudo_path_never_parses_the_label(db_conn, monkeypatch) -> None:
    seen: list[str] = []

    def spy(real):
        def wrapper(text, *args, **kwargs):
            seen.append(text)
            return real(text, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(Chem, "MolFromSmiles", spy(Chem.MolFromSmiles))
    monkeypatch.setattr(Chem, "MolFromSmarts", spy(Chem.MolFromSmarts))

    payload = _pseudo(PARSABLE_LABEL, term_symbol="2P")
    canonical_species_identity(payload)
    species_identity_key_of(payload)
    resolve_entry_stereo(payload, ())
    species_identity_warnings(payload)
    term_symbol_warnings(payload)
    sigma_radical_warning(payload)
    with Session(db_conn) as session, session.begin():
        entry = resolve_species_entry(session, payload)
        again = resolve_species_entry(session, payload)
        assert again.id == entry.id
        assert entry.species.kind == MoleculeKind.pseudo
        assert entry.species.stereo_kind == StereoKind.achiral
        assert (entry.mol, entry.unmapped_smiles, entry.isotope_key) == (None, None, None)

    assert PARSABLE_LABEL not in seen
