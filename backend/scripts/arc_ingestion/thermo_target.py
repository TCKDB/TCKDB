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
delocalised: a bond stops being a rotor only when an unpaired electron or a net
ionic charge is spread across it (allyl, pentadienyl, benzyl, vinoxy, an enolate,
an allyl cation), and conjugation in a neutral closed-shell molecule never removes
one, drawn neutral (butadiene, an amide) or with charges (a Criegee intermediate, a
nitro group). This differs from ARC, which scans a bond that is single in *any*
resonance form, so it scans both CH2 torsions of allyl, where a delocalised
radical or ion has none here.

A radical or an ion reads the forms :func:`app.chemistry.resonance.resonance_forms` enumerates, which
move an unpaired electron, an anion's charge or a cation's along an alternating bond (RDKit's
``ResonanceMolSupplier`` returns allyl as one structure); only those with the fewest formal charges
count. A neutral closed-shell molecule is read from one form: the one written, or the neutral form
when it is written with charges and one exists (formamide is one rotor written ``NC=O`` or
``[NH2+]=C[O-]``). A Criegee intermediate has no neutral form, so it is read as written.
A system too large to enumerate is read as written, with a narrower guard for a radical or an ion: a bond
from a radical centre, an anion or a carbon cation to an atom of a double bond (C=C, C=N, C=O) or an
aromatic ring is not a rotor, and nothing else is reconsidered. In that fallback the answer can depend on
the drawing: a capped radical with a formamide group counts one rotor more drawn neutral (``NC=O``) than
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


def _is_delocalisable_centre(atom: Chem.Atom) -> bool:
    """A radical centre, an anion or a carbon cation: what :func:`resonance_forms` moves."""
    charge = atom.GetFormalCharge()
    return atom.GetNumRadicalElectrons() > 0 or charge < 0 or (charge > 0 and atom.GetSymbol() == "C")


def _centre_beside_pi(bond: Chem.Bond) -> bool:
    """Whether the bond joins a radical centre, anion or carbon cation to an atom of a double bond or an aromatic ring."""
    begin, end = bond.GetBeginAtom(), bond.GetEndAtom()
    return any(
        _is_delocalisable_centre(centre) and _is_pi_atom(other) for centre, other in ((begin, end), (end, begin))
    )


def _formal_charge(form: Chem.Mol) -> int:
    return sum(abs(atom.GetFormalCharge()) for atom in form.GetAtoms())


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

    A radical or an ion reads every resonance form with the fewest charges. A neutral closed-shell molecule reads one
    form: the one written when no form has fewer charges, else the first that does.
    """
    delocalising = _is_delocalising(mol)
    if not delocalising and _formal_charge(mol) == 0:
        return _bonds_of([mol])
    forms, capped = resonance_forms(mol)
    if capped:
        return None
    fewest = min(_formal_charge(form) for form in forms)
    kept = [form for form in forms if _formal_charge(form) == fewest]
    if delocalising:
        return _bonds_of(kept)
    return _bonds_of([mol] if _formal_charge(mol) == fewest else kept[:1])


def structural_rotor_count(mol: Chem.Mol) -> int:
    """Rotatable single bonds outside any ring.

    A bond counts when its two atoms each carry another atom and are not linear centres, and it is not
    delocalised: an unpaired electron or a net charge spread over it makes it a double bond in some resonance form
    (allyl, pentadienyl, benzyl, a radical centre next to C=O or C=N, an enolate). A neutral closed-shell molecule
    has no such bond, however it is drawn. A molecule with too many forms to enumerate is read as written, and a
    radical or ion loses only the bonds that join a radical centre, anion or carbon cation to an atom of a double
    bond or an aromatic ring.

    :param mol: A molecule with explicit hydrogens.
    """
    bonding = _bonding(mol)
    guard = _is_delocalising(mol)
    count = 0
    for bond in mol.GetBonds():
        if bond.IsInRing():
            continue
        begin, end = bond.GetBeginAtom(), bond.GetEndAtom()
        if bonding is None:
            if bond.GetBondType() != Chem.BondType.SINGLE or (guard and _centre_beside_pi(bond)):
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
