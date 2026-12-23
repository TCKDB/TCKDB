"""``scripts/reset_password.py`` sets a lost password, ends sessions and refuses clearly."""

from __future__ import annotations

import contextlib
import io

import pytest

from app.db.models.app_user import AppUser
from app.services.auth import (
    authenticate_api_key,
    create_api_key,
    create_session,
    hash_password,
    resolve_session,
    verify_password,
)
from scripts import reset_password as cli

NEW = "a-new-password"


@pytest.fixture
def user(db_session) -> AppUser:
    row = AppUser(username="reset-me", password_hash=hash_password("the-lost-one"), is_active=True)
    db_session.add(row)
    db_session.flush()
    return row


@pytest.fixture
def run(db_session, monkeypatch, capsys):
    """Run the command on the test's own session, with the password piped in."""

    class _Shared:
        def __init__(self, engine) -> None:
            pass

        def __enter__(self):
            return db_session

        def __exit__(self, *exc) -> bool:
            return False

    monkeypatch.setattr(cli, "Session", _Shared)
    monkeypatch.setattr(db_session, "rollback", lambda: None)
    monkeypatch.setattr(db_session, "begin", contextlib.nullcontext)

    def _run(*args: str, password: str = NEW) -> tuple[int, str, str]:
        monkeypatch.setattr(cli.sys, "stdin", io.StringIO(password + "\n"))
        code = cli.main(list(args))
        db_session.expire_all()
        out = capsys.readouterr()
        assert password not in out.out + out.err
        return code, out.out, out.err

    return _run


def test_reset_sets_the_password_and_ends_sessions(run, db_session, user):
    _, token = create_session(db_session, user)
    _, key = create_api_key(db_session, user)
    code, out, _ = run("--username", "reset-me")
    assert code == 0
    assert verify_password(NEW, user.password_hash)
    assert resolve_session(db_session, token) is None
    assert authenticate_api_key(db_session, key, on_authenticated=None) is not None
    assert "sessions ended: 1; API keys revoked: 0" in out


def test_reset_can_revoke_api_keys(run, db_session, user):
    _, key = create_api_key(db_session, user)
    assert "API keys revoked: 1" in run("--username", "reset-me", "--revoke-api-keys")[1]
    assert authenticate_api_key(db_session, key, on_authenticated=None) is None


def test_reset_says_when_the_account_is_disabled(run, db_session, user):
    user.is_active = False
    db_session.flush()
    assert "disabled" in run("--username", "reset-me")[1]


def test_an_unknown_username_exits_2(run):
    code, _, err = run("--username", "nobody")
    assert code == 2
    assert "nobody" in err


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
