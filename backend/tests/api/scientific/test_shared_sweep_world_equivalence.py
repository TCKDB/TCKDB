"""The shared sweep world is the world ``build_sweep_world`` builds, in every variant a test asks for.

Each case builds the world twice, one after the other: once the way the harness does (built unlisted in a module
transaction, loaded into a session, withheld in the test) and once the way a test used to (``build_sweep_world`` in the
test's own session), and compares what the two hold, keyed by world key and not by id.

This module takes no shared-world fixture: the world holds a row with a fixed username, so two worlds cannot be open at
once, and the first is rolled back before the second is built.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from tests.api.scientific._curated_sweep_world import build_sweep_world
from tests.api.scientific._shared_sweep_world import (
    built_base,
    fingerprint,
    load_world,
    savepoint_of_a_test,
)
from tests.conftest import install_scientific_stamping
from tests.services.scientific_read import _backing

CASES = {
    "unlisted": {"withheld": False, "release": True, "stamped": False},
    "withheld": {"withheld": True, "release": True, "stamped": False},
    "withheld_release_off": {"withheld": True, "release": False, "stamped": False},
    "stamped_unlisted": {"withheld": False, "release": True, "stamped": True},
    "stamped_withheld": {"withheld": True, "release": True, "stamped": True},
}


def _comparable(print_: dict) -> dict:
    """The fingerprint without the row counts, which hold the other builds' rows too."""
    return {k: v for k, v in print_.items() if k != "counts"}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_shared_world_equals_a_fresh_build(db_engine, db_session, monkeypatch, case):
    options = CASES[case]
    monkeypatch.setattr(_backing, "RELEASE_ENABLED", options["release"])

    with built_base(db_engine, stamped=options["stamped"]) as base, savepoint_of_a_test(base) as connection:
        session = Session(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        remove = install_scientific_stamping(session) if options["stamped"] else (lambda: None)
        try:
            world = load_world(base, session)
            if options["withheld"]:
                world.withhold_hidden(session)
            shared = fingerprint(session, world)
        finally:
            remove()
            session.close()

    remove = install_scientific_stamping(db_session) if options["stamped"] else (lambda: None)
    try:
        fresh = fingerprint(db_session, build_sweep_world(db_session, withheld=options["withheld"]))
    finally:
        remove()

    shared, fresh = _comparable(shared), _comparable(fresh)
    differing = {k: (shared.get(k), fresh.get(k)) for k in sorted(set(shared) | set(fresh)) if shared.get(k) != fresh.get(k)}
    assert not differing, "the shared world and a fresh build differ at: " + repr(differing)
    cited = [rows for value in shared.values() if isinstance(value, list) for d in value if isinstance(d, dict) for rows in d["cited"].values()]
    assert any(cited), "no product record of the world cites a calculation: the fingerprint compares nothing"
    assert shared["hidden:calc_h"][0]["review"] is not None or not options["withheld"]
