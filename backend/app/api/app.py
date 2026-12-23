"""FastAPI application factory."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from app.api.anonymous_body_limit import AnonymousBodyLimitMiddleware
from app.api.bundle_limits import BundleBodyLimitMiddleware
from app.api.config import Settings, settings
from app.api.credential_vary import CredentialVaryMiddleware
from app.api.errors import register_exception_handlers
from app.api.export_limits import NetworkExportBodyLimitMiddleware
from app.api.logging_config import configure_logging
from app.api.metrics import AppMetrics, RequestMetricsMiddleware
from app.api.public_openapi import install_hosted_openapi
from app.api.rate_limit import RateLimitMiddleware
from app.api.request_id import RequestIDMiddleware
from app.api.router import api_router
from app.api.server_faults import server_model_names
from app.api.startup_checks import (
    report_artifact_storage_at_startup,
    report_database_encoding_at_startup,
    validate_deployment_safety,
    validate_version_registries,
)
from app.services.trust.ts_scoped import validate_ts_scoped_structure_versions


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Start the inline upload worker, and report on hard dependencies.

    Set ``TCKDB_INLINE_WORKER=true`` to run a worker inside the API process.
    The default is ``false`` — run the worker as a separate process instead
    (``python -m app.workers.upload_worker``), which is recommended for
    production.

    Two boot-time probes write one line each into the container log. Both
    describe faults that are fully detectable from the process's first
    second and would otherwise stay invisible until something downstream broke:
    an object store that cannot be reached (503 on the first
    artifact-bearing upload) and a database cluster that is not UTF-8 (an
    aborted transaction on the first non-ASCII character). Neither blocks
    or fails startup — see :mod:`app.api.startup_checks`.

    "Neither blocks" is a bounded claim and both probes enforce it.
    Each runs against its dependency behind a hard wall-clock deadline of
    a few seconds, so the worst case a dead dependency can impose on boot
    is that pause and a log line. It was true of the storage probe and
    merely asserted of the database one, which against a black-holed host
    held the lifespan for the OS TCP timeout — around two minutes of a
    process that was up, listening to nothing and answering nothing.

    With ``TCKDB_METRICS_PORT`` set, the metrics port is opened here and closed on the way out, so building an app
    opens nothing. A port that cannot be bound is logged and the API starts without it.
    """
    metrics: AppMetrics | None = getattr(app.state, "metrics", None)
    listener = await run_in_threadpool(metrics.start_listener) if metrics else None
    app.state.metrics_listener = listener
    try:
        _start_workers_and_probes()
        yield
    finally:
        if listener is not None:
            await run_in_threadpool(listener.stop)


def _start_workers_and_probes() -> None:
    if os.getenv("TCKDB_INLINE_WORKER", "false").lower() == "true":
        from app.workers.upload_worker import run_worker_thread
        run_worker_thread()
        if settings.ai_review_assistant_mode != "off":
            from app.workers.machine_review_worker import run_worker_thread as run_review_worker_thread

            run_review_worker_thread()

    # Opt-out for test fixtures and offline dev, which build the app hundreds
    # of times and have neither an object store to reach nor a reason to
    # re-check one cluster's encoding per test. Defaults to on, because the
    # deployment that needs this most is the one nobody remembered to
    # configure.
    if os.getenv("TCKDB_STARTUP_PROBES", "true").lower() == "true":
        report_artifact_storage_at_startup()
        report_database_encoding_at_startup()

    # The worker threads are daemons and die with the process: nothing to clean up.


#: Paths FastAPI registers for each of the three built-in doc surfaces.
#: ``REDOC_PATH`` and ``OPENAPI_PATH`` are both consumed below, by
#: ``_docs_kwargs``. ``SWAGGER_PATH`` is documentation-only: nothing in
#: code imports it (FastAPI's own ``/docs`` default is what actually
#: applies), and it is spelled out here only so a reader of this module
#: sees all three doc paths named in one place.
SWAGGER_PATH = "/docs"
REDOC_PATH = "/redoc"
OPENAPI_PATH = "/openapi.json"


def _docs_kwargs(settings_obj: Settings) -> dict[str, str | None]:
    """Resolve which of ``/docs``, ``/redoc`` and ``/openapi.json`` exist.

    Passing ``None`` for one of these URLs prevents FastAPI from
    registering the corresponding route at all, so a disabled surface
    returns the same 404 as any other unrouted path -- there is nothing
    behind it to be reached by guessing.

    Three configurations, in precedence order:

    * ``EXPOSE_API_DOCS=true`` (the local/dev default) -- all three,
      Swagger UI included. Unchanged from before this function existed.
    * ``EXPOSE_API_DOCS=false`` **and**
      ``EXPOSE_API_REFERENCE=true`` -- ReDoc and the OpenAPI document,
      no Swagger UI. This is the hosted posture: publish the contract
      as a static reference, do not hand an anonymous reader a request
      console pointed at the live deployment.
    * both false (the hosted default, and the default for any
      deployment that sets neither) -- none of the three.

    ``EXPOSE_API_DOCS`` therefore keeps its exact previous meaning for
    Swagger, and no deployment becomes more exposed by upgrading: the
    middle case has to be opted into.
    """
    if settings_obj.expose_api_docs:
        return {}
    if settings_obj.expose_api_reference:
        return {"docs_url": None, "redoc_url": REDOC_PATH, "openapi_url": OPENAPI_PATH}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


#: Response headers a browser client may read: the served record's review status and tier, the default-exclusion and
#: reference-tier disclosures on bare-array lists (legacy reads), and a 429's retry delay.
EXPOSED_RESPONSE_HEADERS: tuple[str, ...] = (
    "X-TCKDB-Review-Status",
    "X-TCKDB-Record-Tier",
    "X-TCKDB-Hidden-By-Default",
    "X-TCKDB-Reference-Not-Shown",
    "X-TCKDB-Reaction-Lines",
    "X-TCKDB-Direction-Gaps",
    "X-TCKDB-Artifact-SHA256",
    "X-TCKDB-Served-SHA256",
    "X-TCKDB-Original-SHA256",
    "X-TCKDB-Masking",
    "Retry-After",
)


def create_app() -> FastAPI:
    configure_logging()
    # Refuse to boot a hosted/public deployment with unsafe settings.
    # No-op in DEPLOYMENT_MODE=local (the test/dev default), so existing
    # fixtures are unaffected. See app/api/startup_checks.py and
    # docs/deployment/production_checklist.md.
    validate_deployment_safety(settings)
    # Every registry of versioned things must give each name a current version.
    validate_version_registries()
    # The transition-state badge's structure assessment is pinned to the structure-selection versions it was written for.
    validate_ts_scoped_structure_versions()
    docs_kwargs = _docs_kwargs(settings)
    app = FastAPI(
        title="TCKDB",
        version="0.1.0",
        description="Theoretical Chemical Kinetics Database API",
        lifespan=_lifespan,
        **docs_kwargs,
    )
    # Middleware ordering. Starlette runs the most recently added middleware first, so the inbound chain is
    # ``RequestID -> CORS -> RateLimit -> AnonymousBodyLimit -> NetworkExportBodyLimit -> BundleBodyLimit ->
    # CredentialVary -> router``. The request id is set first so every later layer (rate-limit log lines, error
    # envelopes, route handlers) can read it from ``request.state.request_id`` or the logging context.
    # CORS wraps the limiter, so a 429 carries CORS headers and a browser can read it, and a preflight is answered
    # before it spends a rate-limit budget.
    # ``BundleBodyLimitMiddleware`` is added first so it is innermost: a rate-limited caller is refused before any of
    # its body is counted, and its 413 still passes back out through CORS.
    # ``NetworkExportBodyLimitMiddleware`` (the selected-export body cap) is added next, so it applies in the same
    # order: rate limiting and CORS wrap it, and its 413 is refused before the manifest is parsed.
    # With the metrics port set, ``RequestMetrics`` is added last and so wraps RequestID and everything inside it:
    # it counts the 429s, 413s and preflights that are answered before routing.
    app.add_middleware(CredentialVaryMiddleware)  # innermost: marks a caller-dependent answer private on its way out
    app.add_middleware(BundleBodyLimitMiddleware)
    app.add_middleware(NetworkExportBodyLimitMiddleware)  # the selected-export body cap, before parsing
    # The anonymous-body allowance wraps both caps above: a caller with no valid credential is told to authenticate
    # before it is told its bundle is too large, and a credentialed caller reaches the route's own caps unchanged.
    app.add_middleware(AnonymousBodyLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=settings.cors_allow_credentials,
            allow_methods=settings.cors_allow_methods,
            allow_headers=settings.cors_allow_headers,
            # Response headers a browser client may read: the served record's review status, the default-exclusion
            # disclosure on bare-array lists (legacy reads), and a 429's retry delay.
            expose_headers=list(EXPOSED_RESPONSE_HEADERS),
        )
    app.add_middleware(RequestIDMiddleware)
    if settings.tckdb_metrics_port is not None:
        app.state.metrics = AppMetrics(settings.tckdb_metrics_host, settings.tckdb_metrics_port)
        app.add_middleware(RequestMetricsMiddleware, metrics=app.state.metrics.requests)
    app.include_router(api_router, prefix="/api/v1")
    register_exception_handlers(app)
    # After every router is included, so the set sees every response model.
    server_model_names(app)
    install_hosted_openapi(app)
    return app
