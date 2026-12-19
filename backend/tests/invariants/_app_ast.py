"""One parse of the application tree, shared by the invariants that walk it.

Each invariant that scans ``app/`` for the call sites of one class used to
parse every module again on every call; the parse is the whole cost of the
test, so it is done once per process here and each invariant keeps its own
filter.
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=None)
def app_trees(app: Path) -> tuple[tuple[Path, ast.Module], ...]:
    """``(path, parsed module)`` of every ``*.py`` under *app*, in sorted path order."""
    return tuple((path, ast.parse(path.read_text())) for path in sorted(app.rglob("*.py")))
