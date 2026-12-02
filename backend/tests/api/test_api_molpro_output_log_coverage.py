"""A Molpro output log is read for every part a Gaussian or ORCA log is, and a part a file does not yield is named.

The ``uccsd_t_optg``, ``mrci_f12_nh2`` and ``ccsd_t_n2h4`` fixtures are real logs trimmed to the sections read.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.models.calculation import CalculationInputGeometry, CalculationParameter
from app.db.models.common import CalculationInputGeometrySource, ParameterStatementKind
from app.db.models.geometry import GeometryAtom
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import (  # noqa: F401  (stub_store_artifact is a fixture)
    CH4_ENERGY,
    CH4_LOG,
    XYZ_CH4,
    stub_store_artifact,
)

COVERAGE = "output_log_not_fully_read"
DISAGREES = "level_of_theory_disagrees_with_artifact"
MISMATCH = "sp_energy_payload_log_mismatch"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "molpro"
OPTG_LOG = (FIXTURES / "uccsd_t_optg" / "input.out").read_bytes()
MRCI_F12_LOG = (FIXTURES / "mrci_f12_nh2" / "input.out").read_bytes()
CCSD_T_LOG = (FIXTURES / "ccsd_t_n2h4" / "input.out").read_bytes()
CCSD_T_ENERGY = -111.740673932190


def _xyz(elements: str) -> str:
    rows = "\n".join(f"{el} {i * 5.0:.4f} 0.0 0.0" for i, el in enumerate(elements))
    return f"{len(elements)}\nplaceholder\n{rows}"


def _create(
    client,
    calc_type: str,
    *,
    method: str,
    basis: str,
    smiles: str = "C",
    multiplicity: int = 1,
    xyz: str = XYZ_CH4,
    sp_energy: float | None = None,
    core_treatment: str | None = None,
) -> int:
    level: dict = {"method": method, "basis": basis}
    if core_treatment is not None:
        level["core_treatment"] = core_treatment
    calc: dict = {"type": calc_type, "software_release": {"name": "Molpro", "version": "2022.2"}, "level_of_theory": level}
    if calc_type == "sp" and sp_energy is not None:
        calc["sp_result"] = {"electronic_energy_hartree": sp_energy}
    if calc_type == "opt":
        calc["opt_result"] = {"converged": True}
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
            "geometry": {"xyz_text": xyz},
            "calculation": calc,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, log: bytes) -> list[dict]:
    artifact = {"kind": "output_log", "filename": "job.out", "content_base64": base64.b64encode(log).decode("ascii")}
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [artifact]})
    assert resp.status_code == 201, resp.text
    return resp.json()["warnings"]


def _of(warnings: list[dict], code: str) -> list[dict]:
    return [w for w in warnings if w["code"] == code]


def _ch4(client, method: str, basis: str = "cc-pVTZ-F12", **kwargs) -> list[dict]:
    calc_id = _create(client, "sp", method=method, basis=basis, sp_energy=CH4_ENERGY, **kwargs)
    return _attach(client, calc_id, CH4_LOG)


# ---------------------------------------------------------------------------
# level of theory
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize("method", ["CCSD(T)-F12", "CCSD(T)-F12a", "CCSD(T)-F12b", "ccsd(t)-f12a"])
def test_declared_f12_level_agrees_with_a_ccsd_t_f12_job(client, method) -> None:
    warnings = _ch4(client, method)
    assert _of(warnings, DISAGREES) == []
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_different_method_is_reported_as_it_is_for_gaussian(client) -> None:
    warnings = _ch4(client, "MP2")
    (warning,) = _of(warnings, DISAGREES)
    assert warning["field"] == "level_of_theory"
    assert warning["context"] == {
        "component": "method",
        "software": "molpro",
        "observed_in": "output_log",
        "depositor_supplied": {"declared_value": "MP2", "observed_value": "ccsd(t)-f12"},
    }
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_different_basis_is_reported_as_it_is_for_gaussian(client) -> None:
    warnings = _ch4(client, "CCSD(T)-F12a", basis="cc-pVQZ-F12")
    (warning,) = _of(warnings, DISAGREES)
    assert warning["context"]["component"] == "basis"
    assert warning["context"]["depositor_supplied"] == {"declared_value": "cc-pVQZ-F12", "observed_value": "cc-pvtz-f12"}
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_deck_with_a_command_outside_the_table_is_not_checked_and_is_named(client) -> None:
    log = CH4_LOG.replace(b" ccsd(t)-f12;\n", b" ccsd(t)-f12;\n expec,qm;\n", 1)
    assert log != CH4_LOG
    calc_id = _create(client, "sp", method="MP2", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    warnings = _attach(client, calc_id, log)
    assert _of(warnings, DISAGREES) == []
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["level_of_theory_check"]}


@pytest.mark.usefixtures("stub_store_artifact")
def test_declared_core_treatment_is_compared_with_the_core_the_log_reports(client) -> None:
    assert _of(_ch4(client, "CCSD(T)-F12a", core_treatment="frozen_core"), DISAGREES) == []
    (warning,) = _of(_ch4(client, "CCSD(T)-F12b", core_treatment="all_electron"), DISAGREES)
    assert warning["context"]["component"] == "core_treatment"
    assert warning["context"]["depositor_supplied"] == {"declared_value": "all_electron", "observed_value": "frozen_core"}


@pytest.mark.usefixtures("stub_store_artifact")
def test_frozen_core_is_stored_as_a_reported_setting(client) -> None:
    calc_id = _create(client, "sp", method="CCSD(T)-F12a", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    _attach(client, calc_id, CH4_LOG)
    (row,) = client._db_session.scalars(
        select(CalculationParameter).where(
            CalculationParameter.calculation_id == calc_id, CalculationParameter.canonical_key == "core.frozen"
        )
    ).all()
    assert (row.canonical_value, row.statement_kind) == ("frozen_core", ParameterStatementKind.reported)


# ---------------------------------------------------------------------------
# starting geometry of an optimisation
# ---------------------------------------------------------------------------


def _create_n2h3_opt(client) -> int:
    return _create(
        client, "opt", method="CCSD(T)", basis="aug-cc-pVTZ", smiles="N[NH]", multiplicity=2, xyz=_xyz("NNHHH")
    )


@pytest.mark.usefixtures("stub_store_artifact")
def test_optimisation_log_gives_the_starting_geometry_and_earns_no_warning(client) -> None:
    calc_id = _create_n2h3_opt(client)
    warnings = _attach(client, calc_id, OPTG_LOG)
    assert _of(warnings, COVERAGE) == []
    assert _of(warnings, DISAGREES) == []

    (link,) = client._db_session.scalars(
        select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
    ).all()
    assert link.source is CalculationInputGeometrySource.extracted_from_artifact
    atoms = client._db_session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == link.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [a.element.strip() for a in atoms] == ["N", "N", "H", "H", "H"]
    assert (atoms[2].x, atoms[2].y, atoms[2].z) == pytest.approx((0.34120000, -0.19564900, -0.27706100), abs=1e-7)


@pytest.mark.usefixtures("stub_store_artifact")
def test_optimisation_log_whose_echoed_geometry_is_not_the_one_run_names_the_starting_geometry(client) -> None:
    log = OPTG_LOG.replace(b" N      -1.38277000", b" N      -1.48277000", 1)
    assert log != OPTG_LOG
    calc_id = _create_n2h3_opt(client)
    (coverage,) = _of(_attach(client, calc_id, log), COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["input_geometry"]}
    assert client._db_session.scalars(
        select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
    ).all() == []


# ---------------------------------------------------------------------------
# single-point energy
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stub_store_artifact")
def test_plain_ccsd_t_single_point_is_read_in_full(client) -> None:
    calc_id = _create(
        client, "sp", method="CCSD(T)", basis="aug-cc-pVQZ", smiles="NN", xyz=_xyz("NNHHHH"), sp_energy=CCSD_T_ENERGY
    )
    warnings = _attach(client, calc_id, CCSD_T_LOG)
    assert _of(warnings, COVERAGE) == []
    assert MISMATCH not in [w["code"] for w in warnings]


@pytest.mark.usefixtures("stub_store_artifact")
def test_plain_ccsd_t_energy_that_differs_from_the_log_is_warned(client) -> None:
    calc_id = _create(
        client, "sp", method="CCSD(T)", basis="aug-cc-pVQZ", smiles="NN", xyz=_xyz("NNHHHH"), sp_energy=CCSD_T_ENERGY + 0.01
    )
    assert MISMATCH in [w["code"] for w in _attach(client, calc_id, CCSD_T_LOG)]


@pytest.mark.usefixtures("stub_store_artifact")
def test_mrci_f12_energy_is_still_named_as_not_read(client) -> None:
    calc_id = _create(
        client, "sp", method="MRCI-F12+Q", basis="aug-cc-pVTZ-F12", smiles="[NH2]", multiplicity=2, xyz=_xyz("NHH"),
        sp_energy=-55.81675073,
    )
    warnings = _attach(client, calc_id, MRCI_F12_LOG)
    assert _of(warnings, DISAGREES) == []
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["single_point_energy"]}
