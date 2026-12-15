"""A TeraChem output log, end to end through the upload routes: stored on its banner, nothing read from it."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.calculation import CalculationArtifact
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (a fixture)

# Nothing is read from a TeraChem log, so its molecule, level and outcome are not checked against the calculation.
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "terachem"
LOGS = [
    "ethane_minimize_output.out",
    "failed_freq_job.out",
    "formaldehyde_freq_output.out",
    "formaldehyde_sp_terachem_output.out",
]
CODE = "output_log_not_fully_read"
REFUSAL = "output_log_signature_unrecognized"

pytestmark = pytest.mark.usefixtures("stub_store_artifact")

FORMALDEHYDE_XYZ = "4\nformaldehyde\nC 0.0 0.0 -0.53\nO 0.0 0.0 0.68\nH 0.0 0.93 -1.11\nH 0.0 -0.93 -1.11"
LEVEL = {"method": "B3LYP", "basis": "6-31G*"}
RELEASE = {"name": "TeraChem", "version": "1.9-2018.07-dev"}


def _artifact(name: str, *, kind: str = "output_log", filename: str | None = None) -> dict:
    data = (FIXTURES / name).read_bytes()
    return {"kind": kind, "filename": filename or name, "content_base64": base64.b64encode(data).decode("ascii")}


def _create(client) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "C=O", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": FORMALDEHYDE_XYZ},
            "calculation": {"type": "opt", "software_release": RELEASE, "level_of_theory": LEVEL, "opt_result": {"converged": True}},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _count(client, model) -> int:
    return client._db_session.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("name", LOGS)
def test_a_terachem_log_is_accepted_through_the_standalone_route(client, name) -> None:
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    (row,) = client._db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.calculation_id == calc_id))
    assert row.kind.value == "output_log"


@pytest.mark.parametrize("name", LOGS)
def test_a_stored_terachem_log_earns_the_not_fully_read_warning_naming_terachem(client, name) -> None:
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == CODE]
    assert warning["context"]["program"] == "terachem"
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "TeraChem" in warning["message"]

    (stored,) = client._db_session.scalars(
        select(DepositWarning).where(
            DepositWarning.code == CODE,
            DepositWarning.record_type == SubmissionRecordType.calculation,
            DepositWarning.record_id == calc_id,
        )
    )
    assert stored.context["program"] == "terachem" and stored.message == warning["message"]


def test_an_unbannered_text_is_refused_as_an_output_log_and_lists_terachem(client, stub_store_artifact) -> None:  # noqa: F811
    calc_id = _create(client)
    plain = {"kind": "output_log", "filename": "plain.out", "content_base64": base64.b64encode(b"no banner here\n").decode("ascii")}
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [plain]})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == REFUSAL
    assert "terachem" in body["context"]["supported"]
    assert _count(client, CalculationArtifact) == 0
    assert stub_store_artifact == []


def _bundle(log: dict) -> dict:
    return {
        "species_entry": {"smiles": "C=O", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": FORMALDEHYDE_XYZ},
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


@pytest.mark.parametrize("name", LOGS)
def test_a_bundle_with_an_inline_terachem_log_is_accepted(client, name) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(_artifact(name)))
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
    assert stored[0].context["program"] == "terachem"
