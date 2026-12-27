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
TEMPLATES = {name: REPO_ROOT / f"{name}.example" for name in (".env.selfhosted", ".env.db-admin")}

#: The secrets an operator must not leave unset: every placeholder in the templates, and the cursor key.
SECRETS = sorted(
    {"PAGING_CURSOR_KEY"}
    | {
        line.split("=", 1)[0]
        for template in TEMPLATES.values()
        for line in template.read_text().splitlines()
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


def test_only_the_database_and_init_get_the_admin_and_owner_passwords(tmp_path: Path) -> None:
    sentinels = {"DB_ADMIN_PASSWORD": "sentinel-admin-7f3a", "DB_OWNER_PASSWORD": "sentinel-owner-7f3a"}
    for name, template in TEMPLATES.items():
        (tmp_path / name).write_text(template.read_text())
    with (tmp_path / ".env.db-admin").open("a") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in sentinels.items())
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("docker is not installed, so the rendered environments cannot be checked")
    args = [docker, "compose", "-f", str(COMPOSE_FILE), "--project-directory", str(tmp_path), "--profile", "*"]
    for name in TEMPLATES:
        args += ["--env-file", str(tmp_path / name)]
    result = subprocess.run(
        [*args, "config", "--format", "json"],
        capture_output=True,
        text=True,
        timeout=60,
        # Only the env files decide; nothing from the caller's shell leaks in.
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    assert services.keys() == SERVICES.keys()
    for value in sentinels.values():
        assert value in json.dumps(services["init"]), "the sentinels never reached compose"
        for name, service in services.items():
            if name not in {"db", "init"}:
                assert value not in json.dumps(service), f"{name} is given a database admin or owner password"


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


def _make_env(out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(MAKE_ENV), "--yes", "--dir", str(out)],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k != "TCKDB_BOOTSTRAP_PASSWORD"},
    )


def _values(path: Path) -> dict[str, str]:
    lines = (line for line in path.read_text().splitlines() if line and not line.startswith("#"))
    return dict(line.split("=", 1) for line in lines)


def test_make_env_generates_every_secret(tmp_path: Path) -> None:
    result = _make_env(tmp_path)
    assert result.returncode == 0, result.stderr
    runtime, admin = tmp_path / ".env.selfhosted", tmp_path / ".env.db-admin"
    for path in (runtime, admin):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert "=change-me" not in path.read_text()
    env = _values(runtime) | _values(admin)
    for name in [*SECRETS, "TCKDB_BOOTSTRAP_PASSWORD"]:
        assert len(env.get(name, "")) >= 16, name
    # The API reads the runtime file, so no operator credential may be in it.
    assert not {"DB_ADMIN_PASSWORD", "DB_OWNER_PASSWORD", "TCKDB_BOOTSTRAP_PASSWORD"} & _values(runtime).keys()


def test_make_env_refuses_to_overwrite(tmp_path: Path) -> None:
    assert _make_env(tmp_path).returncode == 0
    before = (tmp_path / ".env.selfhosted").read_text()
    again = _make_env(tmp_path)
    assert again.returncode == 1
    assert "already exists" in again.stderr
    assert (tmp_path / ".env.selfhosted").read_text() == before
