"""List settings read correctly, and the server env template is a working start."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from app.api.config import Settings
from app.services import artifact_storage

SERVER = Path(__file__).resolve().parents[3] / ".env.selfhosted.example"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://a.example.org", ["https://a.example.org"]),
        ("https://a.example.org, https://b.example.org,", ["https://a.example.org", "https://b.example.org"]),
        (json.dumps(["https://a.example.org"]), ["https://a.example.org"]),
        ("", []),
    ],
)
def test_a_list_setting_reads_commas_or_json(monkeypatch, raw: str, expected: list[str]) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", raw)
    assert Settings(_env_file=None).cors_allow_origins == expected


def test_a_broken_json_list_is_refused(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", '["https://a.example.org"')
    with pytest.raises(ValueError, match="not a valid JSON list"):
        Settings(_env_file=None)


@pytest.mark.parametrize("mode", ["shared_private", "hosted_public"])
def test_the_server_template_passes_the_startup_checks_once_secrets_are_set(monkeypatch, mode: str) -> None:
    """The settings the template leaves out are safe by default."""
    from app.api.startup_checks import validate_deployment_safety

    lines = (line for line in SERVER.read_text().splitlines() if line and not line.startswith("#"))
    template = dict(line.split("=", 1) for line in lines)
    for name in [*Settings.model_fields, *template]:
        monkeypatch.delenv(name.upper(), raising=False)
    for name, value in template.items():
        monkeypatch.setenv(name, "x" * 40 if "change-me" in value or not value else value)
    # What the API container gets in place of the operator's keys in the file.
    api = yaml.safe_load((SERVER.parent / "docker-compose.yml").read_text())["services"]["tckdb-api"]
    blanked = [name for name, value in api["environment"].items() if value == ""]
    assert "DB_OWNER_PASSWORD" in blanked and set(blanked) <= set(template)
    for name in blanked:
        monkeypatch.setenv(name, "")
    for name in ("S3_ACCESS_KEY", "S3_SECRET_KEY"):
        monkeypatch.setattr(artifact_storage, name, "x" * 40)
    monkeypatch.setenv("DEPLOYMENT_MODE", mode)
    validate_deployment_safety(Settings(_env_file=None))
