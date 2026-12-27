"""The self-host bundle built by ``make_selfhost_bundle.sh`` works on its own and leaks nothing."""

from __future__ import annotations

import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILD = REPO_ROOT / "backend/scripts/ops/make_selfhost_bundle.sh"


@pytest.fixture(scope="module")
def members(tmp_path_factory) -> set[str]:
    """Paths in a freshly built bundle, relative to its top directory."""
    match = re.search(r'^version = "([^"]+)"$', (REPO_ROOT / "backend/pyproject.toml").read_text(), re.M)
    assert match, "backend/pyproject.toml has no version line"
    out = tmp_path_factory.mktemp("dist")
    result = subprocess.run(
        ["bash", str(BUILD), "--out", str(out), match[1]], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    with tarfile.open(out / f"tckdb-selfhost-{match[1]}.tar.gz") as tar:
        return {name.partition("/")[2] for name in tar.getnames()}


def _files_compose_needs() -> set[str]:
    """Repository files that ``docker-compose.yml`` bind-mounts, and the template of each env file."""
    needed = set()
    for service in yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())["services"].values():
        for entry in service.get("env_file", []):
            name = entry if isinstance(entry, str) else entry["path"]
            # The server's file is written from its own template; ``.env.example`` is for development.
            needed.add(".env.selfhosted.example" if name == ".env" else f"{name}.example")
        for volume in service.get("volumes", []):
            source = volume.split(":", 1)[0] if isinstance(volume, str) else volume.get("source", "")
            if not source.startswith("."):
                continue  # a named volume, or a path on the host outside the repository
            path = REPO_ROOT / source
            files = (p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
            needed |= {os.path.relpath(p, REPO_ROOT) for p in files}
    return needed


def test_bundle_holds_every_file_compose_needs(members: set[str]) -> None:
    needed = _files_compose_needs()
    assert needed, "nothing was derived from docker-compose.yml"
    assert sorted(needed - members) == []


def test_bundle_carries_no_secret_or_vcs_data(members: set[str]) -> None:
    for name in members:
        base = name.rsplit("/", 1)[-1]
        assert not (base.startswith(".env") and not base.endswith(".example")), name
        assert ".git" not in name.split("/"), name
