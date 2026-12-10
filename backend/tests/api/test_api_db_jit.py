"""Application connections run with PostgreSQL JIT compilation off.

The read API runs many small statements. JIT compiles any plan whose estimated cost passes ``jit_above_cost``, and
a recursive CTE's estimate is unbounded: the licence walk was compiled on every read, seconds of LLVM work for a
statement that runs in milliseconds.
"""

from __future__ import annotations

import json

from sqlalchemy import ARRAY, BigInteger, Text, bindparam, create_engine, text

from app.api.deps import create_app_engine
from app.services import data_license


def _show_jit(eng, n):
    """``SHOW jit`` on *n* checkouts of the engine's one pooled connection, and the DBAPI connection ids."""
    shown, ids = [], []
    for _ in range(n):
        with eng.connect() as connection:
            ids.append(id(connection.connection.dbapi_connection))
            shown.append(connection.execute(text("SHOW jit")).scalar())
    return shown, ids


def test_the_server_would_jit_without_the_option(db_engine):
    """The tests below prove something only where JIT is available and on by default."""
    bare = create_engine(db_engine.url, pool_size=1, max_overflow=0)
    try:
        with bare.connect() as connection:
            assert connection.execute(text("SELECT pg_jit_available()")).scalar() is True
        assert _show_jit(bare, 1)[0] == ["on"]
    finally:
        bare.dispose()


def test_app_connections_have_jit_off_on_every_checkout(db_engine):
    for timeout_ms in (15_000, 0):
        eng = create_app_engine(db_engine.url, statement_timeout_ms=timeout_ms, pool_size=1, max_overflow=0)
        try:
            shown, ids = _show_jit(eng, 3)
        finally:
            eng.dispose()
        assert len(set(ids)) == 1
        assert shown == ["off"] * 3


def test_caller_startup_options_are_kept_beside_jit_off(db_engine):
    eng = create_app_engine(
        db_engine.url,
        statement_timeout_ms=0,
        connect_args={"options": "-c lock_timeout=4321"},
        pool_size=1,
        max_overflow=0,
    )
    try:
        with eng.connect() as connection:
            assert connection.execute(text("SHOW jit")).scalar() == "off"
            assert connection.execute(text("SHOW lock_timeout")).scalar() == "4321ms"
    finally:
        eng.dispose()


def test_the_licence_walk_is_not_jit_compiled(db_session):
    """The statement that was compiled on every read: costed above the JIT threshold, run without JIT."""
    statement = text("EXPLAIN (ANALYZE, FORMAT JSON) " + data_license._statement()).bindparams(
        bindparam("id_keys", type_=ARRAY(Text)),
        bindparam("id_kinds", type_=ARRAY(Text)),
        bindparam("id_ids", type_=ARRAY(BigInteger)),
        bindparam("program_keys", type_=ARRAY(Text)),
        *(bindparam(f"{kind}_refs", type_=ARRAY(Text)) for kind in data_license.REF_TABLES),
    )
    params: dict[str, object] = {
        "id_keys": [f"{data_license.CONFORMER_GROUP}:1"],
        "id_kinds": [data_license.CONFORMER_GROUP],
        "id_ids": [1],
        "program_keys": [terms.name_key for terms in data_license.PROGRAM_TERMS],
        **{f"{kind}_refs": [] for kind in data_license.REF_TABLES},
    }
    raw = db_session.execute(statement, params).scalar()
    plan = (raw if isinstance(raw, list) else json.loads(raw))[0]
    threshold = float(db_session.execute(text("SHOW jit_above_cost")).scalar())
    assert plan["Plan"]["Total Cost"] > threshold
    assert "JIT" not in plan
