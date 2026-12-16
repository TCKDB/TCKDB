"""The thermodynamic target an ARC species' thermo block states.

The rule is :func:`tckdb_schemas.chemistry.thermo_target_from_structure`, shared with the server and the adapters; this
module reads its facts (rotors the statmech uses, rotor scans of the run, and which of those scans turn a delocalised
bond) from an upload payload and names the conformer a ``single_conformer`` target cites. A scan's pivot atoms are
matched to the species' molecular graph by :func:`tckdb_schemas.chemistry.delocalised_pivots`.
"""

from __future__ import annotations

from typing import Any

from tckdb_schemas.chemistry import (
    BRANCH_RIGID_ACYCLIC,
    BRANCH_RING,
    BRANCH_ROTORS_UNUSED,
    BRANCH_SCAN_USED,
    ROTOR_TREATMENTS,
    RotorFacts,
    delocalised_pivots,
    structural_rotor_count,
    thermo_target_from_structure,
)

__all__ = [
    "BRANCH_RIGID_ACYCLIC",
    "BRANCH_RING",
    "BRANCH_ROTORS_UNUSED",
    "BRANCH_SCAN_USED",
    "ROTOR_TREATMENTS",
    "Undecided",
    "arc_thermo_target",
    "conformer_key",
    "delocalised_scan_count",
    "species_thermo_target",
    "structural_rotor_count",
]


class Undecided(ValueError):
    """A species payload does not carry enough to state a target."""


def arc_thermo_target(
    smiles: str, *, rotors_used: int, rotor_scans: int, delocalised_scans: int = 0
) -> tuple[str, str]:
    """The branch a species falls in and the target kind it gives.

    :param smiles: The species' SMILES.
    :param rotors_used: Rotors the statmech treats as a rotor (``ROTOR_TREATMENTS``).
    :param rotor_scans: Succeeded rotor scans the deposit carries for the species (see ``RotorFacts``).
    :param delocalised_scans: Of those scans, the ones on a delocalised bond (see ``RotorFacts``).
    :returns: ``(branch, kind)``; ``kind`` is ``equilibrium_ensemble`` or ``single_conformer``.
    :raises ValueError: The SMILES does not parse.
    """
    decided = thermo_target_from_structure(
        smiles, rotor_facts=RotorFacts(rotors_used, rotor_scans, delocalised_scans)
    )
    return decided.branch, decided.kind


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


def _scan_pivots(scan: dict[str, Any]) -> list[tuple[int, int]]:
    """The two central atoms (1-based) of each dihedral a scan turns; empty when it records none."""
    coordinates = (scan.get("scan_result") or {}).get("coordinates") or []
    pivots = [
        (c["atom2_index"], c["atom3_index"])
        for c in coordinates
        if c.get("coordinate_kind", "dihedral") == "dihedral"
        and isinstance(c.get("atom2_index"), int)
        and isinstance(c.get("atom3_index"), int)
    ]
    return pivots if len(pivots) == len(coordinates) else []


def delocalised_scan_count(species: dict[str, Any]) -> int:
    """How many of a species' rotor scans turn a delocalised bond, such as a CH2 torsion of allyl.

    A scan counts when every pivot bond it turns is one TCKDB's rotor rule treats as delocalised
    (:func:`tckdb_schemas.chemistry.delocalised_pivots`), read on the geometry the scan names. A scan that records no
    pivots, names no geometry of the species, or whose geometry does not match the species' graph does not count.
    """
    smiles = species["species_entry"].get("smiles") or ""
    geometries = {
        (c.get("geometry") or {}).get("key"): (c.get("geometry") or {}).get("xyz_text")
        for c in species.get("conformers") or []
    }
    count = 0
    for scan in (c for c in species.get("calculations") or [] if c.get("type") == "scan"):
        pivots = _scan_pivots(scan)
        xyz_text = geometries.get(scan.get("geometry_key"))
        if not pivots or not xyz_text:
            continue
        flags = delocalised_pivots(smiles, xyz_text, pivots)
        if flags and all(flags):
            count += 1
    return count


def species_thermo_target(species: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The branch and the ``thermodynamic_target`` of one species block of an upload payload.

    Rotors the statmech uses are its ``torsions`` treated as a rotor
    (``ROTOR_TREATMENTS``); rotor scans are the species' ``scan`` calculations, which are the succeeded ones, and the
    delocalised ones are those :func:`delocalised_scan_count` finds.

    :returns: ``(branch, target)``; a ``single_conformer`` target names its conformer.
    :raises ValueError: The SMILES does not parse, or no conformer can be named (:class:`Undecided`).
    """
    statmech = species.get("statmech") or {}
    used = [t for t in statmech.get("torsions") or [] if t.get("treatment_kind") in ROTOR_TREATMENTS]
    scans = [c for c in species.get("calculations") or [] if c.get("type") == "scan"]
    branch, kind = arc_thermo_target(
        species["species_entry"].get("smiles") or "",
        rotors_used=len(used),
        rotor_scans=len(scans),
        delocalised_scans=delocalised_scan_count(species),
    )
    target: dict[str, Any] = {"kind": kind}
    if kind == "single_conformer":
        target["conformer_key"] = conformer_key(species)
    return branch, target
