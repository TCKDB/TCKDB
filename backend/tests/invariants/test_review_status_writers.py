"""Every place that can write a review status is listed here, and only one of them can write ``approved``.

``app.services.record_review.set_record_review_status`` is the one function that assigns a status chosen by a caller.
A module under ``app/`` or ``scripts/`` that starts to call it, to write ``record_review`` with its own statement, or
to assign ``status`` on a review row fails here until it is listed with what it writes.

What the source scan sees: calls by name of the status functions, ``insert``/``update``/``pg_insert`` on
``RecordReview``, a ``RecordReview(...)`` construction, ``INSERT INTO record_review`` and ``UPDATE record_review`` in a
string literal, and an assignment to ``<name>.status`` in the review service. It does not see a
statement assembled at run time, ``setattr`` with a computed name, or a write made by a trigger or a migration.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

_STATUS_FUNCTIONS = {"set_record_review_status", "bulk_set_record_review_status"}

#: Module -> the status functions it calls.
CALLERS: dict[str, set[str]] = {
    "app/api/routes/record_reviews.py": {"set_record_review_status"},
    "app/services/record_review.py": {"set_record_review_status"},
    "app/services/scientific_record_supersession.py": {"set_record_review_status"},
    "app/services/submission.py": {"bulk_set_record_review_status"},
    # The benchmark corpus approves the product records its drawn approvals name, where they are backed.
    "scripts/bench/build_corpus.py": {"set_record_review_status"},
}

#: Module -> the statuses its own statements on ``record_review`` can write. ``<caller's>`` is a status passed in.
STATEMENT_WRITERS: dict[str, set[str]] = {
    # The insert of a new row (never a decided status) and the one assignment of a caller's status.
    "app/services/record_review.py": {"<caller's>"},
    "app/services/conformer_basin_moves.py": {"not_reviewed"},
    # Run by the revision that adds the approval checks: stamps a basis, and returns an approved record to
    # ``not_reviewed`` when its basis does not allow approval.
    "app/services/evidence_basis_backfill.py": {"<caller's>", "not_reviewed"},
    "app/services/identity_merge.py": {"not_reviewed"},
}

_SQL_WRITE = re.compile(r"\b(?:INSERT\s+INTO|UPDATE)\s+record_review\b(?!_)", re.IGNORECASE)
_STATUS_LITERAL = re.compile(r"CAST\('(\w+)' AS record_review_status\)")


def _modules() -> list[Path]:
    return sorted(path for root in ("app", "scripts") for path in (BACKEND / root).rglob("*.py"))


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _scan(path: Path) -> tuple[set[str], set[str]]:
    """``(status functions called, statuses written by the module's own statements)``."""
    source = path.read_text()
    tree = ast.parse(source)
    called: set[str] = set()
    written: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _name(node.func)
            if name in _STATUS_FUNCTIONS:
                called.add(name)
            if name == "RecordReview":
                written.add("<caller's>")
            if name in {"insert", "update", "pg_insert"} and node.args and _name(node.args[0]) == "RecordReview":
                written.add("<caller's>")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_WRITE.search(node.value):
            written.update(_STATUS_LITERAL.findall(node.value) or {"<caller's>"})
    return called, written


def _found() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    callers: dict[str, set[str]] = {}
    writers: dict[str, set[str]] = {}
    for path in _modules():
        called, written = _scan(path)
        key = path.relative_to(BACKEND).as_posix()
        if key == "app/db/models/record_review.py":
            continue
        if called:
            callers[key] = called
        if written:
            writers[key] = written
    return callers, writers


def test_the_modules_that_call_a_status_function_are_the_listed_ones() -> None:
    callers, _ = _found()
    assert callers == CALLERS


def test_the_modules_that_write_review_rows_themselves_are_the_listed_ones() -> None:
    _, writers = _found()
    assert writers == STATEMENT_WRITERS


def test_no_statement_outside_the_status_function_names_a_decided_status() -> None:
    _, writers = _found()
    decided = {"approved", "rejected", "deprecated"}
    assert {module: sorted(statuses & decided) for module, statuses in writers.items() if statuses & decided} == {}


def test_the_status_is_assigned_in_one_function_only() -> None:
    tree = ast.parse((BACKEND / "app/services/record_review.py").read_text())
    assigning = [
        function.name
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Attribute) and target.attr == "status" for target in node.targets)
    ]
    assert assigning == ["set_record_review_status"]


def _status_function() -> ast.FunctionDef:
    tree = ast.parse((BACKEND / "app/services/record_review.py").read_text())
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "set_record_review_status"
    )


def test_the_function_that_assigns_the_status_refuses_an_unapprovable_basis_first() -> None:
    """The refusal is a statement of the ``if status is RecordReviewStatus.approved:`` block, ahead of the assignment."""
    function = _status_function()
    assignment = next(
        node.lineno
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Attribute) and target.attr == "status" for target in node.targets)
    )
    guards = [
        statement
        for statement in function.body
        if isinstance(statement, ast.If) and ast.unparse(statement.test) == "status is RecordReviewStatus.approved"
    ]
    refusals = [
        statement.value
        for guard in guards
        for statement in guard.body
        if isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and _name(statement.value.func) == "_refuse_unapprovable_basis"
    ]
    assert len(refusals) == 1
    assert refusals[0].lineno < assignment
    # No early return between the refusal and the assignment.
    assert [
        node.lineno
        for node in ast.walk(function)
        if isinstance(node, ast.Return) and refusals[0].lineno < node.lineno < assignment
    ] == []


def test_only_the_bulk_function_tells_the_status_function_the_basis_was_rechecked() -> None:
    """``basis_rechecked=True`` skips the derivation at approval, so its one caller derives the list itself."""
    passing: dict[str, list[str]] = {}
    for path in _modules():
        tree = ast.parse(path.read_text())
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and any(keyword.arg == "basis_rechecked" for keyword in node.keywords):
                    passing.setdefault(path.relative_to(BACKEND).as_posix(), []).append(function.name)
    assert passing == {"app/services/record_review.py": ["bulk_set_record_review_status"]}
    bulk = next(
        node
        for node in ast.walk(ast.parse((BACKEND / "app/services/record_review.py").read_text()))
        if isinstance(node, ast.FunctionDef) and node.name == "bulk_set_record_review_status"
    )
    assert "recheck_records" in {_name(node.func) for node in ast.walk(bulk) if isinstance(node, ast.Call)}


def test_the_scan_sees_each_kind_of_write(tmp_path) -> None:
    cases = {
        "call.py": ("bulk_set_record_review_status(1)\n", ({"bulk_set_record_review_status"}, set())),
        "sql.py": (
            "q = \"UPDATE record_review SET status = CAST('approved' AS record_review_status)\"\n",
            (set(), {"approved"}),
        ),
        "insert.py": ("q = 'INSERT INTO record_review (record_type) VALUES (1)'\n", (set(), {"<caller's>"})),
        "event.py": ("q = 'INSERT INTO record_review_event (record_review_id) VALUES (1)'\n", (set(), set())),
        "orm.py": ("from m import RecordReview\nupdate(RecordReview).values(status=s)\n", (set(), {"<caller's>"})),
        "new.py": ("from m import RecordReview\nRecordReview(status=s)\n", (set(), {"<caller's>"})),
        "read.py": ("from m import RecordReview\nselect(RecordReview)\n", (set(), set())),
    }
    for name, (source, expected) in cases.items():
        path = tmp_path / name
        path.write_text(source)
        assert _scan(path) == expected, name
