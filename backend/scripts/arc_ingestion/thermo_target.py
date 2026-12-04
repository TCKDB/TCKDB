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
two atoms each carry another atom and are not linear centres, and that has no
double-bond character in any resonance form of the species. The answer is the
same for every way the species is written: ``C=C[CH]C=C`` and ``[CH2]C=CC=C`` both
give no rotor.

The forms are the ones :func:`app.chemistry.resonance.resonance_forms` enumerates, which
moves an unpaired electron, an anion's charge or a cation's along an alternating bond (RDKit's
``ResonanceMolSupplier`` returns allyl as one structure). A charge-separated form of a
neutral closed-shell molecule is not reached, so a conjugated closed-shell bond
(butadiene, biphenyl) stays a rotor. A system too large to enumerate is read as written.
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


def _multiple_in_some_form(mol: Chem.Mol) -> frozenset[frozenset[int]]:
    """The atom pairs joined by a double or triple bond in at least one resonance form of the molecule."""
    forms, _capped = resonance_forms(mol)
    return frozenset(
        frozenset((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        for form in forms
        for bond in form.GetBonds()
        if bond.GetBondTypeAsDouble() >= 2.0
    )


def structural_rotor_count(mol: Chem.Mol) -> int:
    """Rotatable single bonds outside any ring.

    A bond counts when its two atoms each carry another atom and are not linear
    centres, unless it is a double bond in some resonance form of the molecule
    (allyl, pentadienyl, benzyl, a radical centre next to C=O or C=N).

    :param mol: A molecule with explicit hydrogens.
    """
    multiple = _multiple_in_some_form(mol)
    count = 0
    for bond in mol.GetBonds():
        pair = frozenset((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        if bond.GetBondType() != Chem.BondType.SINGLE or bond.IsInRing() or pair in multiple:
            continue
        ends = (bond.GetBeginAtom(), bond.GetEndAtom())
        if all(atom.GetDegree() >= 2 and not _is_linear_centre(atom) for atom in ends):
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
