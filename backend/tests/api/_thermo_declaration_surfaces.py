"""One thermo record, posted to every route that creates one, with its target or enthalpy reference left out.

Shared by the tests that pin what each route does when a thermo record does not state ``thermodynamic_target`` or
``enthalpy_reference_kind``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from app.api.error_contract import CodedValueError
from app.db.models.upload_job import UploadJob
from app.workers import upload_worker
from tests.api.test_api_bundle_thermo_and_scf_provenance import _reaction_bundle, _species_bundle

EQUILIBRIUM = {"kind": "equilibrium_ensemble"}
FORMATION = "formation_298k"
EXAMPLE_BUNDLE = Path(__file__).resolve().parents[3] / "examples" / "bundles" / "thermo-bundle.json"

NASA = {
    "t_low": 200,
    "t_mid": 1000,
    "t_high": 3000,
    **{f"{prefix}{i}": 1.0 for prefix in ("a", "b") for i in range(1, 8)},
}
NASA9 = [
    {
        "interval_index": 1,
        "t_min_k": 200.0,
        "t_max_k": 1000.0,
        **{f"a{i}": float(i) for i in range(1, 10)},
    }
]
WILHOIT = {
    "cp0_j_mol_k": 33.3,
    "cp_inf_j_mol_k": 108.9,
    "b_k": 500.0,
    "a0": -1.5,
    "a1": 2.5,
    "a2": -0.3,
    "a3": 0.1,
    "h0_kj_mol": -241.8,
}

#: Every kind of enthalpy content the shared rule counts, by name.
CONTENT = {
    "no_enthalpy": {},
    "h298": {"h298_kj_mol": 0.0},
    "nasa": {"nasa": NASA},
    "point_h": {"points": [{"temperature_k": 400, "h_kj_mol": -74.5}]},
    "point_g": {"points": [{"temperature_k": 400, "g_kj_mol": -90.0}]},
    "nasa9": {"nasa9_intervals": NASA9},
    "wilhoit": {"wilhoit": WILHOIT},
}
#: Contents a computed-species or computed-reaction thermo block cannot carry.
STANDALONE_ONLY = {"nasa9", "wilhoit"}

ROUTES = (
    "uploads/thermo",
    "uploads/computed-species",
    "uploads/computed-reaction",
    "jobs/thermo",
    "jobs/computed-reaction",
    "bundles/dry-run",
    "bundles/submit",
)
#: The routes whose thermo block is the standalone request (every shape of content).
STANDALONE_ROUTES = ("uploads/thermo", "jobs/thermo", "bundles/dry-run", "bundles/submit")
#: Routes that store a record the response can be read back from.
STORING_ROUTES = ("uploads/thermo", "uploads/computed-species", "uploads/computed-reaction", "bundles/submit")


def thermo_block(
    route: str, *, target: Any = "absent", reference: Any = "absent", content: str = "h298"
) -> dict:
    """The payload for ``route`` carrying one thermo block.

    ``target`` and ``reference`` are ``"absent"`` (key left out), ``None`` (sent as ``null``) or the value to send.
    The block always carries a 298 K entropy, so a block with no enthalpy content still has content to store.
    """
    block: dict[str, Any] = {"s298_j_mol_k": 188.8, **copy.deepcopy(CONTENT[content])}
    if target != "absent":
        block["thermodynamic_target"] = target
    if reference != "absent":
        block["enthalpy_reference_kind"] = reference
    if route in ("uploads/computed-species",):
        return _species_bundle(thermo=block)
    if route in ("uploads/computed-reaction", "jobs/computed-reaction"):
        bundle = _reaction_bundle()
        bundle["species"][0]["thermo"] = block
        return bundle
    block = {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}, "scientific_origin": "computed", **block}
    if route.startswith("bundles/"):
        bundle = json.loads(EXAMPLE_BUNDLE.read_text(encoding="utf-8"))
        bundle["records"]["thermo_uploads"][0] = block
        return bundle
    return block


def post(client, db_session, route: str, payload: dict) -> list[dict]:
    """Post ``payload`` to ``route``, expect it accepted, and return the warnings it reports.

    A job route is run to completion and the warnings are read from the job's result.
    """
    response = client.post(f"/api/v1/{route}", json=payload)
    if route.startswith("jobs/"):
        assert response.status_code == 202, response.text
        job = db_session.get(UploadJob, response.json()["job_id"])
        upload_worker.run_one_job(db_session, job)
        result = client.get(f"/api/v1/jobs/{job.id}")
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "complete", result.text
        return result.json()["result"]["warnings"]
    if route == "bundles/dry-run":
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["bundle_valid"] is True, body["messages"]
        return [m for m in body["messages"] if m["level"] == "warning"]
    assert response.status_code == 201, response.text
    if route == "bundles/submit":
        return [m for m in response.json()["messages"] if m["level"] == "warning"]
    return response.json()["warnings"]


def refusal_code(client, db_session, route: str, payload: dict) -> str:
    """Post ``payload`` to ``route``, expect it refused, and return the code it is refused by.

    A request the schema refuses is a 422. A job whose payload parses is accepted and fails when run, and a dry run
    answers 200 with the refusal as an error message.
    """
    response = client.post(f"/api/v1/{route}", json=payload)
    if response.status_code == 422:
        return response.json()["code"]
    if route.startswith("jobs/"):
        assert response.status_code == 202, response.text
        job = db_session.get(UploadJob, response.json()["job_id"])
        try:
            upload_worker.run_one_job(db_session, job)
        except CodedValueError as refused:
            return refused.code
        raise AssertionError(f"job {job.id} was not refused: {job.status}")
    assert route == "bundles/dry-run" and response.status_code == 200, response.text
    body = response.json()
    assert body["bundle_valid"] is False
    (error,) = [m for m in body["messages"] if m["level"] == "error"]
    return error["code"]


def warning_fields(warnings: list[dict], code: str) -> list[str]:
    return [w["field"] for w in warnings if w["code"] == code]
