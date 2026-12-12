"""The pressure-dependent network route reads the output logs it stores, as the other upload routes do.

A log attached to a calculation of a network deposit goes through the same readers as on the bundle routes: the
parsed values, the checks and the one ``output_log_not_fully_read`` warning per calculation come back with the
upload and are stored on the calculation. A file the readers do not handle is still stored and named in that warning.
Arkane's own ``output.py`` and ``arkane.log`` cannot be attached at all, and the refusal says so.
"""

from __future__ import annotations

import base64
import copy
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message
from tckdb_schemas.fragments.artifact import ArtifactIn

from app.db.models.calculation import Calculation, CalculationArtifact, CalculationSPResult
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from scripts.pdep_ingestion.builder import build_network_pdep_payload
from tests.api.test_api_artifact_sp_energy_hook import (  # noqa: F401  (stub_store_artifact is a fixture)
    CH4_ENERGY,
    CH4_LOG,
    stub_store_artifact,
)
from tests.scripts.test_pdep_ingestion import FIXTURE_DIR

CODE = "output_log_not_fully_read"
ROOT_FIXTURE = Path(__file__).parents[1] / "fixtures" / "pdep" / "hydrazine_data_root"
_URL = "/api/v1/uploads/networks/pdep"
NWCHEM_LOG = (
    b"                  Northwest Computational Chemistry Package (NWChem) 7.2.0\n"
    b"          Total DFT energy =      -40.5183892000\n"
)
# Every calculation of the hydrazine fixture that carries a log, with the program that wrote it.
_LOGGED = {
    "N2H4_freq": "gaussian",
    "N2H4_sp": "molpro",
    "N2H4_scan": "gaussian",
    "TS1_freq": "gaussian",
    "TS1_sp": "molpro",
}

pytestmark = pytest.mark.usefixtures("stub_store_artifact")


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")


def _payload() -> dict:
    payload, _gap = build_network_pdep_payload(FIXTURE_DIR, include_artifacts=True)
    return copy.deepcopy(payload)


def _calculation(payload: dict, key: str) -> dict:
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("key") == key and "artifacts" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    (calculation,) = found
    return calculation


def _deposit(client, payload: dict) -> dict:
    response = client.post(_URL, json=payload)
    assert response.status_code == 201, response.text[:600]
    return response.json()


def _coverage(body: dict) -> dict[str, dict]:
    """The returned ``output_log_not_fully_read`` warnings by the calculation key their field names."""
    return {w["field"].split("'")[1]: w for w in body["warnings"] if w["code"] == CODE}




def test_each_calculation_with_logs_gets_one_warning_naming_the_program_and_what_was_not_read(client) -> None:
    coverage = _coverage(_deposit(client, _payload()))

    assert {key: w["context"]["program"] for key, w in coverage.items()} == _LOGGED
    for key, warning in coverage.items():
        assert warning["field"] == f"calculations['{key}'].artifacts"
        assert warning["message"] == render_message(CODE, warning["context"])
        assert set(warning["context"]) == {"program", "not_read"}
    # A freq log is not read for a Hessian where no input geometry binds it; an sp log for its energy.
    assert "hessian" in coverage["N2H4_freq"]["context"]["not_read"]
    assert "single_point_energy" in coverage["N2H4_sp"]["context"]["not_read"]
    assert "single_point_energy" not in coverage["N2H4_freq"]["context"]["not_read"]


def test_the_warnings_are_stored_on_their_calculations(client, db_session) -> None:
    coverage = _coverage(_deposit(client, _payload()))

    rows = db_session.scalars(
        select(DepositWarning).where(
            DepositWarning.code == CODE, DepositWarning.record_type == SubmissionRecordType.calculation
        )
    ).all()
    assert len(rows) == len(_LOGGED)
    by_field = {row.field: row for row in rows}
    for key, warning in coverage.items():
        row = by_field[warning["field"]]
        assert (row.message, row.context) == (warning["message"], warning["context"])
        calculation = db_session.get(Calculation, row.record_id)
        assert calculation is not None
        stored = db_session.scalars(
            select(CalculationArtifact).where(CalculationArtifact.calculation_id == calculation.id)
        ).all()
        assert len(stored) == 1, key


def test_logs_found_under_a_separate_data_root_are_read_by_the_server(client, db_session) -> None:
    run = ROOT_FIXTURE / "run"
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True, data_root=ROOT_FIXTURE / "data_MRCI")

    body = _deposit(client, copy.deepcopy(payload))

    assert {key: w["context"]["program"] for key, w in _coverage(body).items()} == _LOGGED
    filled = [w for w in body["warnings"] if w["code"] == "software_release_version_filled_from_artifact"]
    assert len(filled) == 2
    assert {w["context"]["version"] for w in filled} == {"2022.2"}
    assert {w["context"]["depositor_supplied"]["declared_software"] for w in filled} == {"Molpro"}
    stored = db_session.scalars(select(CalculationArtifact)).all()
    assert len(stored) == len(_LOGGED)
    assert {row.filename for row in stored} == {"freq.out", "sp.out", "scan.out"}


def test_a_version_the_declared_release_lacked_is_read_from_the_log_of_the_network_deposit(client, db_session) -> None:
    body = _deposit(client, _payload())

    filled = [w for w in body["warnings"] if w["code"] == "software_release_version_filled_from_artifact"]
    assert len(filled) == 2
    assert {w["context"]["version"] for w in filled} == {"2022.2"}
    assert {w["context"]["depositor_supplied"]["declared_software"] for w in filled} == {"Molpro"}

    # Its field names no calculation, so the calculation it was read for is what places it.
    rows = db_session.scalars(
        select(DepositWarning).where(DepositWarning.code == "software_release_version_filled_from_artifact")
    ).all()
    assert len(rows) == 2
    assert {row.record_type for row in rows} == {SubmissionRecordType.calculation}
    for row in rows:
        calculation = db_session.get(Calculation, row.record_id)
        assert calculation is not None and calculation.type.value == "sp"


def test_an_energy_that_disagrees_with_its_log_is_flagged_and_kept(client, db_session) -> None:
    payload = _payload()
    sp = _calculation(payload, "N2H4_sp")
    declared = sp["sp_result"]["electronic_energy_hartree"] if "sp_result" in sp else sp["sp_electronic_energy_hartree"]
    sp["artifacts"] = [{"kind": "output_log", "filename": "sp.out", "content_base64": _b64(CH4_LOG)}]

    body = _deposit(client, payload)

    (mismatch,) = [w for w in body["warnings"] if w["code"] == "sp_energy_payload_log_mismatch"]
    assert mismatch["context"]["log_hartree"] == pytest.approx(CH4_ENERGY)
    assert mismatch["context"]["recorded_hartree"] == pytest.approx(declared)
    stored = db_session.scalars(
        select(CalculationSPResult.electronic_energy_hartree).where(
            CalculationSPResult.electronic_energy_hartree == declared
        )
    ).all()
    assert stored
    assert not db_session.scalars(
        select(CalculationSPResult).where(CalculationSPResult.electronic_energy_hartree == CH4_ENERGY)
    ).all()


def test_a_log_no_reader_handles_is_stored_and_named_in_the_warning(client, db_session) -> None:
    payload = _payload()
    freq = _calculation(payload, "N2H4_freq")
    freq["artifacts"] = [{"kind": "output_log", "filename": "freq.out", "content_base64": _b64(NWCHEM_LOG)}]

    body = _deposit(client, payload)

    warning = _coverage(body)["N2H4_freq"]
    assert warning["context"]["program"] == "nwchem"
    assert warning["context"]["not_read"] == sorted(
        ["charge_multiplicity", "hessian", "level_of_theory_check", "program_version", "settings"]
    )
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "NWChem" in warning["message"]
    stored = db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.filename == "freq.out")).all()
    assert any(row.kind.value == "output_log" and row.bytes == len(NWCHEM_LOG) for row in stored)
    (row,) = db_session.scalars(
        select(DepositWarning).where(DepositWarning.code == CODE, DepositWarning.field == warning["field"])
    ).all()
    assert row.context == warning["context"]


def test_arkane_files_cannot_be_attached_so_nothing_is_stored_for_them(client, db_session) -> None:
    run = Path(FIXTURE_DIR)
    arkane_log = (run / "arkane.log").read_bytes()
    payload = _payload()
    _calculation(payload, "N2H4_freq")["artifacts"] = [
        {"kind": "output_log", "filename": "arkane.log", "content_base64": _b64(arkane_log)}
    ]

    response = client.post(_URL, json=payload)

    assert response.status_code == 422, response.text[:400]
    assert "output_log_signature_unrecognized" in response.text
    assert db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.filename == "arkane.log")).all() == []
    for kind in ("output_log", "ancillary", "input"):
        with pytest.raises(ValidationError):
            ArtifactIn(kind=kind, filename="output.py", content_base64=_b64((run / "output.py").read_bytes()))
