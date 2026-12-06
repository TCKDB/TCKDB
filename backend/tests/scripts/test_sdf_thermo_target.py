"""The thermodynamic target the SDF adapter states, read from the block's modes and structure."""

from __future__ import annotations

import pytest

from scripts.parse_sdf_to_bundle import _build_species, _parse_sdf_mol, sdf_to_bundle

RIGID_MODES = "IdealGasTranslation(mass=(46.04, 'amu')), NonlinearRotor(inertia=([1, 2, 3], 'amu*angstrom^2'), symmetry=1)"
HINDERED_MODES = RIGID_MODES + ", HinderedRotor(inertia=(1.2, 'amu*angstrom^2'), symmetry=3, fourier=([[0.1]], 'kJ/mol'))"
FREE_MODES = RIGID_MODES + ", FreeRotor(inertia=(1.2, 'amu*angstrom^2'), symmetry=3)"


def _mol(smiles: str, modes: str | None, *, geometry: bool = True) -> dict:
    return {
        "smiles": smiles, "multiplicity": 1, "type": "r1h",
        "xyz_text": "1\n\nH 0 0 0" if geometry else None, "natoms": 1,
        "lot_method": "wb97xd", "lot_basis": "def2tzvp",
        "E_elec_kJmol": None, "E0_kJmol": None, "H298_kJmol": -10.0,
        "S298_value": 200.0, "S298_units": "J/(mol*K)", "Tmin_value": 100.0, "Tmax_value": 5000.0,
        "thermo_class": "NASA", "polynomials": None, "frequencies_cm1": None, "modes": modes,
        "ZPE_kJmol": None, "frequency_value": None, "ts_imag_freq_cm1": None,
    }


def _target(smiles: str, modes: str | None, **kwargs) -> dict:
    return _build_species(_mol(smiles, modes, **kwargs), "s", "formation_298k")["thermo"]["thermodynamic_target"]


@pytest.mark.parametrize("modes", [HINDERED_MODES, FREE_MODES])
def test_a_rotor_mode_gives_the_equilibrium_ensemble(modes):
    assert _target("CCO", modes) == {"kind": "equilibrium_ensemble"}


@pytest.mark.parametrize("smiles", ["CCO", "C[CH]C", "C1CC1"])
def test_no_rotor_mode_and_a_rotatable_bond_or_ring_gives_the_single_conformer(smiles):
    assert _target(smiles, RIGID_MODES) == {"kind": "single_conformer", "conformer_key": "s-conf"}


@pytest.mark.parametrize("smiles", ["Cl", "[H][H]", "C", "[CH2]C=C"])
def test_no_rotor_mode_no_rotatable_bond_and_no_ring_gives_the_equilibrium_ensemble(smiles):
    assert _target(smiles, RIGID_MODES) == {"kind": "equilibrium_ensemble"}


def test_having_a_geometry_does_not_decide_the_target():
    assert _target("C", None, geometry=True) == _target("C", None, geometry=False) == {"kind": "equilibrium_ensemble"}


def test_a_single_conformer_with_no_geometry_to_name_states_no_target():
    built = _build_species(_mol("CCO", RIGID_MODES, geometry=False), "s", "formation_298k")
    assert "thermodynamic_target" not in built["thermo"]


def test_the_modes_property_of_a_block_is_read():
    block = "\n".join(["mol", "", "", "  0  0  0  0  0  0  0  0  0  0999 V2000", "M  END",
                       ">  <rmg_smiles>  (1) ", "CCO", "", ">  <modes>  (1) ", HINDERED_MODES, "", "$$$$"])
    assert _parse_sdf_mol(block)["modes"] == HINDERED_MODES


def test_a_recorded_reaction_states_the_target_of_each_species():
    bundle = sdf_to_bundle("kfir_rxn_2", enthalpy_reference_kind="formation_298k")
    stated = {
        species["species_entry"]["smiles"]: species["thermo"]["thermodynamic_target"]
        for species in bundle["species"]
        if "thermo" in species
    }
    assert stated == {
        "N": {"kind": "equilibrium_ensemble"},
        "[NH2]": {"kind": "equilibrium_ensemble"},
        "[N]=c1onno1": {"kind": "single_conformer", "conformer_key": "sp2-conf"},
        "N=c1onno1": {"kind": "single_conformer", "conformer_key": "sp3-conf"},
    }
