"""Axial chirality of an alkylidene ring: ``CC=C1CCC(F)CC1`` has an axis through the far ring centre, the ring end
and the exo carbon, read as ``Ra``/``Sa`` like an allene's."""

from __future__ import annotations

import numpy as np
import pytest
from rdkit import Chem, rdBase
from rdkit.Chem import AllChem, rdCIPLabeler

from app.chemistry import stereo
from app.chemistry.species import identity_mol_from_smiles
from tests.services import _cumulene_fixtures as fx

rdBase.DisableLog("rdApp.*")

SMILES = "CC=C1CCC(F)CC1"
# atom indices of SMILES: CH3 0, exo CH 1, ring end 2, its ring neighbours 3 and 8, far centre 5 with ring neighbours 4
# and 7 (4 bonded to 3, 7 bonded to 8) and F 6
EXO, END, S1, ARM1, CENTRE, F, ARM2 = 1, 2, 3, 4, 5, 6, 7
CH3 = 0


def _frame(smiles: str = SMILES) -> stereo.StereoFrame:
    return stereo.frame_from_mol(identity_mol_from_smiles(smiles))


def _read(mol: Chem.Mol, smiles: str = SMILES) -> str:
    return stereo.resolve_stereo(_frame(smiles), geometries=[(fx.xyz(mol), None)]).descriptor


def _embedded(seed: int = 3, smiles: str = SMILES) -> Chem.Mol:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert AllChem.EmbedMolecule(mol, randomSeed=seed) == 0
    return mol


def _volume(p1, p2, p3, p4) -> float:
    return float(np.dot(p1 - p4, np.cross(p2 - p4, p3 - p4)))


def _ra_volume_is_positive() -> bool:
    """The sign of the volume (higher, lower, higher, lower) that is ``Ra``, calibrated on RDKit's R for CHFClBr."""

    probe = Chem.AddHs(Chem.MolFromSmiles("C(F)(Cl)Br"))
    AllChem.EmbedMolecule(probe, randomSeed=1)
    Chem.AssignStereochemistryFrom3D(probe)
    rdCIPLabeler.AssignCIPLabels(probe)
    pos = probe.GetConformer().GetPositions()
    index = {a.GetSymbol(): a.GetIdx() for a in probe.GetAtoms() if a.GetSymbol() != "H"}
    hydrogen = next(a.GetIdx() for a in probe.GetAtoms() if a.GetSymbol() == "H")
    r_sign = _volume(pos[index["Br"]], pos[index["Cl"]], pos[index["F"]], pos[hydrogen]) > 0
    return r_sign if probe.GetAtomWithIdx(0).GetProp("_CIPCode") == "R" else not r_sign


def _by_volume(mol: Chem.Mol) -> str:
    """``Ra``/``Sa`` from the elongated tetrahedron (F, H on the centre; the methyl, H on the exo carbon)."""

    p = mol.GetConformer().GetPositions()
    h_centre = next(n.GetIdx() for n in mol.GetAtomWithIdx(CENTRE).GetNeighbors() if n.GetAtomicNum() == 1)
    h_exo = next(n.GetIdx() for n in mol.GetAtomWithIdx(EXO).GetNeighbors() if n.GetAtomicNum() == 1)
    return "Ra" if (_volume(p[F], p[h_centre], p[CH3], p[h_exo]) > 0) == _ra_volume_is_positive() else "Sa"


def _configuration(mol: Chem.Mol) -> int:
    """+1 or -1: a ring-flip-proof invariant of the configuration (the centre's local chirality times the exo cis/trans).

    The exo atom is atom 1, the ring end atom 2 and the methyl (or oxime O) atom 0; the centre carries the only F.
    """

    p = mol.GetConformer().GetPositions()
    f = next(a.GetIdx() for a in mol.GetAtoms() if a.GetSymbol() == "F")
    centre = next(n.GetIdx() for n in mol.GetAtomWithIdx(f).GetNeighbors())
    s1 = min(n.GetIdx() for n in mol.GetAtomWithIdx(END).GetNeighbors() if n.IsInRing())
    distance = Chem.GetDistanceMatrix(mol)
    arm1, arm2 = sorted(
        (n.GetIdx() for n in mol.GetAtomWithIdx(centre).GetNeighbors() if n.IsInRing()), key=lambda i: distance[i][s1]
    )
    local = np.sign(_volume(p[arm1] - p[centre], p[arm2] - p[centre], p[f] - p[centre], np.zeros(3)))
    a, b, c, d = (p[i] for i in (CH3, EXO, END, s1))
    b1, b2, b3 = b - a, c - b, d - c
    angle = np.degrees(np.arctan2(np.dot(np.cross(np.cross(b1, b2), np.cross(b2, b3)), b2 / np.linalg.norm(b2)),
                                  np.dot(np.cross(b1, b2), np.cross(b2, b3))))
    return int(local) * (1 if abs(angle) > 90 else -1)


def test_the_frame_of_an_alkylidene_ring_has_one_axial_element_and_no_ring_centre_or_bond():
    frame = _frame()
    assert [e.kind for e in frame.elements] == ["axial"]
    assert not frame.elements[0].never_settled


def test_the_two_enantiomers_of_an_alkylidene_ring_read_ra_and_sa_over_atom_orders():
    base = _embedded()
    seen = {}
    for name, mol in (("a", base), ("b", fx.mirror(base))):
        tokens = {_read(fx.renumbered(fx.rotated(mol, seed), seed)) for seed in range(12)}
        assert len(tokens) == 1, (name, tokens)
        seen[name] = tokens.pop()
    assert {seen["a"], seen["b"]} == {"Ra", "Sa"}


def test_the_ring_axis_token_is_the_signed_volume_rule_of_its_tetrahedron():
    for seed in (3, 5, 11):
        mol = _embedded(seed)
        for variant in (mol, fx.mirror(mol)):
            assert _read(variant) == _by_volume(variant)


@pytest.mark.parametrize("smiles", [SMILES, "CC=C1CC(F)C1", "CC=C1C=CC(F)C=C1", "ON=C1CCC(F)CC1"])
def test_the_ring_axis_token_is_one_per_configuration_over_every_ring_conformer(smiles):
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    ids = list(AllChem.EmbedMultipleConfs(mol, 60, randomSeed=11))
    AllChem.MMFFOptimizeMoleculeConfs(mol, maxIters=500)
    by_configuration: dict[int, set[str]] = {1: set(), -1: set()}
    for conformer in ids:
        single = Chem.Mol(mol, confId=conformer)
        single.RemoveAllConformers()
        single.AddConformer(mol.GetConformer(conformer), assignId=True)
        by_configuration[_configuration(single)].add(_read(single, smiles))
    assert by_configuration[1] and by_configuration[-1], by_configuration
    assert by_configuration[1] | by_configuration[-1] == {"Ra", "Sa"}
    assert len(by_configuration[1]) == len(by_configuration[-1]) == 1, by_configuration


@pytest.mark.parametrize("smiles", ["CC=C1CCC(CC)CC1", "CC=C1CC(F)C1", "CC=C1CCC(C)(CC)CC1", "ON=C1CCC(F)CC1"])
def test_other_alkylidene_rings_with_a_far_centre_read_ra_and_sa(smiles):
    frame = _frame(smiles)
    assert [e.kind for e in frame.elements] == ["axial"]
    base = _embedded(5, smiles)
    assert {_read(base, smiles), _read(fx.mirror(base), smiles)} == {"Ra", "Sa"}


@pytest.mark.parametrize("smiles", ["CC=C1CCC(F)C1", "C=C1CCC(F)CC1", "CC=C1CCCCC1", "CC=C1CCCC(F)CCC1", "CC=C1CCCCC(F)CCCC1"])
def test_an_alkylidene_ring_without_an_axis_keeps_its_own_elements(smiles):
    assert "axial" not in [e.kind for e in _frame(smiles).elements]


@pytest.mark.parametrize("smiles", ["C/C=C1/CC[C@H](F)CC1", "C/C=C1/CC[C@@H](F)CC1"])
def test_a_ring_axis_stated_in_the_smiles_marks_is_unknown_not_resolved(smiles):
    resolved = stereo.resolve_stereo(_frame(smiles), geometries=[])
    assert resolved.descriptor == "?"


def test_a_ring_axis_label_may_be_ra_sa_or_unknown():
    for label in ("Ra", "Sa", "?"):
        assert stereo.resolve_stereo(_frame(), geometries=[], supplied_label=label).descriptor == label


def test_a_centre_with_two_carbon_substituents_ranks_them_by_cip():
    """``CC=C1CCC(C)(CC)CC1``: the ethyl outranks the methyl, so the axis follows (ethyl, methyl, exo methyl, H)."""

    smiles = "CC=C1CCC(C)(CC)CC1"
    methyl, ethyl = 6, 7
    for seed in (3, 5):
        mol = _embedded(seed, smiles)
        for variant in (mol, fx.mirror(mol)):
            p = variant.GetConformer().GetPositions()
            h_exo = next(n.GetIdx() for n in variant.GetAtomWithIdx(EXO).GetNeighbors() if n.GetAtomicNum() == 1)
            ra = (_volume(p[ethyl], p[methyl], p[CH3], p[h_exo]) > 0) == _ra_volume_is_positive()
            assert _read(variant, smiles) == ("Ra" if ra else "Sa")


@pytest.mark.parametrize("smiles", ["CC=C1C(C)CC(F)(Cl)CC1C", "CC=C1C(C(C)F)CC(F)(Cl)CC1C(C)F"])
def test_a_ring_that_carries_other_stereo_keeps_its_own_elements(smiles):
    assert "axial" not in [e.kind for e in _frame(smiles).elements]


def test_a_wrong_letter_at_a_ring_axis_is_refused_naming_a_ring_axis():
    from app.api.error_contract import CodedValueError

    with pytest.raises(CodedValueError) as excinfo:
        stereo.resolve_stereo(_frame(), geometries=[], supplied_label="R")
    assert "alkylidene-ring axis (Ra or Sa)" in str(excinfo.value)
    assert "allene" not in str(excinfo.value).split("cannot label")[1].split(".")[0]


def test_an_isomeric_query_on_a_ring_axis_has_a_wildcard_there():
    from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
    from app.services.species_resolution import query_stereo_patterns

    for query in ("C/C=C1/CC[C@H](F)CC1", SMILES):
        patterns = query_stereo_patterns(
            SpeciesEntryIdentityPayload(smiles=query, charge=0, multiplicity=1), display_smiles=SMILES
        )
        assert patterns == ((stereo.WILDCARD,),), (query, patterns)
