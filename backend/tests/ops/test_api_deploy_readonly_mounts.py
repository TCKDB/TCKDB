"""``tckdb_deploy.sh`` bind-mounts the read-only files it is told to, and nothing else.

An operator-supplied file the app reads from a configured path (a reference
table, for example) has to be inside the API container. ``TCKDB_READONLY_MOUNTS``
is how. What is pinned here:

* unset, the container gets no ``--mount`` at all;
* set, each ``HOST:CONTAINER`` pair becomes a ``readonly`` bind mount on the
  container that serves, on both swap paths (plain ``run`` and the
  ``create``/connect/start path taken with extra networks), and never on the
  one-off migration container;
* a value that cannot work -- no colon, a relative path, a host path that is
  not there, a container path named twice -- stops the deploy before the
  backup, the pull, the migration or the running API is touched.

The fakes are the ones the extra-networks tests use.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.ops import test_api_deploy_extra_networks as _networks
from tests.ops.test_api_deploy_extra_networks import _UNTOUCHED, _starting

#: The fixture with the fake ``docker`` and ``curl``, shared with the extra-networks tests.
deploy = _networks.deploy

TARGET = "/reference/table.csv"


@pytest.fixture
def table(tmp_path: Path) -> Path:
    path = tmp_path / "table.csv"
    path.write_text("a,b\n")
    return path


def _serving(calls: list[str]) -> list[str]:
    """The ``run -d`` or ``create`` call that makes the container that serves."""
    return _starting(calls, "run -d --name tckdb-api", "create --name tckdb-api-next")


def test_unset_mounts_nothing(deploy) -> None:
    result, calls = deploy()
    assert result.returncode == 0, result.stderr
    assert not any("--mount" in call for call in calls), calls


def test_each_pair_is_a_readonly_bind_on_the_serving_container(deploy, table, tmp_path) -> None:
    other = tmp_path / "other.json"
    other.write_text("{}")
    result, calls = deploy(TCKDB_READONLY_MOUNTS=f"{table}:{TARGET}, {other}:/reference/other.json")
    assert result.returncode == 0, result.stderr
    (serving,) = _serving(calls)
    assert f"--mount type=bind,source={table},target={TARGET},readonly" in serving, serving
    assert f"--mount type=bind,source={other},target=/reference/other.json,readonly" in serving, serving
    migration = [call for call in calls if "alembic upgrade head" in call]
    assert migration and not any("--mount" in call for call in migration), migration


def test_mounts_survive_the_extra_network_swap(deploy, table) -> None:
    result, calls = deploy(TCKDB_READONLY_MOUNTS=f"{table}:{TARGET}", TCKDB_EXTRA_NETWORKS="tckdbv2_storage")
    assert result.returncode == 0, result.stderr
    (serving,) = _serving(calls)
    assert serving.startswith("create --name tckdb-api-next"), serving
    assert f"source={table},target={TARGET},readonly" in serving, serving


@pytest.mark.parametrize(
    ("value", "complaint"),
    [
        ("{table}", "is not ABSOLUTE_HOST_PATH:ABSOLUTE_CONTAINER_PATH"),
        ("relative.csv:/reference/table.csv", "is not ABSOLUTE_HOST_PATH:ABSOLUTE_CONTAINER_PATH"),
        ("{table}:reference/table.csv", "is not ABSOLUTE_HOST_PATH:ABSOLUTE_CONTAINER_PATH"),
        ("{table}:/a:/b", "is not ABSOLUTE_HOST_PATH:ABSOLUTE_CONTAINER_PATH"),
        ("/nonexistent/table.csv:/reference/table.csv", "does not exist or is not readable"),
        ("{table}:/reference/table.csv {table}:/reference/table.csv", "more than once"),
    ],
    ids=["no-colon", "relative-host", "relative-target", "two-colons", "missing-host", "duplicate-target"],
)
def test_a_value_that_cannot_work_is_refused_before_anything_changes(deploy, table, value, complaint) -> None:
    result, calls = deploy(TCKDB_READONLY_MOUNTS=value.format(table=table))
    assert result.returncode != 0
    assert complaint in result.stderr, result.stderr
    assert "nothing has been changed" in result.stderr, result.stderr
    assert not _starting(calls, *_UNTOUCHED), calls
