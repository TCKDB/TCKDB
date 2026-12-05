"""The thermodynamic target a species' thermo block states, decided from what the run shows and from its structure.

==========================================  ======================
What the run shows for the species          Target
==========================================  ======================
a rotor scan the statmech uses              ``equilibrium_ensemble``
rotors, none used by the statmech           ``single_conformer``
no rotor and no ring                        ``equilibrium_ensemble``
a ring and no rotor                         ``single_conformer``
==========================================  ======================

The rotors of the second branch are the producer's rotor scans when it reports them, else
:func:`tckdb_schemas.chemistry.rotors.structural_rotor_count`. The producer's facts decide the first two branches; the
structure decides the rest.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from rdkit import Chem

from tckdb_schemas.chemistry.rotors import structural_rotor_count
from tckdb_schemas.enums import ThermoTargetKind

__all__ = [
    "BRANCH_RIGID_ACYCLIC",
    "BRANCH_RING",
    "BRANCH_ROTORS_UNUSED",
    "BRANCH_SCAN_USED",
    "SOURCE_ARC_FACTS",
    "SOURCE_STRUCTURE",
    "RotorFacts",
    "ThermoTarget",
    "thermo_target_from_structure",
]

BRANCH_SCAN_USED = "rotor scan used by the statmech"
BRANCH_ROTORS_UNUSED = "rotors, none used by the statmech"
BRANCH_RIGID_ACYCLIC = "no rotor and no ring"
BRANCH_RING = "ring and no rotor"

SOURCE_ARC_FACTS = "arc_facts"
SOURCE_STRUCTURE = "structure"


class RotorFacts(NamedTuple):
    """What the producer's run shows about rotors."""

    rotors_used: int
    """Rotors the statmech treats as hindered or free rotors."""
    rotor_scans: int
    """Rotor scans the run holds for the species."""


@dataclass(frozen=True)
class ThermoTarget:
    """The decided target.

    ``kind`` is ``equilibrium_ensemble`` or ``single_conformer``; ``branch`` is one of the ``BRANCH_*`` constants;
    ``source`` is ``arc_facts`` when the producer's rotor facts decided it, ``structure`` when the molecule did.
    """

    kind: str
    branch: str
    source: str


def thermo_target_from_structure(mol_or_smiles: str | Chem.Mol, *, rotor_facts: RotorFacts | None = None) -> ThermoTarget:
    """The target of a species from its structure and, when the producer reports them, its rotor facts.

    :param mol_or_smiles: A SMILES or a molecule; explicit hydrogens are added.
    :param rotor_facts: What the run shows. ``None`` leaves the structure to decide every branch.
    :raises ValueError: The SMILES does not parse.
    """
    if isinstance(mol_or_smiles, str):
        parsed = Chem.MolFromSmiles(mol_or_smiles) if mol_or_smiles else None
        if parsed is None:
            raise ValueError(f"SMILES {mol_or_smiles!r} does not parse")
    else:
        parsed = mol_or_smiles
    facts = rotor_facts or RotorFacts(rotors_used=0, rotor_scans=0)
    ensemble, single = ThermoTargetKind.equilibrium_ensemble.value, ThermoTargetKind.single_conformer.value
    if facts.rotors_used > 0:
        return ThermoTarget(ensemble, BRANCH_SCAN_USED, SOURCE_ARC_FACTS)
    if facts.rotor_scans > 0:
        return ThermoTarget(single, BRANCH_ROTORS_UNUSED, SOURCE_ARC_FACTS)
    mol = Chem.AddHs(parsed)
    if structural_rotor_count(mol) > 0:
        return ThermoTarget(single, BRANCH_ROTORS_UNUSED, SOURCE_STRUCTURE)
    if mol.GetRingInfo().NumRings() > 0:
        return ThermoTarget(single, BRANCH_RING, SOURCE_STRUCTURE)
    return ThermoTarget(ensemble, BRANCH_RIGID_ACYCLIC, SOURCE_STRUCTURE)
