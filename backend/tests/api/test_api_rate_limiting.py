"""Tests for the application-level rate limiter.

The autouse fixture in ``conftest.py`` disables the limiter for every
test; tests in this module flip it back on via the
``rate_limited_client`` fixture so each scenario can assert against
the fixed-window behavior in isolation.

Bucket coverage:

- ``login`` / ``register`` — unchanged from the original limiter.
- ``anon_read`` — anonymous public scientific reads (GET + POST search and relative-energy).
- ``auth_read`` — same routes with a credential present, plus the
  authenticated non-mutating fallback for non-public-read paths.
- ``auth_write`` — authenticated mutating routes (uploads, admin, etc.).
- ``anon_other`` — anonymous everything-else, including stray mutating
  POSTs that must not inherit the read budget.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.app import create_app
from app.api.config import settings
from app.api.deps import get_db, get_snapshot_db, get_write_db
from app.api.rate_limit import reset_rate_limit_store

# A real authenticated mutating route; the upload handler will refuse
# the bogus credential well before parsing the body, so the limiter
# decision is observable independent of the request shape.
_AUTH_WRITE_PATH = "/api/v1/uploads/conformers"

# Anonymous mutating route that is not login/register and not a
# scientific search — must land in ``anon_other``, not ``anon_read``.
_ANON_MUTATING_PATH = "/api/v1/uploads/conformers"

# Public scientific read endpoints.
_SCIENTIFIC_GET_PATH = "/api/v1/scientific/reactions/search"
_SCIENTIFIC_POST_SEARCH_PATH = "/api/v1/scientific/reactions/search"


@pytest.fixture
def rate_limited_client(db_session: Session, monkeypatch):
    """TestClient that exercises the real RateLimitMiddleware.

    Builds a fresh app — the rate-limit settings are read at request
    time so the monkeypatch on ``settings`` is enough. No auth
    override is installed so the test traffic is treated as
    anonymous unless the test supplies an ``X-API-Key`` header.
    """
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_anon_read_per_minute", 3)
    monkeypatch.setattr(settings, "rate_limit_auth_read_per_minute", 5)
    monkeypatch.setattr(settings, "rate_limit_auth_write_per_minute", 2)
    monkeypatch.setattr(settings, "rate_limit_anon_other_per_minute", 2)
    monkeypatch.setattr(settings, "rate_limit_auth_login_per_minute", 2)
    monkeypatch.setattr(settings, "rate_limit_register_per_hour", 2)
    monkeypatch.setattr(settings, "rate_limit_account_request_per_hour", 2)
    reset_rate_limit_store()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as c:
        yield c
    reset_rate_limit_store()


# ---------------------------------------------------------------------------
# Bucket: anon_read
# ---------------------------------------------------------------------------


def test_anonymous_scientific_get_uses_anon_read(rate_limited_client):
    """GET on a scientific surface from an anonymous client → anon_read."""
    for _ in range(settings.rate_limit_anon_read_per_minute):
        r = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
        assert r.status_code != 429

    blocked = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    assert blocked.status_code == 429
    body = blocked.json()
    assert body["code"] == "rate_limit_exceeded"
    assert body["bucket"] == "anon_read"
    assert body["retry_after_seconds"] >= 1
    assert blocked.headers.get("retry-after") is not None


def test_anonymous_scientific_post_search_uses_anon_read(rate_limited_client):
    """POST /scientific/.../search is a read in spirit — anon_read bucket."""
    for _ in range(settings.rate_limit_anon_read_per_minute):
        r = rate_limited_client.post(_SCIENTIFIC_POST_SEARCH_PATH, json={})
        assert r.status_code != 429

    blocked = rate_limited_client.post(_SCIENTIFIC_POST_SEARCH_PATH, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "anon_read"


# ---------------------------------------------------------------------------
# Bucket: auth_read
# ---------------------------------------------------------------------------


def test_authenticated_scientific_get_uses_auth_read(rate_limited_client):
    """X-API-Key present + scientific GET → auth_read."""
    headers = {"X-API-Key": "bogus"}
    # Drain the anonymous bucket first so we can prove the auth header
    # shifts us into a different bucket with a separate budget.
    for _ in range(settings.rate_limit_anon_read_per_minute):
        rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    blocked_anon = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    assert blocked_anon.status_code == 429

    for _ in range(settings.rate_limit_auth_read_per_minute):
        r = rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers)
        assert r.status_code != 429
    over = rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers)
    assert over.status_code == 429
    assert over.json()["bucket"] == "auth_read"


def test_authenticated_scientific_post_search_uses_auth_read(rate_limited_client):
    """Authenticated POST search lands in auth_read, not auth_write."""
    headers = {"X-API-Key": "bogus"}
    for _ in range(settings.rate_limit_auth_read_per_minute):
        r = rate_limited_client.post(
            _SCIENTIFIC_POST_SEARCH_PATH, json={}, headers=headers
        )
        assert r.status_code != 429
    over = rate_limited_client.post(
        _SCIENTIFIC_POST_SEARCH_PATH, json={}, headers=headers
    )
    assert over.status_code == 429
    assert over.json()["bucket"] == "auth_read"


def test_authenticated_non_public_non_mutating_route_uses_auth_read(
    rate_limited_client,
):
    """Locks the policy choice: authenticated GET on a non-public-read
    path falls back to ``auth_read``, not a hypothetical ``auth_other``
    and not the stricter ``auth_write``.
    """
    headers = {"X-API-Key": "bogus"}
    # /api/v1/admin/users is an authenticated admin GET — exactly the
    # kind of route the fallback decision was made for. It will return
    # 401 for the bogus key, but the limiter classification fires
    # first and surfaces in 429 once the budget is exhausted.
    path = "/api/v1/admin/users"
    for _ in range(settings.rate_limit_auth_read_per_minute):
        r = rate_limited_client.get(path, headers=headers)
        assert r.status_code != 429
    blocked = rate_limited_client.get(path, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "auth_read"


# ---------------------------------------------------------------------------
# Bucket: auth_write
# ---------------------------------------------------------------------------


def test_authenticated_mutating_route_uses_auth_write(rate_limited_client):
    """Authenticated POST upload → auth_write (the tightest auth bucket)."""
    headers = {"X-API-Key": "bogus"}
    for _ in range(settings.rate_limit_auth_write_per_minute):
        r = rate_limited_client.post(_AUTH_WRITE_PATH, json={}, headers=headers)
        assert r.status_code != 429
    blocked = rate_limited_client.post(_AUTH_WRITE_PATH, json={}, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "auth_write"


# ---------------------------------------------------------------------------
# Bucket: anon_other
# ---------------------------------------------------------------------------


def test_anonymous_mutating_route_uses_anon_other_not_anon_read(
    rate_limited_client,
):
    """An anonymous POST upload must not inherit the read budget.

    This is the load-bearing test for the route-class split: with the
    old generic ``anon`` bucket, an anonymous scraper could write at
    the read-budget rate. Now anonymous mutations live in the much
    tighter ``anon_other`` bucket.
    """
    for _ in range(settings.rate_limit_anon_other_per_minute):
        r = rate_limited_client.post(_ANON_MUTATING_PATH, json={})
        assert r.status_code != 429
    blocked = rate_limited_client.post(_ANON_MUTATING_PATH, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "anon_other"


# ---------------------------------------------------------------------------
# Identity behavior
# ---------------------------------------------------------------------------


def test_authenticated_identity_uses_credential_fingerprint(rate_limited_client):
    """Two distinct API keys → two distinct auth_read buckets."""
    # Drain key A.
    headers_a = {"X-API-Key": "alpha"}
    for _ in range(settings.rate_limit_auth_read_per_minute):
        r = rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers_a)
        assert r.status_code != 429
    blocked = rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers_a)
    assert blocked.status_code == 429

    # Key B starts fresh — proves identity is the credential, not the IP.
    headers_b = {"X-API-Key": "beta"}
    r = rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers_b)
    assert r.status_code != 429


def test_anonymous_identity_uses_client_ip(rate_limited_client):
    """All anonymous requests from the same transport peer share a bucket.

    The integration-level proof of IP keying lives in
    ``test_api_rate_limit_proxy_headers.py``; here we just verify that
    repeated anonymous hits accumulate against a single counter
    instead of one-counter-per-request.
    """
    for _ in range(settings.rate_limit_anon_read_per_minute):
        rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    blocked = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    assert blocked.status_code == 429


# ---------------------------------------------------------------------------
# Bypass behavior
# ---------------------------------------------------------------------------


def test_health_endpoint_is_not_rate_limited(rate_limited_client):
    """Operators ping /health on a loop; the limiter must let those pass."""
    for _ in range(settings.rate_limit_anon_read_per_minute + 5):
        r = rate_limited_client.get("/api/v1/health")
        assert r.status_code == 200


def test_health_lookup_uses_the_decoded_path(rate_limited_client):
    """A decoded trailing newline is not the health path, so it is limited."""
    for _ in range(settings.rate_limit_anon_other_per_minute):
        assert rate_limited_client.get("/api/v1/readyz%0A").status_code != 429
    assert rate_limited_client.get("/api/v1/readyz%0A").status_code == 429
    assert rate_limited_client.get("/api/v1/health").status_code == 200


def test_rate_limit_can_be_disabled(rate_limited_client, monkeypatch):
    """Flipping the master switch off short-circuits the middleware."""
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    reset_rate_limit_store()
    for _ in range(10):  # well over every bucket budget
        r = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
        assert r.status_code != 429


# ---------------------------------------------------------------------------
# 429 envelope
# ---------------------------------------------------------------------------


def test_429_envelope_shape(rate_limited_client):
    """The 429 body keeps its documented shape across the bucket split."""
    for _ in range(settings.rate_limit_anon_read_per_minute):
        rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    blocked = rate_limited_client.get(_SCIENTIFIC_GET_PATH)
    assert blocked.status_code == 429
    body = blocked.json()
    assert set(body.keys()) >= {
        "detail",
        "code",
        "context",
        "bucket",
        "retry_after_seconds",
    }
    assert body["code"] == "rate_limit_exceeded"
    assert body["context"] == {
        "bucket": body["bucket"],
        "retry_after_seconds": body["retry_after_seconds"],
    }
    assert isinstance(body["retry_after_seconds"], int)
    assert blocked.headers.get("retry-after") == str(body["retry_after_seconds"])
    # Operators correlate 429s back to the access log via X-Request-ID;
    # the request-ID middleware sits outside the rate-limit middleware
    # so the header must survive a limiter rejection.
    assert blocked.headers.get("X-Request-ID")


# ---------------------------------------------------------------------------
# CORS wraps the limiter
# ---------------------------------------------------------------------------

_ALLOWED_ORIGIN = "https://app.tckdb.org"
_PREFLIGHT_HEADERS = {"Origin": _ALLOWED_ORIGIN, "Access-Control-Request-Method": "POST"}


@pytest.fixture
def cors_rate_limited_client(monkeypatch, request):
    """The rate-limited client, built with one CORS origin allowed."""
    monkeypatch.setattr(settings, "cors_allow_origins", [_ALLOWED_ORIGIN])
    return request.getfixturevalue("rate_limited_client")


def test_a_cross_origin_429_carries_cors_headers_and_exposes_retry_after(cors_rate_limited_client):
    """A browser on an allowed origin can read the 429 and its Retry-After."""
    headers = {"Origin": _ALLOWED_ORIGIN}
    for _ in range(settings.rate_limit_anon_read_per_minute):
        cors_rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers)
    blocked = cors_rate_limited_client.get(_SCIENTIFIC_GET_PATH, headers=headers)
    assert blocked.status_code == 429
    assert blocked.headers.get("access-control-allow-origin") == _ALLOWED_ORIGIN
    exposed = {h.strip().lower() for h in blocked.headers.get("access-control-expose-headers", "").split(",")}
    assert "retry-after" in exposed
    assert blocked.headers.get("retry-after") is not None


def test_a_preflight_is_answered_when_the_budget_is_spent(cors_rate_limited_client):
    """A drained anonymous budget does not turn a preflight into a 429."""
    for _ in range(settings.rate_limit_anon_other_per_minute):
        cors_rate_limited_client.post(_ANON_MUTATING_PATH, json={})
    assert cors_rate_limited_client.post(_ANON_MUTATING_PATH, json={}).status_code == 429
    r = cors_rate_limited_client.options(_ANON_MUTATING_PATH, headers=_PREFLIGHT_HEADERS)
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == _ALLOWED_ORIGIN


def test_preflights_do_not_spend_the_anonymous_budget(cors_rate_limited_client):
    """Preflights are answered by CORS before the limiter counts them."""
    for _ in range(settings.rate_limit_anon_other_per_minute + 1):
        cors_rate_limited_client.options(_ANON_MUTATING_PATH, headers=_PREFLIGHT_HEADERS)
    r = cors_rate_limited_client.post(_ANON_MUTATING_PATH, json={})
    assert r.status_code != 429


def test_options_without_cors_still_counts_when_cors_is_off(rate_limited_client):
    """With no CORS origins configured an OPTIONS request spends the anonymous budget as before."""
    assert not settings.cors_allow_origins
    for _ in range(settings.rate_limit_anon_other_per_minute):
        rate_limited_client.options(_ANON_MUTATING_PATH)
    blocked = rate_limited_client.post(_ANON_MUTATING_PATH, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "anon_other"


# ---------------------------------------------------------------------------
# Default budgets (no monkeypatch)
# ---------------------------------------------------------------------------


def test_default_budgets_match_spec():
    """Lock the documented defaults so a config drift fails loudly."""
    fresh = settings.__class__()  # bypass any test monkeypatches
    assert fresh.rate_limit_anon_read_per_minute == 60
    assert fresh.rate_limit_auth_read_per_minute == 300
    assert fresh.rate_limit_auth_write_per_minute == 30
    assert fresh.rate_limit_anon_other_per_minute == 20
    assert fresh.rate_limit_auth_login_per_minute == 10
    assert fresh.rate_limit_register_per_hour == 10
    assert fresh.rate_limit_account_request_per_hour == 5


# ---------------------------------------------------------------------------
# Read-only conformer relative-energy POSTs
# ---------------------------------------------------------------------------

_REL_BASE = "/api/v1/scientific/species-entries/se_abc123/conformers/relative-energies"
_REL_READ_PATHS = [_REL_BASE, _REL_BASE + "/compare"]
_REL_MANIFEST_PATHS = [_REL_BASE + "/manifest", _REL_BASE + "/compare/manifest"]


def _bucket(method: str, path: str, *, api_key: str | None = None, query: bytes = b"") -> str:
    from starlette.requests import Request

    from app.api.rate_limit import _classify

    headers = [(b"x-api-key", api_key.encode())] if api_key else []
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": query,
        "headers": headers,
        "client": ("203.0.113.9", 1234),
    }
    return _classify(Request(scope))[0]


@pytest.mark.parametrize("path", _REL_READ_PATHS)
def test_anonymous_relative_energy_post_uses_anon_read(path):
    assert _bucket("POST", path) == "anon_read"
    assert _bucket("POST", path, query=b"x=1") == "anon_read"


@pytest.mark.parametrize("path", _REL_READ_PATHS)
def test_authenticated_relative_energy_post_uses_auth_read(path):
    assert _bucket("POST", path, api_key="k") == "auth_read"


@pytest.mark.parametrize("path", _REL_MANIFEST_PATHS)
def test_relative_energy_manifest_posts_are_not_reads(path):
    assert _bucket("POST", path) == "anon_other"
    assert _bucket("POST", path, api_key="k") == "auth_write"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/scientific/networks/search?x/kinetics/export-selected",
        "/api/v1/scientific/species-entries/search?x/conformers/select",
        "/api/v1/scientific/species-entries/search#x/conformers/select",
        "/api/v1/scientific/species-entries/se_abc/conformers/relative-energies?x/manifest",
        "/api/v1/scientific/species-entries/se_abc/conformers/relative-energies#x/manifest",
    ],
)
def test_decoded_query_or_fragment_chars_cannot_shorten_the_path(path):
    """A decoded %3F / %23 in the path stays part of the path being classified."""
    assert _bucket("POST", path) == "anon_other"


def test_real_search_paths_stay_reads():
    assert _bucket("POST", "/api/v1/scientific/reactions/search") == "anon_read"
    assert _bucket("POST", "/api/v1/scientific/kinetics/search", api_key="k") == "auth_read"
    assert _bucket("POST", "/api/v1/scientific/thermo/search", query=b"a=1") == "anon_read"


def test_other_scientific_post_stays_anon_other():
    assert _bucket("POST", "/api/v1/scientific/species-entries/se_abc123/calculations/select") == "anon_other"
    assert _bucket("POST", "/api/v1/scientific/species-entries/se_abc123/anything") == "anon_other"


@pytest.mark.parametrize(
    "path",
    [
        _REL_BASE + "\n",
        _REL_BASE + "/extra",
        _REL_BASE + "/compare/extra",
        _REL_BASE + "/manifest/extra",
        _REL_BASE + "/",
        _REL_BASE + "/compare/",
        "/api/v1/scientific/species-entries/se_abc/x/conformers/relative-energies",
        "/api/v1/scientific/species-entries/se_abc/../x/conformers/relative-energies",
        "/api/v1/scientific/species-entries/%2e%2e/conformers/relative-energies",
        "/api/v1/scientific/species-entries/a%2Fb/conformers/relative-energies",
        "/api/v1/scientific/species-entries//conformers/relative-energies",
        "/api/v2/scientific/species-entries/se_abc/conformers/relative-energies",
        "/api/v1/other/species-entries/se_abc/conformers/relative-energies",
        "/api/v1/scientific/species-entries/se_abc/conformers/relative-energies-x",
        "/api/v1/scientific/species-entries/se_abc/conformers/Relative-Energies",
        "/api/v1/scientific/species-entries/spe;x/conformers/relative-energies",
        "/api/v1/scientific/species-entries/spe-x/conformers/relative-energies",
        "/api/v1/scientific/species-entries/s\u0435_abc/conformers/relative-energies",
        "/api/v1/scientific/species-entries/" + "a" * 65 + "/conformers/relative-energies",
    ],
)
def test_relative_energy_near_misses_stay_anon_other(path):
    assert _bucket("POST", path) == "anon_other"


def test_relative_energy_post_is_counted_through_the_middleware(rate_limited_client, db_session, monkeypatch):
    """Full stack: the read path spends anon_read; a manifest path spends anon_other."""
    rate_limited_client.app.dependency_overrides[get_snapshot_db] = lambda: db_session
    monkeypatch.setattr(settings, "rate_limit_anon_read_per_minute", 1)
    monkeypatch.setattr(settings, "rate_limit_anon_other_per_minute", 1)
    rate_limited_client.post(_REL_BASE, json={})
    blocked = rate_limited_client.post(_REL_BASE, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "anon_read"

    rate_limited_client.post(_REL_BASE + "/manifest", json={})
    blocked = rate_limited_client.post(_REL_BASE + "/manifest", json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "anon_other"


# ---------------------------------------------------------------------------
# Bucket: account_request, and the invite paths in login
# ---------------------------------------------------------------------------

_ACCOUNT_REQUEST_PATH = "/api/v1/account-requests"


def test_account_request_bucket_limits_the_third_post(rate_limited_client):
    for _ in range(settings.rate_limit_account_request_per_hour):
        assert rate_limited_client.post(_ACCOUNT_REQUEST_PATH, json={}).status_code != 429
    blocked = rate_limited_client.post(_ACCOUNT_REQUEST_PATH, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "account_request"


def test_a_session_cookie_does_not_move_the_form_to_another_bucket(rate_limited_client):
    rate_limited_client.cookies.set("tckdb_session", "x" * 30)
    for _ in range(settings.rate_limit_account_request_per_hour):
        rate_limited_client.post(_ACCOUNT_REQUEST_PATH, json={})
    blocked = rate_limited_client.post(_ACCOUNT_REQUEST_PATH, json={})
    assert blocked.status_code == 429
    assert blocked.json()["bucket"] == "account_request"


def test_the_account_request_bucket_is_separate_from_register(rate_limited_client):
    for _ in range(settings.rate_limit_account_request_per_hour):
        rate_limited_client.post(_ACCOUNT_REQUEST_PATH, json={})
    assert rate_limited_client.post("/api/v1/auth/register", json={}).status_code != 429


@pytest.mark.parametrize("path", ["/api/v1/auth/invites/inspect", "/api/v1/auth/invites/redeem", "/api/v1/auth/password"])
def test_password_and_invite_paths_are_in_the_login_bucket(path):
    assert _bucket("POST", path) == "login"


def test_only_the_post_to_the_form_is_in_the_account_request_bucket():
    assert _bucket("POST", _ACCOUNT_REQUEST_PATH) == "account_request"
    assert _bucket("GET", _ACCOUNT_REQUEST_PATH) != "account_request"
    assert _bucket("POST", _ACCOUNT_REQUEST_PATH + "/extra") != "account_request"
