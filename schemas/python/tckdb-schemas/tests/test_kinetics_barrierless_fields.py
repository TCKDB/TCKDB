"""The wire rules of a barrierless block that need no backend: file labels, symmetry parts and path points."""

from __future__ import annotations

import base64

import pytest
from pydantic import ValidationError

from tckdb_schemas.enums import KineticsCalculationRole
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_barrierless import (
    BarrierlessTreatmentIn,
    KineticsArtifactIn,
    check_path_point_link,
)

_CONTENT = base64.b64encode(b"x\n").decode("ascii")


def _coded(exc_info) -> CodedValidationError:
    return exc_info.value.errors()[0]["ctx"]["error"]


def _file(kind: str, **extra) -> dict:
    return {"kind": kind, "filename": "f.dat", "content_base64": _CONTENT, **extra}


def test_a_flux_file_states_its_barrier_label() -> None:
    """Kills a flux file accepted unlabelled."""
    with pytest.raises(ValidationError) as caught:
        KineticsArtifactIn(**_file("vrc_flux"))
    assert _coded(caught).code == "kinetics_barrierless_file_label_invalid"
    assert KineticsArtifactIn(**_file("vrc_flux", mess_barrier_label="B1")).mess_barrier_label == "B1"


def test_no_other_file_states_a_barrier_label() -> None:
    """Kills a label accepted on a file that is not a flux."""
    with pytest.raises(ValidationError) as caught:
        KineticsArtifactIn(**_file("mess_input", mess_barrier_label="B1"))
    assert _coded(caught).code == "kinetics_barrierless_file_label_invalid"


@pytest.mark.parametrize("kind", ["vrc_sampling_template", "vrc_tst_input", "vrc_dividing_surfaces", "vrc_structure_input", "vrc_raw_flux", "mess_output"])
def test_each_optional_kind_is_accepted_without_a_label(kind) -> None:
    """Kills an optional kind missing from the vocabulary."""
    assert KineticsArtifactIn(**_file(kind)).kind.value == kind


def test_a_point_states_its_ordinal_and_value_and_nothing_else_does() -> None:
    """Kills a point link accepted without either field, and another role accepted with one."""
    check_path_point_link(KineticsCalculationRole.reaction_path_point, 1, 1.5)
    check_path_point_link(KineticsCalculationRole.reactant_energy, None, None)
    for role, ordinal, value in (
        (KineticsCalculationRole.reaction_path_point, None, 1.5),
        (KineticsCalculationRole.reaction_path_point, 1, None),
        (KineticsCalculationRole.reactant_energy, 1, 1.5),
        (KineticsCalculationRole.reaction_path_scan, 1, None),
    ):
        with pytest.raises(CodedValidationError) as caught:
            check_path_point_link(role, ordinal, value)
        assert caught.value.code == "kinetics_reaction_path_point_invalid"


def _block(**patch) -> dict:
    block = {"method": "vrc_tst"}
    block.update(patch)
    return block


@pytest.mark.parametrize("exponent", [2, 1, 0, -3])
def test_a_pst_exponent_must_exceed_two(exponent) -> None:
    """Kills an exponent bound of two or less."""
    with pytest.raises(ValidationError):
        BarrierlessTreatmentIn(method="phase_space_theory", potential_prefactor_au=1.0, potential_exponent=exponent)
    assert BarrierlessTreatmentIn(method="phase_space_theory", potential_prefactor_au=1.0, potential_exponent=3)


@pytest.mark.parametrize("error", [0, -0.01])
def test_the_sampling_error_is_positive(error) -> None:
    """Kills a zero or negative uncertainty."""
    with pytest.raises(ValidationError):
        BarrierlessTreatmentIn(**_block(sampling_relative_error=error))


def test_correction_level_is_a_level_or_none_and_nothing_else() -> None:
    """Kills a free string in place of the explicit none."""
    assert BarrierlessTreatmentIn(**_block(correction_level="none")).correction_level == "none"
    with pytest.raises(ValidationError):
        BarrierlessTreatmentIn(**_block(correction_level="no"))


def test_a_symmetry_factor_needs_its_parts() -> None:
    """Kills a master-equation factor stated alone, and half a facet count."""
    complete = {
        "fragment_symmetry_numbers": [6, 1],
        "identical_fragments": False,
        "facets_sampled": 1,
        "facets_total": 2,
        "master_equation_symmetry_factor": 3.0,
    }
    assert BarrierlessTreatmentIn(**_block(**complete))
    for drop in ("fragment_symmetry_numbers", "identical_fragments", "facets_total"):
        partial = {k: v for k, v in complete.items() if k != drop}
        with pytest.raises(ValidationError) as caught:
            BarrierlessTreatmentIn(**_block(**partial))
        assert _coded(caught).code == "kinetics_barrierless_symmetry_incomplete", drop
