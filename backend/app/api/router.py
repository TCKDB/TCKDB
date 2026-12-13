"""Aggregate API router — collects all sub-routers under /api/v1.

The legacy entity-read routers (``thermo``, ``kinetics``, ...) are
wrapped with the :func:`require_auth_for_legacy_reads` dependency
under a configurable setting. The public read surface remains
``/api/v1/scientific/*`` and is *not* gated.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.client_version import require_supported_tckdb_client
from app.api.deps import require_auth_for_legacy_reads
from app.api.query_parameters import refuse_unknown_query_parameters
from app.api.routes import (
    account_requests,
    admin,
    admin_accounts,
    auth,
    bundles,
    calculations,
    conformers,
    curation,
    energy_corrections,
    geometries,
    health,
    jobs,
    kinetics,
    levels_of_theory,
    literature,
    lookup,
    machine_review_jobs,
    machine_review_lessons,
    meta,
    networks,
    reactions,
    record_deletions,
    record_reviews,
    record_source_tasks,
    releases_admin,
    software,
    species,
    statmech,
    submissions,
    thermo,
    transition_states,
    transport,
    uploads,
    workflow_tools,
)
from app.api.routes.scientific import scientific_router
from app.api.routes.scientific._profile import resolve_profile_dependency
from app.api.server_faults import ServerFaultRoute

# Every GET under /api/v1 refuses a query key its operation does not declare.
api_router = APIRouter(route_class=ServerFaultRoute, dependencies=[Depends(refuse_unknown_query_parameters)])

# Write/upload routers are gated on tckdb-client compatibility. A
# request that identifies itself as ``tckdb-client`` via the
# ``X-TCKDB-Client-Name`` header at a version below
# ``MIN_SUPPORTED_TCKDB_CLIENT_VERSION`` is rejected with 426 before
# any business logic runs. Raw HTTP callers (no client header) pass
# through.
_write_compat_dependency = [Depends(require_supported_tckdb_client)]

# Routers that stay public regardless of the legacy-reads gate.
api_router.include_router(health.router, tags=["health"])
api_router.include_router(meta.router, tags=["meta"])
# Public: the contributor groups a requester can name. Names and descriptions only.
api_router.include_router(account_requests.router, tags=["groups"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(
    admin.router,
    prefix="/admin",
    tags=["admin"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    admin_accounts.router,
    prefix="/admin",
    tags=["admin"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    record_deletions.router,
    prefix="/admin",
    tags=["admin"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    machine_review_jobs.admin_router,
    prefix="/admin/machine-review",
    tags=["admin"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    machine_review_lessons.admin_router,
    prefix="/admin/machine-review",
    tags=["admin"],
    dependencies=_write_compat_dependency,
)
# The job routes attach the compat dep to the POST handlers only, so an old client can still poll.
api_router.include_router(
    machine_review_jobs.router, prefix="/machine-review", tags=["machine-review"]
)
api_router.include_router(
    machine_review_lessons.router, prefix="/machine-review", tags=["machine-review"]
)
# jobs has both POST (enqueue) and GET (poll) — the per-route
# decorators in routes/jobs.py attach the compat dep to the POST
# handlers only so an old client can still poll job status while
# the user upgrades.
api_router.include_router(jobs.router, prefix="/jobs", tags=["jobs"])
# Public, like the scientific reads, and under the same read profile and default visibility.
api_router.include_router(
    lookup.router,
    prefix="/lookup",
    tags=["lookup"],
    dependencies=[Depends(resolve_profile_dependency)],
)
# Curator-gated release curation. The matching *public* read surface is
# /api/v1/scientific/releases/*, which is deliberately unauthenticated: a
# citation has to resolve for anyone.
api_router.include_router(
    releases_admin.router,
    prefix="/releases",
    tags=["releases"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    scientific_router, prefix="/scientific", tags=["scientific"]
)
api_router.include_router(
    uploads.router,
    prefix="/uploads",
    tags=["uploads"],
    dependencies=_write_compat_dependency,
)
api_router.include_router(
    bundles.router,
    prefix="/bundles",
    tags=["bundles"],
    dependencies=_write_compat_dependency,
)
# submissions and record_reviews mix GETs and writes — write
# routes attach the compat dep per-decorator.
api_router.include_router(
    submissions.router, prefix="/submissions", tags=["submissions"]
)
api_router.include_router(
    record_reviews.router, prefix="/record-reviews", tags=["record-reviews"]
)
api_router.include_router(
    curation.router, prefix="/curation", tags=["curation"]
)
api_router.include_router(
    record_source_tasks.router,
    prefix="/record-source-tasks",
    tags=["record-source-tasks"],
    dependencies=_write_compat_dependency,
)

# Legacy entity-read routers. Wrapped with the auth gate so a hosted
# deployment doesn't surface the legacy shape anonymously. Local
# dev keeps the routes open by setting ``LEGACY_READS_REQUIRE_AUTH=false``.
_legacy_auth = [Depends(require_auth_for_legacy_reads)]
# The legacy reads are the raw entity layer. They honour the same read profile and default visibility as the
# scientific reads (rejected and deprecated hidden by default; ``?profile=curated`` withholds records below the review
# floor), through the same dependency. Their write routes sit on separate routers and take no profile.
_legacy_dependency = [*_legacy_auth, Depends(resolve_profile_dependency)]
api_router.include_router(
    calculations.write_router,
    prefix="/calculations",
    tags=["calculations"],
    dependencies=_legacy_auth,
)
api_router.include_router(
    calculations.router,
    prefix="/calculations",
    tags=["calculations"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    species.router,
    prefix="/species",
    tags=["species"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    species.entries_write_router,
    prefix="/species-entries",
    tags=["species-entries"],
    dependencies=_legacy_auth,
)
api_router.include_router(
    species.entries_router,
    prefix="/species-entries",
    tags=["species-entries"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    reactions.router,
    prefix="/reactions",
    tags=["reactions"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    reactions.entries_router,
    prefix="/reaction-entries",
    tags=["reaction-entries"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    kinetics.router,
    prefix="/kinetics",
    tags=["kinetics"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    thermo.router,
    prefix="/thermo",
    tags=["thermo"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    transition_states.router,
    prefix="/transition-states",
    tags=["transition-states"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    geometries.router,
    prefix="/geometries",
    tags=["geometries"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    levels_of_theory.router,
    prefix="/levels-of-theory",
    tags=["levels-of-theory"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    software.router,
    prefix="/software",
    tags=["software"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    software.releases_router,
    prefix="/software-releases",
    tags=["software-releases"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    literature.router,
    prefix="/literature",
    tags=["literature"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    conformers.groups_write_router,
    prefix="/conformer-groups",
    tags=["conformer-groups"],
    dependencies=_legacy_auth,
)
api_router.include_router(
    conformers.groups_router,
    prefix="/conformer-groups",
    tags=["conformer-groups"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    conformers.observations_router,
    prefix="/conformer-observations",
    tags=["conformer-observations"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    energy_corrections.schemes_router,
    prefix="/energy-correction-schemes",
    tags=["energy-correction-schemes"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    energy_corrections.scale_factors_router,
    prefix="/frequency-scale-factors",
    tags=["frequency-scale-factors"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    energy_corrections.applied_router,
    prefix="/applied-energy-corrections",
    tags=["applied-energy-corrections"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    workflow_tools.router,
    prefix="/workflow-tools",
    tags=["workflow-tools"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    workflow_tools.releases_router,
    prefix="/workflow-tool-releases",
    tags=["workflow-tool-releases"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    statmech.router,
    prefix="/statmech",
    tags=["statmech"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    transport.router,
    prefix="/transport",
    tags=["transport"],
    dependencies=_legacy_dependency,
)
api_router.include_router(
    networks.router,
    prefix="/networks",
    tags=["networks"],
    dependencies=_legacy_dependency,
)
