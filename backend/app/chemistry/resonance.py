"""Display form of a molecule: one deterministic resonance drawing, stored as ``species.smiles``.

Identity does not depend on it (:mod:`app.chemistry.identity_key`); it only picks which drawing is shown. Electrons
move, hydrogens never do. The forms are enumerated by :func:`tckdb_schemas.chemistry.resonance.resonance_forms`, which
the thermodynamic-target rule shares; this module ranks them.
"""

from __future__ import annotations

from rdkit import Chem
from tckdb_schemas.chemistry import resonance as _forms
from tckdb_schemas.chemistry.resonance import kekulized, resonance_forms

from app.chemistry import stereo

# Pauling electronegativity of the elements that carry a radical in practice.
_PAULING = {1: 2.20, 5: 2.04, 6: 2.55, 7: 3.04, 8: 3.44, 9: 3.98, 14: 1.90, 15: 2.19, 16: 2.58, 17: 3.16, 35: 2.96}


def _bare(mol: Chem.Mol) -> Chem.Mol:
    """``mol`` without isotope labels, so a label never changes which form wins."""
    bare = Chem.Mol(mol)
    for atom in bare.GetAtoms():
        atom.SetIsotope(0)
    bare = Chem.RemoveHs(bare)
    Chem.SanitizeMol(bare)
    return bare


def _conventional(bare: Chem.Mol) -> tuple[int, int]:
    """Tie-break towards the usual drawing: benzenoid six-rings intact, no charge on an atom that carries H."""
    rings = sum(
        1
        for ring in bare.GetRingInfo().AtomRings()
        if len(ring) == 6
        and all(bare.GetAtomWithIdx(i).GetIsAromatic() and not bare.GetAtomWithIdx(i).GetFormalCharge() for i in ring)
    )
    charged_with_h = sum(1 for a in bare.GetAtoms() if a.GetFormalCharge() and a.GetTotalNumHs())
    return (-rings, charged_with_h)


def is_sigma_radical_carbon(atom: Chem.Atom) -> bool:
    """A radical carbon holding a multiple bond of its own and a single bond to a neighbour that holds one (``[C]`` of
    ``C=[C]C=C``): its unpaired electron can sit in the molecular plane, unlike the end of ``[CH]=C=C``."""
    if atom.GetAtomicNum() != 6 or not atom.GetNumRadicalElectrons() or atom.GetIsAromatic():
        return False
    bonds = list(atom.GetBonds())
    if not any(b.GetBondTypeAsDouble() >= 2 for b in bonds):
        return False
    for bond in bonds:
        if bond.GetBondTypeAsDouble() != 1.0:
            continue
        neighbour = bond.GetOtherAtom(atom)
        if any(b.GetBondTypeAsDouble() >= 2 for b in neighbour.GetBonds()):
            return True
    return False


_OCTET_ELEMENTS = frozenset({5, 6, 7, 8, 9, 14, 15, 16, 17, 35})


def _electron_deficient(bare: Chem.Mol) -> int:
    """Cationic octet-rule heavy atoms with fewer than eight electrons around them (``C`` of ``C[C+](C)O``)."""
    count = 0
    for atom in bare.GetAtoms():
        if atom.GetFormalCharge() <= 0 or atom.GetAtomicNum() not in _OCTET_ELEMENTS:
            continue
        orders = sum(b.GetBondTypeAsDouble() for b in atom.GetBonds()) + atom.GetTotalNumHs()
        valence = Chem.GetPeriodicTable().GetNOuterElecs(atom.GetAtomicNum()) - atom.GetFormalCharge()
        lone_pairs = (valence - orders - atom.GetNumRadicalElectrons()) / 2
        if 2 * orders + 2 * lone_pairs + atom.GetNumRadicalElectrons() < 8:
            count += 1
    return count


def _rank(mol: Chem.Mol, *, prefix_only: bool = False) -> tuple:
    """Smaller wins: electron-deficient cations, charged atoms, charge on the right elements, aromatic atoms, stereo
    elements, radical sites, sigma-shaped radical carbons."""
    bare = _bare(mol)
    deficient = _electron_deficient(bare)
    charged = sum(1 for a in bare.GetAtoms() if a.GetFormalCharge())
    charge_chi = round(sum(_PAULING.get(a.GetAtomicNum(), 3.0) * a.GetFormalCharge() for a in bare.GetAtoms()), 6)
    aromatic = sum(1 for a in bare.GetAtoms() if a.GetIsAromatic())
    prefix = (deficient, charged, charge_chi, -aromatic)
    if prefix_only:
        return prefix
    elements = sum(2 if e.ring_arms else 1 for e in stereo.frame_from_mol(bare).elements)  # an alkylidene-ring axis is a bond and a centre
    radical_chi = sum(_PAULING.get(a.GetAtomicNum(), 3.0) * a.GetNumRadicalElectrons() for a in bare.GetAtoms())
    return (
        *prefix,
        -elements,
        round(radical_chi, 6),
        sum(1 for a in bare.GetAtoms() if is_sigma_radical_carbon(a)),
        *_conventional(bare),
        Chem.MolToSmiles(bare),
        Chem.MolToSmiles(mol),
    )



def _best(forms: list[Chem.Mol]) -> tuple[Chem.Mol, tuple]:
    prefixes = [_rank(b, prefix_only=True) for b in forms]
    leading = min(prefixes)
    best = None
    best_rank = None
    for built, prefix in zip(forms, prefixes, strict=True):
        if prefix != leading:
            continue
        rank = _rank(built)
        if best_rank is None or rank < best_rank:
            best, best_rank = built, rank
    assert best is not None and best_rank is not None
    return best, best_rank


def _carry(form: Chem.Mol, mol: Chem.Mol) -> Chem.Mol:
    """``form`` with the chirality tags, properties and surviving double-bond marks of ``mol``."""
    out = Chem.RWMol(form)
    for atom in out.GetAtoms():
        atom.SetNumExplicitHs(atom.GetTotalNumHs())
        atom.SetNoImplicit(True)
        atom.SetChiralTag(mol.GetAtomWithIdx(atom.GetIdx()).GetChiralTag())
    for bond in out.GetBonds():
        orig = mol.GetBondWithIdx(bond.GetIdx())
        if orig.GetBondTypeAsDouble() == bond.GetBondTypeAsDouble() and orig.GetStereo() != Chem.BondStereo.STEREONONE:
            if orig.GetStereoAtoms():
                bond.SetStereoAtoms(*orig.GetStereoAtoms())
            bond.SetStereo(orig.GetStereo())
    result = out.GetMol()
    for key in mol.GetPropNames():
        result.SetProp(key, mol.GetProp(key))
    Chem.SanitizeMol(result)
    Chem.AssignStereochemistry(result, cleanIt=True, force=True)
    return result


def resonance_representative(mol: Chem.Mol) -> Chem.Mol:
    """The same molecule drawn as its display form; ``mol`` itself when it already is that form.

    The winner has the fewest electron-deficient cationic heavy atoms (an oxocarbenium beats a carbocation), then the
    fewest charged atoms, negative charge on the most electronegative atoms (positive on the
    least), then the most aromatic atoms, the most stereo elements, the radical on the least electronegative atoms,
    then the fewest sigma-shaped radical carbons (``[CH2]C=C=C`` over ``C=[C]C=C``), then the most benzenoid six-rings intact and no charge on an atom carrying H, then the smallest canonical
    SMILES. Everything but the last tie-break is read on the isotope-free molecule, so a label never moves the
    choice. A radical sitting beside another multiple bond is displayed as moving only as a vinyl-type radical next to a
    conjugated or cumulated C=C; a charge never does. Atom order, isotopes and chirality tags are kept; double-bond marks
    survive where the bond stays double. A system too large to enumerate is returned as drawn.
    """

    forms, capped = resonance_forms(mol)
    if capped or (len(forms) == 1 and forms[0] is mol):
        return mol
    best, best_rank = _best(forms)
    if best is None or best_rank == _rank(mol):
        return mol
    return _carry(best, mol)


_MARKED = (Chem.BondStereo.STEREOE, Chem.BondStereo.STEREOZ, Chem.BondStereo.STEREOCIS, Chem.BondStereo.STEREOTRANS)


def _pair_radicals(mol: Chem.Mol) -> list[Chem.Mol]:
    """Every molecule one radical pair of ``mol`` closes into a bond (the pair's bond order goes up by one)."""

    out = []
    for bond in mol.GetBonds():
        a, b = bond.GetBeginAtom(), bond.GetEndAtom()
        if a.GetNumRadicalElectrons() < 1 or b.GetNumRadicalElectrons() < 1 or bond.GetBondTypeAsDouble() >= 3:
            continue
        work = kekulized(mol)
        work_bond = work.GetBondWithIdx(bond.GetIdx())
        rw = Chem.RWMol(work)
        rw.GetBondWithIdx(bond.GetIdx()).SetBondType(Chem.BondType.values[int(work_bond.GetBondTypeAsDouble()) + 1])
        for index in (a.GetIdx(), b.GetIdx()):
            rw.GetAtomWithIdx(index).SetNumRadicalElectrons(rw.GetAtomWithIdx(index).GetNumRadicalElectrons() - 1)
        paired = rw.GetMol()
        try:
            Chem.SanitizeMol(paired)
        except Exception:
            continue
        out.append(paired)
    return out


def closed_shell_form(mol: Chem.Mol) -> Chem.Mol | None:
    """The display form of ``mol`` with every radical pair closed into a bond, or ``None``.

    Radicals move along the resonance forms and two bonded ones pair, until none is left. ``None`` when some radical
    cannot pair or the enumeration is capped.
    """

    frontier = [mol]
    seen: set[str] = set()
    closed: list[Chem.Mol] = []
    visited = 0
    while frontier:
        current = frontier.pop()
        forms, capped = resonance_forms(current)
        if capped:
            return None
        for form in forms:
            text = Chem.MolToSmiles(form)
            if text in seen:
                continue
            seen.add(text)
            visited += 1
            if visited > _forms.MAX_FORMS:
                return None
            if not any(a.GetNumRadicalElectrons() for a in form.GetAtoms()):
                closed.append(form)
                continue
            frontier.extend(_pair_radicals(form))
    if not closed:
        return None
    best, _ = _best(closed)
    return best


def stereo_anchor(display: Chem.Mol, multiplicity: int) -> Chem.Mol:
    """The drawing a species' stereo elements are named on.

    ``display`` itself, except for a singlet whose radicals can pair: its closed-shell form, so a diradical and a
    closed-shell drawing of one species name the same bonds.
    """

    if multiplicity != 1 or not any(a.GetNumRadicalElectrons() for a in display.GetAtoms()):
        return display
    closed = closed_shell_form(display)
    return display if closed is None else closed


def has_sigma_radical_carbon(mol: Chem.Mol) -> bool:
    """Whether a carbon of ``mol`` is a sigma-shaped radical (``C=[C]C=C``)."""
    return any(is_sigma_radical_carbon(a) for a in mol.GetAtoms())
