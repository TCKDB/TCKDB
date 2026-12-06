"""A declaration belongs to the actual enthalpy content, never to its origin."""

from types import SimpleNamespace

import pytest
from tckdb_schemas.enthalpy_reference import enthalpy_reference_not_stated
from tckdb_schemas.thermo import ThermoStateFields

from app.api.error_contract import CodedValueError
from app.schemas.workflows.thermo_upload import ThermoUploadRequest
from app.services.thermo_declaration_resolution import thermo_declaration_warnings
from app.workflows.thermo import assert_enthalpy_reference, persist_thermo_upload

REFERENCE = "formation_298k"


@pytest.mark.parametrize("content", [
    {"h298_kj_mol": 0.0},
    {"nasa": {}},
    {"nasa9_intervals": [{}]},
    {"wilhoit": {"h0_kj_mol": 0.0}},
    {"points": [{"temperature_k": 400, "h_kj_mol": 0.0}]},
    {"points": [{"temperature_k": 400, "g_kj_mol": -10.0}]},
], ids=["scalar", "nasa7", "nasa9", "wilhoit_h0", "point_h", "point_g"])
def test_each_enthalpy_representation_without_a_declaration_is_accepted_and_named(content):
    assert_enthalpy_reference(content)
    assert enthalpy_reference_not_stated(content) is True
    (warning,) = thermo_declaration_warnings({**content, "thermodynamic_target": {"kind": "equilibrium_ensemble"}})
    assert (warning.field, warning.code) == ("enthalpy_reference_kind", "thermo_enthalpy_reference_not_stated")
    declared = {**content, "enthalpy_reference_kind": REFERENCE}
    assert_enthalpy_reference(declared)
    assert_enthalpy_reference(SimpleNamespace(**declared))
    assert enthalpy_reference_not_stated(declared) is False
    assert thermo_declaration_warnings({**declared, "thermodynamic_target": {"kind": "equilibrium_ensemble"}}) == []


def test_enthalpy_reference_not_stated_message_is_pinned():
    # Pins the sentence, not just the code: docs/guides/depositing_a_thermo_
    # record.md quotes it (see test_depositing_a_thermo_record_doc.py).
    (warning,) = thermo_declaration_warnings({"h298_kj_mol": 0.0, "thermodynamic_target": {"kind": "equilibrium_ensemble"}})
    assert warning.message == (
        "This thermo record carries enthalpy values and states no enthalpy reference, so it was stored with "
        "none. It cannot be approved, selected or released until the reference is stated, and a mechanism "
        "export leaves it out. State formation_298k only when the source states that convention; the "
        "reference is never defaulted or inferred."
    )


@pytest.mark.parametrize("content", [
    {"s298_j_mol_k": 10},
    {"points": [{"temperature_k": 400, "cp_j_mol_k": 30}]},
    {"wilhoit": {"cp0_j_mol_k": 20, "h0_kj_mol": None}},
    {"enthalpy_formation_0k_kj_mol": 0},
])
def test_declaration_without_enthalpy_is_refused(content):
    assert_enthalpy_reference(content)
    with pytest.raises(CodedValueError) as caught:
        assert_enthalpy_reference({**content, "enthalpy_reference_kind": REFERENCE})
    assert caught.value.code == "enthalpy_declaration_without_content"


def test_enthalpy_declaration_without_content_message_is_pinned():
    with pytest.raises(CodedValueError) as caught:
        assert_enthalpy_reference({"s298_j_mol_k": 10, "enthalpy_reference_kind": REFERENCE})
    assert str(caught.value) == (
        "enthalpy_reference_kind declares a quantity this thermo record does not carry. "
        "Omit the declaration for entropy and heat-capacity-only records."
    )


@pytest.mark.parametrize("reference", ["sensible_increment", "absolute_quantum_enthalpy", "unspecified"])
def test_other_quantities_name_observation_route(reference):
    with pytest.raises(CodedValueError) as caught:
        assert_enthalpy_reference({"h298_kj_mol": 10, "enthalpy_reference_kind": reference})
    assert caught.value.code == "enthalpy_quantity_not_storable_here"
    assert str(caught.value) == (
        "Thermo accepts only formation_298k enthalpies. "
        "Deposit sensible increments and absolute enthalpies through "
        "the molecular_property_observation route instead."
    )


@pytest.mark.parametrize("typo", ["Formation_298k", "FORMATION_298K", " formation_298k"])
def test_mistyped_reference_value_gets_its_own_outcome(typo):
    """A near-miss of the one legal value is a typo, not a different
    quantity -- it must not fall through to the same refusal that tells a
    depositor to go use molecular_property_observation instead."""
    with pytest.raises(CodedValueError) as caught:
        assert_enthalpy_reference({"h298_kj_mol": 10, "enthalpy_reference_kind": typo})
    assert caught.value.code == "enthalpy_reference_kind_unrecognized"
    assert caught.value.code != "enthalpy_quantity_not_storable_here"
    assert str(caught.value) == (
        f"'{typo}' is not a recognized enthalpy_reference_kind -- did you mean "
        "'formation_298k'? Matching is exact and case-sensitive."
    )


def test_computed_origin_does_not_default_reference(db_session):
    assert ThermoStateFields(thermodynamic_target={"kind": "equilibrium_ensemble"}).enthalpy_reference_kind is None
    request = ThermoUploadRequest(
        species_entry={"smiles": "O", "charge": 0, "multiplicity": 1},
        scientific_origin="computed", h298_kj_mol=0,
        thermodynamic_target={"kind": "equilibrium_ensemble"},
    )
    assert request.enthalpy_reference_kind is None
    assert enthalpy_reference_not_stated(request) is True
    warnings = []
    thermo = persist_thermo_upload(db_session, request, warnings_out=warnings)
    assert thermo.enthalpy_reference_kind is None
    assert [w.code for w in warnings].count("thermo_enthalpy_reference_not_stated") == 1


# ---------------------------------------------------------------------------
# A stored Gibbs energy is enthalpy content .
#
# ``ThermoPoint.g_kj_mol`` is H(T) - T*S(T) on the parent record's enthalpy
# zero, so a point G carries H's reference exactly as a point H does. Before
# the shared rule counted it, an undeclared G+S-only deposit was ACCEPTED
# (a G on an unestablished zero) and the same deposit declaring
# formation_298k was REFUSED as a declaration without content. These run the
# real ``persist_thermo_upload`` against a database rather than
# ``assert_enthalpy_reference`` alone, so an accepted deposit is shown to
# actually persist.
# ---------------------------------------------------------------------------

_G_AND_S_POINTS = [
    {"temperature_k": 300.0, "s_j_mol_k": 188.9, "g_kj_mol": -298.5},
    {"temperature_k": 500.0, "s_j_mol_k": 206.5, "g_kj_mol": -338.0},
]


def _points_request(points, **overrides) -> ThermoUploadRequest:
    return ThermoUploadRequest(
        species_entry={"smiles": "O", "charge": 0, "multiplicity": 1},
        scientific_origin="computed",
        thermodynamic_target={"kind": "equilibrium_ensemble"},
        points=points,
        **overrides,
    )


def test_undeclared_gibbs_points_are_accepted_and_named(db_session):
    request = _points_request(_G_AND_S_POINTS)
    # G is the record's only enthalpy-zero content: no h298, no fit, no point H.
    assert request.h298_kj_mol is None and request.nasa is None
    assert all(p.h_kj_mol is None and p.g_kj_mol is not None for p in request.points)
    warnings = []
    thermo = persist_thermo_upload(db_session, request, warnings_out=warnings)
    assert thermo.enthalpy_reference_kind is None
    assert [w.code for w in warnings].count("thermo_enthalpy_reference_not_stated") == 1


def test_declared_gibbs_only_points_are_accepted(db_session):
    request = _points_request(
        [{"temperature_k": 300.0, "g_kj_mol": -298.5}, {"temperature_k": 500.0, "g_kj_mol": -338.0}],
        enthalpy_reference_kind=REFERENCE,
    )
    thermo = persist_thermo_upload(db_session, request)
    db_session.flush()
    assert thermo.id is not None
    assert thermo.enthalpy_reference_kind.value == REFERENCE
    stored = sorted((p.temperature_k, p.g_kj_mol, p.h_kj_mol) for p in thermo.points)
    assert stored == [(300.0, -298.5, None), (500.0, -338.0, None)]


def test_declared_gibbs_and_entropy_points_are_accepted(db_session):
    thermo = persist_thermo_upload(
        db_session, _points_request(_G_AND_S_POINTS, enthalpy_reference_kind=REFERENCE)
    )
    db_session.flush()
    assert thermo.enthalpy_reference_kind.value == REFERENCE
    stored = sorted((p.temperature_k, p.s_j_mol_k, p.g_kj_mol) for p in thermo.points)
    assert stored == [(300.0, 188.9, -298.5), (500.0, 206.5, -338.0)]


def test_declared_record_without_h_or_g_is_still_refused(db_session):
    request = _points_request(
        [{"temperature_k": 300.0, "cp_j_mol_k": 33.6, "s_j_mol_k": 188.9}],
        enthalpy_reference_kind=REFERENCE,
    )
    with pytest.raises(CodedValueError) as caught:
        persist_thermo_upload(db_session, request)
    assert caught.value.code == "enthalpy_declaration_without_content"
