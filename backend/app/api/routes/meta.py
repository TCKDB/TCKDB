"""Server compatibility / metadata endpoint.

Exposes just enough information for clients to know whether they
need to upgrade before attempting a write. Deliberately does NOT
expose deployment details (DB host, CORS config, etc.) — only the
public contract every client needs.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.config import settings
from app.api.server_faults import ServerFaultRoute

router = APIRouter(route_class=ServerFaultRoute)


def _account_registration() -> str:
    """How an account can be had here: ``open`` (self-serve), ``by_request`` (a maintainer decides) or ``closed``."""
    if settings.auth_allow_open_registration:
        return "open"
    return "by_request" if settings.account_requests_enabled else "closed"


@router.get("/meta")
def get_meta() -> dict:
    """Return server identity and ``tckdb-client`` compatibility info."""
    return {
        "server": "tckdb",
        "minimum_supported_tckdb_client_version": (
            settings.min_supported_tckdb_client_version
        ),
        "enforce_tckdb_client_version_on_writes": (
            settings.enforce_tckdb_client_version_on_writes
        ),
        "account_registration": _account_registration(),
    }
