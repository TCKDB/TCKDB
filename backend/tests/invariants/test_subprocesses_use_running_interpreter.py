"""Subprocesses that tests and scripts start run the interpreter already running, not ``conda run -n tckdb_env``.

An argv that begins ``conda run -n tckdb_env`` needs conda on PATH and an environment with
that exact name, so the suite fails in any other environment. Use
``[sys.executable, "-m", "alembic", ...]`` or ``[sys.executable, <script>, ...]``.

A comparison against such a list (a test checking documentation text) is not a subprocess
call and is allowed.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
ROOTS = (BACKEND / "tests", BACKEND / "scripts")
LEADING = "conda run -n tckdb_env".split()
MINIMUM_FILES = 200


def _is_conda_argv(node: ast.AST) -> bool:
    if not isinstance(node, (ast.List, ast.Tuple)) or len(node.elts) < len(LEADING):
        return False
    head = node.elts[: len(LEADING)]
    return all(isinstance(e, ast.Constant) and e.value == want for e, want in zip(head, LEADING, strict=True))


def _offenders(source: str) -> list[int]:
    tree = ast.parse(source)
    compared = {
        id(operand)
        for node in ast.walk(tree)
        if isinstance(node, ast.Compare)
        for operand in [node.left, *node.comparators]
    }
    # `tokens[:5] == [...]` compares the list through a Compare operand.
    return sorted(node.lineno for node in ast.walk(tree) if _is_conda_argv(node) and id(node) not in compared)


def _scan() -> tuple[int, list[str]]:
    files = [p for root in ROOTS for p in root.rglob("*.py")]
    hits = []
    for path in files:
        for line in _offenders(path.read_text(encoding="utf-8")):
            hits.append(f"{path.relative_to(BACKEND.parent)}:{line}")
    return len(files), hits


def test_the_scan_sees_files_and_finds_a_planted_argv() -> None:
    count, _ = _scan()
    assert count >= MINIMUM_FILES, count
    planted = 'import subprocess\nsubprocess.run(["conda", "run", "-n", "tckdb_env", "alembic", "upgrade", "head"])\n'
    assert _offenders(planted) == [2]
    assert _offenders('assert tokens[:5] == ["conda", "run", "-n", "tckdb_env", "python"]\n') == []
    assert _offenders('subprocess.run(["conda", "run", "-n", env, "python"])\n') == []


def test_no_subprocess_names_a_conda_environment() -> None:
    _, hits = _scan()
    assert not hits, (
        "These start `conda run -n tckdb_env`, which fails outside an environment of that name. "
        'Use [sys.executable, "-m", "alembic", ...] or [sys.executable, <script>, ...]:\n  ' + "\n  ".join(hits)
    )
