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


def _fields(body: dict) -> list[str]:
    """Where each copy points: the calculation's own artifacts, so the copies can be told apart."""
    return sorted(w["field"] for w in body["warnings"] if w["code"] == CODE)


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
    assert _fields(resp.json()) == [f"calculations['{key}'].artifacts" for key in KEYS]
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
    assert _fields(resp.json()) == [f"calculations['{key}'].artifacts" for key in KEYS]


@pytest.mark.usefixtures("stub_store_artifact")
def test_computed_reaction_keeps_a_calculations_warnings_together_when_it_has_two_artifacts(client) -> None:
    """A deck and a log on one calculation: every warning stored is placed on that calculation."""
    from tests.workflows.test_computed_reaction_upload import _payload_with_aec_carriers

    other = {"kind": "output_log", "filename": "link1-again.log", "content_base64": _log()["content_base64"]}
    deck = {
        "kind": "input",
        "filename": "job2.gjf",
        "content_base64": base64.b64encode(
            b"%mem=2GB\n# sp wb97xd/def2svp geom=allcheck guess=read int=finegrid scf=verytight\n\nwater\n\n0 1\n"
        ).decode("ascii"),
    }
    payload = _payload_with_aec_carriers()
    first = _sp("sp-a", geometry_key="ch4-geom")
    first["artifacts"] = [deck, _log(), other]
    payload["species"][2]["calculations"] = [first]
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text

    warnings = list(client._db_session.scalars(select(DepositWarning).where(DepositWarning.code.is_not(None))).all())
    assert warnings
    assert all(w.record_type is not None and w.record_id is not None for w in warnings), [w.code for w in warnings]
    calc = client._db_session.get(Calculation, _calculation_id(client, "link1.log"))
    assert [s.state for s in build_effective_settings(client._db_session, calc)]


def _calculation_id(client, filename: str) -> int:
    from app.db.models.calculation import CalculationArtifact

    return client._db_session.scalars(
        select(CalculationArtifact.calculation_id).where(CalculationArtifact.filename == filename)
    ).one()
