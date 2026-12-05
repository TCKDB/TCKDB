"""The union stereo frame: E/Z about every bond that is stereogenic in some form of a species' connected resonance
set is part of the entry, read against the species' stored drawing."""

from __future__ import annotations

import collections

import pytest
from rdkit import Chem, rdBase
from rdkit.Chem import AllChem, rdCIPLabeler

from app.api.error_contract import CodedValueError
from app.chemistry import stereo
from app.chemistry.resonance import resonance_forms
from app.chemistry.species import canonical_species_identity
from app.chemistry.stereo_union import entry_frame
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import resolve_entry_stereo
from tests.services._union_stereo_geometries import backbone_isomers, geometry, smiles_orders

rdBase.DisableLog("rdApp.*")


def _payload(smiles, charge=0, multiplicity=2, label=None):
    return SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity, stereo_label=label)


def _key(smiles, charge=0, multiplicity=2, *, geometries=(), label=None, stored=None):
    """The entry key a deposit resolves to against the species' stored drawing ``stored`` (default: its own)."""

    payload = _payload(smiles, charge, multiplicity, label)
    display = canonical_species_identity(_payload(stored or smiles, charge, multiplicity))[0]
    resolved = resolve_entry_stereo(payload, list(geometries), display_smiles=display)
    return (resolved.descriptor, getattr(resolved, "frame_smiles", None))


# ---------------------------------------------------------------------------
# 1. Backbone isomers deposited with geometry only
# ---------------------------------------------------------------------------

BACKBONES = [
    ("1-ethyl-3-methylallyl", "CC=C[CH]CC", [(0, 1, 2, 3), (1, 2, 3, 4)], 0, 2, 4),
    ("1,3-dimethylallyl", "C[CH]C=CC", [(0, 1, 2, 3), (1, 2, 3, 4)], 0, 2, 3),
    ("1,3-dimethylallyl cation", "CC=C[CH+]C", [(0, 1, 2, 3), (1, 2, 3, 4)], 1, 1, 3),
    ("1-methylpentadienyl", "[CH2]C=CC=CC", [(0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5)], 0, 2, 8),
]


@pytest.mark.parametrize(("name", "smiles", "torsions", "charge", "mult", "expected"), BACKBONES, ids=[b[0] for b in BACKBONES])
def test_geometry_backbone_isomers_split(name, smiles, torsions, charge, mult, expected):
    keys = set()
    for _label, angles in backbone_isomers(smiles, torsions):
        keys.add(_key(smiles, charge, mult, geometries=[geometry(smiles, angles)]))
    assert len(keys) == expected, sorted(keys, key=str)


@pytest.mark.parametrize(("name", "smiles", "torsions", "charge", "mult", "expected"), BACKBONES, ids=[b[0] for b in BACKBONES])
def test_one_key_per_isomer_over_atom_orders(name, smiles, torsions, charge, mult, expected):
    for label, angles in backbone_isomers(smiles, torsions):
        keys = set()
        for text in smiles_orders(smiles):
            for order in range(6):
                keys.add(_key(text, charge, mult, geometries=[geometry(smiles, angles, order=order)], stored=smiles))
        assert len(keys) == 1, (label, sorted(keys, key=str))


ISOTOPIC_DRAWINGS = ["C[CH]C=C[13CH3]", "CC=C[CH][13CH3]"]


def test_one_key_per_isotopic_isomer_over_drawings_and_atom_orders():
    """Only one end of 1,3-dimethylallyl is 13C: the four isomers keep four keys whatever the drawing."""

    keys_of = {}
    for label, angles in backbone_isomers("C[CH]C=CC", [(0, 1, 2, 3), (1, 2, 3, 4)]):
        keys = set()
        for drawing in ISOTOPIC_DRAWINGS:
            for text in smiles_orders(drawing, count=4):
                for order in range(4):
                    keys.add(
                        _key(
                            text,
                            0,
                            2,
                            geometries=[geometry(drawing, angles, order=order, isotopes={4: 13})],
                            stored="C[CH]C=CC",
                        )
                    )
        assert len(keys) == 1, (label, sorted(keys, key=str))
        keys_of[label] = next(iter(keys))
    assert len(set(keys_of.values())) == 4, keys_of
    assert keys_of["t/c"] != keys_of["c/t"]


@pytest.mark.parametrize(
    ("near", "far"),
    [("C/C=C/[CH][13CH3]", "C[CH]/C=C/[13CH3]")],
)
def test_marks_on_the_two_ends_of_an_isotopic_allyl_are_different_entries(near, far):
    stored = "C[CH]C=CC"
    assert _key(near, 0, 2, stored=stored) != _key(far, 0, 2, stored=stored)


# ---------------------------------------------------------------------------
# 2. Invariance over every connected drawing and every route
# ---------------------------------------------------------------------------

CURATED = [
    ("1-methylallyl", "C=C[CH]C", 0, 2),
    ("1,3-dimethylallyl", "CC=C[CH]C", 0, 2),
    ("1-ethyl-3-methylallyl", "CCC=C[CH]C", 0, 2),
    ("1-methylpentadienyl", "CC=CC=C[CH2]", 0, 2),
    ("1,5-dimethylpentadienyl", "CC=CC=C[CH]C", 0, 2),
    ("conjugated enoxy", "CC=CC=C[O]", 0, 2),
    ("1-methylpentadienyl anion", "CC=CC=C[CH2-]", -1, 1),
    ("hexatriene diyl", "[CH2]C=CC=C[CH2]", 0, 3),
    ("1-methylthioallyl", "CC=C[S]", 0, 2),
    ("1-phenylethyl", "C[CH]c1ccccc1", 0, 2),
    ("1-phenylethyl cation", "C[CH+]c1ccccc1", 1, 1),
    ("1-(4-methylphenyl)ethyl", "C[CH]c1ccc(C)cc1", 0, 2),
    ("N-methylanilino", "C[N]c1ccccc1", 0, 2),
    ("1-(2-methylphenyl)ethyl", "C[CH]c1ccccc1C", 0, 2),
    ("1-(2-pyridyl)ethyl", "C[CH]c1ccccn1", 0, 2),
]


ARYL = [
    ("1-phenylethyl", "C[CH]c1ccccc1", 0, 2, 1),
    ("1-phenylethyl cation", "C[CH+]c1ccccc1", 1, 1, 1),
    ("1-(4-methylphenyl)ethyl", "C[CH]c1ccc(C)cc1", 0, 2, 1),
    ("N-methylanilino", "C[N]c1ccccc1", 0, 2, 1),
    ("1-(2-methylphenyl)ethyl", "C[CH]c1ccccc1C", 0, 2, 2),
    ("1-(2-pyridyl)ethyl", "C[CH]c1ccccn1", 0, 2, 2),
]


@pytest.mark.parametrize(("name", "smiles", "charge", "mult", "expected"), ARYL, ids=[a[0] for a in ARYL])
def test_a_symmetric_aryl_ring_adds_no_element_and_an_unsymmetric_one_does(name, smiles, charge, mult, expected):
    """The ring flip turns the letter over, so only a ring without that symmetry has a real E/Z about the bond."""

    keys = set()
    for angle in (0.0, 180.0):
        per_angle = set()
        for seed in (3, 5):
            for order in range(6):
                per_angle.add(_key(smiles, charge, mult, geometries=[geometry(smiles, [((0, 1, 2, 3), angle)], seed=seed, order=order)]))
        assert len(per_angle) == 1, (angle, sorted(per_angle, key=str))
        keys |= per_angle
    assert len(keys) == expected, sorted(keys, key=str)


@pytest.mark.parametrize("marks", [
    ("C/C=C1/C=CC=C[CH]1", "C/C=C1\\C=CC=C[CH]1"),
    ("C\\C=C1/C=CC=C[CH]1", "C/C=C1/C=CC=C[CH]1"),
])
def test_quinoid_marks_of_a_symmetric_ring_are_one_entry(marks):
    stored = "C[CH]c1ccccc1"
    assert len({_key(m, 0, 2, stored=stored) for m in marks}) == 1


def test_a_linear_and_a_bent_sigma_vinyl_geometry_of_an_allyl_allene_agree():
    smiles = "[CH2]C=C=CC"
    keys = set()
    for angle in (None, 150.0):
        angles = [] if angle is None else [((1, 2, 3, 4), 0.0)]
        keys.add(_key(smiles, 0, 2, geometries=[geometry(smiles, angles)]))
    assert len({k[0].split(",")[0] for k in keys}) == 1
    assert all("," not in k[0] for k in keys), keys


def _ez_bonds(form):
    frame = stereo.frame_from_mol(form)
    return {
        frozenset(frame.marked_index[i] for i in e.atoms) for e in frame.elements if e.kind == "double_bond"
    }


def _letter(mol_h, a, b):
    mol = Chem.Mol(mol_h)
    Chem.AssignStereochemistryFrom3D(mol)
    rdCIPLabeler.AssignCIPLabels(mol)
    bond = mol.GetBondBetweenAtoms(a, b)
    return bond.GetProp("_CIPCode") if bond.HasProp("_CIPCode") else "-"


def _canonical_config(config, autos):
    """``{pair: letter}`` reduced over the skeleton automorphisms."""

    best = None
    for sigma in autos:
        mapped = tuple(sorted((tuple(sorted((sigma[a], sigma[b]))), letter) for (a, b), letter in config.items()))
        best = mapped if best is None or mapped < best else best
    return best


@pytest.mark.parametrize(("name", "smiles", "charge", "mult"), CURATED, ids=[c[0] for c in CURATED])
def test_invariance_over_connected_drawings_and_routes(name, smiles, charge, mult):
    base = Chem.MolFromSmiles(smiles)
    stored = canonical_species_identity(_payload(smiles, charge, mult))[0]
    forms, _capped = resonance_forms(base)
    sets = [_ez_bonds(f) for f in forms]
    entry = entry_frame(base, Chem.MolFromSmiles(stored), mult)
    kept = {frozenset(entry.deposit_atoms(e)) for e in entry.frame.elements if len(e.atoms) == 2}
    union = sorted((p for p in frozenset().union(*sets) if p in kept), key=sorted)
    skeleton = Chem.RWMol(base)
    for atom in skeleton.GetAtoms():
        atom.SetIsotope(atom.GetTotalNumHs() + 1)
        atom.SetNumRadicalElectrons(0)
        atom.SetFormalCharge(0)
        atom.SetNoImplicit(True)
        atom.SetNumExplicitHs(0)
    for bond in skeleton.GetBonds():
        bond.SetBondType(Chem.BondType.SINGLE)
    skeleton = skeleton.GetMol()
    autos = [list(m) for m in skeleton.GetSubstructMatches(skeleton, uniquify=False)]
    over: dict = collections.defaultdict(set)
    by_config: dict = collections.defaultdict(set)
    for seed in (1, 2, 3, 4):
        rep = Chem.AddHs(forms[0])
        if AllChem.EmbedMolecule(rep, randomSeed=seed) != 0:
            continue
        xyz = xyz_of_mol(rep)
        form_hs = []
        for form in forms:
            form_h = Chem.AddHs(form)
            form_h.RemoveAllConformers()
            form_h.AddConformer(Chem.Conformer(rep.GetConformer()), assignId=True)
            form_hs.append(form_h)
        config = {
            tuple(sorted(pair)): next(_letter(fh, *sorted(pair)) for fh, s in zip(form_hs, sets, strict=True) if pair in s)
            for pair in union
        }
        key = _key(smiles, charge, mult, geometries=[GeometryPayload(xyz_text=xyz)], stored=stored)
        by_config[_canonical_config(config, autos)].add(key)
        for form, form_h, bonds in zip(forms, form_hs, sets, strict=True):
            plain = Chem.MolToSmiles(form)
            marked_mol = Chem.Mol(form_h)
            Chem.AssignStereochemistryFrom3D(marked_mol)
            marked = Chem.MolToSmiles(Chem.RemoveHs(marked_mol))
            info = tuple(sorted((tuple(sorted(p)), config[tuple(sorted(p))]) for p in bonds if p in kept))
            over[info].add(("marks", _key(marked, charge, mult, stored=stored)))
            label = stereo.descriptor_of_mol(Chem.MolFromSmiles(marked))
            if label and any(t not in "?-" for t in label.split(",")):
                try:
                    over[info].add(("label", _key(plain, charge, mult, label=label, stored=stored)))
                except CodedValueError:
                    pass
    for info, keys in over.items():
        assert len({k for _route, k in keys}) == 1, (name, info, sorted(keys, key=str))
    seen: dict = {}
    for config, keys in by_config.items():
        assert len(keys) == 1, (name, config, keys)
        (only,) = keys
        assert seen.setdefault(only, config) == config, (name, "different configurations share a key", only)


def xyz_of_mol(mol_h):
    conf = mol_h.GetConformer()
    lines = [str(mol_h.GetNumAtoms()), ""]
    for atom in mol_h.GetAtoms():
        p = conf.GetAtomPosition(atom.GetIdx())
        lines.append(f"{atom.GetSymbol()} {p.x:.6f} {p.y:.6f} {p.z:.6f}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 3. Unconnected drawings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("order", [("C/C=C/C=C", "C/C=C/[CH][CH2]"), ("C/C=C/[CH][CH2]", "C/C=C/C=C")])
def test_closed_shell_and_diradical_drawings_share_an_entry(order):
    stored = order[0]
    assert _key(order[0], 0, 1, stored=stored) == _key(order[1], 0, 1, stored=stored)
    assert _key(order[0], 0, 1, stored=stored)[0] == "E"


def test_unconnected_letter_on_a_non_element_bond_is_refused():
    with pytest.raises(CodedValueError) as raised:
        _key("C[CH]/C=C/[CH2]", 0, 1, stored="C/C=C/C=C")
    assert raised.value.code == "species_stereo_on_non_element_bond"


# ---------------------------------------------------------------------------
# 4. Marks and label on the same bond
# ---------------------------------------------------------------------------


def test_marks_and_label_on_the_same_bond_are_one_entry():
    stored = "C=CC=C[CH]C"
    marks = _key("C=C[CH]/C=C/C", stored=stored)
    label = _key("C=C[CH]C=CC", label="E", stored=stored)
    assert marks == label
    assert marks[1] is None


# ---------------------------------------------------------------------------
# 5. Conformers of a diene
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("smiles", "torsions", "deposit", "mult"),
    [
        ("C=CC=C", [(0, 1, 2, 3)], "C=CC=C", 1),
        ("C=CC=CC", [(0, 1, 2, 3), (1, 2, 3, 4)], "C=CC=CC", 1),
        ("C=CC=CC", [(0, 1, 2, 3), (1, 2, 3, 4)], "CC=C[CH][CH2]", 1),
    ],
    ids=["butadiene", "1,3-pentadiene", "1,3-pentadiene as the diradical drawing"],
)
def test_s_cis_and_s_trans_are_one_entry(smiles, torsions, deposit, mult):
    keys = set()
    for central in (180.0, 0.0):
        angles = [(torsions[0], central)] + [(t, 180.0) for t in torsions[1:]]
        keys.add(_key(deposit, 0, mult, geometries=[geometry(smiles, angles)], stored="C=CC=CC" if len(torsions) > 1 else deposit))
    assert len(keys) == 1


# ---------------------------------------------------------------------------
# 7. W and sickle conformers under one entry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backbone", [(0.0, 0.0), (180.0, 180.0)], ids=["u", "w"])
def test_u_and_w_conformers_are_refused_beside_a_sickle(backbone):
    smiles = "[CH2]C=CC=C"
    torsions = [(0, 1, 2, 3), (1, 2, 3, 4)]
    w = geometry(smiles, [(torsions[0], backbone[0]), (torsions[1], backbone[1])])
    sickle = geometry(smiles, [(torsions[0], 0.0), (torsions[1], 180.0)])
    with pytest.raises(CodedValueError) as raised:
        _key(smiles, geometries=[w, sickle])
    assert raised.value.code == stereo.W_SPECIES_STEREO_CONTRADICTION


# ---------------------------------------------------------------------------
# Read: elements of an isotopically labelled entry
# ---------------------------------------------------------------------------


def test_an_isotopic_entry_of_a_symmetric_drawing_names_no_element():
    from app.services.scientific_read.species_identity import stereo_elements

    assert stereo_elements("C[CH]C=CC", 2, "E,?")
    assert stereo_elements("C[CH]C=CC", 2, "E,?", isotopic=True) == []
    assert stereo_elements("C[CH]C=CCC", 2, "E,?", isotopic=True)


def test_an_isotopic_entry_of_a_symmetric_drawing_names_no_centre():
    from app.services.scientific_read.species_identity import stereo_elements

    for smiles in ("C[C@@H](O)C[C@H](C)O", "C[C@@H](O)C[C@@H](C)O"):
        assert stereo_elements(smiles, 1, "S,R")
        assert stereo_elements(smiles, 1, "S,R", isotopic=True) == []
    assert stereo_elements("C[C@@H](O)C[C@H](CC)O", 1, "S,R", isotopic=True)


# ---------------------------------------------------------------------------
# A centre whose letter depends on the resonance form it is read on
# ---------------------------------------------------------------------------

CENTRE_SMILES = "CC(C)[C{a}H](C)C=C[CH][C{b}H](C)C(C)C"


def _forms_smiles(smiles):
    base = Chem.MolFromSmiles(smiles)
    forms, _capped = resonance_forms(base)
    out = set()
    for form in forms:
        out.add(Chem.MolToSmiles(form))
        for root in range(form.GetNumAtoms()):
            out.add(Chem.MolToSmiles(form, rootedAtAtom=root, canonical=False))
    return out


def test_a_centre_whose_cip_letter_turns_between_resonance_forms_gives_one_key_per_molecule():
    """Four tag pairs, three molecules (the two same-sense pairs are one meso form); every drawing of one agrees."""

    stored = CENTRE_SMILES.format(a="", b="")
    keys_of = {}
    for a in ("@", "@@"):
        for b in ("@", "@@"):
            keys = {_key(text, 0, 2, stored=stored) for text in _forms_smiles(CENTRE_SMILES.format(a=a, b=b))}
            assert len(keys) == 1, (a, b, sorted(keys, key=str))
            keys_of[(a, b)] = next(iter(keys))
    assert keys_of[("@", "@")] == keys_of[("@@", "@@")]
    assert len(set(keys_of.values())) == 3, keys_of


def test_the_swapped_letter_of_a_turned_centre_is_recorded_on_the_frame():
    smiles = CENTRE_SMILES.format(a="@", b="@")
    entry = entry_frame(Chem.MolFromSmiles(smiles), Chem.MolFromSmiles(CENTRE_SMILES.format(a="", b="")), 2)
    flips = [turned for _perm, turned in stereo.element_symmetries(entry.frame) if turned]
    assert flips
    assert any(entry.frame.elements[i].kind == "tetrahedral" for turned in flips for i, hit in enumerate(turned) if hit)


def test_a_partial_bond_is_read_on_the_best_ranked_form_where_it_is_double():
    from rdkit.Geometry import Point3D

    from app.chemistry import resonance as res
    from app.chemistry import stereo_union

    smiles = "CCC=C(C(C)C)C=C[CH]C"
    bond = (2, 3)
    base = Chem.MolFromSmiles(smiles)
    forms, _capped = resonance_forms(base)
    holding = [stereo.constitution_mol(f) for f in forms if f.GetBondBetweenAtoms(*bond).GetBondTypeAsDouble() == 2]
    assert len(holding) == 2
    descriptors = {}
    for angle in (180.0, 0.0):
        payload = geometry(smiles, [((1, 2, 3, 7), angle), ((3, 7, 8, 9), 180.0)])
        lines = payload.xyz_text.strip().splitlines()[2:]
        points = [Point3D(*(float(v) for v in line.split()[1:])) for line in lines]
        letters = [stereo_union._letter(form, points, bond) for form in holding]
        assert set(letters) == {"E", "Z"}, letters  # the two forms read the same geometry as opposite letters
        best = min(
            (form for form in forms if form.GetBondBetweenAtoms(*bond).GetBondTypeAsDouble() == 2), key=res._rank
        )
        expected = stereo_union._letter(stereo.constitution_mol(best), points, bond)
        descriptors[angle] = (_key(smiles, 0, 2, geometries=[payload], stored=smiles)[0].split(","), expected)
    (turned_180, expected_180), (turned_0, expected_0) = descriptors[180.0], descriptors[0.0]
    (position,) = [i for i, (a, b) in enumerate(zip(turned_180, turned_0, strict=True)) if a != b]
    assert (turned_180[position], turned_0[position]) == (expected_180, expected_0)


@pytest.mark.parametrize("smiles", ["C/C=C/C", "C[C@H](O)/C=C/C", "CC=C", "C1CCCCC1", "C/C=C/C=C/C"])
def test_unaffected_species_take_the_display_path(smiles):
    mol = Chem.MolFromSmiles(smiles)
    entry = entry_frame(mol, mol, 1)
    assert entry.union_pairs == ()
    assert "union" not in entry.frame.cache
    assert [e.kind for e in entry.frame.elements] == [e.kind for e in stereo.frame_from_mol(mol).elements]


@pytest.mark.parametrize(
    ("smiles", "multiplicity", "expected"),
    [
        ("C[CH]c1ccccc1C", 2, "ez_isomer"),
        ("C[CH]c1ccccc1", 2, "achiral"),
        ("CC=C[CH]C", 2, "ez_isomer"),
        ("C[C@H](O)[CH]c1ccccc1C", 2, "diastereomer"),
        ("OC1[CH]C=CC=C1", 2, "achiral"),
        ("CC1[CH]C=CC1C", 2, "diastereomer"),
        ("CC=C1CCC(F)CC1", 1, "enantiomer"),
        ("FC1[CH]C=C(C=CC)C=C1", 2, "diastereomer"),
        ("CC=[C]C=CC", 2, "diastereomer"),
    ],
)
def test_species_stereo_kind_counts_the_elements_of_the_resonance_set(smiles, multiplicity, expected):
    from app.chemistry.species import classify_stereo_kind, identity_mol_from_smiles, species_stereo_kinds

    ident = stereo.constitution_mol(identity_mol_from_smiles(smiles))
    kind, _label = classify_stereo_kind(ident, species_stereo_kinds(smiles, multiplicity))
    assert kind.value == expected


def test_a_species_whose_union_frame_has_an_element_is_stored_as_ez_isomer(db_session):
    from app.services.species_resolution import resolve_species

    species = resolve_species(db_session, _payload("C[CH]c1ccccc1C"))
    assert species.stereo_kind.value == "ez_isomer"
    assert resolve_species(db_session, _payload("C[CH]c1ccccc1")).stereo_kind.value == "achiral"


# ---------------------------------------------------------------------------
# Elements an automorphism turns over together
# ---------------------------------------------------------------------------

BIS = "C[CH]c1ccc([CH]C)cc1"
BIS_TORSIONS = ((0, 1, 2, 3), (7, 6, 5, 4))


def _bis_keys(first, second):
    keys = set()
    for seed in (3, 5):
        for order in (0, 1, 2):
            payload = geometry(BIS, [(BIS_TORSIONS[0], first), (BIS_TORSIONS[1], second)], seed=seed, order=order)
            keys.add(_key(BIS, 0, 3, geometries=[payload]))
    return keys


def test_bonds_an_automorphism_turns_over_together_stay_elements():
    """Syn and anti of the triplet bis-radical are two entries: the ring flip turns both exo bonds at once."""

    syn, anti = _bis_keys(0.0, 0.0), _bis_keys(0.0, 180.0)
    assert len(syn) == 1 and len(anti) == 1, (syn, anti)
    assert syn == _bis_keys(180.0, 180.0) and anti == _bis_keys(180.0, 0.0)
    assert syn != anti
    assert all(descriptor and "?" not in descriptor for descriptor, _ in syn | anti), (syn, anti)


def test_a_bond_an_automorphism_turns_over_alone_is_dropped():
    smiles = "C[CH]c1ccc(C)cc1"
    mol = Chem.MolFromSmiles(smiles)
    assert entry_frame(mol, mol, 2).union_pairs == ()


# ---------------------------------------------------------------------------
# Automorphisms that fix every element and turn some letters
# ---------------------------------------------------------------------------

FIXED = "F[C{tag}H]1[CH]C=C(C=CC)C=C1"
FIXED_TORSIONS = ((3, 4, 5, 6), (4, 5, 6, 7))


def _fixed_drawings():
    base = Chem.MolFromSmiles(FIXED.format(tag=""))
    forms, _capped = resonance_forms(base)
    out = set()
    for form in forms:
        out.update(smiles_orders(Chem.MolToSmiles(form), 3))
    return sorted(out)


@pytest.mark.parametrize("tag", ["@", "@@"])
@pytest.mark.parametrize("tail", [0.0, 180.0])
def test_a_fixed_centre_beside_a_turned_ring_reads_one_key_over_atom_orders_and_drawings(tag, tail):
    stored = FIXED.format(tag="")
    for exo in (0.0, 180.0):
        keys = set()
        for seed in (3, 7):
            for order in (0, 1, 2, 3):
                payload = geometry(
                    FIXED.format(tag=tag), [(FIXED_TORSIONS[0], exo), (FIXED_TORSIONS[1], tail)], seed=seed, order=order
                )
                for drawing in _fixed_drawings():
                    keys.add(_key(drawing, 0, 2, geometries=[payload], stored=stored))
        assert len(keys) == 1, (exo, sorted(keys, key=str))


def test_each_symmetry_of_a_union_frame_is_kept_with_its_own_turned_letters():
    stored = Chem.MolFromSmiles(BIS)
    frame = entry_frame(stored, stored, 3).frame
    symmetries = stereo.element_symmetries(frame)
    identity = tuple(range(len(frame.elements)))
    assert (identity, None) in symmetries
    assert len(set(symmetries)) == len(symmetries)
    assert any(perm == identity and flips for perm, flips in symmetries)
    assert {perm for perm, flips in symmetries if flips} == {perm for perm, _flips in symmetries}


def test_a_centre_the_ring_flip_turns_over_alone_beside_a_ring_axis_is_no_element():
    stored = Chem.MolFromSmiles(FIXED.format(tag=""))
    assert [e.kind for e in entry_frame(stored, stored, 2).elements] == ["double_bond", "axial"]


def test_exo_rotamers_of_a_fixed_centre_are_two_axis_configurations():
    """The C-F configuration and the exo rotamer are one axis: flipping either flips ``Ra``/``Sa``, flipping both keeps it."""

    stored = FIXED.format(tag="")
    read: dict[tuple[str, float], str] = {}
    for tag in ("@", "@@"):
        for exo in (0.0, 180.0):
            keys = set()
            runs = [(3, order) for order in range(10)] + [(7, order) for order in range(3)]
            for seed, order in runs:
                payload = geometry(
                    FIXED.format(tag=tag), [(FIXED_TORSIONS[0], exo), (FIXED_TORSIONS[1], 180.0)], seed=seed, order=order
                )
                for drawing in _fixed_drawings():
                    keys.add(_key(drawing, 0, 2, geometries=[payload], stored=stored))
            assert len(keys) == 1, (tag, exo, sorted(keys, key=str))
            read[(tag, exo)] = keys.pop()[0]
    assert all(set(descriptor.split(",")) <= {"E", "Ra", "Sa"} for descriptor in read.values()), read
    assert all(descriptor.split(",")[1] in ("Ra", "Sa") for descriptor in read.values()), read
    assert read[("@", 0.0)] != read[("@", 180.0)]
    assert read[("@", 0.0)] != read[("@@", 0.0)]
    assert read[("@", 0.0)] == read[("@@", 180.0)]
    assert read[("@", 180.0)] == read[("@@", 0.0)]


def test_an_axis_of_a_ring_form_gives_the_same_resonance_rank_and_display():
    from app.chemistry import resonance

    assert canonical_species_identity(_payload(FIXED.format(tag=""), 0, 2))[0] == "CC=CC1=C[CH]C(F)C=C1"
    forms, _capped = resonance_forms(Chem.MolFromSmiles(FIXED.format(tag="")))
    by_smiles = {Chem.MolToSmiles(f): resonance._rank(f) for f in forms}
    assert by_smiles["C[CH]C=C1C=CC(F)C=C1"][4] == by_smiles["CC=CC1=C[CH]C(F)C=C1"][4] == -2
    assert by_smiles["CC=CC1=C[CH]C(F)C=C1"] < by_smiles["C[CH]C=C1C=CC(F)C=C1"]


# ---------------------------------------------------------------------------
# An allene axis that exists only in another resonance form
# ---------------------------------------------------------------------------

ALLENE_FORM = "C[CH]C=C=CC"
ALLENE_DEPOSITS = ["CC=[C]C=CC", ALLENE_FORM]


def _allene_form_mol(torsion, seed=3):
    """The allene form of ``CC=[C]C=CC`` with the given axis torsion and its radical end planar and trans."""

    from rdkit.Chem import rdMolTransforms

    from tests.services import _cumulene_fixtures as fx

    mol = fx.build(ALLENE_FORM, torsion, seed=seed)
    rdMolTransforms.SetDihedralDeg(mol.GetConformer(), 3, 2, 1, 0, 180.0)
    return mol


def test_the_two_enantiomers_of_an_axis_in_another_form_are_two_keys_over_atom_orders_and_drawings():
    from tests.services import _cumulene_fixtures as fx

    stored = "CC=[C]C=CC"
    found = {}
    for name, base in (("M", _allene_form_mol(-90.0)), ("P", fx.mirror(_allene_form_mol(-90.0)))):
        keys = set()
        for order in range(10):
            xyz = fx.xyz(fx.renumbered(fx.rotated(base, order), order))
            payload = GeometryPayload(xyz_text=xyz)
            for deposit in [*ALLENE_DEPOSITS, *smiles_orders(stored, 2)]:
                keys.add(_key(deposit, 0, 2, geometries=[payload], stored=stored))
        assert len(keys) == 1, (name, sorted(keys, key=str))
        found[name] = keys.pop()[0]
    tokens = {name: descriptor.split(",") for name, descriptor in found.items()}
    assert len(tokens["M"]) == len(tokens["P"]) == 3
    assert [t for t in tokens["M"] if t in ("Ra", "Sa")] == ["Ra"]
    assert [t for t in tokens["P"] if t in ("Ra", "Sa")] == ["Sa"]
    assert [t for t in tokens["M"] if t not in ("Ra", "Sa")] == [t for t in tokens["P"] if t not in ("Ra", "Sa")]


def test_an_axis_of_another_form_is_an_element_and_a_flat_geometry_leaves_it_unknown():
    from tests.services import _cumulene_fixtures as fx

    stored = Chem.MolFromSmiles("CC=[C]C=CC")
    assert sorted(e.kind for e in entry_frame(stored, stored, 2).elements) == ["axial", "double_bond", "double_bond"]
    flat = GeometryPayload(xyz_text=fx.xyz(_allene_form_mol(0.0)))
    twisted = GeometryPayload(xyz_text=fx.xyz(_allene_form_mol(-90.0)))
    read = _key("CC=[C]C=CC", 0, 2, geometries=[twisted])[0].split(",")
    flat_read = _key("CC=[C]C=CC", 0, 2, geometries=[flat])[0].split(",")
    assert read.count("Ra") == 1
    assert flat_read[read.index("Ra")] == "?"


# ---------------------------------------------------------------------------
# Tied elements: one key per isomer whatever the atom order
# ---------------------------------------------------------------------------

TIED_CHAINS = [
    ("1,7-dimethylheptatrienyl", "CC=C[CH]C=CC=CC", "CC=CC=C[CH]C=CC"),
    ("1-methylnonatetraenyl", "C[CH]C=CC=CC=CC=CC", "CC=CC=CC=CC=C[CH]C"),
    ("1,9-dimethylnonatetraenyl", "CC=CC=C[CH]C=CC=CC", "CC=C[CH]C=CC=CC=CC"),
    ("1,9-difluorononatetraenyl", "FC=CC=C[CH]C=CC=CF", "FC=C[CH]C=CC=CC=CF"),
]
TIED_ISOMERS = ["tttttttt", "ctttctct", "cctttttt", "tccttttt", "tctctttt", "ttcttttt", "tttcttct"]


def _chain_torsions(smiles):
    count = Chem.MolFromSmiles(smiles).GetNumAtoms()
    return [(i, i + 1, i + 2, i + 3) for i in range(count - 3)]


def _rooted(smiles):
    mol = Chem.MolFromSmiles(smiles)
    return list(dict.fromkeys(Chem.MolToSmiles(mol, rootedAtAtom=r, canonical=False) for r in range(mol.GetNumAtoms())))


@pytest.mark.parametrize(("name", "smiles", "other"), TIED_CHAINS, ids=[t[0] for t in TIED_CHAINS])
def test_tied_partial_bonds_give_one_key_per_isomer_over_roots_drawings_and_atom_orders(name, smiles, other):
    torsions = _chain_torsions(smiles)
    drawings = _rooted(smiles) + _rooted(other)[::4]
    keys_of: dict = {}
    for pattern in TIED_ISOMERS:
        pattern = pattern[: len(torsions)]
        angles = [(t, 180.0 if c == "t" else 0.0) for t, c in zip(torsions, pattern, strict=True)]
        keys = {
            _key(drawing, geometries=[geometry(smiles, angles, order=n)], stored=smiles)
            for n, drawing in enumerate(drawings)
        }
        assert len(keys) == 1, (pattern, sorted(keys, key=str))
        (key,) = keys
        assert "?" not in key[0], (pattern, key)
        keys_of.setdefault(min(pattern, pattern[::-1]), key)
    assert len(set(keys_of.values())) == len(keys_of), keys_of


TETRAENES = ["C/C=C\\C=C/C=C/C=C/C", "C/C=C/C=C\\C=C/C=C/C", "C/C=C\\C=C\\C=C/C=C/C"]


def test_tied_display_bonds_of_a_closed_shell_tetraene_give_one_key_per_isomer_over_roots():
    keys_of = {}
    for isomer in TETRAENES:
        keys = {_key(text, 0, 1) for text in _rooted(isomer)}
        assert len(keys) == 1, (isomer, sorted(keys, key=str))
        keys_of[isomer] = keys.pop()
    assert len(set(keys_of.values())) == len(TETRAENES), keys_of


# ---------------------------------------------------------------------------
# Ring centres a resonance symmetry turns over
# ---------------------------------------------------------------------------


def _marked_drawings(marked_smiles, charge=0, multiplicity=2):
    """The marks of an embedded ``marked_smiles`` written on every resonance form, from several roots."""

    mol = Chem.AddHs(Chem.MolFromSmiles(marked_smiles))
    assert AllChem.EmbedMolecule(mol, randomSeed=7) == 0
    out = []
    forms, _capped = resonance_forms(Chem.MolFromSmiles(marked_smiles))
    for form in forms:
        form_h = Chem.AddHs(form)
        form_h.RemoveAllConformers()
        form_h.AddConformer(Chem.Conformer(mol.GetConformer()), assignId=True)
        Chem.AssignStereochemistryFrom3D(form_h)
        out.extend(_rooted(Chem.MolToSmiles(Chem.RemoveHs(form_h)))[:4])
    return out, GeometryPayload(xyz_text=xyz_of_mol(mol))


@pytest.mark.parametrize("smiles", ["O[C{a}H]1[CH]C=CC=C1", "C[C{a}H]1[CH]C=CC=C1"])
def test_a_centre_a_resonance_symmetry_turns_over_alone_is_no_element(smiles):
    stored = smiles.format(a="")
    for tag in ("@", "@@"):
        drawings, payload = _marked_drawings(smiles.format(a=tag))
        plain = _rooted(stored) + _rooted("O[CH]1C=C[CH]C=C1".replace("O", stored[0], 1))[:3]
        keys = {_key(d, stored=stored) for d in drawings}
        keys |= {_key(d, geometries=[payload], stored=stored) for d in drawings[:3]}
        keys |= {_key(d, geometries=[geometry(smiles.format(a=tag), [], order=n)], stored=stored) for n, d in enumerate(plain)}
        assert keys == {(None, None)}, (tag, keys)


RING = "C[C{a}H]1[CH]C=C[C{b}H]1C"
RING_ANALOGUE = "C[C{a}H]1CCC[C{b}H]1C"  # the same parity semantics on a skeleton with the same symmetry


def test_ring_centres_a_resonance_symmetry_exchanges_give_one_key_per_configuration():
    stored = RING.format(a="", b="")
    keys_of: dict = collections.defaultdict(set)
    for a in ("@", "@@"):
        for b in ("@", "@@"):
            marked = RING.format(a=a, b=b)
            truth = Chem.MolToSmiles(Chem.MolFromSmiles(RING_ANALOGUE.format(a=a, b=b)))
            drawings, payload = _marked_drawings(marked)
            keys = {_key(d, stored=stored) for d in drawings}
            keys |= {_key(d, geometries=[payload], stored=stored) for d in drawings}
            for n, plain in enumerate(_rooted(stored)[:6] + _rooted("CC1C=C[CH]C1C")[:3]):
                keys.add(_key(plain, geometries=[geometry(marked, [], order=n)], stored=stored))
            assert len(keys) == 1, (marked, sorted(keys, key=str))
            assert "?" not in keys_of.setdefault(truth, set()).union(keys).copy().pop()[0]
            keys_of[truth] |= keys
    assert len(keys_of) == 3
    assert all(len(k) == 1 for k in keys_of.values()), keys_of
    assert len({next(iter(k)) for k in keys_of.values()}) == 3, keys_of


@pytest.mark.parametrize(("a", "b"), [("@@", "@@"), ("@", "@"), ("@", "@@"), ("@@", "@")])
def test_the_stereo_smiles_of_a_ring_configuration_does_not_depend_on_the_drawing(a, b):
    stored = RING.format(a="", b="")
    display = canonical_species_identity(_payload(stored))[0]
    drawings, payload = _marked_drawings(RING.format(a=a, b=b))
    seen = set()
    for drawing in drawings:
        for geometries in ([], [payload]):
            resolved = resolve_entry_stereo(_payload(drawing), geometries, display_smiles=display)
            seen.add((resolved.descriptor, resolved.stereo_smiles))
    assert len(seen) == 1, sorted(seen, key=str)
    descriptor, smiles = seen.pop()
    assert "?" not in descriptor and smiles is not None
    again = resolve_entry_stereo(_payload(smiles), [], display_smiles=display)
    assert (again.descriptor, again.stereo_smiles) == (descriptor, smiles)


# ---------------------------------------------------------------------------
# The CIP labeller and the resonance enumerator see one atom order
# ---------------------------------------------------------------------------


def _form_drawings(smiles, per_form=4):
    forms, _capped = resonance_forms(Chem.MolFromSmiles(smiles))
    out = []
    for form in forms:
        plain = Chem.Mol(form)
        Chem.RemoveStereochemistry(plain)
        out.extend(_rooted(Chem.MolToSmiles(plain))[:per_form])
    return out


@pytest.mark.parametrize(("smiles", "expected"), [("C[CH-]c1ccccc1C", 2), ("C[CH-]c1ccncc1", 1)])
def test_a_ring_carbanion_reads_one_key_per_configuration_over_drawings_and_orders(smiles, expected):
    keys = set()
    for angle in (0.0, 180.0):
        per_angle = set()
        for n, drawing in enumerate(_form_drawings(smiles)):
            payload = geometry(smiles, [((0, 1, 2, 3), angle)], order=n)
            per_angle.add(_key(drawing, -1, 1, geometries=[payload], stored=smiles))
        assert len(per_angle) == 1, (angle, sorted(per_angle, key=str))
        keys |= per_angle
    assert len(keys) == expected, sorted(keys, key=str)


def _all_drawings(smiles):
    out = set()
    forms, _capped = resonance_forms(Chem.MolFromSmiles(smiles))
    for form in forms:
        out.update(_rooted(Chem.MolToSmiles(form)))
    return sorted(out)


@pytest.mark.parametrize(("smiles", "charge"), [("C[CH+]c1ccccn1", 1), ("C[CH+]c1ccco1", 1), ("C[CH]c1ccccn1", 0)])
def test_the_resonance_forms_and_the_display_do_not_depend_on_the_drawing_or_atom_order(smiles, charge):
    from app.chemistry.resonance import resonance_representative
    from app.chemistry.species import drawn_identity_mol_from_smiles

    form_sets, displays = set(), set()
    drawings = _all_drawings(smiles)
    assert len(drawings) >= 20
    for drawing in drawings:
        mol = drawn_identity_mol_from_smiles(drawing)
        forms, capped = resonance_forms(mol)
        assert not capped
        form_sets.add(frozenset(Chem.MolToSmiles(f) for f in forms))
        displays.add(Chem.MolToSmiles(resonance_representative(mol)))
        displays.add(canonical_species_identity(_payload(drawing, charge, 1 if charge else 2))[0])
    assert len(form_sets) == 1, form_sets
    assert len(displays) == 1, displays


# ---------------------------------------------------------------------------
# Bounded symmetry work
# ---------------------------------------------------------------------------

SLOW = [
    ("CF3 x6 pentadienyl", "FC(F)(F)[C](C(F)(F)F)C(C(F)(F)F)=C(C(F)(F)F)C(C(F)(F)F)=CC(F)(F)F"),
    ("tBu5 pentadienyl", "CC(C)(C)C(C(C)(C)C)=CC(C(C)(C)C)=C[C](C(C)(C)C)C(C)(C)C"),
    ("neopentyl x6 benzyl", "CC(C)(C)C[CH]c1c(CC(C)(C)C)c(CC(C)(C)C)c(CC(C)(C)C)c(CC(C)(C)C)c1CC(C)(C)C"),
    ("tBu4 allyl", "CC(C)(C)[C](C(C)(C)C)C=C(C(C)(C)C)C(C)(C)C"),
]


@pytest.mark.parametrize(("name", "smiles"), SLOW, ids=[s[0] for s in SLOW])
def test_a_highly_symmetric_union_frame_resolves_quickly_and_deterministically(name, smiles):
    import time

    descriptors = set()
    for text in _rooted(smiles)[:3]:
        start = time.perf_counter()
        descriptors.add(_key(text, stored=smiles))
        assert time.perf_counter() - start < 10.0, name  # ~0.1 s locally; catches a combinatorial blow-up, not runner load
    assert len(descriptors) == 1, descriptors


# ---------------------------------------------------------------------------
# A cap is reported, never silent
# ---------------------------------------------------------------------------


def test_an_anchor_match_past_its_cap_states_the_symmetric_elements_unknown_and_says_why(monkeypatch):
    from app.chemistry import stereo_union

    smiles, marked = "CC=C[CH]C=CC=CC", "C/C=C/[CH]/C=C/C=C/C"
    assert _key(marked, stored=smiles)[0] == "E,E,E,?,?,?"
    monkeypatch.setattr(stereo_union, "_MATCH_CAP", 1)
    resolved = resolve_entry_stereo(_payload(marked), [], display_smiles=smiles)
    assert set(resolved.descriptor.split(",")) == {"?"}
    assert stereo.R_SYMMETRY in resolved.unrepresented


def test_a_resonance_enumeration_past_its_cap_says_why(monkeypatch):
    from tckdb_schemas.chemistry import resonance

    from app.services.species_resolution import stereo_unresolved_warning

    smiles = "C[CH]c1ccccc1C"
    monkeypatch.setattr(resonance, "MAX_FORMS", 1)
    monkeypatch.setattr(resonance, "_STATE_CAP", 1)
    resolved = resolve_entry_stereo(_payload(smiles), [], display_smiles=smiles)
    assert resolved.descriptor is None
    assert resolved.unrepresented == (stereo.R_RESONANCE_CAPPED,)
    warning = stereo_unresolved_warning(resolved)
    assert warning is not None and warning.code == stereo.W_SPECIES_ENTRY_STEREO_NOT_REPRESENTED
    with_centre = resolve_entry_stereo(_payload("C[C@H](O)[CH]c1ccccc1C"), [], display_smiles="CC(O)[CH]c1ccccc1C")
    assert stereo.R_RESONANCE_CAPPED in with_centre.unrepresented


@pytest.mark.parametrize("token", ["Ra", "Sa"])
def test_a_label_on_the_deposit_of_the_other_form_names_the_axis(token):
    descriptor = _key(ALLENE_FORM, 0, 2, label=token, stored="CC=[C]C=CC")[0].split(",")
    assert descriptor.count(token) == 1
    assert len(descriptor) == 3



def test_an_isomeric_query_on_an_axis_of_another_form_has_a_wildcard_there():
    from app.services.species_resolution import query_stereo_patterns

    stored = "CC=[C]C=CC"
    kinds = [e.kind for e in entry_frame(Chem.MolFromSmiles(stored), Chem.MolFromSmiles(stored), 2).elements]
    assert kinds.count("axial") == 1
    axis = kinds.index("axial")
    for query in ("C[CH]C=[C@]=CC", "CC=[C]C=CC"):
        patterns = query_stereo_patterns(_payload(query), display_smiles=stored)
        assert patterns is not None and all(p[axis] == stereo.WILDCARD for p in patterns), (query, patterns)


def _bent_vinyl_form(angle, torsion, seed=3):
    """The allene form of ``CC=[C]C=CC`` with its middle carbon bent to ``angle`` degrees and the twist ``torsion`` about the bond to the radical end."""

    from rdkit.Chem import rdMolTransforms

    mol = _allene_form_mol(-90.0, seed=seed)
    conformer = mol.GetConformer()
    rdMolTransforms.SetAngleDeg(conformer, 4, 3, 2, angle)
    rdMolTransforms.SetDihedralDeg(conformer, 4, 3, 2, 1, torsion)
    return mol


@pytest.mark.parametrize("torsion", [35.0, -35.0, 160.0, -160.0])
def test_a_bent_sigma_radical_reads_no_axis_whatever_its_twist(torsion):
    from tests.services import _cumulene_fixtures as fx

    payload = GeometryPayload(xyz_text=fx.xyz(_bent_vinyl_form(135.0, torsion)))
    descriptor = _key("CC=[C]C=CC", 0, 2, geometries=[payload])[0].split(",")
    assert "Ra" not in descriptor and "Sa" not in descriptor, descriptor


def test_two_twisted_conformers_of_a_bent_sigma_radical_are_no_contradiction():
    from tests.services import _cumulene_fixtures as fx

    payloads = [GeometryPayload(xyz_text=fx.xyz(_bent_vinyl_form(135.0, t))) for t in (35.0, -35.0)]
    descriptor = _key("CC=[C]C=CC", 0, 2, geometries=payloads)[0].split(",")
    assert "Ra" not in descriptor and "Sa" not in descriptor, descriptor
