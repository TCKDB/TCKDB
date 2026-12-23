"""The env templates stay short, and ``docs/deployment/settings.md`` lists every setting with its real default."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.api.config import Settings
from app.services import artifact_storage

REPO_ROOT = Path(__file__).resolve().parents[3]
PAGE = REPO_ROOT / "docs/deployment/settings.md"
RUNTIME = REPO_ROOT / ".env.selfhosted.example"
ADMIN = REPO_ROOT / ".env.db-admin.example"
DEVELOPER = (REPO_ROOT / ".env.example", REPO_ROOT / "backend/.env.example")

ROW = re.compile(r"^\| `([A-Z][A-Z0-9_]*)` \| (?:`([^`]*)`|-) \| \S.* \|$")
#: Read by the scripted reviewer that only DEPLOYMENT_MODE=local accepts.
TEST_ONLY = {"LLM_PRECHECK_FAKE_STEP_DELAY_SECONDS"}
#: Set inside docker-compose.yml, not by an operator.
COMPOSE_INTERNAL = {"TCKDB_CADDY_TLS"}


def _rows() -> dict[str, str | None]:
    rows: dict[str, str | None] = {}
    for line in PAGE.read_text().splitlines():
        if match := ROW.match(line):
            assert match[1] not in rows, f"{match[1]} is listed twice"
            rows[match[1]] = match[2]
    return rows


def _as_text(value: object) -> str | None:
    if value is None or value == []:
        return None
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return ",".join(value)
    return str(value)


def _defaults() -> dict[str, str | None]:
    return {name.upper(): _as_text(field.default) for name, field in Settings.model_fields.items()}


def _values(path: Path) -> dict[str, str]:
    lines = (line for line in path.read_text().splitlines() if line and not line.startswith("#"))
    return dict(line.split("=", 1) for line in lines)


def _named(path: Path) -> set[str]:
    return set(re.findall(r"^#? ?([A-Z][A-Z0-9_]*)=", path.read_text(), re.M))


def test_the_page_states_the_default_of_every_api_setting() -> None:
    rows = _rows()
    expected = {name: value for name, value in _defaults().items() if name not in TEST_ONLY}
    assert {name: rows.get(name, "not listed") for name in expected} == expected


def test_the_page_states_the_object_store_defaults() -> None:
    source = (REPO_ROOT / "backend/app/services/artifact_storage.py").read_text()
    read = dict(re.findall(r'_env\("(S3_[A-Z0-9_]+)", "([^"]*)"\)', source))
    assert "S3_BUCKET" in read
    rows = _rows()
    assert {name: rows.get(name, "not listed") for name in read} == {name: v or None for name, v in read.items()}


def test_the_page_lists_every_compose_variable_and_template_line() -> None:
    compose = set(re.findall(r"(?<!\$)\$\{([A-Z][A-Z0-9_]*)", (REPO_ROOT / "docker-compose.yml").read_text()))
    assert len(compose) > 20
    named = (compose - COMPOSE_INTERNAL).union(*(_named(p) for p in (RUNTIME, ADMIN, *DEVELOPER)))
    assert sorted(named - _rows().keys()) == []


def test_the_server_template_does_not_repeat_a_default() -> None:
    """A repeated default would hold a server on the old value when the default changes."""
    defaults = _defaults()
    repeated = [k for k, v in _values(RUNTIME).items() if k in defaults and defaults[k] == v]
    assert repeated == []
    assert not _values(ADMIN).keys() & _values(RUNTIME).keys()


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

    for name in [*Settings.model_fields, *_values(RUNTIME)]:
        monkeypatch.delenv(name.upper(), raising=False)
    for name, value in _values(RUNTIME).items():
        monkeypatch.setenv(name, "x" * 40 if "change-me" in value or not value else value)
    for name in ("S3_ACCESS_KEY", "S3_SECRET_KEY"):
        monkeypatch.setattr(artifact_storage, name, "x" * 40)
    monkeypatch.setenv("DEPLOYMENT_MODE", mode)
    validate_deployment_safety(Settings(_env_file=None))
