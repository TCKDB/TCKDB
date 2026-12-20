"""``tckdb-mcp`` with no flags is the stdio server; ``--http`` selects the HTTP one."""

from __future__ import annotations

import sys
import tomllib
import types
from pathlib import Path

import pytest

from tckdb_mcp import server

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def test_no_flags_runs_stdio_and_never_imports_the_http_server(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    async def fake_stdio() -> None:
        ran.append("stdio")

    monkeypatch.setattr(server, "_run_stdio", fake_stdio)
    monkeypatch.delitem(sys.modules, "tckdb_mcp.http_server", raising=False)
    server.main([])
    assert ran == ["stdio"]
    assert "tckdb_mcp.http_server" not in sys.modules


def test_http_flag_runs_http_with_host_port_path(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    fake = types.ModuleType("tckdb_mcp.http_server")
    fake.run_http = lambda **kwargs: calls.append(kwargs)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tckdb_mcp.http_server", fake)

    server.main(["--http", "--host", "0.0.0.0", "--port", "9000", "--path", "/m"])
    server.main(["--http"])
    assert calls == [
        {"host": "0.0.0.0", "port": 9000, "path": "/m"},
        {"host": "127.0.0.1", "port": 8020, "path": "/mcp"},
    ]


def test_host_port_path_need_http(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit):
        server.main(["--port", "9000"])


def test_the_sdk_requirement_has_an_upper_bound_below_2() -> None:
    requirements = tomllib.loads(PYPROJECT.read_text())["project"]["dependencies"]
    (mcp,) = [r for r in requirements if r.replace(" ", "").startswith("mcp")]
    assert "<2" in mcp.replace(" ", ""), mcp
