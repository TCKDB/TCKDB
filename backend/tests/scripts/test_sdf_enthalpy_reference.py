"""SDF adapters require a depositor declaration, independently of software labels.

A contradiction is refused by the same shared rule
(``tckdb_schemas.enthalpy_reference.enthalpy_reference_error``) the server
and the Python client enforce, not a bespoke check with its own wording --
see ``docs/guides/depositing_a_thermo_record.md``.
"""

import pytest

from scripts.parse_sdf_to_bundle import sdf_to_bundle


def test_sdf_states_no_reference_unless_the_adapter_declares_one():
    bundle = sdf_to_bundle("rxn_146", enthalpy_reference_kind=None)
    thermos = [species["thermo"] for species in bundle["species"] if "thermo" in species]
    assert thermos
    assert all(thermo["enthalpy_reference_kind"] is None for thermo in thermos)


def test_sdf_refuses_a_reference_other_than_formation_298k():
    with pytest.raises(ValueError, match="enthalpy_quantity_not_storable_here"):
        sdf_to_bundle("rxn_146", enthalpy_reference_kind="absolute_quantum_enthalpy")


def test_sdf_emits_configured_reference():
    bundle = sdf_to_bundle("rxn_146", enthalpy_reference_kind="formation_298k")
    thermos = [species["thermo"] for species in bundle["species"] if "thermo" in species]
    assert thermos
    assert all(thermo["enthalpy_reference_kind"] == "formation_298k" for thermo in thermos)
