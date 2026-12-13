"""zstd-compressed artifact content on every route that takes ``ArtifactIn``.

A zstd artifact is decoded once, while the request body is validated, and every reader after it sees the raw file.
Each case is judged against the raw file: the stored row, the stored object and the log-derived results are what an
identity upload of the same file gives.
"""

from __future__ import annotations

import base64
import hashlib
import typing
from pathlib import Path

import pytest
import zstandard
from pydantic import BaseModel
from sqlalchemy import func, select
from tckdb_schemas.fragments.artifact import ArtifactCarryingRequest

import app.workers.upload_worker as upload_worker
from app.api.app import create_app
from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationHessian,
    CalculationSPResult,
)
from app.db.models.common import EvidenceBasis
from app.db.models.upload_job import UploadJob
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_storage
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_storage import MAX_ARTIFACT_BYTES, MAX_TOTAL_UPLOAD_BYTES, ArtifactStorageEncoding
from tests._fakes.s3 import FakeS3
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_hessian_hook import (
    GAUSSIAN_LOG as HESSIAN_LOG,
)
from tests.api.test_api_artifact_hessian_hook import (
    GAUSSIAN_NATOMS,
)
from tests.api.test_api_artifact_hessian_hook import (
    _create_calc as _create_freq_calc,
)
from tests.api.test_api_artifact_sp_energy_hook import (
    CH4_ENERGY,
    CH4_LOG,
)
from tests.api.test_api_artifact_sp_energy_hook import (
    _create_calc as _create_sp_calc,
)
from tests.api.test_api_calculation_artifacts import _create_calc_via_conformer_upload
from tests.api.test_api_evidence_basis_recheck import (
    _LOG as BASIS_LOG,
)
from tests.api.test_api_evidence_basis_recheck import (
    _deposit_statmech,
    _review,
    _source_calculations,
)
from tests.api.test_api_input_deck_tau import _ORCA_ANFREQ, _recorded
from tests.api.test_api_input_deck_tau import _payload as _deck_payload
from tests.api.test_api_late_deck_hessian_warning import _NUMER, _freq_calc, _read_codes
from tests.api.test_api_network_reads import _pdep_payload
from tests.api.test_api_scheme_frequency_level import _payload_with_aec_carriers
from tests.api.test_api_upload_computed_species import _hydrogen_bundle_payload

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FREQ_LOG = (FIXTURES / "gaussian" / "freq_g09.log").read_bytes()
SP_LOG = (FIXTURES / "gaussian" / "sp_ub3lyp_g16.log").read_bytes()
BUCKET = artifact_storage.S3_BUCKET
MIB = 1024 * 1024


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _frame(data: bytes, *, sized: bool = True) -> bytes:
    return zstandard.ZstdCompressor(level=3, write_content_size=sized).compress(data)


def identity_artifact(data: bytes, *, kind: str = "output_log", filename: str = "run.log") -> dict:
    return {"kind": kind, "filename": filename, "content_base64": _b64(data)}


def zstd_artifact(
    data: bytes, *, kind: str = "output_log", filename: str = "run.log", frame: bytes | None = None, **declared
) -> dict:
    payload = {
        "kind": kind,
        "filename": filename,
        "content_base64": _b64(frame if frame is not None else _frame(data)),
        "content_encoding": "zstd",
        "sha256": _sha(data),
        "bytes": len(data),
    }
    payload.update(declared)
    return {key: value for key, value in payload.items() if value is not None}


def artifact(encoding: str, data: bytes, **kwargs) -> dict:
    return (zstd_artifact if encoding == "zstd" else identity_artifact)(data, **kwargs)


ENCODINGS = ["identity", "zstd"]


@pytest.fixture(autouse=True)
def store(monkeypatch) -> FakeS3:
    fake = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: fake)
    return fake


def _objects(store: FakeS3) -> dict[str, bytes]:
    return store.buckets[BUCKET]


def _rows(db_session) -> list[tuple]:
    db_session.expire_all()
    rows = db_session.scalars(select(CalculationArtifact).order_by(CalculationArtifact.id)).all()
    return [
        (r.kind.value, r.filename, r.sha256, r.bytes, r.original_sha256, getattr(r.masking_rule, "value", None))
        for r in rows
    ]


def _expected_rows(*files: tuple[str, str, bytes]) -> list[tuple]:
    expected = []
    for kind, filename, data in files:
        stored, masking = mask_for_storage(data)
        original = _sha(data) if masking is not None else None
        rule = masking.rule.value if masking is not None else None
        expected.append((kind, filename, _sha(stored), len(stored), original, rule))
    return expected


# ---------------------------------------------------------------------------
# One case per route that takes an ArtifactIn
# ---------------------------------------------------------------------------

NOTE = b"a note a depositor attached\n"


def _attach(calculation: dict, artifacts: list[dict]) -> None:
    calculation["artifacts"] = artifacts


def _computed_species(artifacts):
    payload = _hydrogen_bundle_payload()
    _attach(payload["conformers"][0]["primary_calculation"], artifacts)
    return payload


def _computed_reaction(artifacts):
    payload = _payload_with_aec_carriers()
    _attach(payload["species"][0]["calculations"][0], artifacts)
    return payload


def _network_pdep(artifacts):
    payload = _pdep_payload()
    _attach(payload["species"][0]["conformers"][0]["calculation"], artifacts)
    return payload


BODY_ROUTES = {
    "computed-species": (_computed_species, "/api/v1/uploads/computed-species", None),
    "computed-reaction": (_computed_reaction, "/api/v1/uploads/computed-reaction", "/api/v1/jobs/computed-reaction"),
    "networks-pdep": (_network_pdep, "/api/v1/uploads/networks/pdep", "/api/v1/jobs/network/pdep"),
}

CASES = [
    "computed-species",
    "computed-reaction",
    "networks-pdep",
    "jobs-computed-reaction",
    "jobs-networks-pdep",
    "calculation-artifacts",
]


def _deposit(client, case: str, artifacts: list[dict]):
    """Post ``artifacts`` through ``case``'s route; return the response (a finished job for the job routes)."""
    if case == "calculation-artifacts":
        calc_id = _create_calc_via_conformer_upload(client)
        return client.post(artifacts_url(client, calc_id), json={"artifacts": artifacts})
    if case.startswith("jobs-"):
        build, _direct, job_url = BODY_ROUTES[case.removeprefix("jobs-")]
        resp = client.post(job_url, json=build(artifacts))
        if resp.status_code == 202:
            job = client._db_session.get(UploadJob, resp.json()["job_id"])
            upload_worker.run_one_job(client._db_session, job)
            assert job.status.value == "complete", (job.status, job.result)
        return resp
    build, direct_url, _job = BODY_ROUTES[case]
    return client.post(direct_url, json=build(artifacts))


def _ok(resp) -> None:
    assert resp.status_code in (201, 202), resp.text[:800]


@pytest.mark.parametrize("encoding", ENCODINGS)
@pytest.mark.parametrize("case", CASES)
def test_every_route_stores_the_raw_file_whatever_the_wire_encoding(client, db_session, store, case, encoding):
    resp = _deposit(
        client,
        case,
        [
            artifact(encoding, FREQ_LOG, filename="freq.log"),
            artifact(encoding, NOTE, kind="ancillary", filename="note.txt"),
        ],
    )

    _ok(resp)
    assert _rows(db_session) == _expected_rows(
        ("output_log", "freq.log", FREQ_LOG), ("ancillary", "note.txt", NOTE)
    )
    masked, masking = mask_for_storage(FREQ_LOG)
    assert masking is not None and masked != FREQ_LOG, "the fixture must exercise masking"
    stored = dict(_objects(store))
    assert stored == {
        artifact_storage.stored_object_key(_sha(masked), ArtifactStorageEncoding.identity): masked,
        artifact_storage.stored_object_key(_sha(NOTE), ArtifactStorageEncoding.identity): NOTE,
    }


def _stored_bytes(row: CalculationArtifact) -> bytes:
    return artifact_storage.load_artifact_bytes(row.sha256, encoding=row.storage_encoding, expected_bytes=row.bytes)


@pytest.mark.parametrize("case", CASES)
def test_a_download_of_a_zstd_upload_is_the_bytes_an_identity_upload_gives(client, db_session, case):
    _ok(_deposit(client, case, [zstd_artifact(FREQ_LOG, filename="freq.log")]))
    (row,) = db_session.scalars(select(CalculationArtifact)).all()

    assert _stored_bytes(row) == mask_for_storage(FREQ_LOG)[0]


@pytest.mark.parametrize("case", ["computed-reaction", "networks-pdep"])
def test_an_async_job_keeps_the_frame_it_was_sent_and_decodes_it_when_it_runs(client, db_session, case):
    frame = _frame(FREQ_LOG)
    build, _direct, job_url = BODY_ROUTES[case]
    resp = client.post(job_url, json=build([zstd_artifact(FREQ_LOG, frame=frame, filename="freq.log")]))
    assert resp.status_code == 202, resp.text[:800]
    job = client._db_session.get(UploadJob, resp.json()["job_id"])

    stored = _find_artifacts(job.payload)
    assert [(a["content_encoding"], a["content_base64"], a["bytes"], a["sha256"]) for a in stored] == [
        ("zstd", _b64(frame), len(FREQ_LOG), _sha(FREQ_LOG))
    ]
    upload_worker.run_one_job(client._db_session, job)

    assert job.status.value == "complete"
    assert _rows(db_session) == _expected_rows(("output_log", "freq.log", FREQ_LOG))


def _find_artifacts(value) -> list[dict]:
    if isinstance(value, dict):
        found = [value] if "content_base64" in value else []
        return found + [a for item in value.values() for a in _find_artifacts(item)]
    if isinstance(value, list):
        return [a for item in value for a in _find_artifacts(item)]
    return []


@pytest.mark.parametrize("case", ["computed-reaction", "networks-pdep"])
def test_a_bad_frame_to_a_job_route_is_refused_at_submit_and_queues_nothing(client, db_session, case):
    _build, _direct, job_url = BODY_ROUTES[case]
    resp = client.post(job_url, json=BODY_ROUTES[case][0]([zstd_artifact(FREQ_LOG, frame=b"not a frame")]))

    assert resp.status_code == 422, resp.text[:400]
    assert resp.json()["code"] == "artifact_decompression_failed"
    assert db_session.scalar(select(func.count()).select_from(UploadJob)) == 0


# ---------------------------------------------------------------------------
# Dedup and idempotency are defined on the raw file
# ---------------------------------------------------------------------------


def test_the_same_file_sent_identity_then_zstd_is_one_stored_object(client, db_session, store):
    calc_id = _create_calc_via_conformer_upload(client)
    url = artifacts_url(client, calc_id)

    assert client.post(url, json={"artifacts": [identity_artifact(FREQ_LOG)]}).status_code == 201
    assert client.post(url, json={"artifacts": [zstd_artifact(FREQ_LOG)]}).status_code == 201

    rows = db_session.scalars(select(CalculationArtifact)).all()
    assert len(rows) == 2
    assert len({r.sha256 for r in rows}) == 1
    assert len(_objects(store)) == 1


def test_the_same_key_and_the_same_zstd_body_replays(client, db_session):
    calc_id = _create_calc_via_conformer_upload(client)
    body = {"artifacts": [zstd_artifact(FREQ_LOG)]}
    headers = {"Idempotency-Key": "zstd-replay-key-0001"}

    first = client.post(artifacts_url(client, calc_id), json=body, headers=headers)
    again = client.post(artifacts_url(client, calc_id), json=body, headers=headers)

    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert db_session.scalar(select(func.count()).select_from(CalculationArtifact)) == 1


def test_the_same_key_with_the_other_encoding_replays(client, db_session, store):
    """The key's payload hash covers the raw file, so switching encoding under one key replays."""
    calc_id = _create_calc_via_conformer_upload(client)
    headers = {"Idempotency-Key": "zstd-switch-key-0001"}

    first = client.post(
        artifacts_url(client, calc_id), json={"artifacts": [identity_artifact(FREQ_LOG)]}, headers=headers
    )
    switched = client.post(
        artifacts_url(client, calc_id), json={"artifacts": [zstd_artifact(FREQ_LOG)]}, headers=headers
    )

    assert first.status_code == 201
    assert (switched.status_code, switched.json()) == (201, first.json())
    assert switched.headers["Idempotency-Replayed"] == "true"
    assert db_session.scalar(select(func.count()).select_from(CalculationArtifact)) == 1
    assert len(_objects(store)) == 1


# ---------------------------------------------------------------------------
# Refusals: coded, and nothing stored
# ---------------------------------------------------------------------------


def _unzstd_calls(monkeypatch) -> list[str]:
    calls: list[str] = []

    def boom(*args, **kwargs):
        calls.append("ZstdDecompressor")
        raise AssertionError("the decompressor was reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)
    return calls


BAD_FRAMES = {
    "garbage": (lambda: b"definitely not zstd", "artifact_decompression_failed"),
    "truncated": (lambda: _frame(FREQ_LOG)[:-9], "artifact_decompression_failed"),
    "two-frames": (lambda: _frame(FREQ_LOG) + _frame(FREQ_LOG), "artifact_decompression_failed"),
    "two-unsized-frames": (
        lambda: _frame(FREQ_LOG, sized=False) + _frame(FREQ_LOG, sized=False),
        "artifact_decompression_failed",
    ),
    "junk-tail": (lambda: _frame(FREQ_LOG) + b"junk", "artifact_decompression_failed"),
}


@pytest.mark.parametrize("name", BAD_FRAMES)
@pytest.mark.parametrize("case", CASES)
def test_a_bad_frame_is_refused_on_every_route_and_nothing_is_stored(client, db_session, store, case, name):
    make, code = BAD_FRAMES[name]

    resp = _deposit(client, case, [zstd_artifact(FREQ_LOG, frame=make())])

    assert resp.status_code == 422, resp.text[:400]
    assert resp.json()["code"] == code
    assert store.writes == []
    assert db_session.scalar(select(func.count()).select_from(CalculationArtifact)) == 0


def _post(client, artifacts: list[dict]):
    calc_id = _create_calc_via_conformer_upload(client)
    return client.post(artifacts_url(client, calc_id), json={"artifacts": artifacts})


def test_a_small_frame_that_expands_past_its_declared_bytes_is_refused(client, store):
    zeros = bytes(70 * MIB)
    frame = _frame(zeros)
    assert len(frame) < 10_000

    resp = _post(client, [zstd_artifact(FREQ_LOG, frame=frame)])

    assert resp.status_code == 422
    assert resp.json()["code"] == "artifact_decompressed_too_large"
    assert store.writes == []


def test_a_frame_with_no_size_header_cannot_expand_past_its_declared_bytes(client, store):
    frame = _frame(bytes(70 * MIB), sized=False)

    resp = _post(client, [zstd_artifact(FREQ_LOG, frame=frame)])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_decompressed_too_large")
    assert store.writes == []


def test_a_file_past_the_per_file_cap_is_refused_before_it_is_decoded(client, store, monkeypatch):
    calls = _unzstd_calls(monkeypatch)
    declared = MAX_ARTIFACT_BYTES + 1

    resp = _post(client, [zstd_artifact(FREQ_LOG, bytes=declared)])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_too_large")
    assert calls == [] and store.writes == []


def test_a_frame_that_really_decompresses_past_the_cap_is_refused(client, store):
    raw = bytes(MAX_ARTIFACT_BYTES + MIB)
    frame = _frame(raw, sized=False)

    resp = _post(client, [zstd_artifact(raw, frame=frame, bytes=MAX_ARTIFACT_BYTES)])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_decompressed_too_large")


def test_a_wrong_raw_sha256_is_refused(client, store):
    resp = _post(client, [zstd_artifact(FREQ_LOG, sha256=_sha(b"something else"))])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_sha256_mismatch")
    assert store.writes == []


def test_a_wrong_raw_size_is_refused(client, store):
    resp = _post(client, [zstd_artifact(FREQ_LOG, bytes=len(FREQ_LOG) + 5)])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_size_mismatch")
    assert store.writes == []


@pytest.mark.parametrize("missing", ["sha256", "bytes"])
def test_a_zstd_artifact_without_its_raw_sha256_or_size_is_refused(client, store, missing):
    resp = _post(client, [zstd_artifact(FREQ_LOG, **{missing: None})])

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_zstd_declaration_missing")
    assert store.writes == []


def test_several_zstd_artifacts_over_the_raw_total_are_refused_before_any_is_decoded(client, store, monkeypatch):
    calls = _unzstd_calls(monkeypatch)
    count = MAX_TOTAL_UPLOAD_BYTES // MAX_ARTIFACT_BYTES + 1
    artifacts = [
        zstd_artifact(FREQ_LOG, filename=f"n{i}.log", bytes=MAX_ARTIFACT_BYTES, sha256=_sha(FREQ_LOG))
        for i in range(count)
    ]

    resp = _post(client, artifacts)

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_total_size_too_large")
    assert calls == [] and store.writes == []


@pytest.mark.parametrize("spelling", [str, float], ids=["string", "float"])
def test_a_declared_size_spelled_as_text_or_float_still_counts_toward_the_total(client, store, monkeypatch, spelling):
    calls = _unzstd_calls(monkeypatch)
    count = MAX_TOTAL_UPLOAD_BYTES // MAX_ARTIFACT_BYTES + 1
    artifacts = [
        zstd_artifact(FREQ_LOG, filename=f"n{i}.log", bytes=spelling(MAX_ARTIFACT_BYTES), sha256=_sha(FREQ_LOG))
        for i in range(count)
    ]

    resp = _post(client, artifacts)

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_total_size_too_large")
    assert calls == [] and store.writes == []


def test_the_total_is_enforced_on_a_bundle_route_too(client, store, monkeypatch):
    calls = _unzstd_calls(monkeypatch)
    count = MAX_TOTAL_UPLOAD_BYTES // MAX_ARTIFACT_BYTES + 1
    artifacts = [
        zstd_artifact(FREQ_LOG, filename=f"n{i}.log", bytes=MAX_ARTIFACT_BYTES, sha256=_sha(FREQ_LOG))
        for i in range(count)
    ]

    resp = client.post("/api/v1/uploads/computed-species", json=_computed_species(artifacts))

    assert (resp.status_code, resp.json()["code"]) == (422, "artifact_total_size_too_large")
    assert calls == []


# ---------------------------------------------------------------------------
# Everything that reads the log sees the raw file
# ---------------------------------------------------------------------------


def _warnings(resp) -> list[tuple]:
    return [(w["code"], w.get("field"), str(w.get("context"))) for w in resp.json().get("warnings", [])]


def test_the_sp_energy_filled_from_a_log_is_the_same(client, db_session):
    seen = {}
    for encoding in ENCODINGS:
        calc_id = _create_sp_calc(client, sp_energy=None)
        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [artifact(encoding, CH4_LOG, filename="sp.out")]},
        )
        assert resp.status_code == 201, resp.text
        db_session.expire_all()
        seen[encoding] = (db_session.get(CalculationSPResult, calc_id).electronic_energy_hartree, _warnings(resp))

    assert seen["identity"][0] == CH4_ENERGY
    assert seen["zstd"] == seen["identity"]
    assert "sp_energy_filled_from_log" in {code for code, *_ in seen["zstd"][1]}


def test_the_hessian_read_from_a_log_is_the_same(client, db_session):
    seen = {}
    for encoding in ENCODINGS:
        calc_id = _create_freq_calc(client, natoms=GAUSSIAN_NATOMS)
        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [artifact(encoding, HESSIAN_LOG, filename="freq.log")]},
        )
        assert resp.status_code == 201, resp.text
        db_session.expire_all()
        row = db_session.get(CalculationHessian, calc_id)
        seen[encoding] = (row.natoms, row.source, row.lower_triangle_hartree_bohr2, _warnings(resp))

    assert seen["identity"][0] == GAUSSIAN_NATOMS
    assert seen["zstd"] == seen["identity"]


def test_the_software_banner_reconciliation_is_the_same(client, db_session):
    from tests.api.test_api_artifact_software_banner_hook import XYZ_CH4, _create_calc, _release_of

    seen = {}
    for encoding in ENCODINGS:
        calc_id = _create_calc(
            client, smiles="C", multiplicity=1, xyz=XYZ_CH4, software_release={"name": "Molpro"}
        )
        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [artifact(encoding, CH4_LOG, filename="sp.out")]},
        )
        assert resp.status_code == 201, resp.text
        calc = db_session.get(Calculation, calc_id)
        db_session.refresh(calc)
        seen[encoding] = (
            _release_of(db_session, calc_id),
            calc.software_reconciliation_status,
            calc.observed_software_banner,
            _warnings(resp),
        )

    assert seen["identity"][0][1] is not None, "the banner must supply a version"
    assert seen["zstd"] == seen["identity"]


def test_a_late_deck_reaches_the_hessian_method_check_decoded(client, db_session):
    seen = {}
    for encoding in ENCODINGS:
        calc = _freq_calc(client, db_session, imag_freq_cm1=-20.0, label=f"zstd-deck-{encoding}")
        resp = client.post(
            artifacts_url(client, calc.id),
            json={"artifacts": [artifact(encoding, _NUMER.encode(), kind="input", filename="late.gjf")]},
        )
        assert resp.status_code == 201, resp.text
        seen[encoding] = ([w["code"] for w in resp.json()["warnings"]], _read_codes(client, calc))

    assert seen["identity"][1], "the identity deck must raise the disagreement warning"
    assert seen["zstd"][0] == seen["identity"][0]
    assert [i["code"] for i in seen["zstd"][1]] == [i["code"] for i in seen["identity"][1]]


def test_a_deck_that_contradicts_the_recorded_method_is_refused_under_zstd_as_it_is_under_identity(client):
    codes = {}
    for encoding in ENCODINGS:
        payload = _deck_payload("ORCA", 0.5, parameters=_recorded("numerical"))
        freq = payload["conformers"][0]["additional_calculations"][0]
        freq["artifacts"] = [artifact(encoding, _ORCA_ANFREQ.encode(), kind="input", filename="job.in")]
        resp = client.post("/api/v1/uploads/computed-species", json=payload)
        assert resp.status_code == 422, resp.text[:400]
        codes[encoding] = resp.json()["code"]

    assert codes == {"identity": "hessian_method_contradicts_input_deck", "zstd": "hessian_method_contradicts_input_deck"}


def test_a_second_phase_zstd_log_raises_the_evidence_basis_as_identity_does(client, db_session):
    statmech_id = _deposit_statmech(client)
    calculations = _source_calculations(db_session, statmech_id)
    assert _review(db_session, statmech_id).evidence_basis is EvidenceBasis.calculations

    for calc_id in calculations.values():
        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [zstd_artifact(BASIS_LOG.encode(), filename="late.log")]},
        )
        assert resp.status_code == 201, resp.text

    assert _review(db_session, statmech_id).evidence_basis is EvidenceBasis.calculations_with_outputs


# ---------------------------------------------------------------------------
# No reader can be handed an undecoded frame
# ---------------------------------------------------------------------------


def _reaches(annotation, seen: set) -> bool:
    if annotation is ArtifactIn:
        return True
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation in seen:
            return False
        seen.add(annotation)
        return any(_reaches(field.annotation, seen) for field in annotation.model_fields.values())
    return any(_reaches(arg, seen) for arg in typing.get_args(annotation) if arg is not type(None))


def _body_models(route) -> list[type[BaseModel]]:
    models = []
    for param in route.dependant.body_params:
        annotation = param.field_info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            models.append(annotation)
    return models


def test_the_routes_that_take_an_artifact_are_exactly_the_ones_exercised_here():
    app = create_app()
    found: dict[tuple[str, str], list[type[BaseModel]]] = {}
    for route in app.routes:
        if not hasattr(route, "dependant"):
            continue
        reaching = [m for m in _body_models(route) if _reaches(m, set())]
        if reaching:
            for method in route.methods:
                found[(method, route.path)] = reaching

    assert sorted(path for _method, path in found) == sorted(
        [
            "/api/v1/uploads/computed-species",
            "/api/v1/uploads/computed-reaction",
            "/api/v1/uploads/networks/pdep",
            "/api/v1/jobs/computed-reaction",
            "/api/v1/jobs/network/pdep",
            "/api/v1/calculations/{calculation_ref}/artifacts",
        ]
    )
    for models in found.values():
        for model in models:
            assert issubclass(model, ArtifactCarryingRequest), model.__name__


def test_a_validated_zstd_artifact_is_identity_with_the_raw_content():
    parsed = ArtifactIn.model_validate(zstd_artifact(FREQ_LOG))

    assert parsed.content_encoding == "identity"
    assert base64.b64decode(parsed.content_base64) == FREQ_LOG


def test_the_persistence_boundary_refuses_an_artifact_that_still_holds_a_frame():
    from app.services.artifact_persistence import _decode_one

    held = ArtifactIn.model_construct(
        kind="output_log",
        filename="run.log",
        content_base64=_b64(_frame(FREQ_LOG)),
        content_encoding="zstd",
        sha256=_sha(FREQ_LOG),
        bytes=len(FREQ_LOG),
    )

    with pytest.raises(AssertionError):
        _decode_one(held)
