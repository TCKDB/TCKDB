"""The thermodynamic target a species' thermo block states, decided from what the run shows and from its structure.

==========================================  ======================
What the run shows for the species          Target
==========================================  ======================
a rotor scan the statmech uses              ``equilibrium_ensemble``
rotors, none used by the statmech           ``single_conformer``
no rotor and no ring                        ``equilibrium_ensemble``
a ring and no rotor                         ``single_conformer``
==========================================  ======================

The producer's facts (:class:`RotorFacts`) decide the first branch, and the second when they show a rotor scan on a
bond that is not delocalised. The structure decides the rest, and also the second branch when the producer reports no
such scan: its rotor there is a bond :func:`tckdb_schemas.chemistry.rotors.structural_rotor_count` finds.
``RotorFacts(0, 0)`` and ``None`` are the same: the structure decides every branch.
"""

from __future__ import annotations

from dataclasses import dataclass

from rdkit import Chem

from tckdb_schemas.chemistry.rotors import structural_rotor_count
from tckdb_schemas.enums import ThermoTargetKind

__all__ = [
    "BRANCH_RIGID_ACYCLIC",
    "BRANCH_RING",
    "BRANCH_ROTORS_UNUSED",
    "BRANCH_SCAN_USED",
    "ROTOR_TREATMENTS",
    "SOURCE_PRODUCER_FACTS",
    "SOURCE_STRUCTURE",
    "RotorFacts",
    "ThermoTarget",
    "thermo_target_from_structure",
]

BRANCH_SCAN_USED = "rotor scan used by the statmech"
BRANCH_ROTORS_UNUSED = "rotors, none used by the statmech"
BRANCH_RIGID_ACYCLIC = "no rotor and no ring"
BRANCH_RING = "ring and no rotor"

SOURCE_PRODUCER_FACTS = "producer_facts"
SOURCE_STRUCTURE = "structure"

#: Torsion treatments (``TorsionTreatmentKind`` values) that make a torsion a rotor the statmech used. ``rigid_top`` and
#: any treatment that drops the torsion or treats it as a harmonic vibration do not.
ROTOR_TREATMENTS = frozenset({"hindered_rotor", "free_rotor", "hindered_rotor_dos"})


@dataclass(frozen=True)
class RotorFacts:
    """What the producer's run shows about rotors.

    :param rotors_used: Rotors the statmech treats as a rotor (see :data:`ROTOR_TREATMENTS`).
    :param rotor_scans: Succeeded rotor scans the deposit carries for the species. A failed or skipped scan does not
        count: the target must follow from what is deposited, and whether a rotor exists is the structure's call.
    :param delocalised_scans: Of those counted scans, the ones on a bond that is double in one of its resonance
        structures (the CH2 torsions of allyl). They do not decide the second branch; the structure does. A producer
        that knows a scan by the atoms of a geometry counts them with
        :func:`tckdb_schemas.chemistry.delocalised_pivots`.
    :raises ValueError: A count is negative or not an integer, or ``delocalised_scans`` exceeds ``rotor_scans``.
    """

    rotors_used: int
    rotor_scans: int
    delocalised_scans: int = 0

    def __post_init__(self) -> None:
        for name in ("rotors_used", "rotor_scans", "delocalised_scans"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer, not {value!r}")
        if self.delocalised_scans > self.rotor_scans:
            raise ValueError(f"delocalised_scans ({self.delocalised_scans}) exceeds rotor_scans ({self.rotor_scans})")


@dataclass(frozen=True)
class ThermoTarget:
    """The decided target.

    ``kind`` is ``equilibrium_ensemble`` or ``single_conformer``; ``branch`` is one of the ``BRANCH_*`` constants;
    ``source`` is ``producer_facts`` when the producer's rotor facts decided it, ``structure`` when the molecule did.
    """

    kind: str
    branch: str
    source: str


def thermo_target_from_structure(mol_or_smiles: str | Chem.Mol, *, rotor_facts: RotorFacts | None = None) -> ThermoTarget:
    """The target of a species from its structure and, when the producer reports them, its rotor facts.

    :param mol_or_smiles: A SMILES or a molecule; explicit hydrogens are added.
    :param rotor_facts: What the run shows. ``None`` and ``RotorFacts(0, 0)`` leave the structure to decide every branch.
    :raises ValueError: The SMILES does not parse.
    :raises TypeError: ``mol_or_smiles`` is neither a string nor a molecule.
    """
    if isinstance(mol_or_smiles, str):
        parsed = Chem.MolFromSmiles(mol_or_smiles) if mol_or_smiles else None
        if parsed is None:
            raise ValueError(f"SMILES {mol_or_smiles!r} does not parse")
    elif isinstance(mol_or_smiles, Chem.Mol):
        parsed = mol_or_smiles
    else:
        raise TypeError(f"expected a SMILES string or an RDKit molecule, not {type(mol_or_smiles).__name__}")
    facts = rotor_facts or RotorFacts(rotors_used=0, rotor_scans=0)
    ensemble, single = ThermoTargetKind.equilibrium_ensemble.value, ThermoTargetKind.single_conformer.value
    if facts.rotors_used > 0:
        return ThermoTarget(ensemble, BRANCH_SCAN_USED, SOURCE_PRODUCER_FACTS)
    if facts.rotor_scans - facts.delocalised_scans > 0:
        return ThermoTarget(single, BRANCH_ROTORS_UNUSED, SOURCE_PRODUCER_FACTS)
    mol = Chem.AddHs(parsed)
    if structural_rotor_count(mol) > 0:
        return ThermoTarget(single, BRANCH_ROTORS_UNUSED, SOURCE_STRUCTURE)
    if mol.GetRingInfo().NumRings() > 0:
        return ThermoTarget(single, BRANCH_RING, SOURCE_STRUCTURE)
    return ThermoTarget(ensemble, BRANCH_RIGID_ACYCLIC, SOURCE_STRUCTURE)
