"""Hold every update of a ``record_review`` row, in any test, to the rule that the review lock came first.

The database takes a record's root when an approved review row is updated, so a row updated before the roots and the
row were locked in the one order (``app.services.review_row_locks``) can deadlock with a transaction that locks them in
that order. A scan of the source cannot see every way to write a row (a loop over a lookup, a dict-indexed row,
``setattr``, ``Query.update``, a schema-qualified ``UPDATE``, a lock call that locks nothing), so the rule is applied
where the statement runs, by whichever test caused it.

* After the helper's lock statement runs, the ``(record type, record id)`` pairs it was asked for are appended to a
  transaction-local setting of the database, so a savepoint that rolls back forgets them with the locks.
* Around every statement that updates ``record_review``, the rows whose version changed are read from the database
  (``ctid`` before and after). Each must be in the setting. A row that is not is recorded as a violation.

Only a statement issued by code under ``backend/app`` is held to the rule: a test factory writes review rows as it
likes. The migration backfill takes a table lock instead and is exempt. A violation is recorded, and the autouse
fixture in ``tests/conftest.py`` fails the test that caused it even when the code under test swallows exceptions.
"""

from __future__ import annotations

import re
import sys

from sqlalchemy import event
from sqlalchemy.engine import Engine

VIOLATIONS: list[str] = []
#: File-name fragments of the code held to the rule. A test of this module adds its own.
ENFORCED: list[str] = ["/backend/app/"]
#: Code that updates review rows under a lock of its own.
EXEMPT: tuple[str, ...] = ("/backend/app/services/evidence_basis_backfill.py",)
_SETTING = "tckdb.test_locked_reviews"
_UPDATE = re.compile(r"\bUPDATE\s+(?:ONLY\s+)?(?:\"?\w+\"?\.)?\"?record_review\"?(?![\w\"])", re.IGNORECASE)
_VERSIONS = "SELECT id, ctid::text FROM record_review"
_INSTALLED = False


def _cursor(conn):
    return conn.connection.dbapi_connection.cursor()


def _aside(conn, sql: str, params=None) -> list:
    """Run a statement on a cursor of its own, on the connection and in the transaction of the one being observed."""
    cursor = _cursor(conn)
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def _origin() -> str | None:
    """``file:line`` and the calling functions of the innermost frame under an enforced path, or ``None``.

    ``None`` means the statement is not held to the rule: no frame is under an enforced path, or one is exempt.
    """
    found = None
    callers: list[str] = []
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_filename
        if any(path in name for path in EXEMPT):
            return None
        if "/sqlalchemy/" not in name and any(path in name for path in ENFORCED):
            if found is None:
                found = f"{name.rsplit('/backend/', 1)[-1]}:{frame.f_lineno}"
            callers.append(frame.f_code.co_name)
        frame = frame.f_back
    return f"{found} (via {' < '.join(callers[:6])})" if found else None


def _is_helper_lock(statement: str) -> bool:
    return (
        statement.lstrip().startswith("SELECT r.id, r.record_type::text AS record_type")
        and "FOR UPDATE OF r" in statement
    )


def _before(conn, cursor, statement, parameters, context, executemany) -> None:
    if _UPDATE.search(statement) and _origin() is not None:
        context._review_lock_before = dict(_aside(conn, _VERSIONS))


def _after(conn, cursor, statement, parameters, context, executemany) -> None:
    if _is_helper_lock(statement) and isinstance(parameters, dict):
        keys = "".join(f"{kind}:{record_id};" for kind, record_id in zip(parameters["types"], parameters["ids"], strict=True))
        _aside(
            conn,
            f"SELECT set_config('{_SETTING}', coalesce(current_setting('{_SETTING}', true), '') || %s, true)",
            (keys,),
        )
        return
    before = getattr(context, "_review_lock_before", None)
    if before is None:
        return
    context._review_lock_before = None
    # A version another transaction committed meanwhile is visible too; one this transaction wrote is still in progress.
    after = dict(_aside(conn, _VERSIONS + " WHERE pg_xact_status(xmin::text::xid8) = 'in progress'"))
    changed = sorted(row_id for row_id, version in after.items() if before.get(row_id) != version)
    if not changed:
        return
    rows = _aside(conn, "SELECT id, record_type::text, record_id FROM record_review WHERE id = ANY(%s)", (changed,))
    held = _aside(conn, f"SELECT coalesce(current_setting('{_SETTING}', true), '')")[0][0]
    unlocked = [f"{kind}:{record_id}" for _, kind, record_id in rows if f"{kind}:{record_id};" not in held]
    if unlocked:
        VIOLATIONS.append(
            f"{_origin()} updated the review row of {', '.join(unlocked)} without locking it through "
            f"app.services.review_row_locks first: {' '.join(statement.split())[:90]}"
        )


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    event.listen(Engine, "before_cursor_execute", _before)
    event.listen(Engine, "after_cursor_execute", _after)


def drain() -> list[str]:
    seen = list(VIOLATIONS)
    VIOLATIONS.clear()
    return seen
