"""The thermodynamic target an ARC species' thermo block states.

==========================================  ======================
What the run shows for the species          Target
==========================================  ======================
a rotor scan the statmech uses              ``equilibrium_ensemble``
rotors, none used by the statmech           ``single_conformer``
no rotor and no ring                        ``equilibrium_ensemble``
a ring and no rotor                         ``single_conformer``
==========================================  ======================

A rotor is a rotor scan of the run, or a single bond outside any ring whose
two atoms each carry another atom and are not linear centres, and that is not
delocalised. A bond is delocalised when an unpaired electron or a net ionic
charge is spread across it (allyl, pentadienyl, benzyl, vinoxy, an enolate, an
allyl cation), or when it is an ylide or 1,3-dipole bond, a cation bonded to an
anion in a form with the fewest charges (the N-CH2 of an azomethine ylide, the
N-O of a nitro group). Nothing else removes a rotor: conjugation in a neutral
closed-shell molecule leaves one, drawn neutral (butadiene, an amide) or with
charges (the vinyl-C bond of a Criegee intermediate). This differs from ARC,
which scans a bond that is single in *any* resonance form, so it scans both CH2
torsions of allyl, where a delocalised radical or ion has none here, and the
N-CH2 bond of an ylide, which this rule leaves out.

A radical or an ion reads the forms :func:`app.chemistry.resonance.resonance_forms` enumerates, which
move an unpaired electron, an anion's charge or a cation's along an alternating bond (RDKit's
``ResonanceMolSupplier`` returns allyl as one structure); only those with the fewest formal charges
count, and a zwitterion's own anion-cation pairs stay where one form puts them, so only the unpaired electron
and the net charge move. A neutral closed-shell molecule is read from one form: the one written, or the neutral form
when it is written with charges and one exists (formamide is one rotor written ``NC=O`` or
``[NH2+]=C[O-]``). A Criegee intermediate has no neutral form, so it is read as written, and a remote radical or
ion beside it changes nothing. The form is the one written when it has the fewest charges, unless another pairs
its charges without a carbon (a nitro group's N-O) and the written one pairs a carbanion.
A system too large to enumerate is read as written, with a narrower guard for a radical or an ion: a bond
from a radical centre, an anion or a carbon cation (not one of a zwitterion's own pair) to an atom of a double
bond (C=C, C=N, C=O) or an aromatic ring is not a rotor, and nothing else is reconsidered. In that fallback the
answer can depend on the drawing: a capped radical with a formamide group counts one rotor more drawn neutral (``NC=O``) than
drawn as a zwitterion (``[NH+]=C[O-]``).
"""

from __future__ import annotations

from typing import Any

from rdkit import Chem

from app.chemistry.resonance import resonance_forms

__all__ = [
    "BRANCH_RIGID_ACYCLIC",
    "BRANCH_RING",
    "BRANCH_ROTORS_UNUSED",
    "BRANCH_SCAN_USED",
    "ROTOR_TREATMENTS",
    "Undecided",
    "arc_thermo_target",
    "conformer_key",
    "species_thermo_target",
    "structural_rotor_count",
]

BRANCH_SCAN_USED = "rotor scan used by the statmech"
BRANCH_ROTORS_UNUSED = "rotors, none used by the statmech"
BRANCH_RIGID_ACYCLIC = "no rotor and no ring"
BRANCH_RING = "ring and no rotor"

ROTOR_TREATMENTS = frozenset({"hindered_rotor", "free_rotor"})


class Undecided(ValueError):
    """A species payload does not carry enough to state a target."""


def _is_linear_centre(atom: Chem.Atom) -> bool:
    orders = [bond.GetBondTypeAsDouble() for bond in atom.GetBonds()]
    return 3.0 in orders or orders.count(2.0) >= 2


def _is_pi_atom(atom: Chem.Atom) -> bool:
    """Whether the atom is aromatic or an atom of a double bond."""
    return atom.GetIsAromatic() or any(bond.GetBondType() == Chem.BondType.DOUBLE for bond in atom.GetBonds())


def _is_delocalising(mol: Chem.Mol) -> bool:
    """Whether the species carries an unpaired electron or a net charge, which resonance can spread over bonds."""
    return Chem.GetFormalCharge(mol) != 0 or any(atom.GetNumRadicalElectrons() > 0 for atom in mol.GetAtoms())


def _zwitterion_atoms(form: Chem.Mol) -> frozenset[int]:
    """The atoms of the form's own charge separation: each anion with a bonded cation that no other anion has."""
    taken: set[int] = set()
    paired: set[int] = set()
    for atom in form.GetAtoms():
        if atom.GetFormalCharge() >= 0:
            continue
        for other in atom.GetNeighbors():
            if other.GetFormalCharge() > 0 and other.GetIdx() not in taken:
                taken.add(other.GetIdx())
                paired.update((atom.GetIdx(), other.GetIdx()))
                break
    return frozenset(paired)


def _is_delocalisable_centre(atom: Chem.Atom, own: frozenset[int]) -> bool:
    """A radical centre, an anion or a carbon cation outside the molecule's own charge separation."""
    if atom.GetNumRadicalElectrons() > 0:
        return True
    if atom.GetIdx() in own:
        return False
    charge = atom.GetFormalCharge()
    return charge < 0 or (charge > 0 and atom.GetSymbol() == "C")


def _centre_beside_pi(bond: Chem.Bond, own: frozenset[int]) -> bool:
    """Whether the bond joins a radical centre, anion or carbon cation to an atom of a double bond or an aromatic ring."""
    begin, end = bond.GetBeginAtom(), bond.GetEndAtom()
    return any(
        _is_delocalisable_centre(centre, own) and _is_pi_atom(other) for centre, other in ((begin, end), (end, begin))
    )


def _formal_charge(form: Chem.Mol) -> int:
    return sum(abs(atom.GetFormalCharge()) for atom in form.GetAtoms())


def _is_ylide_bond(bond: Chem.Bond) -> bool:
    """Whether the bond joins a cation to an anion."""
    return bond.GetBeginAtom().GetFormalCharge() * bond.GetEndAtom().GetFormalCharge() < 0


def _ylide_bonds(forms: list[Chem.Mol]) -> frozenset[frozenset[int]]:
    """The atom pairs bonded with a cation on one end and an anion on the other in any of ``forms``."""
    return frozenset(
        frozenset((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        for form in forms
        for bond in form.GetBonds()
        if _is_ylide_bond(bond)
    )


def _representative(mol: Chem.Mol, kept: list[Chem.Mol], fewest: int) -> Chem.Mol:
    """The form a zwitterion's own charge separation is read from: the one written when it has the fewest charges.

    A form whose charge pairs avoid carbon (the O-N of a nitro group, the O-O of a Criegee intermediate) is preferred
    to one that pairs a carbanion with a cation, which the same molecule also draws. A form whose charges are not
    bonded to each other (no pair at all) is skipped, written or not; when no form qualifies the first candidate is used.
    """
    candidates = ([mol] if _formal_charge(mol) == fewest else []) + kept
    for form in candidates:
        pairs = _zwitterion_atoms(form)
        if pairs and all(form.GetAtomWithIdx(i).GetSymbol() != "C" for i in pairs):
            return form
    return candidates[0]


def _bonds_of(forms: list[Chem.Mol]) -> tuple[frozenset[frozenset[int]], frozenset[int]]:
    """The atom pairs joined by a double or triple bond, and the linear centres, in any of ``forms``."""
    multiple = frozenset(
        frozenset((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        for form in forms
        for bond in form.GetBonds()
        if bond.GetBondTypeAsDouble() >= 2.0
    )
    linear = frozenset(atom.GetIdx() for form in forms for atom in form.GetAtoms() if _is_linear_centre(atom))
    return multiple, linear


def _bonding(mol: Chem.Mol) -> tuple[frozenset[frozenset[int]], frozenset[int]] | None:
    """The bonds that count as double and the linear centres, or ``None`` to read the molecule as written.

    A radical or an ion reads the resonance forms with the fewest charges that leave the charges of its own charge
    separation (a zwitterion's pairs) where one form puts them, so only the unpaired electron and the net charge move.
    A neutral closed-shell molecule reads one form: the one written when no form has fewer charges, else the first
    that does.
    """
    delocalising = _is_delocalising(mol)
    if not delocalising and _formal_charge(mol) == 0:
        return _bonds_of([mol])
    forms, capped = resonance_forms(mol)
    if capped:
        return None
    fewest = min(_formal_charge(form) for form in forms)
    kept = [form for form in forms if _formal_charge(form) == fewest]
    chosen = _representative(mol, kept, fewest)
    if not delocalising:
        multiple, linear = _bonds_of([chosen])
        return multiple | _ylide_bonds(kept), linear
    own = _zwitterion_atoms(chosen)
    fixed = [(i, chosen.GetAtomWithIdx(i).GetFormalCharge()) for i in own]
    moved = [form for form in kept if all(form.GetAtomWithIdx(i).GetFormalCharge() == q for i, q in fixed)]
    multiple, linear = _bonds_of(moved)
    return multiple | _ylide_bonds(moved), linear


def structural_rotor_count(mol: Chem.Mol) -> int:
    """Rotatable single bonds outside any ring.

    A bond counts when its two atoms each carry another atom and are not linear centres, and it is neither
    delocalised nor an ylide bond. Delocalised: an unpaired electron or a net charge spread over it makes it double in
    some resonance form with the fewest charges (allyl, pentadienyl, benzyl, a radical centre next to C=O or C=N, an
    enolate, an allyl cation); a zwitterion's own anion-cation pairs stay where one form puts them. Ylide bond: a
    cation bonded to an anion in a form with the fewest charges (the N-CH2 of an azomethine ylide, the N-O of a nitro
    group). Nothing else removes a bond: a neutral closed-shell molecule is read from one form (the written one, or the
    neutral form when it is written with charges and one exists), so butadiene, an amide and a Criegee intermediate
    keep their conjugated single bonds. A phosphorus or sulfur ylide (``[P+]-[CH2-]``, ``[S+]-[CH2-]``) loses its P-C
    or S-C bond, which keeps the count the same drawn charged or as P=C; that is a convention, not a claim that the bond
    does not turn.

    A molecule with too many forms to enumerate is read as written. It loses a bond that is not single, a bond that
    joins a cation to an anion, and, if it is a radical or an ion, a bond from a radical centre, an anion or a carbon
    cation (not one of a zwitterion's own pair) to an atom of a double bond or an aromatic ring.

    :param mol: A molecule with explicit hydrogens.
    """
    bonding = _bonding(mol)
    guard = _is_delocalising(mol)
    own = _zwitterion_atoms(mol)
    count = 0
    for bond in mol.GetBonds():
        if bond.IsInRing():
            continue
        begin, end = bond.GetBeginAtom(), bond.GetEndAtom()
        if bonding is None:
            if bond.GetBondType() != Chem.BondType.SINGLE or (guard and _centre_beside_pi(bond, own)):
                continue
            if _is_ylide_bond(bond):
                continue
            centre = _is_linear_centre
        else:
            multiple, linear = bonding
            if frozenset((begin.GetIdx(), end.GetIdx())) in multiple:
                continue

            def centre(atom: Chem.Atom, linear: frozenset[int] = linear) -> bool:
                return atom.GetIdx() in linear

        if all(atom.GetDegree() >= 2 and not centre(atom) for atom in (begin, end)):
            count += 1
    return count


def arc_thermo_target(smiles: str, *, rotors_used: int, rotor_scans: int) -> tuple[str, str]:
    """The branch a species falls in and the target kind it gives.

    :param smiles: The species' SMILES.
    :param rotors_used: Rotors the statmech treats as hindered or free rotors.
    :param rotor_scans: Rotor scans the run holds for the species.
    :returns: ``(branch, kind)``; ``kind`` is ``equilibrium_ensemble`` or ``single_conformer``.
    :raises ValueError: The SMILES does not parse.
    """
    parsed = Chem.MolFromSmiles(smiles) if smiles else None
    if parsed is None:
        raise ValueError(f"SMILES {smiles!r} does not parse")
    mol = Chem.AddHs(parsed)
    if rotors_used > 0:
        return BRANCH_SCAN_USED, "equilibrium_ensemble"
    if rotor_scans > 0 or structural_rotor_count(mol) > 0:
        return BRANCH_ROTORS_UNUSED, "single_conformer"
    if mol.GetRingInfo().NumRings() > 0:
        return BRANCH_RING, "single_conformer"
    return BRANCH_RIGID_ACYCLIC, "equilibrium_ensemble"


def conformer_key(species: dict[str, Any]) -> str:
    """The conformer a species' thermo uses: the only one, or the one whose optimisation it cites.

    :param species: A species block of an upload payload.
    :raises Undecided: No conformer, or several and no single one cited.
    """
    conformers = species.get("conformers") or []
    if len(conformers) == 1:
        return conformers[0]["key"]
    cited = {
        link["calculation_key"]
        for block in (species.get("thermo") or {}, species.get("statmech") or {})
        for link in block.get("source_calculations") or []
        if link.get("role") == "opt"
    }
    matches = [c["key"] for c in conformers if (c.get("calculation") or {}).get("key") in cited]
    if len(matches) != 1:
        raise Undecided(f"{len(conformers)} conformers and no single one the thermo cites")
    return matches[0]


def species_thermo_target(species: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The branch and the ``thermodynamic_target`` of one species block of an upload payload.

    Rotors the statmech uses are its ``torsions`` treated as hindered or free
    rotors; rotor scans are the species' ``scan`` calculations.

    :returns: ``(branch, target)``; a ``single_conformer`` target names its conformer.
    :raises ValueError: The SMILES does not parse, or no conformer can be named (:class:`Undecided`).
    """
    statmech = species.get("statmech") or {}
    used = [t for t in statmech.get("torsions") or [] if t.get("treatment_kind") in ROTOR_TREATMENTS]
    scans = [c for c in species.get("calculations") or [] if c.get("type") == "scan"]
    branch, kind = arc_thermo_target(
        species["species_entry"].get("smiles") or "", rotors_used=len(used), rotor_scans=len(scans)
    )
    target: dict[str, Any] = {"kind": kind}
    if kind == "single_conformer":
        target["conformer_key"] = conformer_key(species)
    return branch, target
