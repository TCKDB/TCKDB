"""Thin synchronous HTTP wrapper for the TCKDB read API.

Why this wrapper instead of ``tckdb-client``?

- ``tckdb-client``'s ``health()`` calls ``{base_url}/health``. When the
  configured ``base_url`` is ``http://host/api/v1`` (the documented
  client default) that resolves to ``http://host/api/v1/health``, which
  does not exist — health is root-mounted at ``http://host/health``.
- The MCP covers a broad scientific read/query surface. A small local
  wrapper keeps route, include-token, and artifact-safety policy explicit
  while the generated client catches up.

``tckdb-client`` is still the preferred transport long-term. Revisit when it
supports root-relative paths and/or a POST species search.
"""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse, urlunparse

import httpx

from .errors import MCPToolError, map_http_status, map_httpx_exception

API_KEY_HEADER = "X-API-Key"


class TCKDBHttpClient:
    """Synchronous HTTP client for the read-only MCP integration.

    Parameters
    ----------
    base_url:
        Full API root, including the ``/api/vX`` segment (e.g.
        ``http://127.0.0.1:8010/api/v1``). Trailing slashes are stripped.
    api_key:
        Optional ``X-API-Key`` value. ``None`` runs anonymous (the
        scientific endpoints are public-read).
    timeout_seconds:
        Per-request timeout for both connect and read.
    transport:
        Optional ``httpx`` transport. Tests pass ``httpx.MockTransport``;
        production callers leave this unset.
    extra_headers:
        Further request headers, for a caller that forwards something of its
        own (the HTTP server sends the client address this way). They never
        replace ``X-API-Key``, which comes only from ``api_key``.
    http:
        A shared ``httpx.Client`` to send through. The caller owns it:
        :meth:`close` leaves it open. The HTTP server builds one connection
        pool and a client per request around it.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        timeout_seconds: float,
        *,
        transport: httpx.BaseTransport | None = None,
        extra_headers: Mapping[str, str] | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("base_url must not be empty")
        self._base_url = base_url.rstrip("/")
        self._root_url = _strip_api_prefix(self._base_url)
        self._api_key = api_key
        self._extra_headers = dict(extra_headers or {})
        self._owns_client = http is None
        self._client = (
            http
            if http is not None
            else httpx.Client(timeout=timeout_seconds, transport=transport)
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "TCKDBHttpClient":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # URL construction
    # ------------------------------------------------------------------

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def root_url(self) -> str:
        return self._root_url

    def health_url(self) -> str:
        """``GET /health`` lives at the server root, not under ``/api/v1``."""
        return f"{self._root_url}/health"

    def scientific_url(self, path: str) -> str:
        """Build a URL under the configured ``/api/vN`` prefix."""
        if not path.startswith("/"):
            path = "/" + path
        return f"{self._base_url}{path}"

    # ------------------------------------------------------------------
    # Request methods
    # ------------------------------------------------------------------

    def get(
        self, url: str, *, params: Mapping[str, Any] | None = None
    ) -> Any:
        """GET ``url``. ``params`` are passed through to ``httpx``.

        ``None`` values are dropped, ``bool`` values are serialized as
        ``"true"`` / ``"false"`` (matching the backend's expectations),
        and empty lists are dropped (semantically equivalent to omitting
        the parameter). List values produce repeated query parameters
        (``?include=a&include=b``).
        """
        return self._request("GET", url, params=_clean_params(params))

    def post_json(
        self,
        url: str,
        body: Mapping[str, Any],
        *,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        """POST ``body`` as JSON. ``params`` is for the few routes whose query string carries a
        read-contract knob (``profile``) rather than a search field; ``None`` values are dropped."""
        return self._request("POST", url, json=dict(body), params=_clean_params(params))

    def _request(
        self,
        method: str,
        url: str,
        *,
        json: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        try:
            response = self._client.request(
                method,
                url,
                headers=self._headers(),
                json=json,
                params=params if params else None,
            )
        except httpx.HTTPError as exc:
            raise map_httpx_exception(exc) from exc

        parsed: Any
        try:
            parsed = response.json()
        except ValueError:
            parsed = None

        if response.is_success:
            return parsed if parsed is not None else {}

        detail, code, context = _extract_error(parsed, response.status_code)
        raise map_http_status(
            response.status_code, detail, code=code, context=context
        )

    def _headers(self) -> dict[str, str]:
        headers = {
            name: value
            for name, value in self._extra_headers.items()
            if name.lower() != API_KEY_HEADER.lower()
        }
        headers["Accept"] = "application/json"
        if self._api_key:
            headers[API_KEY_HEADER] = self._api_key
        return headers


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clean_params(params: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Drop ``None`` entries, lowercase bools, and skip empty lists.

    Mirrors the behavior of ``tckdb-client``'s helper so the wire format
    stays identical across clients.
    """
    if not params:
        return None
    out: dict[str, Any] = {}
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "true" if value else "false"
            continue
        if isinstance(value, list) and not value:
            continue
        out[key] = value
    return out or None


def _strip_api_prefix(url: str) -> str:
    """Drop a trailing ``/api/vN`` segment from ``url``.

    Health is mounted at server root, but the documented MCP base URL
    includes ``/api/v1`` so scientific endpoints can be appended
    naturally. When ``url`` has no ``/api/vN`` suffix it is returned
    unchanged — useful for tests and for deployments that proxy at a
    different prefix.
    """
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    parts = path.split("/")
    if (
        len(parts) >= 2
        and parts[-2] == "api"
        and parts[-1].startswith("v")
        and parts[-1][1:].isdigit()
    ):
        new_path = "/".join(parts[:-2])
        return urlunparse(parsed._replace(path=new_path))
    return url.rstrip("/")


def _extract_error(
    parsed: Any, status: int
) -> tuple[str, str | None, dict[str, Any] | None]:
    """Pull detail, code and context out of a server error envelope.

    The backend's envelope is ``{code, detail, context}`` on every error
    path. Reading only ``detail`` — which is what this did — was the
    single line that undid the typed contract for every MCP consumer: the
    code was present in the body, parsed, and dropped on the floor one
    frame before it would have been reported.

    Everything is optional, because not every non-2xx body is ours. A
    reverse proxy's 502 page and a 404 from a route that does not exist
    both arrive here, and neither carries a code; those fall back to the
    status-derived bucket in :func:`map_http_status`.
    """
    detail = f"HTTP {status}"
    code: str | None = None
    context: dict[str, Any] | None = None
    if isinstance(parsed, dict):
        raw_detail = parsed.get("detail")
        if isinstance(raw_detail, str) and raw_detail:
            detail = raw_detail
        elif isinstance(raw_detail, list):
            detail = str(raw_detail)
        raw_code = parsed.get("code")
        if isinstance(raw_code, str) and raw_code:
            code = raw_code
            if detail == f"HTTP {status}":
                # A body with a code and no usable prose. Saying the code
                # twice beats saying "HTTP 422" and nothing.
                detail = raw_code
        raw_context = parsed.get("context")
        if isinstance(raw_context, dict) and raw_context:
            context = raw_context
    return detail, code, context


def raise_for_status(
    status: int,
    detail: str,
    *,
    code: str | None = None,
    context: dict[str, Any] | None = None,
) -> MCPToolError:
    """Re-export of ``map_http_status`` for callers that build errors directly."""
    return map_http_status(status, detail, code=code, context=context)


__all__ = [
    "API_KEY_HEADER",
    "TCKDBHttpClient",
    "raise_for_status",
]
