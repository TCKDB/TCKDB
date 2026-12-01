"""Display form of a molecule: one deterministic resonance drawing, stored as ``species.smiles``.

Identity does not depend on it (:mod:`app.chemistry.identity_key`); it only picks which drawing is shown. Electrons
move, hydrogens never do. RDKit's own resonance tools ignore unpaired electrons, hence the small explicit enumerator.

A form is reached by moving a radical, anion or carbon cation along an alternating bond, or by a heteroatom (O, N, P, S) lone pair
donating to an adjacent carbon cation; a ring heteroatom donates only a lone pair in the pi system.
"""

from __future__ import annotations

import itertools

from rdkit import Chem

from app.chemistry import stereo

#: Most forms examined per molecule; a larger system is displayed as drawn.
MAX_FORMS = 512
#: Most Kekule structures of forms examined per molecule.
_STATE_CAP = 4 * MAX_FORMS

# Pauling electronegativity of the elements that carry a radical in practice.
_PAULING = {1: 2.20, 5: 2.04, 6: 2.55, 7: 3.04, 8: 3.44, 9: 3.98, 14: 1.90, 15: 2.19, 16: 2.58, 17: 3.16, 35: 2.96}

_Form = tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]  # bond orders, charges, radicals


_AROMATIC = "_resonance_aromatic"


def _kekulized(mol: Chem.Mol) -> Chem.Mol:
    work = Chem.Mol(mol)
    for atom in work.GetAtoms():
        atom.SetBoolProp(_AROMATIC, atom.GetIsAromatic())
    Chem.Kekulize(work, clearAromaticFlags=True)
    for atom in work.GetAtoms():
        atom.SetNumExplicitHs(atom.GetTotalNumHs())
        atom.SetNoImplicit(True)
    return work


def _carriers(atom: Chem.Atom, rads: int, charge: int) -> list[tuple[str, int]]:
    out = []
    if rads > 0:
        out.append(("rad", 0))
    if charge < 0:
        out.append(("chg", -1))
    if charge > 0 and atom.GetAtomicNum() == 6:
        out.append(("chg", 1))
    return out


def _is_sigma(base: Chem.Mol, orders: tuple[int, ...], atom_idx: int, path_idx: int, kind: str) -> bool:
    """Whether the atom's radical or charge is sigma: it holds a multiple bond besides the one to ``path_idx``.

    A radical on a carbon that holds exactly one other, non-ring C=C bond is a vinyl-type radical beside a pi system and
    is displayed as moving (``C=[C]C=C`` with ``[CH2]C=C=C``); any other pairing is not moved.
    """
    atom = base.GetAtomWithIdx(atom_idx)
    others = [b for b in atom.GetBonds() if orders[b.GetIdx()] >= 2 and b.GetOtherAtomIdx(atom_idx) != path_idx]
    if not others:
        return False
    if kind != "rad" or len(others) > 1 or orders[others[0].GetIdx()] != 2 or atom.IsInRing():
        return True
    partner = base.GetAtomWithIdx(others[0].GetOtherAtomIdx(atom_idx))
    return not (atom.GetAtomicNum() == 6 and partner.GetAtomicNum() == 6)


def _neighbours(form: _Form, base: Chem.Mol):
    orders, charges, rads = form
    for x in range(base.GetNumAtoms()):
        atom = base.GetAtomWithIdx(x)
        for kind, sign in _carriers(atom, rads[x], charges[x]):
            for bxy in atom.GetBonds():
                if orders[bxy.GetIdx()] > 2:
                    continue
                y = bxy.GetOtherAtomIdx(x)
                for byz in base.GetAtomWithIdx(y).GetBonds():
                    if byz.GetIdx() == bxy.GetIdx() or orders[byz.GetIdx()] < 2:
                        continue
                    z = byz.GetOtherAtomIdx(y)
                    if z == x:
                        continue
                    if _is_sigma(base, orders, x, y, kind) or _is_sigma(base, orders, z, y, kind):
                        continue
                    if kind == "rad" and rads[z] > 0:
                        continue
                    if kind == "chg" and charges[z] * sign > 0:
                        continue
                    new_orders = list(orders)
                    new_orders[bxy.GetIdx()] += 1
                    new_orders[byz.GetIdx()] -= 1
                    new_charges, new_rads = list(charges), list(rads)
                    if kind == "rad":
                        new_rads[x] -= 1
                        new_rads[z] += 1
                    else:
                        new_charges[x] -= sign
                        new_charges[z] += sign
                    yield tuple(new_orders), tuple(new_charges), tuple(new_rads)


# Donor heteroatoms and the valence they have when neutral.
_DONORS = {7: 3, 8: 2, 15: 3, 16: 2}


def _donations(form: _Form, base: Chem.Mol, aromatic: frozenset[int]):
    """A heteroatom lone pair donating to an adjacent carbon cation (``C=[OH+]`` with ``[C+]O``, ``C=[NH2+]`` with
    ``[CH+]N``; O, N, P and S), and the reverse; not from or to an atom aromatic in ``form``.

    A ring heteroatom donates only while it holds no other multiple bond, so its lone pair is in the pi system (the O
    of furan, the N of pyrrole); the ring-plane lone pair of a pyridine-type N (``C=C1C=CC=N[CH+]1``) never does.
    """
    orders, charges, rads = form
    for o in range(base.GetNumAtoms()):
        donor = base.GetAtomWithIdx(o)
        valence = _DONORS.get(donor.GetAtomicNum())
        if valence is None or rads[o] or o in aromatic:
            continue
        total = sum(orders[b.GetIdx()] for b in donor.GetBonds()) + donor.GetTotalNumHs()
        for bond in donor.GetBonds():
            c = bond.GetOtherAtomIdx(o)
            carbon = base.GetAtomWithIdx(c)
            if carbon.GetAtomicNum() != 6 or rads[c] or c in aromatic:
                continue
            if donor.IsInRing() and any(orders[b.GetIdx()] > 1 for b in donor.GetBonds() if b.GetIdx() != bond.GetIdx()):
                continue
            order = orders[bond.GetIdx()]
            if (
                charges[o] == 0
                and charges[c] == 1
                and order == 1
                and total == valence
            ):
                step = 1
            elif charges[o] == 1 and charges[c] == 0 and order == 2 and total == valence + 1:
                step = -1
            else:
                continue
            new_orders, new_charges = list(orders), list(charges)
            new_orders[bond.GetIdx()] += step
            new_charges[o] += step
            new_charges[c] -= step
            yield tuple(new_orders), tuple(new_charges), rads


def _build(base: Chem.Mol, form: _Form) -> Chem.Mol | None:
    orders, charges, rads = form
    mol = Chem.RWMol(base)
    for bond in mol.GetBonds():
        bond.SetBondType(Chem.BondType.values[orders[bond.GetIdx()]])
        if orders[bond.GetIdx()] != base.GetBondWithIdx(bond.GetIdx()).GetBondTypeAsDouble():
            bond.SetStereo(Chem.BondStereo.STEREONONE)
    for atom in mol.GetAtoms():
        atom.SetFormalCharge(charges[atom.GetIdx()])
        atom.SetNumRadicalElectrons(rads[atom.GetIdx()])
    out = mol.GetMol()
    try:
        out.UpdatePropertyCache(strict=True)
        Chem.SanitizeMol(out)
    except Exception:
        return None
    # A move that annihilates charges leaves a neutral sextet, which RDKit reads as a new radical.
    if sum(a.GetNumRadicalElectrons() for a in out.GetAtoms()) != sum(rads):
        return None
    return out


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


def _moves(form: _Form, base: Chem.Mol, aromatic: frozenset[int]):
    yield from _neighbours(form, base)
    yield from _donations(form, base, aromatic)


def _kekule_structures(form: _Form, built: Chem.Mol, base: Chem.Mol):
    """For each aromatic bond beside a radical or charge, a Kekule structure of ``form`` where that bond is double: a
    move into a ring needs it, and the drawing's own Kekule structure may have the double bond elsewhere."""
    orders, charges, rads = form
    beside = {n.GetIdx() for a in range(base.GetNumAtoms()) if rads[a] or charges[a] for n in base.GetAtomWithIdx(a).GetNeighbors()}
    for bond in built.GetBonds():
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if not bond.GetIsAromatic() or orders[bond.GetIdx()] == 2 or not ({a, b} & beside):
            continue
        work = Chem.RWMol(built)
        forced = work.GetBondWithIdx(bond.GetIdx())
        forced.SetBondType(Chem.BondType.DOUBLE)
        forced.SetIsAromatic(False)
        for end in (a, b):
            work.GetAtomWithIdx(end).SetIsAromatic(False)
        try:
            Chem.Kekulize(work, clearAromaticFlags=True)
        except Exception:
            continue
        new_orders = tuple(int(x.GetBondTypeAsDouble()) for x in work.GetBonds())
        kept = (o == n for o, n, x in zip(orders, new_orders, built.GetBonds(), strict=True) if not x.GetIsAromatic())
        if all(kept):
            yield new_orders, charges, rads


def _form_key(built: Chem.Mol) -> tuple:
    """Bond orders (aromatic as aromatic), charges and radicals: one key per drawing whatever its Kekule structure."""
    return (
        tuple(b.GetBondTypeAsDouble() for b in built.GetBonds()),
        tuple(a.GetFormalCharge() for a in built.GetAtoms()),
        tuple(a.GetNumRadicalElectrons() for a in built.GetAtoms()),
    )


def resonance_forms(mol: Chem.Mol) -> tuple[list[Chem.Mol], bool]:
    """Every resonance form of ``mol`` (atom order kept), and whether the enumeration stopped at :data:`MAX_FORMS`.

    A molecule with no radical and no charge, or one that cannot move, has the single form ``[mol]``. A capped
    enumeration returns ``[mol]`` and ``True``. The forms are found on ``mol`` in canonical atom order, from every Kekule
    structure of each form, so below the cap the set does not depend on atom order or on which form or Kekule structure
    is drawn. A drawing no move reaches, such as a ring N with two double bonds (``C=C1C=CC=[N+]=C1``), is its own set.
    """

    if not any(a.GetNumRadicalElectrons() or a.GetFormalCharge() for a in mol.GetAtoms()):
        return [mol], False
    order = stereo.canonical_atom_order(mol)
    forms, capped = _enumerate(stereo.renumbered(mol, order))
    if capped or forms is None:
        return [mol], capped
    back = [0] * len(order)
    for new, old in enumerate(order):
        back[old] = new
    return [Chem.RenumberAtoms(f, back) for f in forms], False


def _too_many(start: _Form, base: Chem.Mol) -> bool:
    """Whether the forms reached without building any (the drawn aromaticity, its Kekule structure) pass the cap."""
    aromatic = frozenset(a.GetIdx() for a in base.GetAtoms() if a.GetBoolProp(_AROMATIC))
    seen = {start}
    queue = [start]
    for form in queue:
        for nxt in _moves(form, base, aromatic):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
                if len(seen) > MAX_FORMS:
                    return True
    return False


def _enumerate(mol: Chem.Mol) -> tuple[list[Chem.Mol] | None, bool]:
    """The distinct forms of ``mol`` in the order they are reached; ``None`` when there is one."""
    base = _kekulized(mol)
    start: _Form = (
        tuple(int(b.GetBondTypeAsDouble()) for b in base.GetBonds()),
        tuple(a.GetFormalCharge() for a in base.GetAtoms()),
        tuple(a.GetNumRadicalElectrons() for a in base.GetAtoms()),
    )
    if _too_many(start, base):
        return None, True  # found before building a form: building them is the slow part
    seen = {start}
    queue = [start]
    built: list[Chem.Mol | None] = []
    same: dict[_Form, Chem.Mol] = {}  # another Kekule structure of a form already built
    for form in queue:
        made = same.pop(form) if form in same else _build(base, form)
        built.append(made)
        aromatic = frozenset() if made is None else frozenset(a.GetIdx() for a in made.GetAtoms() if a.GetIsAromatic())
        kekule = [] if made is None or not aromatic else list(_kekule_structures(form, made, base))
        for nxt in itertools.chain(kekule, _moves(form, base, aromatic)):
            if nxt in seen:
                continue
            seen.add(nxt)
            queue.append(nxt)
            if made is not None and nxt in kekule:
                same[nxt] = made
            if len(seen) > _STATE_CAP:
                return None, True
    out: list[Chem.Mol] = []
    keys: set[tuple] = set()
    for made in built:
        if made is None or _form_key(made) in keys:
            continue
        keys.add(_form_key(made))
        out.append(made)
    if len(out) > MAX_FORMS:
        return None, True
    return (out if len(out) > 1 else None), False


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
        work = _kekulized(mol)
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
            if visited > MAX_FORMS:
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
