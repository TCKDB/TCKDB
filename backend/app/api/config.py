"""Application configuration via environment variables.

Reuses the same ``DB_*`` variables consumed by ``alembic/env.py`` and
``tests/conftest.py``. The repository root's ``.env`` is read when it exists; a
variable set in the environment wins over the same key in the file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DeploymentMode = Literal["local", "shared_private", "hosted_public"]
AIReviewAssistantMode = Literal["off", "cloud", "local", "test"]

#: The repository root's ``.env``, resolved from this file so the working directory does not matter.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
#: python-dotenv's own switch: ``load_dotenv`` obeys it, and so does ``Settings``.
_DOTENV_DISABLED = os.getenv("PYTHON_DOTENV_DISABLED", "").casefold() in {"1", "true", "t", "yes", "y"}


def _split_list(value: Any) -> Any:
    """Read ``a,b`` or a JSON list from an environment value; anything else is left to pydantic."""
    if not isinstance(value, str):
        return value
    if value.lstrip().startswith("["):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("not a valid JSON list; a comma-separated list also works") from exc
    return [item.strip() for item in value.split(",") if item.strip()]


#: A list setting written ``a,b`` or ``["a", "b"]``.
ListSetting = Annotated[list[str], NoDecode, BeforeValidator(_split_list)]


class Settings(BaseSettings):
    # The file also holds keys for other tools (``TCKDB_API_HOST``, ``TCKDB_INLINE_WORKER``), hence ``extra="ignore"``.
    model_config = SettingsConfigDict(
        env_file=None if _DOTENV_DISABLED else ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )

    # Deployment posture. Drives the startup safety guard in
    # :mod:`app.api.startup_checks` — ``local`` permits developer-friendly
    # defaults (open registration, exposed docs, no TLS cookie), while
    # ``shared_private`` and ``hosted_public`` refuse to boot when any
    # production-required setting is unsafe. See
    # ``docs/deployment/production_checklist.md``.
    deployment_mode: DeploymentMode = "local"

    db_user: str = "tckdb"
    db_password: str = "tckdb"
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "tckdb_dev"
    db_client_encoding: str = "utf8"

    # Registration policy. Local/dev defaults to open self-service so the
    # API stays usable out of the box; hosted deployments set
    # ``AUTH_ALLOW_OPEN_REGISTRATION=false`` and seed accounts via admin
    # tooling.
    auth_allow_open_registration: bool = True

    # Request-an-account form and the invite links that answer it. Independent of open registration, which hosted
    # modes still refuse at boot.
    account_requests_enabled: bool = True
    # Hours an invite link stays redeemable.
    account_invite_ttl_hours: int = Field(168, ge=1)
    # Pending requests accepted before the form answers 503.
    account_request_max_pending: int = Field(200, ge=1)
    # Days after a decision before a declined or approved request's personal fields are cleared.
    account_request_declined_retention_days: int = Field(90, ge=1)
    account_request_approved_retention_days: int = Field(30, ge=1)

    # Internal-ID visibility policy. When ``False`` (the
    # default, intended for hosted production), the scientific read
    # API hides internal integer primary keys (``*_id`` fields,
    # ``*_ids`` bare arrays, and a small allow-list of non-suffix PK
    # keys like ``LiteratureSummary.id``) from every response and
    # silently drops ``include=internal_ids`` from the resolved
    # include set. Set to ``True`` in local/dev/test environments
    # that need the legacy id-bearing shape for compatibility or
    # debugging.
    allow_public_internal_ids: bool = False

    # Secret that seals paging cursors (``next_cursor`` / ``cursor=``). A cursor holds record ids and sort values, which
    # the internal-id policy keeps out of responses, so the token is encrypted and authenticated under this key and is
    # opaque to clients. Required (at least 32 characters) in ``shared_private`` and ``hosted_public``; ``local`` falls
    # back to a public development key. Rotating it invalidates every cursor in flight: a client gets 422
    # ``invalid_cursor`` and restarts its traversal. Every process that serves the API must use the same value.
    paging_cursor_key: str | None = None

    # -----------------------------------------------------------------
    # Hosted abuse-control settings.
    # -----------------------------------------------------------------

    # Master switch for the application-level rate limiter. The test
    # suite turns it off via env var so the fixed budgets don't
    # interfere with bulk test runs.
    rate_limit_enabled: bool = True

    # Per-minute budgets, evaluated as a fixed window. Anonymous
    # callers are keyed by client IP; authenticated callers are keyed
    # by API-key fingerprint or session cookie so concurrent users on
    # one IP don't share a bucket.
    #
    # The buckets are split by route class so a noisy uploader cannot
    # starve the public read surface and an anonymous scraper does not
    # accidentally inherit the generous read budget for writes:
    #
    # - ``anon_read``  — anonymous GET/POST-search against the public
    #   scientific surface. Reasonably generous; IP-keyed.
    # - ``auth_read``  — same routes but with a credential present.
    #   The largest budget; credential-fingerprint-keyed.
    # - ``auth_write`` — authenticated mutations (uploads, admin,
    #   non-login POST/PUT/PATCH/DELETE). Tight on purpose; one
    #   misbehaving uploader should not exhaust an entire deployment.
    # - ``anon_other`` — anonymous everything-else, including stray
    #   mutating requests. Smallest budget so anonymous abuse cannot
    #   ride the read bucket.
    rate_limit_anon_read_per_minute: int = 60
    rate_limit_auth_read_per_minute: int = 300
    rate_limit_auth_write_per_minute: int = 30
    # ``bundle_dry_run`` -- ``POST /bundles/dry-run``, which rehearses a
    # full submit and so costs the server as much as one. Its own
    # bucket, tighter than ``auth_write``, so test runs neither spend the
    # allowance real uploads need nor let one credential run a full
    # import's worth of work 30 times a minute.
    rate_limit_bundle_dry_run_per_minute: int = 10
    rate_limit_anon_other_per_minute: int = 20
    # ``name_search`` -- ``GET /scientific/species/name-search``. Its own bucket (anonymous per IP, credentialed per
    # credential) so typing in a search box neither spends nor is limited by the general read allowance.
    rate_limit_name_search_anon_per_minute: int = 30
    rate_limit_name_search_auth_per_minute: int = 120
    # Every name search is also charged to the caller's IP, whatever credential it carries.
    rate_limit_name_search_ip_per_minute: int = 120
    # ``SET LOCAL statement_timeout`` (milliseconds) applied to the name-search read.
    name_search_statement_timeout_ms: int = 2000

    # Auth-surface throttles. These are deliberately tight: login is
    # the credential-stuffing target, and register is the account-spam
    # target. Both are keyed by client IP.
    rate_limit_auth_login_per_minute: int = 10
    rate_limit_register_per_hour: int = 10
    # Request-an-account form, per client IP.
    rate_limit_account_request_per_hour: int = 5

    # Caps on one contribution bundle, shared by ``/bundles/dry-run`` and
    # ``/bundles/submit``. Measured on what the repo holds: the
    # example bundles are 1.4 and 1.9 KB with one record each, and the
    # largest recorded whole-run fixture (513 KB of output.yml, whole-run data most of
    # which a bundle never carries) has four species and one reaction. The
    # defaults sit about ten times above the biggest whole-run file, and
    # a hundred times above the record count of any run measured.
    #
    # ``bundle_max_body_bytes`` is enforced before the body is parsed
    # (``app.api.bundle_limits``); ``bundle_max_records`` (thermo plus
    # kinetics uploads) once it has been. A negative value is refused at
    # startup. ``0`` DISABLES a cap -- unlike the rate-limit budgets, where
    # ``0`` refuses every request (``rate_limit_bundle_dry_run_per_minute=0``
    # turns the dry run off entirely, which is a legitimate way to do it).
    bundle_max_body_bytes: int = Field(5 * 1024 * 1024, ge=0)
    bundle_max_records: int = Field(500, ge=0)

    # Largest request body a caller with NO valid credential may send to any
    # body-carrying route (POST/PUT/PATCH under /api/), refused with
    # ``413 anonymous_body_too_large`` before the body is read
    # (``app.api.anonymous_body_limit``). FastAPI reads and parses a whole
    # body before authentication runs, so without this an unauthenticated
    # caller could make the API buffer and parse the nginx limit (100 MiB on
    # uploads) per request. A valid API key or session cookie lifts it.
    #
    # The 1 MiB default rests on two sources. (a) The largest legitimate
    # anonymous body measured from the schemas is about 40 KB: 500 refs of at
    # most 64 characters (relative-energy ``member_refs``, selection refs); the
    # other anonymous bodies are smaller still (auth under 1 KiB, structure
    # search three strings of at most 4096 characters, a network ``evaluate``
    # grid capped at ``len(T) * len(P) <= EVALUATE_GRID_POINT_CAP`` =
    # ``public_max_limit`` = 200 points, about 5 KB). (b) 1 MiB is nginx's
    # documented default ``client_max_body_size`` ("Default: 1m",
    # nginx.org/en/docs/http/ngx_http_core_module.html#client_max_body_size),
    # so an anonymous caller behind a default nginx loses nothing.
    # ``POST .../networks/{ref}/kinetics/export-selected`` is the exception
    # and is NOT subject to this allowance: it takes a whole selection
    # manifest (up to 9 MiB) and keeps its own cap and coded error
    # (``app.api.export_limits``). Routes that need a credential
    # (uploads, jobs, bundles, artifacts, curation) are not anonymous
    # routes at all.
    # ``0`` disables the allowance; negative is refused at startup.
    anonymous_max_body_bytes: int = Field(1024 * 1024, ge=0)

    # When set, the middleware reads the client IP from this header.
    # Only enable when the deployment terminates TLS behind a trusted
    # reverse proxy that overwrites the header. With this unset the
    # middleware falls back to the ASGI transport peer, which a
    # spoofer cannot influence.
    trusted_proxy_header: str | None = None

    # Per-public-read query caps. These guard against unbounded
    # responses regardless of rate-limit budget.
    public_max_limit: int = 200
    public_max_offset: int = 10_000
    max_geometry_atoms_public: int = 500
    max_full_calculations_public: int = 100
    max_full_geometries_public: int = 100
    max_full_artifacts_public: int = 100
    max_full_conformer_groups_public: int = 100
    # Atom-map pairs are counted per pair, not per map: a reaction carries
    # one map per transition-state candidate, and each map holds one row per
    # atom per leg. The ceiling is higher than the others because the leaf
    # row here is an *atom* rather than a calculation or an artifact — a
    # 60-atom saddle point is ordinary science and produces ~120 pairs per
    # map, so a cap of 100 would refuse correct records rather than abusive
    # ones.
    max_full_atom_map_pairs_public: int = 2_000

    # OpenAPI / Swagger / ReDoc exposure. Default on for local
    # development so the docs stay one URL away. Hosted deployments
    # set ``EXPOSE_API_DOCS=false`` to gate the docs behind a private
    # network or an authenticated path. When false, FastAPI never
    # registers ``/docs``, ``/redoc``, or ``/openapi.json``.
    expose_api_docs: bool = True

    # Read-only API reference exposure, independent of the switch above.
    #
    # ``EXPOSE_API_DOCS`` is all-or-nothing and hosted deployments must
    # keep it off: the startup guard in :mod:`app.api.startup_checks`
    # refuses to boot a hosted mode with it on, because it registers
    # Swagger UI at ``/docs`` -- an interactive request console pointed
    # at the live deployment. That is the thing hosted mode does not
    # want. It is not the same thing as *published API documentation*,
    # which a hosted instance very much does want, since the reason
    # anyone opens the base URL is to find out what the API offers.
    #
    # When this is true, ReDoc (``/redoc``) and the OpenAPI document
    # (``/openapi.json``) are registered and Swagger UI is not. ReDoc
    # renders the schema as a static reference with no "Try it out"
    # button, so it publishes the contract without handing an anonymous
    # reader a request builder.
    #
    # Defaults to ``False`` so no existing deployment becomes more
    # exposed by upgrading; an operator opts in per deployment. It is
    # deliberately *not* in the startup guard's violation list -- it is
    # a safe thing to turn on in hosted mode, which is its whole point.
    expose_api_reference: bool = False

    # Legacy entity-read auth gate. The public scientific surface
    # lives under ``/api/v1/scientific/*``; the older
    # ``/api/v1/{thermo,kinetics,...}`` routes pre-date the
    # internal-IDs visibility policy and have a flatter shape that
    # leaks integer PKs. Hosted deployments leave this on so those
    # routes require credentials; local/dev sets it to false to keep
    # them open.
    legacy_reads_require_auth: bool = True

    # Session cookie posture. The defaults assume the API is behind a
    # TLS-terminating proxy in production; local/dev sets
    # ``SESSION_COOKIE_SECURE=false`` so plain-HTTP login works.
    session_cookie_secure: bool = True
    # Lets ``shared_private`` run with ``SESSION_COOKIE_SECURE=false`` on a lab
    # network served over plain HTTP, where browsers drop a Secure cookie and
    # login silently fails. ``hosted_public`` ignores it.
    session_cookie_allow_plain_http: bool = False
    session_cookie_samesite: str = "lax"
    session_cookie_httponly: bool = True

    # F13: PostgreSQL ``statement_timeout`` for application sessions.
    # Set as a positive integer (milliseconds) to apply the timeout
    # to every statement on every pooled connection, for the life of the
    # connection (a libpq startup option; see
    # ``app.api.deps.statement_timeout_connect_args``) — a safety net so
    # one expensive query cannot consume a pool slot indefinitely.
    # ``0`` or ``None`` disables the app-level setting (production deployments
    # are encouraged to set ``ALTER ROLE tckdb SET
    # statement_timeout = '30s'`` at the role level instead).
    db_statement_timeout_ms: int | None = 30_000

    # Seconds libpq will spend trying to establish one connection before
    # giving up. Distinct from ``db_statement_timeout_ms``, which is
    # server-side and therefore bounds nothing until a server is on the
    # other end of a socket.
    #
    # It exists because the two ways a database host can be absent fail
    # very differently. A refused connection returns in milliseconds. A
    # *black-holed* one -- packets dropped rather than rejected, which is
    # what a firewall rule, a departed container or a stale DNS answer
    # usually looks like -- returns when the kernel exhausts its SYN
    # retries, measured at 130 s on this stack. Everything that opens a
    # session on the ambient engine inherited that: the boot-time
    # encoding probe blocked the lifespan for the whole of it, and
    # ``/health``, ``/readyz`` and ``/status`` blocked a request each.
    #
    # ``0`` disables the parameter and restores the OS default. libpq
    # silently raises any positive value below 2 to 2.
    db_connect_timeout_seconds: int = 10

    # Minimum ``tckdb-client`` version accepted on write/upload routes.
    # Requests that identify themselves via ``X-TCKDB-Client-Name:
    # tckdb-client`` and a lower ``X-TCKDB-Client-Version`` are rejected
    # with ``426 Upgrade Required``. Raw HTTP callers that omit the
    # client-name header are not blocked. Bump this when a coordinated
    # client/server change makes older clients incompatible. 0.97.0 is the
    # first client that addresses a calculation by its ``calc_`` ref; the
    # artifact-upload and rights-attestation routes take refs only.
    min_supported_tckdb_client_version: str = "0.97.0"
    enforce_tckdb_client_version_on_writes: bool = True

    # Optional AI Review Assistant / LLM precheck. Default is fully off:
    # no API key, no local model, no network call, no Docker service, and
    # no dependency for uploads, reads, validation, or deterministic trust.
    ai_review_assistant_mode: AIReviewAssistantMode = "off"
    llm_precheck_model: str | None = None
    llm_precheck_api_key_env: str | None = None
    llm_precheck_base_url: str | None = None
    # Seconds one model call may take; a local 9B review takes 20-60 s.
    llm_precheck_timeout_seconds: int = 180
    # Estimated tokens (characters / 4) of the review context; lowest-priority records are dropped to fit.
    llm_precheck_max_input_tokens: int = 16000
    llm_precheck_max_output_tokens: int = 1200
    # Local reviewer only: cap on reasoning tokens per call, sent as thinking_budget_tokens.
    llm_precheck_thinking_budget_tokens: int = Field(1024, ge=0)
    # Local reviewer only: model calls per review, including the final answer.
    llm_precheck_max_steps: int = Field(6, ge=2)
    # Local reviewer only: tool calls per review; TCKDB's own reference lookups before the first turn are not counted.
    llm_precheck_max_tool_calls: int = Field(10, ge=0)
    # Local reviewer only: seconds one review may take in all.
    llm_precheck_run_wall_seconds: int = Field(900, ge=1)
    # Local reviewer only: json_schema for servers that enforce a schema, json_object for those that do not.
    llm_precheck_structured_output: Literal["json_schema", "json_object"] = "json_schema"
    llm_precheck_include_artifact_text: bool = False
    llm_precheck_include_coordinates: bool = False
    llm_precheck_store_full_context: bool = False
    # Seconds the scripted fake reviewer waits per step (DEPLOYMENT_MODE=local only).
    llm_precheck_fake_step_delay_seconds: float = 1.0
    # Reviewer reference_enthalpy tool: path of an operator-supplied CSV of reference enthalpies, used for comparison
    # only and never shipped with TCKDB. Set both, or the reviewer is not offered the tool.
    reference_enthalpy_table_path: str | None = None
    # Label the tool cites for that table, e.g. "ATcT ver. 1.228".
    reference_enthalpy_table_source: str | None = None
    # Optional kind of the table's uncertainty, e.g. "95% confidence limit"; shown on the reference when set.
    reference_enthalpy_uncertainty_kind: str | None = None

    # Observability: log output format and minimum level. ``text`` is
    # the developer-friendly default; hosted deployments set
    # ``LOG_FORMAT=json`` so logs land in their structured backend
    # with ``request_id``, ``level``, ``logger``, ``message`` fields.
    # Configured by :mod:`app.api.logging_config`.
    log_format: str = "text"
    log_level: str = "INFO"

    # Prometheus metrics, served on their own port by :mod:`app.api.metrics`. Unset: nothing is measured or
    # started. The port must never be published outside the host or its container network.
    tckdb_metrics_port: int | None = Field(None, ge=1, le=65535)
    tckdb_metrics_host: str = "127.0.0.1"

    @field_validator("tckdb_metrics_port", mode="before")
    @classmethod
    def _empty_metrics_port_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("tckdb_metrics_host", mode="before")
    @classmethod
    def _empty_metrics_host_is_loopback(cls, value: object) -> object:
        return "127.0.0.1" if value == "" else value

    # CORS — empty allow-list means "no CORS middleware registered",
    # which is the correct hosted default. Production deployments set
    # ``CORS_ALLOW_ORIGINS="https://app.tckdb.org"`` (one or more
    # comma-separated origins).
    cors_allow_origins: ListSetting = []
    cors_allow_credentials: bool = False
    cors_allow_methods: ListSetting = ["GET", "POST", "OPTIONS"]
    cors_allow_headers: ListSetting = [
        "Authorization",
        "Content-Type",
        "X-API-Key",
    ]

    @property
    def database_url(self) -> str:
        url = (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
            f"?client_encoding={self.db_client_encoding}"
        )
        # Carried on the URL rather than passed to ``create_engine``
        # because every engine built from this property should have it,
        # including the ones built by scripts and workers that never
        # touch ``app.api.deps``.
        if self.db_connect_timeout_seconds > 0:
            url += f"&connect_timeout={self.db_connect_timeout_seconds}"
        return url


settings = Settings()
