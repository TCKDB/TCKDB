"""Read schemas for /api/v1/scientific/reaction-entries/{id}/full.

Composite document — joins species, kinetics, transition states, calculations,
review summary in one response.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from app.db.models.common import (
    AtomMapSource,
    CalculationType,
    ReactionRole,
    RecordReviewStatus,
    TransitionStateEntryStatus,
)
from app.schemas.reads.depositor_supplied import ReactionEntryDepositorSupplied
from app.schemas.reads.scientific_calculation import (
    CalculationArtifactSummary,
    CalculationIRCSummary,
    CalculationPathSearchSummary,
    CalculationScanSummary,
)
from app.schemas.reads.scientific_common import (
    CalculationEvidenceSummary,
    ProfiledRequestEcho,
    RecordReviewBadge,
    ReviewStatusSummary,
    ScientificResponse,
)
from app.schemas.reads.scientific_conformer import (
    AvailableConformerSections,
    ConformerGroupCoreBlock,
    ConformerGroupEvidenceSummary,
    ConformerObservationsSummary,
    ConformerSelectionSummary,
)
from app.schemas.reads.scientific_entry_facets import EntryFacetFields
from app.schemas.reads.scientific_kinetics import KineticsRecord
from app.schemas.reads.scientific_reaction_family import ReactionFamilyDerivation, ReactionFamilyDisplay
from app.schemas.reads.scientific_transition_state import (
    TransitionStateEntryEvidenceSummary,
)
from app.services.trust.models import TransitionStateTrustFragment, TrustFragment


class ReactionFullCalculationEvidenceSummary(CalculationEvidenceSummary):
    """Embedded calculation summary for ``/full``.

    Extends :class:`CalculationEvidenceSummary` with an optional
    ``trust`` field populated when the caller passes
    ``include=trust`` to ``/reaction-entries/{id}/full``. The field
    reuses :class:`TrustFragment` so a trust block embedded here is
    structurally identical to the one returned by
    ``GET /scientific/calculations/{ref}?include=trust``.
    """

    trust: TrustFragment | None = None


class ReviewDetail(str, Enum):
    """``include_review`` query parameter values."""

    summary = "summary"
    full = "full"


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class ReactionFullReadRequest(BaseModel):
    """Service-layer request for /full."""

    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    sort: str | None = None  # rejected non-None per v0 sort policy.
    include: list[str] = Field(default_factory=list)
    include_review: ReviewDetail = ReviewDetail.summary


# ---------------------------------------------------------------------------
# Per-section shapes
# ---------------------------------------------------------------------------


class ReactionAtomMapBadge(BaseModel):
    """Says whether this reaction is atom-mapped, and on whose authority.

    Present on every ``/full`` response without asking for the map itself, so
    a mapped reaction can be told from an unmapped one in a single request.
    An empty ``atom_maps`` list on the reaction-entry header means the record
    genuinely carries no map — it does not mean the section was not requested.

    ``source`` is the load-bearing field. A map produced by an algorithm reads
    back as ``inferred`` and is never presented as though a human asserted it;
    a consumer that treats the two alike is reading a claim the
    record does not make.

    ``equivalent_map_count`` is ``null`` when the depositor made no claim. It
    is **not** ``1``: symmetry makes a valid map routinely non-unique, and
    TCKDB does not canonicalise among the alternatives.

    ``reactant_atoms_mapped`` / ``product_atoms_mapped`` count the mapped
    atoms on each leg. Compare them against the participants' atom counts to
    see whether the map is complete; a partial map is accepted and says
    nothing about the atoms it omits.
    """

    transition_state_entry_id: int
    transition_state_entry_ref: str
    source: AtomMapSource
    equivalent_map_count: int | None = None
    reactant_atoms_mapped: int
    product_atoms_mapped: int
    note: str | None = None


class ReactionAtomMapPairRead(BaseModel):
    """One participant atom identified with one transition-state atom.

    ``atom_index`` counts into ``geometry_ref``; ``ts_atom_index`` counts into
    the map's transition-state geometry. Atom indices are geometry-relative,
    so neither number means anything without the geometry beside it.
    """

    side: ReactionRole
    species_entry_id: int
    species_entry_ref: str
    participant_index: int
    geometry_id: int
    geometry_ref: str
    atom_index: int
    element: str
    ts_atom_index: int


class ReactionAtomMapDetail(ReactionAtomMapBadge):
    """A full atom map: both legs, atom by atom, toward the transition state.

    Only the two legs are stored. Composing them gives reactants→products;
    that composition is deliberately not a stored record, because keeping the
    legs is what preserves which bonds break and form at the saddle point.
    """

    transition_state_geometry_id: int
    transition_state_geometry_ref: str
    pairs: list[ReactionAtomMapPairRead]


class ReactionEntrySummary(BaseModel):
    """Top-level reaction-entry header for the /full response.

    ``reaction_ref`` and ``reaction_entry_ref`` are the public
    stable handles alongside the integer IDs.

    ``atom_maps`` is always present and never gated behind an ``include``
    token: an unmapped reaction that is indistinguishable from a mapped one is
    a failure, and it would be reintroduced by making the distinction cost a
    second request.
    """

    id: int
    reaction_entry_ref: str
    reaction_id: int
    reaction_ref: str
    deposit_position: int
    equation: str = Field(
        description=(
            "The two sides of the reaction entry as it writes them, joined by `=`. It states no direction and no "
            "reversibility: the arrow of a rate is on the kinetics record (`direction`, `reversible`, `rate_orientation`)."
        )
    )
    family: str | None = None
    #: The name TCKDB shows for ``family``; null when no family is declared.
    family_display_name: str | None = None
    #: A family name outside the seeded families, as the depositor typed it; ``family`` is null then.
    depositor_supplied: ReactionEntryDepositorSupplied | None = None
    #: The family to show for this entry: the declared one, or the families the server derived when none is declared.
    family_display: ReactionFamilyDisplay | None = None
    review: RecordReviewBadge
    atom_maps: list[ReactionAtomMapBadge] = Field(default_factory=list)
    #: The families the server derives for this entry, beside the declared ``family``. Always present.
    family_derivation: ReactionFamilyDerivation | None = None


class ReactionFullSpeciesParticipant(EntryFacetFields):
    """Reactant or product side participant in /full.

    ``species_entry_ref`` is the public stable handle for the
    participant species entry.

    ``smiles`` is the *species'* graph identity, shared by every entry
    under it, so two participants that are different stereoisomers of
    one species render identically from it alone -- for example ``N=N``
    carries a ``Z`` entry and an ``E`` entry, and an
    isomerisation between them reads as running from a species to
    itself. ``species_entry_label`` is what tells them apart: ``"E"``,
    ``"Z"``, ``"excited T1"``, or ``None`` for the plain ground-state,
    stereo-unlabelled entry. Derived by
    :func:`app.services.scientific_read.species_identity.species_entry_label`.

    Note that the record's ``equation`` string is still rendered from
    ``smiles`` alone and therefore still collapses two such
    participants. Changing it would change a served value that
    consumers parse, so it is left alone here; render from
    ``species_entry_label`` if you need the equation to be unambiguous.

    ``formula`` is the Hill-notation formula RDKit derives from ``smiles``
    (``app.services.scientific_read.common.molecular_formula_expr``, the
    same expression the species surface serves); ``null`` when ``smiles``
    fails to parse. ``stoichiometry`` is how many times THIS species entry occurs on this side of the entry's own
    equation (``H + H -> H2`` serves the one H entry once, with ``stoichiometry`` 2). A deposit stores one
    structure-participant row per occurrence; each distinct entry is served once per side, so a consumer that sums
    ``stoichiometry`` over the rows gets the right count. It is the entry's count, not the species-level coefficient
    (two entries of one species on one side each keep their own).
    """

    species_entry_id: int
    species_entry_ref: str
    species_entry_label: str | None = None
    smiles: str
    formula: str | None = None
    stoichiometry: int
    participant_index: int
    review: RecordReviewBadge


class ReactionFullSpecies(BaseModel):
    """Species sub-section."""

    reactants: list[ReactionFullSpeciesParticipant]
    products: list[ReactionFullSpeciesParticipant]


class TransitionStateCalculationSlot(BaseModel):
    """One calculation slot within the TS sub-record (ts_opt, ts_freq, etc.).

    ``calculation_ref`` is the public stable handle alongside
    ``calculation_id``.

    ``energy_hartree`` is the one energy quantity this calculation's own
    result row canonically holds, in the fixed hartree unit every
    ``calc_*_result`` energy column already uses (``docs/unit_policy.md``)
    -- read from the same columns
    :func:`app.services.scientific_read.calculations._build_sp_summary` /
    ``_build_opt_summary`` project on ``GET /scientific/calculations/{ref}``,
    never a second, independently-derived number:

    - ``sp``: ``calc_sp_result.electronic_energy_hartree``.
    - ``opt``: ``calc_opt_result.final_energy_hartree`` -- populated only
      when the optimisation itself recorded a converged energy; many
      opt rows do not.
    - ``freq``, ``irc``, ``path_search`` (``ts_guess``): always ``None``.
      None of those result tables carry an energy of the calculation
      itself -- ``calc_freq_result`` carries a zero-point *correction*,
      not an electronic energy, and ``calc_scan_result``'s
      ``zero_energy_reference_hartree`` is a scan reference point, not
      this calculation's own energy.

    ``None`` here means "this calculation's result row has nothing to
    report" -- a calculation with no result row at all and a result row
    whose energy column is itself null both serve ``None``, never ``0``.

    ``review`` is this calculation's own review badge: the same
    ``RecordReviewStatus`` vocabulary and the same
    :func:`app.services.scientific_read.common.fetch_review_badges`
    lookup (keyed by ``SubmissionRecordType.calculation`` and this
    calculation's id) that produces ``CalculationCoreBlock.review`` on
    ``GET /scientific/calculations/{ref}`` -- never a status borrowed
    from the owning TS entry or the reaction entry.
    """

    calculation_id: int
    calculation_ref: str
    type: str
    method: str | None = None  # populated for path-search calcs
    energy_hartree: float | None = None
    review: RecordReviewBadge


class TransitionStateDependency(BaseModel):
    """Edge in the TS calculation dependency graph.

    ``parent_calculation_ref`` and ``child_calculation_ref`` are
    the public stable handles alongside the integer IDs.
    """

    parent_calculation_id: int
    parent_calculation_ref: str
    child_calculation_id: int
    child_calculation_ref: str
    role: str


class TransitionStateInFull(BaseModel):
    """Transition-state record embedded in /full.

    Carries the public refs that let a caller navigate to the new
    scientific TS read surface:

    - ``transition_state_ref`` → ``GET /scientific/transition-states/{ref}``
    - ``transition_state_entry_ref`` →
      ``GET /scientific/transition-state-entries/{ref}``
    - ``calculations[*].calculation_ref`` →
      ``GET /scientific/calculations/{ref}``

    ``transition_state_ref`` is ``null`` under ``?profile=curated`` when the owning transition state is below the review
    floor: the entry stays in the response and only its owner ref (and id) is withheld.

    Integer ``*_id`` siblings are policy-gated. ``status``
    and ``evidence_summary`` mirror the corresponding fields on
    :class:`ScientificTransitionStateEntryRecord` so the
    full-response block lines up byte-for-byte with the per-entry
    detail endpoint (same counts, same booleans, same status enum).

    ``trust`` is populated only when the caller passes ``include=trust``
    to ``/reaction-entries/{id}/full``. It reuses
    :class:`TransitionStateTrustFragment` so a trust block embedded here is
    structurally identical to the one returned by
    ``GET /scientific/transition-state-entries/{ref}?include=trust``
    (rubric ``computed_transition_state``), with one difference by design:
    this document lists the reaction's entries, so its
    ``structure_assessment.status`` is ``not_assessed_on_lists`` where the
    single-entry detail read runs the assessment.
    """

    transition_state_id: int | None = None
    #: The owning transition state. ``null`` under ``?profile=curated`` when that transition state is below
    #: the review floor: the entry stays in the response, only its owner ref is withheld.
    transition_state_ref: str | None
    transition_state_entry_id: int
    transition_state_entry_ref: str
    status: TransitionStateEntryStatus | None = None
    review: RecordReviewBadge
    evidence_summary: TransitionStateEntryEvidenceSummary
    calculations: dict[str, TransitionStateCalculationSlot] = Field(default_factory=dict)
    dependencies: list[TransitionStateDependency] = Field(default_factory=list)
    trust: TransitionStateTrustFragment | None = None


# ---------------------------------------------------------------------------
# Path-section items (scan / IRC / path-search) — summary-only
# ---------------------------------------------------------------------------
#
# Each item is a per-calculation projection that mirrors the
# corresponding ``include=scan|irc|path_search`` heavy-include block on
# the calculation detail endpoint. The `summary` field is **byte-identical**
# to ``record.scan|irc|path_search`` from the calc detail endpoint;
# the path-data point arrays remain available **only** behind the
# specialized endpoints below (the ``endpoint`` field is a public
# navigation hint, not a payload):
#
# - ``GET /api/v1/scientific/calculations/{ref}/scan``
# - ``GET /api/v1/scientific/calculations/{ref}/irc``
# - ``GET /api/v1/scientific/calculations/{ref}/path-search``


class ReactionFullScanItem(BaseModel):
    """One scan calculation embedded under ``/full?include=scans``.

    ``summary`` is the same shape that
    ``GET /scientific/calculations/{ref}?include=scan`` returns under
    ``record.scan`` — coordinate list + result-row fields + bounded
    aggregates. No per-point arrays, no coordinate-value rows, no XYZ.
    ``endpoint`` carries the ref-based navigation hint for the
    specialized full-data endpoint.
    """

    calculation_id: int | None = None
    calculation_ref: str
    endpoint: str
    summary: CalculationScanSummary | None = None


class ReactionFullIRCItem(BaseModel):
    """One IRC calculation embedded under ``/full?include=irc``.

    ``summary`` is byte-identical to
    ``GET /scientific/calculations/{ref}?include=irc`` under
    ``record.irc``. Per-point arrays live behind the specialized
    ``/irc`` endpoint.
    """

    calculation_id: int | None = None
    calculation_ref: str
    endpoint: str
    summary: CalculationIRCSummary | None = None


class ReactionFullPathSearchItem(BaseModel):
    """One path-search calculation embedded under ``/full?include=path_search``.

    ``summary`` is byte-identical to
    ``GET /scientific/calculations/{ref}?include=path_search`` under
    ``record.path_search``. Per-point arrays live behind the
    specialized ``/path-search`` endpoint.
    """

    calculation_id: int | None = None
    calculation_ref: str
    endpoint: str
    summary: CalculationPathSearchSummary | None = None


class ReactionFullCalculationArtifacts(BaseModel):
    """Artifact metadata grouped by owning calculation, embedded under
    ``/reaction-entries/{id}/full?include=artifacts``.

    Each entry covers one calculation reachable through the reaction's
    TS graph that has at least one artifact row. The per-artifact
    ``artifacts`` list is byte-identical to ``record.artifacts`` from
    ``GET /scientific/calculations/{ref}?include=artifacts`` — same
    ``CalculationArtifactSummary`` shape, same ordering.

    internal-id policy gates both ``calculation_id`` and the
    per-row ``artifact_id`` (stripped recursively by
    :func:`apply_internal_ids_visibility`). Public refs and storage
    URIs are always present; **never** does this surface inline body
    bytes, content, file data, or downloadable URLs — clients resolve
    ``uri`` through the artifact service when (and if) they need the
    bytes.
    """

    calculation_id: int | None = None
    calculation_ref: str
    calculation_type: CalculationType | None = None
    artifacts: list[CalculationArtifactSummary] = Field(default_factory=list)


class ReactionFullConformerGroupItem(BaseModel):
    """One conformer-group projection embedded under
    ``/reaction-entries/{id}/full?include=conformers``.

    The block is summary-safe: it carries the same per-group bounded
    projection that the default ``/scientific/conformer-groups/{ref}``
    detail response produces (core block + observations summary +
    evidence summary + selection summary + available_sections),
    **never** observation lists, calculation lists, geometry links, or
    review history. Callers who want those follow ``endpoint`` to the
    detail endpoint:

    ``GET /scientific/conformer-groups/{conformer_group_ref}?include=all``

    internal-id policy gates ``conformer_group_id`` (and every
    nested ``*_id`` inside the summary blocks).
    """

    conformer_group_id: int | None = None
    conformer_group_ref: str
    endpoint: str
    conformer_group: ConformerGroupCoreBlock
    observations_summary: ConformerObservationsSummary
    evidence_summary: ConformerGroupEvidenceSummary
    selection_summary: list[ConformerSelectionSummary] = Field(default_factory=list)
    available_sections: AvailableConformerSections


class ReactionFullSpeciesConformers(BaseModel):
    """Conformer groups for one reaction-entry participant species.

    Participants are addressed via ``species_entry_ref`` (the entry the
    reaction-entry actually carries — not the species concept), with
    ``species_ref`` available as the parent species pointer.

    ``role`` (``reactant`` / ``product``) and ``participant_index``
    come from the ``reaction_entry_structure_participant`` row and let
    the caller render the group on the right side of the equation
    without re-querying.

    Participants with no conformer groups are still listed, with
    ``conformer_groups = []`` — symmetric with how the bounded
    available-sections / summary blocks elsewhere distinguish "section
    was requested but empty" from "section was not requested".
    """

    species_id: int | None = None
    species_ref: str
    species_entry_id: int | None = None
    species_entry_ref: str
    role: ReactionRole
    participant_index: int
    conformer_groups: list[ReactionFullConformerGroupItem] = Field(default_factory=list)
    #: Conformer groups made only of constrained optimisations (the points along a reaction path) that ``conformer_groups`` leaves out.
    constrained_groups_omitted: int = 0


class ReactionFullNetworkMembership(BaseModel):
    """One pressure-dependent network this reaction entry is admitted to.

    Built from ``network_reaction`` rows for the entry via
    :func:`app.services.scientific_read.networks.build_network_record` (the
    same builder ``GET /scientific/networks/{ref}`` uses), so
    ``solve_temperature_min_k`` / ``solve_temperature_max_k`` /
    ``solve_pressure_min_bar`` / ``solve_pressure_max_bar`` are the union
    envelope over that network's ``network_solve`` rows and
    ``channel_count`` is the network's total channel count -- not scoped
    to channels this particular reaction entry participates in, because a
    channel does not carry a single reaction-entry owner.

    ``[]`` means the entry has been checked against every network in the
    archive and admitted to none; the section is entirely absent when
    ``include=networks`` was not requested. See
    :class:`ScientificReactionFullResponse`'s docstring for the
    absent/null/populated contract this section follows.
    """

    network_ref: str
    name: str | None = None
    solve_temperature_min_k: float | None = None
    solve_temperature_max_k: float | None = None
    solve_pressure_min_bar: float | None = None
    solve_pressure_max_bar: float | None = None
    channel_count: int
    review: RecordReviewBadge


class ReviewRecordEntry(BaseModel):
    """Audit-array entry returned only when ``include_review=full``."""

    record_type: str
    record_id: int
    status: RecordReviewStatus
    reviewed_at: datetime | None = None


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed query."""

    include: list[str]
    include_review: ReviewDetail


class ScientificReactionFullResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/reaction-entries/{id}/full.

    Sections that are not in the ``include`` set are omitted entirely.
    Sections that are in the ``include`` set are always present (collections
    as ``[]``, objects as ``null`` when empty). This document said so for a
    long time before it was true; the eleven include-gated sections below
    are stripped at the response seam by ``REACTION_FULL_SECTIONS``, which
    needs the ``document`` scope because they sit at the root rather than
    under a ``record`` key.

    ``include`` **replaces** the defaults rather than extending them: a bare
    request resolves to ``species``, ``kinetics``, ``transition_states`` and
    ``networks``, and ``?include=irc`` resolves to ``irc`` alone. Under the
    old shape that silently nulled three sections a caller was still
    expecting; now they are absent and ``request.include`` says why.

    ``review_records`` is the one exception and is deliberately not one of
    the eleven. It is produced by the separate ``include_review`` query
    parameter, not by any include token, so it keeps its ``null`` when the
    caller asked for ``include_review=summary`` — an include-driven strip has
    nothing true to say about a field a different parameter governs, and
    ``request.include_review`` is echoed beside ``request.include`` so a
    reader can tell the two states apart.
    """

    request: RequestEcho
    reaction_entry: ReactionEntrySummary
    review_summary: ReviewStatusSummary

    # Always present when ``include`` covers them; absent otherwise.
    species: ReactionFullSpecies | None = None
    kinetics: list[KineticsRecord] | None = None
    transition_states: list[TransitionStateInFull] | None = None
    calculations: list[ReactionFullCalculationEvidenceSummary] | None = None
    path_search: list[ReactionFullPathSearchItem] | None = None
    irc: list[ReactionFullIRCItem] | None = None
    scans: list[ReactionFullScanItem] | None = None
    conformers: list[ReactionFullSpeciesConformers] | None = None
    artifacts: list[ReactionFullCalculationArtifacts] | None = None
    # The per-atom legs. ``reaction_entry.atom_maps`` already says whether a
    # map exists and how it was obtained; this section is the map itself, which
    # is per-atom and therefore opt-in.
    atom_map: list[ReactionAtomMapDetail] | None = None
    # Pressure-dependent network admission. See
    # ReactionFullNetworkMembership for the three-state contract.
    networks: list[ReactionFullNetworkMembership] | None = None

    # Present only when include_review=full.
    review_records: list[ReviewRecordEntry] | None = None
