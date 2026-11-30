"""The stereo frame of a species entry: the display drawing's elements plus the partial double bonds.

An entry's stereo elements are named on one drawing of its species, the display (``species.smiles``, or its closed-shell
form for a singlet whose radicals pair). Besides that drawing's own elements, every bond that is a stereogenic double
bond in some form of the display's connected resonance set but is single in the display is an element too
(:data:`app.chemistry.stereo.PARTIAL_BOND`), ordered after the display's by the canonical rank of the bond-free
skeleton. Its letter is the CIP letter read on the best-ranked form where the bond is double. The descriptor is
the smallest token string over the skeleton automorphisms that map the resonance set onto itself, so it does not depend
on atom order.

A deposit's drawing is laid onto the display by a skeleton match, so its marks, label and geometry are read in the
deposit's own atom order. A species whose resonance set adds no element keeps the display frame unchanged.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from rdkit import Chem
from rdkit.Chem import rdCIPLabeler

from app.api.error_contract import CodedValueError
from app.chemistry import resonance, stereo

#: Raised when a letter from a drawing that is not a resonance form of the display sits on a bond that is no element.
W_SPECIES_STEREO_ON_NON_ELEMENT_BOND = "species_stereo_on_non_element_bond"

_MATCH_CAP = 5000


def _heavy_skeleton(mol: Chem.Mol) -> tuple[Chem.Mol, list[int]]:
    """Heavy atoms (element and hydrogen count) and the bonds between them as single bonds.

    ``heavy[i]`` is the index in ``mol`` of atom ``i``.
    """

    heavy = [a.GetIdx() for a in mol.GetAtoms() if a.GetAtomicNum() != 1]
    position = {atom: i for i, atom in enumerate(heavy)}
    skeleton = Chem.RWMol()
    for atom in heavy:
        source = mol.GetAtomWithIdx(atom)
        colour = Chem.Atom(source.GetAtomicNum())
        colour.SetIsotope(source.GetTotalNumHs(includeNeighbors=True) + 1)  # hydrogens never move between forms
        skeleton.AddAtom(colour)
    for bond in mol.GetBonds():
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if a in position and b in position:
            skeleton.AddBond(position[a], position[b], Chem.BondType.SINGLE)
    return skeleton.GetMol(), heavy


def _isotopic_ranks(mol: Chem.Mol, heavy: list[int]) -> list[int] | None:
    """Canonical rank of each heavy atom on the isotope-aware skeleton, or ``None`` when nothing is labelled.

    The skeleton colours an atom by element, isotope and the isotopes of its hydrogens, and joins atoms by single bonds,
    so the ranks do not depend on atom order or on the resonance form drawn.
    """

    position = {atom: i for i, atom in enumerate(heavy)}
    labelled = False
    skeleton = Chem.RWMol()
    for atom in heavy:
        source = mol.GetAtomWithIdx(atom)
        extra = sum(max(0, n.GetIsotope() - 1) for n in source.GetNeighbors() if n.GetAtomicNum() == 1)
        labelled = labelled or bool(source.GetIsotope() or extra)
        colour = Chem.Atom(source.GetAtomicNum())
        colour.SetNoImplicit(True)
        colour.SetIsotope(
            (source.GetIsotope() * 8 + source.GetTotalNumHs(includeNeighbors=True) + 1) * 64 + extra
        )
        skeleton.AddAtom(colour)
    if not labelled:
        return None
    for bond in mol.GetBonds():
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if a in position and b in position:
            skeleton.AddBond(position[a], position[b], Chem.BondType.SINGLE)
    return list(Chem.CanonicalRankAtoms(skeleton.GetMol(), breakTies=False))


def _order(bond: Chem.Bond) -> int:
    return int(bond.GetBondTypeAsDouble())


def _match_anchor(drawn: Chem.Mol, anchor: Chem.Mol) -> dict[int, int] | None:
    """Deposit heavy atom to anchor atom, by the skeleton match that keeps the most of the deposit's double bonds.

    The marked double bonds count first, then every double bond; the smallest match breaks a tie. A deposit with
    isotopic labels first puts the display atoms onto the atoms with the smallest isotope-aware canonical ranks, so
    the same molecule drawn as another resonance form names the same atoms.
    """

    drawn_sk, drawn_heavy = _heavy_skeleton(drawn)
    anchor_sk, anchor_heavy = _heavy_skeleton(anchor)
    if drawn_sk.GetNumAtoms() != anchor_sk.GetNumAtoms() or drawn_sk.GetNumBonds() != anchor_sk.GetNumBonds():
        return None
    if not drawn_sk.GetNumAtoms():
        return None
    matches = drawn_sk.GetSubstructMatches(anchor_sk, uniquify=False, maxMatches=_MATCH_CAP)
    if not matches:
        return None
    marked, double = set(), set()
    for bond in drawn.GetBonds():
        if _order(bond) >= 2:
            pair = frozenset((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
            double.add(pair)
            if bond.GetStereo() in resonance._MARKED:
                marked.add(pair)
    anchor_double = {
        frozenset((b.GetBeginAtomIdx(), b.GetEndAtomIdx()))
        for b in anchor.GetBonds()
        if _order(b) >= 2 and b.GetBeginAtom().GetAtomicNum() != 1 and b.GetEndAtom().GetAtomicNum() != 1
    }
    ranks = _isotopic_ranks(drawn, drawn_heavy)
    best, best_score = None, None
    for match in matches:
        # match[i] is the deposit heavy index (in the skeleton) of anchor skeleton atom i.
        to_anchor = {drawn_heavy[m]: anchor_heavy[i] for i, m in enumerate(match)}
        image = {frozenset(to_anchor[a] for a in pair) for pair in double}
        score = (
            () if ranks is None else tuple(ranks[m] for m in match),
            -len({frozenset(to_anchor[a] for a in pair) for pair in marked} & anchor_double),
            -len(image & anchor_double),
        )
        if best_score is None or score < best_score:
            best, best_score = to_anchor, score
    return best


def _apply_anchor(drawn: Chem.Mol, anchor: Chem.Mol, to_anchor: dict[int, int]) -> Chem.Mol | None:
    """``drawn`` (atom order, chirality tags, props kept) redrawn with the anchor's bond orders, charges and radicals.

    A double-bond mark survives where the bond is double in both.
    """

    work = Chem.RWMol(drawn)
    hydrogens: dict[int, int] = {}
    for bond in drawn.GetBonds():
        for end, other in ((bond.GetBeginAtom(), bond.GetEndAtom()), (bond.GetEndAtom(), bond.GetBeginAtom())):
            if other.GetAtomicNum() == 1 and end.GetAtomicNum() != 1:
                hydrogens[end.GetIdx()] = hydrogens.get(end.GetIdx(), 0) + 1
    for atom in work.GetAtoms():
        if atom.GetIdx() not in to_anchor:
            continue
        source = anchor.GetAtomWithIdx(to_anchor[atom.GetIdx()])
        atom.SetFormalCharge(source.GetFormalCharge())
        atom.SetNumRadicalElectrons(source.GetNumRadicalElectrons())
        atom.SetIsAromatic(source.GetIsAromatic())
        atom.SetNumExplicitHs(max(0, source.GetTotalNumHs() - hydrogens.get(atom.GetIdx(), 0)))
        atom.SetNoImplicit(True)
    for bond in work.GetBonds():
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if a not in to_anchor or b not in to_anchor:
            continue
        source = anchor.GetBondBetweenAtoms(to_anchor[a], to_anchor[b])
        kept = bond.GetStereo() if source.GetBondType() == bond.GetBondType() else Chem.BondStereo.STEREONONE
        stereo_atoms = tuple(bond.GetStereoAtoms())
        bond.SetBondType(source.GetBondType())
        bond.SetIsAromatic(source.GetIsAromatic())
        if kept == Chem.BondStereo.STEREONONE:
            bond.SetStereo(Chem.BondStereo.STEREONONE)
        elif stereo_atoms:
            bond.SetStereoAtoms(*stereo_atoms)
            bond.SetStereo(kept)
    mol = work.GetMol()
    try:
        Chem.SanitizeMol(mol)
    except Exception:
        return None
    return mol


def _signature(constitution: Chem.Mol) -> tuple:
    """Double, higher and aromatic bonds (as pairs with their order), charges and radicals of a stereo-free molecule.

    Aromatic bonds stay aromatic, so the two Kekule structures of a ring are one signature.
    """

    bonds = frozenset(
        (
            min(b.GetBeginAtomIdx(), b.GetEndAtomIdx()),
            max(b.GetBeginAtomIdx(), b.GetEndAtomIdx()),
            b.GetBondTypeAsDouble(),
        )
        for b in constitution.GetBonds()
        if b.GetBondTypeAsDouble() > 1
    )
    charges = frozenset((a.GetIdx(), a.GetFormalCharge()) for a in constitution.GetAtoms() if a.GetFormalCharge())
    radicals = frozenset((a.GetIdx(), a.GetNumRadicalElectrons()) for a in constitution.GetAtoms() if a.GetNumRadicalElectrons())
    return bonds, charges, radicals


def _permuted(signature: tuple, sigma) -> tuple:
    bonds, charges, radicals = signature
    return (
        frozenset((min(sigma[a], sigma[b]), max(sigma[a], sigma[b]), o) for a, b, o in bonds),
        frozenset((sigma[a], c) for a, c in charges),
        frozenset((sigma[a], r) for a, r in radicals),
    )


def _skeleton_of(constitution: Chem.Mol) -> Chem.Mol:
    """Atoms (element, isotope, hydrogens) and connectivity only: the graph every resonance form shares."""

    skeleton = Chem.RWMol(constitution)
    for atom in skeleton.GetAtoms():
        atom.SetNumExplicitHs(atom.GetTotalNumHs())
        atom.SetNoImplicit(True)
        atom.SetFormalCharge(0)
        atom.SetNumRadicalElectrons(0)
        atom.SetIsAromatic(False)
        atom.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
    for bond in skeleton.GetBonds():
        bond.SetBondType(Chem.BondType.SINGLE)
        bond.SetIsAromatic(False)
        bond.SetStereo(Chem.BondStereo.STEREONONE)
    return skeleton.GetMol()


def _letter(constitution: Chem.Mol, coordinates, atoms: tuple[int, ...]) -> str:
    """The CIP letter of the bond ``atoms`` of ``constitution`` with the given hydrogen-explicit coordinates."""

    with_h = Chem.AddHs(constitution)
    if with_h.GetNumAtoms() != len(coordinates):
        return stereo.UNKNOWN
    conformer = Chem.Conformer(with_h.GetNumAtoms())
    for i, point in enumerate(coordinates):
        conformer.SetAtomPosition(i, point)
    with_h.RemoveAllConformers()
    with_h.AddConformer(conformer, assignId=True)
    try:
        Chem.AssignStereochemistryFrom3D(with_h)
        rdCIPLabeler.AssignCIPLabels(with_h)
    except (ValueError, RuntimeError):
        return stereo.UNKNOWN
    return stereo._bond_token(with_h.GetBondBetweenAtoms(*atoms))


def _with_marks(form: Chem.Mol, marks: Chem.Mol) -> Chem.Mol:
    """``form`` carrying the double-bond marks and chirality tags of ``marks`` (same atoms and bonds) where the bond is double in both."""

    out = Chem.RWMol(form)
    for atom in out.GetAtoms():
        atom.SetChiralTag(marks.GetAtomWithIdx(atom.GetIdx()).GetChiralTag())
    for bond in out.GetBonds():
        source = marks.GetBondWithIdx(bond.GetIdx())
        if (
            source.GetBondTypeAsDouble() == bond.GetBondTypeAsDouble()
            and source.GetStereo() != Chem.BondStereo.STEREONONE
            and source.GetStereoAtoms()
        ):
            bond.SetStereoAtoms(*source.GetStereoAtoms())
            bond.SetStereo(source.GetStereo())
    return out.GetMol()


@dataclass
class UnionReader:
    """What the partial-bond elements of one frame are read from; stored in ``frame.cache["union"]``.

    :param marks: The deposit drawing whose double-bond marks and chirality tags are read.
    :param references: Per partial bond, the stereo-free form it is read on (the deposit's atom order).
    :param constitutions: Per partial bond, that form's constitution (the frame's atom order).
    """

    marks: Chem.Mol
    references: dict[tuple[int, ...], Chem.Mol]
    constitutions: dict[tuple[int, ...], Chem.Mol]

    def mark_token(self, frame: stereo.StereoFrame, element: stereo.StereoElement) -> str:
        carried = _with_marks(self.references[element.atoms], self.marks)
        try:
            rdCIPLabeler.AssignCIPLabels(carried)
        except (ValueError, RuntimeError):
            return stereo.UNKNOWN
        begin, end = (frame.marked_index[i] for i in element.atoms)
        return stereo._bond_token(carried.GetBondBetweenAtoms(begin, end))

    def read_geometry(self, frame: stereo.StereoFrame, mol: Chem.Mol, mapping, tokens: list[str]) -> None:
        """Replace the double-bond and partial-bond tokens by the letters read on their forms from the coordinates."""

        conformer = mol.GetConformer()
        coordinates = [conformer.GetAtomPosition(mapping[i]) for i in range(frame.constitution_h.GetNumAtoms())]
        for i, element in enumerate(frame.elements):
            if element.kind == stereo.PARTIAL_BOND:
                tokens[i] = _letter(self.constitutions[element.atoms], coordinates, element.atoms)
            elif element.kind == "double_bond":
                tokens[i] = _letter(frame.constitution, coordinates, element.atoms)


@dataclass
class EntryFrame:
    """The frame a deposit is read on, and what it takes to read it again with other marks."""

    frame: stereo.StereoFrame
    #: The deposit's drawing (atom order kept), the molecule whose marks are read.
    drawn: Chem.Mol
    #: The display's graph laid onto the deposit's atoms; ``None`` when the deposit could not be laid onto it.
    anchor: Chem.Mol | None
    anchor_mol: Chem.Mol | None = None
    to_anchor: dict[int, int] | None = None
    connected: bool = True
    union_pairs: tuple[tuple[int, ...], ...] = ()

    @property
    def elements(self) -> tuple[stereo.StereoElement, ...]:
        return self.frame.elements

    def with_marks(self, marks: Chem.Mol) -> stereo.StereoFrame:
        """The same frame reading the marks of ``marks`` (a drawing with the deposit's graph)."""

        if self.anchor_mol is None or self.to_anchor is None:
            return dataclasses.replace(self.frame, marked=marks, cache=dict(self.frame.cache))
        marked = _apply_anchor(marks, self.anchor_mol, self.to_anchor)
        if marked is None:
            marked = marks
        cache = dict(self.frame.cache)
        union = cache.get("union")
        if union is not None:
            cache["union"] = dataclasses.replace(union, marks=marks)
        return dataclasses.replace(self.frame, marked=marked, cache=cache)


def entry_frame(drawn: Chem.Mol, display: Chem.Mol, multiplicity: int) -> EntryFrame:
    """The frame of a deposit ``drawn`` of the species stored as ``display``.

    :param drawn: The deposit's molecule, isotopes and marks kept.
    :param display: The species' stored drawing.
    """

    anchor_mol = resonance.stereo_anchor(display, multiplicity)
    to_anchor = _match_anchor(drawn, anchor_mol)
    anchor_marked = None if to_anchor is None else _apply_anchor(drawn, anchor_mol, to_anchor)
    if anchor_marked is None:
        # The deposit does not lay onto the stored drawing: read it on its own representative.
        own = resonance.resonance_representative(drawn)
        return EntryFrame(stereo.frame_from_mol(own), drawn, None)
    base = stereo.frame_from_mol(anchor_marked)
    entry = EntryFrame(base, drawn, anchor_marked, anchor_mol, to_anchor)
    forms, capped = resonance.resonance_forms(anchor_marked)
    plain_forms = []
    for form in forms:
        plain = Chem.Mol(form)
        Chem.RemoveStereochemistry(plain)
        plain_forms.append(plain)
    start = _signature(base.constitution)
    constitution_forms = [stereo.constitution_mol(f) for f in plain_forms]
    signatures = {_signature(c) for c in constitution_forms}
    own = stereo.constitution_mol(drawn)
    entry.connected = _signature(own) in signatures or _signature(own) == start
    if capped or len(forms) <= 1:
        return entry
    form_pairs = []
    for plain in plain_forms:
        found = stereo.frame_from_mol(plain)
        form_pairs.append({tuple(sorted(e.atoms)) for e in found.elements if e.kind == "double_bond"})
    taken = {tuple(sorted(e.atoms)) for e in base.elements if len(e.atoms) == 2}
    for e in base.elements:
        taken.update(tuple(sorted(pair)) for pair in zip(e.chain, e.chain[1:], strict=False))
    union = set().union(*form_pairs) - taken
    if not union:
        return entry

    skeleton = _skeleton_of(base.constitution)
    ranks = list(Chem.CanonicalRankAtoms(skeleton, breakTies=False))
    partial = sorted(
        (
            stereo.StereoElement(stereo.PARTIAL_BOND, pair, (min(ranks[pair[0]], ranks[pair[1]]), 2, max(ranks[pair[0]], ranks[pair[1]])))
            for pair in union
        ),
        key=lambda e: (e.key, e.atoms),
    )
    form_ranks: dict[int, tuple] = {}

    def rank(i: int) -> tuple:
        if i not in form_ranks:
            form_ranks[i] = resonance._rank(plain_forms[i])
        return form_ranks[i]

    references: dict[tuple[int, ...], Chem.Mol] = {}
    constitutions: dict[tuple[int, ...], Chem.Mol] = {}
    for element in partial:
        best = min((i for i, pairs in enumerate(form_pairs) if element.atoms in pairs), key=rank)
        references[element.atoms] = plain_forms[best]
        constitutions[element.atoms] = constitution_forms[best]

    forms_of = {(stereo.PARTIAL_BOND, e.atoms): constitutions[e.atoms] for e in partial}
    for e in base.elements:
        if e.kind in ("double_bond", "tetrahedral"):
            forms_of[(e.kind, e.atoms)] = base.constitution
    while True:
        elements = (*base.elements, *partial)
        frame = dataclasses.replace(base, elements=elements, cache={})
        found = _permutations(frame, skeleton, ranks, start, signatures, forms_of)
        identity = tuple(range(len(elements)))
        if found is None:
            perms = (identity,)
            symmetries: tuple[stereo.ElementSymmetry, ...] = ((identity, None),)
            frame.cache["capped"] = True
        else:
            perms, symmetries = found
        # A partial bond some symmetry turns over while fixing every element and turning no other letter has no
        # configuration of its own. One turned jointly with others stays: the orbit minimum pairs the configurations.
        fixed_turned = {
            turned.index(True)
            for perm, turned in symmetries
            if turned
            and turned.count(True) == 1
            and perm == identity
            and elements[turned.index(True)].kind == stereo.PARTIAL_BOND
        }
        if not fixed_turned:
            break
        partial = [e for i, e in enumerate(elements) if e.kind == stereo.PARTIAL_BOND and i not in fixed_turned]
    if not partial:
        return entry
    frame.cache["union"] = UnionReader(
        drawn, {e.atoms: references[e.atoms] for e in partial}, {e.atoms: constitutions[e.atoms] for e in partial}
    )
    frame.cache["perms"] = perms
    frame.cache["symmetries"] = symmetries
    entry.frame = frame
    entry.union_pairs = tuple(e.atoms for e in partial)
    return entry


def refuse_stray_marks(entry: EntryFrame) -> None:
    """A mark on a bond that is no element, in a drawing that is not a form of the display, is refused."""

    if entry.connected:
        return
    taken = {tuple(sorted(e.atoms)) for e in entry.frame.elements if len(e.atoms) == 2}
    constitution_of = {marked: i for i, marked in enumerate(entry.frame.marked_index)}
    for bond in entry.drawn.GetBonds():
        if bond.GetStereo() not in resonance._MARKED:
            continue
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if a not in constitution_of or b not in constitution_of:
            continue
        pair = tuple(sorted((constitution_of[a], constitution_of[b])))
        if pair in taken:
            continue
        drawn_text = entry.drawn.GetProp(stereo.SMILES_PROP) if entry.drawn.HasProp(stereo.SMILES_PROP) else ""
        raise CodedValueError(
            W_SPECIES_STEREO_ON_NON_ELEMENT_BOND,
            "A stereo mark of the SMILES sits on a bond that is not a stereo element of the stored drawing of "
            "this species, and the SMILES is not a resonance form of that drawing, so the mark cannot be "
            "carried onto it. Deposit the stored drawing, or a form of it, with its own marks.",
            context={
                "smiles": drawn_text,
                "bond_atoms": [a, b],
                "problem": "mark_on_non_element_bond",
            },
            message_prefix=False,
        )


def _turns(form: Chem.Mol, other: Chem.Mol, atoms: tuple[int, ...]) -> bool:
    """Whether the same geometry about the bond ``atoms`` reads as opposite letters on ``form`` and ``other``."""

    a, b = atoms
    letters = []
    for mol in (form, other):
        work = Chem.RWMol(mol)
        bond = work.GetBondBetweenAtoms(a, b)
        near = [n.GetIdx() for n in work.GetAtomWithIdx(a).GetNeighbors() if n.GetIdx() != b]
        far = [n.GetIdx() for n in work.GetAtomWithIdx(b).GetNeighbors() if n.GetIdx() != a]
        if bond is None or bond.GetBondType() != Chem.BondType.DOUBLE or not near or not far:
            return False
        first, second = (min(near), min(far)) if bond.GetBeginAtomIdx() == a else (min(far), min(near))
        bond.SetStereoAtoms(first, second)
        bond.SetStereo(Chem.BondStereo.STEREOCIS)
        probe = work.GetMol()
        try:
            rdCIPLabeler.AssignCIPLabels(probe)
        except (ValueError, RuntimeError):
            return False
        letters.append(stereo._bond_token(probe.GetBondBetweenAtoms(a, b)))
    return letters[0] in ("E", "Z") and letters[1] in ("E", "Z") and letters[0] != letters[1]


def _centre_letter(mol: Chem.Mol, atom: int) -> str:
    """The CIP letter of the centre ``atom`` when its neighbours, in index order, run counter-clockwise."""

    work = Chem.RWMol(mol)
    centre = work.GetAtomWithIdx(atom)
    actual = [b.GetOtherAtomIdx(atom) for b in centre.GetBonds()]
    swaps = sum(1 for i in range(len(actual)) for j in range(i + 1, len(actual)) if actual[i] > actual[j])
    odd = swaps % 2 == 1
    centre.SetChiralTag(Chem.ChiralType.CHI_TETRAHEDRAL_CW if odd else Chem.ChiralType.CHI_TETRAHEDRAL_CCW)
    probe = work.GetMol()
    try:
        Chem.AssignStereochemistry(probe, cleanIt=True, force=True)
        rdCIPLabeler.AssignCIPLabels(probe)
    except (ValueError, RuntimeError):
        return stereo.UNKNOWN
    return stereo._atom_token(probe.GetAtomWithIdx(atom))


def _turns_centre(form: Chem.Mol, other: Chem.Mol, atom: int) -> bool:
    """Whether the same arrangement about the centre ``atom`` reads as opposite letters on ``form`` and ``other``."""

    letters = (_centre_letter(form, atom), _centre_letter(other, atom))
    return all(t in ("R", "S") for t in letters) and letters[0] != letters[1]


def _permutations(frame: stereo.StereoFrame, skeleton: Chem.Mol, ranks, start: tuple, signatures: set, forms_of: dict):
    """Element permutations of the skeleton automorphisms that map the resonance set onto itself, and which letters turn.

    Returns the distinct permutations and the distinct ``(perm, flips)`` pairs, the identity with ``None`` among them.
    ``flips[i]`` is true when the letter read at element ``i`` is the opposite one on the image form (see
    :func:`app.chemistry.stereo.permute_tokens`). ``None`` past the cap.
    """

    colored = Chem.RWMol(skeleton)
    for atom, rank in zip(colored.GetAtoms(), ranks, strict=True):
        atom.SetIsotope(rank + 1)
    query = colored.GetMol()
    matches = query.GetSubstructMatches(query, uniquify=False, useChirality=False, maxMatches=stereo._AUTOMORPHISM_CAP)
    if len(matches) >= stereo._AUTOMORPHISM_CAP:
        return None
    index = stereo._element_index(frame)
    n = len(frame.elements)
    identity = tuple(range(n))
    perms: set[tuple[int, ...]] = {identity}
    symmetries: set[stereo.ElementSymmetry] = {(identity, None)}
    for sigma in matches:
        if _permuted(start, sigma) not in signatures:
            continue
        image = []
        for element in frame.elements:
            if len(element.atoms) == 1:
                target = index.get(("T", sigma[element.atoms[0]]))
            else:
                target = index.get(("D", frozenset(sigma[a] for a in element.atoms)))
            if target is None:
                break
            image.append(target)
        else:
            perm = tuple(image)
            perms.add(perm)
            turned = []
            order = [0] * len(sigma)
            for atom, moved in enumerate(sigma):
                order[moved] = atom
            for i, element in enumerate(frame.elements):
                form = forms_of.get((element.kind, element.atoms))
                target = frame.elements[perm[i]]
                other = forms_of.get((target.kind, target.atoms))
                if form is None or other is None:
                    turned.append(False)
                    continue
                moved = Chem.RenumberAtoms(form, order)
                if element.kind == "tetrahedral" and target.kind == "tetrahedral":
                    turned.append(_turns_centre(moved, other, target.atoms[0]))
                else:
                    turned.append(_turns(moved, other, target.atoms))
            symmetries.add((perm, tuple(turned) if any(turned) else None))
    return tuple(sorted(perms)), tuple(sorted(symmetries, key=lambda s: (s[0], s[1] or ())))


def label_tokens(entry: EntryFrame, label: str) -> list[str]:
    """A supplied label, written against the deposit's drawing, read onto the elements of the entry's frame.

    :raises CodedValueError: ``species_stereo_label_invalid`` when the label does not fit the deposit's drawing or
        names an element the entry's frame does not have.
    """

    drawn_frame = stereo.frame_from_mol(entry.drawn)
    tokens = stereo.parse_supplied_label(drawn_frame, label)
    elements = entry.frame.elements
    own = [(e.kind, e.atoms) for e in drawn_frame.elements]
    if own == [(e.kind, e.atoms) for e in elements[: len(own)]] and entry.anchor is not None:
        return [*tokens, *([stereo.UNKNOWN] * (len(elements) - len(own)))]

    vector = [stereo.UNKNOWN] * len(elements)
    position = {(e.kind, e.atoms): i for i, e in enumerate(elements)}
    marks = Chem.RWMol(entry.drawn)
    for atom in marks.GetAtoms():
        atom.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
    for bond in marks.GetBonds():
        bond.SetStereo(Chem.BondStereo.STEREONONE)
        bond.SetBondDir(Chem.BondDir.NONE)
    stated_marks = False
    for element, token in zip(drawn_frame.elements, tokens, strict=True):
        if token == stereo.UNKNOWN:
            continue
        if element.kind == "double_bond" and token in ("E", "Z"):
            if (element.kind, element.atoms) not in position and (stereo.PARTIAL_BOND, element.atoms) not in position:
                raise _not_an_element(token)
            _mark_double_bond(marks, drawn_frame, element, token)
            stated_marks = True
        elif element.kind == "tetrahedral" and token in ("R", "S"):
            _mark_centre(marks, drawn_frame, element, token)
            stated_marks = True
        else:
            slot = position.get((element.kind, element.atoms))
            if slot is None:
                raise _not_an_element(token)
            vector[slot] = token
    if stated_marks:
        read = stereo.mark_tokens(entry.with_marks(marks.GetMol()))
        vector = [v if v != stereo.UNKNOWN else r for v, r in zip(vector, read, strict=True)]
    return vector


def query_tokens(entry: EntryFrame) -> list[str]:
    """The tokens a query drawing's marks name on the entry's frame, :data:`~app.chemistry.stereo.WILDCARD` at each
    unstated element the drawing has no element for (a bond single in it), ``?`` at one it could have marked."""

    frame = entry.frame
    tokens = stereo.refine(frame, stereo.mask_capped(frame, stereo.mark_tokens(frame)))
    position = {(e.kind, e.atoms): i for i, e in enumerate(frame.elements)}
    markable = set()
    for element in stereo.frame_from_mol(entry.drawn).elements:
        slot = position.get((element.kind, element.atoms), position.get((stereo.PARTIAL_BOND, element.atoms)))
        if slot is not None:
            markable.add(slot)
    return [stereo.WILDCARD if t == stereo.UNKNOWN and i not in markable else t for i, t in enumerate(tokens)]


def _not_an_element(token: str) -> CodedValueError:
    return CodedValueError(
        stereo.W_SPECIES_STEREO_LABEL_INVALID,
        f"species_entry.stereo_label does not fit the molecule: token {token!r} names a bond or centre that is "
        "not a stereo element of the stored drawing of this species.",
        context={"problem": "label_on_non_element_bond"},
        message_prefix=False,
    )


def _neighbour(mol: Chem.Mol, atom: int, other: int) -> int:
    return min(n.GetIdx() for n in mol.GetAtomWithIdx(atom).GetNeighbors() if n.GetIdx() != other)


def _mark_double_bond(marks: Chem.RWMol, drawn_frame: stereo.StereoFrame, element, token: str) -> None:
    begin, end = (drawn_frame.marked_index[i] for i in element.atoms)
    bond = marks.GetBondBetweenAtoms(begin, end)
    bond.SetStereoAtoms(_neighbour(marks, begin, end), _neighbour(marks, end, begin))
    for choice in (Chem.BondStereo.STEREOCIS, Chem.BondStereo.STEREOTRANS):
        bond.SetStereo(choice)
        probe = Chem.Mol(marks)
        rdCIPLabeler.AssignCIPLabels(probe)
        if stereo._bond_token(probe.GetBondBetweenAtoms(begin, end)) == token:
            return
    bond.SetStereo(Chem.BondStereo.STEREONONE)
    raise _not_an_element(token)


def _mark_centre(marks: Chem.RWMol, drawn_frame: stereo.StereoFrame, element, token: str) -> None:
    index = drawn_frame.marked_index[element.atoms[0]]
    atom = marks.GetAtomWithIdx(index)
    for choice in (Chem.ChiralType.CHI_TETRAHEDRAL_CW, Chem.ChiralType.CHI_TETRAHEDRAL_CCW):
        atom.SetChiralTag(choice)
        probe = Chem.Mol(marks)
        Chem.AssignStereochemistry(probe, cleanIt=True, force=True)
        rdCIPLabeler.AssignCIPLabels(probe)
        if stereo._atom_token(probe.GetAtomWithIdx(index)) == token:
            return
    atom.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
    raise _not_an_element(token)
