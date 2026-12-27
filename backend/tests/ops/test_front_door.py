"""``./tckdb``: one front door for operating a compose self-host.

Pinned here:

* every compose-backed command runs ``docker compose`` with the same flags:
  the env file, the admin env file beside it when it exists, and the profiles
  in use, from the repository root whatever the caller's directory;
* the profiles are chosen by the rule ``tckdb_selfhost_upgrade.sh`` follows
  (``--profile``, then ``TCKDB_COMPOSE_PROFILES``, then ``COMPOSE_PROFILES`` in
  the env file, then ``selfhost``), and a parity test drives both scripts
  through the same cases and compares the flags they hand to compose;
* ``down`` names every profile in use and every other profile the compose file
  defines, so no container is left behind;
* ``env``, ``upgrade`` and ``backup`` call the operator scripts where they are,
  with the arguments unchanged;
* ``status`` follows the upgrade script's health-URL derivation;
* an unknown command exits 2, ``--help`` runs nothing, and an env file's
  contents are never printed.

``docker`` and ``curl`` are stubs on ``PATH`` that log their arguments. The
operator scripts are stubs in a temporary copy of the repository layout, except
in the parity test, which copies in the real upgrade script.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONT_DOOR = REPO_ROOT / "tckdb"
UPGRADE = REPO_ROOT / "deploy/scripts/tckdb_selfhost_upgrade.sh"

SENTINEL = "sentinel-7f3a"

#: What `docker compose config --profiles` answers in the stub.
ALL_PROFILES = ["cloudflare", "mcp", "selfhost", "worker"]

_DOCKER_STUB = r"""#!/bin/bash
echo "docker $*" >> "$LOG"
for a in "$@"; do
    if [ "$a" = "--profiles" ]; then
        [ -e "$CONFIG_PROFILES_FAIL" ] && exit 1
        printf '%s\n' cloudflare mcp selfhost worker
        exit 0
    fi
done
exit 0
"""

_CURL_STUB = r"""#!/bin/bash
echo "curl $*" >> "$LOG"
[ -e "$CURL_FAIL" ] && exit 22
echo '{"status":"ok"}'
exit 0
"""

_SCRIPT_STUB = r"""#!/bin/bash
echo "SCRIPT $(basename "$0") $* | env=${TCKDB_ENV_FILE-unset} admin=${TCKDB_ADMIN_ENV_FILE-unset}" >> "$LOG"
exit 0
"""

MAKE_ENV_REL = "backend/scripts/ops/tckdb_make_env.sh"
BACKUP_REL = "backend/scripts/ops/tckdb_backup.sh"
UPGRADE_REL = "deploy/scripts/tckdb_selfhost_upgrade.sh"


def _write(path: Path, body: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(mode)


@dataclass
class Rig:
    root: Path
    elsewhere: Path
    log: Path

    @property
    def env_file(self) -> Path:
        return self.root / ".env.selfhosted"

    @property
    def admin_file(self) -> Path:
        return self.root / ".env.db-admin"

    def set_profiles_line(self, line: str | None) -> None:
        lines = [f"DB_PASSWORD={SENTINEL}", f"S3_SECRET_KEY={SENTINEL}"]
        if line is not None:
            lines.append(line)
        self.env_file.write_text("\n".join(lines) + "\n")

    def run(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        full = {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "HOME": str(self.elsewhere),
            "LOG": str(self.log),
            "CONFIG_PROFILES_FAIL": str(self.root / "config_fail"),
            "CURL_FAIL": str(self.root / "curl_fail"),
        }
        for key, value in env.items():
            if value == "":
                full.pop(key, None)
            else:
                full[key] = value
        return subprocess.run(
            ["bash", str(self.root / "tckdb"), *args],
            cwd=cwd or self.elsewhere,
            capture_output=True,
            text=True,
            timeout=60,
            env=full,
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def docker_calls(self) -> list[str]:
        return [c for c in self.calls() if c.startswith("docker ")]

    def prefix(self, *profiles: str, admin: bool = True) -> str:
        parts = ["docker", "compose", "--env-file", str(self.env_file)]
        if admin:
            parts += ["--env-file", str(self.admin_file)]
        for p in profiles:
            parts += ["--profile", p]
        return " ".join(parts)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    root = tmp_path / "repo"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root.mkdir()
    shutil.copy2(FRONT_DOOR, root / "tckdb")
    _write(root / "docker-compose.yml", "services: {}\n")
    for rel in (MAKE_ENV_REL, BACKUP_REL, UPGRADE_REL):
        _write(root / rel, _SCRIPT_STUB, 0o755)
    _write(root / "bin/docker", _DOCKER_STUB, 0o755)
    _write(root / "bin/curl", _CURL_STUB, 0o755)
    r = Rig(root=root, elsewhere=elsewhere, log=tmp_path / "log")
    r.set_profiles_line("COMPOSE_PROFILES=selfhost,cloudflare")
    r.admin_file.write_text(f"DB_ADMIN_PASSWORD={SENTINEL}\n")
    return r


# ---------------------------------------------------------------------------
# The file itself
# ---------------------------------------------------------------------------


def test_front_door_is_an_executable_bash_script_in_strict_mode():
    assert FRONT_DOOR.is_file()
    assert os.access(FRONT_DOOR, os.X_OK)
    text = FRONT_DOOR.read_text()
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text


def test_front_door_is_tracked_executable():
    out = subprocess.run(
        ["git", "ls-files", "-s", "--", "tckdb"], cwd=REPO_ROOT, capture_output=True, text=True
    )
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    assert out.stdout.startswith("100755 "), out.stdout


# ---------------------------------------------------------------------------
# Compose-backed commands
# ---------------------------------------------------------------------------


def test_up_runs_compose_with_env_files_profiles_and_wait(rig: Rig):
    result = rig.run("up")
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [f"docker {rig.prefix('selfhost', 'cloudflare')[len('docker '):]} up -d --wait"]


def test_the_admin_env_file_is_omitted_when_absent(rig: Rig):
    rig.admin_file.unlink()
    assert rig.run("up").returncode == 0
    assert rig.docker_calls() == [f"{rig.prefix('selfhost', 'cloudflare', admin=False)} up -d --wait"]


def test_the_caller_directory_does_not_matter_and_a_relative_env_file_is_made_absolute(rig: Rig):
    moved = rig.root / "conf"
    moved.mkdir()
    shutil.move(str(rig.env_file), str(moved / "prod.env"))
    (moved / ".env.db-admin").write_text("X=1\n")
    result = rig.run("up", cwd=rig.root.parent, TCKDB_ENV_FILE="repo/conf/prod.env")
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [
        f"docker compose --env-file {moved / 'prod.env'} --env-file {moved / '.env.db-admin'} "
        "--profile selfhost --profile cloudflare up -d --wait"
    ]


def test_the_admin_env_file_can_be_named_explicitly(rig: Rig):
    other = rig.root / "admin.env"
    other.write_text("X=1\n")
    assert rig.run("up", TCKDB_ADMIN_ENV_FILE=str(other)).returncode == 0
    assert f"--env-file {other} --profile" in rig.docker_calls()[0]


def test_compose_runs_from_the_repository_root(rig: Rig):
    _write(rig.root / "bin/docker", '#!/bin/bash\necho "cwd=$PWD" >> "$LOG"\n', 0o755)
    assert rig.run("ps").returncode == 0
    assert rig.calls() == [f"cwd={rig.root.resolve()}"]


def test_a_symlink_on_path_finds_the_repository(rig: Rig, tmp_path: Path):
    link_dir = tmp_path / "linkbin"
    link_dir.mkdir()
    (link_dir / "tckdb").symlink_to(rig.root / "tckdb")
    result = subprocess.run(
        [str(link_dir / "tckdb"), "ps"],
        cwd=rig.elsewhere,
        capture_output=True,
        text=True,
        env={"PATH": f"{rig.root / 'bin'}:{os.environ['PATH']}", "HOME": str(rig.elsewhere), "LOG": str(rig.log)},
    )
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [f"{rig.prefix('selfhost', 'cloudflare')} ps"]


#: (COMPOSE_PROFILES line in the env file, TCKDB_COMPOSE_PROFILES, --profile flags, expected profiles)
PROFILE_CASES = {
    "default": (None, "", [], ["selfhost"]),
    "env-file": ("COMPOSE_PROFILES=selfhost,cloudflare", "", [], ["selfhost", "cloudflare"]),
    "env-file-quoted-spaced": ('COMPOSE_PROFILES="selfhost, cloudflare"', "", [], ["selfhost", "cloudflare"]),
    "env-file-empty-entries": ("COMPOSE_PROFILES=selfhost,,cloudflare,", "", [], ["selfhost", "cloudflare"]),
    "env-file-empty-value": ("COMPOSE_PROFILES=", "", [], ["selfhost"]),
    "variable-beats-env-file": ("COMPOSE_PROFILES=selfhost,cloudflare", "worker, mcp", [], ["worker", "mcp"]),
    "flags-beat-variable": ("COMPOSE_PROFILES=selfhost", "worker", ["mcp", "selfhost"], ["mcp", "selfhost"]),
}


@pytest.mark.parametrize("case", sorted(PROFILE_CASES))
def test_profiles_follow_flags_then_variable_then_env_file_then_selfhost(rig: Rig, case: str):
    line, variable, flags, expected = PROFILE_CASES[case]
    rig.set_profiles_line(line)
    front = [arg for p in flags for arg in ("--profile", p)]
    result = rig.run(*front, "ps", TCKDB_COMPOSE_PROFILES=variable)
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [f"{rig.prefix(*expected)} ps"]


def test_the_last_compose_profiles_line_wins(rig: Rig):
    rig.env_file.write_text("COMPOSE_PROFILES=worker\nCOMPOSE_PROFILES=mcp\n")
    assert rig.run("ps").returncode == 0
    assert rig.docker_calls() == [f"{rig.prefix('mcp')} ps"]


@pytest.mark.parametrize("case", sorted(PROFILE_CASES))
def test_front_door_and_upgrade_script_hand_compose_the_same_flags(rig: Rig, case: str):
    line, variable, flags, _ = PROFILE_CASES[case]
    rig.set_profiles_line(line)
    flag_args = [arg for p in flags for arg in ("--profile", p)]
    shutil.copy2(UPGRADE, rig.root / UPGRADE_REL)
    env = {"TCKDB_COMPOSE_PROFILES": variable}

    assert rig.run(*flag_args, "ps", **env).returncode == 0
    mine = rig.docker_calls()
    assert len(mine) == 1
    rig.log.unlink()

    # Outside a git checkout `--check` skips the tag lookup and asks compose what is running.
    result = rig.run("upgrade", "--check", *flag_args, **env)
    assert result.returncode == 0, result.stderr
    ours = [c for c in rig.docker_calls() if " ps " in c]
    assert ours, rig.calls()
    theirs = {c.split(" ps ")[0] for c in ours}
    assert theirs == {mine[0].split(" ps")[0]}


def test_upgrade_script_alone_resolves_like_the_front_door(rig: Rig):
    """Run the real script directly, so the front door's handover is not what is compared."""
    shutil.copy2(UPGRADE, rig.root / UPGRADE_REL)
    rig.set_profiles_line("COMPOSE_PROFILES=selfhost, mcp")
    env = {
        "PATH": f"{rig.root / 'bin'}:{os.environ['PATH']}",
        "HOME": str(rig.elsewhere),
        "LOG": str(rig.log),
        "TCKDB_ENV_FILE": str(rig.env_file),
    }
    theirs = subprocess.run(
        ["bash", str(rig.root / UPGRADE_REL), "--check"], capture_output=True, text=True, env=env, cwd=rig.elsewhere
    )
    assert theirs.returncode == 0, theirs.stderr
    upgrade_calls = [c.split(" ps ")[0] for c in rig.docker_calls() if " ps " in c]
    rig.log.unlink()
    assert rig.run("ps").returncode == 0
    assert {c.split(" ps")[0] for c in rig.docker_calls()} == set(upgrade_calls)


def test_a_profile_list_with_no_name_in_it_is_a_usage_error(rig: Rig):
    result = rig.run("ps", TCKDB_COMPOSE_PROFILES=" , ")
    assert result.returncode == 2
    assert "profile" in result.stderr
    assert rig.calls() == []


def test_down_names_every_profile_in_use_then_every_other_profile(rig: Rig):
    rig.set_profiles_line("COMPOSE_PROFILES=selfhost")
    result = rig.run("down")
    assert result.returncode == 0, result.stderr
    base = rig.prefix().rstrip()
    assert rig.docker_calls() == [
        f"{base} config --profiles",
        f"{rig.prefix('selfhost', 'cloudflare', 'mcp', 'worker')} down",
    ]


def test_down_keeps_the_profiles_in_use_first_and_in_order(rig: Rig):
    result = rig.run("--profile", "worker", "--profile", "selfhost", "down", "--remove-orphans")
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls()[-1] == (
        f"{rig.prefix('worker', 'selfhost', 'cloudflare', 'mcp')} down --remove-orphans"
    )


def test_down_passes_volume_removal_through(rig: Rig):
    assert rig.run("down", "-v").returncode == 0
    assert rig.docker_calls()[-1].endswith(" down -v")


def test_down_covers_a_profile_that_is_not_in_the_env_file(rig: Rig):
    """A container started under mcp, which the env file does not list, is taken down too."""
    assert rig.run("down").returncode == 0
    assert "--profile mcp " in rig.docker_calls()[-1]


def test_down_stops_when_the_profile_list_cannot_be_read(rig: Rig):
    (rig.root / "config_fail").write_text("")
    result = rig.run("down")
    assert result.returncode == 1
    assert "profiles" in result.stderr
    assert not any(c.endswith(" down") for c in rig.docker_calls())


@pytest.mark.parametrize(
    ("args", "tail"),
    [
        (["restart"], "restart"),
        (["restart", "tckdb-api"], "restart tckdb-api"),
        (["ps"], "ps"),
        (["logs", "api", "-f"], "logs api -f"),
        (["logs"], "logs"),
        (["pull"], "pull"),
        (["config", "--format", "json"], "config --format json"),
        (["compose", "exec", "-T", "db", "true"], "exec -T db true"),
    ],
)
def test_other_commands_pass_their_arguments_after_the_compose_flags(rig: Rig, args: list[str], tail: str):
    result = rig.run(*args)
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [f"{rig.prefix('selfhost', 'cloudflare')} {tail}"]


def test_config_without_arguments_lists_services_and_prints_no_model(rig: Rig):
    assert rig.run("config").returncode == 0
    assert rig.docker_calls() == [f"{rig.prefix('selfhost', 'cloudflare')} config --services"]


def test_a_failing_compose_command_fails_the_front_door(rig: Rig):
    _write(rig.root / "bin/docker", "#!/bin/bash\nexit 3\n", 0o755)
    assert rig.run("ps").returncode == 3


@pytest.mark.parametrize("command", ["up", "down", "restart", "ps", "logs", "pull", "config", "compose", "status"])
def test_a_missing_env_file_is_refused_before_docker_runs(rig: Rig, command: str):
    rig.env_file.unlink()
    result = rig.run(command)
    assert result.returncode == 1
    assert str(rig.env_file) in result.stderr
    assert "./tckdb env" in result.stderr
    assert rig.calls() == []


def test_docker_missing_is_reported(rig: Rig):
    (rig.root / "bin/docker").unlink()
    bare = tmp_bin_without(rig, "docker")
    result = rig.run("ps", PATH=bare)
    assert result.returncode == 1
    assert "docker" in result.stderr


def tmp_bin_without(rig: Rig, tool: str) -> str:
    """A PATH holding bash and coreutils but not *tool*."""
    shim = rig.root / "shim"
    shim.mkdir(exist_ok=True)
    for name in ("bash", "sed", "tail", "dirname", "readlink", "cat", "tr", "head", "printf", "mkdir", "env"):
        found = shutil.which(name)
        if found and not (shim / name).exists():
            (shim / name).symlink_to(found)
    return str(shim)


# ---------------------------------------------------------------------------
# Pass-through to the operator scripts
# ---------------------------------------------------------------------------


def test_env_runs_the_make_env_script_with_its_arguments_and_needs_no_env_file(rig: Rig):
    rig.env_file.unlink()
    result = rig.run("env", "--access", "lan", "--lan-address", "192.168.1.20")
    assert result.returncode == 0, result.stderr
    assert rig.calls() == [
        "SCRIPT tckdb_make_env.sh --access lan --lan-address 192.168.1.20 | env=unset admin=unset"
    ]


def test_env_writes_beside_a_named_env_file(rig: Rig, tmp_path: Path):
    target = tmp_path / "site" / ".env.selfhosted"
    result = rig.run("env", "--access", "cloudflare", TCKDB_ENV_FILE=str(target))
    assert result.returncode == 0, result.stderr
    assert rig.calls()[0].startswith(f"SCRIPT tckdb_make_env.sh --dir {target.parent} --access cloudflare")


def test_env_keeps_an_explicit_dir(rig: Rig, tmp_path: Path):
    result = rig.run("env", "--dir", "/srv/x", TCKDB_ENV_FILE=str(tmp_path / ".env.selfhosted"))
    assert result.returncode == 0, result.stderr
    assert rig.calls()[0].startswith("SCRIPT tckdb_make_env.sh --dir /srv/x |")


@pytest.mark.parametrize("command", ["env", "backup"])
def test_a_profile_flag_is_refused_where_it_does_not_apply(rig: Rig, command: str):
    result = rig.run("--profile", "cloudflare", command)
    assert result.returncode == 2
    assert "does not apply" in result.stderr
    assert rig.calls() == []


def test_upgrade_runs_the_upgrade_script_with_its_arguments_and_the_env_files(rig: Rig):
    result = rig.run("upgrade", "--release", "0.5.0")
    assert result.returncode == 0, result.stderr
    assert rig.calls() == [
        f"SCRIPT tckdb_selfhost_upgrade.sh --release 0.5.0 | env={rig.env_file} admin={rig.admin_file}"
    ]


def test_upgrade_hands_on_the_global_profile_flags(rig: Rig):
    result = rig.run("--profile", "selfhost", "--profile", "mcp", "upgrade", "--check")
    assert result.returncode == 0, result.stderr
    assert rig.calls() == [
        "SCRIPT tckdb_selfhost_upgrade.sh --profile selfhost --profile mcp --check "
        f"| env={rig.env_file} admin={rig.admin_file}"
    ]


def test_backup_runs_the_backup_script_with_the_env_file(rig: Rig):
    result = rig.run("backup", "--dest", "x")
    assert result.returncode == 0, result.stderr
    assert rig.calls() == [f"SCRIPT tckdb_backup.sh --dest x | env={rig.env_file} admin=unset"]


def test_reset_password_runs_the_script_in_the_api_container(rig: Rig):
    result = rig.run("reset-password", "alice", "--revoke-api-keys")
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [
        f"{rig.prefix('selfhost', 'cloudflare')} exec -T tckdb-api /opt/conda/bin/python "
        "scripts/reset_password.py --username alice --revoke-api-keys"
    ]


@pytest.mark.parametrize("args", [[], [""], ["--revoke-api-keys"]])
def test_reset_password_without_a_username_runs_nothing(rig: Rig, args: list[str]):
    result = rig.run("reset-password", *args)
    assert result.returncode == 2
    assert "needs a username" in result.stderr
    assert rig.calls() == []


def test_a_script_failure_is_the_front_doors_exit_code(rig: Rig):
    _write(rig.root / BACKUP_REL, "#!/bin/bash\nexit 7\n", 0o755)
    assert rig.run("backup").returncode == 7


def test_upgrade_without_the_upgrade_script_says_how_to_upgrade_instead(rig: Rig):
    (rig.root / UPGRADE_REL).unlink()
    result = rig.run("upgrade")
    assert result.returncode == 1
    assert "Upgrade" in result.stderr
    assert rig.calls() == []


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bind", "port", "expected"),
    [
        ("", "", "http://127.0.0.1:8011/api/v1/status"),
        ("0.0.0.0", "", "http://127.0.0.1:8011/api/v1/status"),
        ("::", "", "http://[::1]:8011/api/v1/status"),
        ("[::1]", "", "http://[::1]:8011/api/v1/status"),
        ("192.168.1.20", "9000", "http://192.168.1.20:9000/api/v1/status"),
        ("fd00::5", "8080", "http://[fd00::5]:8080/api/v1/status"),
    ],
)
def test_status_derives_its_url_like_the_upgrade_script(rig: Rig, bind: str, port: str, expected: str):
    result = rig.run("status", TCKDB_WEB_BIND=bind, TCKDB_WEB_PORT=port)
    assert result.returncode == 0, result.stderr
    assert rig.docker_calls() == [f"{rig.prefix('selfhost', 'cloudflare')} ps"]
    assert [c for c in rig.calls() if c.startswith("curl ")] == [f"curl -fsS --max-time 10 {expected}"]
    assert '{"status":"ok"}' in result.stdout


def test_status_reads_the_bind_and_port_from_the_env_file(rig: Rig):
    rig.env_file.write_text("TCKDB_WEB_BIND=10.0.0.5\nTCKDB_WEB_PORT=9100\n")
    assert rig.run("status").returncode == 0
    assert next(c for c in rig.calls() if c.startswith("curl ")).endswith("http://10.0.0.5:9100/api/v1/status")


def test_an_exported_bind_beats_the_env_file(rig: Rig):
    rig.env_file.write_text("TCKDB_WEB_BIND=10.0.0.5\nTCKDB_WEB_PORT=9100\n")
    assert rig.run("status", TCKDB_WEB_BIND="127.0.0.1", TCKDB_WEB_PORT="8011").returncode == 0
    assert next(c for c in rig.calls() if c.startswith("curl ")).endswith("http://127.0.0.1:8011/api/v1/status")


def test_status_url_override(rig: Rig):
    assert rig.run("status", TCKDB_STATUS_URL="http://example.invalid/s").returncode == 0
    assert [c for c in rig.calls() if c.startswith("curl ")] == ["curl -fsS --max-time 10 http://example.invalid/s"]


def test_status_fails_when_the_request_fails(rig: Rig):
    (rig.root / "curl_fail").write_text("")
    result = rig.run("status")
    assert result.returncode == 1
    assert "status" in result.stderr
    assert len(rig.docker_calls()) == 1


def test_status_makes_one_get_to_the_status_route(rig: Rig, fake_host):
    (rig.root / "bin/curl").unlink()
    result = rig.run("status", TCKDB_WEB_BIND="127.0.0.1", TCKDB_WEB_PORT=str(fake_host.port))
    assert result.returncode == 0, result.stderr
    assert [(r.method, r.path) for r in fake_host.requests] == [("GET", "/api/v1/status")]


def test_status_exits_1_on_a_non_200_answer(rig: Rig, fake_host):
    (rig.root / "bin/curl").unlink()
    fake_host.set_json("/api/v1/status", {"status": "down"}, code=503)
    result = rig.run("status", TCKDB_WEB_BIND="127.0.0.1", TCKDB_WEB_PORT=str(fake_host.port))
    assert result.returncode == 1


# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------

COMMANDS = ["env", "up", "down", "restart", "ps", "logs", "pull", "config", "upgrade", "backup", "reset-password", "compose", "status"]


def test_unknown_command_exits_2_and_lists_the_commands(rig: Rig):
    result = rig.run("frobnicate")
    assert result.returncode == 2
    assert "frobnicate" in result.stderr
    for command in COMMANDS:
        assert command in result.stderr
    assert rig.calls() == []


def test_no_command_exits_2_with_the_list(rig: Rig):
    result = rig.run()
    assert result.returncode == 2
    assert "up" in result.stderr and "down" in result.stderr


def test_an_unknown_global_option_exits_2(rig: Rig):
    result = rig.run("--bogus", "ps")
    assert result.returncode == 2
    assert "--bogus" in result.stderr
    assert rig.calls() == []


def test_profile_needs_a_name(rig: Rig):
    assert rig.run("--profile").returncode == 2
    assert rig.run("--profile", "--help").returncode == 0
    assert rig.run("--profile", "-x", "ps").returncode == 2


@pytest.mark.parametrize("args", [["--help"], ["-h"], ["--bogus", "--help"], ["--profile", "cloudflare", "-h"]])
def test_help_prints_usage_and_runs_nothing(rig: Rig, args: list[str]):
    rig.env_file.unlink()
    result = rig.run(*args)
    assert result.returncode == 0, result.stderr
    assert "USAGE" in result.stdout and "tckdb" in result.stdout
    for command in COMMANDS:
        assert command in result.stdout
    assert rig.calls() == []


@pytest.mark.parametrize(
    "command", ["up", "down", "restart", "ps", "logs", "pull", "config", "reset-password", "compose", "status"]
)
@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_command_help_prints_that_commands_help_and_runs_nothing(rig: Rig, command: str, flag: str):
    rig.env_file.unlink()
    result = rig.run(command, flag)
    assert result.returncode == 0, result.stderr
    assert f"tckdb {command}" in result.stdout
    assert rig.calls() == []


@pytest.mark.parametrize("command", ["env", "upgrade", "backup"])
def test_script_commands_forward_help_to_the_script(rig: Rig, command: str):
    rig.env_file.unlink()
    result = rig.run(command, "--help")
    assert result.returncode == 0, result.stderr
    assert len(rig.calls()) == 1 and rig.calls()[0].startswith("SCRIPT tckdb_")
    assert "--help" in rig.calls()[0]
    assert rig.docker_calls() == []


def test_upgrade_help_without_the_upgrade_script_still_answers(rig: Rig):
    (rig.root / UPGRADE_REL).unlink()
    result = rig.run("upgrade", "--help")
    assert result.returncode == 0, result.stderr
    assert "tckdb upgrade" in result.stdout
    assert rig.calls() == []


def test_the_header_names_every_variable_the_script_reads():
    import re

    code = "\n".join(line for line in FRONT_DOOR.read_text().splitlines() if not line.lstrip().startswith("#"))
    read = set(re.findall(r"\$\{(TCKDB_[A-Z0-9_]+)", code))
    assert {"TCKDB_ENV_FILE", "TCKDB_ADMIN_ENV_FILE", "TCKDB_COMPOSE_PROFILES", "TCKDB_STATUS_URL"} <= read
    header = "\n".join(line for line in FRONT_DOOR.read_text().splitlines() if line.startswith("#"))
    assert {var for var in read if var not in header} == set()


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["up"],
        ["down"],
        ["restart"],
        ["ps"],
        ["logs", "api"],
        ["pull"],
        ["config"],
        ["compose", "ps"],
        ["upgrade"],
        ["backup"],
        ["reset-password", "alice"],
        ["env"],
        ["status"],
        ["--help"],
        ["frobnicate"],
    ],
    ids=lambda a: " ".join(a),
)
def test_no_env_file_content_reaches_the_output_or_a_command_line(rig: Rig, args: list[str]):
    result = rig.run(*args)
    assert SENTINEL not in result.stdout
    assert SENTINEL not in result.stderr
    assert SENTINEL not in "\n".join(rig.calls())
