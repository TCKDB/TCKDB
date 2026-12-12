"""Tau follows the Hessian method a Q-Chem output log reports, the same way it does for an ORCA log."""

from __future__ import annotations

import base64
from pathlib import Path

from tckdb_schemas.enums import HessianMethod
from tckdb_schemas.hessian_method_assumption import calculation_reported_method, resolve_tau_for_calculation
from tckdb_schemas.hessian_method_reported import (
    qchem_reported_hessian,
    reported_hessian_method,
)
from tckdb_schemas.shared.calculation_in import CalculationIn
from tckdb_schemas.stationary_point import TauBasis

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "qchem"


def _text(name: str) -> str:
    return (_FIXTURES / name).read_text(errors="replace")


def _calc(text: str, *, software: str = "Q-Chem") -> CalculationIn:
    artifact = {"kind": "output_log", "filename": "job.out", "content_base64": base64.b64encode(text.encode()).decode()}
    return CalculationIn(
        key="f",
        type="freq",
        geometry_key="g",
        software_release={"name": software, "version": "4.4"},
        level_of_theory={"method": "B3LYP", "basis": "6-31G*"},
        artifacts=[artifact],
    )


def test_an_analytic_hessian_is_reported_with_the_header_it_was_read_from():
    found = qchem_reported_hessian(_text("C2H6_freq_QChem.out"))
    assert found is not None
    assert found.method is HessianMethod.analytic
    assert "Calculating analytic Hessian of the SCF energy" in found.header


def test_a_finite_difference_of_analytic_gradients_is_reported_from_the_frequency_job_alone():
    # co.out job 1 is an optimisation; only job 2 (the frequency job) states a Hessian method.
    found = qchem_reported_hessian(_text("co.out"))
    assert found is not None
    assert found.method is HessianMethod.finite_difference_gradient


def test_an_optimisation_reports_no_hessian_method():
    assert qchem_reported_hessian(_text("H2_opt.out")) is None


def test_frequency_jobs_that_state_different_methods_report_nothing():
    assert qchem_reported_hessian(_text("C2H6_freq_QChem.out") + _text("co.out")) is None


def test_the_dispatch_folds_the_declared_name_and_reads_only_qchem_logs():
    text = _text("C2H6_freq_QChem.out")
    for name in ("qchem", "Q-Chem", "QChem"):
        assert reported_hessian_method(name, text) is HessianMethod.analytic
    assert reported_hessian_method("gaussian", text) is None


def test_the_upload_validation_and_the_stored_row_read_the_same_method():
    from app.services.qchem_parameter_parser import parse_reported_parameters

    text = _text("C2H6_freq_QChem.out")
    rows = {row["canonical_key"]: row for row in parse_reported_parameters(text)}
    assert rows["freq.hessian_method"]["canonical_value"] == reported_hessian_method("qchem", text).value


def test_a_qchem_log_reports_its_method_to_the_tau_of_the_calculation():
    calc = _calc(_text("C2H6_freq_QChem.out"))
    assert calculation_reported_method(calc) is HessianMethod.analytic
    tau = resolve_tau_for_calculation(calc)
    assert (tau.basis, tau.tau_cm1) == (TauBasis.analytic_default, 30.0)



def test_the_qchem_sg3_grid_is_not_counted_as_tight_until_the_rubric_is_versioned():
    from tckdb_schemas.stationary_point import resolve_tau

    assert resolve_tau(HessianMethod.analytic, "sg3", "tight").basis is TauBasis.analytic_default
    assert resolve_tau(HessianMethod.analytic, "ultrafine", "tight").basis is TauBasis.analytic_tight


def test_a_text_without_a_qchem_banner_reports_nothing():
    launcher_only = "You are running Q-Chem version: 5.1.0\nqchem: license check failed\n"
    assert qchem_reported_hessian(launcher_only) is None
    assert qchem_reported_hessian("") is None
    assert reported_hessian_method("Q-Chem", launcher_only) is None


def test_a_declared_qchem_calculation_whose_log_lacks_the_banner_has_no_reported_method():
    calc = _calc("You are running Q-Chem version: 5.1.0\nqchem: license check failed\n")
    assert calculation_reported_method(calc) is None
