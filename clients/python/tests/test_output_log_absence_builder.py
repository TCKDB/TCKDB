"""The builder carries a calculation's statement that its program wrote no output log, and only when stated."""

from __future__ import annotations

from types import SimpleNamespace as _NS

import pytest

from tckdb_client.builders.base import TCKDBBuilderValidationError
from tckdb_client.builders.calculation import Calculation, LevelOfTheory, SoftwareRelease
from tckdb_client.builders.uploads import ComputedReactionUpload, ComputedSpeciesUpload
from tckdb_client.rejection_codes import RejectionCode
from tckdb_schemas.workflows.computed_species_upload import CalculationInBundle


class _KeyMinter:
    def lookup(self, _calc):
        return "calc-1"


def _opt(**extra) -> Calculation:
    return Calculation.opt(
        SoftwareRelease("pyscf", "2.4.0"), LevelOfTheory("b3lyp", "def2-svp"), final_energy_hartree=-76.4, **extra
    )


def _species(calc: Calculation) -> dict:
    return ComputedSpeciesUpload._calc_payload(_NS(_inlined=set()), calc, _KeyMinter())


def _reaction(calc: Calculation) -> dict:
    return ComputedReactionUpload._calc_payload_flat(
        _NS(_inlined=set()), calc, key="calc-1", calc_keys=_KeyMinter(), geometry_key=None
    )


def _log(tmp_path, name="job.log"):
    path = tmp_path / name
    path.write_text("Entering Gaussian System, Link 0=g16\n")
    return path


def test_both_wires_emit_the_statement_and_the_server_model_accepts_it():
    calc = _opt(output_log_absence="not_produced")
    assert _species(calc)["output_log_absence"] == "not_produced"
    assert _reaction(calc)["output_log_absence"] == "not_produced"
    assert CalculationInBundle.model_validate(_species(calc)).output_log_absence.value == "not_produced"


def test_a_calculation_that_states_nothing_sends_nothing():
    assert "output_log_absence" not in _species(_opt())
    assert "output_log_absence" not in _reaction(_opt())


def test_an_unknown_value_is_refused_by_the_builder():
    with pytest.raises(TCKDBBuilderValidationError, match="output_log_absence"):
        _opt(output_log_absence="withheld")


def test_the_statement_refuses_an_output_log_attached_afterwards(tmp_path):
    calc = _opt(output_log_absence="not_produced")
    with pytest.raises(TCKDBBuilderValidationError, match="calculation_output_log_contradiction"):
        calc.add_artifact(_log(tmp_path), "output_log")
    assert calc.artifacts == []  # nothing was kept


def test_other_artifact_kinds_are_still_attached_beside_the_statement(tmp_path):
    calc = _opt(output_log_absence="not_produced")
    path = tmp_path / "job.gjf"
    path.write_text("# opt\n")
    calc.add_artifact(path, "input")
    assert [a.kind for a in calc.artifacts] == ["input"]


def test_an_output_log_is_still_attached_to_a_calculation_that_states_nothing(tmp_path):
    calc = _opt()
    calc.add_artifact(_log(tmp_path), "output_log")
    assert [a.kind for a in calc.artifacts] == ["output_log"]


def test_the_refusal_code_is_in_the_rejection_enum():
    assert RejectionCode("calculation_output_log_contradiction") is RejectionCode.CALCULATION_OUTPUT_LOG_CONTRADICTION
