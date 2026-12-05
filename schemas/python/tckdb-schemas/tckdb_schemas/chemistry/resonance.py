"""Every resonance form of a molecule: an unpaired electron, an anion's charge or a carbon cation's moved along an
alternating bond, or a heteroatom lone pair donated to an adjacent carbon cation. Electrons move, hydrogens never do.
RDKit's own resonance tools ignore unpaired electrons, hence the small explicit enumerator.
"""

from __future__ import annotations

import itertools

from rdkit import Chem

from tckdb_schemas.chemistry.constitution import canonical_atom_order, renumbered

__all__ = ["MAX_FORMS", "kekulized", "resonance_forms"]

#: Most forms examined per molecule; a larger system is read as drawn.
MAX_FORMS = 512
#: Most Kekule structures of forms examined per molecule.
_STATE_CAP = 4 * MAX_FORMS

_Form = tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]  # bond orders, charges, radicals


_AROMATIC = "_resonance_aromatic"


def kekulized(mol: Chem.Mol) -> Chem.Mol:
    """``mol`` Kekulized, with explicit hydrogens and the drawn aromaticity of each atom kept as a property."""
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
    order = canonical_atom_order(mol)
    forms, capped = _enumerate(renumbered(mol, order))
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
    base = kekulized(mol)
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
