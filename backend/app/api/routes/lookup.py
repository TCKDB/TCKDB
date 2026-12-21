"""Chemistry-first lookup endpoints.

These endpoints resolve chemical identities and find existing data.  They
are client-agnostic: any tool (ARC, RMG, notebooks, web UIs, ML pipelines)
can use them to ask "what do you already have?"

Design principles:
- Chemistry is the query language, not database IDs.
- Every response uses the same envelope: ``query``, ``match``, ``results``.
- Match quality is explicit and uses a controlled vocabulary.
- Results are summary-oriented with ``links`` to canonical resources.
- Identity lookup and result lookup are separate concerns.

Match semantics:
- ``match.status``: ``exact`` / ``partial`` / ``none`` (stable public contract)
- ``match.detail_codes``: machine-readable codes for client logic
- ``match.details``: human-readable explanations

Internal match taxonomy (grounded in three axes):
- identity: exact / partial / none
- result_existence: yes / no
- lot: exact / partial / none (per-field: method, basis, dispersion, solvent, ...)

Visibility, order and selection:
- Every read applies the scientific reads' default visibility (rejected and deprecated records are hidden unless
  ``include_rejected`` / ``include_deprecated`` is set) and their read profile (``?profile=curated`` lists only
  records at ``approved``, with no count of the ones below it; a record's own detail page and the evidence it links
  are served badged, and only rejected and deprecated ones are withheld).
- Records are listed in the display order (review status, then deposition time newest first, then id descending),
  echoed in ``order``. The first record is the first in display order, never a recommendation.
- ``selection=lowest_energy|latest|earliest`` is an explicit request to narrow a list. What it did is stated in
  ``selected_by``; a mode is never a scientific preference. ``lowest_energy`` across more than one level of theory is
  refused (422 ``lowest_energy_across_levels``), and an exact tie returns every tied record.

Endpoint families:
- **Identity**: ``/lookup/species``, ``/lookup/reaction``, ``/lookup/geometry``
- **Result**: ``/lookup/calculations``, ``/lookup/thermo``, ``/lookup/kinetics``,
  ``/lookup/statmech``, ``/lookup/transport``
- **Membership**: ``/lookup/network``
- **Composed**: ``/lookup/species-calculation``, ``/lookup/reaction-kinetics``
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.error_contract import CodedValueError
from app.api.errors import NotFoundError
from app.api.routes._legacy_reads import LegacyVisibility
from app.api.server_faults import ServerFaultRoute, caller_input
from app.chemistry.basis_set_names import basis_identity_key
from app.chemistry.dispersion_names import level_identity_keys, method_matches_level
from app.chemistry.reaction_family_display import reaction_family_display_name
from app.chemistry.species import canonical_species_identity
from app.db.models.calculation import (
    Calculation,
    CalculationFreqResult,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationSPResult,
)
from app.db.models.common import (
    CalculationGeometryRole,
    EntryOrientation,
    KineticsDirection,
    ProfileRecommendation,
    ReadProfile,
    SideRelation,
    SubmissionRecordType,
)
from app.db.models.geometry import Geometry
from app.db.models.kinetics import Kinetics
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.network import Network, NetworkSpecies
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
)
from app.db.models.species import Species, SpeciesEntry
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.db.models.transport import Transport
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.fragments.rate_orientation import RateOrientation
from app.schemas.reads.depositor_supplied import reaction_entry_depositor_supplied
from app.schemas.reads.scientific_common import HiddenByDefault, OrderEcho, ReferenceTierEcho, browse_order, is_unset
from app.services.reaction_family_derivation import origin_of
from app.services.reaction_orientation import (
    Sides,
    named_entry_orientation,
    participant_sides,
    rate_orientations,
    relation,
    same_species_orientation,
)
from app.services.reaction_resolution import reaction_stoichiometry_hash, refuse_reversible_parameter
from app.services.scientific_read.handles import canonical_level_of_theory_id
from app.services.scientific_read.lot_identity_filters import basis_matches, method_matches
from app.services.scientific_read.named_entries import (
    NamedEntries,
    refuse_refs_off_the_reaction,
    resolve_named_entries,
    slots_with_named,
)
from app.services.scientific_read.profile import current_read_profile
from app.services.scientific_read.sql_review import join_review, review_rank_expr
from app.services.species_resolution import find_species

router = APIRouter(route_class=ServerFaultRoute)


# ---------------------------------------------------------------------------
# Detail code vocabulary
# ---------------------------------------------------------------------------

# Identity
SPECIES_IDENTITY_EXACT = "species_identity_exact"
SPECIES_IDENTITY_NONE = "species_identity_none"
SPECIES_ENTRY_EXISTS = "species_entry_exists"
SPECIES_ENTRY_NONE = "species_entry_none"

# Reaction identity
REACTION_IDENTITY_EXACT = "reaction_identity_exact"
REACTION_IDENTITY_NONE = "reaction_identity_none"
REACTION_ENTRY_EXISTS = "reaction_entry_exists"
#: Records are returned from entries this request does not LIST (the entry listing follows the entry visibility; an entry
#: is a scoping parent and never withholds a record on it). The detail names the entry ids, which are not gated.
SPECIES_ENTRY_UNLISTED = "species_entry_unlisted"
REACTION_ENTRY_UNLISTED = "reaction_entry_unlisted"
REACTION_ENTRY_NONE = "reaction_entry_none"
REACTANT_RESOLVED = "reactant_resolved"
REACTANT_NOT_FOUND = "reactant_not_found"
PRODUCT_RESOLVED = "product_resolved"
PRODUCT_NOT_FOUND = "product_not_found"

# Result existence
CALCULATION_EXISTS = "calculation_exists"
CALCULATION_NONE = "calculation_none"
THERMO_EXISTS = "thermo_exists"
THERMO_NONE = "thermo_none"
KINETICS_EXISTS = "kinetics_exists"
KINETICS_NONE = "kinetics_none"
STATMECH_EXISTS = "statmech_exists"
STATMECH_NONE = "statmech_none"
TRANSPORT_EXISTS = "transport_exists"
TRANSPORT_NONE = "transport_none"

# Geometry identity
GEOMETRY_IDENTITY_EXACT = "geometry_identity_exact"
GEOMETRY_IDENTITY_NONE = "geometry_identity_none"

# Network membership
NETWORK_EXISTS = "network_exists"
NETWORK_NONE = "network_none"
NETWORK_MEMBERSHIP_CONTAINS_ALL = "network_membership_contains_all"
SPECIES_ENTRY_NOT_FOUND = "species_entry_not_found"

# LOT field-level codes
LOT_NONE = "lot_none"
LOT_METHOD_EXACT = "lot_method_exact"
LOT_METHOD_MISMATCH = "lot_method_mismatch"
LOT_BASIS_EXACT = "lot_basis_exact"
LOT_BASIS_MISMATCH = "lot_basis_mismatch"
LOT_DISPERSION_PRESENT = "lot_dispersion_present_not_queried"
LOT_SOLVENT_PRESENT = "lot_solvent_present_not_queried"
LOT_SOLVENT_MODEL_PRESENT = "lot_solvent_model_present_not_queried"
LOT_AUX_BASIS_PRESENT = "lot_aux_basis_present_not_queried"


# ---------------------------------------------------------------------------
# Consistent response envelope
# ---------------------------------------------------------------------------


MatchStatus = Literal["exact", "partial", "none"]


class LookupQuery(BaseModel):
    """Echo of what was asked."""

    kind: str
    inputs: dict[str, Any]


class MatchDetail(BaseModel):
    """How the query was matched."""

    status: MatchStatus
    detail_codes: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)


class ResourceLink(BaseModel):
    """Links to canonical REST resources."""

    self: str
    owner: str | None = None


class LookupKineticsSummary(BaseModel):
    """The summary of a kinetics item: its rate, and which side of its reaction entry the rate consumes."""

    model_kind: str
    scientific_origin: str
    direction: KineticsDirection | None = Field(
        description="Direction of the rate relative to its reaction entry as written; null where not recorded."
    )
    reversible: bool | None = Field(description="Whether the record states the rate is reversible; null where not stated.")
    rate_orientation: RateOrientation
    a: float | None = None
    a_units: str | None = None
    n: float | None = None
    t0_k: float | None = None
    ea_kj_mol: float | None = None
    tmin_k: float | None = None
    tmax_k: float | None = None


class LookupResultItem(BaseModel):
    """One matched resource in the results list."""

    resource_type: str
    id: int
    links: ResourceLink
    summary: LookupKineticsSummary | dict[str, Any]
    #: For a record that sits on a species or reaction entry, in a lookup that also lists the entries: ``False`` when this
    #: request does not list that entry (so the record has no entry row beside it), ``True`` when it does. ``None`` where
    #: the question does not arise.
    entry_listed: bool | None = None


class LookupReferenceResultItem(LookupResultItem):
    """A reference-tier product record in ``reference_results``: the result item, and what its tier says about it."""

    tier: Literal["reference"] = "reference"
    #: The record's own ``scientific_origin``, as stored.
    reported_as: str
    #: The evidence basis stored on its review row (``none`` when it has none).
    evidence_basis: str


SELECTION_MODE_STATEMENT = (
    "Chosen by the selection mode this request named, not by a scientific preference: the mode narrows the matching "
    "records by one stated criterion and says nothing about which result is more accurate. When a group is tied, "
    "every tied record is returned; none is picked by id."
)


class SelectionGroup(BaseModel):
    """What a selection mode did within one group of candidates (one species entry)."""

    species_entry_id: int | None = None
    #: ``False`` when this request does not list the group's entry (the entry listing follows the entry visibility).
    entry_listed: bool | None = None
    candidates: int
    chosen: int
    #: ``lowest_energy`` only: candidates with no recorded energy, which cannot be compared and took no part.
    not_compared: int = 0
    #: ``True`` when more than one candidate satisfied the criterion exactly, so all of them are returned.
    tied: bool = False


class SelectedBy(BaseModel):
    """Labels a reduced result as the outcome of the request's own ``selection`` mode."""

    mode: Literal["lowest_energy", "latest", "earliest"]
    criterion: str
    statement: str = SELECTION_MODE_STATEMENT
    groups: list[SelectionGroup] = Field(default_factory=list)


class LookupResponse(BaseModel):
    """Consistent envelope for all lookup endpoints."""

    query: LookupQuery
    match: MatchDetail
    results: list[LookupResultItem] = Field(default_factory=list)
    #: The display order of the records in ``results``, within each ``resource_type`` (identity rows first).
    order: OrderEcho = Field(default_factory=lambda: _DISPLAY_ORDER.model_copy(deep=True))
    #: The read profile this lookup answered under; ``curated`` lists only records at the approved floor.
    profile: ReadProfile = ReadProfile.exploratory
    profile_recommendation: ProfileRecommendation = ProfileRecommendation.none
    #: Exploratory only: how many records the default visibility hid and how to include them. Never present under
    #: ``curated`` (no count of records below the floor).
    hidden_by_default: HiddenByDefault | None = None
    #: Exploratory only: the species or reaction entries the default visibility hid (a lookup that lists both entries
    #: and records reports the records in ``hidden_by_default`` and the entries here). Never present under ``curated``.
    entries_hidden_by_default: HiddenByDefault | None = None
    #: Present when the request named a ``selection`` mode: what the mode did.
    selected_by: SelectedBy | None = None
    #: How many reference-tier product records the wall left out of ``results`` (a lookup of product records only).
    reference_tier: ReferenceTierEcho | None = Field(default=None, exclude_if=is_unset)
    #: With ``include_reference=true`` on a lookup of product records: the reference-tier records, never in ``results``.
    reference_results: list[LookupReferenceResultItem] | None = Field(default=None, exclude_if=is_unset)


_DISPLAY_ORDER = browse_order("review_rank", "created_at", "id")


_PRODUCT_RESULTS = {
    "thermo": SubmissionRecordType.thermo,
    "kinetics": SubmissionRecordType.kinetics,
    "statmech": SubmissionRecordType.statmech,
    "transport": SubmissionRecordType.transport,
}


def _refuse_reference_results(results: list[LookupResultItem]) -> None:
    """A lookup result that is a reference-tier product record means a query forgot the wall: fail the request.

    Lookup lists only the records the request shows; this is the net under that filter.
    """
    from app.services.scientific_read import reference_tier
    from app.services.scientific_read.ref_guard import ReferenceSubjectShown, current_ref_guard_context

    context = current_ref_guard_context()
    if context is None or not reference_tier.wall_active():
        return
    by_type: dict[SubmissionRecordType, set[int]] = {}
    for item in results:
        record_type = _PRODUCT_RESULTS.get(item.resource_type)
        if record_type is not None:
            by_type.setdefault(record_type, set()).add(item.id)
    for record_type, ids in by_type.items():
        if reference_tier.reference_ids(context.session, record_type=record_type, record_ids=ids):
            raise ReferenceSubjectShown("LookupResultItem", "results[*]", record_type.value)


def _refuse_scientific_reference_results(results: list[LookupReferenceResultItem]) -> None:
    """A reference result that is a scientific product record means the reference query lost its filter: fail the request."""
    from app.services.scientific_read import reference_tier
    from app.services.scientific_read.ref_guard import ScientificSubjectInReferenceList, current_ref_guard_context

    context = current_ref_guard_context()
    if context is None or not reference_tier.wall_active():
        return
    by_type: dict[SubmissionRecordType, set[int]] = {}
    for item in results:
        record_type = _PRODUCT_RESULTS.get(item.resource_type)
        if record_type is not None:
            by_type.setdefault(record_type, set()).add(item.id)
    for record_type, ids in by_type.items():
        tiered = reference_tier.reference_ids(context.session, record_type=record_type, record_ids=ids)
        if set(ids) - set(tiered):
            raise ScientificSubjectInReferenceList("LookupReferenceResultItem", "reference_results[*]", record_type.value)


_PRODUCT_NONE_CODES = ("thermo_none", "kinetics_none", "statmech_none", "transport_none")


def _state_reference_count(mb: _MatchBuilder, counted: int | None) -> None:
    """A lookup that found no product record says how many reference-tier ones it left out, in the ``*_none`` detail."""
    if not counted:
        return
    from app.services.scientific_read import reference_tier

    if reference_tier.include_reference():
        note = f"{counted} reference-tier record(s) are listed under reference_results"
    else:
        note = (
            f"{counted} reference-tier record(s) exist but are not listed. Repeat with include_reference=true to have "
            "them returned under reference_results"
        )
    for i, code in enumerate(mb.codes):
        if code in _PRODUCT_NONE_CODES:
            mb.details[i] = f"{mb.details[i]}; {note}"


def _reference_results(
    session: Session,
    visibility: LegacyVisibility,
    model: Any,
    record_type: SubmissionRecordType,
    stmt: Any,
    build_items: Any,
) -> list[LookupReferenceResultItem] | None:
    """With ``include_reference=true``: the reference-tier records of ``stmt``, as result items, in the display order."""
    from app.services.scientific_read import reference_tier
    from app.services.scientific_read.reference_list import reference_facts, reference_listing, stored_fact

    if not (reference_tier.include_reference() and reference_tier.wall_active(record_type)):
        return None
    with reference_listing():
        rows = session.scalars(_display_ordered(stmt, model, record_type, visibility)).all()
        items = build_items(list(rows))
    facts = reference_facts(session, [row.public_ref for row in rows])
    out: list[LookupReferenceResultItem] = []
    for row, item in zip(rows, items, strict=True):
        reported_as, basis = stored_fact(facts, row.public_ref, "reference_results[*]")
        out.append(
            LookupReferenceResultItem(
                **item.model_dump(), tier="reference", reported_as=reported_as, evidence_basis=basis.value
            )
        )
    _refuse_scientific_reference_results(out)
    return out


def _respond(
    query: LookupQuery,
    mb: _MatchBuilder,
    results: list[LookupResultItem] | None = None,
    *,
    hidden: HiddenByDefault | None = None,
    entries_hidden: HiddenByDefault | None = None,
    selected_by: SelectedBy | None = None,
    reference_results: list[LookupReferenceResultItem] | None = None,
) -> LookupResponse:
    """Build the envelope, stamped with the request's read profile."""
    from app.services.scientific_read import reference_tier

    resolved = current_read_profile()
    _refuse_reference_results(results or [])
    counted = reference_tier.current_reference_count()
    _state_reference_count(mb, counted)
    return LookupResponse(
        reference_tier=None if counted is None else ReferenceTierEcho(not_shown=counted),
        reference_results=reference_results,
        query=query,
        match=mb.build(),
        results=results or [],
        profile=resolved.profile,
        profile_recommendation=resolved.recommendation,
        hidden_by_default=hidden,
        entries_hidden_by_default=entries_hidden,
        selected_by=selected_by,
    )


def _display_ordered(stmt, model, record_type: SubmissionRecordType, visibility: LegacyVisibility | None = None):
    """``stmt`` in the display order: review rank, then deposition newest first, then id descending.

    With ``visibility`` it is also limited to the records the request shows. Without, nothing is filtered (a scoping
    parent, which has an order but no review gate).
    """
    stmt, review = join_review(stmt, model.id, record_type)
    if visibility is not None:
        from app.services.scientific_read.common import where_visible, withdrawn_free_predicate
        from app.services.scientific_read.sql_review import visible_review_filter

        stmt = stmt.where(visible_review_filter(review, visibility.statuses, record_type=record_type))
        stmt = where_visible(stmt, withdrawn_free_predicate(model.id, record_type))
    return stmt.order_by(review_rank_expr(review), model.created_at.desc(), model.id.desc())


# ---------------------------------------------------------------------------
# Internal match builder
# ---------------------------------------------------------------------------


class _MatchBuilder:
    """Accumulates codes + details and derives the public status."""

    def __init__(self):
        self.codes: list[str] = []
        self.details: list[str] = []

    def add(self, code: str, detail: str) -> None:
        self.codes.append(code)
        self.details.append(detail)

    def status(self) -> MatchStatus:
        """Derive public status from accumulated codes.

        Three-axis model:
        - identity exact + result exists + lot exact → exact
        - identity exact + (result none | lot mismatch) → partial
        - identity none → none
        - result-only query with no results → none
        """
        has_identity_exact = (
            SPECIES_IDENTITY_EXACT in self.codes
            or REACTION_IDENTITY_EXACT in self.codes
            or GEOMETRY_IDENTITY_EXACT in self.codes
        )
        has_identity_none = (
            SPECIES_IDENTITY_NONE in self.codes
            or REACTION_IDENTITY_NONE in self.codes
            or GEOMETRY_IDENTITY_NONE in self.codes
            or REACTANT_NOT_FOUND in self.codes
            or PRODUCT_NOT_FOUND in self.codes
            or SPECIES_ENTRY_NOT_FOUND in self.codes
        )
        has_result_none = (
            CALCULATION_NONE in self.codes
            or THERMO_NONE in self.codes
            or KINETICS_NONE in self.codes
            or STATMECH_NONE in self.codes
            or TRANSPORT_NONE in self.codes
            or NETWORK_NONE in self.codes
        )
        has_entry_none = (
            SPECIES_ENTRY_NONE in self.codes
            or REACTION_ENTRY_NONE in self.codes
        )
        has_lot_mismatch = any(c.endswith("_mismatch") for c in self.codes)

        if has_identity_none:
            return "none"

        # Composed queries: identity found but result missing → partial
        if has_identity_exact and (has_result_none or has_entry_none or has_lot_mismatch):
            return "partial"

        # Result-only queries (no identity axis): no results → none
        if has_result_none:
            return "none"

        if has_lot_mismatch:
            return "partial"

        return "exact"

    def build(self) -> MatchDetail:
        return MatchDetail(
            status=self.status(),
            detail_codes=self.codes,
            details=self.details,
        )


# ---------------------------------------------------------------------------
# LOT match logic
# ---------------------------------------------------------------------------


def _lot_match(
    lot: LevelOfTheory | None,
    method: str | None,
    basis: str | None,
    mb: _MatchBuilder,
) -> MatchStatus:
    """Evaluate LOT match quality and append codes/details to the builder."""
    if lot is None:
        mb.add(LOT_NONE, "no level of theory recorded")
        return "none"

    lot_status: MatchStatus = "exact"

    if method is not None:
        if method_matches_level(lot.method, lot.dispersion, method):
            # The code stays ``lot_method_exact`` (clients key on it); the
            # message says when the match was by identity key, not spelling.
            # Display only, on a value already in memory (not a filter).
            stored = lot.method
            if stored == method:
                mb.add(LOT_METHOD_EXACT, "method matched exactly")
            else:
                mb.add(
                    LOT_METHOD_EXACT,
                    f"method matched by identity key (stored {stored!r}, requested {method!r})",
                )
        else:
            mb.add(LOT_METHOD_MISMATCH, f"method mismatch: have {lot.method}, want {method}")
            lot_status = "partial"

    if basis is not None:
        wanted = basis_identity_key(basis)
        # A blank request has no key; it must not "match" a row with no basis.
        if wanted is not None and basis_identity_key(lot.basis) == wanted:
            mb.add(LOT_BASIS_EXACT, "basis matched exactly")
        else:
            mb.add(LOT_BASIS_MISMATCH, f"basis mismatch: have {lot.basis}, want {basis}")
            lot_status = "partial"

    # Report LOT fields that were present but not queried
    # By identity key, so a dispersion folded into the method (``b3lyp-d3bj``,
    # empty column) is reported like one in the column.
    dispersion_key = level_identity_keys(lot.method, lot.dispersion)[1]
    if dispersion_key:
        shown = lot.dispersion or dispersion_key
        mb.add(LOT_DISPERSION_PRESENT, f"dispersion={shown} (not queried)")
    if lot.solvent:
        mb.add(LOT_SOLVENT_PRESENT, f"solvent={lot.solvent} (not queried)")
    if lot.solvent_model:
        mb.add(LOT_SOLVENT_MODEL_PRESENT, f"solvent_model={lot.solvent_model} (not queried)")
    if lot.aux_basis:
        mb.add(LOT_AUX_BASIS_PRESENT, f"aux_basis={lot.aux_basis} (not queried)")

    return lot_status


# ---------------------------------------------------------------------------
# Selection logic
# ---------------------------------------------------------------------------

#: Valid selection modes.
SelectionMode = Literal["all", "lowest_energy", "latest", "earliest"]

_CRITERIA = {
    "lowest_energy": (
        "lowest recorded electronic energy (optimisation final energy, else single-point energy), "
        "within one level of theory"
    ),
    "latest": "most recently deposited (created_at)",
    "earliest": "earliest deposited (created_at)",
}

# Detail codes for selection
SELECTION_APPLIED = "selection_applied"


def _calculation_energies(session: Session, calc_ids: list[int]) -> dict[int, float]:
    """The recorded electronic energy of each calculation that has one (two statements for the whole list)."""
    if not calc_ids:
        return {}
    energies: dict[int, float] = {}
    for cid, value in session.execute(
        select(CalculationSPResult.calculation_id, CalculationSPResult.electronic_energy_hartree).where(
            CalculationSPResult.calculation_id.in_(calc_ids)
        )
    ):
        if value is not None:
            energies[cid] = value
    for cid, value in session.execute(
        select(CalculationOptResult.calculation_id, CalculationOptResult.final_energy_hartree).where(
            CalculationOptResult.calculation_id.in_(calc_ids)
        )
    ):
        if value is not None:
            energies[cid] = value  # an optimisation's final energy wins over a single point on the same calculation
    return energies


def _entry_ref(session: Session, entry_id: int | None) -> str | None:
    entry = session.get(SpeciesEntry, entry_id) if entry_id is not None else None
    return entry.public_ref if entry is not None else None


def _refuse_mixed_levels(session: Session, calcs: list[Calculation], entry_ref: str | None) -> None:
    """``lowest_energy`` compares absolute energies, which are comparable only within one level of theory."""
    # Levels are compared as the rows they stand for: a level merged into another is that other level.
    lot_ids = {canonical_level_of_theory_id(session, c.lot_id) if c.lot_id is not None else None for c in calcs}
    if len(lot_ids) <= 1:
        return
    levels = []
    for lot_id in sorted(lot_ids, key=lambda i: (i is None, i or 0)):
        lot = session.get(LevelOfTheory, lot_id) if lot_id is not None else None
        levels.append(
            {
                "level_of_theory_ref": lot.public_ref if lot is not None else None,
                "method": lot.method if lot is not None else None,
                "basis": lot.basis if lot is not None else None,
            }
        )
    raise CodedValueError(
        "lowest_energy_across_levels",
        "selection=lowest_energy compares absolute energies, and absolute energies from different levels of theory "
        "are never compared. The matching calculations span more than one level: filter to one level (method and "
        "basis), or use a select endpoint "
        "(POST /api/v1/scientific/species-entries/{species_entry_ref}/calculations/select).",
        context={
            "selection": "lowest_energy",
            "species_entry_ref": entry_ref,
            "candidate_count": len(calcs),
            "levels": levels,
        },
    )


def _apply_selection(
    calcs: list[Calculation],
    selection: str,
    session: Session,
    mb: _MatchBuilder,
    *,
    species_entry_id: int | None = None,
) -> tuple[list[Calculation], SelectionGroup | None]:
    """Reduce a list of matched calculations by the request's selection mode.

    - ``all``: no-op.
    - ``lowest_energy``: the calculations with the lowest recorded electronic energy. Refused when the candidates that
      have an energy span more than one level of theory; a calculation with no recorded energy is not compared.
    - ``latest`` / ``earliest``: the calculations deposited most recently / earliest.

    An exact tie returns every tied calculation (``tied`` on the group): no member is picked by id. Returns the chosen
    calculations (display order kept) and what the mode did.
    """
    if selection == "all":
        return calcs, None
    if len(calcs) <= 1:
        return calcs, SelectionGroup(
            species_entry_id=species_entry_id, candidates=len(calcs), chosen=len(calcs), tied=False
        )

    not_compared = 0
    if selection == "lowest_energy":
        energies = _calculation_energies(session, [c.id for c in calcs])
        comparable = [c for c in calcs if c.id in energies]
        if not comparable:
            raise CodedValueError(
                "lowest_energy_unavailable",
                "No lowest energy is available because none of the matching calculations has a recorded energy.",
                context={"candidate_count": len(calcs), "species_entry_ref": _entry_ref(session, species_entry_id)},
            )
        _refuse_mixed_levels(session, comparable, _entry_ref(session, species_entry_id))
        lowest = min(energies[c.id] for c in comparable)
        chosen = [c for c in comparable if energies[c.id] == lowest]
        not_compared = len(calcs) - len(comparable)
    elif selection == "latest":
        extreme = max(c.created_at for c in calcs)
        chosen = [c for c in calcs if c.created_at == extreme]
    else:  # earliest
        extreme = min(c.created_at for c in calcs)
        chosen = [c for c in calcs if c.created_at == extreme]

    tied = len(chosen) > 1
    refs = ", ".join(c.public_ref for c in chosen)
    mb.add(
        SELECTION_APPLIED,
        f"selection={selection} ({_CRITERIA[selection]}) "
        + (f"is tied between {len(chosen)} calculations: {refs}" if tied else f"chose calculation {refs}"),
    )
    return chosen, SelectionGroup(
        species_entry_id=species_entry_id,
        candidates=len(calcs),
        chosen=len(chosen),
        not_compared=not_compared,
        tied=tied,
    )


def _selected_by(selection: str, groups: list[SelectionGroup]) -> SelectedBy | None:
    if selection == "all":
        return None
    return SelectedBy(mode=selection, criterion=_CRITERIA[selection], groups=groups)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Calculation summary helper
# ---------------------------------------------------------------------------


def _calc_summary(
    calc: Calculation,
    lot: LevelOfTheory | None,
    session: Session,
    lot_match_status: MatchStatus,
    *,
    include_geometry: bool = False,
) -> dict[str, Any]:
    """Build a summary dict for a calculation."""
    summary: dict[str, Any] = {
        "type": calc.type.value if hasattr(calc.type, "value") else str(calc.type),
        "lot_match": lot_match_status,
    }

    if lot:
        summary["method"] = lot.method
        summary["basis"] = lot.basis

    opt_row = session.scalar(
        select(CalculationOptResult)
        .where(CalculationOptResult.calculation_id == calc.id)
    )
    if opt_row:
        summary["converged"] = opt_row.converged
        summary["energy_hartree"] = opt_row.final_energy_hartree
        summary["n_steps"] = opt_row.n_steps

    freq_row = session.scalar(
        select(CalculationFreqResult)
        .where(CalculationFreqResult.calculation_id == calc.id)
    )
    if freq_row:
        summary["n_imag"] = freq_row.n_imag
        summary["imag_freq_cm1"] = freq_row.imag_freq_cm1
        summary["zpe_hartree"] = freq_row.zpe_hartree

    sp_row = session.scalar(
        select(CalculationSPResult)
        .where(CalculationSPResult.calculation_id == calc.id)
    )
    if sp_row:
        summary["electronic_energy_hartree"] = sp_row.electronic_energy_hartree

    if include_geometry:
        calc_type = calc.type.value if hasattr(calc.type, "value") else str(calc.type)
        geom_link = session.scalar(
            select(CalculationOutputGeometry)
            .where(CalculationOutputGeometry.calculation_id == calc.id)
            .where(CalculationOutputGeometry.role == CalculationGeometryRole.final)
        )
        if geom_link:
            geom = session.get(Geometry, geom_link.geometry_id)
            if geom and geom.xyz_text:
                summary["geometry"] = {
                    "geometry_id": geom.id,
                    "source_calculation_id": calc.id,
                    "role": "final",
                    "natoms": geom.natoms,
                    "xyz_text": geom.xyz_text,
                }
            else:
                summary["geometry"] = None
                summary["geometry_status"] = "incomplete"
        elif calc_type in ("freq", "sp"):
            # These calc types don't normally produce geometries
            summary["geometry"] = None
            summary["geometry_status"] = "not_applicable"
        else:
            summary["geometry"] = None
            summary["geometry_status"] = "missing"

    return summary


def _kinetics_summary(kin: Kinetics, orientation: RateOrientation) -> LookupKineticsSummary:
    """The summary of a kinetics record, with the sides its rate consumes and produces."""
    return LookupKineticsSummary(
        model_kind=kin.model_kind.value,
        scientific_origin=kin.scientific_origin.value,
        direction=kin.direction,
        reversible=kin.reversible,
        rate_orientation=orientation,
        a=kin.a,
        a_units=kin.a_units.value if kin.a_units is not None else None,
        n=kin.n,
        t0_k=kin.t0_k,
        ea_kj_mol=kin.ea_kj_mol,
        tmin_k=kin.tmin_k,
        tmax_k=kin.tmax_k,
    )


def _resolve_species_list(
    smiles_list: list[str],
    charges: list[int],
    multiplicities: list[int],
    role: str,
    session: Session,
    mb: _MatchBuilder,
) -> list[Species] | None:
    """Resolve a list of SMILES into Species rows.

    Returns None if any species cannot be resolved.
    """
    species_rows: list[Species] = []
    for i, (smi, chg, mult) in enumerate(zip(smiles_list, charges, multiplicities, strict=False)):
        payload = caller_input(SpeciesEntryIdentityPayload, smiles=smi, charge=chg, multiplicity=mult)
        try:
            canonical_species_identity(payload)
        except ValueError as e:
            code = REACTANT_NOT_FOUND if role == "reactant" else PRODUCT_NOT_FOUND
            mb.add(code, f"{role}[{i}] '{smi}': {e}")
            return None
        sp = find_species(session, payload)
        if sp is None:
            code = REACTANT_NOT_FOUND if role == "reactant" else PRODUCT_NOT_FOUND
            mb.add(code, f"{role}[{i}] '{smi}' not found in database for this SMILES, charge and multiplicity")
            return None
        code = REACTANT_RESOLVED if role == "reactant" else PRODUCT_RESOLVED
        mb.add(code, f"{role}[{i}] '{smi}' resolved to species {sp.public_ref}")
        species_rows.append(sp)
    return species_rows


def _resolve_reaction(
    reactants: list[str],
    products: list[str],
    r_charges: list[int],
    p_charges: list[int],
    r_mults: list[int],
    p_mults: list[int],
    session: Session,
    mb: _MatchBuilder,
) -> tuple[ChemReaction | None, list[LookupResultItem], Sides]:
    """Shared reaction resolution for /lookup/reaction and /lookup/reaction-kinetics.

    A reaction is the unordered pair of its sides, so the query matches whichever way it is written. The third
    value is the query's sides by species id, against which each entry is labelled.
    """
    from collections import Counter

    r_species = _resolve_species_list(reactants, r_charges, r_mults, "reactant", session, mb)
    p_species = _resolve_species_list(products, p_charges, p_mults, "product", session, mb)

    if r_species is None or p_species is None:
        mb.add(REACTION_IDENTITY_NONE, "could not resolve all participants")
        return None, [], Sides((), ())

    r_stoich = dict(Counter(sp.id for sp in r_species))
    p_stoich = dict(Counter(sp.id for sp in p_species))

    queried = Sides(tuple(sp.id for sp in r_species), tuple(sp.id for sp in p_species))
    stoi_hash = reaction_stoichiometry_hash(r_stoich, p_stoich)
    chem_rxn = session.scalar(
        select(ChemReaction).where(
            ChemReaction.stoichiometry_hash == stoi_hash,
            ChemReaction.merged_into_chem_reaction_id.is_(None),
        )
    )
    if chem_rxn is None:
        mb.add(REACTION_IDENTITY_NONE, "no reaction with this stoichiometry exists")
        return None, [], queried

    mb.add(REACTION_IDENTITY_EXACT, "reaction identity matched exactly by stoichiometry hash")

    # A reaction states no family: each of its entries states its own.
    results: list[LookupResultItem] = [LookupResultItem(
        resource_type="reaction",
        id=chem_rxn.id,
        links=ResourceLink(self=f"/api/v1/reactions/{chem_rxn.id}"),
        summary={},
    )]
    return chem_rxn, results, queried


_ORIENTATION_OF_RELATION = {
    SideRelation.same: EntryOrientation.as_queried,
    SideRelation.opposite: EntryOrientation.opposite,
}


def _named_entries_of_reaction(
    session: Session,
    reactant_refs: list[str] | None,
    product_refs: list[str] | None,
    mb: _MatchBuilder,
) -> NamedEntries | bool | None:
    """The species entries the query names; ``False`` after a ref names no entry (the query then matches nothing)."""
    named = resolve_named_entries(session, reactant_refs, product_refs)
    if named is None:
        mb.add(REACTION_IDENTITY_NONE, "a species entry ref names no species entry")
        return False
    return named or None


def _refuse_contradicting_refs(session: Session, named: NamedEntries | None, queried: Sides, chem_rxn: ChemReaction) -> None:
    """Refuse a named species entry whose species is not on its side of the query, or that is on no entry of the reaction.

    :raises CodedValueError: ``species_entry_ref_contradicts_query``.
    """
    if named is None:
        return
    slots_with_named(named, [{i} for i in queried.consumes], [{i} for i in queried.produces])
    refuse_refs_off_the_reaction(
        session, named, session.scalars(select(ReactionEntry.id).where(ReactionEntry.reaction_id == chem_rxn.id)).all()
    )


def _orientation_vs_query(
    queried: Sides,
    species_sides: Sides,
    entry_sides: Sides,
    named: NamedEntries | None,
) -> EntryOrientation:
    """How an entry is written relative to the query: by the species entries it names, else by species.

    By species, an entry whose two sides are the same species is ``symmetric`` when they are the same species entries
    and ``same_species_different_entries`` when they are different entries of the species.
    """
    if named is not None:
        decided = named_entry_orientation(entry_sides.consumes, entry_sides.produces, named.reactants, named.products)
        if decided is not None:
            return decided
    side = relation(queried, species_sides)
    if side is SideRelation.symmetric:
        return same_species_orientation(entry_sides.consumes, entry_sides.produces)
    return _ORIENTATION_OF_RELATION[side]


def _reaction_entry_result(
    entry: ReactionEntry,
    chem_rxn_id: int,
    session: Session,
    visibility: LegacyVisibility,
    queried: Sides,
    named: NamedEntries | None = None,
) -> LookupResultItem:
    """Build a reaction_entry result item with resolved participant structure.

    ``kinetics_count`` counts the kinetics records the request shows. ``orientation_vs_query`` says whether the
    entry is written the way the query is, the opposite way, or has two equal sides. It compares the species entries
    ``named`` when the query names any, else the species: an entry between two entries of
    one species (a Z to E isomerisation) then reads ``same_species_different_entries``, and ``symmetric`` is for sides that are the same
    species entries.
    ``reaction_family`` is the seeded family the entry states, what a client filters on, and
    ``reaction_family_display`` its display name and ``reaction_family_origin`` who defines it; all are null for a
    family outside the seeded ones, whose text is under ``depositor_supplied``.
    """
    family_name = entry.reaction_family.name if entry.reaction_family else None
    family_display = reaction_family_display_name(family_name) if family_name else None
    family_origin = origin_of(family_name) if family_name else None
    depositor_supplied = reaction_entry_depositor_supplied(entry.reaction_family_raw, entry.reaction_family_source_note)

    kinetics_count = session.scalar(
        visibility.restrict(
            select(func.count(Kinetics.id)).where(Kinetics.reaction_entry_id == entry.id),
            Kinetics.id,
            SubmissionRecordType.kinetics,
        )
    ) or 0

    # Resolve participants from reaction_entry_structure_participant
    participants = session.scalars(
        select(ReactionEntryStructureParticipant)
        .where(ReactionEntryStructureParticipant.reaction_entry_id == entry.id)
        .order_by(
            ReactionEntryStructureParticipant.role,
            ReactionEntryStructureParticipant.participant_index,
        )
    ).all()

    participant_list = []
    species_of: dict[int, int | None] = {}
    for p in participants:
        se = session.get(SpeciesEntry, p.species_entry_id)
        sp = session.get(Species, se.species_id) if se else None
        species_of[p.species_entry_id] = sp.id if sp else None

        participant_list.append({
            "role": p.role.value if hasattr(p.role, "value") else str(p.role),
            "index": p.participant_index,
            "species_entry_id": p.species_entry_id,
            "species_id": sp.id if sp else None,
            "smiles": sp.smiles if sp else None,
            "charge": sp.charge if sp else None,
            "multiplicity": sp.multiplicity if sp else None,
            "links": {
                "species_entry": f"/api/v1/species-entries/{p.species_entry_id}",
                "species": f"/api/v1/species/{sp.id}" if sp else None,
            },
        })

    return LookupResultItem(
        resource_type="reaction_entry",
        id=entry.id,
        links=ResourceLink(
            self=f"/api/v1/reaction-entries/{entry.id}",
            owner=f"/api/v1/reactions/{chem_rxn_id}",
        ),
        summary={
            "reaction_id": chem_rxn_id,
            "reaction_entry_id": entry.id,
            "reaction_family": family_name,
            "reaction_family_display": family_display,
            "reaction_family_origin": family_origin.value if family_origin else None,
            "depositor_supplied": depositor_supplied.model_dump() if depositor_supplied else None,
            "kinetics_count": kinetics_count,
            "orientation_vs_query": _orientation_vs_query(
                queried,
                participant_sides(participants, key=lambda p: species_of[p.species_entry_id]),
                participant_sides(participants),
                named,
            ).value,
            "participants": participant_list,
        },
    )


# ---------------------------------------------------------------------------
# 1. Identity lookup: /lookup/species
# ---------------------------------------------------------------------------


@router.get("/species", response_model=LookupResponse)
def lookup_species(
    smiles: str = Query(..., description="SMILES string for the species"),
    charge: int = Query(..., description="Formal charge"),
    multiplicity: int = Query(..., ge=1, description="Spin multiplicity"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Resolve a species by its chemical identity.

    Uses the same identity as uploads: the species identity key (any resonance drawing of
    one species) with charge and multiplicity. Returns the species and all matching entries with
    availability summaries. The summaries count the records the request shows (rejected and deprecated ones are
    left out unless included; ``profile=curated`` counts approved records only (a list-level floor)).
    """
    inputs = {"smiles": smiles, "charge": charge, "multiplicity": multiplicity}
    query = caller_input(LookupQuery, kind="species", inputs=inputs)
    mb = _MatchBuilder()

    payload = caller_input(
        SpeciesEntryIdentityPayload,
        smiles=smiles, charge=charge, multiplicity=multiplicity,
    )
    try:
        canonical_species_identity(payload)
    except ValueError as e:
        mb.add(SPECIES_IDENTITY_NONE, str(e))
        return _respond(query, mb)

    species = find_species(session, payload)
    if species is None:
        mb.add(SPECIES_IDENTITY_NONE, "no species with this SMILES, charge and multiplicity exists")
        return _respond(query, mb)

    mb.add(SPECIES_IDENTITY_EXACT, "species identity matched exactly by SMILES, charge and multiplicity")

    entries_stmt = select(SpeciesEntry).where(
        SpeciesEntry.species_id == species.id, SpeciesEntry.merged_into_species_entry_id.is_(None)
    )
    entries_hidden = visibility.hidden(
        session,
        SubmissionRecordType.species_entry,
        entries_stmt.with_only_columns(SpeciesEntry.id),
        counted="species_entries",
    )
    entries = session.scalars(
        _display_ordered(entries_stmt, SpeciesEntry, SubmissionRecordType.species_entry, visibility)
    ).all()

    results: list[LookupResultItem] = []

    results.append(LookupResultItem(
        resource_type="species",
        id=species.id,
        links=ResourceLink(self=f"/api/v1/species/{species.id}"),
        summary={
            "smiles": species.smiles,
            "inchi_key": species.inchi_key,
            "charge": species.charge,
            "multiplicity": species.multiplicity,
            "entry_count": len(entries),
        },
    ))

    for entry in entries:
        calc_count = session.scalar(
            visibility.restrict(
                select(func.count(Calculation.id)).where(Calculation.species_entry_id == entry.id),
                Calculation.id,
                SubmissionRecordType.calculation,
            )
        ) or 0
        thermo_count = session.scalar(
            visibility.restrict(
                select(func.count(Thermo.id)).where(Thermo.species_entry_id == entry.id),
                Thermo.id,
                SubmissionRecordType.thermo,
            )
        ) or 0

        kind_val = entry.kind.value if hasattr(entry.kind, "value") else str(entry.kind)
        results.append(LookupResultItem(
            resource_type="species_entry",
            id=entry.id,
            links=ResourceLink(
                self=f"/api/v1/species-entries/{entry.id}",
                owner=f"/api/v1/species/{species.id}",
            ),
            summary={
                "kind": kind_val,
                "calculation_count": calc_count,
                "thermo_count": thermo_count,
            },
        ))

    return _respond(query, mb, results, entries_hidden=entries_hidden)


# ---------------------------------------------------------------------------
# 2. Result lookup: /lookup/calculations
# ---------------------------------------------------------------------------


@router.get("/calculations", response_model=LookupResponse)
def lookup_calculations(
    species_entry_id: int = Query(..., description="Species entry to search"),
    type: str | None = Query(None, description="Calculation type: opt, freq, sp, irc, scan"),
    method: str | None = Query(None, description="Level of theory method"),
    basis: str | None = Query(None, description="Basis set"),
    include: list[str] = Query(default=[], description="Optional expansions: geometry"),
    selection: SelectionMode = Query(
        "all",
        description=(
            "Selection mode: all, lowest_energy, latest, earliest. A mode is an explicit request to narrow the list; "
            "the response says what it did in ``selected_by``. lowest_energy across more than one level of theory is "
            "refused (422)."
        ),
    ),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Find calculations for a species entry, filtered by type and level of theory.

    Calculations are listed in the display order (review status, deposition newest first, id descending).

    Use ``include=geometry`` to expand the final optimized geometry inline.

    Use ``selection`` to reduce to the calculations satisfying one stated criterion (labelled in ``selected_by``):
    - ``all`` (default): return all matches.
    - ``lowest_energy``: lowest recorded electronic energy; refused across more than one level of theory.
    - ``latest``: most recently deposited.
    - ``earliest``: earliest deposited.
    An exact tie returns every tied calculation.
    """
    inputs: dict[str, Any] = {"species_entry_id": species_entry_id}
    if type:
        inputs["type"] = type
    if method:
        inputs["method"] = method
    if basis:
        inputs["basis"] = basis
    if selection != "all":
        inputs["selection"] = selection
    query_echo = caller_input(LookupQuery, kind="calculations", inputs=inputs)
    mb = _MatchBuilder()

    entry = session.get(SpeciesEntry, species_entry_id)
    if entry is None:
        raise NotFoundError("SpeciesEntry not found")

    stmt = select(Calculation).where(Calculation.species_entry_id == species_entry_id)
    if type is not None:
        stmt = stmt.where(Calculation.type == type)
    stmt = stmt.outerjoin(LevelOfTheory, Calculation.lot_id == LevelOfTheory.id)
    if method is not None:
        stmt = stmt.where(method_matches(method))
    if basis is not None:
        stmt = stmt.where(basis_matches(basis))

    hidden = visibility.hidden(session, SubmissionRecordType.calculation, stmt.with_only_columns(Calculation.id))
    calcs = list(
        session.scalars(_display_ordered(stmt, Calculation, SubmissionRecordType.calculation, visibility)).all()
    )
    calcs, group = _apply_selection(calcs, selection, session, mb, species_entry_id=species_entry_id)

    results: list[LookupResultItem] = []

    if not calcs:
        mb.add(CALCULATION_NONE, "no matching calculations found")
    else:
        mb.add(CALCULATION_EXISTS, f"{len(calcs)} calculation(s) found")
        for calc in calcs:
            lot = session.get(LevelOfTheory, calc.lot_id) if calc.lot_id else None
            lot_status = _lot_match(lot, method, basis, mb)

            results.append(LookupResultItem(
                resource_type="calculation",
                id=calc.id,
                links=ResourceLink(
                    self=f"/api/v1/calculations/{calc.id}",
                    owner=f"/api/v1/species-entries/{species_entry_id}",
                ),
                summary=_calc_summary(
                    calc, lot, session, lot_status,
                    include_geometry="geometry" in include,
                ),
            ))

    return _respond(
        query_echo, mb, results, hidden=hidden, selected_by=_selected_by(selection, [group] if group else [])
    )


# ---------------------------------------------------------------------------
# 3. Result lookup: /lookup/thermo
# ---------------------------------------------------------------------------


def _thermo_item(thermo: Thermo, species_entry_id: int) -> LookupResultItem:
    summary: dict[str, Any] = {
        "scientific_origin": (
            thermo.scientific_origin.value
            if hasattr(thermo.scientific_origin, "value")
            else str(thermo.scientific_origin)
        ),
    }
    if thermo.h298_kj_mol is not None:
        summary["h298_kj_mol"] = thermo.h298_kj_mol
        summary["enthalpy_reference_kind"] = (
            thermo.enthalpy_reference_kind.value if thermo.enthalpy_reference_kind is not None else None
        )
        summary["thermodynamic_target_kind"] = (
            thermo.thermodynamic_target_kind.value if thermo.thermodynamic_target_kind is not None else None
        )
    if thermo.s298_j_mol_k is not None:
        summary["s298_j_mol_k"] = thermo.s298_j_mol_k
    if thermo.tmin_k is not None:
        summary["tmin_k"] = thermo.tmin_k
    if thermo.tmax_k is not None:
        summary["tmax_k"] = thermo.tmax_k
    return LookupResultItem(
        resource_type="thermo",
        id=thermo.id,
        links=ResourceLink(
            self=f"/api/v1/thermo/{thermo.id}",
            owner=f"/api/v1/species-entries/{species_entry_id}",
        ),
        summary=summary,
    )


@router.get("/thermo", response_model=LookupResponse)
def lookup_thermo(
    species_entry_id: int = Query(..., description="Species entry to search"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Find thermo records for a species entry, in the display order."""
    query_echo = caller_input(
        LookupQuery,
        kind="thermo",
        inputs={"species_entry_id": species_entry_id},
    )
    mb = _MatchBuilder()

    entry = session.get(SpeciesEntry, species_entry_id)
    if entry is None:
        raise NotFoundError("SpeciesEntry not found")

    stmt = select(Thermo).where(Thermo.species_entry_id == species_entry_id)
    hidden = visibility.hidden(session, SubmissionRecordType.thermo, stmt.with_only_columns(Thermo.id))
    rows = session.scalars(_display_ordered(stmt, Thermo, SubmissionRecordType.thermo, visibility)).all()

    def build(listed: list[Thermo]) -> list[LookupResultItem]:
        return [_thermo_item(thermo, species_entry_id) for thermo in listed]

    results: list[LookupResultItem] = []

    if not rows:
        mb.add(THERMO_NONE, "no thermo records found for this species entry")
    else:
        mb.add(THERMO_EXISTS, f"{len(rows)} thermo record(s) found")
        results = build(list(rows))

    reference = _reference_results(session, visibility, Thermo, SubmissionRecordType.thermo, stmt, build)
    return _respond(query_echo, mb, results, hidden=hidden, reference_results=reference)


# ---------------------------------------------------------------------------
# 4. Composed lookup: /lookup/species-calculation
# ---------------------------------------------------------------------------


@router.get("/species-calculation", response_model=LookupResponse)
def lookup_species_calculation(
    smiles: str = Query(..., description="SMILES string"),
    charge: int = Query(..., description="Formal charge"),
    multiplicity: int = Query(..., ge=1, description="Spin multiplicity"),
    type: str = Query(..., description="Calculation type: opt, freq, sp"),
    method: str = Query(..., description="Level of theory method"),
    basis: str | None = Query(None, description="Basis set"),
    include: list[str] = Query(default=[], description="Optional expansions: geometry"),
    selection: SelectionMode = Query(
        "all",
        description=(
            "Selection mode: all, lowest_energy, latest, earliest. Applied within each species entry (entries are "
            "different structures: their energies are never compared). The response says what it did in "
            "``selected_by``; lowest_energy across more than one level of theory is refused (422)."
        ),
    ),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """One-shot lookup: resolve species identity and find matching calculations.

    Avoids a two-request round trip for the common question:
    "do you have an opt for [H][H] at wb97xd/def2tzvp?"

    Every entry of the species is searched and listed (none is picked); calculations are listed in the display order.

    Use ``include=geometry`` to expand the final optimized geometry inline.

    Use ``selection`` to narrow each entry's calculations by one stated criterion (see ``selected_by``):
    - ``all`` (default): return all matches.
    - ``lowest_energy``: lowest recorded electronic energy, within one level of theory.
    - ``latest``: most recently deposited.
    - ``earliest``: earliest deposited.
    An exact tie returns every tied calculation.
    """
    inputs: dict[str, Any] = {
        "smiles": smiles, "charge": charge, "multiplicity": multiplicity,
        "type": type, "method": method,
    }
    if basis:
        inputs["basis"] = basis
    if selection != "all":
        inputs["selection"] = selection
    query_echo = caller_input(LookupQuery, kind="species_calculation", inputs=inputs)
    mb = _MatchBuilder()

    # Step 1: resolve species identity
    payload = caller_input(
        SpeciesEntryIdentityPayload,
        smiles=smiles, charge=charge, multiplicity=multiplicity,
    )
    try:
        canonical_species_identity(payload)
    except ValueError as e:
        mb.add(SPECIES_IDENTITY_NONE, str(e))
        return _respond(query_echo, mb)

    species = find_species(session, payload)
    if species is None:
        mb.add(SPECIES_IDENTITY_NONE, "no species with this SMILES, charge and multiplicity exists")
        return _respond(query_echo, mb)

    mb.add(SPECIES_IDENTITY_EXACT, "species identity matched exactly by SMILES, charge and multiplicity")

    results: list[LookupResultItem] = []

    results.append(LookupResultItem(
        resource_type="species",
        id=species.id,
        links=ResourceLink(self=f"/api/v1/species/{species.id}"),
        summary={"smiles": species.smiles, "inchi_key": species.inchi_key},
    ))

    # Step 2: every entry of the species. None is picked: the calculations of all of them are searched.
    entries_stmt = select(SpeciesEntry).where(
        SpeciesEntry.species_id == species.id, SpeciesEntry.merged_into_species_entry_id.is_(None)
    )
    entries_hidden = visibility.hidden(
        session,
        SubmissionRecordType.species_entry,
        entries_stmt.with_only_columns(SpeciesEntry.id),
        counted="species_entries",
    )
    entries = session.scalars(
        _display_ordered(entries_stmt, SpeciesEntry, SubmissionRecordType.species_entry, visibility)
    ).all()
    # The entry LISTING follows the visibility the scientific species search applies to entries. The calculations are
    # searched on EVERY entry of the species: an entry is a scoping parent and never withholds a record on it.
    if not session.scalar(select(func.count()).select_from(entries_stmt.subquery())):
        mb.add(SPECIES_ENTRY_NONE, "no species entries found")
        return _respond(query_echo, mb, results, entries_hidden=entries_hidden)

    if entries:
        mb.add(SPECIES_ENTRY_EXISTS, f"{len(entries)} species entry(ies) exist")
    for entry in entries:
        results.append(LookupResultItem(
            resource_type="species_entry",
            id=entry.id,
            links=ResourceLink(
                self=f"/api/v1/species-entries/{entry.id}",
                owner=f"/api/v1/species/{species.id}",
            ),
            summary={
                "kind": entry.kind.value if hasattr(entry.kind, "value") else str(entry.kind),
            },
        ))

    # Step 3: find matching calculations across the entries
    stmt = (
        select(Calculation)
        .where(Calculation.species_entry_id.in_(entries_stmt.with_only_columns(SpeciesEntry.id)))
        .where(Calculation.type == type)
        .outerjoin(LevelOfTheory, Calculation.lot_id == LevelOfTheory.id)
        .where(method_matches(method))
    )
    if basis is not None:
        stmt = stmt.where(basis_matches(basis))

    hidden = visibility.hidden(session, SubmissionRecordType.calculation, stmt.with_only_columns(Calculation.id))
    calcs = list(
        session.scalars(_display_ordered(stmt, Calculation, SubmissionRecordType.calculation, visibility)).all()
    )
    by_entry: dict[int, list[Calculation]] = {}
    for calc in calcs:
        by_entry.setdefault(calc.species_entry_id, []).append(calc)
    chosen_ids: set[int] = set()
    groups: list[SelectionGroup] = []
    for entry_id, entry_calcs in by_entry.items():
        picked, group = _apply_selection(entry_calcs, selection, session, mb, species_entry_id=entry_id)
        chosen_ids.update(c.id for c in picked)
        if group is not None:
            groups.append(group)
    calcs = [c for c in calcs if c.id in chosen_ids]
    listed_ids = {e.id for e in entries}
    for group in groups:
        group.entry_listed = group.species_entry_id in listed_ids
    unlisted = sorted({c.species_entry_id for c in calcs} - listed_ids)
    if unlisted:
        mb.add(
            SPECIES_ENTRY_UNLISTED,
            f"records on species entry id(s) {unlisted}, which this request does not list: the entry listing follows the "
            "entry visibility, and an entry never withholds a record on it",
        )

    if not calcs:
        mb.add(CALCULATION_NONE, "species exists but no matching calculations at this LOT")
    else:
        mb.add(CALCULATION_EXISTS, f"{len(calcs)} calculation(s) found")
        for calc in calcs:
            lot = session.get(LevelOfTheory, calc.lot_id) if calc.lot_id else None
            lot_status = _lot_match(lot, method, basis, mb)

            results.append(LookupResultItem(
                resource_type="calculation",
                id=calc.id,
                links=ResourceLink(
                    self=f"/api/v1/calculations/{calc.id}",
                    owner=f"/api/v1/species-entries/{calc.species_entry_id}",
                ),
                summary=_calc_summary(
                    calc, lot, session, lot_status,
                    include_geometry="geometry" in include,
                ),
                entry_listed=calc.species_entry_id in listed_ids,
            ))

    return _respond(
        query_echo, mb, results, hidden=hidden, entries_hidden=entries_hidden, selected_by=_selected_by(selection, groups)
    )


# ---------------------------------------------------------------------------
# 5. Identity lookup: /lookup/reaction
# ---------------------------------------------------------------------------


@router.get("/reaction", response_model=LookupResponse)
def lookup_reaction(
    reactants: list[str] = Query(..., description="Reactant SMILES"),
    products: list[str] = Query(..., description="Product SMILES"),
    reactant_charges: list[int] = Query(None, description="Reactant charges (default: 0)"),
    product_charges: list[int] = Query(None, description="Product charges (default: 0)"),
    reactant_multiplicities: list[int] = Query(None, description="Reactant multiplicities"),
    product_multiplicities: list[int] = Query(None, description="Product multiplicities"),
    reactant_entry_refs: list[str] = Query(None, description="Species entries (public refs) that are the reactants"),
    product_entry_refs: list[str] = Query(None, description="Species entries (public refs) that are the products"),
    reversible: bool | None = Query(None, deprecated=True, description="Removed: any value is refused (422)."),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Resolve a reaction by reactant/product chemical identities.

    The reaction is matched whichever way it is written; each entry carries ``orientation_vs_query``
    (``as_queried``, ``opposite``, ``symmetric`` or ``same_species_different_entries``). Naming species entries with
    ``reactant_entry_refs`` / ``product_entry_refs`` orients each entry that holds them by them; by species alone, an
    entry between two entries of one species is ``same_species_different_entries``. A ref that names no entry lists
    nothing; one that contradicts the query is refused (422 ``species_entry_ref_contradicts_query``).

    Contract: this endpoint resolves to ``reaction_entry`` level, not just
    ``chem_reaction`` identity.  Each returned reaction_entry includes its
    resolved participant structure (species_entry IDs, SMILES, role, order)
    via ``reaction_entry_structure_participant``. Entries are listed in the display order; their kinetics counts are
    of the records the request shows.
    """
    refuse_reversible_parameter(reversible)
    r_charges = reactant_charges or [0] * len(reactants)
    p_charges = product_charges or [0] * len(products)
    r_mults = reactant_multiplicities or [1] * len(reactants)
    p_mults = product_multiplicities or [1] * len(products)

    query_echo = caller_input(
        LookupQuery,
        kind="reaction",
        inputs={"reactants": reactants, "products": products},
    )
    mb = _MatchBuilder()

    named = _named_entries_of_reaction(session, reactant_entry_refs, product_entry_refs, mb)
    if named is False:
        return _respond(query_echo, mb)
    chem_rxn, results, queried = _resolve_reaction(
        reactants, products, r_charges, p_charges, r_mults, p_mults, session, mb,
    )
    if chem_rxn is None:
        return _respond(query_echo, mb)
    _refuse_contradicting_refs(session, named, queried, chem_rxn)

    entries_stmt = select(ReactionEntry).where(ReactionEntry.reaction_id == chem_rxn.id)
    entries_hidden = visibility.hidden(
        session,
        SubmissionRecordType.reaction_entry,
        entries_stmt.with_only_columns(ReactionEntry.id),
        counted="reaction_entries",
    )
    entries = session.scalars(
        _display_ordered(entries_stmt, ReactionEntry, SubmissionRecordType.reaction_entry, visibility)
    ).all()

    if not entries:
        mb.add(REACTION_ENTRY_NONE, "reaction identity exists but no entries")
    else:
        mb.add(REACTION_ENTRY_EXISTS, f"{len(entries)} reaction entry(ies)")

    for entry in entries:
        results.append(_reaction_entry_result(entry, chem_rxn.id, session, visibility, queried, named))

    return _respond(query_echo, mb, results, entries_hidden=entries_hidden)


# ---------------------------------------------------------------------------
# 6. Result lookup: /lookup/kinetics
# ---------------------------------------------------------------------------


@router.get("/kinetics", response_model=LookupResponse)
def lookup_kinetics(
    reaction_entry_id: int = Query(..., description="Reaction entry to search"),
    model_kind: str | None = Query(None, description="Kinetics model kind filter"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Find kinetics records for a reaction entry, in the display order."""
    inputs: dict[str, Any] = {"reaction_entry_id": reaction_entry_id}
    if model_kind:
        inputs["model_kind"] = model_kind
    query_echo = caller_input(LookupQuery, kind="kinetics", inputs=inputs)
    mb = _MatchBuilder()

    entry = session.get(ReactionEntry, reaction_entry_id)
    if entry is None:
        raise NotFoundError("ReactionEntry not found")

    stmt = select(Kinetics).where(Kinetics.reaction_entry_id == reaction_entry_id)
    if model_kind:
        stmt = stmt.where(Kinetics.model_kind == model_kind)

    hidden = visibility.hidden(session, SubmissionRecordType.kinetics, stmt.with_only_columns(Kinetics.id))
    rows = session.scalars(_display_ordered(stmt, Kinetics, SubmissionRecordType.kinetics, visibility)).all()

    def build(listed: list[Kinetics]) -> list[LookupResultItem]:
        orientations = rate_orientations(session, listed)
        return [
            LookupResultItem(
                resource_type="kinetics",
                id=kin.id,
                links=ResourceLink(
                    self=f"/api/v1/kinetics/{kin.id}",
                    owner=f"/api/v1/reaction-entries/{reaction_entry_id}",
                ),
                summary=_kinetics_summary(kin, orientations[kin.id]),
            )
            for kin in listed
        ]

    results: list[LookupResultItem] = []

    if not rows:
        mb.add(KINETICS_NONE, "no kinetics records found")
    else:
        mb.add(KINETICS_EXISTS, f"{len(rows)} kinetics record(s) found")
        results = build(list(rows))

    reference = _reference_results(session, visibility, Kinetics, SubmissionRecordType.kinetics, stmt, build)
    return _respond(query_echo, mb, results, hidden=hidden, reference_results=reference)


# ---------------------------------------------------------------------------
# 7. Composed lookup: /lookup/reaction-kinetics
# ---------------------------------------------------------------------------


@router.get("/reaction-kinetics", response_model=LookupResponse)
def lookup_reaction_kinetics(
    reactants: list[str] = Query(..., description="Reactant SMILES"),
    products: list[str] = Query(..., description="Product SMILES"),
    reactant_charges: list[int] = Query(None, description="Reactant charges (default: 0)"),
    product_charges: list[int] = Query(None, description="Product charges (default: 0)"),
    reactant_multiplicities: list[int] = Query(None, description="Reactant multiplicities"),
    product_multiplicities: list[int] = Query(None, description="Product multiplicities"),
    reactant_entry_refs: list[str] = Query(None, description="Species entries (public refs) that are the reactants"),
    product_entry_refs: list[str] = Query(None, description="Species entries (public refs) that are the products"),
    reversible: bool | None = Query(None, deprecated=True, description="Removed: any value is refused (422)."),
    model_kind: str | None = Query(None, description="Kinetics model kind filter"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """One-shot: resolve reaction identity and find kinetics.

    The kinetics of every entry are listed together in one display order (review status, deposition newest first, id
    descending); no entry is picked.
    """
    refuse_reversible_parameter(reversible)
    r_charges = reactant_charges or [0] * len(reactants)
    p_charges = product_charges or [0] * len(products)
    r_mults = reactant_multiplicities or [1] * len(reactants)
    p_mults = product_multiplicities or [1] * len(products)

    inputs: dict[str, Any] = {"reactants": reactants, "products": products}
    if model_kind:
        inputs["model_kind"] = model_kind
    query_echo = caller_input(LookupQuery, kind="reaction_kinetics", inputs=inputs)
    mb = _MatchBuilder()

    named = _named_entries_of_reaction(session, reactant_entry_refs, product_entry_refs, mb)
    if named is False:
        return _respond(query_echo, mb)
    chem_rxn, results, queried = _resolve_reaction(
        reactants, products, r_charges, p_charges, r_mults, p_mults, session, mb,
    )
    if chem_rxn is None:
        return _respond(query_echo, mb)
    _refuse_contradicting_refs(session, named, queried, chem_rxn)

    entries_stmt = select(ReactionEntry).where(ReactionEntry.reaction_id == chem_rxn.id)
    entries_hidden = visibility.hidden(
        session,
        SubmissionRecordType.reaction_entry,
        entries_stmt.with_only_columns(ReactionEntry.id),
        counted="reaction_entries",
    )
    entries = session.scalars(
        _display_ordered(entries_stmt, ReactionEntry, SubmissionRecordType.reaction_entry, visibility)
    ).all()

    # The entry LISTING follows the visibility the scientific searches apply to entries; the kinetics are searched on
    # EVERY entry of the reaction (an entry is a scoping parent and never withholds a record on it).
    if not session.scalar(select(func.count()).select_from(entries_stmt.subquery())):
        mb.add(REACTION_ENTRY_NONE, "reaction exists but no entries")
        return _respond(query_echo, mb, results, entries_hidden=entries_hidden)

    if entries:
        mb.add(REACTION_ENTRY_EXISTS, f"{len(entries)} reaction entry(ies)")

    for entry in entries:
        results.append(_reaction_entry_result(entry, chem_rxn.id, session, visibility, queried, named))

    stmt = select(Kinetics).where(Kinetics.reaction_entry_id.in_(entries_stmt.with_only_columns(ReactionEntry.id)))
    if model_kind:
        stmt = stmt.where(Kinetics.model_kind == model_kind)
    hidden = visibility.hidden(session, SubmissionRecordType.kinetics, stmt.with_only_columns(Kinetics.id))
    all_kinetics = list(
        session.scalars(_display_ordered(stmt, Kinetics, SubmissionRecordType.kinetics, visibility)).all()
    )

    listed_ids = {e.id for e in entries}

    def build(listed: list[Kinetics]) -> list[LookupResultItem]:
        orientations = rate_orientations(session, listed)
        return [
            LookupResultItem(
                resource_type="kinetics",
                id=kin.id,
                links=ResourceLink(
                    self=f"/api/v1/kinetics/{kin.id}",
                    owner=f"/api/v1/reaction-entries/{kin.reaction_entry_id}",
                ),
                summary=_kinetics_summary(kin, orientations[kin.id]),
                entry_listed=kin.reaction_entry_id in listed_ids,
            )
            for kin in listed
        ]

    if not all_kinetics:
        mb.add(KINETICS_NONE, "reaction exists but no kinetics records found")
    else:
        mb.add(KINETICS_EXISTS, f"{len(all_kinetics)} kinetics record(s) found")
        unlisted = sorted({k.reaction_entry_id for k in all_kinetics} - listed_ids)
        if unlisted:
            mb.add(
                REACTION_ENTRY_UNLISTED,
                f"records on reaction entry id(s) {unlisted}, which this request does not list: the entry listing follows "
                "the entry visibility, and an entry never withholds a record on it",
            )
        results.extend(build(all_kinetics))

    reference = _reference_results(session, visibility, Kinetics, SubmissionRecordType.kinetics, stmt, build)
    return _respond(query_echo, mb, results, hidden=hidden, entries_hidden=entries_hidden, reference_results=reference)


# ---------------------------------------------------------------------------
# 8. Identity lookup: /lookup/geometry
# ---------------------------------------------------------------------------


@router.get("/geometry", response_model=LookupResponse)
def lookup_geometry(
    geom_hash: str = Query(..., description="Stored geometry identity hash"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Discover whether a geometry already exists, by exact hash.

    First-pass matching semantics: exact hash only. Optional geometry-payload
    canonicalization may be added later; see ``lookup-expansion-spec.md``.
    ``calculation_output_count`` counts the calculations the request shows.
    """
    query_echo = caller_input(LookupQuery, kind="geometry", inputs={"geom_hash": geom_hash})
    mb = _MatchBuilder()

    geom = session.scalar(
        select(Geometry).where(Geometry.geom_hash == geom_hash)
    )
    if geom is None:
        mb.add(GEOMETRY_IDENTITY_NONE, "no geometry with this hash exists")
        return _respond(query_echo, mb)

    mb.add(GEOMETRY_IDENTITY_EXACT, "geometry identity matched exactly by hash")

    calc_count = session.scalar(
        visibility.restrict(
            select(func.count(CalculationOutputGeometry.calculation_id)).where(
                CalculationOutputGeometry.geometry_id == geom.id
            ),
            CalculationOutputGeometry.calculation_id,
            SubmissionRecordType.calculation,
        )
    ) or 0

    result = LookupResultItem(
        resource_type="geometry",
        id=geom.id,
        links=ResourceLink(self=f"/api/v1/geometries/{geom.id}"),
        summary={
            "geom_hash": geom.geom_hash,
            "natoms": geom.natoms,
            "calculation_output_count": calc_count,
        },
    )
    return _respond(query_echo, mb, [result])


# ---------------------------------------------------------------------------
# 9. Result lookup: /lookup/statmech
# ---------------------------------------------------------------------------


def _statmech_summary(row: Statmech) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "scientific_origin": (
            row.scientific_origin.value
            if hasattr(row.scientific_origin, "value")
            else str(row.scientific_origin)
        ),
    }
    if row.statmech_treatment is not None:
        summary["statmech_treatment"] = (
            row.statmech_treatment.value
            if hasattr(row.statmech_treatment, "value")
            else str(row.statmech_treatment)
        )
    if row.rigid_rotor_kind is not None:
        summary["rigid_rotor_kind"] = (
            row.rigid_rotor_kind.value
            if hasattr(row.rigid_rotor_kind, "value")
            else str(row.rigid_rotor_kind)
        )
    if row.point_group is not None:
        summary["point_group"] = row.point_group
    if row.is_linear is not None:
        summary["is_linear"] = row.is_linear
    if row.external_symmetry is not None:
        summary["external_symmetry"] = row.external_symmetry
    if row.software_release_id is not None:
        summary["software_release_id"] = row.software_release_id
    if row.workflow_tool_release_id is not None:
        summary["workflow_tool_release_id"] = row.workflow_tool_release_id
    if row.literature_id is not None:
        summary["literature_id"] = row.literature_id
    return summary


@router.get("/statmech", response_model=LookupResponse)
def lookup_statmech(
    species_entry_id: int = Query(..., description="Species entry to search"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Discover statmech records attached to a species entry.

    Append-only: multiple records for the same species entry are all
    returned, not collapsed into one ``preferred`` row, in the display order.
    """
    query_echo = caller_input(
        LookupQuery,
        kind="statmech",
        inputs={"species_entry_id": species_entry_id},
    )
    mb = _MatchBuilder()

    entry = session.get(SpeciesEntry, species_entry_id)
    if entry is None:
        raise NotFoundError("SpeciesEntry not found")

    stmt = select(Statmech).where(Statmech.species_entry_id == species_entry_id)
    hidden = visibility.hidden(session, SubmissionRecordType.statmech, stmt.with_only_columns(Statmech.id))
    rows = session.scalars(_display_ordered(stmt, Statmech, SubmissionRecordType.statmech, visibility)).all()

    def build(listed: list[Statmech]) -> list[LookupResultItem]:
        return [
            LookupResultItem(
                resource_type="statmech",
                id=row.id,
                links=ResourceLink(
                    self=f"/api/v1/statmech/{row.id}",
                    owner=f"/api/v1/species-entries/{species_entry_id}",
                ),
                summary=_statmech_summary(row),
            )
            for row in listed
        ]

    results: list[LookupResultItem] = []

    if not rows:
        mb.add(STATMECH_NONE, "no statmech records found for this species entry")
    else:
        mb.add(STATMECH_EXISTS, f"{len(rows)} statmech record(s) found")
        results = build(list(rows))

    reference = _reference_results(session, visibility, Statmech, SubmissionRecordType.statmech, stmt, build)
    return _respond(query_echo, mb, results, hidden=hidden, reference_results=reference)


# ---------------------------------------------------------------------------
# 10. Result lookup: /lookup/transport
# ---------------------------------------------------------------------------


def _transport_summary(row: Transport) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "scientific_origin": (
            row.scientific_origin.value
            if hasattr(row.scientific_origin, "value")
            else str(row.scientific_origin)
        ),
    }
    if row.sigma_angstrom is not None:
        summary["sigma_angstrom"] = row.sigma_angstrom
    if row.epsilon_over_k_k is not None:
        summary["epsilon_over_k_k"] = row.epsilon_over_k_k
    if row.dipole_debye is not None:
        summary["dipole_debye"] = row.dipole_debye
    if row.polarizability_angstrom3 is not None:
        summary["polarizability_angstrom3"] = row.polarizability_angstrom3
    if row.rotational_relaxation is not None:
        summary["rotational_relaxation"] = row.rotational_relaxation
    if row.software_release_id is not None:
        summary["software_release_id"] = row.software_release_id
    if row.workflow_tool_release_id is not None:
        summary["workflow_tool_release_id"] = row.workflow_tool_release_id
    if row.literature_id is not None:
        summary["literature_id"] = row.literature_id
    return summary


@router.get("/transport", response_model=LookupResponse)
def lookup_transport(
    species_entry_id: int = Query(..., description="Species entry to search"),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Discover transport records attached to a species entry.

    Append-only: multiple records for the same species entry are all
    returned, not collapsed into one ``preferred`` row, in the display order.
    """
    query_echo = caller_input(
        LookupQuery,
        kind="transport",
        inputs={"species_entry_id": species_entry_id},
    )
    mb = _MatchBuilder()

    entry = session.get(SpeciesEntry, species_entry_id)
    if entry is None:
        raise NotFoundError("SpeciesEntry not found")

    stmt = select(Transport).where(Transport.species_entry_id == species_entry_id)
    hidden = visibility.hidden(session, SubmissionRecordType.transport, stmt.with_only_columns(Transport.id))
    rows = session.scalars(_display_ordered(stmt, Transport, SubmissionRecordType.transport, visibility)).all()

    def build(listed: list[Transport]) -> list[LookupResultItem]:
        return [
            LookupResultItem(
                resource_type="transport",
                id=row.id,
                links=ResourceLink(
                    self=f"/api/v1/transport/{row.id}",
                    owner=f"/api/v1/species-entries/{species_entry_id}",
                ),
                summary=_transport_summary(row),
            )
            for row in listed
        ]

    results: list[LookupResultItem] = []

    if not rows:
        mb.add(TRANSPORT_NONE, "no transport records found for this species entry")
    else:
        mb.add(TRANSPORT_EXISTS, f"{len(rows)} transport record(s) found")
        results = build(list(rows))

    reference = _reference_results(session, visibility, Transport, SubmissionRecordType.transport, stmt, build)
    return _respond(query_echo, mb, results, hidden=hidden, reference_results=reference)


# ---------------------------------------------------------------------------
# 11. Membership lookup: /lookup/network
# ---------------------------------------------------------------------------


@router.get("/network", response_model=LookupResponse)
def lookup_network(
    species_entry_ids: list[int] = Query(
        ...,
        description=(
            "Species-entry IDs participating in the network. Matching is "
            "contains-all: returned networks contain every requested ID."
        ),
    ),
    visibility: LegacyVisibility = Depends(),
    session: Session = Depends(get_db),
):
    """Discover networks by participating species-entry membership.

    First-pass matching semantics: **contains-all**. A network is returned
    only if it lists every requested ``species_entry_id`` in
    ``network_species`` (any role). This matches how network identity is
    experienced scientifically and avoids the noisiness of contains-any.
    Networks are listed in the display order.
    """
    inputs: dict[str, Any] = {"species_entry_ids": list(species_entry_ids)}
    query_echo = caller_input(LookupQuery, kind="network", inputs=inputs)
    mb = _MatchBuilder()

    requested = list(dict.fromkeys(species_entry_ids))
    missing: list[int] = []
    for se_id in requested:
        if session.get(SpeciesEntry, se_id) is None:
            missing.append(se_id)
    if missing:
        mb.add(
            SPECIES_ENTRY_NOT_FOUND,
            f"species_entry_id(s) not found: {missing}",
        )
        return _respond(query_echo, mb)

    mb.add(
        NETWORK_MEMBERSHIP_CONTAINS_ALL,
        f"matching networks must contain all of {requested}",
    )

    # contains-all: group by network_id, count distinct requested species-entries
    # present, keep networks whose count equals len(requested).
    n_requested = len(requested)
    containing = (
        select(NetworkSpecies.network_id)
        .where(NetworkSpecies.species_entry_id.in_(requested))
        .group_by(NetworkSpecies.network_id)
        .having(
            func.count(func.distinct(NetworkSpecies.species_entry_id)) == n_requested
        )
    )
    stmt = select(Network).where(Network.id.in_(containing))
    hidden = visibility.hidden(session, SubmissionRecordType.network, stmt.with_only_columns(Network.id))
    networks = session.scalars(_display_ordered(stmt, Network, SubmissionRecordType.network, visibility)).all()

    results: list[LookupResultItem] = []

    if not networks:
        mb.add(NETWORK_NONE, "no networks contain all requested species entries")
        return _respond(query_echo, mb, results, hidden=hidden)

    mb.add(NETWORK_EXISTS, f"{len(networks)} network(s) contain all requested species")

    for net in networks:
        species_count = session.scalar(
            select(func.count(func.distinct(NetworkSpecies.species_entry_id)))
            .where(NetworkSpecies.network_id == net.id)
        ) or 0
        summary: dict[str, Any] = {
            "name": net.name,
            "species_count": species_count,
            "matched_species_entry_ids": requested,
        }
        if net.description is not None:
            summary["description"] = net.description
        results.append(LookupResultItem(
            resource_type="network",
            id=net.id,
            links=ResourceLink(self=f"/api/v1/networks/{net.id}"),
            summary=summary,
        ))

    return _respond(query_echo, mb, results, hidden=hidden)
