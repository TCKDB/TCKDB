"""``output_log_absence``: a calculation can state that its program wrote no output log.

The statement is carried by every calculation shape, defaults to "no statement", and contradicts an
``output_log`` artifact sent beside it. Held at the wire so each carrier applies the same rule.
"""

from __future__ import annotations

import base64

import pytest
from pydantic import ValidationError

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.enums import OutputLogAbsence
from tckdb_schemas.fragments.calculation import CalculationWithResultsPayload
from tckdb_schemas.fragments.calculation import assert_composite_calculation_shape
from tckdb_schemas.output_log_absence import (
    W_CALCULATION_OUTPUT_LOG_CONTRADICTION,
    check_output_log_absence,
    check_output_log_absence_needs_a_program,
)
from tckdb_schemas.shared.calculation_in import CalculationIn, calculation_in_to_with_results_payload
from tckdb_schemas.workflows.computed_species_upload import CalculationInBundle

COMMON = {
    "type": "opt",
    "software_release": {"name": "pyscf", "version": "2.4.0"},
    "level_of_theory": {"method": "b3lyp", "basis": "def2-svp"},
}


def _artifact(kind: str, filename: str) -> dict:
    return {"kind": kind, "filename": filename, "content_base64": base64.b64encode(b"x").decode()}


def _code(err: ValidationError) -> str:
    original = err.errors()[0]["ctx"]["error"]
    assert isinstance(original, CodedValidationError)
    return original.code


def _primitive(**extra):
    return CalculationWithResultsPayload.model_validate({**COMMON, **extra})


def _bundle(**extra):
    return CalculationInBundle.model_validate({**COMMON, "key": "c1", **extra})


def _flat(**extra):
    return CalculationIn.model_validate({**COMMON, "key": "c1", **extra})


CARRIERS = pytest.mark.parametrize("build", [_primitive, _bundle, _flat], ids=["primitive", "bundle", "flat"])
WITH_ARTIFACTS = pytest.mark.parametrize("build", [_bundle, _flat], ids=["bundle", "flat"])


def test_the_enum_has_the_one_closed_value():
    assert [v.value for v in OutputLogAbsence] == ["not_produced"]


@CARRIERS
def test_an_omitted_statement_is_no_statement(build):
    assert build().output_log_absence is None


@CARRIERS
def test_the_statement_is_accepted(build):
    assert build(output_log_absence="not_produced").output_log_absence is OutputLogAbsence.not_produced


@CARRIERS
def test_an_unknown_value_is_refused(build):
    with pytest.raises(ValidationError):
        build(output_log_absence="withheld")


@WITH_ARTIFACTS
def test_the_statement_beside_an_output_log_is_refused_with_its_code(build):
    with pytest.raises(ValidationError) as caught:
        build(output_log_absence="not_produced", artifacts=[_artifact("output_log", "job.log")])
    assert _code(caught.value) == W_CALCULATION_OUTPUT_LOG_CONTRADICTION == "calculation_output_log_contradiction"


@WITH_ARTIFACTS
def test_the_refusal_names_the_artifact_that_contradicts(build):
    with pytest.raises(ValidationError) as caught:
        build(
            output_log_absence="not_produced",
            artifacts=[_artifact("input", "job.gjf"), _artifact("output_log", "job.log")],
        )
    context = caught.value.errors()[0]["ctx"]["error"].context
    assert context["artifact_index"] == 1


@WITH_ARTIFACTS
def test_other_artifact_kinds_beside_the_statement_are_accepted(build):
    built = build(output_log_absence="not_produced", artifacts=[_artifact("input", "job.gjf")])
    assert built.output_log_absence is OutputLogAbsence.not_produced


@WITH_ARTIFACTS
def test_an_output_log_without_the_statement_is_accepted(build):
    # The control for the refusal above: the same log, no statement.
    assert len(build(artifacts=[_artifact("output_log", "job.log")]).artifacts) == 1


def test_the_shared_check_reads_kinds_not_artifact_objects():
    check_output_log_absence(None, ["output_log"], location="calculation")
    check_output_log_absence(OutputLogAbsence.not_produced, ["input", "hessian"], location="calculation")
    with pytest.raises(CodedValidationError) as caught:
        check_output_log_absence(OutputLogAbsence.not_produced, ["input", "output_log"], location="calculation")
    assert caught.value.code == W_CALCULATION_OUTPUT_LOG_CONTRADICTION
    assert caught.value.context["artifact_index"] == 1


def test_the_flat_adapter_forwards_the_statement():
    payload = calculation_in_to_with_results_payload(_flat(output_log_absence="not_produced"))
    assert payload.output_log_absence is OutputLogAbsence.not_produced
    assert calculation_in_to_with_results_payload(_flat()).output_log_absence is None


TZ = {"method": "CCSD(T)", "basis": "cc-pVTZ"}
QZ = {"method": "CCSD(T)", "basis": "cc-pVQZ"}
SCHEME = {
    "kind": "extrapolation",
    "terms": [
        {
            "key": "ref",
            "operation": "value",
            "energy_component": "reference",
            "inputs": [{"slot": "value", "level_of_theory": QZ}],
        },
        {
            "key": "corr",
            "operation": "extrapolation",
            "energy_component": "correlation",
            "formula": "inverse_power",
            "exponent": 3,
            "inputs": [
                {"slot": "cardinal", "cardinal_number": 3, "level_of_theory": TZ},
                {"slot": "cardinal", "cardinal_number": 4, "level_of_theory": QZ},
            ],
        },
    ],
}
INPUTS = [
    {"term_key": "ref", "slot": "value", "calculation_key": "spq"},
    {"term_key": "corr", "slot": "cardinal", "cardinal_number": 3, "calculation_key": "spt"},
    {"term_key": "corr", "slot": "cardinal", "cardinal_number": 4, "calculation_key": "spq"},
]


def _assembled(**extra) -> dict:
    # A composite no program ran: arithmetic over another deposited calculation.
    return {
        "type": "composite",
        "level_of_theory": {"composite_scheme": SCHEME},
        "composite_result": {
            "assembly": "assembled",
            "electronic_energy_hartree": -76.374,
            "inputs": INPUTS,
        },
        **extra,
    }


@pytest.mark.parametrize("shape", [CalculationWithResultsPayload, CalculationInBundle, CalculationIn])
def test_an_assembled_composite_cannot_state_that_its_program_wrote_no_log(shape):
    extra = {} if shape is CalculationWithResultsPayload else {"key": "cbs"}
    with pytest.raises(ValidationError) as caught:
        shape.model_validate({**_assembled(output_log_absence="not_produced"), **extra})
    error = caught.value.errors()[0]["ctx"]["error"]
    assert isinstance(error, CodedValidationError)
    assert error.code == W_CALCULATION_OUTPUT_LOG_CONTRADICTION
    assert error.context["field"] == "output_log_absence"
    assert error.context["composite_assembly"] == "assembled"


@pytest.mark.parametrize("shape", [CalculationWithResultsPayload, CalculationInBundle, CalculationIn])
def test_an_assembled_composite_without_the_statement_is_accepted(shape):
    # The control for the refusal above: only the statement differs.
    extra = {} if shape is CalculationWithResultsPayload else {"key": "cbs"}
    assert shape.model_validate({**_assembled(), **extra}).output_log_absence is None


def test_the_needs_a_program_check_reads_assembly_not_the_calculation():
    check_output_log_absence_needs_a_program(None, assembled=True)
    check_output_log_absence_needs_a_program(OutputLogAbsence.not_produced, assembled=False)
    with pytest.raises(CodedValidationError) as caught:
        check_output_log_absence_needs_a_program(OutputLogAbsence.not_produced, assembled=True)
    assert caught.value.code == W_CALCULATION_OUTPUT_LOG_CONTRADICTION


def test_the_shape_function_refuses_the_statement_on_an_assembled_composite_that_skipped_validation():
    # A payload built with ``model_copy`` skips the validators; the backend runs the shape function at the write.
    model = CalculationWithResultsPayload.model_validate(_assembled())
    with pytest.raises(CodedValidationError) as caught:
        assert_composite_calculation_shape(
            model.type,
            model.composite_result,
            level_of_theory=model.level_of_theory,
            software_release=None,
            output_log_absence=OutputLogAbsence.not_produced,
        )
    assert caught.value.code == W_CALCULATION_OUTPUT_LOG_CONTRADICTION
