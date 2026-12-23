"""``scripts/reset_password.py`` sets a lost password, ends sessions and refuses clearly."""

from __future__ import annotations

import io

import pytest
from scripts import reset_password as cli

from app.db.models.app_user import AppUser
from app.services.auth import (
    authenticate_api_key,
    create_api_key,
    create_session,
    hash_password,
    resolve_session,
    verify_password,
)

NEW = "a-new-password"


@pytest.fixture
def user(db_session) -> AppUser:
    row = AppUser(username="reset-me", password_hash=hash_password("the-lost-one"), is_active=True)
    db_session.add(row)
    db_session.flush()
    return row


def test_reset_sets_the_password_and_ends_sessions(db_session, user):
    _, token = create_session(db_session, user)
    _, key = create_api_key(db_session, user)
    line = cli.reset(db_session, "reset-me", NEW)
    db_session.expire_all()
    assert verify_password(NEW, user.password_hash)
    assert resolve_session(db_session, token) is None
    assert authenticate_api_key(db_session, key, on_authenticated=None) is not None
    assert "sessions ended: 1; API keys revoked: 0" in line
    assert NEW not in line


def test_reset_can_revoke_api_keys(db_session, user):
    _, key = create_api_key(db_session, user)
    assert "API keys revoked: 1" in cli.reset(db_session, "reset-me", NEW, revoke_keys=True)
    assert authenticate_api_key(db_session, key, on_authenticated=None) is None


def test_reset_says_when_the_account_is_disabled(db_session, user):
    user.is_active = False
    assert "disabled" in cli.reset(db_session, "reset-me", NEW)


def test_an_unknown_username_is_refused(db_session):
    with pytest.raises(cli.ResetRefused, match="nobody"):
        cli.reset(db_session, "nobody", NEW)


@pytest.mark.parametrize("typed", ["", "short\n", "x" * 1025])
def test_a_piped_password_out_of_bounds_is_refused(monkeypatch, typed):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(typed))
    with pytest.raises(cli.ResetRefused, match="8 to 1024"):
        cli.read_password()


def test_a_piped_password_is_its_first_line(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(f"{NEW}\nignored\n"))
    assert cli.read_password() == NEW


def test_two_different_typed_passwords_are_refused(monkeypatch):
    class _Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    answers = iter([NEW, NEW + "x"])
    monkeypatch.setattr(cli.sys, "stdin", _Terminal())
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(answers))
    with pytest.raises(cli.ResetRefused, match="differ"):
        cli.read_password()


def test_main_exits_2_and_asks_for_nothing_when_the_account_is_unknown(monkeypatch, capsys):
    def _refuse(session, username):
        raise cli.ResetRefused("no account has the username 'x'")

    monkeypatch.setattr(cli, "find_account", _refuse)
    monkeypatch.setattr(cli, "read_password", lambda: pytest.fail("asked for a password"))
    assert cli.main(["--username", "x"]) == 2
    assert "error: no account" in capsys.readouterr().err
