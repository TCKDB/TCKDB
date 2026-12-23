"""Set a new password for an existing TCKDB account.

For an account whose password is lost. Every session of the account ends;
its API keys keep working unless ``--revoke-api-keys`` is given.

The password is asked for twice and never shown. When standard input is not
a terminal, its first line is the password.

Usage::

    python scripts/reset_password.py --username alice

On a self-hosted stack, run ``./tckdb reset-password alice`` instead.

Exit codes: 0 done, 2 refused (no such account, or an unusable password).
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# E402: `app` is importable only after the sys.path line above.
from app.api.config import settings  # noqa: E402
from app.db.models.api_key import ApiKey  # noqa: E402
from app.db.models.app_user import AppUser  # noqa: E402
from app.services.auth import end_sessions, revoke_api_key, set_password  # noqa: E402

#: The bounds ``POST /auth/password`` puts on a new password.
MIN_LENGTH = 8
MAX_LENGTH = 1024


class ResetRefused(ValueError):
    """The reset cannot be done; the message is for the operator."""


def read_password() -> str:
    """Ask twice on a terminal, else take the first line of standard input."""
    if sys.stdin.isatty():
        password = getpass.getpass("New password: ")
        if getpass.getpass("Repeat it: ") != password:
            raise ResetRefused("the two passwords differ")
    else:
        password = sys.stdin.readline().rstrip("\r\n")
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise ResetRefused(f"a password has {MIN_LENGTH} to {MAX_LENGTH} characters")
    return password


def find_account(session: Session, username: str) -> AppUser:
    user = session.scalar(select(AppUser).where(AppUser.username == username.strip()))
    if user is None:
        raise ResetRefused(f"no account has the username {username.strip()!r}")
    return user


def revoke_keys(session: Session, user: AppUser) -> int:
    """Revoke every live API key of the account and return how many there were."""
    keys = session.scalars(select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))).all()
    for key in keys:
        revoke_api_key(session, key)
    return len(keys)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--username", required=True)
    parser.add_argument("--revoke-api-keys", action="store_true", help="Also revoke every API key of the account.")
    args = parser.parse_args(argv)

    engine = create_engine(settings.database_url, hide_parameters=True)
    try:
        with Session(engine) as session:
            find_account(session, args.username)  # refuse a wrong username before asking for a password
            session.rollback()
            password = read_password()
            with session.begin():
                user = find_account(session, args.username)
                set_password(session, user, password)
                ended = end_sessions(session, user)
                revoked = revoke_keys(session, user) if args.revoke_api_keys else 0
                disabled = not user.is_active
        print(f"done: {args.username.strip()} has a new password; sessions ended: {ended}; API keys revoked: {revoked}")
        if disabled:
            print("note: this account is disabled, so it still cannot sign in")
    except ResetRefused as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
