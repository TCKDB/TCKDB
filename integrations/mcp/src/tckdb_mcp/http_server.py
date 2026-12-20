"""The read-only tools over MCP streamable HTTP.

One ASGI application, served by uvicorn as its own process beside the API.
It holds no key and no session:

- **Stateless.** Every POST is a complete exchange answered as JSON, so
  nothing is kept between requests and any number of replicas can serve one
  client. Read-only tools need no server-to-client stream, so ``GET`` is not
  offered (405).
- **The caller's own credential.** ``Authorization: Bearer <key>`` (or
  ``X-API-Key: <key>``) is sent to the API as ``X-API-Key`` on that caller's
  calls only. With neither, the calls are anonymous, which is exactly what
  the API allows anonymously. Cookies are never read or forwarded. The
  service never answers 401: a key the API refuses comes back as the tool's
  error, so a client does not start an OAuth discovery this service cannot
  complete.
- **The real client address.** The API rate-limits by the address under the
  header it trusts (``TRUSTED_PROXY_HEADER``). This service sends that header
  itself: the proxy's value when the connection comes from a trusted proxy,
  otherwise the connecting peer's own address, whatever the caller sent.
- **MCP's transport security.** A request carrying an ``Origin`` that is not
  allowed is refused (403) before anything else, which closes DNS rebinding;
  a request without one (every non-browser client) passes. The body is
  capped.

Tool code is synchronous, so each call runs in a worker thread, with its own
client (and so its own credential) over one shared connection pool.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping
from urllib.parse import urlparse

import anyio.to_thread
import httpx
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from .config import Config
from .http_client import API_KEY_HEADER, TCKDBHttpClient
from .server import build_server, dispatch_tool

logger = logging.getLogger("tckdb_mcp.http")

DEFAULT_MAX_BODY_BYTES = 1024 * 1024
HEALTH_PATH = "/healthz"
CALLER_SCOPE_KEY = "tckdb_mcp.caller"

_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]+$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


class _Refusal(Exception):
    """A request this service answers itself, before the SDK sees it."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


def _origin_of(value: str, *, setting: str) -> str:
    """``scheme://host[:port]`` in lower case, from an origin or a URL."""
    parsed = urlparse(value.strip())
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"{setting} entry {value!r} is not an origin such as https://host[:port]")
    return f"{parsed.scheme}://{parsed.netloc}".lower()


@dataclass(frozen=True)
class HttpSettings:
    """HTTP-only settings, read from the environment once at startup."""

    allowed_origins: frozenset[str] = frozenset()
    trusted_networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = ()
    trust_every_peer: bool = False
    trusted_proxy_header: str | None = None
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "HttpSettings":
        source: Mapping[str, str] = env if env is not None else os.environ

        origins = {
            _origin_of(item, setting="TCKDB_MCP_ALLOWED_ORIGINS")
            for item in source.get("TCKDB_MCP_ALLOWED_ORIGINS", "").split(",")
            if item.strip()
        }
        public_url = source.get("TCKDB_PUBLIC_BASE_URL", "").strip()
        if public_url:
            origins.add(_origin_of(public_url, setting="TCKDB_PUBLIC_BASE_URL"))

        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        trust_every_peer = False
        for item in source.get("TCKDB_MCP_TRUSTED_PROXIES", "").split(","):
            item = item.strip()
            if not item:
                continue
            if item == "*":
                trust_every_peer = True
                continue
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError as exc:
                raise ValueError(
                    f"TCKDB_MCP_TRUSTED_PROXIES entry {item!r} is not an address range or '*'"
                ) from exc

        header = source.get("TRUSTED_PROXY_HEADER", "").strip() or None
        if header is not None and not _HEADER_NAME.match(header):
            raise ValueError(f"TRUSTED_PROXY_HEADER {header!r} is not a header name")

        raw_cap = source.get("TCKDB_MCP_MAX_BODY_BYTES", "").strip()
        try:
            cap = int(raw_cap) if raw_cap else DEFAULT_MAX_BODY_BYTES
        except ValueError as exc:
            raise ValueError(f"TCKDB_MCP_MAX_BODY_BYTES must be an integer; got {raw_cap!r}") from exc
        if cap < 1:
            raise ValueError("TCKDB_MCP_MAX_BODY_BYTES must be >= 1")

        return cls(
            allowed_origins=frozenset(origins),
            trusted_networks=tuple(networks),
            trust_every_peer=trust_every_peer,
            trusted_proxy_header=header,
            max_body_bytes=cap,
        )

    def origin_allowed(self, origin: str) -> bool:
        normalised = origin.strip().lower()
        if normalised in self.allowed_origins:
            return True
        # A page served from this machine is not a rebinding attacker: the
        # browser, not the page, wrote the Origin.
        parsed = urlparse(normalised)
        return parsed.scheme in ("http", "https") and parsed.hostname in _LOOPBACK_HOSTS

    def peer_trusted(self, peer: str | None) -> bool:
        if peer is None:
            return False
        if self.trust_every_peer:
            return True
        try:
            address = ipaddress.ip_address(peer)
        except ValueError:
            return False
        return any(address in network for network in self.trusted_networks)


@dataclass(frozen=True)
class Caller:
    """What one request contributes to the calls it makes: its key and its address."""

    api_key: str | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)


def _credential(headers: Mapping[str, str]) -> str | None:
    """The caller's API key, from ``Authorization: Bearer`` or ``X-API-Key``."""
    key: str | None = None
    authorization = headers.get("authorization")
    if authorization is not None:
        scheme, _, token = authorization.strip().partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            raise _Refusal(
                400,
                "unsupported_authorization",
                "Authorization must be 'Bearer <API key>'; this server takes no other scheme.",
            )
        key = token
    header_key = (headers.get(API_KEY_HEADER.lower()) or "").strip() or None
    if header_key is not None:
        if key is not None and key != header_key:
            raise _Refusal(
                400,
                "conflicting_credentials",
                "Authorization and X-API-Key carry different keys; send one.",
            )
        key = header_key
    return key


def _client_address_headers(
    settings: HttpSettings, headers: Mapping[str, str], peer: str | None
) -> dict[str, str]:
    """The header the API reads the client address from, set by this service.

    Believes the sender's value only when the connection comes from a trusted
    proxy; otherwise the connecting peer is the client and whatever it sent
    is replaced.
    """
    name = settings.trusted_proxy_header
    if name is None:
        return {}
    value: str | None = None
    if settings.peer_trusted(peer):
        value = (headers.get(name.lower()) or "").strip() or None
    value = value or peer
    return {name: value} if value else {}


async def _respond(
    send: Send, status: int, body: Mapping[str, Any], extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    payload = json.dumps(body).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


async def _read_body(receive: Receive, headers: Mapping[str, str], cap: int) -> bytes:
    """The request body, refused (413) once it passes ``cap``, however it is framed."""
    too_large = _Refusal(
        413,
        "request_body_too_large",
        f"The request body is larger than the {cap} bytes this server accepts.",
    )
    declared = headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > cap:
        raise too_large
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _Refusal(400, "request_aborted", "The request was closed before its body arrived.")
        body = message.get("body", b"")
        size += len(body)
        if size > cap:
            raise too_large
        chunks.append(body)
        if not message.get("more_body", False):
            return b"".join(chunks)


class McpHttpApp:
    """Pure ASGI application: guard, then the SDK's stateless streamable HTTP."""

    def __init__(
        self,
        config: Config,
        settings: HttpSettings,
        *,
        path: str = "/mcp",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if config.api_key:
            raise ValueError(
                "TCKDB_API_KEY is set, but HTTP mode forwards each caller's own key and holds none; "
                "unset TCKDB_API_KEY."
            )
        if not path.startswith("/") or path == "/" or path == HEALTH_PATH:
            raise ValueError(f"--path must start with '/' and name an endpoint; got {path!r}")
        self._config = config
        self._settings = settings
        self._path = path.rstrip("/")
        self._http = httpx.Client(timeout=config.timeout_seconds, transport=transport)
        self._server = build_server(lambda: self._run_tool)
        self._manager = StreamableHTTPSessionManager(
            self._server, json_response=True, stateless=True
        )

    # -- tool execution -------------------------------------------------

    def _caller(self) -> Caller:
        request = self._server.request_context.request
        found = request.scope.get(CALLER_SCOPE_KEY) if request is not None else None
        # No caller context means the guard did not run; anonymous is the
        # least a call can be.
        return found if isinstance(found, Caller) else Caller()

    async def _run_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        caller = self._caller()
        client = TCKDBHttpClient(
            base_url=self._config.base_url,
            api_key=caller.api_key,
            timeout_seconds=self._config.timeout_seconds,
            extra_headers=caller.extra_headers,
            http=self._http,
        )
        return await anyio.to_thread.run_sync(
            dispatch_tool, name, arguments, client, self._config
        )

    # -- ASGI -----------------------------------------------------------

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
        elif scope["type"] == "http":
            await self._http_request(scope, receive, send)
        else:
            raise RuntimeError(f"unsupported ASGI scope type {scope['type']!r}")

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        stack = AsyncExitStack()
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    await stack.enter_async_context(self._manager.run())
                except Exception as exc:  # reported to the server, which exits
                    await send({"type": "lifespan.startup.failed", "message": str(exc)})
                    return
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                try:
                    await stack.aclose()
                finally:
                    self._http.close()
                await send({"type": "lifespan.shutdown.complete"})
                return

    async def _http_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope["path"]
        method = scope["method"]
        if path == HEALTH_PATH and method in ("GET", "HEAD"):
            await _respond(send, 200, {"status": "ok"})
            return
        if path != self._path:
            await _respond(send, 404, {"code": "not_found", "detail": "No such path."})
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope["headers"]
        }
        try:
            origin = headers.get("origin")
            if origin is not None and not self._settings.origin_allowed(origin):
                raise _Refusal(403, "origin_not_allowed", "The request's Origin is not allowed.")
            if method != "POST":
                raise _Refusal(405, "method_not_allowed", "Use POST.")
            api_key = _credential(headers)
            body = await _read_body(receive, headers, self._settings.max_body_bytes)
        except _Refusal as refusal:
            extra = [(b"allow", b"POST")] if refusal.status == 405 else None
            await _respond(
                send, refusal.status, {"code": refusal.code, "detail": refusal.detail}, extra
            )
            return

        peer = (scope.get("client") or (None, None))[0]
        scope[CALLER_SCOPE_KEY] = Caller(
            api_key=api_key,
            extra_headers=_client_address_headers(self._settings, headers, peer),
        )

        sent = False

        async def replay() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self._manager.handle_request(scope, replay, send)


def create_app(
    config: Config,
    settings: HttpSettings,
    *,
    path: str = "/mcp",
    transport: httpx.BaseTransport | None = None,
) -> McpHttpApp:
    """The ASGI application. ``transport`` replaces the network (tests only)."""
    return McpHttpApp(config, settings, path=path, transport=transport)


def run_http(*, host: str = "127.0.0.1", port: int = 8020, path: str = "/mcp") -> None:
    """Serve until interrupted. Raises ``ValueError`` for a setting that cannot be used."""
    import uvicorn

    config = Config.from_env()
    settings = HttpSettings.from_env()
    app = create_app(config, settings, path=path)
    logger.info(
        "serving MCP over HTTP on %s:%d%s, API %s", host, port, path, config.base_url
    )
    # proxy_headers off: the peer address is the connection's own, and the
    # trusted-proxy rule above decides what to believe.
    uvicorn.run(app, host=host, port=port, proxy_headers=False, server_header=False)


__all__ = ["HttpSettings", "McpHttpApp", "create_app", "run_http"]
