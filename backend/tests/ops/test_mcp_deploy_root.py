"""``deploy/scripts/tckdb_mcp_deploy.sh`` finds ``.env.mcp`` at the repository root.

The script lives two directories below the root. ``--check`` prints the env
file it would hand to the container (never its contents) and runs no
``docker run``; ``docker`` is a stub on ``PATH``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "deploy/scripts/tckdb_mcp_deploy.sh"

SENTINEL = "sentinel-91c2"


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    target = root / "deploy/scripts/tckdb_mcp_deploy.sh"
    target.parent.mkdir(parents=True)
    shutil.copy2(SCRIPT, target)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("docker", "jq"):
        stub = bin_dir / tool
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
    return root


def _check(root: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(root / "deploy/scripts/tckdb_mcp_deploy.sh"), "--check"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "HOME": str(tmp_path)},
        timeout=30,
    )


def test_check_finds_the_env_file_at_the_repository_root(checkout: Path, tmp_path: Path) -> None:
    (checkout / ".env.mcp").write_text(f"TCKDB_PUBLIC_BASE_URL=https://example.org\nOTHER={SENTINEL}\n")
    result = _check(checkout, tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"env file:  {checkout.resolve() / '.env.mcp'}" in result.stdout
    assert SENTINEL not in result.stdout + result.stderr


def test_check_reports_no_env_file_when_the_root_has_none(checkout: Path, tmp_path: Path) -> None:
    result = _check(checkout, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "env file:  (none)" in result.stdout


def test_an_env_file_that_sets_the_api_key_is_refused(checkout: Path, tmp_path: Path) -> None:
    (checkout / ".env.mcp").write_text(f"TCKDB_API_KEY={SENTINEL}\n")
    result = _check(checkout, tmp_path)
    assert result.returncode == 1
    assert "TCKDB_API_KEY" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr
