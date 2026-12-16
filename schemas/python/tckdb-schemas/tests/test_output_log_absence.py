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
from tckdb_schemas.output_log_absence import (
    W_CALCULATION_OUTPUT_LOG_CONTRADICTION,
    check_output_log_absence,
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
