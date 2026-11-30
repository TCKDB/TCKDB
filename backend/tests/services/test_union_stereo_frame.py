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
    kept = {frozenset(entry.frame.marked_index[i] for i in e.atoms) for e in entry.frame.elements if len(e.atoms) == 2}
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
    ],
)
def test_species_stereo_kind_counts_the_elements_of_the_resonance_set(smiles, multiplicity, expected):
    from app.chemistry.species import classify_stereo_kind, identity_mol_from_smiles, union_extra_bonds

    ident = stereo.constitution_mol(identity_mol_from_smiles(smiles))
    kind, _label = classify_stereo_kind(ident, union_extra_bonds(smiles, multiplicity))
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
    stored = Chem.MolFromSmiles(FIXED.format(tag=""))
    frame = entry_frame(stored, stored, 2).frame
    symmetries = stereo.element_symmetries(frame)
    identity = tuple(range(len(frame.elements)))
    assert (identity, None) in symmetries
    assert len(set(symmetries)) == len(symmetries)
    assert any(perm == identity and flips for perm, flips in symmetries)
