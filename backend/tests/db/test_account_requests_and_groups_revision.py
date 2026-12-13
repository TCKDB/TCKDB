"""The account-request and contributor-group revision: tables, constraint names, deferrable keys and the round trip."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import current_head, script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "e4a7c1d9b358"
PREVIOUS = "c2e8a5d7f419"

TABLES = ("contributor_group", "contributor_group_membership", "account_request", "account_invite")
ENUMS = (
    "account_request_status",
    "contributor_group_status",
    "account_request_group_outcome",
    "group_membership_end",
)

CHECKS = {
    "ck_contributor_group_merged_iff_target",
    "ck_contributor_group_not_merged_into_itself",
    "ck_contributor_group_name_not_blank",
    "ck_contributor_group_membership_ended_together",
    "ck_account_request_one_group_choice",
    "ck_account_request_pending_has_email",
    "ck_account_request_approved_iff_created_user",
    "ck_account_request_pending_iff_undecided",
    "ck_account_request_message_length",
    "ck_account_invite_not_redeemed_and_revoked",
}

#: index name -> (unique, predicate fragment or None)
INDEXES = {
    "uq_contributor_group_lower_name": (True, None),
    "ix_contributor_group_merged_into_group_id": (False, None),
    "ix_contributor_group_public_ref": (True, None),
    "uq_contributor_group_membership_live": (True, "ended_at IS NULL"),
    "ix_contributor_group_membership_live_user_id": (False, "ended_at IS NULL"),
    "ix_contributor_group_membership_live_group_id": (False, "ended_at IS NULL"),
    "uq_account_request_pending_lower_email": (True, "pending"),
    "ix_account_request_status_created_at": (False, None),
    "ix_account_request_lower_email": (False, None),
    "ix_account_request_orcid": (False, None),
    "ix_account_request_public_ref": (True, None),
    "uq_account_invite_live_user_id": (True, "redeemed_at IS NULL"),
}


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _names(engine, sql: str) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(text(sql)).scalars())


def test_the_revision_sits_on_the_previous_head_and_is_the_only_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS
    assert script_directory().get_heads() == [REVISION]
    assert current_head() == REVISION


def test_upgrade_creates_the_tables_enums_checks_and_indexes(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert not set(TABLES) & _names(engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")

    _alembic("upgrade", REVISION, env)

    assert set(TABLES) <= _names(engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert set(ENUMS) <= _names(engine, "SELECT typname FROM pg_type")
    assert CHECKS <= _names(engine, "SELECT conname FROM pg_constraint WHERE contype = 'c'")
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.relname, i.indisunique, pg_get_expr(i.indpred, i.indrelid) "
                "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = ANY(:names)"
            ),
            {"names": list(INDEXES)},
        ).all()
    live = {name: (unique, predicate) for name, unique, predicate in rows}
    assert set(live) == set(INDEXES)
    for name, (unique, fragment) in INDEXES.items():
        assert live[name][0] is unique, name
        if fragment is None:
            assert live[name][1] is None, name
        else:
            assert fragment in (live[name][1] or ""), name


def test_every_foreign_key_is_deferrable_initially_immediate(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conrelid::regclass::text, conname, condeferrable, condeferred FROM pg_constraint "
                "WHERE contype = 'f' AND conrelid::regclass::text = ANY(:tables)"
            ),
            {"tables": list(TABLES)},
        ).all()
    assert len(rows) >= 12, rows
    assert {name for _t, name, _d, _x in rows} >= {
        "fk_contributor_group_merged_into_group_id_contributor_group",
        "fk_contributor_group_membership_user_id_app_user",
        "fk_account_request_created_user_id_app_user",
        "fk_account_invite_user_id_app_user",
    }
    assert all(deferrable and not deferred for _t, _n, deferrable, deferred in rows), rows


def test_app_user_is_unchanged(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    sql = "SELECT column_name FROM information_schema.columns WHERE table_name = 'app_user' ORDER BY ordinal_position"
    before = _names(engine, sql)
    _alembic("upgrade", REVISION, env)
    assert _names(engine, sql) == before


def test_the_downgrade_removes_the_tables_and_enums_and_the_upgrade_runs_again(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)

    _alembic("downgrade", PREVIOUS, env)

    assert not set(TABLES) & _names(engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert not set(ENUMS) & _names(engine, "SELECT typname FROM pg_type")

    _alembic("upgrade", REVISION, env)
    assert set(TABLES) <= _names(engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")


# ---------------------------------------------------------------------------
# Constraint behaviour on a database at head
# ---------------------------------------------------------------------------


@pytest.fixture
def at_head(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'admin') RETURNING id")).scalar_one()
    return engine, user


_ref_counter = iter(range(10_000))


def _group(conn, name: str, *, status: str = "active", merged_into: int | None = None) -> int:
    return conn.execute(
        text(
            "INSERT INTO contributor_group (public_ref, name, status, merged_into_group_id) "
            "VALUES (:ref, :name, :status, :merged) RETURNING id"
        ),
        {"ref": f"grp_{next(_ref_counter)}", "name": name, "status": status, "merged": merged_into},
    ).scalar_one()


def _refused(engine, sql: str, params: dict, match: str) -> None:
    with pytest.raises(DBAPIError, match=match):
        with engine.begin() as conn:
            conn.execute(text(sql), params)


def test_a_case_variant_group_name_violates_the_unique_index(at_head):
    engine, _user = at_head
    with engine.begin() as conn:
        _group(conn, "Dana Lab")
    with pytest.raises(DBAPIError) as caught:
        with engine.begin() as conn:
            _group(conn, "dana lab")
    assert caught.value.orig.diag.constraint_name == "uq_contributor_group_lower_name"


def test_group_checks_refuse_a_merge_without_a_target_a_self_merge_and_a_blank_name(at_head):
    engine, _user = at_head
    with engine.begin() as conn:
        target = _group(conn, "Target")
        merged = _group(conn, "Merged", status="merged", merged_into=target)
    with pytest.raises(DBAPIError, match="merged_iff_target"):
        with engine.begin() as conn:
            _group(conn, "Orphan", status="merged")
    with pytest.raises(DBAPIError, match="merged_iff_target"):
        with engine.begin() as conn:
            _group(conn, "Stray", merged_into=target)
    _refused(
        engine, "UPDATE contributor_group SET status = 'merged', merged_into_group_id = id WHERE id = :id",
        {"id": merged}, "not_merged_into_itself",
    )
    with pytest.raises(DBAPIError, match="name_not_blank"):
        with engine.begin() as conn:
            _group(conn, "   ")


def test_membership_checks_and_the_live_unique_index(at_head):
    engine, user = at_head
    with engine.begin() as conn:
        group = _group(conn, "G")
        conn.execute(
            text("INSERT INTO contributor_group_membership (user_id, group_id) VALUES (:u, :g)"), {"u": user, "g": group}
        )
    _refused(
        engine, "INSERT INTO contributor_group_membership (user_id, group_id) VALUES (:u, :g)",
        {"u": user, "g": group}, "uq_contributor_group_membership_live",
    )
    for ended_at, reason, by in (
        ("now()", "NULL", "NULL"),
        ("now()", "'removed'", "NULL"),
        ("NULL", "'removed'", "NULL"),
        ("NULL", "NULL", ":u"),
    ):
        _refused(
            engine,
            f"INSERT INTO contributor_group_membership (user_id, group_id, ended_at, end_reason, ended_by) "
            f"VALUES (:u, :g, {ended_at}, {reason}, {by})",
            {"u": user, "g": group},
            "ended_together",
        )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO contributor_group_membership (user_id, group_id, ended_at, end_reason, ended_by) "
                "VALUES (:u, :g, now(), 'removed', :u)"
            ),
            {"u": user, "g": group},
        )


_REQUEST = (
    "INSERT INTO account_request (public_ref, status, email, orcid, proposed_group_name, requested_group_id, "
    "decided_at, created_user_id, message) VALUES (:ref, {status}, {email}, {orcid}, {proposed}, {group}, {decided}, "
    "{created}, {message})"
)


def _request(engine, ref: str, *, status="'pending'", email="'a@example.org'", orcid="NULL", proposed="'New'",
             group="NULL", decided="NULL", created="NULL", message="NULL", match: str | None = None) -> None:
    sql = _REQUEST.format(
        status=status, email=email, orcid=orcid, proposed=proposed, group=group, decided=decided, created=created,
        message=message,
    )
    if match is None:
        with engine.begin() as conn:
            conn.execute(text(sql), {"ref": ref})
    else:
        _refused(engine, sql, {"ref": ref}, match)


def test_request_checks(at_head):
    engine, user = at_head
    with engine.begin() as conn:
        group = _group(conn, "G")
    _request(engine, "areq_ok")
    # Exactly one of the group choice.
    _request(engine, "areq_none", email="'n@example.org'", proposed="NULL", match="one_group_choice")
    _request(engine, "areq_both", email="'b@example.org'", group=str(group), match="one_group_choice")
    # A pending request holds an email.
    _request(engine, "areq_noemail", email="NULL", match="pending_has_email")
    # Approved exactly when a user was created.
    _request(
        engine, "areq_appr", status="'approved'", email="NULL", decided="now()", match="approved_iff_created_user"
    )
    _request(engine, "areq_created", email="'c@example.org'", created=str(user), match="approved_iff_created_user")
    # Pending exactly when undecided.
    _request(engine, "areq_dec", status="'declined'", email="NULL", decided="NULL", match="pending_iff_undecided")
    _request(engine, "areq_decpend", email="'d@example.org'", decided="now()", match="pending_iff_undecided")
    # The message cap.
    _request(engine, "areq_long", email="'l@example.org'", message="repeat('x', 2001)", match="message_length")
    # A decided request may lose its personal fields.
    _request(engine, "areq_declined", status="'declined'", email="NULL", decided="now()")


def test_one_pending_request_per_email_ignoring_case_and_orcid_is_not_unique(at_head):
    engine, _user = at_head
    _request(engine, "areq_1", email="'Who@Example.org'", orcid="'0000-0002-1825-0097'")
    with pytest.raises(DBAPIError) as caught:
        _request(engine, "areq_2", email="'who@example.ORG'")
    assert caught.value.orig.diag.constraint_name == "uq_account_request_pending_lower_email"
    # The same ORCID on a second pending request is allowed: it is a claim, not a proof.
    _request(engine, "areq_3", email="'other@example.org'", orcid="'0000-0002-1825-0097'")
    # A decided request does not hold the email.
    _request(engine, "areq_4", status="'declined'", email="'who@example.org'", decided="now()")


def test_invite_checks_and_one_live_invite_per_account(at_head):
    engine, user = at_head
    insert = (
        "INSERT INTO account_invite (user_id, token_hash, created_by, expires_at, redeemed_at, revoked_at) "
        "VALUES (:u, :hash, :u, now() + interval '1 day', {redeemed}, {revoked})"
    )
    with engine.begin() as conn:
        conn.execute(text(insert.format(redeemed="NULL", revoked="NULL")), {"u": user, "hash": "a" * 64})
    _refused(engine, insert.format(redeemed="NULL", revoked="NULL"), {"u": user, "hash": "b" * 64},
             "uq_account_invite_live_user_id")
    _refused(engine, insert.format(redeemed="now()", revoked="now()"), {"u": user, "hash": "c" * 64},
             "not_redeemed_and_revoked")
    _refused(engine, insert.format(redeemed="now()", revoked="NULL"), {"u": user, "hash": "a" * 64},
             "uq_account_invite_token_hash")
    with engine.begin() as conn:
        conn.execute(text(insert.format(redeemed="now()", revoked="NULL")), {"u": user, "hash": "d" * 64})
