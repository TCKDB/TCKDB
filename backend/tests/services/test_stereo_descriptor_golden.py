"""Descriptors of every identity-fixture input and corpus row are frozen; only species that gain a partial-bond
element may differ, and each difference is listed with its old and new value."""

from __future__ import annotations

import json

from app.chemistry import stereo_union
from app.chemistry.species import canonical_species_identity, drawn_identity_mol_from_smiles
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from tests.services import _stereo_golden as golden

CHANGES = golden.FIXTURES / "stereo_descriptors_changes.json"


def test_descriptors_unchanged_except_listed():
    frozen = json.loads(golden.GOLDEN.read_text())
    listed = json.loads(CHANGES.read_text())
    assert listed, "the list of changed descriptors must not be empty"
    current = golden.compute()
    assert current.keys() == frozen.keys()
    unlisted = {k: (frozen[k], current[k]) for k in frozen if frozen[k] != current[k] and k not in listed}
    assert not unlisted
    for key, change in listed.items():
        assert frozen[key] == change["old"], key
        assert current[key] == change["new"], key


def test_each_listed_change_gains_a_partial_bond_element_or_loses_a_false_one():
    inputs = dict(golden._inputs())
    for key, change in json.loads(CHANGES.read_text()).items():
        item = inputs[key]
        payload = SpeciesEntryIdentityPayload(smiles=item["smiles"], charge=item["charge"], multiplicity=item["multiplicity"])
        display = drawn_identity_mol_from_smiles(canonical_species_identity(payload)[0])
        entry = stereo_union.entry_frame(drawn_identity_mol_from_smiles(item["smiles"]), display, item["multiplicity"])
        if change["new"]["descriptor"] is None:
            # a ring whose flip turns the letter over has no E/Z about its exocyclic bond
            assert not entry.union_pairs, key
        else:
            assert entry.union_pairs, key
