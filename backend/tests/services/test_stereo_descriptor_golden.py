"""Descriptors of every identity-fixture input and corpus row are frozen as origin/main reads them; each row the
union frame reads differently is listed with its old and new value and the reason."""

from __future__ import annotations

import json

from app.chemistry import resonance, stereo, stereo_union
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


def test_each_listed_change_has_its_reason():
    """``partial_bond``: the frame gains a partial-bond element; ``ring_flip``: a bond a ring flip turns over alone is
    no element; ``centre_turned_alone``: nor is a centre a resonance symmetry turns over alone; ``centres_exchanged``: a
    resonance symmetry exchanges centres, so the descriptor is their orbit minimum; ``union_axis``: the frame gains an
    axis of another resonance form; ``tied_order``: tied elements go by
    the canonical labelling, the letters are the same. ``known_limitation`` rows are listed, with a note, as read now
    and not as correct."""

    inputs = dict(golden._inputs())
    for key, change in json.loads(CHANGES.read_text()).items():
        item = inputs[key]
        payload = SpeciesEntryIdentityPayload(smiles=item["smiles"], charge=item["charge"], multiplicity=item["multiplicity"])
        display = drawn_identity_mol_from_smiles(canonical_species_identity(payload)[0])
        entry = stereo_union.entry_frame(drawn_identity_mol_from_smiles(item["smiles"]), display, item["multiplicity"])
        own = stereo.frame_from_mol(resonance.stereo_anchor(display, item["multiplicity"])).elements
        drawn = [e for e in entry.elements if e.kind != stereo.PARTIAL_BOND]
        moved = [perm for perm, _flips in stereo.element_symmetries(entry.frame) if perm != tuple(sorted(perm))]
        reason = change["reason"]
        if reason == "known_limitation":
            assert change["note"], key
        elif reason == "partial_bond":
            assert entry.union_pairs, key
        elif reason == "union_axis":
            assert any(e.other_form for e in entry.elements), key
        elif reason == "ring_flip":
            assert change["new"]["descriptor"] is None and not entry.union_pairs, key
        elif reason == "centre_turned_alone":
            assert len(drawn) < len(own) and any(e.kind == "tetrahedral" for e in own), key
        elif reason == "centres_exchanged":
            assert moved and all(e.kind == "tetrahedral" for e in entry.elements), key
        else:
            assert reason == "tied_order", key
            assert sorted(change["old"]["descriptor"].split(",")) == sorted(change["new"]["descriptor"].split(",")), key
            assert moved, key
