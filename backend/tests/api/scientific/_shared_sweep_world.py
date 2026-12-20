"""The curated sweep world, built once per test module and handed to every test as it was built.

``build_sweep_world`` takes about six seconds, and roughly 230 tests used to build it on their own. This harness builds
the world once per module, in an outer transaction on a connection of its own, and gives each test a SAVEPOINT on that
connection that the test's session and its API client both run inside. Whatever a test writes (a role, a login, a review
status, thermo) is rolled back when the test ends, so the next test starts from exactly the world that was built.

Use the fixtures, not the builder::

    def test_something(client, sweep_world):            # hidden records unlisted, as built
    def test_something(client, sweep_world_withheld):   # hidden records rejected / deprecated, as withheld=True builds them

What a test gets
----------------
* ``sweep_world`` is the world with its hidden records unlisted. It is plain data (the class and primary key of every row)
  re-loaded into the test's own session, so every row in it belongs to ``db_session`` and ``extra["session"]`` is that
  session. Nothing of the build session survives into a test.
* ``sweep_world_withheld`` is the same world after :meth:`SweepWorld.withhold_hidden`, run in the test's SAVEPOINT. It is
  not shared: withholding reads ``RELEASE_ENABLED`` (switched off by ``evidence_rule_only`` and ``keep_withheld_roles``)
  and the stamping listeners of the test, so each test withholds under its own conditions, exactly as
  ``build_sweep_world(withheld=True)`` does.

What a test must not do
-----------------------
End the transaction. A raw ``COMMIT`` / ``ROLLBACK`` (or ``connection.commit()``) would take the world with it for the
rest of the module. A session ``commit()`` is fine: it only releases the session's own SAVEPOINT. The fixture that rolls
the test's SAVEPOINT back checks the transaction is still open and fails loudly if it is not.

A test that needs a world no other test shares (a different build condition) keeps calling ``build_sweep_world``.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import enum
import re
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps as api_deps
from app.db.base import Base
from app.db.models.record_review import RecordReview
from app.services.evidence_basis_recheck import CALCULATION_LINKS
from tests import review_lock_observer, warning_context_observer
from tests.api.scientific._curated_sweep_world import SweepWorld, build_sweep_world
from tests.services.scientific_read._backing import ADDED

# ---------------------------------------------------------------------------
# The world as plain data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    """An ORM row, by class and primary key."""

    cls: type
    identity: tuple


@dataclass(frozen=True)
class _SessionMarker:
    """Stands where the world held the session it was built in."""


_PLAIN = (str, int, float, bool, bytes, type(None), enum.Enum)


def freeze(value: Any) -> Any:
    """``value`` with every ORM row replaced by its class and primary key.

    Refuses a type it does not know: a world that holds something this cannot copy must say so, not leak it between tests.
    """
    if isinstance(value, Session):
        return _SessionMarker()
    if isinstance(value, _PLAIN):
        return value
    state = sa_inspect(value, raiseerr=False)
    if state is not None and hasattr(state, "mapper"):
        if state.identity is None:
            raise TypeError(f"{type(value).__name__} is not flushed: the world cannot name it by primary key")
        return _Row(state.mapper.class_, tuple(state.identity))
    if isinstance(value, dict):
        return {freeze(k): freeze(v) for k, v in value.items()}
    if isinstance(value, list):
        return [freeze(v) for v in value]
    if isinstance(value, tuple):
        return tuple(freeze(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return type(value)(freeze(v) for v in value)
    if isinstance(value, SimpleNamespace):
        return SimpleNamespace(**{k: freeze(v) for k, v in vars(value).items()})
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.replace(
            value, **{f.name: freeze(getattr(value, f.name)) for f in dataclasses.fields(value) if f.init}
        )
    raise TypeError(f"the sweep world holds a {type(value).__name__}, which the shared harness cannot copy: {value!r}")


def thaw(spec: Any, session: Session, held: list) -> Any:
    """The inverse of :func:`freeze`: every row loaded into ``session``, and the session where the build session stood.

    ``held`` keeps the loaded rows alive, because a session's identity map holds them weakly.
    """
    if isinstance(spec, _SessionMarker):
        return session
    if isinstance(spec, _Row):
        row = session.get(spec.cls, spec.identity if len(spec.identity) > 1 else spec.identity[0])
        if row is None:
            raise LookupError(f"the shared sweep world names a {spec.cls.__name__} {spec.identity} that is gone")
        held.append(row)
        return row
    if isinstance(spec, _PLAIN):
        return spec
    if isinstance(spec, dict):
        return {thaw(k, session, held): thaw(v, session, held) for k, v in spec.items()}
    if isinstance(spec, list):
        return [thaw(v, session, held) for v in spec]
    if isinstance(spec, tuple):
        return tuple(thaw(v, session, held) for v in spec)
    if isinstance(spec, (set, frozenset)):
        return type(spec)(thaw(v, session, held) for v in spec)
    if isinstance(spec, SimpleNamespace):
        return SimpleNamespace(**{k: thaw(v, session, held) for k, v in vars(spec).items()})
    if dataclasses.is_dataclass(spec) and not isinstance(spec, type):
        return dataclasses.replace(
            spec, **{f.name: thaw(getattr(spec, f.name), session, held) for f in dataclasses.fields(spec) if f.init}
        )
    raise TypeError(f"cannot thaw a {type(spec).__name__}")


# ---------------------------------------------------------------------------
# A fingerprint of the world, for the harness's own tests
# ---------------------------------------------------------------------------

_LINK_TABLES: dict[type, list] = {}


def _links_to(cls: type) -> list:
    """Every (table, column) that holds the primary key of ``cls``'s table and has a ``role`` column.

    A composite foreign key also points at columns that are not the primary key (a calculation's ``species_entry_id``);
    its other columns hold an id of some other table, which two builds of the world can match by chance, so only the
    column that points at the primary key counts.
    """
    if cls not in _LINK_TABLES:
        table = sa_inspect(cls).local_table
        found = []
        for other in Base.metadata.tables.values():
            if "role" not in other.c:
                continue
            for fk in other.foreign_keys:
                if fk.column.table is table and len(table.primary_key.columns) == 1 and fk.column.primary_key:
                    found.append((other, fk.parent))
        _LINK_TABLES[cls] = found
    return _LINK_TABLES[cls]


def fingerprint(session: Session, world: SweepWorld) -> dict:
    """What the world looks like, keyed by world key and not by id, so two builds of it compare equal.

    Per record: its review row (status, evidence basis, gaps, whether it is reviewed by anyone) and, for every table that
    links to it with a ``role``, the roles of those links with whether each cites a calculation. For a product record also, per calculation link (with or
    without a ``role``), its rows and whether each cites a calculation. Per world: the role of the curator, the thermo
    records on the entries a mechanism file is written from, and a row count of the tables a test is most likely to write
    to.
    """
    from sqlalchemy import func, text

    from app.db.models.app_user import AppUser
    from app.db.models.thermo import Thermo
    from app.services.scientific_read.ref_guard import GATED_TYPES

    out: dict[str, Any] = {}
    for side, rows in (("hidden", world.hidden), ("visible", world.visible)):
        for key, row in sorted(rows.items()):
            gated = GATED_TYPES[row.public_ref.split("_", 1)[0]]
            record_id = getattr(row, gated.parent_fk) if gated.parent_fk else row.id
            review = session.scalar(
                select(RecordReview).where(
                    RecordReview.record_type == gated.record_type, RecordReview.record_id == record_id
                )
            )
            links = {}
            for table, column in _links_to(type(row)):
                rows_ = session.execute(
                    select(table.c.role, *[c for c in table.c if c.name.endswith("calculation_id")]).where(
                        column == row.id
                    )
                ).all()
                links[table.name] = sorted(
                    (str(r[0]), tuple(v is not None for v in r[1:])) for r in rows_
                )
            # What a release from the gate leaves on a product record: a link without a role has its calculation
            # column emptied or its row deleted, so the count of rows and whether each cites a calculation are
            # what two builds must agree on.
            cited = {}
            for edge in CALCULATION_LINKS:
                if edge.record_type is not gated.record_type:
                    continue
                link_table = Base.metadata.tables[edge.table]
                columns = [link_table.c[edge.calculation_column].is_(None)]
                if "role" in link_table.c:
                    columns.insert(0, link_table.c.role)
                found = session.execute(select(*columns).where(link_table.c[edge.record_column] == record_id)).all()
                cited[f"{edge.table}.{edge.calculation_column}"] = sorted(tuple(str(v) for v in r) for r in found)
            # A key made from an id (``calc_r123``) names the record by something two builds do not share.
            out.setdefault(f"{side}:{re.sub(r'(?<=[a-z_])[0-9]+$', '#', key)}", []).append({
                "review": None
                if review is None
                else (
                    review.status.value,
                    getattr(review.evidence_basis, "value", review.evidence_basis),
                    tuple(review.evidence_gaps or ()),
                    review.reviewed_by is not None,
                ),
                "links": links,
                "cited": cited,
                "backing": len(ADDED.get((gated.record_type.value, record_id), [])),
            })
    for entries in out.values():
        entries.sort(key=repr)
    curator = world.extra["curator"]
    out["curator_role"] = session.get(AppUser, curator.id).role.value
    entries = [world.extra[k] for k in sorted(world.extra) if k.startswith("species_entry")]
    out["thermo_per_entry"] = sorted(
        session.scalar(select(func.count()).select_from(Thermo).where(Thermo.species_entry_id == e.id)) or 0
        for e in entries
    )
    out["counts"] = {
        t: session.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
        for t in ("record_review", "thermo", "calculation", "kinetics")
    }
    out["counts"]["app_user"] = session.execute(
        text("SELECT count(*) FROM app_user WHERE username <> 'testuser'")
    ).scalar_one()
    return out


# ---------------------------------------------------------------------------
# The module-scoped build
# ---------------------------------------------------------------------------


@dataclass
class SharedBase:
    """What one module's build left behind: the connection holding the world, and the world as data."""

    connection: Any
    spec: Any
    added: dict
    stamped: bool
    fingerprint: dict
    broken: str | None = None


def _module_stamps(request) -> bool:
    marks = getattr(request.module, "pytestmark", [])
    marks = marks if isinstance(marks, (list, tuple)) else [marks]
    return any(m.name == "usefixtures" and "stamped_scientific" in m.args for m in marks)


@contextlib.contextmanager
def built_base(db_engine, *, stamped: bool):
    """Build the unlisted world once, in the outer transaction of a connection that lives until the block ends.

    The build runs under the conditions a test body had: no Crossref lookup, an ambient session factory on a connection
    of its own that is rolled back, the stamping listeners if ``stamped``, and the warning and review-lock observers
    drained and checked afterwards (their per-test fixtures only see what a test does). The block ends with a rollback,
    so nothing the world holds is ever committed.
    """
    from app.services import literature_metadata
    from tests.conftest import install_scientific_stamping

    connection = db_engine.connect()
    outer = connection.begin()
    ambient = db_engine.connect()
    ambient_outer = ambient.begin()
    ambient.begin_nested()
    factory = api_deps.SessionLocal
    previous_bind = factory.kw.get("bind")
    monkeypatch = pytest.MonkeyPatch()
    session = None
    remove_stamping = None
    try:
        monkeypatch.setattr(literature_metadata, "_fetch_doi_metadata_uncached", lambda doi: None)
        monkeypatch.setattr(literature_metadata, "_fetch_isbn_metadata_uncached", lambda isbn: None)
        literature_metadata.clear_metadata_cache()
        factory.configure(bind=ambient)
        warning_context_observer.drain()
        review_lock_observer.drain()
        ADDED.clear()

        session = Session(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        if stamped:
            remove_stamping = install_scientific_stamping(session)
        world = build_sweep_world(session)
        session.flush()
        base = SharedBase(connection, freeze(world), copy.deepcopy(ADDED), stamped, fingerprint(session, world))
        # The session's savepoint is released; its rows stay in the module transaction.
        session.commit()
        broken = warning_context_observer.drain()
        assert not broken, "warnings that broke the message rule while the shared world was built: " + " | ".join(broken)
        broken = review_lock_observer.drain()
        assert not broken, "review rows updated without the lock while the shared world was built: " + " | ".join(broken)
    except BaseException:
        if session is not None:
            session.close()
        if remove_stamping is not None:
            remove_stamping()
        factory.configure(bind=previous_bind)
        ambient_outer.rollback()
        ambient.close()
        outer.rollback()
        connection.close()
        monkeypatch.undo()
        literature_metadata.clear_metadata_cache()
        ADDED.clear()
        raise
    if remove_stamping is not None:
        remove_stamping()
    session.close()
    factory.configure(bind=previous_bind)
    ambient_outer.rollback()
    ambient.close()
    monkeypatch.undo()
    literature_metadata.clear_metadata_cache()
    ADDED.clear()
    try:
        yield base
    finally:
        outer.rollback()
        connection.close()
        ADDED.clear()


@contextlib.contextmanager
def savepoint_of_a_test(base: SharedBase):
    """The module's connection with a SAVEPOINT of one test open on it; rolled back when the block ends.

    Fails, and marks the module's world gone, if the transaction or the SAVEPOINT was ended from inside.
    """
    if base.broken:
        pytest.fail(f"the shared sweep world of this module is gone: {base.broken}")
    connection = base.connection
    if not connection.in_transaction():
        base.broken = "an earlier test ended the module transaction"
        pytest.fail(f"the shared sweep world of this module is gone: {base.broken}")
    nested = connection.begin_nested()
    try:
        yield connection
    finally:
        if not nested.is_active:
            base.broken = "the test ended its own SAVEPOINT (a raw COMMIT or ROLLBACK)"
            pytest.fail(
                "a test ended the transaction the shared sweep world lives in; "
                "tests may write and commit through the session, but not end the connection's transaction"
            )
        nested.rollback()


def load_world(base: SharedBase, session: Session) -> SweepWorld:
    """The world as it was built, loaded into ``session``; the registry of added calculations as it stood after the build."""
    ADDED.clear()
    ADDED.update(copy.deepcopy(base.added))
    # A session's identity map holds rows weakly: the session keeps the loaded world alive for the test.
    held = session.info.setdefault("sweep_world_rows", [])
    return thaw(base.spec, session, held)


@pytest.fixture(scope="module")
def _sweep_world_base(request, db_engine):
    """The unlisted world of this module, built once; its connection holds it until the module ends."""
    with built_base(db_engine, stamped=_module_stamps(request)) as base:
        yield base


@pytest.fixture
def _sweep_world_connection(_sweep_world_base):
    """The module's connection with a SAVEPOINT of this test open on it; rolled back when the test ends."""
    with savepoint_of_a_test(_sweep_world_base) as connection:
        yield connection


@pytest.fixture
def sweep_world(request, _sweep_world_base, _sweep_world_connection, db_session) -> SweepWorld:
    """The unlisted world of this module, loaded into this test's session. Every write the test makes is undone."""
    stamped_here = "stamped_scientific" in request.fixturenames
    assert stamped_here == _sweep_world_base.stamped, (
        "the shared sweep world was built "
        + ("with" if _sweep_world_base.stamped else "without")
        + " the stamping listeners but this test runs "
        + ("with" if stamped_here else "without")
        + " them: apply stamped_scientific to the whole module, or to none of it"
    )
    return load_world(_sweep_world_base, db_session)


@pytest.fixture
def sweep_world_withheld(sweep_world, db_session) -> SweepWorld:
    """The world with its hidden records withheld, as ``build_sweep_world(withheld=True)`` gives it."""
    sweep_world.withhold_hidden(db_session)
    return sweep_world
