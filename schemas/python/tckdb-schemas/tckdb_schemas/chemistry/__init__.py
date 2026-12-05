"""Chemistry rules shared by the server and its producers; needs RDKit (``pip install "tckdb-schemas[chem]"``)."""

try:
    import rdkit  # noqa: F401
except ImportError as error:
    raise ImportError(
        "tckdb_schemas.chemistry needs RDKit; install it with the extra: pip install 'tckdb-schemas[chem]'"
    ) from error

from tckdb_schemas.chemistry.resonance import resonance_forms
from tckdb_schemas.chemistry.rotors import structural_rotor_count
from tckdb_schemas.chemistry.thermo_target import (
    BRANCH_RIGID_ACYCLIC,
    BRANCH_RING,
    BRANCH_ROTORS_UNUSED,
    BRANCH_SCAN_USED,
    ROTOR_TREATMENTS,
    SOURCE_PRODUCER_FACTS,
    SOURCE_STRUCTURE,
    RotorFacts,
    ThermoTarget,
    thermo_target_from_structure,
)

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
    "resonance_forms",
    "structural_rotor_count",
    "thermo_target_from_structure",
]
