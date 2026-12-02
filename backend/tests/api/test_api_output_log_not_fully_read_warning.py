"""``output_log_not_fully_read``: an output log TCKDB stores but does not read in full earns one warning per
calculation, naming the program and what was not read, returned with the upload and stored on the calculation."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import (  # noqa: F401  (stub_store_artifact is a fixture)
    CH4_ENERGY,
    CH4_LOG,
    XYZ_CH4,
    stub_store_artifact,
)

CODE = "output_log_not_fully_read"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
QCHEM_LOG = (
    b"                  Welcome to Q-Chem\n"
    b"     A Quantum Leap Into The Future Of Chemistry\n"
    b" Total energy in the final basis set =      -40.5183892000\n"
)
MOLPRO_MRCI_F12_LOG = (
    b" ***  PROGRAM SYSTEM MOLPRO  ***\n"
    b" Variables initialized (1), CPU time= 0.00 sec\n"
    b" ***,dummy\n"
    b" memory,752,m;\n"
    b" basis=aug-cc-pvtz-f12\n"
    b" {rhf; wf,10,1,0}\n"
    b" {mrci-f12; wf,10,1,0}\n"
    b" Commands initialized (1), CPU time= 0.00 sec\n"
    b" Cluster corrected energies  -40.11111111 (Davidson, relaxed reference)\n"
)
PSI4_LOG = (FIXTURES / "psi4" / "opt_freq_singlet.out").read_bytes()
XTB_LOG = (FIXTURES / "xtb" / "opt_freq_gfn2_ethanol.out").read_bytes()
EVERYTHING = ["charge_multiplicity", "level_of_theory_check", "program_version", "settings"]


def _log(content: bytes, filename: str = "job.out") -> dict:
    return {"kind": "output_log", "filename": filename, "content_base64": base64.b64encode(content).decode("ascii")}


def _calculation(calc_type: str, software: str, *, sp_energy: float | None = -40.5) -> dict:
    calc: dict = {
        "type": calc_type,
        "software_release": {"name": software, "version": "1.0"},
        "level_of_theory": {"method": "CCSD(T)-F12", "basis": "cc-pVTZ-F12"},
    }
    if calc_type == "sp" and sp_energy is not None:
        calc["sp_result"] = {"electronic_energy_hartree": sp_energy}
    if calc_type == "opt":
        calc["opt_result"] = {"converged": True}
    if calc_type == "freq":
        calc["freq_result"] = {"n_imag": 0}
    return calc


def _create(client, calc_type: str, software: str, *, sp_energy: float | None = -40.5) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": XYZ_CH4},
            "calculation": _calculation(calc_type, software, sp_energy=sp_energy),
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, *logs: bytes) -> list[dict]:
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [_log(content, f"job{i}.out") for i, content in enumerate(logs)]},
    )
    assert resp.status_code == 201, resp.text
    return [w for w in resp.json()["warnings"] if w["code"] == CODE]


def _stored(client, calc_id: int) -> list[DepositWarning]:
    return list(
        client._db_session.scalars(
            select(DepositWarning).where(
                DepositWarning.code == CODE,
                DepositWarning.record_type == SubmissionRecordType.calculation,
                DepositWarning.record_id == calc_id,
            )
        ).all()
    )


@pytest.mark.usefixtures("stub_store_artifact")
def test_qchem_log_is_stored_and_the_depositor_is_told_nothing_was_read(client) -> None:
    calc_id = _create(client, "sp", "Q-Chem")
    (warning,) = _attach(client, calc_id, QCHEM_LOG)

    assert warning["field"] == "artifacts"
    assert warning["context"] == {"program": "qchem", "not_read": sorted([*EVERYTHING, "single_point_energy"])}
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "Q-Chem" in warning["message"] and "the single-point energy" in warning["message"]

    (stored,) = _stored(client, calc_id)
    assert stored.message == warning["message"]
    assert stored.context == warning["context"]

    ref = client._db_session.get(Calculation, calc_id).public_ref
    read = client.get(f"/api/v1/scientific/calculations/{ref}")
    assert read.status_code == 200, read.text[:500]
    (record_warnings,) = [r for r in read.json()["record_warnings"] if r["record_ref"] == ref]
    assert CODE in [item["code"] for item in record_warnings["items"]]


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("calc_type", "sp_energy", "extra"),
    [
        ("sp", -40.5, ["single_point_energy"]),
        ("sp", None, []),
        ("opt", None, ["input_geometry"]),
        ("freq", None, ["hessian"]),
    ],
)
def test_only_what_applies_to_the_calculation_type_is_named(client, calc_type, sp_energy, extra) -> None:
    calc_id = _create(client, calc_type, "Q-Chem", sp_energy=sp_energy)
    (warning,) = _attach(client, calc_id, QCHEM_LOG)
    assert warning["context"]["not_read"] == sorted([*EVERYTHING, *extra])


@pytest.mark.usefixtures("stub_store_artifact")
def test_two_logs_of_one_calculation_earn_one_warning(client) -> None:
    calc_id = _create(client, "opt", "Q-Chem")
    (warning,) = _attach(client, calc_id, QCHEM_LOG, QCHEM_LOG + b"second\n")
    assert warning["context"]["program"] == "qchem"
    assert len(_stored(client, calc_id)) == 1


@pytest.mark.usefixtures("stub_store_artifact")
def test_psi4_log_gives_charge_and_multiplicity_only(client) -> None:
    calc_id = _create(client, "opt", "Psi4")
    (warning,) = _attach(client, calc_id, PSI4_LOG)
    assert warning["context"] == {
        "program": "psi4",
        "not_read": ["input_geometry", "level_of_theory_check", "program_version", "settings"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_xtb_log_gives_the_program_version_only(client) -> None:
    calc_id = _create(client, "freq", "xtb")
    (warning,) = _attach(client, calc_id, XTB_LOG)
    assert warning["context"] == {
        "program": "xtb",
        "not_read": ["charge_multiplicity", "hessian", "level_of_theory_check", "settings"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_molpro_ccsd_t_f12_single_point_is_read_but_its_level_is_not_checked(client) -> None:
    calc_id = _create(client, "sp", "Molpro", sp_energy=CH4_ENERGY)
    (warning,) = _attach(client, calc_id, CH4_LOG)
    assert warning["context"] == {"program": "molpro", "not_read": ["level_of_theory_check"]}


@pytest.mark.usefixtures("stub_store_artifact")
def test_molpro_mrci_f12_single_point_energy_is_named_as_not_read(client) -> None:
    calc_id = _create(client, "sp", "Molpro")
    (warning,) = _attach(client, calc_id, MOLPRO_MRCI_F12_LOG)
    assert warning["context"] == {
        "program": "molpro",
        "not_read": ["level_of_theory_check", "single_point_energy"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("software", "fixture", "calc_type"),
    [
        ("Gaussian", "gaussian/sp_ub3lyp_g16.log", "opt"),
        ("ORCA", "orca/sp_dlpno_ccsdt_orca.out", "opt"),
    ],
)
def test_fully_read_programs_earn_no_warning(client, software, fixture, calc_type) -> None:
    calc_id = _create(client, calc_type, software)
    assert _attach(client, calc_id, (FIXTURES / fixture).read_bytes()) == []
    assert _stored(client, calc_id) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_input_deck_alone_earns_no_warning(client) -> None:
    calc_id = _create(client, "opt", "Q-Chem")
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [{**_log(b"$molecule\n0 1\nC 0 0 0\n$end\n", "job.in"), "kind": "input"}]},
    )
    assert resp.status_code == 201, resp.text
    assert CODE not in [w["code"] for w in resp.json()["warnings"]]


def _bundle(software: str, log: bytes) -> dict:
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": XYZ_CH4},
                "primary_calculation": {"key": "opt0", **_calculation("opt", software)},
                "additional_calculations": [
                    {"key": "sp0", **_calculation("sp", software), "artifacts": [_log(log, "sp0.out")]}
                ],
            }
        ],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_inline_log_in_a_computed_species_upload_is_warned_on_its_calculation(client) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle("Q-Chem", QCHEM_LOG))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    (warning,) = [w for w in body["warnings"] if w["code"] == CODE]
    assert warning["field"] == "calculations['sp0'].artifacts"
    assert warning["context"] == {"program": "qchem", "not_read": sorted([*EVERYTHING, "single_point_energy"])}
    sp_id = body["conformers"][0]["additional_calculations"][0]["calculation_id"]
    (stored,) = _stored(client, sp_id)
    assert stored.message == warning["message"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_inline_log_in_a_computed_reaction_upload_is_warned_on_its_calculation(client) -> None:
    from tests.api.test_api_scheme_frequency_level import _payload_with_aec_carriers

    payload = _payload_with_aec_carriers()
    species = payload["species"][0]
    species["calculations"].append(
        {
            "key": "nwchem-freq",
            "type": "freq",
            "geometry_key": species["calculations"][0].get("geometry_key"),
            "software_release": {"name": "NWChem", "version": "7.2"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "artifacts": [_log(b" Northwest Computational Chemistry Package (NWChem) 7.2.0\n", "freq.out")],
        }
    )
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == CODE]
    assert warning["field"] == "calculations['nwchem-freq'].artifacts"
    assert warning["context"] == {"program": "nwchem", "not_read": sorted([*EVERYTHING, "hessian"])}
    (stored,) = client._db_session.scalars(select(DepositWarning).where(DepositWarning.code == CODE)).all()
    assert stored.record_type is SubmissionRecordType.calculation
    assert client._db_session.get(Calculation, stored.record_id).type.value == "freq"
