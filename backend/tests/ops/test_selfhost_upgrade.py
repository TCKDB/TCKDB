"""``tckdb_selfhost_upgrade.sh``: pin each self-host image to its own tag.

Pinned here:

* the paths that build each image equal ``on.push.paths`` of the matching
  ``build-<image>-image.yml`` workflow, image by image and path by path;
* argument handling: unknown options, a missing or malformed ``--release``,
  ``--check`` with ``--release`` and a missing backup directory are refused
  before any ``docker`` call;
* following main takes, for each image, the newest origin/main commit that
  touched that image's paths, and writes ``sha-<that commit>`` as that image's
  tag; a tag missing from the registry stops the run before the backup, the
  checkout, the env file, the pull and the restart change anything;
* the order is backup, env file written, pull of the TCKDB services only, up,
  health check; the health URL follows the stack's bind address and port;
* a failed health check restores the env file byte for byte and the previous
  commit, starts the stack again, says the database was not restored and
  names the backup, and runs nothing that restores a database;
* a dirty tracked tree or a HEAD that is not an ancestor of origin/main is
  refused untouched; ``--release`` needs no git; ``--check`` changes nothing.

``docker`` and ``curl`` are stubs on ``PATH`` and the backup script is a stub
in the checkout. ``git`` is real, against a bare repository in a temp dir.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "deploy/scripts/tckdb_selfhost_upgrade.sh"
WORKFLOWS = REPO_ROOT / ".github/workflows"
SCRIPT_REL = "deploy/scripts/tckdb_selfhost_upgrade.sh"
BACKUP_REL = "backend/scripts/ops/tckdb_backup.sh"

_DOCKER_STUB = r"""#!/bin/bash
echo "docker $*" >> "$LOG"
if [ "$1" = manifest ]; then
    grep -qxF "$3" "$ALLOW"
    exit $?
fi
if [ "$1" = compose ]; then
    for a in "$@"; do
        case "$a" in *" "*) echo "no such service: $a" >&2; exit 1 ;; esac
    done
    env_file=""
    prev=""
    for a in "$@"; do
        if [ "$prev" = --env-file ] && [ -z "$env_file" ]; then env_file="$a"; fi
        prev="$a"
    done
    for a in "$@"; do
        case "$a" in
            pull|up)
                grep '_IMAGE_TAG=' "$env_file" | sed 's/^/  env: /' >> "$LOG" || true
                [ "$a" = pull ] && [ -e "$PULL_FAIL" ] && exit 1
                exit 0 ;;
            ps)
                svc="${@: -1}"
                grep "^$svc " "$RUNNING" 2>/dev/null | cut -d' ' -f2
                exit 0 ;;
        esac
    done
fi
exit 0
"""

_CURL_STUB = r"""#!/bin/bash
echo "curl $*" >> "$LOG"
[ -e "$CURL_FAIL" ] && exit 22
exit 0
"""

_BACKUP_STUB = r"""#!/bin/bash
echo "backup dest=$TCKDB_BACKUP_DEST env=$TCKDB_ENV_FILE head=$(git rev-parse HEAD) pinned=$(grep -c '^TCKDB_[A-Z]*_IMAGE_TAG=' "$TCKDB_ENV_FILE" || true)" >> "$LOG"
mkdir -p "$TCKDB_BACKUP_DEST"
: > "$TCKDB_BACKUP_DEST/tckdb_20250101_000000.sql.gz"
"""

#: Commands that would restore a database; none may ever run.
RESTORE_TOOLS = ("psql", "pg_restore", "gunzip", "zcat", "dropdb", "createdb")


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(cwd),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        },
    )
    return result.stdout.strip()


def _write_stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o755)


@dataclass
class Stack:
    root: Path
    work: Path
    pusher: Path
    env_file: Path
    log: Path
    allow: Path
    running: Path
    pull_fail: Path
    curl_fail: Path
    backups: Path
    commits: dict[str, str] = field(default_factory=dict)

    def refs(self, *images: str) -> list[str]:
        return [f"laxzal/tckdb-{img}:sha-{self.commits[img]}" for img in images]

    def allow_refs(self, refs: list[str]) -> None:
        self.allow.write_text("".join(f"{ref}\n" for ref in refs))

    def allow_all(self) -> None:
        self.allow_refs(self.refs("api", "frontend", "mcp"))

    def run(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        full = {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "HOME": str(self.root),
            "LOG": str(self.log),
            "ALLOW": str(self.allow),
            "RUNNING": str(self.running),
            "PULL_FAIL": str(self.pull_fail),
            "CURL_FAIL": str(self.curl_fail),
            "TCKDB_BACKUP_DEST": str(self.backups),
            "TCKDB_HEALTH_RETRIES": "2",
            "TCKDB_HEALTH_INTERVAL": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        }
        for key, value in env.items():
            if value == "":
                full.pop(key, None)
            else:
                full[key] = value
        return subprocess.run(
            ["bash", str(self.work / SCRIPT_REL), *args],
            cwd=cwd or self.work,
            capture_output=True,
            text=True,
            timeout=60,
            env=full,
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def head(self) -> str:
        return _git(self.work, "rev-parse", "HEAD")


def _bin(root: Path) -> None:
    bin_dir = root / "bin"
    _write_stub(bin_dir / "docker", _DOCKER_STUB)
    _write_stub(bin_dir / "curl", _CURL_STUB)
    for tool in RESTORE_TOOLS:
        _write_stub(bin_dir / tool, f'#!/bin/bash\necho "{tool} $*" >> "$LOG"\n')


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    """A checkout one commit behind origin/main, which holds a newer commit per image."""
    root = tmp_path
    _bin(root)
    origin, work, pusher = root / "origin.git", root / "work", root / "pusher"
    _git(root, "init", "--bare", "-b", "main", str(origin))
    _git(root, "clone", "-q", str(origin), str(work))
    _git(work, "checkout", "-q", "-b", "main")
    _write_stub(work / BACKUP_REL, _BACKUP_STUB)
    (work / SCRIPT_REL).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SCRIPT, work / SCRIPT_REL)
    (work / "docker-compose.yml").write_text("services: {}\n")
    (work / "integrations/mcp").mkdir(parents=True)
    (work / "integrations/mcp/server.py").write_text("v0\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "base")
    _git(work, "push", "-q", "origin", "main")

    _git(root, "clone", "-q", str(origin), str(pusher))
    commits = {"mcp": _git(pusher, "rev-parse", "HEAD")}
    for image, folder in (("api", "backend"), ("frontend", "frontend"), ("api", "backend")):
        (pusher / folder).mkdir(exist_ok=True)
        (pusher / folder / "file.txt").write_text(f"{image} {len(commits)} {os.urandom(4).hex()}\n")
        _git(pusher, "add", "-A")
        _git(pusher, "commit", "-qm", f"touch {folder}")
        commits[image] = _git(pusher, "rev-parse", "HEAD")
    _git(pusher, "push", "-q", "origin", "main")
    assert len(set(commits.values())) == 3, commits

    env_file = work / ".env.selfhosted"
    env_file.write_text("DB_PASSWORD=x\nCOMPOSE_PROFILES=selfhost\nTCKDB_IMAGE_TAG=0.4.1\n")
    env_file.chmod(0o600)
    (work / ".env.db-admin").write_text("DB_ADMIN_PASSWORD=x\n")
    running = root / "running"
    running.write_text(
        "tckdb-api laxzal/tckdb-api:0.4.1\ninit laxzal/tckdb-api:0.4.1\n"
        "frontend laxzal/tckdb-frontend:0.4.1\ntckdb-mcp laxzal/tckdb-mcp:0.4.1\n"
    )
    result = Stack(
        root=root,
        work=work,
        pusher=pusher,
        env_file=env_file,
        log=root / "calls.log",
        allow=root / "allow",
        running=running,
        pull_fail=root / "pull_fail",
        curl_fail=root / "curl_fail",
        backups=root / "backups",
        commits=commits,
    )
    result.allow_all()
    return result


def _snapshot(stack: Stack) -> tuple[bytes, str]:
    return stack.env_file.read_bytes(), stack.head()


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def _script_paths() -> dict[str, list[str]]:
    out = subprocess.run(["bash", str(SCRIPT), "--paths"], capture_output=True, text=True, check=True).stdout
    paths: dict[str, list[str]] = {}
    for line in out.splitlines():
        image, path = line.split(" ", 1)
        paths.setdefault(image, []).append(path)
    return paths


def test_the_paths_that_build_each_image_equal_the_workflows() -> None:
    from_script = _script_paths()
    assert set(from_script) == {"api", "frontend", "mcp"}
    for image, paths in from_script.items():
        workflow = yaml.safe_load((WORKFLOWS / f"build-{image}-image.yml").read_text())
        triggers = workflow.get("on", workflow.get(True))  # PyYAML reads the key `on` as True
        expected = triggers["push"]["paths"]
        assert expected, f"build-{image}-image.yml has no push paths"
        assert paths == expected, image


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["--bogus"],
        ["--release"],
        ["--release", "foo"],
        ["--release", "1.2"],
        ["--check", "--release", "0.5.0"],
        ["--profile"],
        ["--profile", "--check"],
    ],
    ids=["unknown", "release-no-value", "release-malformed", "release-short", "check-and-release", "profile-no-value", "profile-flag"],
)
def test_bad_arguments_exit_2_and_call_nothing(stack: Stack, args: list[str]) -> None:
    before = _snapshot(stack)
    result = stack.run(*args)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "--help" in result.stderr
    assert stack.calls() == []
    assert _snapshot(stack) == before


def test_a_missing_backup_directory_is_refused_before_any_docker_call(stack: Stack) -> None:
    result = stack.run(TCKDB_BACKUP_DEST="")
    assert result.returncode != 0
    assert "TCKDB_BACKUP_DEST" in result.stderr
    assert stack.calls() == []


def test_a_missing_env_file_is_refused(stack: Stack) -> None:
    result = stack.run(TCKDB_ENV_FILE=str(stack.root / "nope"))
    assert result.returncode == 1
    assert "nope" in result.stderr
    assert stack.calls() == []


@pytest.mark.parametrize("given", ["0.5.0", "v0.5.0"])
def test_release_version_drops_a_leading_v(stack: Stack, given: str) -> None:
    stack.allow_refs([])
    result = stack.run("--release", given)
    assert result.returncode == 1
    manifests = [c for c in stack.calls() if c.startswith("docker manifest")]
    assert manifests == [
        "docker manifest inspect laxzal/tckdb-api:0.5.0",
        "docker manifest inspect laxzal/tckdb-frontend:0.5.0",
    ]


# ---------------------------------------------------------------------------
# A missing tag changes nothing
# ---------------------------------------------------------------------------


def test_a_missing_image_tag_changes_nothing(stack: Stack) -> None:
    stack.allow_refs(stack.refs("api"))
    before = _snapshot(stack)
    result = stack.run()
    assert result.returncode != 0
    assert f"laxzal/tckdb-frontend:sha-{stack.commits['frontend']}" in result.stderr
    assert "tckdb-api:" not in result.stderr
    assert _snapshot(stack) == before
    assert not stack.backups.exists()
    calls = stack.calls()
    assert calls and all(c.startswith("docker manifest inspect") for c in calls), calls


# ---------------------------------------------------------------------------
# Following main
# ---------------------------------------------------------------------------


def test_following_main_pins_each_image_to_the_commit_that_built_it(stack: Stack) -> None:
    mode = stat.S_IMODE(stack.env_file.stat().st_mode)
    previous_head = stack.head()
    result = stack.run()
    assert result.returncode == 0, result.stdout + result.stderr

    assert stack.commits["api"] != stack.commits["frontend"]
    env = stack.env_file.read_text().splitlines()
    assert f"TCKDB_API_IMAGE_TAG=sha-{stack.commits['api']}" in env
    assert f"TCKDB_FRONTEND_IMAGE_TAG=sha-{stack.commits['frontend']}" in env
    assert "TCKDB_IMAGE_TAG=0.4.1" in env
    assert not any(line.startswith("TCKDB_MCP_IMAGE_TAG") for line in env)
    assert stat.S_IMODE(stack.env_file.stat().st_mode) == mode
    assert stack.head() == _git(stack.work, "rev-parse", "origin/main")

    calls = stack.calls()
    steps = []
    for call in calls:
        if call.startswith("backup"):
            steps.append("backup")
        elif call.startswith("docker compose"):
            padded = f"{call} "
            steps.append("pull" if " pull " in padded else "up" if " up " in padded else "other")
        elif call.startswith("curl"):
            steps.append("health")
    assert [step for step in steps if step != "other"] == ["backup", "pull", "up", "health"], calls
    # The backup is taken before the checkout moves and before any tag is written.
    backup = next(c for c in calls if c.startswith("backup"))
    assert f"head={previous_head}" in backup and backup.endswith("pinned=0"), backup
    # The tags are in the env file by the time compose runs.
    pull_at = next(i for i, c in enumerate(calls) if " pull " in f"{c} ")
    assert f"  env: TCKDB_API_IMAGE_TAG=sha-{stack.commits['api']}" in calls[pull_at + 1 :][:3]


def test_pull_names_only_the_tckdb_services_and_both_env_files_and_profiles_are_passed(stack: Stack) -> None:
    result = stack.run("--profile", "selfhost", "--profile", "cloudflare", "--profile", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    pull = next(c for c in stack.calls() if " pull " in f"{c} ")
    up = next(c for c in stack.calls() if " up " in f"{c} ")
    for call in (pull, up):
        assert f"--env-file {stack.env_file}" in call
        assert f"--env-file {stack.work / '.env.db-admin'}" in call
        for profile in ("selfhost", "cloudflare", "worker"):
            assert f"--profile {profile}" in call
    assert pull.endswith(" pull init tckdb-api worker frontend")
    assert up.endswith(" up -d --wait")
    assert "cloudflared" not in pull


@pytest.mark.parametrize(
    ("args", "extra_env", "env_file_line", "profiles"),
    [
        (["--profile", "selfhost", "--profile", "mcp"], {"TCKDB_COMPOSE_PROFILES": "worker"}, "COMPOSE_PROFILES=cloudflare", ["selfhost", "mcp"]),
        ([], {"TCKDB_COMPOSE_PROFILES": "selfhost, worker"}, "COMPOSE_PROFILES=cloudflare", ["selfhost", "worker"]),
        ([], {}, "COMPOSE_PROFILES=selfhost,cloudflare", ["selfhost", "cloudflare"]),
        ([], {}, "# nothing set", ["selfhost"]),
    ],
    ids=["flag", "variable", "env-file", "default"],
)
def test_profiles_come_from_the_flag_then_the_variable_then_the_env_file_then_selfhost(
    stack: Stack, args: list[str], extra_env: dict[str, str], env_file_line: str, profiles: list[str]
) -> None:
    text = stack.env_file.read_text().replace("COMPOSE_PROFILES=selfhost", env_file_line)
    stack.env_file.write_text(text)
    result = stack.run(*args, **extra_env)
    assert result.returncode == 0, result.stdout + result.stderr
    up = next(c for c in stack.calls() if " up " in f"{c} ")
    given = up.split(" up -d --wait")[0].split("--profile ")[1:]
    assert [p.strip() for p in given] == profiles


def test_the_mcp_profile_adds_and_pins_the_mcp_image(stack: Stack) -> None:
    result = stack.run("--profile", "selfhost", "--profile", "mcp")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"TCKDB_MCP_IMAGE_TAG=sha-{stack.commits['mcp']}" in stack.env_file.read_text().splitlines()
    pull = next(c for c in stack.calls() if " pull " in f"{c} ")
    assert pull.endswith(" pull init tckdb-api frontend tckdb-mcp")


def test_existing_per_image_lines_are_replaced_not_repeated(stack: Stack) -> None:
    stack.env_file.write_text(stack.env_file.read_text() + "TCKDB_API_IMAGE_TAG=old\nTCKDB_FRONTEND_IMAGE_TAG=old\n")
    assert stack.run().returncode == 0
    env = stack.env_file.read_text().splitlines()
    assert [line for line in env if line.startswith("TCKDB_API_IMAGE_TAG=")] == [f"TCKDB_API_IMAGE_TAG=sha-{stack.commits['api']}"]
    assert [line for line in env if line.startswith("TCKDB_FRONTEND_IMAGE_TAG=")] == [f"TCKDB_FRONTEND_IMAGE_TAG=sha-{stack.commits['frontend']}"]


@pytest.mark.parametrize(
    ("env_lines", "expected"),
    [
        ("", "http://127.0.0.1:8011/api/v1/health"),
        ("TCKDB_WEB_BIND=192.168.1.20\nTCKDB_WEB_PORT=9000\n", "http://192.168.1.20:9000/api/v1/health"),
        ("TCKDB_WEB_BIND=0.0.0.0\n", "http://127.0.0.1:8011/api/v1/health"),
        ("TCKDB_WEB_BIND=::\n", "http://[::1]:8011/api/v1/health"),
    ],
    ids=["default", "lan", "any", "any-v6"],
)
def test_health_is_checked_where_the_web_ui_listens(stack: Stack, env_lines: str, expected: str) -> None:
    stack.env_file.write_text(stack.env_file.read_text() + env_lines)
    assert stack.run().returncode == 0
    curl = next(c for c in stack.calls() if c.startswith("curl"))
    assert curl.endswith(expected), curl


def test_a_failed_pull_restores_and_restarts_nothing(stack: Stack) -> None:
    stack.pull_fail.write_text("")
    before = _snapshot(stack)
    result = stack.run()
    assert result.returncode == 1
    assert _snapshot(stack) == before
    assert not any(" up " in f"{c} " for c in stack.calls())
    assert "nothing was restarted" in result.stderr


# ---------------------------------------------------------------------------
# A failed health check
# ---------------------------------------------------------------------------


def test_a_failed_health_check_restores_tags_and_commit_but_never_the_database(stack: Stack) -> None:
    stack.curl_fail.write_text("")
    before = _snapshot(stack)
    result = stack.run()
    assert result.returncode != 0
    assert _snapshot(stack) == before
    assert stat.S_IMODE(stack.env_file.stat().st_mode) == 0o600

    calls = stack.calls()
    ups = [c for c in calls if " up " in f"{c} "]
    assert len(ups) == 2 and all(c.endswith("up -d --wait") for c in ups), calls
    assert [c for c in calls if c.startswith("curl")], "the health check never ran"
    assert not [c for c in calls if c.split()[0] in RESTORE_TOOLS], calls

    backup = stack.backups / "tckdb_20250101_000000.sql.gz"
    assert backup.exists()
    assert "database was NOT restored" in result.stderr
    assert str(backup) in result.stderr
    assert "migration" in result.stderr


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def test_a_dirty_tracked_tree_is_refused_untouched(stack: Stack) -> None:
    (stack.work / "docker-compose.yml").write_text("services: {a: {}}\n")
    env = stack.env_file.read_bytes()
    result = stack.run()
    assert result.returncode == 1
    assert "uncommitted" in result.stderr
    assert stack.env_file.read_bytes() == env
    assert stack.head() != stack.commits["api"]
    assert not any(c.startswith(("backup", "docker")) for c in stack.calls())


def test_a_head_that_is_not_an_ancestor_of_origin_main_is_refused_untouched(stack: Stack) -> None:
    (stack.work / "local.txt").write_text("x\n")
    _git(stack.work, "add", "local.txt")
    _git(stack.work, "commit", "-qm", "local")
    before = _snapshot(stack)
    result = stack.run()
    assert result.returncode == 1
    assert "ancestor" in result.stderr
    assert _snapshot(stack) == before
    assert not any(c.startswith(("backup", "docker")) for c in stack.calls())


# ---------------------------------------------------------------------------
# --check
# ---------------------------------------------------------------------------


def test_check_shows_running_and_newest_tags_and_changes_nothing(stack: Stack) -> None:
    before = _snapshot(stack)
    result = stack.run("--check", TCKDB_BACKUP_DEST="")
    assert result.returncode == 0, result.stdout + result.stderr
    rows = {line.split()[0]: line.split() for line in result.stdout.splitlines()[1:]}
    assert set(rows) == {"tckdb-api", "tckdb-frontend"}
    assert rows["tckdb-api"][1:3] == ["0.4.1", f"sha-{stack.commits['api']}"]
    assert rows["tckdb-frontend"][1:3] == ["0.4.1", f"sha-{stack.commits['frontend']}"]
    assert rows["tckdb-api"][3] == "yes"
    assert _snapshot(stack) == before
    assert not stack.backups.exists()
    calls = stack.calls()
    assert not any(" pull " in f"{c} " or " up " in f"{c} " or c.startswith(("backup", "curl")) for c in calls), calls


def test_check_says_when_the_newest_image_is_not_built_yet(stack: Stack) -> None:
    stack.allow_refs(stack.refs("api"))
    result = stack.run("--check")
    assert result.returncode == 0, result.stdout + result.stderr
    frontend = next(line for line in result.stdout.splitlines() if line.startswith("tckdb-frontend"))
    assert "no" in frontend.split(f"sha-{stack.commits['frontend']}")[1]


# ---------------------------------------------------------------------------
# --release
# ---------------------------------------------------------------------------


def _without_git(stack: Stack) -> Path:
    plain = stack.root / "plain"
    for rel in (SCRIPT_REL, BACKUP_REL):
        (plain / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stack.work / rel, plain / rel)
    shutil.copy2(stack.env_file, plain / ".env.selfhosted")
    return plain


def test_release_mode_needs_no_git(stack: Stack) -> None:
    plain = _without_git(stack)
    stack.allow_refs(["laxzal/tckdb-api:0.5.0", "laxzal/tckdb-frontend:0.5.0"])
    env = {
        "PATH": f"{stack.root / 'bin'}:/usr/bin:/bin",
        "HOME": str(stack.root),
        "LOG": str(stack.log),
        "ALLOW": str(stack.allow),
        "RUNNING": str(stack.running),
        "PULL_FAIL": str(stack.pull_fail),
        "CURL_FAIL": str(stack.curl_fail),
        "TCKDB_BACKUP_DEST": str(stack.backups),
    }
    assert not (plain / ".git").exists()
    result = subprocess.run(
        ["bash", str(plain / SCRIPT_REL), "--release", "v0.5.0"],
        cwd=plain,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = (plain / ".env.selfhosted").read_text().splitlines()
    assert "TCKDB_API_IMAGE_TAG=0.5.0" in lines and "TCKDB_FRONTEND_IMAGE_TAG=0.5.0" in lines
    assert "TCKDB_IMAGE_TAG=0.4.1" in lines


def test_check_outside_a_git_checkout_reports_and_changes_nothing(stack: Stack) -> None:
    plain = _without_git(stack)
    before = (plain / ".env.selfhosted").read_text()
    env = {
        "PATH": f"{stack.root / 'bin'}:/usr/bin:/bin",
        "HOME": str(stack.root),
        "LOG": str(stack.log),
        "ALLOW": str(stack.allow),
        "RUNNING": str(stack.running),
        "PULL_FAIL": str(stack.pull_fail),
        "CURL_FAIL": str(stack.curl_fail),
    }
    result = subprocess.run(
        ["bash", str(plain / SCRIPT_REL), "--check"], cwd=plain, capture_output=True, text=True, timeout=60, env=env
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not a git checkout" in result.stdout
    assert (plain / ".env.selfhosted").read_text() == before


def test_release_mode_with_a_missing_mcp_image_changes_nothing(stack: Stack) -> None:
    stack.allow_refs(["laxzal/tckdb-api:0.5.0", "laxzal/tckdb-frontend:0.5.0"])
    before = _snapshot(stack)
    result = stack.run("--release", "0.5.0", "--profile", "selfhost", "--profile", "mcp")
    assert result.returncode == 1
    assert "laxzal/tckdb-mcp:0.5.0" in result.stderr
    assert _snapshot(stack) == before
    assert not stack.backups.exists()
    assert all(c.startswith("docker manifest inspect") for c in stack.calls())


def test_release_mode_warns_when_the_checkout_is_not_at_the_release_tag(stack: Stack) -> None:
    stack.allow_refs(["laxzal/tckdb-api:0.5.0", "laxzal/tckdb-frontend:0.5.0"])
    result = stack.run("--release", "0.5.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not at tag v0.5.0" in result.stderr
    assert stack.head() != stack.commits["api"], "--release must not move the checkout"
