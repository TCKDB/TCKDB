"""Stereo elements that depend on a resonance or skeleton symmetry of the union frame.

Every case is built from a 3D geometry (or from marks) and read over atom orders and drawings.
"""

from __future__ import annotations

import itertools
import random

import pytest
from rdkit import Chem, rdBase

from app.api.error_contract import CodedValueError
from app.chemistry import resonance, stereo_union
from app.chemistry.species import canonical_species_identity, drawn_identity_mol_from_smiles
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import resolve_entry_stereo
from tests.services._union_stereo_geometries import geometry, smiles_orders

rdBase.DisableLog("rdApp.*")


def _payload(smiles, charge=0, multiplicity=2):
    return SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)


def _display(smiles, charge, multiplicity):
    return canonical_species_identity(_payload(smiles, charge, multiplicity))[0]


def _key(smiles, charge, multiplicity, *, geometries=(), stored):
    """The descriptor a deposit resolves to against the species' stored drawing, or the refusal code."""

    try:
        return resolve_entry_stereo(
            _payload(smiles, charge, multiplicity),
            list(geometries),
            display_smiles=_display(stored, charge, multiplicity),
        ).descriptor
    except CodedValueError as error:
        return f"refused:{error.code}"


def _keys(smiles, charge, multiplicity, torsions, *, orders=range(1, 11), drawings=None, seed=3):
    """Every descriptor the one geometry gives over xyz atom orders and deposited drawings."""

    out = set()
    for order in orders:
        xyz = geometry(smiles, torsions, order=order, seed=seed)
        for text in drawings or smiles_orders(smiles, 2):
            out.add(_key(text, charge, multiplicity, geometries=[xyz], stored=smiles))
    return out


def _one(keys):
    assert len(keys) == 1, sorted(keys)
    (only,) = keys
    assert "?" not in only and "-" not in only and not only.startswith("refused"), only
    return only


# ---------------------------------------------------------------------------
# A1: display double bonds one ring symmetry turns over together
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("smiles", "mult", "first", "second"),
    [
        ("C[CH]c1ccc(C=C)cc1", 2, (0, 1, 2, 3), (7, 6, 5, 4)),
        ("CC=C1C=CC(=CC)C=C1", 1, (0, 1, 2, 3), (7, 6, 5, 4)),
    ],
    ids=["radical", "closed shell"],
)
def test_quinoid_exo_bonds_syn_and_anti_are_two_keys_over_atom_orders(smiles, mult, first, second):
    """The ring flip turns both exocyclic bonds at once, so syn and anti are two configurations, each one key."""

    by_class = {"syn": set(), "anti": set()}
    for benzylic, vinyl in itertools.product((0.0, 180.0), repeat=2):
        label = "syn" if benzylic == vinyl else "anti"
        by_class[label] |= _keys(smiles, 0, mult, [(first, benzylic), (second, vinyl)])
    syn, anti = _one(by_class["syn"]), _one(by_class["anti"])
    assert syn != anti


# ---------------------------------------------------------------------------
# A2: a double bond that depends only on the partial bonds at one end
# ---------------------------------------------------------------------------

# smiles, charge, multiplicity, the atom index of X (the O or N double bonded to the central carbon in the drawing)
DEPENDENT = {
    "oxonium-methyl": ("CC=CC(=[O+]C)C=CC", 1, 1, 4),
    "oxonium-H": ("CC=CC(=[OH+])C=CC", 1, 1, 4),
    "hydrazonyl": ("CC=CC(C=CC)=N[N]C", 0, 2, 7),
}


def _dependent_torsions(smiles, x, syn_to_first, first_arm):
    """Torsions that put the arms s-trans (``first_arm``) and s-cis, and X's substituent syn to one arm."""

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    centre = next(n.GetIdx() for n in mol.GetAtomWithIdx(x).GetNeighbors() if n.GetAtomicNum() == 6)
    arms = [n.GetIdx() for n in mol.GetAtomWithIdx(centre).GetNeighbors() if n.GetIdx() != x]
    alkene = [next(m.GetIdx() for m in mol.GetAtomWithIdx(a).GetNeighbors() if m.GetIdx() != centre) for a in arms]
    outer = [n.GetIdx() for n in mol.GetAtomWithIdx(x).GetNeighbors() if n.GetIdx() != centre]
    heavy = [o for o in outer if mol.GetAtomWithIdx(o).GetAtomicNum() > 1]
    substituent = (heavy or outer)[0]
    trans, cis = (first_arm, 1 - first_arm)
    syn = arms[trans] if syn_to_first else arms[cis]
    return [
        ((alkene[trans], arms[trans], centre, x), 180.0),
        ((alkene[cis], arms[cis], centre, x), 0.0),
        ((syn, centre, x, substituent), 0.0),
    ]


@pytest.mark.parametrize("name", list(DEPENDENT))
def test_a_bond_tied_by_partial_bonds_splits_syn_to_s_trans_from_syn_to_s_cis(name):
    smiles, charge, mult, x = DEPENDENT[name]
    by_side = {}
    for side, syn_to_trans in (("s-trans arm", True), ("s-cis arm", False)):
        keys = set()
        for first_arm in (0, 1):  # the arms are one species: naming either one s-trans is the same configuration
            keys |= _keys(smiles, charge, mult, _dependent_torsions(smiles, x, syn_to_trans, first_arm))
        by_side[side] = keys
    trans, cis = _one(by_side["s-trans arm"]), _one(by_side["s-cis arm"])
    assert trans != cis


# ---------------------------------------------------------------------------
# A3: a ring centre on a resonance mirror carries no configuration
# ---------------------------------------------------------------------------

RING_CENTRE = {
    "side centres": (
        "F[C@H](Cl)C1([C@@H](F)Cl)[CH]C=CC=C1",
        "FC(Cl)C1(C(F)Cl)[CH]C=CC=C1",
        "F[C@H](Cl)C1([C@H](F)Cl)[CH]C=CC=C1",
    ),
    "propenyls": ("C/C=C/C1(/C=C\\C)[CH]C=CC=C1", "CC=CC1(C=CC)[CH]C=CC=C1", "C/C=C/C1(/C=C/C)[CH]C=CC=C1"),
}


def _ring_drawings(smiles):
    """Every resonance form of the species, each written from two roots."""

    forms, _capped = resonance.resonance_forms(drawn_identity_mol_from_smiles(smiles))
    texts = []
    for form in forms:
        plain = Chem.Mol(form)
        Chem.RemoveStereochemistry(plain)
        last = plain.GetNumAtoms() - 1
        texts.extend([Chem.MolToSmiles(plain), Chem.MolToSmiles(plain, rootedAtAtom=last, canonical=False)])
    return list(dict.fromkeys(texts))


@pytest.mark.parametrize("name", list(RING_CENTRE))
def test_a_ring_centre_on_a_resonance_mirror_is_no_element(name):
    embedded, display, other_embedded = RING_CENTRE[name]
    drawings = _ring_drawings(display)
    assert len(drawings) >= 4
    mol = drawn_identity_mol_from_smiles(display)
    frame = stereo_union.entry_frame(mol, mol, 2).frame
    assert len(frame.elements) == 2, [(e.kind, e.atoms) for e in frame.elements]
    assert not any(
        e.kind == "tetrahedral" and frame.constitution.GetAtomWithIdx(e.atoms[0]).IsInRing() for e in frame.elements
    )
    keys = set()
    for order in range(1, 11):
        xyz = geometry(embedded, [], order=order)
        for text in drawings:
            keys.add(_key(text, 0, 2, geometries=[xyz], stored=display))
    same = _one(keys)
    other = _one(
        {
            _key(display, 0, 2, geometries=[geometry(other_embedded, [], order=order)], stored=display)
            for order in range(1, 4)
        }
    )
    assert same != other


# ---------------------------------------------------------------------------
# A4: a skeleton only a charge or radical tells apart reads one key whatever the atom order
# ---------------------------------------------------------------------------

TIED = [
    ("C[C@H]([O-])[C@H](C)[O]", -1, 2),
    ("C[C@@H]([O-])[C@H](C)[O]", -1, 2),
    ("C[CH-][C@H](F)[C@H](F)[CH]C", -1, 2),
    ("C[CH-][C@@H](F)[C@H](F)[CH]C", -1, 2),
    ("C[C@H]([O-])C[C@@H](C)[NH3+]", 0, 1),
    ("[O-][C@H](F)C[C@@H](F)[O]", -1, 2),
    ("[O-][C@H](F)C[C@H](F)[O]", -1, 2),
    ("C/C=C/C([O-])C([O])/C=C\\C", -1, 2),
    ("[O-]C(/C=C/C)C([O])/C=C\\C", -1, 2),
    ("C[S@+]([O-])CC[S@@](C)=O", 0, 1),
    ("C[S@@+]([O-])CC[S@@](C)=O", 0, 1),
    ("C[C@H]([NH-])[C@H](C)[NH]", -1, 2),
    ("C[C@@H]([NH-])[C@H](C)[NH]", -1, 2),
]


def _random_orders(smiles, count, seed):
    mol = Chem.MolFromSmiles(smiles)
    rng = random.Random(seed)
    texts = [
        Chem.MolToSmiles(mol, rootedAtAtom=rng.randrange(mol.GetNumAtoms()), canonical=False, doRandom=True)
        for _ in range(count)
    ]
    assert len(set(texts)) > 1
    return texts


def _plain(smiles):
    mol = Chem.MolFromSmiles(smiles)
    Chem.RemoveStereochemistry(mol)
    return mol


@pytest.mark.parametrize(("smiles", "charge", "mult"), TIED, ids=[t[0] for t in TIED])
def test_a_charge_or_radical_tied_skeleton_reads_one_key_over_atom_orders(smiles, charge, mult):
    stored = Chem.MolToSmiles(Chem.MolFromSmiles(smiles))
    marked = _random_orders(smiles, 20, 1)
    # marks alone
    marks_only = {_key(text, charge, mult, stored=stored) for text in marked}
    assert len(marks_only) == 1, sorted(marks_only)
    (reference,) = marks_only
    assert not reference.startswith("refused")
    # marks and a geometry of the same configuration, atoms in another order each time
    both = {
        _key(text, charge, mult, geometries=[geometry(smiles, [], order=n)], stored=stored)
        for n, text in enumerate(marked, 1)
    }
    assert len(both) == 1 and not next(iter(both)).startswith("refused"), sorted(both)
    if "?" not in reference:
        assert both == {reference}, (sorted(both), reference)
    # a geometry alone: one key whatever the file order and drawing
    unmarked = [Chem.MolToSmiles(_plain(smiles), doRandom=True) for _ in range(20)]
    alone = {
        _key(text, charge, mult, geometries=[geometry(smiles, [], order=n)], stored=stored)
        for n, text in enumerate(unmarked, 1)
    }
    assert len(alone) == 1, sorted(alone)
    assert not next(iter(alone)).startswith("refused")


def test_match_anchor_prefers_the_match_that_keeps_charges_and_radicals():
    display = drawn_identity_mol_from_smiles("C[C@@H]([O-])[C@H](C)[O]")
    anchor = resonance.stereo_anchor(display, 2)
    seen = set()
    for text in _random_orders("CC(O)C(C)O", 40, 5):
        charged = Chem.RWMol(Chem.MolFromSmiles(text))
        oxygens = [a.GetIdx() for a in charged.GetAtoms() if a.GetAtomicNum() == 8]
        charged.GetAtomWithIdx(oxygens[0]).SetFormalCharge(-1)
        charged.GetAtomWithIdx(oxygens[0]).SetNumExplicitHs(0)
        charged.GetAtomWithIdx(oxygens[1]).SetNumRadicalElectrons(1)
        charged.GetAtomWithIdx(oxygens[1]).SetNumExplicitHs(0)
        charged.GetAtomWithIdx(oxygens[1]).SetNoImplicit(True)
        mol = charged.GetMol()
        Chem.SanitizeMol(mol)
        to_anchor, _capped = stereo_union._match_anchor(mol, anchor)
        assert to_anchor is not None
        minus = next(a.GetIdx() for a in mol.GetAtoms() if a.GetFormalCharge() == -1)
        target = anchor.GetAtomWithIdx(to_anchor[minus])
        seen.add((target.GetFormalCharge(), target.GetNumRadicalElectrons()))
    assert seen == {(-1, 0)}


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------


def test_a_dependent_bond_with_equal_partial_bonds_reads_not_stereogenic():
    """Both arms s-trans: the arms are one, so the bond about the oxonium carbon is not stereogenic."""

    smiles = "CC=CC(=[O+]C)C=CC"
    keys = _keys(smiles, 1, 1, [((1, 2, 3, 4), 180.0), ((7, 6, 3, 4), 180.0), ((2, 3, 4, 5), 0.0)])
    (only,) = keys
    assert only == "E,E,-,E,E", only


# ---------------------------------------------------------------------------
# A supplied label names the configuration the geometry reads
# ---------------------------------------------------------------------------


def _labelled(smiles, charge, mult, geometries, label, stored):
    return resolve_entry_stereo(
        SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=mult, stereo_label=label),
        geometries,
        display_smiles=_display(stored, charge, mult),
    ).descriptor


@pytest.mark.parametrize("benzylic", [0.0, 180.0])
@pytest.mark.parametrize("vinyl", [0.0, 180.0])
def test_a_label_matching_a_joint_bond_geometry_resolves_to_its_key(benzylic, vinyl):
    smiles = "CC=C1C=CC(=CC)C=C1"
    xyz = geometry(smiles, [((0, 1, 2, 3), benzylic), ((7, 6, 5, 4), vinyl)])
    key = _key(smiles, 0, 1, geometries=[xyz], stored=smiles)
    assert _one({key}) == key
    assert _labelled(smiles, 0, 1, [xyz], key, smiles) == key
    assert _labelled(smiles, 0, 1, [], key, smiles) == key


@pytest.mark.parametrize("name", ["oxonium-methyl", "oxonium-H"])
@pytest.mark.parametrize("syn_to_trans", [True, False])
def test_a_label_matching_a_dependent_bond_geometry_resolves_to_its_key(name, syn_to_trans):
    smiles, charge, mult, x = DEPENDENT[name]
    xyz = geometry(smiles, _dependent_torsions(smiles, x, syn_to_trans, 0))
    key = _key(smiles, charge, mult, geometries=[xyz], stored=smiles)
    label = ",".join(_one({key}).split(",")[:3])
    assert _labelled(smiles, charge, mult, [xyz], label, smiles) == key
    assert _labelled(smiles, charge, mult, [], label, smiles).startswith(label)


def test_a_label_naming_the_old_dash_for_a_joint_or_dependent_bond_is_refused():
    joint = "CC=C1C=CC(=CC)C=C1"
    with pytest.raises(CodedValueError) as joint_error:
        _labelled(joint, 0, 1, [], "-,-", joint)
    assert joint_error.value.code == "species_stereo_label_invalid"
    smiles, charge, mult, x = DEPENDENT["oxonium-methyl"]
    xyz = geometry(smiles, _dependent_torsions(smiles, x, True, 0))
    with pytest.raises(CodedValueError) as dependent_error:
        _labelled(smiles, charge, mult, [xyz], "E,E,-", smiles)
    assert dependent_error.value.code == "species_stereo_contradiction"
