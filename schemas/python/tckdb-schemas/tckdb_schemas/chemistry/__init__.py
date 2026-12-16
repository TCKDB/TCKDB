"""Chemistry rules shared by the server and its producers; needs RDKit (``pip install "tckdb-schemas[chem]"``)."""

try:
    import rdkit  # noqa: F401
except ImportError as error:
    raise ImportError(
        "tckdb_schemas.chemistry needs RDKit; install it with the extra: pip install 'tckdb-schemas[chem]'"
    ) from error

from tckdb_schemas.chemistry.constitution import constitution_mol
from tckdb_schemas.chemistry.isotopes import normalize_isotope, validate_isotope
from tckdb_schemas.chemistry.resonance import resonance_forms
from tckdb_schemas.chemistry.rotors import resonance_multiple_bonds, structural_rotor_bonds, structural_rotor_count
from tckdb_schemas.chemistry.scan_bonds import delocalised_pivots, geometry_atom_map
from tckdb_schemas.chemistry.smiles_reading import (
    acceptor_hydrogen_loss,
    hydrogen_donor_charges,
    mol_from_smiles,
    refuse_dative_acceptor_hydrogen_change,
)
from tckdb_schemas.chemistry.species_identity import (
    ELECTRON_IDENTITY_KEY,
    drawn_identity_mol_from_smiles,
    identity_constitution,
    identity_key_of_smiles,
    skeleton_identity_key,
    strip_isotopes,
)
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
    "ELECTRON_IDENTITY_KEY",
    "BRANCH_RIGID_ACYCLIC",
    "BRANCH_RING",
    "BRANCH_ROTORS_UNUSED",
    "BRANCH_SCAN_USED",
    "ROTOR_TREATMENTS",
    "SOURCE_PRODUCER_FACTS",
    "SOURCE_STRUCTURE",
    "RotorFacts",
    "ThermoTarget",
    "acceptor_hydrogen_loss",
    "constitution_mol",
    "delocalised_pivots",
    "drawn_identity_mol_from_smiles",
    "geometry_atom_map",
    "hydrogen_donor_charges",
    "identity_constitution",
    "identity_key_of_smiles",
    "mol_from_smiles",
    "normalize_isotope",
    "refuse_dative_acceptor_hydrogen_change",
    "resonance_forms",
    "resonance_multiple_bonds",
    "skeleton_identity_key",
    "strip_isotopes",
    "structural_rotor_bonds",
    "structural_rotor_count",
    "thermo_target_from_structure",
    "validate_isotope",
]
