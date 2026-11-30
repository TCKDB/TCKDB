"""Resonance drawings of one species share one identity; tautomers do not."""

from __future__ import annotations

import pytest
from rdkit import Chem

from app.chemistry.resonance import resonance_representative
from app.chemistry.species import canonical_isotope_key, canonical_species_identity, identity_mol_from_smiles
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import find_species, resolve_species

FORMS = {
    "acetonyl": (["C=C(C)[O]", "[CH2]C(C)=O"], 2, "[CH2]C(C)=O"),
    "isobutanal_radical": (["C[C](C)C=O", "CC(C)=C[O]"], 2, "C[C](C)C=O"),
    "allyl": (["C=C[CH2]", "[CH2]C=C"], 2, "[CH2]C=C"),
    "benzyl": (["[CH2]c1ccccc1", "C=C1C=C[CH]C=C1", "C=C1[CH]C=CC=C1"], 2, "[CH2]c1ccccc1"),
    "phenoxy": (["[O]c1ccccc1", "O=C1C=CC=C[CH]1"], 2, "[O]c1ccccc1"),
    "nitrous_oxide": (["[N-]=[N+]=O", "N#[N+][O-]"], 1, None),
    "diazomethane": (["C=[N+]=[N-]", "[CH2-][N+]#N"], 1, None),
    "amide": (["CC([O-])=[NH2+]", "CC(N)=O"], 1, "CC(N)=O"),
}

TAUTOMERS = [
    ("CC(C)=O", "C=C(C)O"),
    ("CC=O", "C=CO"),
    ("O=c1cccc[nH]1", "Oc1ccccn1"),
    ("NC=O", "N=CO"),
    ("CN=O", "C=NO"),
]


def _payload(smiles: str, multiplicity: int, charge: int = 0) -> SpeciesEntryIdentityPayload:
    return SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)


def _key(smiles: str, multiplicity: int):
    return canonical_species_identity(_payload(smiles, multiplicity))


def test_hydrogen_counts_never_move():
    for smiles, _m, _e in FORMS.values():
        for s in smiles:
            mol = identity_mol_from_smiles(s)
            rep = resonance_representative(mol)
            assert sorted(a.GetTotalNumHs() for a in rep.GetAtoms()) == sorted(a.GetTotalNumHs() for a in mol.GetAtoms())


def test_singlet_and_triplet_stay_two_species(db_session):
    singlet = resolve_species(db_session, _payload("[CH2]", 1))
    triplet = resolve_species(db_session, _payload("[CH2]", 3))
    assert singlet.id != triplet.id
    assert (singlet.smiles, triplet.smiles) == ("[CH2]", "[CH2]")


def test_isotopomer_key_is_resonance_invariant():
    assert canonical_isotope_key("[13CH2]C(C)=O") == canonical_isotope_key("[13CH2]=C(C)[O]")


def test_crotyl_species_is_stereo_blind_and_mark_survives():
    assert _key("[CH2]/C=C/C", 2)[0] == _key("C=C[CH]C", 2)[0] == "[CH2]C=CC"
    assert "/" in Chem.MolToSmiles(resonance_representative(identity_mol_from_smiles("[CH2]/C=C/C")))


def test_upload_of_either_form_resolves_to_one_species(db_session):
    a = resolve_species(db_session, _payload("C=C(C)[O]", 2))
    b = resolve_species(db_session, _payload("[CH2]C(C)=O", 2))
    assert a.id == b.id
    assert a.smiles == "[CH2]C(C)=O"
    assert find_species(db_session, _payload("C=C(C)[O]", 2)).id == a.id
    c = resolve_species(db_session, _payload("CC(C)=C[O]", 2))
    d = resolve_species(db_session, _payload("C[C](C)C=O", 2))
    assert c.id == d.id != a.id
    assert c.smiles == "C[C](C)C=O"


def test_wrong_multiplicity_is_a_different_species(db_session):
    a = resolve_species(db_session, _payload("[CH2]C(C)=O", 2))
    assert find_species(db_session, _payload("C=C(C)[O]", 1)) is None
    assert a.multiplicity == 2


CHARGED = {
    "phenolate": ("[O-]c1ccccc1", -1, "[O-]c1ccccc1"),
    "pyridine_n_oxide": ("[O-][n+]1ccccc1", 0, "[O-][n+]1ccccc1"),
    "azide": ("[N-]=[N+]=[N-]", -1, "[N-]=[N+]=[N-]"),
    "carboxylate": ("CC(=O)[O-]", -1, None),
    "nitro": ("C[N+](=O)[O-]", 0, "C[N+](=O)[O-]"),
    "enolate": ("C=C(C)[O-]", -1, None),
}


def test_n_c4h5_stays_distinct_from_i_c4h5():
    assert _key("[CH]=CC=C", 2) != _key("C=[C]C=C", 2)


@pytest.mark.parametrize("order", [("C=[C]C=C", "[CH2]C=C=C"), ("[CH2]C=C=C", "C=[C]C=C")])
def test_isobutadienyl_drawings_are_one_species(db_session, order):
    first = resolve_species(db_session, _payload(order[0], 2))
    second = resolve_species(db_session, _payload(order[1], 2))
    assert first.id == second.id
    assert find_species(db_session, _payload("C=[C]C=C", 2)).id == first.id
    assert find_species(db_session, _payload("[CH2]C=C=C", 2)).id == first.id
    assert resolve_species(db_session, _payload("[CH]=CC=C", 2)).id != first.id


def test_submitted_drawing_survives_resolution(db_session):
    from app.services.species_resolution import resolve_species_entry

    entry = resolve_species_entry(db_session, _payload("C=[C]C=C", 2))
    again = resolve_species_entry(db_session, _payload("[CH2]C=C=C", 2))
    assert again.id == entry.id
    assert entry.unmapped_smiles == "C=[C]C=C"


def test_submitted_drawing_of_an_async_upload_is_kept_on_the_job(client, db_session):
    from sqlalchemy import select

    from app.db.models.upload_job import UploadJob

    payload = {
        "species_entry": {"smiles": "C=[C]C=C", "charge": 0, "multiplicity": 2},
        "geometry": {"xyz_text": "9\nx\nC 0 0 0\nC 1 0 0\nC 2 0 0\nC 3 0 0\nH 0 1 0\nH 0 0 1\nH 2 1 0\nH 3 1 0\nH 3 0 1"},
        "calculation": {
            "type": "opt",
            "software_release": {"name": "gaussian", "version": "09"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "opt_result": {"converged": True, "n_steps": 3, "final_energy_hartree": -155.0},
        },
    }
    import app.workers.upload_worker as upload_worker
    from app.db.models.species import SpeciesEntry

    response = client.post("/api/v1/jobs/conformer", json=payload)
    assert response.status_code == 202, response.text
    job = db_session.get(UploadJob, response.json()["job_id"])
    assert job.payload["species_entry"]["smiles"] == "C=[C]C=C"
    upload_worker.run_one_job(db_session, job)
    assert job.error is None, job.error
    entry = db_session.scalar(select(SpeciesEntry).where(SpeciesEntry.unmapped_smiles == "C=[C]C=C"))
    # The job stores the species as its display form and keeps the drawing it was sent on the entry.
    assert entry is not None and entry.species.smiles == "[CH2]C=C=C"


def _labelled(smiles: str) -> list[str]:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    out = []
    for atom in mol.GetAtoms():
        labelled = Chem.Mol(mol)
        target = labelled.GetAtomWithIdx(atom.GetIdx())
        target.SetIsotope(13 if atom.GetSymbol() == "C" else 2 if atom.GetSymbol() == "H" else 0)
        if target.GetIsotope():
            out.append(Chem.MolToSmiles(labelled))
    return out


ISOTOPE_PARENTS = [
    "C[C](C)C=O", "CC(C)=C[O]", "[CH2]C=C(C)C", "C=C[C](C)C", "[CH2]C(C)=O", "C=C(C)[O]", "[CH2]C=C", "C=C[CH]C",
    "[CH2]c1ccccc1",
]


@pytest.mark.parametrize("parent", ISOTOPE_PARENTS)
def test_isotopologues_share_the_parent_species(parent):
    expected = _key(parent, 2)
    for smiles in _labelled(parent):
        assert _key(smiles, 2) == expected, smiles


def test_species_key_does_not_depend_on_which_drawing_carries_the_label():
    for a, b in [("C[C]([13CH3])C=O", "C[C]([13CH3])C=O"), ("[CH2]C=C(C)[13CH3]", "C=C[C](C)[13CH3]")]:
        assert _key(a, 2) == _key(b, 2)
    assert _key("C[C]([13CH3])C=O", 2) == _key("C[C](C)C=O", 2)


def _hexenyl_geometry(trans: bool) -> str:
    """Hex-3-en-2-yl, as the hex-3-ene isomer with one allylic hydrogen removed."""
    from rdkit.Chem import AllChem

    mol = Chem.AddHs(Chem.MolFromSmiles("CC/C=C/CC" if trans else "CC/C=C\\CC"))
    AllChem.EmbedMolecule(mol, randomSeed=7)
    AllChem.MMFFOptimizeMolecule(mol)
    allylic = next(
        h.GetIdx()
        for h in mol.GetAtoms()
        if h.GetSymbol() == "H"
        and mol.GetAtomWithIdx(h.GetNeighbors()[0].GetIdx()).GetSymbol() == "C"
        and h.GetNeighbors()[0].GetIdx() == 4
    )
    conf = mol.GetConformer()
    atoms = [a for a in mol.GetAtoms() if a.GetIdx() != allylic]
    lines = [str(len(atoms)), ""]
    for atom in atoms:
        pos = conf.GetAtomPosition(atom.GetIdx())
        lines.append(f"{atom.GetSymbol()} {pos.x:.6f} {pos.y:.6f} {pos.z:.6f}")
    return "\n".join(lines)


def test_a_drawn_mark_that_contradicts_the_geometry_is_still_refused():
    from app.api.error_contract import CodedValueError
    from app.schemas.fragments.geometry import GeometryPayload
    from app.services.species_resolution import resolve_entry_stereo

    payload = _payload("CC/C=C/[CH]C", 2)
    with pytest.raises(CodedValueError) as raised:
        resolve_entry_stereo(payload, [GeometryPayload(xyz_text=_hexenyl_geometry(trans=False))])
    assert raised.value.code == "species_stereo_contradiction"
    agreeing = resolve_entry_stereo(payload, [GeometryPayload(xyz_text=_hexenyl_geometry(trans=True))])
    assert agreeing.descriptor == "E,E"
    assert agreeing.unrepresented == ()


def test_crotyl_entries_split_on_the_descriptor_under_one_species(db_session):
    from app.services.species_resolution import resolve_species_entry

    e_entry = resolve_species_entry(db_session, _payload("[CH2]/C=C/C", 2))
    same = resolve_species_entry(db_session, _payload("C/C=C/[CH2]", 2))
    unmarked = resolve_species_entry(db_session, _payload("C=C[CH]C", 2))
    assert same.id == e_entry.id
    assert e_entry.stereo_descriptor == "E"
    assert unmarked.id != e_entry.id
    assert unmarked.stereo_descriptor == "?"
    assert unmarked.species_id == e_entry.species_id


@pytest.mark.parametrize(("smiles", "multiplicity", "label"), [("C=C[CH]C", 2, "E")])
def test_a_label_on_a_drawing_without_that_element_is_refused_when_the_stored_form_differs(smiles, multiplicity, label):
    from app.api.error_contract import CodedValueError
    from app.services.species_resolution import resolve_entry_stereo

    payload = SpeciesEntryIdentityPayload(smiles=smiles, charge=0, multiplicity=multiplicity, stereo_label=label)
    with pytest.raises(CodedValueError) as raised:
        resolve_entry_stereo(payload)
    assert raised.value.code == "species_stereo_label_invalid"
    assert Chem.MolToSmiles(identity_mol_from_smiles(smiles)) in str(raised.value)


def _centre_letter(resolved, mol: Chem.Mol) -> str:
    """The letter ``resolved`` gives the stereocentre of ``mol`` (its only tetrahedral element)."""
    from app.chemistry import stereo

    elements = stereo.frame_from_mol(mol).elements
    index = next(i for i, e in enumerate(elements) if e.kind == "tetrahedral")
    return resolved.descriptor.split(",")[index]


def test_a_label_on_a_drawing_sharing_an_element_with_the_stored_form_stays_on_its_atoms():
    from app.services.species_resolution import resolve_entry_stereo

    drawn = "FC(C(C)C)C=C[CH]C"
    resolved = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles=drawn, charge=0, multiplicity=2, stereo_label="?,R"))
    assert resolved.descriptor == "?,S,?"
    marked = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="F[C@H](C(C)C)C=C[CH]C", charge=0, multiplicity=2))
    other = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="F[C@@H](C(C)C)C=C[CH]C", charge=0, multiplicity=2))
    assert resolved.descriptor == marked.descriptor
    assert other.descriptor != marked.descriptor


def test_a_label_on_a_drawing_sharing_an_element_is_stored_on_its_entry(db_session):
    from app.services.species_resolution import resolve_species_entry

    labelled = resolve_species_entry(
        db_session, SpeciesEntryIdentityPayload(smiles="FC(C(C)C)C=C[CH]C", charge=0, multiplicity=2, stereo_label="?,R")
    )
    db_session.flush()
    assert labelled.stereo_label == "?,S,?"
    assert "S" in labelled.stereo_descriptor.split(",")
    marked = resolve_species_entry(
        db_session, SpeciesEntryIdentityPayload(smiles="F[C@H](C(C)C)C=C[CH]C", charge=0, multiplicity=2)
    )
    db_session.flush()
    assert marked.species_id == labelled.species_id


def test_an_unknown_label_and_a_label_on_the_stored_form_are_accepted():
    from app.services.species_resolution import resolve_entry_stereo

    resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="CCC=C[CH]C", charge=0, multiplicity=2, stereo_label="?"))
    stored = Chem.MolToSmiles(identity_mol_from_smiles("CCC=C[CH]C"))
    resolved = resolve_entry_stereo(
        SpeciesEntryIdentityPayload(smiles=stored, charge=0, multiplicity=2, stereo_label="E")
    )
    assert resolved.label == "E,?"


@pytest.mark.parametrize(
    ("smiles", "expected"),
    [("N#[N+][NH-]", "N=[N+]=[N-]"), ("c1c[cH-]c2cccc-2c1", "c1ccc2[cH-]ccc2c1")],
)
def test_conventional_form_wins_the_final_tie_break(smiles, expected):
    stored = Chem.MolToSmiles(identity_mol_from_smiles(smiles))
    assert stored == Chem.MolToSmiles(Chem.MolFromSmiles(expected))


# ---------------------------------------------------------------------------
# A supplied stereo assignment survives resolution
# ---------------------------------------------------------------------------


def _entry(db_session, smiles, multiplicity=2, charge=0):
    from app.services.species_resolution import resolve_species_entry

    entry = resolve_species_entry(db_session, _payload(smiles, multiplicity, charge))
    db_session.flush()
    return entry


@pytest.mark.parametrize(
    ("smiles", "descriptor"),
    [("C/C=C/[O]", "E"), ("C/C=C\\[O]", "Z"), ("[CH2]/C=C/C", "E"), ("[CH2]/C=C\\C", "Z"), ("CC=C[O]", "?")],
)
def test_one_propenoxy_and_crotyl_round_trip(db_session, smiles, descriptor):
    entry = _entry(db_session, smiles)
    assert entry.stereo_descriptor == descriptor
    assert _entry(db_session, smiles).id == entry.id


def test_propenoxy_and_its_alkyl_drawing_are_one_species_with_one_unspecified_entry(db_session):
    a = _entry(db_session, "CC=C[O]")
    b = _entry(db_session, "C[CH]C=O")
    assert a.id == b.id
    assert (a.stereo_descriptor, a.species.smiles) == ("?", "CC=C[O]")


def test_marks_on_a_bond_the_stored_form_makes_single_survive(db_session):
    e = _entry(db_session, "CC/C=C/[CH]C")
    z = _entry(db_session, "CC/C=C\\[CH]C")
    other = _entry(db_session, "CC[CH]/C=C/C")
    assert (e.stereo_descriptor, z.stereo_descriptor, other.stereo_descriptor) == ("?,E", "?,Z", "E,?")
    assert len({e.id, z.id, other.id}) == 3
    assert len({e.species_id, z.species_id, other.species_id}) == 1
    assert _entry(db_session, "CC/C=C/[CH]C").id == e.id
    assert _entry(db_session, "CC[CH]/C=C/C").id == other.id


def test_e_and_z_entries_round_trip_through_find_species_entry(db_session):
    from app.services.species_resolution import find_species_entry, resolve_entry_stereo

    for smiles in ("CC/C=C/[CH]C", "CC/C=C\\[CH]C"):
        payload = _payload(smiles, 2)
        entry = _entry(db_session, smiles)
        found = find_species_entry(db_session, entry.species, payload, resolve_entry_stereo(payload))
        assert found is not None and found.id == entry.id
        assert any(token in ("E", "Z") for token in entry.stereo_descriptor.split(","))
    # the quinoid drawing of a symmetric ring has no E/Z of its own, so it finds the entry of the aromatic drawing
    aromatic = _entry(db_session, "C[CH]c1ccccc1")
    payload = _payload("C/C=C1/C=CC=C[CH]1", 2)
    found = find_species_entry(db_session, aromatic.species, payload, resolve_entry_stereo(payload))
    assert found is not None and found.id == aromatic.id and aromatic.stereo_descriptor is None


def test_no_path_maps_a_supplied_mark_to_unknown():
    from app.services.species_resolution import resolve_entry_stereo

    for smiles, expected in [("CC/C=C/[CH]C", "?,E"), ("CC/C=C\\[CH]C", "?,Z"), ("C/C=C/[O]", "E")]:
        assert resolve_entry_stereo(_payload(smiles, 2)).descriptor == expected


def test_label_on_the_drawn_form_is_accepted_when_it_is_the_entry_drawing():
    from app.services.species_resolution import resolve_entry_stereo

    resolved = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="CCC=C[CH]C", charge=0, multiplicity=2, stereo_label="E"))
    assert resolved.label == "?,E"


@pytest.mark.parametrize("closed_first", [True, False])
def test_a_letter_on_a_bond_the_stored_drawing_does_not_have_is_refused(db_session, closed_first):
    from app.api.error_contract import CodedValueError

    closed, diradical = "C/C=C/C=C", "C[CH]/C=C/[CH2]"
    if closed_first:
        assert _entry(db_session, closed, 1).stereo_descriptor == "E"
    with pytest.raises(CodedValueError) as raised:
        _entry(db_session, diradical, 1)
    assert raised.value.code == "species_stereo_on_non_element_bond"


def test_dry_run_preview_refuses_a_letter_on_a_bond_the_stored_drawing_does_not_have(db_session):
    from app.services.contribution_bundle_dry_run import _preview_species_entry_identity

    _entry(db_session, "C/C=C/C=C", 1)

    def preview(smiles):
        items, _species = _preview_species_entry_identity(db_session, payload=_payload(smiles, 1), local_ref="x")
        return [i.action.value for i in items]

    assert preview("C/C=C/C=C") == ["would_reuse", "would_reuse"]
    assert preview("C[CH]/C=C/[CH2]") == ["would_reuse", "error"]


@pytest.mark.parametrize("smiles", ["[2H]C/C=C/C", "[H]/N=N\\[H]"])
def test_an_isotope_label_or_a_stereo_hydrogen_keeps_the_descriptor(db_session, smiles):
    entry = _entry(db_session, smiles, 1)
    assert entry.stereo_descriptor in ("E", "Z")


def test_unconnected_drawings_without_stereo_share_one_entry(db_session):
    closed = _entry(db_session, "O=O", 1)
    diradical = _entry(db_session, "[O][O]", 1)
    assert closed.species_id == diradical.species_id
    assert closed.id == diradical.id
    assert closed.stereo_descriptor is None


@pytest.mark.parametrize("drawing", ["C=C[CH]/C=C/C", "[CH2]C=C/C=C/C"])
def test_a_connected_drawing_with_the_same_mark_finds_the_stored_form_entry(db_session, drawing):
    stored = _entry(db_session, "[CH2]C=C/C=C/C")
    other = _entry(db_session, drawing)
    assert stored.species.smiles == "[CH2]C=CC=CC"
    assert stored.stereo_descriptor == "?,E,?"
    assert other.id == stored.id


# ---------------------------------------------------------------------------
# Closed-shell scope
# ---------------------------------------------------------------------------


def test_protonated_carbonyl_is_one_ion():
    assert canonical_species_identity(_payload("CC(C)=[OH+]", 1, 1)) == canonical_species_identity(_payload("C[C+](C)O", 1, 1))
    assert canonical_species_identity(_payload("CC=[OH+]", 1, 1)) == canonical_species_identity(_payload("C[CH+]O", 1, 1))


def test_moving_a_proton_is_a_different_species():
    assert _key_charged("[CH2+]CO", 1) != _key_charged("CC=[OH+]", 1)
    assert _key_charged("C=C(C)[OH2+]", 1) != _key_charged("CC(C)=[OH+]", 1)


def _key_charged(smiles, charge):
    return canonical_species_identity(_payload(smiles, 1, charge))


def test_hydrogen_counts_are_equal_across_protonated_carbonyl_forms():
    for a, b in [("CC(C)=[OH+]", "C[C+](C)O"), ("CC=[OH+]", "C[CH+]O")]:
        ha = sorted(x.GetTotalNumHs() for x in identity_mol_from_smiles(a).GetAtoms())
        hb = sorted(x.GetTotalNumHs() for x in identity_mol_from_smiles(b).GetAtoms())
        assert ha == hb


def test_n_oxide_dative_and_charge_separated_are_one():
    keys = {_key("C[N+](C)(C)[O-]", 1), _key("C[N](C)(C)->[O]", 1), _key("C[N](C)(C)=O", 1)}
    assert len(keys) == 1
    assert keys.pop()[1]


def test_an_allene_mark_on_a_radical_drawing_survives_the_display_form():
    from app.services.species_resolution import resolve_entry_stereo

    marked = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="[12C]C=[C@]=CC", charge=0, multiplicity=3))
    plain = resolve_entry_stereo(SpeciesEntryIdentityPayload(smiles="CC=[C@]=CC", charge=0, multiplicity=1))
    assert (marked.descriptor, plain.descriptor) == ("Ra", "Ra")


def _cation_display(smiles: str) -> str:
    return canonical_species_identity(_payload(smiles, 1, 1))[0]


def _cumulated_ring_heteroatoms(mol: Chem.Mol) -> list[int]:
    return [
        a.GetIdx()
        for a in mol.GetAtoms()
        if a.IsInRing() and a.GetAtomicNum() != 6 and sum(b.GetBondTypeAsDouble() == 2 for b in a.GetBonds()) > 1
    ]


@pytest.mark.parametrize(
    ("smiles", "display"),
    [
        ("[CH2+]c1cccnc1", "[CH2+]c1cccnc1"),
        ("C[CH+]c1cccnc1", "C[CH+]c1cccnc1"),
        ("C[CH+]C=Cc1cccnc1", "CC=C[CH+]c1cccnc1"),
        ("[CH2+]c1cncnc1", "[CH2+]c1cncnc1"),
        ("[CH2+]c1ncco1", "[CH2+]c1ncco1"),
        ("[CH2+]c1nccs1", "[CH2+]c1nccs1"),
        ("C[CH+]c1nccs1", "C[CH+]c1nccs1"),
    ],
)
def test_a_pyridine_type_ring_nitrogen_never_donates(smiles, display):
    from app.chemistry import stereo_union
    from app.chemistry.resonance import resonance_forms
    from app.chemistry.species import drawn_identity_mol_from_smiles

    assert _cation_display(smiles) == display
    forms, capped = resonance_forms(Chem.MolFromSmiles(smiles))
    assert not capped and not any(_cumulated_ring_heteroatoms(f) for f in forms)
    entry = stereo_union.entry_frame(drawn_identity_mol_from_smiles(smiles), drawn_identity_mol_from_smiles(display), 1)
    kinds = [e.kind for e in entry.elements]
    assert "axial" not in kinds
    if smiles.startswith("[CH2+]"):
        assert kinds == []


@pytest.mark.parametrize(
    ("smiles", "display"),
    [
        ("[CH2+]c1ccco1", "C=C1C=CC=[O+]1"),
        ("[CH2+]c1cccs1", "C=C1C=CC=[S+]1"),
        ("[CH2+]c1ccc[nH]1", "C=C1C=CC=[NH+]1"),
        ("C[CH+]c1ccc(OC)cc1", "CC=C1C=CC(=[O+]C)C=C1"),
        # Oxazole, benzoxazole and imidazole: the ring O or NH donates, the pyridine-type N does not.
        ("[CH2+]c1cnco1", "C=C1C=NC=[O+]1"),
        ("[CH2+]c1ccc2ncoc2c1", "C=c1ccc2c(c1)[O+]=CN=2"),
        ("[CH2+]c1cnc[nH]1", "C=C1C=NC=[NH+]1"),
    ],
)
def test_a_pi_lone_pair_still_donates(smiles, display):
    assert _cation_display(smiles) == display
    assert not _cumulated_ring_heteroatoms(Chem.MolFromSmiles(display))


def test_display_drawings_differ_from_main_only_where_listed():
    import json
    from pathlib import Path

    from app.chemistry.species import species_identity_key_of

    data = json.loads((Path(__file__).parents[1] / "fixtures" / "resonance_display_vs_main.json").read_text())
    assert len(data["rows"]) == 403
    differences, keys = {}, []
    for smiles, charge, multiplicity, main_display, main_key in data["rows"]:
        payload = _payload(smiles, multiplicity, charge)
        display = canonical_species_identity(payload)[0]
        if display != main_display:
            differences[f"{smiles}|{charge}|{multiplicity}"] = display
        if str(species_identity_key_of(payload)) != main_key:
            keys.append(smiles)
    assert differences == {k: v[0] for k, v in data["differences"].items()}
    assert keys == []
