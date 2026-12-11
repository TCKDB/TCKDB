"""The revision stamps every product review row, withdraws approvals the basis does not allow and adds the two checks.

Each world is built with SQL on a scratch database at the previous revision, then upgraded.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import REPO_BACKEND, _alembic, _entry, _species, scratch_database

REVISION = "c9f3b7a1e5d2"
PREVIOUS = "b6d1f3a8c2e5"

_CHECKS = ["ck_record_review_approved_has_approvable_basis", "ck_record_review_product_has_evidence_basis"]
_REASON = (
    "The record is not backed by calculations with output files for every required role, so its approval is withdrawn."
)


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


# ---------------------------------------------------------------------------
# seed rows
# ---------------------------------------------------------------------------


def _user(conn, name: str) -> int:
    return conn.scalar(
        text("INSERT INTO app_user (username, role) VALUES (:n, CAST('curator' AS app_user_role)) RETURNING id"),
        {"n": name},
    )


def _methanol_entry(conn) -> int:
    species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
    return _entry(conn, species, "CO")


def _calculation(conn, entry: int, kind: str, *, log: bool) -> int:
    calculation = conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST(:t AS calc_type), :e) RETURNING id"),
        {"t": kind, "e": entry},
    )
    results = {
        "sp": "INSERT INTO calc_sp_result (calculation_id, electronic_energy_hartree) VALUES (:c, -1.0)",
        "opt": "INSERT INTO calc_opt_result (calculation_id, final_energy_hartree) VALUES (:c, -1.0)",
        "composite": "INSERT INTO calc_composite_result (calculation_id, assembly, electronic_energy_hartree) "
        "VALUES (:c, 'program_run', -1.0)",
    }
    if kind in results:
        conn.execute(text(results[kind]), {"c": calculation})
    if log:
        conn.execute(
            text(
                "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename) VALUES "
                "(:c, CAST('output_log' AS artifact_kind), :u, :h, 10, 'job.log')"
            ),
            {"c": calculation, "u": f"s3://bucket/{calculation}", "h": f"{calculation:064x}"},
        )
    return calculation


def _statmech(conn, entry: int, *, links: bool, logs: bool = False) -> int:
    statmech = conn.scalar(
        text(
            "INSERT INTO statmech (species_entry_id, scientific_origin) "
            "VALUES (:e, CAST('computed' AS scientific_origin_kind)) RETURNING id"
        ),
        {"e": entry},
    )
    if links:
        for kind in ("sp", "freq"):
            conn.execute(
                text(
                    "INSERT INTO statmech_source_calculation (statmech_id, calculation_id, role) "
                    "VALUES (:s, :c, CAST(:r AS statmech_calc_role))"
                ),
                {"s": statmech, "c": _calculation(conn, entry, kind, log=logs), "r": kind},
            )
    return statmech


def _thermo(conn, entry: int) -> tuple[int, str]:
    row = conn.execute(
        text(
            "INSERT INTO thermo (species_entry_id, scientific_origin) "
            "VALUES (:e, CAST('estimated' AS scientific_origin_kind)) RETURNING id, public_ref"
        ),
        {"e": entry},
    ).one()
    return row.id, row.public_ref


def _review(conn, record_type: str, record_id: int, status: str, *, by: int | None = None, basis: str | None = None) -> int:
    """A review row with its ``created`` event and, for a decided status, the event of that decision."""
    review = conn.scalar(
        text(
            "INSERT INTO record_review (record_type, record_id, status, reviewed_by, reviewed_at, evidence_basis) "
            "VALUES (CAST(:t AS submission_record_type), :i, CAST(:s AS record_review_status), :by, "
            "CASE WHEN CAST(:by AS bigint) IS NULL THEN NULL ELSE TIMESTAMP '2026-01-02 03:04:05' END, "
            "CAST(:b AS evidence_basis_kind)) RETURNING id"
        ),
        {"t": record_type, "i": record_id, "s": status, "by": by, "b": basis},
    )
    _event(conn, review, "created", None, "not_reviewed")
    if status != "not_reviewed":
        _event(conn, review, "status_change", "not_reviewed", status)
    return review


def _event(conn, review: int, kind: str, from_status: str | None, to_status: str | None) -> None:
    conn.execute(
        text(
            "INSERT INTO record_review_event (record_review_id, event_kind, from_status, to_status) VALUES "
            "(:r, CAST(:k AS record_review_event_kind), CAST(:f AS record_review_status), CAST(:t AS record_review_status))"
        ),
        {"r": review, "k": kind, "f": from_status, "t": to_status},
    )


def _release(conn, tag: str, status: str, policy: int) -> int:
    return conn.scalar(
        text(
            "INSERT INTO dataset_release (tag, title, status, curation_policy_id, data_license, code_license, "
            "citation_text, contact, published_at, withdrawn_at, withdrawn_reason, public_ref) VALUES "
            "(:tag, 'A release', CAST(:status AS dataset_release_status), :policy, 'CC-BY-4.0', 'MIT', 'Cite it.', "
            "'curators@example.org', CASE WHEN :status = 'draft' THEN NULL ELSE TIMESTAMP '2026-02-01 00:00:00' END, "
            "CASE WHEN :status = 'withdrawn' THEN TIMESTAMP '2026-03-01 00:00:00' END, "
            "CASE WHEN :status = 'withdrawn' THEN 'replaced' END, :ref) RETURNING id"
        ),
        {"tag": tag, "status": status, "policy": policy, "ref": f"rel_{tag}"},
    )


def _policy(conn) -> int:
    return conn.scalar(
        text(
            "INSERT INTO curation_policy (name, version, description, public_ref) "
            "VALUES ('default', '1', 'Reviewed records.', 'cpol_default') RETURNING id"
        )
    )


def _select(
    conn, release: int, policy: int, record: tuple[str, int], entry: int, by: int, ref: str, *, action: str = "select",
    supersedes: int | None = None,
) -> int:
    return conn.scalar(
        text(
            "INSERT INTO release_selection (dataset_release_id, curation_policy_id, record_type, record_id, "
            "subject_type, subject_id, action, supersedes_selection_id, rationale, selected_by, public_ref) VALUES "
            "(:rel, :pol, CAST(:type AS submission_record_type), :rec, CAST('species_entry' AS submission_record_type), "
            ":sub, CAST(:action AS release_selection_action), :sup, 'chosen', :by, :ref) RETURNING id"
        ),
        {
            "rel": release, "pol": policy, "type": record[0], "rec": record[1], "sub": entry, "action": action,
            "sup": supersedes, "by": by, "ref": ref,
        },
    )


_UNBACKED = ("pinned", "drafted", "retired", "replaced", "unpicked")


def _release_world(conn, *, published_standing: bool) -> dict:
    """Five approved thermo records with no calculation, each selected a different way, and one backed statmech.

    ``pinned`` stands in the published release (only with ``published_standing``), ``drafted`` in a draft release and
    ``retired`` in a withdrawn one. In the published release ``replaced`` was replaced by a selection of the backed
    statmech, and the selection of ``unpicked`` was withdrawn.
    """
    curator = _user(conn, "curator")
    entry = _methanol_entry(conn)
    policy = _policy(conn)
    out: dict = {"curator": curator, "refs": {}, "reviews": {}}
    for name in _UNBACKED:
        thermo, ref = _thermo(conn, entry)
        out[name] = thermo
        out["refs"][name] = ref
        out["reviews"][name] = _review(conn, "thermo", thermo, "approved", by=curator)
    backed = _statmech(conn, entry, links=True, logs=True)
    out["backed_review"] = _review(conn, "statmech", backed, "approved", by=curator)
    published = _release(conn, "2026.1", "published", policy)
    draft = _release(conn, "2026.2", "draft", policy)
    withdrawn = _release(conn, "2025.9", "withdrawn", policy)
    if published_standing:
        _select(conn, published, policy, ("thermo", out["pinned"]), entry, curator, "sel_pinned")
    _select(conn, draft, policy, ("thermo", out["drafted"]), entry, curator, "sel_drafted")
    _select(conn, withdrawn, policy, ("thermo", out["retired"]), entry, curator, "sel_retired")
    first = _select(conn, published, policy, ("thermo", out["replaced"]), entry, curator, "sel_replaced")
    _select(
        conn, published, policy, ("statmech", backed), entry, curator, "sel_replacing", action="supersede", supersedes=first
    )
    pick = _select(conn, published, policy, ("thermo", out["unpicked"]), entry, curator, "sel_pick")
    _select(
        conn, published, policy, ("thermo", out["unpicked"]), entry, curator, "sel_unpick", action="withdraw", supersedes=pick
    )
    return out


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

_CREATED = ("created", None, "not_reviewed", None, None)
_APPROVED = ("status_change", "not_reviewed", "approved", None, None)


def _withdrawn(basis: str) -> tuple:
    return (
        "status_change",
        "approved",
        "not_reviewed",
        _REASON,
        {"revision": REVISION, "cause": "evidence_basis_not_approvable", "evidence_basis": basis},
    )


def _basis_change(stored: str, derived: str) -> tuple:
    return ("basis_change", None, None, None, {"from_basis": stored, "to_basis": derived})


def _checks(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conrelid = 'record_review'::regclass "
                    "AND conname = ANY(:names) ORDER BY conname"
                ),
                {"names": _CHECKS},
            ).scalars()
        )


def _row(engine, review: int) -> tuple:
    """``(status, evidence basis, reviewer, has a review time, was ever approved)``."""
    with engine.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT status::text, evidence_basis::text, reviewed_by, reviewed_at IS NOT NULL, "
                    "first_approved_at IS NOT NULL FROM record_review WHERE id = :id"
                ),
                {"id": review},
            ).one()
        )


def _events(engine, review: int) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                text(
                    "SELECT event_kind::text, from_status::text, to_status::text, reason, details_json "
                    "FROM record_review_event WHERE record_review_id = :id ORDER BY id"
                ),
                {"id": review},
            )
        ]


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_an_empty_database_goes_up_down_and_up_again(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _checks(engine) == []

    done = _alembic("upgrade", REVISION, env)

    assert f"[{REVISION}] evidence basis: 0 review row(s) stamped, 0 changed, 0 approval(s) withdrawn" in done.stdout
    assert _checks(engine) == _CHECKS
    assert _count(engine, "record_review") == 0
    assert _count(engine, "record_review_event") == 0

    _alembic("downgrade", PREVIOUS, env)
    assert _version(engine) == PREVIOUS
    assert _checks(engine) == []

    _alembic("upgrade", REVISION, env)
    assert _version(engine) == REVISION
    assert _checks(engine) == _CHECKS


def test_every_product_row_is_stamped_and_only_unbacked_approvals_are_withdrawn(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        curator = _user(conn, "curator")
        entry = _methanol_entry(conn)
        reviews = {
            # Approved and backed: one never stamped, one stamped with the value it derives to.
            "backed": _review(conn, "statmech", _statmech(conn, entry, links=True, logs=True), "approved", by=curator),
            "backed_stamped": _review(
                conn,
                "statmech",
                _statmech(conn, entry, links=True, logs=True),
                "approved",
                by=curator,
                basis="calculations_with_outputs",
            ),
            # Approved and not backed, each a different way.
            "no_calculation": _review(conn, "thermo", _thermo(conn, entry)[0], "approved", by=curator),
            "no_output": _review(
                conn, "statmech", _statmech(conn, entry, links=True), "approved", by=curator, basis="calculations"
            ),
            "stale_stamp": _review(
                conn,
                "statmech",
                _statmech(conn, entry, links=True),
                "approved",
                by=curator,
                basis="calculations_with_outputs",
            ),
            # Never approved; the last one is of a record that does not exist.
            "unreviewed": _review(conn, "thermo", _thermo(conn, entry)[0], "not_reviewed"),
            "rejected": _review(conn, "thermo", _thermo(conn, entry)[0], "rejected", by=curator),
            "record_gone": _review(conn, "thermo", 987654, "not_reviewed"),
            # A record type that carries no basis.
            "entry": _review(conn, "species_entry", entry, "approved", by=curator),
        }
        without_review_row = _thermo(conn, entry)[0]
    rows_before = _count(engine, "record_review")

    done = _alembic("upgrade", REVISION, env)

    assert f"[{REVISION}] evidence basis: 5 review row(s) stamped, 1 changed, 3 approval(s) withdrawn" in done.stdout
    assert _checks(engine) == _CHECKS

    assert _row(engine, reviews["backed"]) == ("approved", "calculations_with_outputs", curator, True, True)
    assert _events(engine, reviews["backed"]) == [_CREATED, _APPROVED]
    assert _row(engine, reviews["backed_stamped"]) == ("approved", "calculations_with_outputs", curator, True, True)
    assert _events(engine, reviews["backed_stamped"]) == [_CREATED, _APPROVED]

    assert _row(engine, reviews["no_calculation"]) == ("not_reviewed", "none", None, False, True)
    assert _events(engine, reviews["no_calculation"]) == [_CREATED, _APPROVED, _withdrawn("none")]
    assert _row(engine, reviews["no_output"]) == ("not_reviewed", "calculations", None, False, True)
    assert _events(engine, reviews["no_output"]) == [_CREATED, _APPROVED, _withdrawn("calculations")]
    assert _row(engine, reviews["stale_stamp"]) == ("not_reviewed", "calculations", None, False, True)
    assert _events(engine, reviews["stale_stamp"]) == [
        _CREATED,
        _APPROVED,
        _basis_change("calculations_with_outputs", "calculations"),
        _withdrawn("calculations"),
    ]
    assert _row(engine, reviews["record_gone"]) == ("not_reviewed", "none", None, False, False)
    assert _events(engine, reviews["record_gone"]) == [_CREATED]

    assert _row(engine, reviews["unreviewed"]) == ("not_reviewed", "none", None, False, False)
    assert _events(engine, reviews["unreviewed"]) == [_CREATED]
    assert _row(engine, reviews["rejected"]) == ("rejected", "none", curator, True, False)
    assert _events(engine, reviews["rejected"]) == [_CREATED, ("status_change", "not_reviewed", "rejected", None, None)]
    assert _row(engine, reviews["entry"]) == ("approved", None, curator, True, True)
    assert _events(engine, reviews["entry"]) == [_CREATED, _APPROVED]

    # A record without a review row is not given one.
    assert _count(engine, "record_review") == rows_before
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM record_review WHERE record_type = 'thermo' AND record_id = :id"),
                {"id": without_review_row},
            ).scalar_one()
            == 0
        )

    # The checks refuse what the services refuse.
    approve = text(
        "UPDATE record_review SET status = 'approved', reviewed_by = :by, reviewed_at = now() WHERE id = :id"
    )
    for name in ("no_calculation", "no_output"):
        with pytest.raises(IntegrityError, match="ck_record_review_approved_has_approvable_basis"):
            with engine.begin() as conn:
                conn.execute(approve, {"by": curator, "id": reviews[name]})
    with pytest.raises(IntegrityError, match="ck_record_review_approved_has_approvable_basis"):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE record_review SET evidence_basis = 'calculations' WHERE id = :id"),
                {"id": reviews["backed"]},
            )
    with pytest.raises(IntegrityError, match="ck_record_review_product_has_evidence_basis"):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE record_review SET evidence_basis = NULL WHERE id = :id"), {"id": reviews["unreviewed"]}
            )
    with pytest.raises(IntegrityError, match="ck_record_review_product_has_evidence_basis"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO record_review (record_type, record_id) "
                    "VALUES (CAST('thermo' AS submission_record_type), :id)"
                ),
                {"id": without_review_row},
            )

    events_before = _count(engine, "record_review_event")
    _alembic("downgrade", PREVIOUS, env)

    assert _checks(engine) == []
    assert _count(engine, "record_review_event") == events_before
    assert _row(engine, reviews["no_calculation"]) == ("not_reviewed", "none", None, False, True)
    assert _row(engine, reviews["backed"]) == ("approved", "calculations_with_outputs", curator, True, True)
    with engine.begin() as conn:
        conn.execute(approve, {"by": curator, "id": reviews["no_calculation"]})
    assert _row(engine, reviews["no_calculation"])[0] == "approved"


def test_upgrade_stops_on_a_standing_selection_in_a_published_release_and_changes_nothing(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _release_world(conn, published_standing=True)
    refs = world["refs"]

    with pytest.raises(subprocess.CalledProcessError) as stopped:
        _alembic("upgrade", REVISION, env)

    output = (stopped.value.stderr or "") + (stopped.value.stdout or "")
    assert (
        f"{REVISION} stops: 1 standing selection(s) in published dataset releases are of records whose approval this "
        "revision withdraws. Before upgrading, withdraw each release; or, for a record whose evidence basis is "
        "'calculations' and whose cited calculations are not approved, attach the missing output files to those "
        "calculations so its approval is kept. Output files cannot be attached to an approved calculation, and a "
        "record at 'none' or 'partial_calculations' cannot gain calculations while approved: for those, withdrawing "
        "the release is the only way:" in output
    )
    assert (
        f"release 2026.1 (rel_2026.1) selects thermo {refs['pinned']} (evidence basis none; cites no calculation) "
        "in sel_pinned" in output
    )
    for name in ("drafted", "retired", "replaced", "unpicked"):
        assert refs[name] not in output
    assert _version(engine) == PREVIOUS
    assert _checks(engine) == []
    for review in world["reviews"].values():
        assert _row(engine, review) == ("approved", None, world["curator"], True, True)
        assert _events(engine, review) == [_CREATED, _APPROVED]
    assert _row(engine, world["backed_review"]) == ("approved", None, world["curator"], True, True)


def _calculation_world(conn) -> dict:
    """Three approved records in a published release: one citing two calculations none of which is approved, one
    citing two of which one is, and one citing none. The two statmech records have no output files."""
    curator = _user(conn, "curator")
    entry = _methanol_entry(conn)
    policy = _policy(conn)
    published = _release(conn, "2026.1", "published", policy)
    out: dict = {"curator": curator}
    for name in ("open", "held"):
        statmech = _statmech(conn, entry, links=True)
        out[name] = conn.scalar(text("SELECT public_ref FROM statmech WHERE id = :id"), {"id": statmech})
        _review(conn, "statmech", statmech, "approved", by=curator)
        _select(conn, published, policy, ("statmech", statmech), entry, curator, f"sel_{name}")
        if name == "held":
            first = conn.scalar(
                text("SELECT min(calculation_id) FROM statmech_source_calculation WHERE statmech_id = :id"),
                {"id": statmech},
            )
            _review(conn, "calculation", first, "approved", by=curator)
    thermo, out["bare"] = _thermo(conn, entry)
    _review(conn, "thermo", thermo, "approved", by=curator)
    _select(conn, published, policy, ("thermo", thermo), entry, curator, "sel_bare")
    return out


_CALCULATION_LINES = (
    "release 2026.1 (rel_2026.1) selects statmech {open} (evidence basis calculations; "
    "0 of 2 cited calculations approved) in sel_open",
    "release 2026.1 (rel_2026.1) selects statmech {held} (evidence basis calculations; "
    "1 of 2 cited calculations approved) in sel_held",
    "release 2026.1 (rel_2026.1) selects thermo {bare} (evidence basis none; cites no calculation) in sel_bare",
)


def test_the_stop_message_names_whether_each_records_cited_calculations_are_approved(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _calculation_world(conn)

    with pytest.raises(subprocess.CalledProcessError) as stopped:
        _alembic("upgrade", REVISION, env)

    output = (stopped.value.stderr or "") + (stopped.value.stdout or "")
    assert f"{REVISION} stops: 3 standing selection(s)" in output
    for line in _CALCULATION_LINES:
        assert line.format(**world) in output


def test_the_preflight_list_names_whether_each_records_cited_calculations_are_approved(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _calculation_world(conn)

    ran = subprocess.run(
        [sys.executable, "scripts/check_evidence_basis.py", "--approval-preflight", "--list"],
        cwd=REPO_BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )

    assert ran.returncode == 1, ran.stderr
    selections = {row["record_ref"]: row for row in json.loads(ran.stdout)["release_selections"]}
    assert {
        ref: (row["evidence_basis"], row["cited_calculations"], row["approved_calculations"])
        for ref, row in selections.items()
    } == {
        world["open"]: ("calculations", 2, 0),
        world["held"]: ("calculations", 2, 1),
        world["bare"]: ("none", 0, 0),
    }


def test_upgrade_withdraws_records_selected_only_in_draft_or_withdrawn_releases_or_no_longer_standing(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _release_world(conn, published_standing=False)

    done = _alembic("upgrade", REVISION, env)

    assert f"[{REVISION}] evidence basis: 6 review row(s) stamped, 0 changed, 5 approval(s) withdrawn" in done.stdout
    for name in _UNBACKED:
        review = world["reviews"][name]
        assert _row(engine, review) == ("not_reviewed", "none", None, False, True), name
        assert _events(engine, review) == [_CREATED, _APPROVED, _withdrawn("none")], name
    assert _row(engine, world["backed_review"]) == ("approved", "calculations_with_outputs", world["curator"], True, True)
    with engine.connect() as conn:
        # Selections are history and stay as they were.
        assert conn.execute(text("SELECT count(*) FROM release_selection")).scalar_one() == 6
        assert conn.execute(
            text("SELECT status::text FROM dataset_release ORDER BY tag")
        ).scalars().all() == ["withdrawn", "published", "draft"]


def test_the_preflight_prints_the_plan_and_writes_nothing(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _release_world(conn, published_standing=True)
    refs = world["refs"]

    ran = subprocess.run(
        [sys.executable, "scripts/check_evidence_basis.py", "--approval-preflight", "--list"],
        cwd=REPO_BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )

    # A plan that would stop the revision exits 1.
    assert ran.returncode == 1, ran.stderr
    report = json.loads(ran.stdout)
    assert report["approvals_withdrawn"] == 5
    assert report["published_release_selections"] == 1
    assert report["draft_release_selections"] == 1
    assert report["can_apply"] is False
    assert report["published_release_selection_remedies"].startswith(
        "withdraw each release; or, for a record whose evidence basis is 'calculations' and whose cited "
        "calculations are not approved, attach the missing output files"
    )
    assert report["by_record_type"]["thermo"] == {
        "review_rows": 5,
        "first_stamps": 5,
        "changed_stamps": 0,
        "approvals_withdrawn": 5,
        "approvals_withdrawn_by_basis": {"none": 5},
        "withdrawn_records_that_supersede_another": 0,
        "under_review_after_an_approval_and_not_approvable": 0,
        "review_rows_without_a_record": 0,
        "records_without_a_review_row": 0,
    }
    assert sorted(row["record_ref"] for row in report["withdrawals"]) == sorted(refs.values())
    assert report["by_record_type"]["statmech"]["first_stamps"] == 1
    assert report["by_record_type"]["statmech"]["approvals_withdrawn"] == 0
    assert {row["evidence_basis"] for row in report["withdrawals"]} == {"none"}
    assert sorted((row["release_tag"], row["release_status"], row["selection_ref"]) for row in report["release_selections"]) == [
        ("2026.1", "published", "sel_pinned"),
        ("2026.2", "draft", "sel_drafted"),
    ]
    for review in world["reviews"].values():
        assert _row(engine, review) == ("approved", None, world["curator"], True, True)
        assert _events(engine, review) == [_CREATED, _APPROVED]
    assert _version(engine) == PREVIOUS
    assert _checks(engine) == []


def _superseding_world(conn) -> dict:
    """A backed statmech, approved then deprecated, superseded by an approved statmech with no calculations.

    Also a thermo with no calculations that was approved and is back under review.
    """
    curator = _user(conn, "curator")
    entry = _methanol_entry(conn)
    old = _statmech(conn, entry, links=True, logs=True)
    new = _statmech(conn, entry, links=False)
    old_review = _review(conn, "statmech", old, "approved", by=curator)
    conn.execute(
        text("UPDATE record_review SET status = CAST('deprecated' AS record_review_status) WHERE id = :id"),
        {"id": old_review},
    )
    _event(conn, old_review, "status_change", "approved", "deprecated")
    new_review = _review(conn, "statmech", new, "approved", by=curator)
    conn.execute(
        text(
            "INSERT INTO scientific_record_supersession "
            "(record_type, superseded_record_id, superseding_record_id, reason, created_by) "
            "VALUES (CAST('statmech' AS submission_record_type), :old, :new, 'corrected', :by)"
        ),
        {"old": old, "new": new, "by": curator},
    )
    lapsed, _ = _thermo(conn, entry)
    lapsed_review = _review(conn, "thermo", lapsed, "approved", by=curator)
    conn.execute(
        text(
            "UPDATE record_review SET status = CAST('under_review' AS record_review_status), reviewed_by = NULL, "
            "reviewed_at = NULL WHERE id = :id"
        ),
        {"id": lapsed_review},
    )
    _event(conn, lapsed_review, "status_change", "approved", "under_review")
    refs = dict(conn.execute(text("SELECT id, public_ref FROM statmech WHERE id = ANY(:ids)"), {"ids": [old, new]}).all())
    return {
        "curator": curator,
        "old": old,
        "old_ref": refs[old],
        "new_ref": refs[new],
        "old_review": old_review,
        "new_review": new_review,
        "lapsed_review": lapsed_review,
    }


def test_the_preflight_names_a_withdrawn_record_and_the_record_it_superseded_which_can_be_approved_again(scratch_db):
    from sqlalchemy.orm import Session

    from app.db.models.app_user import AppUser
    from app.db.models.common import RecordReviewStatus, SubmissionRecordType
    from app.services.record_review import set_record_review_status
    from tests.services.scientific_read._backing import approve_required_sources

    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _superseding_world(conn)

    ran = subprocess.run(
        [sys.executable, "scripts/check_evidence_basis.py", "--approval-preflight", "--list"],
        cwd=REPO_BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )

    assert ran.returncode == 0, ran.stderr
    report = json.loads(ran.stdout)
    assert report["approvals_withdrawn"] == 1
    assert report["by_record_type"]["statmech"]["withdrawn_records_that_supersede_another"] == 1
    assert report["by_record_type"]["thermo"]["withdrawn_records_that_supersede_another"] == 0
    assert report["superseding_pairs"] == [
        {
            "record_type": "statmech",
            "withdrawn_record_ref": world["new_ref"],
            "superseded_record_ref": world["old_ref"],
            "superseded_review_status": "deprecated",
            "superseded_evidence_basis": "calculations_with_outputs",
        }
    ]
    # Approved once, under review now, and not approvable: counted, and left as it is.
    assert report["by_record_type"]["thermo"]["under_review_after_an_approval_and_not_approvable"] == 1
    assert report["by_record_type"]["statmech"]["under_review_after_an_approval_and_not_approvable"] == 0

    _alembic("upgrade", REVISION, env)

    assert _row(engine, world["new_review"])[:2] == ("not_reviewed", "none")
    assert _row(engine, world["old_review"])[:2] == ("deprecated", "calculations_with_outputs")
    assert _row(engine, world["lapsed_review"])[:2] == ("under_review", "none")

    # Nothing approved supersedes the old record now, so it can be approved again; the edge stays.
    # The service reads the current review columns, so the schema moves on to head first.
    _alembic("upgrade", "head", env)
    with Session(engine) as session:
        approve_required_sources(session, SubmissionRecordType.statmech, world["old"])
        set_record_review_status(
            session,
            record_type=SubmissionRecordType.statmech,
            record_id=world["old"],
            status=RecordReviewStatus.approved,
            actor=session.get(AppUser, world["curator"]),
        )
        session.commit()
    assert _row(engine, world["old_review"])[:2] == ("approved", "calculations_with_outputs")
    assert _count(engine, "scientific_record_supersession") == 1
