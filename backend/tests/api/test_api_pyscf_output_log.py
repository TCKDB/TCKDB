"""A PySCF output log, end to end through the upload routes: stored on its banner, nothing read from it."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.calculation import Calculation, CalculationArtifact
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.db.models.species import SpeciesEntry
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (a fixture)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "pyscf"
BANNERED = [
    "success_closed_shell_opt.pyscf.log",
    "success_open_shell_freq.pyscf.log",
    "failed_opt_not_converged.pyscf.log",
    "failed_scf_not_converged.pyscf.log",
]
TRACEBACK = "failed_exception.pyscf.log"
CODE = "output_log_not_fully_read"
REFUSAL = "output_log_signature_unrecognized"

pytestmark = pytest.mark.usefixtures("stub_store_artifact")

WATER_XYZ = "3\nwater\nO 0.0 0.0 0.13\nH 0.0 0.77 -0.47\nH 0.0 -0.77 -0.47"
OH_XYZ = "2\nOH\nO 0.0 0.0 0.0\nH 0.0 0.0 0.9738"
LEVEL = {"method": "B3LYP", "basis": "STO-3G"}
RELEASE = {"name": "PySCF", "version": "2.13.1"}


def _artifact(name: str, *, kind: str = "output_log", filename: str | None = None) -> dict:
    data = (FIXTURES / name).read_bytes()
    return {"kind": kind, "filename": filename or name, "content_base64": base64.b64encode(data).decode("ascii")}


def _create(client) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": WATER_XYZ},
            "calculation": {"type": "opt", "software_release": RELEASE, "level_of_theory": LEVEL, "opt_result": {"converged": True}},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _count(client, model) -> int:
    return client._db_session.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("name", BANNERED)
def test_a_bannered_log_is_accepted_through_the_standalone_route(client, name) -> None:
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    (row,) = client._db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.calculation_id == calc_id))
    assert row.kind.value == "output_log"


@pytest.mark.parametrize("name", BANNERED)
def test_a_stored_pyscf_log_earns_the_not_fully_read_warning_naming_pyscf(client, name) -> None:
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == CODE]
    assert warning["context"]["program"] == "pyscf"
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "PySCF" in warning["message"]

    (stored,) = client._db_session.scalars(
        select(DepositWarning).where(
            DepositWarning.code == CODE,
            DepositWarning.record_type == SubmissionRecordType.calculation,
            DepositWarning.record_id == calc_id,
        )
    )
    assert stored.context["program"] == "pyscf" and stored.message == warning["message"]


def test_a_traceback_is_refused_as_an_output_log_and_nothing_is_stored(client, stub_store_artifact) -> None:  # noqa: F811
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(TRACEBACK)]})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == REFUSAL
    assert "pyscf" in body["context"]["supported"] and body["context"]["window_bytes"] == 4096
    assert _count(client, CalculationArtifact) == 0
    assert stub_store_artifact == []


def test_the_same_traceback_is_accepted_as_ancillary_under_a_txt_name(client) -> None:
    calc_id = _create(client)
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [_artifact(TRACEBACK, kind="ancillary", filename="failed_exception.txt")]},
    )
    assert resp.status_code == 201, resp.text
    assert _count(client, CalculationArtifact) == 1


def _bundle(log: dict) -> dict:
    return {
        "species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": OH_XYZ},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": RELEASE,
                    "level_of_theory": LEVEL,
                    "opt_result": {"converged": True},
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": RELEASE,
                        "level_of_theory": LEVEL,
                        "freq_result": {"n_imag": 0},
                        "artifacts": [log],
                    }
                ],
            }
        ],
    }


def test_a_bundle_with_an_inline_pyscf_freq_log_is_accepted(client) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(_artifact("success_open_shell_freq.pyscf.log")))
    assert resp.status_code == 201, resp.text
    calc_id = resp.json()["conformers"][0]["additional_calculations"][0]["calculation_id"]
    (row,) = client._db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.calculation_id == calc_id))
    assert row.kind.value == "output_log"
    stored = client._db_session.scalars(
        select(DepositWarning).where(
            DepositWarning.code == CODE,
            DepositWarning.record_type == SubmissionRecordType.calculation,
            DepositWarning.record_id == calc_id,
        )
    ).all()
    assert len(stored) == 1
    assert stored[0].context["program"] == "pyscf"


def test_a_bundle_with_an_inline_traceback_log_is_refused_whole(client, stub_store_artifact) -> None:  # noqa: F811
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(_artifact(TRACEBACK)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == REFUSAL
    assert "pyscf" in resp.json()["context"]["supported"]
    assert _count(client, CalculationArtifact) == 0
    assert _count(client, Calculation) == 0
    assert _count(client, SpeciesEntry) == 0
    assert stub_store_artifact == []
