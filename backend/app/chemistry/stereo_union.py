"""The stereo frame of a species entry: the display drawing's elements plus the partial double bonds.

An entry's stereo elements are named on one drawing of its species, the display (``species.smiles``, or its closed-shell
form for a singlet whose radicals pair). Besides that drawing's own elements, every bond that is a stereogenic double
bond in some form of the display's connected resonance set but is single in the display is an element too
(:data:`app.chemistry.stereo.PARTIAL_BOND`), ordered after the display's by the canonical rank of the bond-free
skeleton. Its letter is the CIP letter read on the best-ranked form where the bond is double. An axis (an allene
or an alkylidene-ring axis, :data:`app.chemistry.stereo._AXIAL`) of a form other than the display is an element too,
``Ra``/``Sa`` read on the best-ranked form that has it. The descriptor is
the smallest token string over the skeleton automorphisms that map the resonance set onto itself. An element one of
them turns over alone, fixing every element, has no configuration of its own and is no element.

A deposit's drawing is laid onto the display by a skeleton match and renumbered into the canonical atom order of the
result, so two deposits of one molecule are read on the same object up to such an automorphism, and atom order, root
atom and the resonance form deposited leave the descriptor unchanged below the caps. A letter that depends on other
elements is read with them configured: a centre or bond an automorphism turns over is probed with the others set, a
display bond only the other bonds of a ring tell apart is read once they are marked from the coordinates, and a
bond only the two partial bonds at one end tell apart reads Z before E at them (``-`` when they are equal). A
geometry carries no charge or radical, so an element read differently under another placement of them is ``?``.
A species whose resonance set adds no element and no symmetry keeps the display frame unchanged.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
from dataclasses import dataclass

import numpy as np
from rdkit import Chem
from rdkit.Chem import rdCIPLabeler, rdMolTransforms
from rdkit.Chem.EnumerateStereoisomers import EnumerateStereoisomers, StereoEnumerationOptions
from tckdb_schemas.chemistry.constitution import canonical_atom_order, renumbered

from app.api.error_contract import CodedValueError
from app.chemistry import resonance, stereo

#: Raised when a letter from a drawing that is not a resonance form of the display sits on a bond that is no element.
W_SPECIES_STEREO_ON_NON_ELEMENT_BOND = "species_stereo_on_non_element_bond"

_MATCH_CAP = 5000

#: A bond is read cis below the first torsion (degrees) and trans above the second; between them it is not read.
_TORSION_CIS = 60.0
_TORSION_TRANS = 120.0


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


def _match_anchor(drawn: Chem.Mol, anchor: Chem.Mol) -> tuple[dict[int, int] | None, bool]:
    """Deposit heavy atom to anchor atom, by the skeleton match that keeps the most of the deposit's double bonds, and
    whether the matches stopped at :data:`_MATCH_CAP` (the best one may then be missed).

    The marked double bonds count first, then every double bond, then the atoms that keep their charge and radical;
    the smallest match breaks a tie. A deposit with isotopic labels first puts the display atoms onto the atoms with
    the smallest isotope-aware canonical ranks, so the same molecule drawn as another resonance form names the same
    atoms.
    """

    drawn_sk, drawn_heavy = _heavy_skeleton(drawn)
    anchor_sk, anchor_heavy = _heavy_skeleton(anchor)
    if drawn_sk.GetNumAtoms() != anchor_sk.GetNumAtoms() or drawn_sk.GetNumBonds() != anchor_sk.GetNumBonds():
        return None, False
    if not drawn_sk.GetNumAtoms():
        return None, False
    matches = drawn_sk.GetSubstructMatches(anchor_sk, uniquify=False, maxMatches=_MATCH_CAP)
    if not matches:
        return None, False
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
    state = {
        a: (drawn.GetAtomWithIdx(a).GetFormalCharge(), drawn.GetAtomWithIdx(a).GetNumRadicalElectrons())
        for a in drawn_heavy
    }
    anchor_state = {
        a: (anchor.GetAtomWithIdx(a).GetFormalCharge(), anchor.GetAtomWithIdx(a).GetNumRadicalElectrons())
        for a in anchor_heavy
    }
    best, best_score = None, None
    for match in matches:
        # match[i] is the deposit heavy index (in the skeleton) of anchor skeleton atom i.
        to_anchor = {drawn_heavy[m]: anchor_heavy[i] for i, m in enumerate(match)}
        image = {frozenset(to_anchor[a] for a in pair) for pair in double}
        score = (
            () if ranks is None else tuple(ranks[m] for m in match),
            -len({frozenset(to_anchor[a] for a in pair) for pair in marked} & anchor_double),
            -len(image & anchor_double),
            -sum(1 for a, b in to_anchor.items() if state[a] == anchor_state[b]),
        )
        if best_score is None or score < best_score:
            best, best_score = to_anchor, score
    return best, len(matches) >= _MATCH_CAP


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


def _with_coordinates(constitution: Chem.Mol, coordinates) -> Chem.Mol | None:
    """``constitution`` with every hydrogen explicit and the given coordinates, ``None`` when their number differs."""

    with_h = Chem.AddHs(constitution)
    if with_h.GetNumAtoms() != len(coordinates):
        return None
    conformer = Chem.Conformer(with_h.GetNumAtoms())
    for i, point in enumerate(coordinates):
        conformer.SetAtomPosition(i, point)
    with_h.RemoveAllConformers()
    with_h.AddConformer(conformer, assignId=True)
    return with_h


#: An allene axis of another resonance form is read only when each cumulated middle atom is this close to linear
#: (degrees); a bent sigma radical has a conformational twist, not an axis.
_AXIS_MIN_ANGLE = 165.0


def _is_linear(positions, chain: tuple[int, ...]) -> bool:
    """Whether every interior atom of ``chain`` has a bond angle of at least :data:`_AXIS_MIN_ANGLE`."""

    for before, middle, after in zip(chain, chain[1:], chain[2:], strict=False):
        a, b = positions[before] - positions[middle], positions[after] - positions[middle]
        norm = float(np.linalg.norm(a) * np.linalg.norm(b))
        if norm < 1e-6:
            return False
        angle = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(a, b)) / norm))))
        if angle < _AXIS_MIN_ANGLE:
            return False
    return True


def _axis_letter(constitution: Chem.Mol, coordinates, element: stereo.StereoElement) -> str:
    """``Ra``/``Sa`` of the axis ``element`` read on the form ``constitution`` where it exists."""

    with_h = _with_coordinates(constitution, coordinates)
    if with_h is None:
        return stereo.UNKNOWN
    if not element.ring_arms and not _is_linear(with_h.GetConformer().GetPositions(), element.chain):
        return stereo.UNKNOWN
    try:
        return stereo.chain_geometry_token(element, with_h, range(with_h.GetNumAtoms()))
    except (ValueError, RuntimeError, KeyError):
        return stereo.UNKNOWN


def _letter(
    constitution: Chem.Mol,
    coordinates,
    atoms: tuple[int, ...],
    outranking: int | None = None,
    joint: tuple[tuple[int, ...], ...] = (),
) -> str:
    """The CIP letter of the bond ``atoms`` of ``constitution`` with the given hydrogen-explicit coordinates.

    ``outranking`` is an atom whose mass number is raised by one, so that it outranks the atom it ties with. The
    ``joint`` bonds the perception left unspecified are marked cis or trans from their torsion before the labelling.
    """

    if outranking is not None:
        tagged = Chem.RWMol(constitution)
        atom = tagged.GetAtomWithIdx(outranking)
        atom.SetIsotope((atom.GetIsotope() or Chem.GetPeriodicTable().GetMostCommonIsotope(atom.GetAtomicNum())) + 1)
        constitution = tagged.GetMol()
    with_h = _with_coordinates(constitution, coordinates)
    if with_h is None:
        return stereo.UNKNOWN
    try:
        Chem.AssignStereochemistryFrom3D(with_h)
        marked = Chem.RWMol(with_h)
        for pair in joint:
            bond = marked.GetBondBetweenAtoms(*pair)
            ends = stereo.lowest_ends(marked, pair[0], pair[1])
            if bond is None or ends is None or bond.GetStereo() != Chem.BondStereo.STEREONONE:
                continue
            torsion = abs(rdMolTransforms.GetDihedralDeg(marked.GetConformer(), ends[0], pair[0], pair[1], ends[1]))
            if torsion < _TORSION_CIS or torsion > _TORSION_TRANS:
                stereo.set_cis_trans(marked, pair[0], pair[1], torsion < _TORSION_CIS)
        with_h = marked.GetMol()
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
    """What the partial-bond and other-form axis elements of one frame are read from; stored in ``frame.cache["union"]``.

    :param marks: The deposit drawing whose double-bond marks and chirality tags are read.
    :param references: Per union element, the stereo-free form it is read on (the deposit's atom order).
    :param constitutions: Per union element, that form's constitution (the frame's atom order).
    :param dependent: Per bond that only two partial bonds at one end tell apart (:func:`_dependent_bonds`), its
        element, the elements of those two partial bonds, their other atoms and the form it is read on.
    :param joint: The display double bonds the labeller reads only with the others configured (:func:`_joint_bonds`).
    """

    marks: Chem.Mol
    references: dict[tuple[int, ...], Chem.Mol]
    constitutions: dict[tuple[int, ...], Chem.Mol]
    dependent: tuple[tuple[int, int, int, int, int, Chem.Mol], ...] = ()
    joint: tuple[tuple[int, ...], ...] = ()

    def mark_token(self, frame: stereo.StereoFrame, element: stereo.StereoElement) -> str:
        carried = _with_marks(self.references[element.atoms], self.marks)
        try:
            rdCIPLabeler.AssignCIPLabels(carried)
        except (ValueError, RuntimeError):
            return stereo.UNKNOWN
        begin, end = (frame.marked_index[i] for i in element.atoms)
        return stereo._bond_token(carried.GetBondBetweenAtoms(begin, end))

    def read_geometry(self, frame: stereo.StereoFrame, mol: Chem.Mol, mapping, tokens: list[str]) -> None:
        """Replace the double-bond, partial-bond and other-form axis tokens by the letters read on their forms from the
        coordinates."""

        conformer = mol.GetConformer()
        coordinates = [conformer.GetAtomPosition(mapping[i]) for i in range(frame.constitution_h.GetNumAtoms())]
        for i, element in enumerate(frame.elements):
            if element.kind == stereo.PARTIAL_BOND:
                tokens[i] = _letter(self.constitutions[element.atoms], coordinates, element.atoms)
            elif element.other_form:
                tokens[i] = _axis_letter(self.constitutions[element.atoms], coordinates, element)
            elif element.kind == "double_bond":
                tokens[i] = _letter(frame.constitution, coordinates, element.atoms, joint=self.joint)
        for i, first, second, arm_first, arm_second, form in self.dependent:
            if tokens[i] != stereo.UNKNOWN or stereo.UNKNOWN in (tokens[first], tokens[second]):
                continue
            if tokens[first] == tokens[second]:
                tokens[i] = stereo.NOT_STEREOGENIC
            elif {tokens[first], tokens[second]} == {"E", "Z"}:
                arm = arm_first if tokens[first] == "Z" else arm_second
                tokens[i] = _letter(form, coordinates, frame.elements[i].atoms, outranking=arm)


@dataclass
class EntryFrame:
    """The frame a deposit is read on, and what it takes to read it again with other marks."""

    frame: stereo.StereoFrame
    #: The deposit's drawing in the frame's canonical atom order, the molecule whose marks are read.
    drawn: Chem.Mol
    #: The display's graph laid onto the deposit's atoms; ``None`` when the deposit could not be laid onto it.
    anchor: Chem.Mol | None
    anchor_mol: Chem.Mol | None = None
    to_anchor: dict[int, int] | None = None
    connected: bool = True
    union_pairs: tuple[tuple[int, ...], ...] = ()
    #: The deposit was laid onto the stored drawing past :data:`_MATCH_CAP`: its symmetric elements are not stated.
    match_capped: bool = False
    #: ``order[i]`` is the deposit's index of atom ``i`` of ``drawn``.
    order: tuple[int, ...] = ()

    @property
    def elements(self) -> tuple[stereo.StereoElement, ...]:
        return self.frame.elements

    def deposit_atoms(self, element: stereo.StereoElement) -> tuple[int, ...]:
        """The deposit's atom indices of ``element``."""

        return tuple(self.order[self.frame.marked_index[a]] for a in element.atoms)

    def with_marks(self, marks: Chem.Mol) -> stereo.StereoFrame:
        """The same frame reading the marks of ``marks`` (a drawing with the atoms of ``drawn``)."""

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

    A frame read past a cap says so: :func:`app.chemistry.stereo.finish` reports ``symmetry`` past the anchor match or
    automorphism cap and ``resonance_capped`` past the resonance enumeration cap.

    :param drawn: The deposit's molecule, isotopes and marks kept.
    :param display: The species' stored drawing.
    """

    entry = _entry_frame(drawn, display, multiplicity)
    if entry.match_capped and entry.frame.elements:
        frame = entry.frame
        ranks = list(Chem.CanonicalRankAtoms(_skeleton_of(frame.constitution), breakTies=False))
        frame.cache["capped"] = True
        frame.cache["classes"] = tuple(_skeleton_class(e, ranks) for e in frame.elements)
    return entry


def _entry_frame(drawn: Chem.Mol, display: Chem.Mol, multiplicity: int) -> EntryFrame:
    anchor_mol = resonance.stereo_anchor(display, multiplicity)
    to_anchor, match_capped = _match_anchor(drawn, anchor_mol)
    anchor_marked = None if to_anchor is None else _apply_anchor(drawn, anchor_mol, to_anchor)
    if anchor_marked is None:
        # The deposit does not lay onto the stored drawing: read it on its own representative.
        order = canonical_atom_order(drawn)
        drawn = renumbered(drawn, order)
        own = resonance.resonance_representative(drawn)
        return EntryFrame(stereo.frame_from_mol(own), drawn, None, order=tuple(order))
    # Everything below runs on the canonical atom order of the anchored drawing, so it is a function of the molecule.
    order = canonical_atom_order(anchor_marked)
    position = {old: new for new, old in enumerate(order)}
    drawn = renumbered(drawn, order)
    anchor_marked = renumbered(anchor_marked, order)
    assert to_anchor is not None
    to_anchor = {position[a]: b for a, b in to_anchor.items()}
    base = stereo.frame_from_mol(anchor_marked)
    entry = EntryFrame(base, drawn, anchor_marked, anchor_mol, to_anchor, order=tuple(order), match_capped=match_capped)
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
    if capped:
        entry.frame = dataclasses.replace(base, cache={"resonance_capped": True})
        return entry
    if len(forms) <= 1:
        joint = list(_joint_bonds(base))
        if joint:
            frame = dataclasses.replace(base, cache={})
            frame.cache["union"] = UnionReader(drawn, {}, {}, (), tuple(base.elements[i].atoms for i in joint))
            frame.cache["joint"] = tuple(joint)
            entry.frame = frame
        return entry
    form_pairs = []
    form_axes: list[dict[tuple[int, ...], stereo.StereoElement]] = []
    for plain in plain_forms:
        form_frame = stereo.frame_from_mol(plain)
        form_pairs.append({tuple(sorted(e.atoms)) for e in form_frame.elements if e.kind == "double_bond"})
        form_axes.append({tuple(sorted(e.atoms)): e for e in form_frame.elements if e.kind == "axial"})
    taken = {tuple(sorted(e.atoms)) for e in base.elements if len(e.atoms) == 2}
    for e in base.elements:
        taken.update(tuple(sorted(pair)) for pair in zip(e.chain, e.chain[1:], strict=False))
    union = set().union(*form_pairs) - taken
    axis_ends = set().union(*form_axes) - {tuple(sorted(e.atoms)) for e in base.elements if e.kind == "axial"}
    if not union and not axis_ends and not base.elements:
        return entry

    skeleton = _skeleton_of(base.constitution)
    ranks = list(Chem.CanonicalRankAtoms(skeleton, breakTies=False))
    # The atoms are canonical indices (see above), so a tie goes by the canonical labelling.
    form_ranks: dict[int, tuple] = {}

    def rank(i: int) -> tuple:
        if i not in form_ranks:
            form_ranks[i] = resonance._rank(plain_forms[i])
        return form_ranks[i]

    def axis_in(pair: tuple[int, ...]) -> stereo.StereoElement:
        """The axis with ends ``pair`` as the best-ranked form that has it draws it, ends and chain in ascending order
        (an alkylidene ring's chain keeps its centre first)."""

        found = min((i for i, axes in enumerate(form_axes) if pair in axes), key=rank)
        axis = form_axes[found][pair]
        chain = axis.chain if axis.ring_arms or axis.chain[0] == pair[0] else axis.chain[::-1]
        return dataclasses.replace(
            axis, atoms=pair, chain=chain, key=(min(ranks[pair[0]], ranks[pair[1]]), 2, max(ranks[pair[0]], ranks[pair[1]])), other_form=True
        )

    partial = sorted(
        (
            *(
                stereo.StereoElement(
                    stereo.PARTIAL_BOND, pair, (min(ranks[pair[0]], ranks[pair[1]]), 2, max(ranks[pair[0]], ranks[pair[1]]))
                )
                for pair in union
            ),
            *(axis_in(pair) for pair in axis_ends),
        ),
        key=lambda e: (e.key, e.atoms),
    )
    references: dict[tuple[int, ...], Chem.Mol] = {}
    constitutions: dict[tuple[int, ...], Chem.Mol] = {}
    for element in partial:
        if element.other_form:
            best = min((i for i, axes in enumerate(form_axes) if element.atoms in axes), key=rank)
        else:
            best = min((i for i, pairs in enumerate(form_pairs) if element.atoms in pairs), key=rank)
        references[element.atoms] = plain_forms[best]
        constitutions[element.atoms] = constitution_forms[best]

    forms_of = {(stereo.PARTIAL_BOND, e.atoms): constitutions[e.atoms] for e in partial if not e.other_form}
    for e in base.elements:
        if e.kind in ("double_bond", "tetrahedral"):
            forms_of[(e.kind, e.atoms)] = base.constitution
    kept = list(base.elements)
    while True:
        elements = (*kept, *partial)
        frame = dataclasses.replace(base, elements=elements, cache={})
        identity = tuple(range(len(elements)))
        found = _permutations(frame, skeleton, ranks, start, signatures, forms_of) if elements else None
        perms: tuple[tuple[int, ...], ...]
        symmetries: tuple[stereo.ElementSymmetry, ...]
        if found is None:
            perms = (identity,)
            symmetries = ((identity, None),)
            if elements:
                frame.cache["capped"] = True
                frame.cache["classes"] = tuple(_skeleton_class(e, ranks) for e in elements)
        else:
            perms, symmetries = found
        # An element some symmetry turns over while fixing every element and turning no other letter has no
        # configuration of its own. One turned jointly with others stays: the orbit minimum pairs the configurations.
        fixed_turned = {
            turned.index(True)
            for perm, turned in symmetries
            if turned and turned.count(True) == 1 and perm == identity
        }
        if not fixed_turned:
            break
        n = len(kept)
        kept = [e for i, e in enumerate(elements[:n]) if i not in fixed_turned]
        partial = [e for i, e in enumerate(elements[n:], n) if i not in fixed_turned]
    joint = [i for i in _joint_bonds(base) if base.elements[i] in kept]
    if not partial and not joint and tuple(kept) == base.elements and len(perms) == 1 and len(symmetries) == 1:
        if frame.cache.get("capped"):
            entry.frame = dataclasses.replace(base, cache=frame.cache)
        return entry
    if partial or joint:
        dependent = _dependent_bonds(frame.elements, forms_of) if partial else ()
        joint_atoms = tuple(base.elements[i].atoms for i in joint)
        frame.cache["union"] = UnionReader(
            drawn,
            {e.atoms: references[e.atoms] for e in partial},
            {e.atoms: constitutions[e.atoms] for e in partial},
            dependent,
            joint_atoms,
        )
        frame.cache["dependent"] = tuple(d[:3] for d in dependent)
        frame.cache["joint"] = tuple(
            i for i, e in enumerate(frame.elements) if e.atoms in joint_atoms and e.kind == "double_bond"
        )
    frame.cache["perms"] = perms
    frame.cache["symmetries"] = symmetries
    entry.frame = frame
    entry.union_pairs = tuple(e.atoms for e in partial)
    return entry


def _joint_bonds(base: stereo.StereoFrame) -> tuple[int, ...]:
    """Display double bonds that tie two neighbours at an end, that no stereoisomer the constitution enumerates lets the
    labeller read, and that it reads once the other elements are configured (exocyclic bonds of a ring:
    each is told only by the others).
    """

    form = base.constitution
    ranks = list(Chem.CanonicalRankAtoms(form, breakTies=False))
    tied = []
    for i, e in enumerate(base.elements):
        if e.kind != "double_bond" or stereo.lowest_ends(form, *e.atoms) is None:
            continue
        for atom, other in (e.atoms, e.atoms[::-1]):
            near = [n.GetIdx() for n in form.GetAtomWithIdx(atom).GetNeighbors() if n.GetIdx() != other]
            if len(near) == 2 and ranks[near[0]] == ranks[near[1]]:
                tied.append(i)
                break
    if not tied or len(base.elements) > stereo._ENUMERATION_CAP:
        return ()
    unread = set(tied)
    options = StereoEnumerationOptions(
        onlyUnassigned=True, unique=True, tryEmbedding=False, maxIsomers=2 ** (len(base.elements) + 1)
    )
    try:
        for iso in EnumerateStereoisomers(base.constitution_h, options=options):
            labelled = Chem.Mol(iso)
            rdCIPLabeler.AssignCIPLabels(labelled)
            unread = {
                i
                for i in unread
                if stereo._bond_token(labelled.GetBondBetweenAtoms(*base.elements[i].atoms)) not in "EZ"
            }
    except (ValueError, RuntimeError):
        return ()
    identity = list(range(form.GetNumAtoms()))
    others = [(e.kind, e.atoms) for e in base.elements if e.kind in ("tetrahedral", "double_bond")]
    return tuple(
        i
        for i in sorted(unread)
        if all(
            t in "EZ"
            for t in _configured_letters(
                form,
                form,
                identity,
                ("double_bond", base.elements[i].atoms),
                [o for o in others if o[1] != base.elements[i].atoms],
            )
        )
    )


def _dependent_bonds(
    elements: tuple[stereo.StereoElement, ...], forms_of: dict
) -> tuple[tuple[int, int, int, int, int, Chem.Mol], ...]:
    """Double and partial bonds whose configuration the partial bonds at one end decide.

    A bond whose end ``c`` has two neighbours that tie on the bond's form, joined to ``c`` by partial bonds, is told
    apart only by those partial bonds: the neighbour whose bond is ``Z`` outranks the one whose bond is ``E``
    (CIP rule 3), and equal partial bonds make it not stereogenic. Each entry is ``(element, first partial bond,
    second partial bond, other end of the first, other end of the second, form)``.
    """

    partial = {frozenset(e.atoms): i for i, e in enumerate(elements) if e.kind == stereo.PARTIAL_BOND}
    found = []
    for i, element in enumerate(elements):
        form = forms_of.get((element.kind, element.atoms))
        if form is None or element.kind not in ("double_bond", stereo.PARTIAL_BOND):
            continue
        ranks = list(Chem.CanonicalRankAtoms(form, breakTies=False))
        for c, other in (element.atoms, element.atoms[::-1]):
            arms = [n.GetIdx() for n in form.GetAtomWithIdx(c).GetNeighbors() if n.GetIdx() != other]
            if len(arms) != 2 or ranks[arms[0]] != ranks[arms[1]]:
                continue
            first, second = (partial.get(frozenset((c, arm))) for arm in arms)
            if first is None or second is None or i in (first, second):
                continue
            found.append((i, first, second, arms[0], arms[1], form))
            break
    return tuple(found)


def _skeleton_class(element: stereo.StereoElement, ranks: list[int]) -> tuple:
    """A class no skeleton automorphism leaves: a display element and a partial bond it can be exchanged with share it."""

    return (len(element.atoms), tuple(sorted(ranks[a] for a in element.atoms)))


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
                "bond_atoms": [entry.order[a], entry.order[b]] if entry.order else [a, b],
                "problem": "mark_on_non_element_bond",
            },
            message_prefix=False,
        )


def _bond_letter(mol: Chem.Mol, a: int, b: int, near: int, far: int) -> str:
    """The CIP letter of the double bond ``a``-``b`` of ``mol`` when ``near`` (on ``a``) and ``far`` (on ``b``) are cis."""

    work = Chem.RWMol(mol)
    return _cis_letter(work, a, b, near, far, True)


def _cis_letter(work: Chem.RWMol, a: int, b: int, near: int, far: int, cis: bool) -> str:
    """:func:`_bond_letter` on ``work``, which may carry other configured elements; ``cis`` false puts them trans."""

    bond = work.GetBondBetweenAtoms(a, b)
    if bond is None or bond.GetBondType() != Chem.BondType.DOUBLE:
        return stereo.UNKNOWN
    bond.SetStereoAtoms(*((near, far) if bond.GetBeginAtomIdx() == a else (far, near)))
    bond.SetStereo(Chem.BondStereo.STEREOCIS if cis else Chem.BondStereo.STEREOTRANS)
    probe = work.GetMol()
    try:
        rdCIPLabeler.AssignCIPLabels(probe)
    except (ValueError, RuntimeError):
        return stereo.UNKNOWN
    return stereo._bond_token(probe.GetBondBetweenAtoms(a, b))


def _plain_bond_letters(
    form: Chem.Mol, other: Chem.Mol, back: list[int], atoms: tuple[int, ...]
) -> tuple[str, str] | None:
    """The letters of the same geometry about the bond ``atoms`` of ``other`` and on the image of ``form`` under the
    automorphism whose inverse is ``back``, each with only that bond configured.

    The image is read on ``form`` itself, at the atoms ``back`` sends the bond to: the labeller then sees one atom
    order per molecule, which keeps its letters consistent where they depend on atom order. The letters are opposite
    when the automorphism turns the bond's letter over.
    """

    a, b = atoms
    ends = stereo.lowest_ends(other, a, b)
    if ends is None:
        return None
    first, second = ends
    return (
        _bond_letter(form, back[a], back[b], back[first], back[second]),
        _bond_letter(other, a, b, first, second),
    )


def _opposite(letters: tuple[str, str], alphabet: str) -> bool:
    return letters[0] in alphabet and letters[1] in alphabet and letters[0].upper() != letters[1].upper()


def _set_centre(work: Chem.RWMol, atom: int, sequence: list[int], counter_clockwise: bool = True) -> None:
    """Tag ``atom`` so its neighbours, in the order ``sequence``, run counter-clockwise (or clockwise)."""

    centre = work.GetAtomWithIdx(atom)
    actual = [sequence.index(b.GetOtherAtomIdx(atom)) for b in centre.GetBonds()]
    swaps = sum(1 for i in range(len(actual)) for j in range(i + 1, len(actual)) if actual[i] > actual[j])
    ccw = (swaps % 2 == 0) == counter_clockwise
    centre.SetChiralTag(Chem.ChiralType.CHI_TETRAHEDRAL_CCW if ccw else Chem.ChiralType.CHI_TETRAHEDRAL_CW)


def _label_centre(work: Chem.RWMol, atom: int, legacy: bool = True) -> str:
    """The letter of ``atom``; ``legacy`` first cleans tags the legacy perception drops (it also drops those that
    only other configured elements make real)."""

    probe = work.GetMol()
    try:
        if legacy:
            Chem.AssignStereochemistry(probe, cleanIt=True, force=True)
        rdCIPLabeler.AssignCIPLabels(probe)
    except (ValueError, RuntimeError):
        return stereo.UNKNOWN
    return stereo._atom_token(probe.GetAtomWithIdx(atom))


def _centre_letter(mol: Chem.Mol, atom: int, sequence: list[int]) -> str:
    """The CIP letter of the centre ``atom`` when its neighbours, in the order ``sequence``, run counter-clockwise."""

    work = Chem.RWMol(mol)
    _set_centre(work, atom, sequence)
    return _label_centre(work, atom)


def _plain_centre_letters(form: Chem.Mol, other: Chem.Mol, back: list[int], atom: int) -> tuple[str, str]:
    sequence = sorted(n.GetIdx() for n in other.GetAtomWithIdx(atom).GetNeighbors())
    return _centre_letter(form, back[atom], [back[n] for n in sequence]), _centre_letter(other, atom, sequence)


#: Other elements configured at once when a letter needs them to be told (their senses decide what outranks what).
_CONFIGURED_CAP = 4


def _usable(kind: str, atoms: tuple[int, ...], form: Chem.Mol, other: Chem.Mol, back: list[int]) -> bool:
    if kind == "tetrahedral":
        return other.GetAtomWithIdx(atoms[0]).GetDegree() >= 3 and form.GetAtomWithIdx(back[atoms[0]]).GetDegree() >= 3
    a, b = atoms
    bond, image = other.GetBondBetweenAtoms(a, b), form.GetBondBetweenAtoms(back[a], back[b])
    return (
        bond is not None
        and image is not None
        and bond.GetBondType() == image.GetBondType() == Chem.BondType.DOUBLE
        and stereo.lowest_ends(other, a, b) is not None
        and stereo.lowest_ends(form, back[a], back[b]) is not None
    )


def _configure(
    work: Chem.RWMol, kind: str, atoms: tuple[int, ...], other: Chem.Mol, back: list[int] | None, sense: bool
) -> None:
    """Fix the element ``atoms`` of ``other`` in ``work``, or its image through ``back`` when given."""

    image = (lambda i: i) if back is None else (lambda i: back[i])
    if kind == "tetrahedral":
        sequence = sorted(n.GetIdx() for n in other.GetAtomWithIdx(atoms[0]).GetNeighbors())
        _set_centre(work, image(atoms[0]), [image(n) for n in sequence], sense)
        return
    a, b = atoms
    ends = stereo.lowest_ends(other, a, b)
    assert ends is not None
    bond = work.GetBondBetweenAtoms(image(a), image(b))
    near, far = image(ends[0]), image(ends[1])
    bond.SetStereoAtoms(*((near, far) if bond.GetBeginAtomIdx() == image(a) else (far, near)))
    bond.SetStereo(Chem.BondStereo.STEREOCIS if sense else Chem.BondStereo.STEREOTRANS)


def _configured_letters(
    form: Chem.Mol, other: Chem.Mol, back: list[int], target: tuple[str, tuple[int, ...]], others
) -> tuple[str, str]:
    """The letters of ``target`` (``kind``, ``atoms``) of ``other`` and at its image on ``form`` with ``others`` (up to
    :data:`_CONFIGURED_CAP` of the frame's other elements) configured the same on both, the first of their
    senses (in a fixed order) at which both letters are defined."""

    kind, atoms = target
    usable = [(k, a) for k, a in others if _usable(k, a, form, other, back)][:_CONFIGURED_CAP]
    last = (stereo.UNKNOWN, stereo.UNKNOWN)
    alphabet = "RSrs" if kind == "tetrahedral" else "EZ"
    for senses in itertools.product((True, False), repeat=len(usable)):
        here, there = Chem.RWMol(other), Chem.RWMol(form)
        for (k, a), sense in zip(usable, senses, strict=True):
            _configure(here, k, a, other, None, sense)
            _configure(there, k, a, other, back, sense)
        if kind == "tetrahedral":
            sequence = sorted(n.GetIdx() for n in other.GetAtomWithIdx(atoms[0]).GetNeighbors())
            _set_centre(here, atoms[0], sequence)
            _set_centre(there, back[atoms[0]], [back[n] for n in sequence])
            letters = (_label_centre(there, back[atoms[0]], not usable), _label_centre(here, atoms[0], not usable))
        else:
            a, b = atoms
            ends = stereo.lowest_ends(other, a, b)
            assert ends is not None
            letters = (
                _cis_letter(there, back[a], back[b], back[ends[0]], back[ends[1]], True),
                _cis_letter(here, a, b, ends[0], ends[1], True),
            )
        last = letters
        if letters[0] in alphabet and letters[1] in alphabet:
            return letters
    return last


def _permutations(frame: stereo.StereoFrame, skeleton: Chem.Mol, ranks, start: tuple, signatures: set, forms_of: dict):
    """Element permutations of the skeleton automorphisms that map the resonance set onto itself, and which letters turn.

    Returns the distinct permutations and the distinct ``(perm, flips)`` pairs, the identity with ``None`` among them.
    ``flips[i]`` is true when the letter read at element ``i`` is the opposite one on the image form (see
    :func:`app.chemistry.stereo.permute_tokens`). ``None`` past the cap.

    Both depend only on where an automorphism sends the atoms of the elements, their neighbours and the forms' multiple
    bonds, charges and radicals, so each such image is examined once, and each turned letter is read once.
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
    forms: list[Chem.Mol] = []
    slot: dict[int, int] = {}
    for mol in forms_of.values():
        if id(mol) not in slot:
            slot[id(mol)] = len(forms)
            forms.append(mol)
    neighbours = {a.GetIdx(): [n.GetIdx() for n in a.GetNeighbors()] for a in skeleton.GetAtoms()}
    active: set[int] = set()
    for element in frame.elements:
        active.update(element.atoms)
        active.update(n for a in element.atoms for n in neighbours[a])
    for signature in (start, *signatures):
        bonds, charges, radicals = signature
        for a, b, _o in bonds:
            active.update((a, b))
        active.update(a for a, _c in charges)
        active.update(a for a, _r in radicals)
    active_atoms = sorted(active)
    perms: set[tuple[int, ...]] = {identity}
    symmetries: set[stereo.ElementSymmetry] = {(identity, None)}
    seen: set[tuple[int, ...]] = set()
    turns: dict[tuple, tuple[str, str] | None] = {}
    for sigma in matches:
        restricted = tuple(sigma[a] for a in active_atoms)
        if restricted in seen:
            continue
        seen.add(restricted)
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
            order = [0] * len(sigma)
            for atom, moved in enumerate(sigma):
                order[moved] = atom
            turned = []
            for i, element in enumerate(frame.elements):
                form = forms_of.get((element.kind, element.atoms))
                target = frame.elements[perm[i]]
                other = forms_of.get((target.kind, target.atoms))
                if form is None or other is None:
                    turned.append(False)
                    continue
                reach = [*target.atoms, *(n for a in target.atoms for n in neighbours[a])]
                key = (slot[id(form)], slot[id(other)], perm[i], tuple(order[a] for a in reach))
                centre = element.kind == "tetrahedral" and target.kind == "tetrahedral"
                alphabet = "RSrs" if centre else "EZ"
                if key not in turns:
                    turns[key] = (
                        _plain_centre_letters(form, other, order, target.atoms[0])
                        if centre
                        else _plain_bond_letters(form, other, order, target.atoms)
                    )
                letters = turns[key]
                if letters is not None and not all(t in alphabet for t in letters):
                    others = [
                        (e.kind, e.atoms)
                        for j, e in enumerate(frame.elements)
                        if j != perm[i] and e.kind in ("tetrahedral", "double_bond")
                    ]
                    if others:
                        letters = _configured_letters(form, other, order, (target.kind, target.atoms), others)
                turned.append(letters is not None and _opposite(letters, alphabet))
            symmetries.add((perm, tuple(turned) if any(turned) else None))
    return tuple(sorted(perms)), tuple(sorted(symmetries, key=lambda s: (s[0], s[1] or ())))


def _slot_key(element: stereo.StereoElement) -> tuple[str, tuple[int, ...]]:
    """What names an element across frames: its kind and atoms, an axis by its ends in ascending order."""

    return element.kind, tuple(sorted(element.atoms)) if element.kind == "axial" else element.atoms


def label_tokens(entry: EntryFrame, label: str) -> list[str]:
    """A supplied label, written against the deposit's drawing, read onto the elements of the entry's frame.

    :raises CodedValueError: ``species_stereo_label_invalid`` when the label does not fit the deposit's drawing or
        names an element the entry's frame does not have.
    """

    drawn_frame = stereo.frame_from_mol(entry.drawn)
    elements = entry.frame.elements
    own = [(e.kind, e.atoms) for e in drawn_frame.elements]
    leading = own == [(e.kind, e.atoms) for e in elements[: len(own)]] and entry.anchor is not None
    tokens = stereo.parse_supplied_label(drawn_frame, label, realizable_on=entry.frame if leading else None)
    if leading:
        return [*tokens, *([stereo.UNKNOWN] * (len(elements) - len(own)))]

    vector = [stereo.UNKNOWN] * len(elements)
    position = {_slot_key(e): i for i, e in enumerate(elements)}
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
            slot = position.get(_slot_key(element))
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
    position = {_slot_key(e): i for i, e in enumerate(frame.elements)}
    markable = set()
    for element in stereo.frame_from_mol(entry.drawn).elements:
        slot = position.get(_slot_key(element), position.get((stereo.PARTIAL_BOND, element.atoms)))
        if slot is not None and not (frame.elements[slot].ring_arms or frame.elements[slot].other_form):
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
