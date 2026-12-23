"""Auth service — password hashing, session + API-key token helpers.

Two auth flows live here:

- **Password + session** for humans: ``hash_password``/``verify_password``
  and ``create_session`` / ``revoke_session``.
- **API keys** for machines: ``create_api_key`` (returns plain key once)
  and ``authenticate_api_key`` which resolves a raw key to its owner.

Security rules followed:

- plain passwords and plain API keys are never stored
- revocation is effective immediately (filtered at lookup time)
- tokens are generated from :mod:`secrets` and compared via ``hmac``

Password KDF choice
-------------------

Passwords are hashed with **scrypt** (:func:`hashlib.scrypt`), a
*memory*-hard KDF. The earlier choice, PBKDF2-HMAC-SHA256, is only
*compute*-hard: an attacker with a GPU or ASIC runs thousands of cheap
SHA-256 cores in parallel, so raising the iteration count costs them
proportionally far less than it costs us. scrypt forces every guess to
allocate a large block of memory, and memory does not parallelise
cheaply — which is the property that actually blunts offline cracking.

The original PBKDF2 rationale was "stdlib-only, no new deps". That
rationale was wrong on its own terms: ``hashlib.scrypt`` is also
stdlib, so memory-hardness was available at zero dependency cost.

**argon2id was considered and rejected here.** OWASP ranks argon2id
first and scrypt second (with PBKDF2 only "if Argon2id is not
available"), but argon2id requires the ``argon2-cffi`` C extension.
scrypt delivers the property that matters — memory-hardness — from the
standard library, so the dependency buys little. Revisit if TCKDB ever
takes a compiled crypto dependency for another reason.

Old ``pbkdf2_sha256$...`` hashes still verify: the stored format is
scheme-prefixed and :func:`verify_password` dispatches on the prefix.
:func:`password_needs_rehash` plus the login route migrate each user's
stored hash the next time they authenticate successfully.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.api.config import settings
from app.db.models.account_request import AccountInvite
from app.db.models.api_key import ApiKey
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from app.db.models.user_session import UserSession

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SESSION_COOKIE_NAME = "tckdb_session"
API_KEY_HEADER = "X-API-Key"
API_KEY_PREFIX = "tck_"

# Role-based fixed (non-sliding) session TTLs. Lower-privilege accounts get
# longer windows; admin sessions are short on purpose so a stolen admin
# cookie has a small blast radius. Sessions never auto-extend on activity.
SESSION_TTL_BY_ROLE: dict[AppUserRole, timedelta] = {
    AppUserRole.user: timedelta(days=7),
    AppUserRole.curator: timedelta(days=3),
    AppUserRole.admin: timedelta(hours=12),
}

# Default TTL when a caller does not supply one — matches the user-role TTL
# and is also the longest of the three, so it is a safe upper bound for
# cookie ``max_age`` when the role is not yet known at cookie-setting time.
SESSION_TTL = SESSION_TTL_BY_ROLE[AppUserRole.user]


def session_ttl_for_role(role: AppUserRole) -> timedelta:
    """Return the fixed session TTL for *role*.

    Centralising the mapping here keeps the policy in one place: callers
    pass the resolved TTL into :func:`create_session` rather than picking
    a duration each time.
    """
    return SESSION_TTL_BY_ROLE[role]

# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------
#
# Stored values are scheme-prefixed so two KDFs can coexist while deployed
# hashes migrate:
#
#     scrypt$<n>$<r>$<p>$<salt_hex>$<digest_hex>          (current)
#     pbkdf2_sha256$<iterations>$<salt_hex>$<digest_hex>  (legacy, verify-only)
#
# Every parameter needed to reproduce a digest travels with the digest, so
# raising the cost below never invalidates hashes already in the database.
# Derived-key length is not a separate field — it is ``len(digest)``.

_SCHEME_SCRYPT = "scrypt"
_SCHEME_PBKDF2 = "pbkdf2_sha256"

# Current parameters. These are the only things to change when the cost
# needs raising: `password_needs_rehash` compares against them, and the
# login route migrates each user on their next successful sign-in.
#
# n=2^16, r=8, p=1 costs ~64 MiB and ~180 ms on the deployment host
# (Raspberry Pi 4, 8 GB) — the point where memory-hardness bites without
# making an honest login feel slow.
_SCRYPT_N = 1 << 16
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

_SALT_BYTES = 16

_PBKDF2_HASH = "sha256"

# `hashlib.scrypt` refuses to run unless `maxmem` admits the working set of
# roughly ``128 * n * r`` bytes; its default is far below that and raises
# ValueError. `maxmem` is a ceiling rather than an allocation, so the
# doubling is free headroom for the implementation's own overhead.
_MAXMEM_SLACK = 2

# Upper bounds on *stored* parameters. Nothing this module writes comes
# close; these only bound the blast radius if a stored value is ever
# corrupted or tampered with, so that verification degrades to False
# instead of trying to allocate a terabyte or spin for an hour.
_MAX_SCRYPT_MEMORY_BYTES = 512 * 1024 * 1024
_MAX_PBKDF2_ITERATIONS = 10_000_000


@dataclass(frozen=True)
class _StoredHash:
    """The parsed pieces of a stored password value."""

    scheme: str
    params: tuple[int, ...]
    salt: bytes
    digest: bytes


def _scrypt_maxmem(n: int, r: int) -> int:
    return 128 * n * r * _MAXMEM_SLACK


def _parse(stored: Optional[str]) -> Optional[_StoredHash]:
    """Split a stored value into its parts, or ``None`` if unusable.

    Never raises. Missing, truncated, over-long, non-hex and
    unknown-scheme values are all simply un-parseable.
    """
    if not stored:
        return None
    fields = stored.split("$")
    scheme = fields[0]
    if scheme == _SCHEME_SCRYPT and len(fields) == 6:
        numeric, salt_hex, digest_hex = fields[1:4], fields[4], fields[5]
    elif scheme == _SCHEME_PBKDF2 and len(fields) == 4:
        numeric, salt_hex, digest_hex = fields[1:2], fields[2], fields[3]
    else:
        return None
    try:
        params = tuple(int(value) for value in numeric)
        salt = bytes.fromhex(salt_hex)
        digest = bytes.fromhex(digest_hex)
    except ValueError:
        return None
    if not salt or not digest or any(value <= 0 for value in params):
        return None
    return _StoredHash(scheme=scheme, params=params, salt=salt, digest=digest)


def _scrypt(plain: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(
        plain.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=dklen,
        maxmem=_scrypt_maxmem(n, r),
    )


def _derive(parsed: _StoredHash, plain: str) -> Optional[bytes]:
    """Recompute the digest for *plain* under *parsed*'s own parameters.

    Returns ``None`` when the stored parameters are outside the sane
    bounds above, so a corrupted row cannot be turned into a resource
    exhaustion primitive.
    """
    dklen = len(parsed.digest)
    if parsed.scheme == _SCHEME_PBKDF2:
        (iterations,) = parsed.params
        if iterations > _MAX_PBKDF2_ITERATIONS:
            return None
        return hashlib.pbkdf2_hmac(
            _PBKDF2_HASH, plain.encode("utf-8"), parsed.salt, iterations, dklen
        )
    n, r, p = parsed.params
    if n < 2 or n & (n - 1):  # scrypt requires a power of two > 1
        return None
    if 128 * n * r > _MAX_SCRYPT_MEMORY_BYTES:
        return None
    return _scrypt(plain, parsed.salt, n, r, p, dklen)


def hash_password(plain: str) -> str:
    """Hash *plain* for storage under the current scheme and parameters."""
    if not plain:
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _scrypt(plain, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_DKLEN)
    return (
        f"{_SCHEME_SCRYPT}${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}"
        f"${salt.hex()}${digest.hex()}"
    )


#: A real, well-formed hash of a password nobody knows and nobody kept.
#:
#: Callers that have *nothing* to verify against — no such user, no
#: password set — verify against this instead of skipping the work, so
#: the rejection costs what a wrong password costs. Without it the
#: response time answers "does this username exist?" for anyone with a
#: stopwatch.
#:
#: It is generated at import by :func:`hash_password`, so it is always at
#: whatever the constants above currently say; bumping ``_SCRYPT_N``
#: moves the decoy in lockstep with no further edits. A literal baked
#: into the source would silently go stale and quietly reopen the gap
#: that this is here to close. The plaintext is a fresh 32-byte token
#: that is discarded before this module finishes loading, so no password
#: can ever match it.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def _burn_verify_time(plain: str) -> None:
    """Spend what a real verification spends, then discard the result.

    Used for stored values that cannot be verified at all: a user with
    no password set, or a hash in a format we no longer understand.
    Both would otherwise fail in microseconds while a merely-wrong
    password takes ~150 ms.
    """
    parsed = _parse(DUMMY_PASSWORD_HASH)
    if parsed is None:  # pragma: no cover - we just built it ourselves
        return
    try:
        _derive(parsed, plain)
    except (ValueError, MemoryError):  # pragma: no cover - defensive
        pass


def verify_password(plain: str, stored: Optional[str]) -> bool:
    """Return whether *plain* matches *stored*.

    Dispatches on the stored scheme prefix, so hashes written before the
    move to scrypt keep verifying. Never raises and never puts the
    password, the salt or the digest into an exception or a log line.

    Every path through this function does one KDF's worth of work, so
    which path was taken is not readable from the outside.
    """
    parsed = _parse(stored)
    if parsed is None:
        _burn_verify_time(plain)
        return False
    try:
        got = _derive(parsed, plain)
    except (ValueError, MemoryError, OverflowError):
        return False
    if got is None:
        return False
    return hmac.compare_digest(got, parsed.digest)


def password_needs_rehash(stored: Optional[str]) -> bool:
    """Whether a *successfully verified* ``stored`` should be re-hashed.

    True for anything that is not scrypt at exactly the parameters
    :func:`hash_password` emits today: the legacy PBKDF2 scheme, and
    scrypt hashes left behind by an earlier, cheaper parameter choice.
    Raising the constants above is therefore enough to start a
    migration — no logic here changes.

    False for a missing hash: there is nothing to migrate, and such an
    account cannot verify in the first place.
    """
    if not stored:
        return False
    parsed = _parse(stored)
    if parsed is None or parsed.scheme != _SCHEME_SCRYPT:
        return True
    return (
        parsed.params != (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
        or len(parsed.digest) != _SCRYPT_DKLEN
    )


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------


def _sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _generate_token(prefix: str = "") -> str:
    return f"{prefix}{secrets.token_urlsafe(32)}"


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def create_session(
    session: Session,
    user: AppUser,
    ttl: Optional[timedelta] = None,
) -> tuple[UserSession, str]:
    """Create a session for *user* and return ``(row, plain_token)``.

    The plain token is the value to set as the session cookie — it is
    not stored on the row.

    When *ttl* is omitted the role-based fixed TTL from
    :data:`SESSION_TTL_BY_ROLE` is used; sessions are never refreshed
    afterwards (see :func:`resolve_session`).
    """
    if ttl is None:
        ttl = session_ttl_for_role(user.role)
    raw = _generate_token()
    record = UserSession(
        user_id=user.id,
        token_hash=_sha256(raw),
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + ttl,
    )
    session.add(record)
    session.flush()
    return record, raw


def resolve_session(session: Session, raw_token: str) -> Optional[AppUser]:
    """Resolve a session token to its owner, or ``None`` if invalid.

    Sessions are fixed-expiry: this function intentionally never bumps
    ``expires_at``. Long-lived activity must re-authenticate when the
    role-based TTL elapses (see :data:`SESSION_TTL_BY_ROLE`).
    """
    if not raw_token:
        return None
    row = session.scalar(
        select(UserSession).where(UserSession.token_hash == _sha256(raw_token))
    )
    if row is None or row.revoked_at is not None:
        return None
    if row.expires_at <= datetime.now(timezone.utc).replace(tzinfo=None):
        return None
    user = session.get(AppUser, row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def revoke_session(session: Session, raw_token: str) -> bool:
    row = session.scalar(
        select(UserSession).where(UserSession.token_hash == _sha256(raw_token))
    )
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.flush()
    return True


def lock_account(session: Session, user_id: int) -> Optional[AppUser]:
    """Lock an account row and return it as it is now, or ``None`` if it is gone.

    Whatever changes a password or issues a session or key takes this lock before deciding, so that none of them
    acts on a password or session another has just ended. ``FOR NO KEY UPDATE``, so uploads that reference the
    account do not hold it up.
    """
    return session.get(AppUser, user_id, with_for_update={"key_share": True}, populate_existing=True)


def set_password(session: Session, user: AppUser, plain: str) -> None:
    """Replace *user*'s password. Call :func:`end_sessions` with it; API keys are separate and stay valid."""
    hashed = hash_password(plain)  # slow, so before the lock
    lock_account(session, user.id)
    user.password_hash = hashed
    session.flush()


def end_sessions(session: Session, user: AppUser) -> int:
    """Revoke every live session of *user* and return how many there were."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return session.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None), UserSession.expires_at > now)
        .values(revoked_at=now)
    ).rowcount


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


def create_api_key(
    session: Session, user: AppUser, label: Optional[str] = None
) -> tuple[ApiKey, str]:
    """Issue a new API key for *user*; return ``(row, plain_key)``.

    The plain key is only returned here — it cannot be recovered later.
    Callers must echo it to the user exactly once.
    """
    raw = _generate_token(API_KEY_PREFIX)
    record = ApiKey(
        user_id=user.id,
        key_hash=_sha256(raw),
        label=label,
    )
    session.add(record)
    session.flush()
    return record, raw


#: A key's ``last_used_at`` is rewritten at most this often. "Last used" is a
#: coarse audit field; a per-request UPDATE would turn every read into a
#: write (and a row-version churn on the hottest row of the table) for no
#: extra information. One minute keeps the value accurate to what an
#: operator can act on while cutting writes to at most one per key per minute.
API_KEY_LAST_USED_THROTTLE = timedelta(seconds=60)


def record_api_key_use(
    session_factory: Callable[[], Session],
    key_id: int,
    *,
    now: Optional[datetime] = None,
) -> bool:
    """Stamp ``api_key.last_used_at`` in its own short transaction.

    Runs on a session of its own -- never the request's -- and commits at
    once, so the stamp is kept whether or not the request's work commits, and
    the row lock the UPDATE takes lasts one statement, not one request.

    The UPDATE picks its row with ``FOR NO KEY UPDATE SKIP LOCKED``: if anything else
    holds the key row (a revocation in flight, another stamp) it is skipped
    rather than waited for, because a missed stamp costs nothing and a wait
    would queue requests on one key behind each other. The stamp is also
    throttled (:data:`API_KEY_LAST_USED_THROTTLE`).

    Returns whether a row was updated. Raises on database errors; the caller
    decides that a failed stamp must not fail the request.
    """
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    stale_before = now - API_KEY_LAST_USED_THROTTLE
    with session_factory() as session:
        result = session.execute(
            update(ApiKey)
            .where(
                ApiKey.id.in_(
                    select(ApiKey.id)
                    .where(
                        ApiKey.id == key_id,
                        or_(
                            ApiKey.last_used_at.is_(None),
                            ApiKey.last_used_at < stale_before,
                        ),
                    )
                    .with_for_update(skip_locked=True, key_share=True)
                )
            )
            .values(last_used_at=now)
        )
        session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]


def authenticate_api_key(
    session: Session,
    raw_key: str,
    *,
    on_authenticated: Optional[Callable[[int], None]],
) -> Optional[AppUser]:
    """Resolve a raw API key to its owning user, or ``None`` if invalid.

    This function only reads. Recording use is the caller's job, through
    *on_authenticated*, called with the key id once the key has been accepted
    (see :func:`record_api_key_use`).
    """
    if not raw_key:
        return None
    row = session.scalar(
        select(ApiKey).where(ApiKey.key_hash == _sha256(raw_key))
    )
    if row is None or row.revoked_at is not None:
        return None
    user = session.get(AppUser, row.user_id)
    if user is None or not user.is_active:
        return None
    if on_authenticated is not None and (
        row.last_used_at is None
        or row.last_used_at
        < datetime.now(timezone.utc).replace(tzinfo=None) - API_KEY_LAST_USED_THROTTLE
    ):
        # Checked here as well as in the UPDATE so a request inside the
        # throttle window opens no second connection at all.
        on_authenticated(row.id)
    return user


def revoke_api_key(session: Session, key: ApiKey) -> None:
    if key.revoked_at is None:
        key.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.flush()


# ---------------------------------------------------------------------------
# First-admin bootstrap
# ---------------------------------------------------------------------------


class BootstrapResult(str):
    """Outcome marker for :func:`bootstrap_user`.

    Subclasses ``str`` so the CLI can print it directly while callers can
    still ``==``-compare against the class constants.
    """

    CREATED = "created"
    PROMOTED = "promoted"
    UNCHANGED = "unchanged"


class RoleChangeRefused(ValueError):
    """Raised when bootstrap would change an existing user's role without ``force_role_change``."""


def bootstrap_user(
    session: Session,
    *,
    username: str,
    role: AppUserRole = AppUserRole.admin,
    password: Optional[str] = None,
    email: Optional[str] = None,
    full_name: Optional[str] = None,
    affiliation: Optional[str] = None,
    force_role_change: bool = False,
) -> tuple[AppUser, str]:
    """Create or update a user at the requested role, idempotently.

    Lookup is by ``username`` first, then ``email`` (when provided). If a
    matching account exists with the same role it is left as-is (only
    reactivated if disabled). When the existing role differs, the change
    is refused unless ``force_role_change=True``. When neither lookup
    matches, a new user is created at ``role`` and *password* is required.

    Returns ``(user, outcome)`` where outcome is one of
    ``BootstrapResult.{CREATED, PROMOTED, UNCHANGED}``. ``PROMOTED`` is
    used for any role change or reactivation, regardless of direction.
    Repeated calls with the same inputs settle on ``UNCHANGED``.
    """
    username = username.strip()
    if not username:
        raise ValueError("username is required")

    user = session.scalar(select(AppUser).where(AppUser.username == username))
    if user is None and email:
        user = session.scalar(select(AppUser).where(AppUser.email == email))

    if user is None:
        if not password:
            raise ValueError(
                "password is required when creating a new user"
            )
        user = AppUser(
            username=username,
            email=email,
            full_name=full_name,
            affiliation=affiliation,
            password_hash=hash_password(password),
            role=role,
            is_active=True,
        )
        session.add(user)
        session.flush()
        return user, BootstrapResult.CREATED

    outcome = BootstrapResult.UNCHANGED
    if user.role is not role:
        if not force_role_change:
            raise RoleChangeRefused(
                f"user {user.username!r} has role {user.role.value!r}; "
                f"refusing to change to {role.value!r} without force_role_change=True"
            )
        user.role = role
        outcome = BootstrapResult.PROMOTED
    if not user.is_active:
        user.is_active = True
        outcome = BootstrapResult.PROMOTED
    session.flush()
    return user, outcome


# ---------------------------------------------------------------------------
# Invite links
# ---------------------------------------------------------------------------

INVITE_PREFIX = "tckinv_"

InviteState = str  # "live" | "expired" | "redeemed" | "revoked"


class InviteRefused(Exception):
    """An invite the rules refuse: ``code`` is the stable token, ``status`` the HTTP status."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.detail = message


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def invite_state(row: AccountInvite, now: Optional[datetime] = None) -> InviteState:
    """Where an invite stands: redeemed and revoked outrank expired."""
    now = now or _utcnow_naive()
    if row.redeemed_at is not None:
        return "redeemed"
    if row.revoked_at is not None:
        return "revoked"
    return "expired" if row.expires_at <= now else "live"


def revoke_live_invite(session: Session, user: AppUser) -> bool:
    """Revoke ``user``'s unredeemed, unrevoked invite; False when there is none."""
    live = session.scalar(
        select(AccountInvite)
        .where(
            AccountInvite.user_id == user.id,
            AccountInvite.redeemed_at.is_(None),
            AccountInvite.revoked_at.is_(None),
        )
        .with_for_update()
    )
    if live is None:
        return False
    live.revoked_at = _utcnow_naive()
    session.flush()
    return True


def account_has_api_key(session: Session, user: AppUser) -> bool:
    """Whether the account holds an API key that is not revoked."""
    return (
        session.scalar(select(ApiKey.id).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None)).limit(1))
        is not None
    )


def issue_invite(
    session: Session,
    user: AppUser,
    *,
    actor: AppUser,
    account_request_id: Optional[int] = None,
) -> tuple[AccountInvite, str]:
    """Mint an invite for ``user``, revoking any live one; return ``(row, plain_token)``.

    The account row is locked first, so two issues for one account queue instead of tripping the one-live-invite
    index. The plain token is returned only here; only its SHA-256 is stored.
    """
    session.execute(select(AppUser.id).where(AppUser.id == user.id).with_for_update())
    revoke_live_invite(session, user)
    raw = _generate_token(INVITE_PREFIX)
    row = AccountInvite(
        user_id=user.id,
        account_request_id=account_request_id,
        token_hash=_sha256(raw),
        created_by=actor.id,
        expires_at=_utcnow_naive() + timedelta(hours=settings.account_invite_ttl_hours),
    )
    session.add(row)
    session.flush()
    return row, raw


def invite_for_token(session: Session, raw: str) -> Optional[AccountInvite]:
    """The invite whose token this is."""
    return session.scalar(select(AccountInvite).where(AccountInvite.token_hash == _sha256(raw)))


def check_invite(session: Session, raw: str, *, lock: bool = False) -> tuple[AccountInvite, AppUser]:
    """The live invite for ``raw`` and its account, or an :class:`InviteRefused` saying why not.

    Order: unknown or revoked, already redeemed, expired, inactive account, account already holding a password.
    With ``lock`` the account row and then the invite row are taken ``FOR UPDATE`` and re-read, in the order
    :func:`issue_invite` takes them, so a redemption and a re-issue cannot deadlock and two redemptions queue.
    """
    invite = invite_for_token(session, raw)
    if invite is None:
        raise InviteRefused("invite_invalid", 404, "This invite link is not valid.")
    user_query = select(AppUser).where(AppUser.id == invite.user_id)
    if lock:
        user = session.scalar(user_query.with_for_update().execution_options(populate_existing=True))
        invite = session.scalar(
            select(AccountInvite)
            .where(AccountInvite.id == invite.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        user = session.scalar(user_query)
    if invite is None or invite.revoked_at is not None:
        raise InviteRefused("invite_invalid", 404, "This invite link is not valid.")
    if invite.redeemed_at is not None:
        raise InviteRefused("invite_already_used", 410, "This invite link has already been used.")
    if invite.expires_at <= _utcnow_naive():
        raise InviteRefused("invite_expired", 410, "This invite link has expired.")
    if user is None or not user.is_active:
        raise InviteRefused("account_inactive", 403, "Account is inactive.")
    if user.password_hash is not None:
        raise InviteRefused("account_has_credential", 409, "This account already has a password.")
    return invite, user


def redeem_invite(session: Session, raw: str, password: str) -> AppUser:
    """Set the password of the account an unspent invite names and spend the invite, in one transaction."""
    invite, user = check_invite(session, raw, lock=True)
    user.password_hash = hash_password(password)
    invite.redeemed_at = _utcnow_naive()
    session.flush()
    return user
