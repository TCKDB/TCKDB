"""No object TCKDB stores from an upload holds a Gaussian timing value, whichever route carried the file."""

from __future__ import annotations

import ast
import base64
import re
from pathlib import Path

import pytest

from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from tests.api.artifact_urls import artifacts_url

APP = Path(__file__).resolve().parents[2] / "app"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
BANNER = OUTPUT_LOG_SIGNATURES["gaussian"]

GAUSSIAN = sorted(p for p in FIXTURES.rglob("*") if p.is_file() and BANNER in p.read_bytes()[:4096])
IDS = [str(p.relative_to(FIXTURES)) for p in GAUSSIAN]

_DURATION = re.compile(rb"\d+ days +\d+ hours")
_CPU_ELAP_VALUE = re.compile(rb"(?:cpu|elap):\s+[0-9]")
_TIMESTAMP = re.compile(rb"[A-Z][a-z]{2} [A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d \d{4}")
_TRIPLES_VALUE = re.compile(rb"Time for triples=\s*[0-9]")

CONFORMER_PAYLOAD: dict = {
    "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
    "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"},
    "calculation": {
        "type": "sp",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
    },
    "label": "h-conf-timing",
}


def timing_values(stored: bytes) -> list[str]:
    """Every timing value left in a Gaussian log, named by the pattern that found it."""
    found = [name for name, rx in (("duration", _DURATION), ("cpu/elap", _CPU_ELAP_VALUE), ("triples", _TRIPLES_VALUE))
             if rx.search(stored)]
    for line in stored.splitlines():
        if line.lstrip().startswith((b"Leave Link", b"Normal termination", b"Error termination")) and _TIMESTAMP.search(line):
            found.append("timestamp")
            break
    return found


@pytest.fixture
def stored(monkeypatch) -> list[bytes]:
    """Every object the upload paths write, in order."""
    written: list[bytes] = []

    def fake_store(content: bytes, sha256: str) -> str:
        written.append(content)
        return f"s3://test-bucket/{sha256[:2]}/{sha256}"

    monkeypatch.setattr("app.services.artifact_persistence.store_artifact", fake_store)
    return written


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")


def test_the_scanner_finds_timing_in_an_unmasked_log() -> None:
    assert timing_values((FIXTURES / "gaussian" / "opt_g09.log").read_bytes())
    assert not timing_values(b" Entering Gaussian System\n Job cpu time: <masked>\n")


def test_no_stored_gaussian_log_contains_a_timing_value_via_the_attach_route(client, stored) -> None:
    resp = client.post("/api/v1/uploads/conformers", json=CONFORMER_PAYLOAD)
    assert resp.status_code == 201, resp.text
    calculation_id = resp.json()["primary_calculation"]["calculation_id"]

    for path in GAUSSIAN:
        resp = client.post(
            artifacts_url(client, calculation_id),
            json={"artifacts": [{"kind": "output_log", "filename": path.name, "content_base64": _b64(path.read_bytes())}]},
        )
        assert resp.status_code == 201, (path, resp.text)

    assert len(stored) == len(GAUSSIAN)
    assert {p: timing_values(content) for p, content in zip(IDS, stored, strict=True) if timing_values(content)} == {}


def _bundle(content: bytes, name: str) -> dict:
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {
                    "xyz_text": (
                        "5\nmethane\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\n"
                        "H -0.629 0.629 -0.629\nH 0.629 -0.629 -0.629"
                    )
                },
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": {"name": "Gaussian", "version": "16"},
                    "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
                    "opt_result": {"converged": True},
                    "artifacts": [{"kind": "output_log", "filename": name, "content_base64": _b64(content)}],
                },
            }
        ],
    }


def test_no_stored_gaussian_log_contains_a_timing_value_via_an_inline_upload(client, stored) -> None:
    for path in GAUSSIAN:
        resp = client.post("/api/v1/uploads/computed-species", json=_bundle(path.read_bytes(), path.name))
        assert resp.status_code == 201, (path, resp.text)

    assert len(stored) == len(GAUSSIAN)
    assert {p: timing_values(content) for p, content in zip(IDS, stored, strict=True) if timing_values(content)} == {}


def _calls_to(source: str, name: str) -> int:
    return sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
    )


def test_only_artifact_persistence_creates_calculation_artifacts() -> None:
    builders = {
        p.relative_to(APP).as_posix() for p in APP.rglob("*.py") if _calls_to(p.read_text(), "CalculationArtifact")
    }
    assert builders == {"services/artifact_persistence.py"}


def test_no_api_module_imports_the_masking_module() -> None:
    importers = [
        p.relative_to(APP).as_posix()
        for p in sorted((APP / "api").rglob("*.py"))
        if "artifact_masking" in p.read_text() or "artifact_egress" in p.read_text()
    ]
    assert importers == []
