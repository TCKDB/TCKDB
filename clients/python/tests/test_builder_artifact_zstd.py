"""Opt-in zstd for attached files: the frame on the wire, the raw file's sha256 and size declared beside it."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import httpx
import pytest
import zstandard

from tckdb_client.builders import (
    Calculation,
    ComputedSpeciesUpload,
    Geometry,
    LevelOfTheory,
    PlannedArtifactUpload,
    SoftwareRelease,
    Species,
    TCKDBBuilderValidationError,
)
from tckdb_client.builders import artifact as artifact_mod

from conftest import make_client  # type: ignore[import-not-found]

WATER = "3\nwater\nO 0.0 0.0 0.117\nH 0.0 0.757 -0.469\nH 0.0 -0.757 -0.469"
BODY = b"Entering Gaussian System\n" + b"0123456789abcdef\n" * 2000


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unframe(entry: dict) -> bytes:
    assert entry["content_encoding"] == "zstd"
    frame = base64.b64decode(entry["content_base64"], validate=True)
    return zstandard.ZstdDecompressor().decompressobj().decompress(frame)


def _opt(label="opt"):
    return Calculation.opt(
        SoftwareRelease(software="Gaussian", version="16"),
        LevelOfTheory(method="b3lyp", basis="def2svp"),
        output_geometry=Geometry.from_xyz(WATER),
        final_energy_hartree=-76.3,
        converged=True,
        label=label,
    )


def _upload(calcs):
    return ComputedSpeciesUpload(
        species=Species(smiles="O", charge=0, multiplicity=1, label="water"),
        calculations=calcs,
        primary_calculation=calcs[0],
    )


def _file(tmp_path: Path, name: str = "opt.log", data: bytes = BODY) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _primary(payload: dict) -> dict:
    return payload["conformers"][0]["primary_calculation"]


def test_a_zstd_artifact_carries_one_frame_and_the_raw_files_sha256_and_size(tmp_path):
    path = _file(tmp_path)
    opt = _opt()
    opt.add_artifact(path, kind="output_log", content_encoding="zstd")

    (entry,) = _primary(_upload([opt]).to_payload())["artifacts"]

    assert _unframe(entry) == BODY
    assert (entry["sha256"], entry["bytes"]) == (_sha(BODY), len(BODY))
    assert len(base64.b64decode(entry["content_base64"])) < len(BODY) // 5


def test_the_default_is_identity_and_unchanged(tmp_path):
    opt = _opt()
    opt.add_artifact(_file(tmp_path), kind="output_log")

    (entry,) = _primary(_upload([opt]).to_payload())["artifacts"]

    assert entry == {
        "kind": "output_log",
        "filename": "opt.log",
        "content_base64": base64.b64encode(BODY).decode(),
    }


@pytest.mark.parametrize("level", [1, 3, 19])
def test_every_allowed_level_makes_a_valid_frame(tmp_path, level):
    opt = _opt()
    opt.add_artifact(_file(tmp_path), kind="output_log", content_encoding="zstd", zstd_level=level)

    (entry,) = _primary(_upload([opt]).to_payload())["artifacts"]

    assert _unframe(entry) == BODY


@pytest.mark.parametrize("level", [0, 20, -1, True, 3.0, "3"])
def test_a_level_outside_one_to_nineteen_is_refused(tmp_path, level):
    with pytest.raises(TCKDBBuilderValidationError, match="zstd_level"):
        _opt().add_artifact(_file(tmp_path), kind="output_log", content_encoding="zstd", zstd_level=level)


def test_an_unknown_encoding_is_refused(tmp_path):
    with pytest.raises(TCKDBBuilderValidationError, match="content_encoding"):
        _opt().add_artifact(_file(tmp_path), kind="output_log", content_encoding="gzip")


def test_a_declared_sha256_that_is_not_the_raw_files_is_refused(tmp_path):
    opt = _opt()
    opt.add_artifact(
        _file(tmp_path), kind="output_log", content_encoding="zstd", sha256=_sha(b"other"), bytes=len(BODY)
    )

    with pytest.raises(TCKDBBuilderValidationError, match="sha256"):
        _upload([opt]).to_payload()


def test_the_file_is_compressed_once_across_planning_and_the_payload(tmp_path, monkeypatch):
    calls: list[int] = []
    real = artifact_mod.zstd_frame

    def counting(content: bytes, level: int) -> bytes:
        calls.append(level)
        return real(content, level)

    monkeypatch.setattr(artifact_mod, "zstd_frame", counting)
    opt = _opt()
    opt.add_artifact(_file(tmp_path), kind="output_log", content_encoding="zstd", zstd_level=5)

    _upload([opt]).to_payload()

    assert calls == [5]


def test_a_zstd_file_already_inline_is_not_planned_for_the_second_phase(tmp_path):
    opt = _opt()
    opt.add_artifact(_file(tmp_path), kind="output_log", content_encoding="zstd")
    upload = _upload([opt])
    payload = upload.to_payload()
    response = {
        "conformers": [
            {
                "key": "conformer-1",
                "primary_calculation": {"key": "opt", "calculation_id": 5, "calculation_ref": "calc_x"},
                "additional_calculations": [],
            }
        ]
    }

    assert upload.artifact_plan(response, payload=payload) == []
    assert artifact_mod.posted_artifact_keys(payload) == {("opt", "output_log", "opt.log", _sha(BODY))}


def test_the_plan_carries_the_encoding_and_level(tmp_path):
    opt = _opt()
    opt.add_artifact(_file(tmp_path), kind="output_log", content_encoding="zstd", zstd_level=7)
    upload = ComputedSpeciesUpload(
        species=Species(smiles="O", charge=0, multiplicity=1, label="water"),
        calculations=[opt],
        primary_calculation=opt,
        inline_artifacts=False,
    )

    (planned,) = upload.artifact_plan_preview()

    assert (planned.content_encoding, planned.zstd_level) == ("zstd", 7)


def test_inline_budget_counts_the_frame_and_the_api_total_counts_the_raw_file(tmp_path, monkeypatch):
    a, b = _file(tmp_path, "a.log"), _file(tmp_path, "b.log", BODY + b"b")
    frame_size = len(artifact_mod.zstd_frame(BODY, 3))
    assert frame_size * 2 < len(BODY)
    # Two files fit as frames, not as raw bytes.
    monkeypatch.setattr(artifact_mod, "INLINE_TOTAL_BUDGET_BYTES", len(BODY) + 100)

    def inlined(encoding: str) -> int:
        first, second = _opt("a"), _opt("b")
        first.add_artifact(a, kind="output_log", content_encoding=encoding)
        second.add_artifact(b, kind="output_log", content_encoding=encoding)
        chosen = artifact_mod.plan_inline_artifacts([first, second])
        return len(chosen)

    assert inlined("identity") == 1
    assert inlined("zstd") == 2

    # The raw total is judged against the API's cap whatever the frames weigh.
    monkeypatch.setattr(artifact_mod, "MAX_TOTAL_UPLOAD_BYTES", len(BODY) + 100)
    assert inlined("zstd") == 1


# ---------------------------------------------------------------------------
# second phase: client.upload_artifact / upload_artifacts
# ---------------------------------------------------------------------------


def _capture():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        seen.append({"artifacts": body["artifacts"], "idem": request.headers.get("idempotency-key", "")})
        return httpx.Response(
            201, json={"calculation_id": 1, "artifacts": [{"id": 1}] * len(body["artifacts"]), "warnings": []}
        )

    return seen, handler


def _item(path: Path, *, key: str = "a", calc_id: int = 10, **extra) -> PlannedArtifactUpload:
    return PlannedArtifactUpload(
        calculation_key=key,
        calculation_id=calc_id,
        path=path,
        kind="output_log",
        label=None,
        sha256=None,
        bytes=None,
        calculation_ref=f"calc_c{calc_id}",
        **extra,
    )


def test_upload_artifact_can_send_a_frame(tmp_path):
    seen, handler = _capture()
    client, _ = make_client(handler)

    client.upload_artifact("calc_c1", _file(tmp_path), "output_log", content_encoding="zstd")

    (entry,) = seen[0]["artifacts"]
    assert _unframe(entry) == BODY
    assert (entry["sha256"], entry["bytes"]) == (_sha(BODY), len(BODY))


def test_upload_artifact_defaults_to_identity(tmp_path):
    seen, handler = _capture()
    client, _ = make_client(handler)

    client.upload_artifact("calc_c1", _file(tmp_path), "output_log")

    (entry,) = seen[0]["artifacts"]
    assert "content_encoding" not in entry
    assert base64.b64decode(entry["content_base64"]) == BODY


def test_upload_artifact_refuses_a_level_outside_the_range(tmp_path):
    client, _ = make_client(lambda request: httpx.Response(500))

    with pytest.raises(ValueError, match="zstd_level"):
        client.upload_artifact("calc_c1", _file(tmp_path), "output_log", content_encoding="zstd", zstd_level=20)


def test_a_plan_item_with_zstd_is_sent_as_a_frame_by_default_and_per_call(tmp_path):
    seen, handler = _capture()
    client, _ = make_client(handler)
    path = _file(tmp_path)

    client.upload_artifacts([_item(path, content_encoding="zstd", zstd_level=9)])
    client.upload_artifacts([_item(path)], content_encoding="zstd")
    client.upload_artifacts([_item(path)])

    encodings = [entry["artifacts"][0].get("content_encoding", "identity") for entry in seen]
    assert encodings == ["zstd", "zstd", "identity"]
    assert _unframe(seen[0]["artifacts"][0]) == BODY and _unframe(seen[1]["artifacts"][0]) == BODY


def test_batches_are_cut_on_frame_bytes_for_the_wire_and_on_raw_bytes_for_the_api(tmp_path, monkeypatch):
    seen, handler = _capture()
    client, _ = make_client(handler)
    paths = [_file(tmp_path, f"f{i}.log", BODY + bytes([65 + i])) for i in range(3)]
    plan = [_item(p, key=f"k{i}") for i, p in enumerate(paths)]
    # Raw bytes would need three requests; frames fit in one.
    monkeypatch.setattr(artifact_mod, "INLINE_TOTAL_BUDGET_BYTES", len(BODY) + 100)

    identity = client.upload_artifacts(plan, batch_by_calculation=True, idempotency_key_prefix="p")
    assert [len(c["artifacts"]) for c in seen] == [1, 1, 1] and len(identity) == 3

    seen.clear()
    zstd = client.upload_artifacts(
        plan, batch_by_calculation=True, idempotency_key_prefix="p", content_encoding="zstd"
    )
    assert [len(c["artifacts"]) for c in seen] == [3] and len(zstd) == 1
    assert [_unframe(a) for a in seen[0]["artifacts"]] == [p.read_bytes() for p in paths]

    # Frames now fit the wire budget, but the raw bytes pass the API's total.
    seen.clear()
    monkeypatch.setattr(artifact_mod, "MAX_TOTAL_UPLOAD_BYTES", 2 * len(BODY) + 100)
    split = client.upload_artifacts(
        plan, batch_by_calculation=True, idempotency_key_prefix="p", content_encoding="zstd"
    )
    assert [len(c["artifacts"]) for c in seen] == [2, 1] and len(split) == 2
    assert [c["idem"] for c in seen] == ["p:k0:artifact-batch", "p:k2:artifact-batch-2"]
