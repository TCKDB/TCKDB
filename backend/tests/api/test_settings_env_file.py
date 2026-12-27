"""``Settings`` reads the repository root's ``.env`` when it exists, and the environment wins over it."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import app
from app.api.config import Settings

BACKEND_DIR = Path(app.__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


@pytest.fixture
def env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``Settings`` at a file under ``tmp_path`` and clear the keys the tests set."""
    path = tmp_path / ".env"
    monkeypatch.setitem(Settings.model_config, "env_file", path)
    for key in ("DB_NAME", "DB_PORT", "DEPLOYMENT_MODE"):
        monkeypatch.delenv(key, raising=False)
    return path


_LOAD_CONFIG = """
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("config_copy", sys.argv[1])
config = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = config
spec.loader.exec_module(config)
print(config.ENV_FILE, config.Settings().db_name)
"""


def _settings_of_a_copy(tmp_path: Path, env: dict[str, str]) -> list[str]:
    """``ENV_FILE`` and ``db_name`` of a copy of ``config.py`` in a tree of its own, run from elsewhere."""
    config = tmp_path / "repo/backend/app/api/config.py"
    config.parent.mkdir(parents=True)
    config.write_text((BACKEND_DIR / "app/api/config.py").read_text())
    (tmp_path / "repo/.env").write_text("DB_NAME=from_the_root_file\n")
    result = subprocess.run(
        [sys.executable, "-c", _LOAD_CONFIG, str(config)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.split()


def test_the_file_is_the_root_dot_env_whatever_the_working_directory(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"DB_NAME", "PYTHON_DOTENV_DISABLED"}}
    assert _settings_of_a_copy(tmp_path, env) == [str(tmp_path / "repo/.env"), "from_the_root_file"]


def test_the_suite_and_its_subprocesses_do_not_read_a_developers_dot_env(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "DB_NAME"}
    assert _settings_of_a_copy(tmp_path, env)[1] == "tckdb_dev"


def test_values_in_the_file_are_read(env_file: Path) -> None:
    env_file.write_text("DB_NAME=from_file\nDB_PORT=6543\nDEPLOYMENT_MODE=shared_private\n")
    s = Settings()
    assert (s.db_name, s.db_port, s.deployment_mode) == ("from_file", 6543, "shared_private")


def test_an_environment_variable_wins_over_the_file(env_file: Path, monkeypatch) -> None:
    env_file.write_text("DB_NAME=from_file\nDB_PORT=6543\n")
    monkeypatch.setenv("DB_NAME", "from_env")
    s = Settings()
    assert s.db_name == "from_env"
    assert s.db_port == 6543


def test_a_missing_file_leaves_the_defaults(env_file: Path) -> None:
    assert not env_file.exists()
    s = Settings()
    assert (s.db_name, s.db_port, s.deployment_mode) == ("tckdb_dev", 5432, "local")


def test_keys_meant_for_other_tools_are_ignored(env_file: Path) -> None:
    env_file.write_text("TCKDB_API_HOST=127.0.0.1\nTCKDB_INLINE_WORKER=true\nDB_NAME=from_file\n")
    assert Settings().db_name == "from_file"


def test_the_api_image_never_contains_a_dot_env() -> None:
    """The image reads ``/app/.env`` if one is there, so the build context must exclude it."""
    lines = [line.strip() for line in (REPO_ROOT / ".dockerignore").read_text().splitlines()]
    assert "**/.env" in lines
    assert "**/.env.*" in lines
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text()
    assert ".env" not in "\n".join(line for line in dockerfile.splitlines() if line.startswith(("COPY", "ADD")))


_IMPORT_MAIN = """
import os
import sys
from pathlib import Path

import app.api.config as config  # ``Settings`` is built here, with the developer's .env switched off

del os.environ["PYTHON_DOTENV_DISABLED"]
config.ENV_FILE = Path(sys.argv[1])
import main  # noqa: E402,F401
from app.services import artifact_storage  # noqa: E402

print(artifact_storage.S3_BUCKET, artifact_storage.S3_REGION)
"""


def test_the_api_entry_point_exports_the_file_to_modules_that_read_the_environment(tmp_path: Path) -> None:
    """``uvicorn main:app`` sees ``S3_*`` from the file, and the environment still wins."""
    env_file = tmp_path / ".env"
    env_file.write_text("S3_BUCKET=bucket-from-file\nS3_REGION=region-from-file\n")
    env = {k: v for k, v in os.environ.items() if k not in {"S3_BUCKET", "S3_REGION", "TCKDB_INLINE_WORKER"}}
    env |= {"S3_REGION": "region-from-env", "TCKDB_STARTUP_PROBES": "false", "PYTHON_DOTENV_DISABLED": "1"}
    result = subprocess.run(
        [sys.executable, "-c", _IMPORT_MAIN, str(env_file)],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[-2:] == ["bucket-from-file", "region-from-env"]
