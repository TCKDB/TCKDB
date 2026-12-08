"""Producer responses name their records by public ref; the two path routes take it only.

``POST /submissions/{submission_ref}/rights-attestations`` and
``POST /calculations/{calculation_ref}/artifacts`` take the public ref, not a row id. Every
upload response returns the ``sub_`` / ``calc_`` ref, and the routes take
that ref only: a row id is refused with 422 ``invalid_handle``.

Two halves, both of which must fail when the rule is broken:

* every producer response that carries a ``submission_id`` or a calculation id
  carries the ref beside it, and the ref is the row's real ``public_ref``;
* both routes refuse a row id (in any spelling) and apply the ownership,
  approval-freeze and role checks to a ref.
"""

from __future__ import annotations

import base64
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select

from app.db.models.calculation import Calculation
from app.db.models.common import (
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.submission import Submission
from app.db.models.submission_rights import SubmissionRightsAttestation
from tests.api.test_api_bundle_submit import ENDPOINT as BUNDLE_ENDPOINT
from tests.api.test_api_bundle_submit import _load_bundle
from tests.api.test_api_kfir_rxn import _BUNDLE as COMPUTED_REACTION_BUNDLE
from tests.api.test_api_network_reads import _pdep_payload
from tests.api.test_api_provenance_warnings import _kinetics_payload
from tests.api.test_api_statmech_upload import _statmech_payload
from tests.api.test_api_transport_upload import _transport_payload
from tests.api.test_api_upload_computed_species import _hydrogen_bundle_payload
from tests.api.test_api_uploads import _reaction_payload, _transition_state_payload

CONFORMER = {
    "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
    "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"},
    "calculation": {
        "type": "sp",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
    },
    "label": "h-conf-578",
}
THERMO = {
    "enthalpy_reference_kind": "formation_298k",
    "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
    "scientific_origin": "computed",
    "h298_kj_mol": 217.998,
    "thermodynamic_target": {"kind": "equilibrium_ensemble"},
}
ARTIFACT = {
    "artifacts": [
        {
            "kind": "ancillary",
            "filename": "note.txt",
            "content_base64": base64.b64encode(b"hello-578").decode("ascii"),
        }
    ]
}


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )


def _sub_ref_of(db_session, submission_id: int) -> str:
    return db_session.get(Submission, submission_id).public_ref


# ---------------------------------------------------------------------------
# 1. Responses return the refs
# ---------------------------------------------------------------------------


_UPLOAD_PAYLOADS = {
    "/api/v1/uploads/conformers": lambda: CONFORMER,
    "/api/v1/uploads/thermo": lambda: THERMO,
    "/api/v1/uploads/statmech": _statmech_payload,
    "/api/v1/uploads/transport": _transport_payload,
    "/api/v1/uploads/reactions": _reaction_payload,
    "/api/v1/uploads/kinetics": _kinetics_payload,
    "/api/v1/uploads/networks": lambda: {"name": "example network"},
    "/api/v1/uploads/networks/pdep": _pdep_payload,
    "/api/v1/uploads/transition-states": _transition_state_payload,
    "/api/v1/uploads/computed-species": _hydrogen_bundle_payload,
    "/api/v1/uploads/computed-reaction": lambda: COMPUTED_REACTION_BUNDLE,
    "/api/v1/jobs/transport": _transport_payload,
}


@pytest.mark.parametrize("route", list(_UPLOAD_PAYLOADS))
def test_upload_and_job_responses_carry_the_submission_ref(
    client, db_session, route
) -> None:
    resp = client.post(route, json=_UPLOAD_PAYLOADS[route]())
    assert resp.status_code in (201, 202), resp.text
    body = resp.json()
    assert body["submission_id"] is not None
    assert body["submission_ref"] is not None and body["submission_ref"].startswith("sub_")
    assert body["submission_ref"] == _sub_ref_of(db_session, body["submission_id"])


def test_bundle_submit_response_carries_the_submission_ref(client, db_session) -> None:
    resp = client.post(BUNDLE_ENDPOINT, json=_load_bundle("thermo-bundle.json"))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["submission_ref"] == _sub_ref_of(db_session, body["submission_id"])


def test_conformer_upload_names_its_calculation_by_ref(client, db_session) -> None:
    resp = client.post("/api/v1/uploads/conformers", json=CONFORMER)
    assert resp.status_code == 201, resp.text
    ref = resp.json()["primary_calculation"]
    row = db_session.get(Calculation, ref["calculation_id"])
    assert ref["calculation_ref"].startswith("calc_")
    assert ref["calculation_ref"] == row.public_ref


def test_computed_species_names_its_calculations_by_ref(client, db_session) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_hydrogen_bundle_payload())
    assert resp.status_code == 201, resp.text
    calc = resp.json()["conformers"][0]["primary_calculation"]
    assert calc["calculation_ref"] == db_session.get(
        Calculation, calc["calculation_id"]
    ).public_ref


def test_computed_reaction_names_every_calculation_key_by_ref(client, db_session) -> None:
    resp = client.post("/api/v1/uploads/computed-reaction", json=COMPUTED_REACTION_BUNDLE)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["calculation_keys"], "the fixture must persist calculations"
    assert body["calculation_key_refs"].keys() == body["calculation_keys"].keys()
    for key, calc_id in body["calculation_keys"].items():
        assert body["calculation_key_refs"][key] == db_session.get(
            Calculation, calc_id
        ).public_ref


def test_artifact_upload_response_carries_the_calculation_ref(client, db_session) -> None:
    conf = client.post("/api/v1/uploads/conformers", json=CONFORMER).json()
    ref = conf["primary_calculation"]["calculation_ref"]
    resp = client.post(f"/api/v1/calculations/{ref}/artifacts", json=ARTIFACT)
    assert resp.status_code == 201, resp.text
    assert resp.json()["calculation_ref"] == ref


def test_worker_job_result_carries_the_refs(client, db_session) -> None:
    """The polled job result is a producer response too."""
    from app.db.models.upload_job import UploadJob
    from app.workers.upload_worker import run_one_job

    enq = client.post("/api/v1/jobs/conformer", json=CONFORMER)
    assert enq.status_code == 202, enq.text
    assert enq.json()["submission_ref"].startswith("sub_")
    job = db_session.get(UploadJob, enq.json()["job_id"])
    run_one_job(db_session, job)
    result = job.result
    assert result["submission_ref"] == enq.json()["submission_ref"]
    calc = result["primary_calculation"]
    assert calc["calculation_ref"] == db_session.get(
        Calculation, calc["calculation_id"]
    ).public_ref


def test_worker_computed_reaction_job_result_carries_the_refs(client, db_session) -> None:
    """The computed-reaction job's polled result names each calc key by ref."""
    from app.db.models.upload_job import UploadJob
    from app.workers.upload_worker import run_one_job

    enq = client.post("/api/v1/jobs/computed-reaction", json=COMPUTED_REACTION_BUNDLE)
    assert enq.status_code == 202, enq.text
    job = db_session.get(UploadJob, enq.json()["job_id"])
    run_one_job(db_session, job)
    result = job.result
    assert result["submission_ref"] == enq.json()["submission_ref"]
    assert "result_unavailable" not in result, result
    assert result["calculation_keys"], "the fixture must persist calculations"
    assert result["calculation_key_refs"].keys() == result["calculation_keys"].keys()
    for key, calc_id in result["calculation_keys"].items():
        assert result["calculation_key_refs"][key] == db_session.get(
            Calculation, calc_id
        ).public_ref


def test_every_producer_response_model_pairs_its_ids_with_refs() -> None:
    """A new producer response cannot return a bare submission/calculation id.

    Walks the response models of every producer route and requires a
    ``*_ref`` sibling for each ``submission_id`` and each calculation-id
    field, so a new upload route cannot reintroduce the gap.
    """
    path = Path(__file__).resolve().parents[2] / "scripts" / "generate_producer_contract.py"
    spec = importlib.util.spec_from_file_location("generate_producer_contract", path)
    generator = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("generate_producer_contract", generator)
    spec.loader.exec_module(generator)

    def models(annotation):
        out, stack = [], [annotation]
        while stack:
            cur = stack.pop()
            if isinstance(cur, type) and hasattr(cur, "model_fields"):
                out.append(cur)
                continue
            stack.extend(getattr(cur, "__args__", ()) or ())
        return out

    seen: dict[type, None] = {}

    def walk(model):
        if model in seen:
            return
        seen[model] = None
        for field in model.model_fields.values():
            for inner in models(field.annotation):
                walk(inner)

    for info in generator.discover_routes():
        route: APIRoute = info.route
        if info.category == "producer" and route.response_model is not None:
            for model in models(route.response_model):
                walk(model)

    checked = 0
    missing: list[str] = []
    for model in seen:
        fields = model.model_fields
        for name in ("submission_id", "calculation_id"):
            if name in fields:
                checked += 1
                sibling = name.replace("_id", "_ref")
                if sibling not in fields:
                    missing.append(f"{model.__name__}.{name}")
        if "calculation_keys" in fields:
            checked += 1
            if "calculation_key_refs" not in fields:
                missing.append(f"{model.__name__}.calculation_keys")
    assert checked >= 10, "the walk found almost nothing; it is checking nothing"
    # ``CalculationArtifactRead.calculation_id`` echoes a stored row on both the
    # read and write surface, where ``public_ref`` names the artifact; it is
    # deliberately left to the read-side phase of the identifier policy.
    assert sorted(missing) == ["CalculationArtifactRead.calculation_id"]


# ---------------------------------------------------------------------------
# 2. Both routes take the ref only
# ---------------------------------------------------------------------------


def _attest(client, handle, basis="depositor_agreement"):
    return client.post(
        f"/api/v1/submissions/{handle}/rights-attestations",
        json={"license": "CC-BY-4.0", "basis": basis},
    )


def test_rights_attestation_takes_the_ref(client, db_session) -> None:
    dep = client.post("/api/v1/uploads/thermo", json=THERMO).json()
    first = _attest(client, dep["submission_ref"])
    assert first.status_code == 201, first.text
    second = _attest(client, dep["submission_ref"])
    assert second.status_code == 201, second.text
    assert first.json()["submission_ref"] == dep["submission_ref"]
    # The second supersedes the first: they hit the one submission.
    assert second.json()["supersedes_attestation_ref"] == first.json()["attestation_ref"]


@pytest.mark.parametrize("spelling", ["{id}", "0{id}", "+{id}", " {id}"])
def test_rights_attestation_refuses_a_row_id(client, db_session, spelling) -> None:
    dep = client.post("/api/v1/uploads/thermo", json=THERMO).json()
    refused = _attest(client, spelling.format(id=dep["submission_id"]))
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_handle"
    # Nothing was recorded, and the ref still works.
    assert db_session.scalars(select(SubmissionRightsAttestation)).first() is None
    assert _attest(client, dep["submission_ref"]).status_code == 201


def test_rights_attestation_checks_apply_to_the_ref(
    client, login_as, _api_curator_user, _api_other_user
) -> None:
    dep = client.post("/api/v1/uploads/thermo", json=THERMO).json()
    handle = dep["submission_ref"]

    # A depositor may not make a curator-basis attestation.
    r = _attest(client, handle, basis="historical_review")
    assert r.status_code == 403
    assert r.json()["code"] == "rights_attestation_requires_curator"

    # A curator who did not deposit may not claim the depositor's agreement.
    login_as(_api_curator_user)
    r = _attest(client, handle)
    assert r.status_code == 403
    assert r.json()["code"] == "rights_attestation_not_depositor"

    # A stranger cannot see the submission at all.
    # (The view check answers first, in its own words: a depositor_agreement
    # would also be refused as "not the depositor", so pin which check spoke.)
    login_as(_api_other_user)
    stranger = _attest(client, handle)
    assert stranger.status_code == 403
    assert stranger.json()["detail"] == "Not authorized to view this submission."


def test_rights_attestation_rejects_unknown_and_mistyped_refs(client) -> None:
    unknown = _attest(client, "sub_" + "a" * 26)
    assert unknown.status_code == 404
    wrong = _attest(client, "calc_" + "a" * 26)
    assert wrong.status_code == 422
    assert wrong.json()["code"] == "handle_type_mismatch"
    assert _attest(client, "not a handle").status_code == 422


def _ref_for(client):
    conf = client.post("/api/v1/uploads/conformers", json=CONFORMER).json()
    primary = conf["primary_calculation"]
    return primary["calculation_id"], primary["calculation_ref"]


def test_artifact_upload_ownership_applies_to_the_ref(client, login_as, _api_other_user) -> None:
    calc_id, ref = _ref_for(client)
    url = f"/api/v1/calculations/{ref}/artifacts"
    ok = client.post(url, json=ARTIFACT)
    assert ok.status_code == 201, ok.text
    assert ok.json()["calculation_id"] == calc_id

    login_as(_api_other_user)
    refused = client.post(url, json=ARTIFACT)
    assert refused.status_code == 403, refused.text


def test_artifact_upload_freeze_applies_to_the_ref(client, db_session) -> None:
    calc_id, ref = _ref_for(client)
    url = f"/api/v1/calculations/{ref}/artifacts"
    calculation = db_session.get(Calculation, calc_id)
    review = db_session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.calculation,
            RecordReview.record_id == calc_id,
        )
    )
    review.status = RecordReviewStatus.under_review
    db_session.flush()
    db_session.add(
        RecordReviewEvent(
            record_review_id=review.id,
            event_kind=RecordReviewEventKind.status_change,
            from_status=RecordReviewStatus.under_review,
            to_status=RecordReviewStatus.approved,
            actor_user_id=calculation.created_by,
            created_at=datetime.now(timezone.utc),
        )
    )
    db_session.flush()
    frozen = client.post(url, json=ARTIFACT)
    assert frozen.status_code == 409, frozen.text
    assert "immutable after calculation approval" in frozen.json()["detail"]
    assert "frozen" not in frozen.json()["detail"]


@pytest.mark.parametrize("spelling", ["{id}", "0{id}", "+{id}", "999999999"])
def test_artifact_upload_refuses_a_row_id(client, db_session, spelling) -> None:
    calc_id, ref = _ref_for(client)
    url = f"/api/v1/calculations/{spelling.format(id=calc_id)}/artifacts"
    refused = client.post(url, json=ARTIFACT)
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_handle"
    # Nothing was attached, and the ref still works.
    assert client.get(f"/api/v1/calculations/{calc_id}/artifacts").json() == []
    assert client.post(f"/api/v1/calculations/{ref}/artifacts", json=ARTIFACT).status_code == 201


def test_a_same_key_retry_on_the_integer_path_replays(
    client, db_session, monkeypatch
) -> None:
    """An upload committed through the integer path can still be replayed.

    ``idem.maybe_replay()`` runs before the ref lookup, so a same-key retry on
    the same integer path returns the stored response (201,
    ``Idempotency-Replayed: true``) until the receipt expires. A *new* key on
    that path is refused (422 ``invalid_handle``). A server that took row ids is simulated
    by letting the ref resolver accept a digit string for the first request.
    """
    from app.api.routes import calculations as routes

    calc_id, ref = _ref_for(client)
    integer_url = f"/api/v1/calculations/{calc_id}/artifacts"
    real = routes._calculation_for_ref

    def old_server(session, handle):
        return session.get(Calculation, int(handle)) if handle.isdigit() else real(session, handle)

    monkeypatch.setattr(routes, "_calculation_for_ref", old_server)
    first = client.post(integer_url, json=ARTIFACT, headers={"Idempotency-Key": "old-int-path-key-0001"})
    assert first.status_code == 201, first.text
    monkeypatch.setattr(routes, "_calculation_for_ref", real)

    replay = client.post(integer_url, json=ARTIFACT, headers={"Idempotency-Key": "old-int-path-key-0001"})
    assert replay.status_code == 201, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json()

    fresh = client.post(integer_url, json=ARTIFACT, headers={"Idempotency-Key": "old-int-path-key-0002"})
    assert fresh.status_code == 422, fresh.text
    assert fresh.json()["code"] == "invalid_handle"
    # The ref path with that key is a different path scope: a new request.
    assert client.get(f"/api/v1/calculations/{calc_id}/artifacts").json().__len__() == 1


def test_artifact_upload_rejects_unknown_and_mistyped_refs(client) -> None:
    unknown = client.post(f"/api/v1/calculations/calc_{'a' * 26}/artifacts", json=ARTIFACT)
    assert unknown.status_code == 404
    wrong = client.post(f"/api/v1/calculations/sub_{'a' * 26}/artifacts", json=ARTIFACT)
    assert wrong.status_code == 422
    assert wrong.json()["code"] == "handle_type_mismatch"


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/submissions/sub_" + "a" * 26 + "/rights-attestations",
        "/api/v1/calculations/calc_" + "a" * 26 + "/artifacts",
    ],
)
def test_an_unknown_ref_is_the_same_404_code_on_both_routes(client, url) -> None:
    body = (
        {"license": "CC-BY-4.0", "basis": "depositor_agreement"}
        if "rights" in url
        else ARTIFACT
    )
    resp = client.post(url, json=body)
    assert resp.status_code == 404, resp.text
    assert resp.json()["code"] == "handle_not_found"
