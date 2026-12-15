"""FastAPI route wrappers for the /api/v1/scientific/* read surface.

Thin handlers that translate HTTP requests into service calls and
back. All business logic (filter, sort, pagination, evidence,
provenance) lives in ``app/services/scientific_read``.

Sub-routers:
    species.router          → /scientific/species/search
    species_browse.router   → /scientific/species/browse
    species_name_search.router → /scientific/species/name-search
    reactions.router        → /scientific/reactions/search (GET, POST)
    reactions_browse.router → /scientific/reactions/browse
    kinetics.router         → /scientific/reaction-entries/{id}/kinetics
    kinetics_selection.router
                            → /scientific/reaction-entries/{ref}/kinetics/select (+ /manifest)
    network_selection.router
                            → /scientific/networks/{ref}/kinetics/select (+ /manifest)
    network_export.router   → /scientific/networks/{ref}/kinetics/export-selected
    thermo.router           → /scientific/species-entries/{id}/thermo
    thermo_selection.router → /scientific/species-entries/{ref}/thermo/select (+ /manifest)
    structure_selection.species_router
                            → /scientific/species-entries/{ref}/calculations/select (+ /manifest)
                              /scientific/species-entries/{ref}/conformers/select (+ /manifest)
    structure_selection.tse_router
                            → /scientific/transition-state-entries/{ref}/evidence/select (+ /manifest)
    relative_conformer_energy.router
                            → /scientific/species-entries/{ref}/conformers/relative-energies (+ /manifest)
    conformer_usage.router  → /scientific/species-entries/{ref}/conformer-usage
    statmech_selection.router
                            → /scientific/statmech/select (+ /manifest)
    species_subresources.router
                            → /scientific/species-entries/{id}/statmech
                              /scientific/species-entries/{id}/transport
                              /scientific/species-entries/{id}/observations
    reaction_energy_profile.router
                            → /scientific/reaction-entries/{ref}/energy-profile
    provenance.router       → /scientific/reaction-entries/{id}/full
    thermo_search.router    → /scientific/thermo/search (GET, POST)
    kinetics_search.router  → /scientific/kinetics/search (GET, POST)
    species_calculations_search.router
                            → /scientific/species-calculations/search (GET, POST)
    geometries.router       → /scientific/geometries/{geometry_handle}
    calculation_paths.router
                            → /scientific/calculations/{calculation_ref_or_id}/scan
                              /irc and /path-search
    calculations.router     → /scientific/calculations/{calculation_ref_or_id}
    transition_states_browse.router
                            → /scientific/transition-states/browse
    transition_states.ts_router
                            → /scientific/transition-states/search +
                              /scientific/transition-states/{ref_or_id}
    transition_states.tse_router
                            → /scientific/transition-state-entries/{ref_or_id}
    networks_browse.router  → /scientific/networks/browse
    level_of_theory_browse.router
                            → /scientific/level-of-theories/browse
    method_catalogue.methods_router
                            → /scientific/methods (+ /{handle})
    method_catalogue.basis_sets_router
                            → /scientific/basis-sets (+ /{handle})
    selection_orderings.router
                            → /scientific/selection-orderings (+ /{ordering_ref})
    releases.router         → /scientific/releases (+ /{handle}/manifest,
                              /selections, /artifacts/{path})
    analytics.router        → /scientific/analytics/{kinetics,thermo,
                              statmech,calculations}
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.routes.scientific import (
    analytics,
    artifacts,
    calculation_paths,
    calculations,
    composite_schemes,
    conformer_usage,
    conformers,
    corrections,
    export,
    geometries,
    kinetics,
    kinetics_search,
    kinetics_selection,
    level_of_theory,
    level_of_theory_browse,
    literature,
    meta,
    method_catalogue,
    network_export,
    network_selection,
    networks,
    networks_browse,
    provenance,
    reaction_energy_profile,
    reactions,
    reactions_browse,
    relative_conformer_energy,
    releases,
    selection_orderings,
    species,
    species_browse,
    species_calculations_search,
    species_name_search,
    species_subresources,
    statmech,
    statmech_selection,
    structure,
    structure_selection,
    thermo,
    thermo_search,
    thermo_selection,
    transition_states,
    transition_states_browse,
    transport,
)
from app.api.routes.scientific._profile import resolve_profile_dependency
from app.api.routes.scientific._removed_parameters import refuse_picking_parameters
from app.api.server_faults import ServerFaultRoute

# The ``?profile=`` dependency is attached to the whole router, not to
# individual operations, so that *every* scientific endpoint declares and
# honours the curated/exploratory contract. A profile that only some
# endpoints support is worse than none: it teaches consumers to trust it.
scientific_router = APIRouter(
    route_class=ServerFaultRoute,
    dependencies=[Depends(resolve_profile_dependency), Depends(refuse_picking_parameters)]
)
# Register the RDKit-backed structure search router before the
# identity-search router so that /species/structure-search resolves
# before any future generic /species/{handle} catch-all that might be
# added under the species namespace.
scientific_router.include_router(structure.router)
scientific_router.include_router(species.router)
# Identifier-free catalogue read, registered right after the identity
# search it deliberately does not modify. Distinct static path
# (``/species/browse`` vs ``/species/search``); no route-ordering
# constraint between the two.
scientific_router.include_router(species_browse.router)
# Species by name: a fixed sub-path of /species, beside the identifier and catalogue reads.
scientific_router.include_router(species_name_search.router)
# Identifier-free catalogue read, registered right before the search
# router it deliberately does not modify. Distinct static path
# (``/reactions/browse`` vs ``/reactions/search``); ``reactions.router``
# has no catch-all handle route today, so there is no ordering hazard,
# but the browse-before-search convention is kept for consistency with
# species/transition-state browse.
scientific_router.include_router(reactions_browse.router)
scientific_router.include_router(reactions.router)
scientific_router.include_router(kinetics.router)
# Method-aware kinetics selection; a sibling of the per-entry kinetics browse, same prefix, deeper path.
scientific_router.include_router(kinetics_selection.router)
scientific_router.include_router(thermo.router)
# Method-aware H298 selection; a sibling of the per-entry thermo browse, same prefix, deeper path.
scientific_router.include_router(thermo_selection.router)
# Structure selection (calculations, conformer basins, transition-state evidence): siblings of the per-entry
# browses, same prefixes, deeper paths. The transition-state route takes an *entry* (tse_), not the concept.
scientific_router.include_router(structure_selection.species_router)
scientific_router.include_router(structure_selection.tse_router)
# Relative conformer energies against a named reference conformer: a sibling of the conformer basin selection,
# same prefix, a distinct deeper path (a read, not a selection: no rank, no winner).
scientific_router.include_router(relative_conformer_energy.router)
# Which thermo and kinetics records use each conformer group of an entry; a declared-links read, no rank.
scientific_router.include_router(conformer_usage.router)
# Statmech selection (qualify supplied statistical models, listed in display order; none is ranked): one typed target
# union under /statmech, sibling of the statmech search and detail reads (POST /select, GET /{ref}).
scientific_router.include_router(statmech_selection.router)
# Sibling per-entry subresource reads (statmech / transport) sharing the
# ``/species-entries`` prefix with the thermo per-entry endpoint.
scientific_router.include_router(species_subresources.router)
# Energy profile of a reaction entry (a fixed sub-path, so it cannot be read as the /full handle).
scientific_router.include_router(reaction_energy_profile.router)
scientific_router.include_router(provenance.router)
scientific_router.include_router(thermo_search.router)
scientific_router.include_router(kinetics_search.router)
scientific_router.include_router(meta.router)
scientific_router.include_router(species_calculations_search.router)
scientific_router.include_router(geometries.router)
# Specialized full-data path endpoints registered before the detail
# router. Both share the ``/calculations`` prefix; FastAPI routes by
# path structure (``/{handle}/scan`` is a deeper segment than
# ``/{handle}``) so this ordering is for OpenAPI grouping rather than
# correctness.
scientific_router.include_router(calculation_paths.router)
scientific_router.include_router(calculations.router)
# Identifier-free catalogue read, registered right before the search +
# detail router it deliberately does not modify -- and it must come
# first: ts_router's ``/{transition_state_ref_or_id}`` catch-all is
# registered by the time this module's own decorators could reach it, so
# a route appended to ts_router afterwards would be shadowed. See
# transition_states_browse.py's module docstring.
scientific_router.include_router(transition_states_browse.router)
scientific_router.include_router(transition_states.ts_router)
scientific_router.include_router(transition_states.tse_router)
scientific_router.include_router(conformers.search_router)
scientific_router.include_router(conformers.cg_router)
scientific_router.include_router(conformers.co_router)
scientific_router.include_router(statmech.router)
scientific_router.include_router(transport.router)
# Identifier-free catalogue read, registered right before the search +
# detail router it deliberately does not modify -- and it must come
# first: networks.router's ``/{network_ref_or_id}`` catch-all is
# registered by the time this module's own decorators could reach it, so
# a route appended to networks.router afterwards would be shadowed. See
# networks_browse.py's module docstring (same mechanism as
# transition_states_browse.py).
scientific_router.include_router(networks_browse.router)
scientific_router.include_router(networks.router)
scientific_router.include_router(networks.solve_router)
# Method-aware network selection: POST-only, multi-segment, so the catch-all above cannot shadow it.
scientific_router.include_router(network_selection.router)
scientific_router.include_router(network_export.router)
scientific_router.include_router(networks.kinetics_router)
scientific_router.include_router(literature.router)
scientific_router.include_router(corrections.fsf_router)
scientific_router.include_router(corrections.ecs_router)
# Composite recipes: one detail route, no search yet.
scientific_router.include_router(composite_schemes.router)
# Identifier-free catalogue read, registered right before the search +
# detail router it deliberately does not modify -- and it must come
# first: level_of_theory.router's ``/{level_of_theory_ref_or_id}``
# catch-all is registered by the time this module's own decorators could
# reach it, so a route appended to level_of_theory.router afterwards
# would be shadowed. See level_of_theory_browse.py's module docstring
# (same mechanism as transition_states_browse.py).
scientific_router.include_router(level_of_theory_browse.router)
scientific_router.include_router(level_of_theory.router)
scientific_router.include_router(method_catalogue.methods_router)
scientific_router.include_router(method_catalogue.basis_sets_router)
scientific_router.include_router(selection_orderings.router)
scientific_router.include_router(artifacts.router)
scientific_router.include_router(export.router)
# Quantitative analytics reads. Their ``/analytics`` prefix collides with
# nothing above, but they are registered after the transactional searches
# so the OpenAPI document lists the chemistry-first surface first — that
# is the one a consumer should reach for before dropping to numeric
# filtering over the whole corpus.
scientific_router.include_router(analytics.router)
# Citable dataset releases. Registered last so the ``/releases`` prefix
# cannot shadow an earlier, more specific route.
scientific_router.include_router(releases.router)

__all__ = ["scientific_router"]
