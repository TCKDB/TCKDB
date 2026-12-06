"""Builders refuse undeclared enthalpy before any HTTP request."""

import pytest

from tckdb_client.builders.thermo import Thermo
from tckdb_client.builders.validation import TCKDBBuilderValidationError

REFERENCE = "formation_298k"


@pytest.mark.parametrize("kwargs", [
    {"h298_kj_mol": 0},
    {"nasa_block": {"t_low": 200, "t_mid": 1000, "t_high": 3000,
                    **{f"{p}{i}": 1 for p in ("a", "b") for i in range(1, 8)}}},
    {"point_table": [{"temperature_k": 400, "h_kj_mol": 0}]},
])
def test_builder_sends_a_missing_reference_as_null(kwargs):
    undeclared = Thermo(**kwargs, thermodynamic_target="equilibrium_ensemble")
    assert undeclared.enthalpy_reference_kind is None
    assert undeclared.to_payload()["enthalpy_reference_kind"] is None
    builder = Thermo(**kwargs, enthalpy_reference_kind=REFERENCE, thermodynamic_target="equilibrium_ensemble")
    assert builder.enthalpy_reference_kind == REFERENCE


def test_builder_treats_point_gibbs_as_enthalpy_content():
    """A tabulated G is H - T*S on the record's enthalpy zero, so it needs
    the declaration a point H needs -- and satisfies it."""
    points = [{"temperature_k": 300.0, "s_j_mol_k": 188.9, "g_kj_mol": -298.5}]
    undeclared = Thermo.points(points, enthalpy_reference_kind=None, thermodynamic_target="equilibrium_ensemble")
    assert undeclared.enthalpy_reference_kind is None
    assert Thermo.points(points, thermodynamic_target="equilibrium_ensemble").enthalpy_reference_kind == REFERENCE
    builder = Thermo.points(points, enthalpy_reference_kind=REFERENCE, thermodynamic_target="equilibrium_ensemble")
    assert builder.enthalpy_reference_kind == REFERENCE
    assert builder.to_payload()["points"] == [
        {"temperature_k": 300.0, "s_j_mol_k": 188.9, "g_kj_mol": -298.5}
    ]


def test_builder_refuses_unused_reference():
    with pytest.raises(TCKDBBuilderValidationError, match="enthalpy_declaration_without_content"):
        Thermo.scalar(s298_j_mol_k=20, enthalpy_reference_kind=REFERENCE, thermodynamic_target="equilibrium_ensemble")


def test_builder_refuses_nonformation_quantity():
    with pytest.raises(TCKDBBuilderValidationError, match="molecular_property_observation"):
        Thermo.scalar(h298_kj_mol=20, enthalpy_reference_kind="sensible_increment", thermodynamic_target="equilibrium_ensemble")


def test_builder_flags_a_typo_of_the_legal_value_distinctly():
    """A wrongly-capitalised near-miss is a typo, not a different quantity
    -- it must not get the same 'go elsewhere' refusal as a genuinely
    unsupported reference kind (see test_builder_refuses_nonformation_quantity)."""
    with pytest.raises(TCKDBBuilderValidationError, match="enthalpy_reference_kind_unrecognized"):
        Thermo.scalar(h298_kj_mol=20, enthalpy_reference_kind="Formation_298k", thermodynamic_target="equilibrium_ensemble")
