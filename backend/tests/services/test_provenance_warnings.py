"""Unit tests for workflow-boundary provenance warnings.

These tests exercise the pure helpers in
``app.services.provenance_warnings`` without touching the database:

* **provided provenance** produces no spurious missing-provenance warnings
* **omitted provenance** produces structured warnings where the policy
  marks the fragment as scientifically meaningful for the record type
* warnings use the shared :class:`UploadWarning` shape
"""

from __future__ import annotations

from app.db.models.common import ScientificOriginKind
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.schemas.workflows.statmech_upload import StatmechUploadRequest
from app.schemas.workflows.thermo_upload import ThermoUploadRequest
from app.schemas.workflows.transport_upload import TransportUploadRequest
from app.services.provenance_warnings import (
    W_MISSING_FREQUENCY_SCALE_FACTOR_PROVENANCE,
    W_MISSING_LEVEL_OF_THEORY_PROVENANCE,
    W_MISSING_LITERATURE_PROVENANCE,
    W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
    W_MISSING_WORKFLOW_TOOL_PROVENANCE,
    collect_kinetics_provenance_warnings,
    collect_statmech_provenance_warnings,
    collect_thermo_provenance_warnings,
    collect_transport_provenance_warnings,
)

# ---------------------------------------------------------------------------
# Fragment fixtures
# ---------------------------------------------------------------------------

_SPECIES_ENTRY = {"smiles": "O", "charge": 0, "multiplicity": 1}

_SOFTWARE_RELEASE = {"name": "Gaussian", "version": "16"}
_WORKFLOW_TOOL_RELEASE = {"name": "ARC", "version": "1.2.0"}
_LITERATURE = {"doi": "10.1000/example.doi", "title": "Placeholder title"}
_LOT = {"method": "B3LYP", "basis": "6-31G(d)"}
_FREQ_SCALE_FACTOR = {
    "level_of_theory": _LOT,
    "scale_kind": "fundamental",
    "value": 0.97,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _thermo(**overrides) -> ThermoUploadRequest:
    base: dict = {"enthalpy_reference_kind": "formation_298k",
        "species_entry": dict(_SPECIES_ENTRY),
        "scientific_origin": "computed",
        "h298_kj_mol": -241.8,
        "thermodynamic_target": {"kind": "equilibrium_ensemble"},
    }
    base.update(overrides)
    return ThermoUploadRequest(**base)


def _transport(**overrides) -> TransportUploadRequest:
    base: dict = {
        "species_entry": dict(_SPECIES_ENTRY),
        "scientific_origin": "computed",
        "sigma_angstrom": 2.05,
        "epsilon_over_k_k": 145.0,
    }
    base.update(overrides)
    return TransportUploadRequest(**base)


def _statmech(**overrides) -> StatmechUploadRequest:
    base: dict = {
        "species_entry": dict(_SPECIES_ENTRY),
        "scientific_origin": "computed",
        "statmech_treatment": "rrho",
        "external_symmetry": 1,
    }
    base.update(overrides)
    return StatmechUploadRequest(**base)


def _kinetics(**overrides) -> KineticsUploadRequest:
    base: dict = {
        "reversible": False,
        "reaction": {
            "reactants": [
                {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
                {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
            ],
            "products": [
                {
                    "species_entry": {
                        "smiles": "[H][H]",
                        "charge": 0,
                        "multiplicity": 1,
                    }
                }
            ],
        },
        "scientific_origin": "computed",
        "model_kind": "modified_arrhenius",
        "a": 1.23e12,
        "a_units": "cm3_mol_s",
        "n": 0.0,
        "reported_ea": 10.0,
        "reported_ea_units": "kj_mol",
    }
    base.update(overrides)
    return KineticsUploadRequest(**base)


def _codes(warnings: list[UploadWarning]) -> set[str]:
    return {w.code for w in warnings}


# ---------------------------------------------------------------------------
# Test 1. Provided provenance → no missing-provenance warnings
# ---------------------------------------------------------------------------


def test_thermo_fully_specified_computed_has_no_warnings() -> None:
    warnings = collect_thermo_provenance_warnings(
        _thermo(
            software_release=dict(_SOFTWARE_RELEASE),
            workflow_tool_release=dict(_WORKFLOW_TOOL_RELEASE),
        )
    )
    assert warnings == []


def test_transport_fully_specified_computed_has_no_warnings() -> None:
    warnings = collect_transport_provenance_warnings(
        _transport(
            software_release=dict(_SOFTWARE_RELEASE),
            workflow_tool_release=dict(_WORKFLOW_TOOL_RELEASE),
        )
    )
    assert warnings == []


def test_statmech_fully_specified_computed_has_no_warnings() -> None:
    warnings = collect_statmech_provenance_warnings(
        _statmech(
            software_release=dict(_SOFTWARE_RELEASE),
            workflow_tool_release=dict(_WORKFLOW_TOOL_RELEASE),
            freq_scale_factor=dict(_FREQ_SCALE_FACTOR),
        )
    )
    assert warnings == []


def test_kinetics_fully_specified_computed_has_no_warnings() -> None:
    warnings = collect_kinetics_provenance_warnings(
        _kinetics(
            software_release=dict(_SOFTWARE_RELEASE),
            workflow_tool_release=dict(_WORKFLOW_TOOL_RELEASE),
            energy_level_of_theory=dict(_LOT),
        )
    )
    assert warnings == []


def test_experimental_thermo_with_literature_has_no_warnings() -> None:
    """Non-computed origins only expect a literature anchor."""
    warnings = collect_thermo_provenance_warnings(
        _thermo(
            scientific_origin="experimental",
            literature=dict(_LITERATURE),
        )
    )
    assert warnings == []


# ---------------------------------------------------------------------------
# Test 2. Omitted provenance → structured warnings
# ---------------------------------------------------------------------------


def test_thermo_computed_missing_software_and_workflow_tool_emits_warnings() -> None:
    warnings = collect_thermo_provenance_warnings(_thermo())
    assert _codes(warnings) == {
        W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
        W_MISSING_WORKFLOW_TOOL_PROVENANCE,
    }


def test_transport_computed_missing_software_and_workflow_tool_emits_warnings() -> None:
    warnings = collect_transport_provenance_warnings(_transport())
    assert _codes(warnings) == {
        W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
        W_MISSING_WORKFLOW_TOOL_PROVENANCE,
    }


def test_statmech_computed_also_warns_on_missing_freq_scale_factor() -> None:
    warnings = collect_statmech_provenance_warnings(_statmech())
    assert _codes(warnings) == {
        W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
        W_MISSING_WORKFLOW_TOOL_PROVENANCE,
        W_MISSING_FREQUENCY_SCALE_FACTOR_PROVENANCE,
    }


def test_kinetics_computed_also_warns_on_missing_energy_lot() -> None:
    warnings = collect_kinetics_provenance_warnings(_kinetics())
    assert _codes(warnings) == {
        W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
        W_MISSING_WORKFLOW_TOOL_PROVENANCE,
        W_MISSING_LEVEL_OF_THEORY_PROVENANCE,
    }


def test_experimental_kinetics_without_literature_warns_on_literature() -> None:
    """For non-computed origins, literature is the expected anchor."""
    warnings = collect_kinetics_provenance_warnings(
        _kinetics(scientific_origin="experimental")
    )
    assert _codes(warnings) == {W_MISSING_LITERATURE_PROVENANCE}


def test_estimated_thermo_without_literature_warns_on_literature() -> None:
    warnings = collect_thermo_provenance_warnings(
        _thermo(scientific_origin="estimated")
    )
    assert _codes(warnings) == {W_MISSING_LITERATURE_PROVENANCE}


# ---------------------------------------------------------------------------
# Test 3. Partial provenance — only the omitted piece warns
# ---------------------------------------------------------------------------


def test_thermo_with_only_software_release_still_warns_on_workflow_tool() -> None:
    warnings = collect_thermo_provenance_warnings(
        _thermo(software_release=dict(_SOFTWARE_RELEASE))
    )
    assert _codes(warnings) == {W_MISSING_WORKFLOW_TOOL_PROVENANCE}


def test_statmech_with_only_freq_scale_still_warns_on_software_and_tool() -> None:
    warnings = collect_statmech_provenance_warnings(
        _statmech(freq_scale_factor=dict(_FREQ_SCALE_FACTOR))
    )
    assert _codes(warnings) == {
        W_MISSING_SOFTWARE_RELEASE_PROVENANCE,
        W_MISSING_WORKFLOW_TOOL_PROVENANCE,
    }


# ---------------------------------------------------------------------------
# Test 4. Warning shape matches the shared UploadWarning primitive
# ---------------------------------------------------------------------------


def test_warning_shape_matches_shared_upload_warning_pattern() -> None:
    warnings = collect_thermo_provenance_warnings(_thermo())
    assert warnings, "expected at least one warning for missing provenance"
    for w in warnings:
        assert isinstance(w, UploadWarning)
        # Exact field set from the shared primitive
        assert set(w.model_dump().keys()) == {"field", "code", "message", "context"}
        # Codes are machine-readable tokens
        assert w.code.startswith("missing_")
        # Field names match the request schema attribute
        assert w.field in {
            "literature",
            "software_release",
            "workflow_tool_release",
            "energy_level_of_theory",
            "freq_scale_factor",
        }
        # Messages are non-empty, pre-formatted text
        assert w.message and isinstance(w.message, str)


# ---------------------------------------------------------------------------
# Statmech content warnings (evidence, not provenance)
# ---------------------------------------------------------------------------


def test_computed_statmech_without_source_calculations_warns() -> None:
    from app.services.provenance_warnings import (
        W_MISSING_STATMECH_SOURCE_CALCULATIONS,
        collect_statmech_content_warnings,
    )

    warnings = collect_statmech_content_warnings(
        scientific_origin=ScientificOriginKind.computed,
        source_calculation_roles=set(),
    )
    assert [w.code for w in warnings] == [W_MISSING_STATMECH_SOURCE_CALCULATIONS]


def test_non_computed_statmech_is_not_asked_for_calculations() -> None:
    from app.services.provenance_warnings import collect_statmech_content_warnings

    assert (
        collect_statmech_content_warnings(
            scientific_origin=ScientificOriginKind.experimental,
            source_calculation_roles=set(),
        )
        == []
    )


def test_polyatomic_statmech_with_only_sp_warns_on_missing_frequencies() -> None:
    """The audit gap: a polyatomic whose only source is an sp said nothing."""
    from app.services.provenance_warnings import (
        W_MISSING_STATMECH_FREQUENCY_SOURCE,
        collect_statmech_content_warnings,
    )

    warnings = collect_statmech_content_warnings(
        scientific_origin=ScientificOriginKind.computed,
        source_calculation_roles={"sp"},
        is_polyatomic=True,
    )
    assert [w.code for w in warnings] == [W_MISSING_STATMECH_FREQUENCY_SOURCE]


def test_monatomic_statmech_with_only_sp_stays_quiet() -> None:
    """An atom has no vibrational modes, so a missing freq source is expected."""
    from app.services.provenance_warnings import collect_statmech_content_warnings

    assert (
        collect_statmech_content_warnings(
            scientific_origin=ScientificOriginKind.computed,
            source_calculation_roles={"sp"},
            is_polyatomic=False,
        )
        == []
    )


def test_subject_is_polyatomic_uses_evidence_before_the_heuristic() -> None:
    """Geometry, then rigid_rotor_kind, then identity, then the heuristic."""
    from app.db.models.common import RigidRotorKind
    from app.services.monatomic import statmech_subject_is_polyatomic

    water = "3\nw\nO 0 0 0\nH 0 0 1\nH 0 1 0"
    one = "1\nO\nO 0 0 0"

    # No constants, no torsions: the old test called this an atom.
    assert statmech_subject_is_polyatomic(_statmech(), xyz_texts=[water])
    assert not statmech_subject_is_polyatomic(_statmech(), xyz_texts=[one])
    # A geometry outranks a contradicting declaration.
    assert statmech_subject_is_polyatomic(
        _statmech(rigid_rotor_kind=RigidRotorKind.atom), xyz_texts=[water]
    )
    # Identity outranks a declaration: water claimed as an atom is still water.
    assert statmech_subject_is_polyatomic(
        _statmech(rigid_rotor_kind=RigidRotorKind.atom), smiles="O"
    )
    assert not statmech_subject_is_polyatomic(
        _statmech(rigid_rotor_kind=RigidRotorKind.linear), smiles="[O]"
    )
    # rigid_rotor_kind alone, with no geometry and no identity, is used.
    assert not statmech_subject_is_polyatomic(_statmech(rigid_rotor_kind=RigidRotorKind.atom))
    assert statmech_subject_is_polyatomic(_statmech(rigid_rotor_kind=RigidRotorKind.linear))
    # Identity alone.
    assert statmech_subject_is_polyatomic(_statmech(), smiles="C[C](S)O")
    assert statmech_subject_is_polyatomic(_statmech(), smiles="[OH]")
    assert not statmech_subject_is_polyatomic(_statmech(), smiles="[Cl]")
    # Only with no evidence at all: the old heuristic, and its silence is "unknown".
    assert statmech_subject_is_polyatomic(_statmech(rotational_constant_a_cm1=27.88))
    assert not statmech_subject_is_polyatomic(_statmech())
