"""The network-solve read costs a bounded number of statements and none of them depends on planner statistics.

* **Plan.** A solve detail and a solve search under ``curated`` must not take longer on a table the planner believes
  holds one row. The state-energy and source reads used to join ``calculation`` to ``record_review`` in a join
  condition, which let the planner build the whole visible-calculation set first: quadratic in the table, and cancelled
  by ``statement_timeout`` on a CI runner whose tables had just been written.
* **Statement count.** A detail read, and each record of a search page, issue a bounded number of statements.
* **Isolation.** A read that dies on a cancelled statement does not leave the harness session aborted for the next one.
"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import event, text

from tests.api.scientific._curated_sweep_world import build_sweep_world

BASE = "/api/v1/scientific"

#: Statements of one ``include=all`` solve detail under ``curated``, with headroom for an added read.
DETAIL_STATEMENT_CEILING = 56
#: Statements one more record adds to a search page.
SEARCH_STATEMENTS_PER_RECORD_CEILING = 40
#: Rows written before the stale-statistics reads, enough that a quadratic plan outlasts :data:`PLAN_TIMEOUT_MS`.
EXTRA_CALCULATIONS = 2000
PLAN_TIMEOUT_MS = 2000


def _statements(db_session, call):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        out = call()
    finally:
        event.remove(bind, "before_cursor_execute", hook)
    return out, seen


def _get(client, path, **params):
    return client.get(f"{BASE}{path}", params={"profile": "curated", **params})


def _world(db_session, login_as):
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    return world


def test_a_solve_detail_read_issues_a_bounded_number_of_statements(client, db_session, login_as):
    """Kills: a per-section read repeated per row (an N+1 inside the detail), or a section read twice."""
    world = _world(db_session, login_as)
    solve = world.visible["nsolve_v"].public_ref
    response, seen = _statements(db_session, lambda: _get(client, f"/network-solves/{solve}", include="all"))
    assert response.status_code == 200, response.text
    assert response.json()["record"]["state_energies"], "the world's solve has no state energies to read"
    assert len(seen) <= DETAIL_STATEMENT_CEILING, f"{len(seen)} statements for one solve detail"


@pytest.mark.usefixtures("evidence_rule_only")  # the sweep world's visible products rest on hidden records
def test_a_search_page_adds_a_bounded_number_of_statements_per_record(client, db_session, login_as):
    """The per-record cost of a page, measured as the difference between a page of all records and a page of one.

    Kills: a read per record that itself grows with the record's rows, or a second per-record read.
    """
    _world(db_session, login_as)
    params = {"has_kinetics": "true", "include": "all"}
    all_rows, all_seen = _statements(db_session, lambda: _get(client, "/network-solves/search", limit=100, **params))
    assert all_rows.status_code == 200, all_rows.text
    records = len(all_rows.json()["records"])
    assert records >= 2, "the world has too few solves to measure a per-record cost"
    one, one_seen = _statements(db_session, lambda: _get(client, "/network-solves/search", limit=1, **params))
    assert one.status_code == 200 and len(one.json()["records"]) == 1
    per_record = (len(all_seen) - len(one_seen)) / (records - 1)
    assert per_record <= SEARCH_STATEMENTS_PER_RECORD_CEILING, f"{per_record:.1f} statements per search record"


def test_solve_reads_do_not_depend_on_planner_statistics(client, db_session, login_as):
    """Detail and search answer within the timeout when every table is believed to hold one row.

    A table written and not yet analysed (a fresh deposit, or a test database whose tables autovacuum last saw empty)
    reads as ``reltuples = 0``. The catalog is set to that here, over a ``calculation`` table of thousands of rows
    half of which carry a withholding review row.

    Kills: a join whose condition holds the review test (``calculation.id = x AND NOT EXISTS (...)``) in the state-energy
    or channel-treatment read; a plan that joins every visible calculation to every review row.
    """
    world = _world(db_session, login_as)
    solve = world.visible["nsolve_v"].public_ref
    entry_id = db_session.execute(text("SELECT species_entry_id FROM calculation WHERE species_entry_id IS NOT NULL ORDER BY id LIMIT 1")).scalar_one()
    db_session.execute(
        text("INSERT INTO calculation (type, species_entry_id) SELECT 'sp', :entry FROM generate_series(1, :n)"),
        {"entry": entry_id, "n": EXTRA_CALCULATIONS},
    )
    db_session.execute(
        text(
            "INSERT INTO record_review (record_type, record_id, status, reviewed_by, reviewed_at) "
            "SELECT 'calculation', c.id, 'deprecated', :curator, now() FROM calculation c WHERE c.id % 2 = 0 "
            "AND NOT EXISTS (SELECT 1 FROM record_review r WHERE r.record_type = 'calculation' AND r.record_id = c.id)"
        ),
        {"curator": world.extra["curator"].id},
    )
    db_session.execute(
        text(
            "UPDATE pg_class SET reltuples = 0, relpages = 1 "
            "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
        )
    )
    db_session.execute(text(f"SET LOCAL statement_timeout = {PLAN_TIMEOUT_MS}"))
    started = time.perf_counter()
    detail = _get(client, f"/network-solves/{solve}", include="all")
    search = _get(client, "/network-solves/search", has_kinetics="true", include="all", limit=100)
    elapsed = time.perf_counter() - started
    assert detail.status_code == 200, detail.text
    assert search.status_code == 200, search.text
    assert elapsed < PLAN_TIMEOUT_MS / 1000, f"{elapsed:.1f} s for a detail and a search page"


def test_a_cancelled_read_does_not_poison_the_next_request(client, db_session, login_as, monkeypatch):
    """A read cancelled by ``statement_timeout`` answers 503, and the next request on the same session answers 200.

    Kills: a harness whose session stays in an aborted transaction after a failed read, so the rest of a test's requests
    answer 500 ``current transaction is aborted``.
    """
    from app.api.routes.scientific import networks

    _world(db_session, login_as)

    def cancelled(session, *args, **kwargs):
        session.execute(text("SET LOCAL statement_timeout = 50"))
        session.execute(text("SELECT pg_sleep(2)"))

    with monkeypatch.context() as patch:
        patch.setattr(networks, "search_network_solves", cancelled)
        failed = _get(client, "/network-solves/search", has_kinetics="true")
    assert failed.status_code == 503, failed.text
    db_session.execute(text("SET LOCAL statement_timeout TO DEFAULT"))
    healthy = _get(client, "/network-solves/search", has_kinetics="true")
    assert healthy.status_code == 200, healthy.text
    assert db_session.execute(text("SELECT 1")).scalar_one() == 1
