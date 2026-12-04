"""Only ``review_row_locks`` locks ``record_review`` rows, and every change of a review status goes through it first.

Two transactions that lock overlapping review rows in different orders deadlock, so the order lives in one module
(``app/services/review_row_locks.py``) and every locker goes through it. A module under ``app/`` or ``scripts/`` that
locks a review row with its own statement fails here.

What the scan sees: ``.with_for_update()`` on a chain that names ``RecordReview``, or on a name in a function that
names ``RecordReview``; ``get(RecordReview, ..., with_for_update=True)``; and a string literal that names the
``record_review`` table beside ``FOR UPDATE``, ``FOR NO KEY UPDATE``, ``FOR SHARE`` or ``FOR KEY SHARE``. It does not
see a statement assembled at run time, or the locks a trigger takes inside the database.

The trigger on ``record_review`` takes the record's root when a review row is updated, so a status written before the
roots are locked is a lock taken out of order. ``test_every_write_of_a_review_status_locks_first`` therefore fails on a
function that writes ``RecordReview.status`` (an attribute assignment on a row that came from a review lookup,
``update(RecordReview)``, or a literal ``UPDATE record_review ... SET status``) without calling one of
:data:`LOCKING_CALLS` on an earlier line, unless it is in :data:`UNLOCKED_WRITES` with its reason. The check is
syntactic: it sees that a lock call precedes the write, not that the call covers this row.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

LOCK_MODULE = "app/services/review_row_locks.py"

_ROW_LOCK = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b", re.IGNORECASE)
_REVIEW_TABLE = re.compile(r"\brecord_review\b(?!_)", re.IGNORECASE)


#: ``(module, function)`` -> why a function says its review rows are locked without taking the locks itself.
HOLDS_WITHOUT_LOCKING = {
    ("app/services/record_review.py", "_deprecate_replaced"): (
        "runs only after the approval it follows locked the chains it is given, whose roots and review rows cover "
        "every record it deprecates"
    ),
}

LOCKING_CALLS = frozenset({"lock_reviews", "lock_review_rows", "lock_review_chains", "lock_record_roots"})

#: ``(module, function or "<module>")`` -> why a status is written there without the lock helper.
UNLOCKED_WRITES = {
    ("app/services/record_review.py", "set_record_review_status"): (
        "locks in a branch, because a caller that holds the roots and review rows of its whole batch says so with "
        "reviews_locked or chains; every caller that says so is checked by test_a_caller_that_holds_the_locks_took_them"
    ),
    ("app/services/evidence_basis_backfill.py", "<module>"): (
        "the withdrawal statement of the migration backfill, which runs under a table lock on record_review "
        "taken before the plan is made"
    ),
}

_STATUS_UPDATE = re.compile(
    r"\bUPDATE\s+record_review\b(?!_)[^;]*?\bSET\b[^;]*?\bstatus\s*=", re.IGNORECASE | re.DOTALL
)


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


def _review_name(name: str) -> bool:
    lowered = name.lower()
    return "record_review" in lowered or lowered.startswith("lock_review") or lowered.endswith("_review")


def _mentions_review(node: ast.AST) -> bool:
    """Whether the expression names ``RecordReview`` or a function that looks a record's review row up or locks it."""
    return any(
        (isinstance(inner, ast.Name) and (inner.id == "RecordReview" or _review_name(inner.id)))
        or (isinstance(inner, ast.Attribute) and (inner.attr == "RecordReview" or _review_name(inner.attr)))
        for inner in ast.walk(node)
    )


def _status_writes(path: Path) -> list[tuple[str, int, bool]]:
    """``(function or "<module>", line, a locking call comes first)`` for each write of a review status."""
    tree = ast.parse(path.read_text())
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    scopes: list[tuple[str, ast.AST]] = [("<module>", tree)]
    scopes += [
        (node.name, node) for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    inner_functions = {
        id(child)
        for _, scope in scopes
        for child in ast.walk(scope)
        if child is not scope and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    def own_nodes(scope: ast.AST):
        """The nodes of ``scope`` that are not inside a function nested in it."""
        stack = list(ast.iter_child_nodes(scope))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            yield node
            stack.extend(ast.iter_child_nodes(node))

    out: list[tuple[str, int, bool]] = []
    for name, scope in scopes:
        nodes = list(own_nodes(scope))
        review_rows = {
            target.id
            for node in nodes
            if isinstance(node, ast.Assign) and _mentions_review(node.value)
            for target in ast.walk(ast.Tuple(elts=node.targets, ctx=ast.Store()))
            if isinstance(target, ast.Name)
        }
        lock_lines = [
            statement.lineno
            for statement in getattr(scope, "body", [])
            if isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign))
            and any(
                isinstance(node, ast.Call)
                and (
                    (isinstance(node.func, ast.Name) and node.func.id in LOCKING_CALLS)
                    or (isinstance(node.func, ast.Attribute) and node.func.attr in LOCKING_CALLS)
                )
                for node in ast.walk(statement)
            )
        ]
        for node in nodes:
            written = False
            if isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                written = any(
                    isinstance(target, ast.Attribute)
                    and target.attr == "status"
                    and isinstance(target.value, ast.Name)
                    and target.value.id in review_rows
                    for target in targets
                )
            elif isinstance(node, ast.Call):
                func = node.func
                called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                written = called == "update" and bool(node.args) and _names_review(node.args[0])
            if not written and id(node) not in docstrings:
                sql = _text(node)
                written = sql is not None and bool(_STATUS_UPDATE.search(sql))
            if written:
                out.append((name, node.lineno, any(line < node.lineno for line in lock_lines)))
    assert inner_functions is not None
    return out


def test_every_write_of_a_review_status_locks_first() -> None:
    offenders: list[str] = []
    writes = 0
    for path in _modules():
        key = path.relative_to(BACKEND).as_posix()
        for scope, line, locked in _status_writes(path):
            writes += 1
            if not locked and (key, scope) not in UNLOCKED_WRITES:
                offenders.append(f"{key}:{line} in {scope}")

    assert writes >= 4, "the scan found almost no write of a review status; it is not reading the sources"
    assert not offenders, (
        "these write a record_review status without first calling one of "
        f"{sorted(LOCKING_CALLS)} (the roots must be locked before the review row): {offenders}"
    )


def _holders(path: Path) -> list[tuple[str, int, bool]]:
    """``(function, line, a locking call comes first)`` for each call that passes ``reviews_locked=True``."""
    tree = ast.parse(path.read_text())
    out: list[tuple[str, int, bool]] = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        lock_lines = [
            node.lineno
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and (
                (isinstance(node.func, ast.Name) and node.func.id in LOCKING_CALLS)
                or (isinstance(node.func, ast.Attribute) and node.func.attr in LOCKING_CALLS)
            )
        ]
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and any(
                keyword.arg == "reviews_locked"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in node.keywords
            ):
                out.append((function.name, node.lineno, any(line < node.lineno for line in lock_lines)))
    return out


def test_a_caller_that_holds_the_locks_took_them() -> None:
    offenders: list[str] = []
    claims = 0
    for path in _modules():
        key = path.relative_to(BACKEND).as_posix()
        for function, line, locked in _holders(path):
            claims += 1
            if not locked and (key, function) not in HOLDS_WITHOUT_LOCKING:
                offenders.append(f"{key}:{line} in {function}")

    assert claims >= 2, "the scan found no caller that passes reviews_locked; it is not reading the sources"
    assert not offenders, (
        f"these pass reviews_locked=True without calling one of {sorted(LOCKING_CALLS)} earlier: {offenders}"
    )


def test_every_unlocked_write_in_the_allow_list_is_still_there() -> None:
    present = {
        (path.relative_to(BACKEND).as_posix(), scope)
        for path in _modules()
        for scope, _, locked in _status_writes(path)
        if not locked
    }

    assert set(UNLOCKED_WRITES) <= present, (
        f"an allow-list entry names a write that no longer exists: {sorted(set(UNLOCKED_WRITES) - present)}"
    )


def test_the_scan_names_each_form_of_status_write(tmp_path: Path) -> None:
    forms = {
        "attribute": "def f(session):\n    row = get_record_review(session)\n    row.status = 1\n",
        "update": "def f(session):\n    session.execute(update(RecordReview).values(status=1))\n",
        "sql": 'def f(session):\n    session.execute(text("UPDATE record_review SET status = 1 WHERE id = :i"))\n',
        "module": 'W = text("UPDATE record_review SET reviewed_by = NULL, status = CAST(1 AS x) WHERE id = 1")\n',
    }
    for name, source in forms.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source)
        assert [locked for _, _, locked in _status_writes(path)] == [False], name
        path.write_text(
            source.replace("    ", "    lock_reviews(session, [])\n    ", 1) if name != "module" else source
        )
    locked = tmp_path / "locked.py"
    locked.write_text(
        "def f(session):\n    lock_reviews(session, [])\n    row = get_record_review(session)\n    row.status = 1\n"
    )
    assert [flag for _, _, flag in _status_writes(locked)] == [True]
    other = tmp_path / "other.py"
    other.write_text(
        "def f(job):\n    job.status = 1\n"
        'def g(session):\n    session.execute(text("UPDATE record_review SET evidence_basis = 1 WHERE id = 1"))\n'
    )
    assert _status_writes(other) == []


def test_the_dependents_walk_takes_no_row_lock() -> None:
    """A walk that locks rows while it reads takes them in the order it finds them, not in the one order."""
    path = BACKEND / "app/services/evidence_basis_recheck.py"
    tree = ast.parse(path.read_text())
    allowed = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "lock_dependents_of_calculations"
    )
    inside = {id(node) for node in ast.walk(allowed)}
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    offenders = []
    statements = 0
    for node in ast.walk(tree):
        sql = None if id(node) in docstrings or id(node) in inside else _text(node)
        if sql is not None and re.search(r"\bSELECT\b", sql, re.IGNORECASE):
            statements += 1
            if _ROW_LOCK.search(sql):
                offenders.append(node.lineno)

    assert statements >= 4, "the scan found almost no statement; it is not reading the source"
    assert not offenders, f"statements of the walk lock rows, at lines {offenders}"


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
