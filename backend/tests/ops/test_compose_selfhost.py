"""Mistakes in ``docker-compose.yml`` or ``tckdb_make_env.sh`` that would be dangerous or silent.

The checks are about what must never happen, not about what the file lists, so
a new service, volume or setting needs no change here.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
SERVICES = yaml.safe_load(COMPOSE_FILE.read_text())["services"]
MAKE_ENV = REPO_ROOT / "backend/scripts/ops/tckdb_make_env.sh"
TEMPLATE = REPO_ROOT / ".env.selfhosted.example"

#: The secrets an operator must not leave unset: every placeholder in the template, and the cursor key.
SECRETS = sorted(
    {"PAGING_CURSOR_KEY"}
    | {
        line.split("=", 1)[0]
        for line in TEMPLATE.read_text().splitlines()
        if "=change-me" in line and not line.startswith("#")
    }
)


# ---------------------------------------------------------------------------
# Who can reach what
# ---------------------------------------------------------------------------


def test_only_the_web_ui_publishes_a_port_off_loopback() -> None:
    checked = 0
    for name, service in SERVICES.items():
        # The web UI's address is configurable, and must default to loopback.
        prefix = "${TCKDB_WEB_BIND:-127.0.0.1}:" if name == "frontend" else "127.0.0.1:"
        for port in service.get("ports", []):
            loopback = port.get("host_ip") == "127.0.0.1" if isinstance(port, dict) else port.startswith(prefix)
            assert loopback, f"{name} publishes {port!r} off loopback"
            checked += 1
    assert checked, "no port was checked"
    # A service on the host's network publishes everything it listens on; the tunnel only dials out.
    assert {name for name, svc in SERVICES.items() if svc.get("network_mode") == "host"} <= {"cloudflared"}


#: The operator's passwords, and the services that may hold each.
OPERATOR_PASSWORDS = {
    "DB_ADMIN_PASSWORD": {"db", "init"},
    "DB_OWNER_PASSWORD": {"init"},
    "TCKDB_BOOTSTRAP_PASSWORD": {"init"},
}


#: ``docker compose`` arguments that resolve every service of every profile.
CONFIG_JSON = ("--profile", "*", "config", "--format", "json")


@pytest.mark.parametrize("key", OPERATOR_PASSWORDS)
def test_an_operator_password_in_the_env_file_reaches_only_who_needs_it(tmp_path: Path, key: str) -> None:
    sentinel = f"sentinel-{key.lower()}-7f3a"
    lines = [line for line in TEMPLATE.read_text().splitlines() if not line.startswith(f"{key}=")]
    (tmp_path / ".env").write_text("\n".join([*lines, f"{key}={sentinel}", ""]))
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("docker is not installed, so the rendered environments cannot be checked")
    result = subprocess.run(
        [docker, "compose", "-f", str(COMPOSE_FILE), "--project-directory", str(tmp_path), *CONFIG_JSON],
        capture_output=True,
        text=True,
        timeout=60,
        # Only the env file decides; nothing from the caller's shell leaks in.
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    assert services.keys() == SERVICES.keys()
    holders = {name for name, service in services.items() if sentinel in json.dumps(service)}
    assert holders == OPERATOR_PASSWORDS[key]


# ---------------------------------------------------------------------------
# The object store
# ---------------------------------------------------------------------------


def test_the_object_store_is_not_on_the_default_network() -> None:
    # Its internal ports take no credentials.
    networks = SERVICES["seaweedfs"].get("networks")
    assert networks and "default" not in networks


def _script(parts: list[str], shell: list[str]) -> str:
    assert parts[:2] == shell, parts
    # Compose turns ``$$`` into ``$`` before the container sees it.
    return parts[2].replace("$$", "$")


def _stub(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def _run_store(tmp_path: Path, key: str | None) -> subprocess.CompletedProcess:
    _stub(tmp_path / "entrypoint.sh", 'echo "ran $*"')
    script = _script(SERVICES["seaweedfs"]["entrypoint"], ["/bin/sh", "-c"])
    assert "exec /entrypoint.sh " in script
    script = script.replace("exec /entrypoint.sh ", f"exec {tmp_path / 'entrypoint.sh'} ")
    env = {"PATH": os.environ["PATH"]} | ({} if key is None else {"SEAWEEDFS_JWT_KEY": key})
    return subprocess.run(
        ["/bin/sh", "-c", script, "seaweedfs", "mini"], env=env, capture_output=True, text=True, timeout=10
    )


@pytest.mark.parametrize("key", [None, "", "short-key"], ids=["unset", "empty", "short"])
def test_the_object_store_refuses_to_start_without_a_key(tmp_path: Path, key: str | None) -> None:
    result = _run_store(tmp_path, key)
    assert result.returncode == 78, result
    assert "ran " not in result.stdout


def test_the_object_store_starts_with_a_key(tmp_path: Path) -> None:
    result = _run_store(tmp_path, "0123456789abcdef")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "ran mini\n"


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", SECRETS)
@pytest.mark.parametrize("value", ["", "change-me-something"], ids=["empty", "change-me"])
def test_init_refuses_a_placeholder_secret_before_doing_anything(tmp_path: Path, name: str, value: str) -> None:
    log = tmp_path / "calls.log"
    for program in ("python", "alembic"):
        _stub(tmp_path / program, f'echo "{program} $*" >> "{log}"')
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "TCKDB_BOOTSTRAP_USERNAME": "admin"}
    env |= dict.fromkeys(SECRETS, "s" * 40) | {name: value}
    script = _script(SERVICES["init"]["command"], ["sh", "-ec"])
    result = subprocess.run(["sh", "-ec", script], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert f"init: {name} is empty or still a change-me placeholder" in result.stderr
    assert not log.exists()


# ---------------------------------------------------------------------------
# tckdb_make_env.sh
# ---------------------------------------------------------------------------


def _make_env(out: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(MAKE_ENV), "--yes", "--dir", str(out), *args],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k != "TCKDB_BOOTSTRAP_PASSWORD"},
    )


def _values(path: Path) -> dict[str, str]:
    lines = (line for line in path.read_text().splitlines() if line and not line.startswith("#"))
    return dict(line.split("=", 1) for line in lines)


def test_make_env_writes_one_private_file_with_every_secret(tmp_path: Path) -> None:
    result = _make_env(tmp_path)
    assert result.returncode == 0, result.stderr
    assert [path.name for path in tmp_path.iterdir()] == [".env"]
    path = tmp_path / ".env"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "=change-me" not in path.read_text()
    env = _values(path)
    for name in [*SECRETS, *OPERATOR_PASSWORDS]:
        assert len(env.get(name, "")) >= 16, name


def test_make_env_refuses_to_overwrite(tmp_path: Path) -> None:
    assert _make_env(tmp_path).returncode == 0
    before = (tmp_path / ".env").read_text()
    again = _make_env(tmp_path)
    assert again.returncode == 1
    assert "already exists" in again.stderr
    assert "development" in again.stderr
    assert (tmp_path / ".env").read_text() == before


def test_make_env_forced_over_a_development_env_does_not_adopt_its_project(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text((REPO_ROOT / ".env.example").read_text())
    result = _make_env(tmp_path, "--force")
    assert result.returncode == 0, result.stderr
    assert _values(tmp_path / ".env")["COMPOSE_PROJECT_NAME"] == "tckdb"
