"""One multi-job Gaussian log on two calculations: each calculation is told its job could not be bound, and neither
assumes the program's defaults for the settings the log leaves unstated."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.schemas.reads.scientific_calculation import EffectiveSettingState
from app.services.scientific_read.effective_settings import build_effective_settings
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (a fixture)

CODE = "output_log_job_not_bound"
LINK1 = (Path(__file__).resolve().parent.parent / "fixtures" / "gaussian" / "water_link1_g16.log").read_bytes()
G16 = {"name": "Gaussian", "version": "16"}
LEVEL = {"method": "wB97XD", "basis": "def2-SVP"}
WATER = "3\nwater\nO 0.0 0.0 0.117\nH 0.0 0.757 -0.469\nH 0.0 -0.757 -0.469"
KEYS = ("sp-a", "sp-b")


def _log() -> dict:
    return {"kind": "output_log", "filename": "link1.log", "content_base64": base64.b64encode(LINK1).decode("ascii")}


def _sp(key: str, **extra) -> dict:
    return {"key": key, "type": "sp", "software_release": G16, "level_of_theory": LEVEL, "artifacts": [_log()], **extra}


def _per_calculation(client) -> None:
    """Both calculations were told, and neither reads as an assumed default."""
    rows = list(client._db_session.scalars(select(DepositWarning).where(DepositWarning.code == CODE)).all())
    assert [r.record_type for r in rows] == [SubmissionRecordType.calculation] * len(KEYS)
    assert len({r.record_id for r in rows}) == len(KEYS)
    for row in rows:
        calc = client._db_session.get(Calculation, row.record_id)
        states = {s.setting: s.state for s in build_effective_settings(client._db_session, calc)}
        assert states and set(states.values()) == {EffectiveSettingState.not_stated}, states


def _codes(body: dict) -> list[str]:
    return [w["code"] for w in body["warnings"] if w["code"] == CODE]


@pytest.mark.usefixtures("stub_store_artifact")
def test_computed_species_tells_each_calculation_its_job_was_not_bound(client) -> None:
    resp = client.post(
        "/api/v1/uploads/computed-species",
        json={
            "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
            "conformers": [
                {
                    "key": "c0",
                    "geometry": {"xyz_text": WATER},
                    "primary_calculation": {
                        "key": "opt0",
                        "type": "opt",
                        "software_release": G16,
                        "level_of_theory": LEVEL,
                        "opt_result": {"converged": True},
                    },
                    "additional_calculations": [
                        {**_sp(key), "sp_result": {"electronic_energy_hartree": -76.0}} for key in KEYS
                    ],
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    assert _codes(resp.json()) == [CODE, CODE]
    _per_calculation(client)


@pytest.mark.usefixtures("stub_store_artifact")
def test_computed_reaction_tells_each_calculation_its_job_was_not_bound(client) -> None:
    from tests.workflows.test_computed_reaction_upload import _payload_with_aec_carriers

    payload = _payload_with_aec_carriers()
    payload["species"][2]["calculations"] = [_sp(key, geometry_key="ch4-geom") for key in KEYS]
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    assert _codes(resp.json()) == [CODE, CODE]
    _per_calculation(client)
