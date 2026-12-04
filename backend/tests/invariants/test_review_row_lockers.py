"""Only ``review_row_locks`` locks ``record_review`` rows.

Two transactions that lock overlapping review rows in different orders deadlock, so the order lives in one module
(``app/services/review_row_locks.py``) and every locker goes through it. A module under ``app/`` or ``scripts/`` that
locks a review row with its own statement fails here.

What the scan sees: ``.with_for_update()`` on a chain that names ``RecordReview``, or on a name in a function that
names ``RecordReview``; ``get(RecordReview, ..., with_for_update=True)``; and a string literal that names the
``record_review`` table beside ``FOR UPDATE``, ``FOR NO KEY UPDATE``, ``FOR SHARE`` or ``FOR KEY SHARE``. It does not
see a statement assembled at run time, or the locks a trigger takes inside the database.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

LOCK_MODULE = "app/services/review_row_locks.py"

_ROW_LOCK = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b", re.IGNORECASE)
_REVIEW_TABLE = re.compile(r"\brecord_review\b(?!_)", re.IGNORECASE)


def _modules() -> list[Path]:
    return sorted(path for root in ("app", "scripts") for path in (BACKEND / root).rglob("*.py"))


def _names_review(node: ast.AST) -> bool:
    return any(
        (isinstance(inner, ast.Name) and inner.id == "RecordReview")
        or (isinstance(inner, ast.Attribute) and inner.attr == "RecordReview")
        for inner in ast.walk(node)
    )


def _text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value for part in node.values if isinstance(part, ast.Constant))
    return None


def _scan(path: Path) -> tuple[list[int], int]:
    """``(lines that lock a review row, lines that lock any row)``."""
    tree = ast.parse(path.read_text())
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    review_lockers: list[int] = []
    locks = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "with_for_update":
                locks += 1
                receiver = func.value
                scope: ast.AST = node
                while scope in parents and not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope = parents[scope]
                if _names_review(receiver) or (isinstance(receiver, ast.Name) and _names_review(scope)):
                    review_lockers.append(node.lineno)
            elif (
                isinstance(func, ast.Attribute)
                and func.attr == "get"
                and node.args
                and _names_review(node.args[0])
                and any(keyword.arg == "with_for_update" for keyword in node.keywords)
            ):
                locks += 1
                review_lockers.append(node.lineno)
        sql = None if id(node) in docstrings else _text(node)
        if sql is not None and _ROW_LOCK.search(sql):
            locks += 1
            if _REVIEW_TABLE.search(sql):
                review_lockers.append(node.lineno)
    return review_lockers, locks


def test_no_module_but_the_lock_module_locks_a_review_row() -> None:
    offenders: dict[str, list[int]] = {}
    scanned_locks = 0
    for path in _modules():
        key = path.relative_to(BACKEND).as_posix()
        review_lockers, locks = _scan(path)
        scanned_locks += locks
        if review_lockers and key != LOCK_MODULE:
            offenders[key] = review_lockers

    assert scanned_locks > 5, "the scan found almost no row lock; it is not reading the sources"
    assert not offenders, (
        "these modules lock record_review rows themselves; take the locks from app.services.review_row_locks: "
        f"{offenders}"
    )


def test_the_scan_sees_the_lock_modules_own_lock() -> None:
    review_lockers, _ = _scan(BACKEND / LOCK_MODULE)

    assert review_lockers


def test_the_scan_names_a_locker_written_in_each_form(tmp_path: Path) -> None:
    forms = {
        "chain": "from x import RecordReview, select\nselect(RecordReview).where(1).with_for_update()\n",
        "name": (
            "from x import RecordReview, select\n"
            "def f(session):\n    query = select(RecordReview)\n    return session.scalars(query.with_for_update())\n"
        ),
        "get": "def f(session, RecordReview):\n    return session.get(RecordReview, 1, with_for_update=True)\n",
        "sql": 'text("SELECT id FROM record_review WHERE id = :i\\nFOR NO KEY UPDATE")\n',
        "fstring": 'text(f"SELECT id FROM {t} r, record_review q FOR UPDATE OF q")\n',
    }
    for name, source in forms.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source)
        assert _scan(path)[0], name
    other = tmp_path / "other.py"
    other.write_text('select(User).with_for_update()\ntext("SELECT 1 FROM record_review_event FOR UPDATE")\n')
    assert _scan(other)[0] == []
