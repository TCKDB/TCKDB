"""Service implementation for /api/v1/scientific/reactions/search.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.chemistry.reaction_family_display import reaction_family_display_name
from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationType,
    EntryOrientation,
    ReactionOrientationQuery,
    ReactionRole,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
    ReactionFamily,
)
from app.db.models.reaction_atom_map import ReactionAtomMap
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionState
from app.schemas.reads.depositor_supplied import reaction_entry_depositor_supplied
from app.schemas.reads.scientific_common import (
    REVIEW_RANK,
    RecordReviewBadge,
    browse_order,
)
from app.schemas.reads.scientific_reaction_family import FamilyFilterReport, FamilyMatch
from app.schemas.reads.scientific_reactions import (
    ReactionAvailability,
    ReactionMatchMode,
    ReactionParticipantSummary,
    ReactionsBrowseRequest,
    ReactionScientificRecord,
    ReactionSearchRequest,
    RequestEcho,
    ScientificReactionSearchResponse,
)
from app.services.reaction_family_derivation import derive_for_entries, origin_of
from app.services.reaction_family_storage import (
    FamilyFilterClassification,
    classify_for_family_filter,
    family_displays,
)
from app.services.reaction_orientation import entry_readings, named_entry_orientation, same_species_orientation
from app.services.scientific_read import reference_tier
from app.services.scientific_read.common import (
    build_pagination,
    fetch_review_badges,
    linked_evidence_predicate,
    molecular_formula_expr,
    reject_client_sort,
    review_floor_predicate,
    review_summary,
    validate_includes,
    validate_pagination,
    visible_statuses,
    where_visible,
)
from app.services.scientific_read.handles import (
    NO_MATCH,
    reconcile_reaction_entry_pair,
    reconcile_reaction_pair,
)
from app.services.scientific_read.hidden_by_default import (
    hidden_by_default_from_statuses,
    record_hidden_by_default,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.keyset import Paging
from app.services.scientific_read.named_entries import (
    NamedEntries,
    refuse_refs_off_the_reaction,
    resolve_named_entries,
    slots_with_named,
)
from app.services.scientific_read.reaction_participants import collapse_occurrences, format_reaction_equation
from app.services.scientific_read.record_energy_levels import capped_levels, kinetics_energy_lot_ids, listed_record_ids
from app.services.scientific_read.species_identity import (
    ENTRY_FACET_COLUMNS,
    STEREO_DISPLAY,
    entry_facets_of,
    species_entry_label_for,
)
from app.services.scientific_read.structure_query import query_identity_and_charge

_LEGAL_INCLUDE_TOKENS: set[str] = {
    "kinetics",
    "transition_states",
    "species",
    "review",
    "internal_ids",
    "all",
}
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids"}

_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")

CODE_ORIENTATION_REQUIRES_REACTION_SIDES = "orientation_requires_reaction_sides"


def search_reactions(
    session: Session, request: ReactionSearchRequest, *, scope_entries: bool = False, entry_wall: bool = False
) -> ScientificReactionSearchResponse:
    """Discover reaction entries by reactants/products with availability + trust.

    ``orientation`` says how a returned entry may be written relative to the query: ``as_queried`` (query
    reactants among the entry's reactants, query products among its products), ``opposite`` (the swap) or
    ``any`` (default).

    ``match`` is the orthogonal axis and defaults to ``contains``: every
    queried species must appear in that role, and a side the caller left
    empty constrains nothing. So ``reactants=NN`` answers "what consumes
    hydrazine?" rather than "what turns hydrazine into nothing?", which
    has no answer.
    ``match=exact`` restores multiset equality on both sides for callers who
    want precisely one equation and do not hold its ``reaction_ref``.
    Containment is set-based, not multiset; see
    :class:`~app.schemas.reads.scientific_reactions.ReactionMatchMode`.

    Display order: ``review_rank ASC,
    created_at DESC, id DESC``. Whether an entry has kinetics or a transition
    state is a filter (``has_kinetics``, ``has_transition_state``), never a
    ranking key. Client-supplied ``sort=`` is rejected.

    :param session: SQLAlchemy session.
    :param request: Parsed request model.
    :param entry_wall: Leave the entries that exist only for reference records out of the list (and count them), or in
        the reference list, one of them. A request that names ``reaction_entry_ref`` reads one entry and is not walled.
    :returns: ``ScientificReactionSearchResponse`` Pydantic model.
    :raises ValueError: 422 for sort/include/pagination validation failures.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    paging = Paging("/scientific/reactions/search", request, offset=offset, limit=limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/reactions/search",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    # Explicit reaction/reaction_entry refs are valid identifier
    # sources. Resolve them first so we can short-circuit (NO_MATCH) and
    # so we know whether the caller supplied any identifier at all.
    reaction_pair = reconcile_reaction_pair(
        session, id_value=None, ref_value=request.reaction_ref
    )
    reaction_entry_pair = reconcile_reaction_entry_pair(
        session, id_value=None, ref_value=request.reaction_entry_ref
    )
    if reaction_pair is NO_MATCH or reaction_entry_pair is NO_MATCH:
        return _empty_response(request, includes, offset, limit)
    reaction_ref_id: int | None = reaction_pair  # type: ignore[assignment]
    reaction_entry_ref_id: int | None = reaction_entry_pair  # type: ignore[assignment]
    walled = entry_wall and reaction_entry_ref_id is None and reference_tier.wall_active()
    if entry_wall and reaction_entry_ref_id is not None and reference_tier.listing_is_reference():
        return _empty_response(request, includes, offset, limit)
    if walled:
        reference_tier.record_reference_entry_count(0, scope="reaction_entry")

    has_participant_identifier = bool(
        request.reactants or request.products or request.reactant_entry_refs or request.product_entry_refs
    )
    if (
        not has_participant_identifier
        and reaction_ref_id is None
        and reaction_entry_ref_id is None
    ):
        # F6: a request that supplies neither a chemistry filter nor an
        # explicit ref is the anonymous-enumeration shape. Reject with
        # a stable code so clients can branch on it.
        raise ValueError(
            "missing_reaction_search_filter: at least one of "
            "{reactants, products, reactant_entry_refs, product_entry_refs, reaction_ref, reaction_entry_ref} "
            "is required to scope a reaction search."
        )

    # Resolve reactant / product SMILES to species IDs.
    reactant_species_ids = _resolve_smiles_to_species_ids(
        session, request.reactants
    )
    product_species_ids = _resolve_smiles_to_species_ids(
        session, request.products
    )

    if request.reactants and len(reactant_species_ids) != len(request.reactants):
        return _empty_response(request, includes, offset, limit)
    if request.products and len(product_species_ids) != len(request.products):
        return _empty_response(request, includes, offset, limit)

    # A named species entry finds the reactions of its species, and orients each result at entry level.
    named_entries = resolve_named_entries(session, request.reactant_entry_refs, request.product_entry_refs)
    if named_entries is None:
        return _empty_response(request, includes, offset, limit)
    if named_entries:
        reactant_species_ids, product_species_ids = slots_with_named(  # type: ignore[assignment]
            named_entries, reactant_species_ids, product_species_ids
        )
        scope = [
            *([ReactionEntry.id == reaction_entry_ref_id] if reaction_entry_ref_id is not None else []),
            *([ReactionEntry.reaction_id == reaction_ref_id] if reaction_ref_id is not None else []),
        ]
        if scope:
            refuse_refs_off_the_reaction(
                session, named_entries, session.scalars(select(ReactionEntry.id).where(*scope)).all()
            )

    if has_participant_identifier:
        # Find reaction entries whose participants match the requested set
        # in the appropriate orientation(s).
        candidate_entry_ids = _find_matching_reaction_entry_ids(
            session,
            reactant_species_ids=reactant_species_ids,
            product_species_ids=product_species_ids,
            orientation=request.orientation,
            match=request.match,
        )
        # Narrow the participant-derived candidate set with
        # the explicit ref filters in SQL, so we still pay only one
        # round-trip.
        if reaction_entry_ref_id is not None:
            candidate_entry_ids = [
                eid for eid in candidate_entry_ids if eid == reaction_entry_ref_id
            ]
        if reaction_ref_id is not None and candidate_entry_ids:
            keep = set(
                session.scalars(
                    select(ReactionEntry.id).where(
                        ReactionEntry.id.in_(candidate_entry_ids),
                        ReactionEntry.reaction_id == reaction_ref_id,
                    )
                ).all()
            )
            candidate_entry_ids = [eid for eid in candidate_entry_ids if eid in keep]
        if named_entries and candidate_entry_ids:
            candidate_entry_ids = _entries_holding_named(
                session, candidate_entry_ids, named_entries, request.orientation
            )
    else:
        # F6: no participant filter → build the candidate set from the
        # explicit ref filters using SQL ``WHERE`` rather than scanning
        # every reaction_entry id into memory.
        ref_filters = []
        if reaction_entry_ref_id is not None:
            ref_filters.append(ReactionEntry.id == reaction_entry_ref_id)
        if reaction_ref_id is not None:
            ref_filters.append(ReactionEntry.reaction_id == reaction_ref_id)
        # ``ref_filters`` is non-empty here because the earlier
        # missing_reaction_search_filter check guarantees at least one
        # of these refs is set when no participant filter is supplied.
        candidate_entry_ids = list(
            session.scalars(select(ReactionEntry.id).where(*ref_filters)).all()
        )

    if not candidate_entry_ids:
        return _empty_response(request, includes, offset, limit)

    # Bulk-load reaction entries with their parent ChemReaction.
    entries = session.scalars(
        select(ReactionEntry).where(ReactionEntry.id.in_(candidate_entry_ids))
    ).all()
    chem_reactions = {
        cr.id: cr
        for cr in session.scalars(
            select(ChemReaction).where(
                ChemReaction.id.in_({e.reaction_id for e in entries})
            )
        ).all()
    }
    # An entry that stayed on a merged-away reaction is not a live record.
    entries = [e for e in entries if chem_reactions[e.reaction_id].merged_into_chem_reaction_id is None]

    # Filter by family if requested.
    family_filter: _FamilyFilter | None = None
    if request.family is not None:
        family = session.scalar(
            select(ReactionFamily).where(ReactionFamily.name == request.family)
        )
        if family is None:
            return _empty_response(request, includes, offset, limit)
        family_filter = _FamilyFilter.of(session, family, entries)
        entries = family_filter.candidates(entries)
    if walled:
        entries, reference_only = reference_tier.apply_entry_wall(session, SubmissionRecordType.reaction_entry, entries)
        if family_filter is not None:
            reference_only = family_filter.considered(reference_only)
        reference_tier.count_reference_entries(
            session,
            SubmissionRecordType.reaction_entry,
            reference_only,
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        )
    if not entries:
        return _empty_response(
            request,
            includes,
            offset,
            limit,
            family_filter=family_filter.report([], []) if family_filter is not None else None,
        )

    # Bulk fetch review badges for the entries.
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.reaction_entry,
        record_ids=[e.id for e in entries],
    )
    visible = visible_statuses(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    if scope_entries:
        # The caller searches RECORDS on these entries: an entry is a scoping parent and never withholds one.
        visible = set(RecordReviewStatus)
    unconsidered: list[ReactionEntry] = []
    if family_filter is not None:
        entries, unconsidered = family_filter.set_aside_unconsidered(entries)
        unconsidered = [e for e in unconsidered if badges[e.id].status in visible]
    if not scope_entries:
        record_hidden_by_default(
            hidden_by_default_from_statuses(
                (badges[e.id].status for e in entries),
                include_rejected=request.include_rejected,
                include_deprecated=request.include_deprecated,
                min_review_status=request.min_review_status,
            )
        )
    entries = [e for e in entries if badges[e.id].status in visible]
    entries = paging.snapshot(entries, id_of=lambda e: e.id)
    family_report = family_filter.report(entries, unconsidered) if family_filter is not None else None

    if not entries:
        return _empty_response(request, includes, offset, limit, family_filter=family_report)

    # Bulk fetch participants and availability for surviving entries.
    participants_by_entry = _load_participants(session, [e.id for e in entries])
    species_by_entry = _entry_species_ids(session, [e.id for e in entries])
    all_participant_species_entry_ids = {
        se
        for participants in participants_by_entry.values()
        for se, _, _ in participants
    }
    smiles_by_entry_species = _resolve_participant_smiles(
        session, all_participant_species_entry_ids
    )
    formulas_by_entry_species = _resolve_participant_formulas(
        session, all_participant_species_entry_ids
    )
    refs_by_entry_species = _resolve_participant_refs(
        session, all_participant_species_entry_ids
    )
    species_refs_by_entry_species = _resolve_participant_species_refs(session, all_participant_species_entry_ids)
    labels_by_entry_species = _resolve_participant_labels(
        session, all_participant_species_entry_ids
    )
    species_id_by_entry_species = _resolve_participant_species_ids(
        session, all_participant_species_entry_ids
    )
    availability_by_entry = _compute_availability(session, [e.id for e in entries])

    # How each entry is written relative to the query.
    entry_orientation_by_entry: dict[int, EntryOrientation | None] = {}
    for e in entries:
        entry_orientation_by_entry[e.id] = _entry_orientation(
            entry_species=species_by_entry[e.id],
            entry_entries=_participant_entries(participants_by_entry[e.id]),
            reactant_species_ids=reactant_species_ids,
            product_species_ids=product_species_ids,
            named_entries=named_entries,
            requested=request.orientation,
            match=request.match,
        )

    family_name_by_id: dict[int, str] = {}
    family_ids = {
        e.reaction_family_id
        for e in entries
        if e.reaction_family_id is not None
    }
    if family_ids:
        family_name_by_id = {
            f.id: f.name
            for f in session.scalars(
                select(ReactionFamily).where(ReactionFamily.id.in_(family_ids))
            ).all()
        }

    records = _materialize_and_sort_reaction_records(
        entries=entries,
        chem_reactions=chem_reactions,
        participants_by_entry=participants_by_entry,
        refs_by_entry_species=refs_by_entry_species,
        species_refs_by_entry_species=species_refs_by_entry_species,
        labels_by_entry_species=labels_by_entry_species,
        smiles_by_entry_species=smiles_by_entry_species,
        formulas_by_entry_species=formulas_by_entry_species,
        species_id_by_entry_species=species_id_by_entry_species,
        badges=badges,
        availability_by_entry=availability_by_entry,
        entry_orientation_by_entry=entry_orientation_by_entry,
        family_name_by_id=family_name_by_id,
        deposit_position_by_entry=reaction_entry_deposit_positions(session, [e.id for e in entries]),
    )

    summary = review_summary(badges[e.id] for e in entries)

    page = paging.window(records, key_of=_reaction_key({e.id: e.created_at for e in entries}))
    returned_records = _with_family_derivations(session, page.items, family_filter)

    return ScientificReactionSearchResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=summary,
        records=returned_records,
        family_filter=family_report,
        pagination=build_pagination(
            offset=offset,
            limit=limit,
            returned=len(returned_records),
            total=page.total,
            page=page,
        ),
        **page.envelope(),
    )


def browse_reactions(
    session: Session, request: ReactionsBrowseRequest, *, entry_wall: bool = False
) -> ScientificReactionSearchResponse:
    """List reaction entries with no filter required, for a catalogue page.

    See ``/scientific/reactions/browse``. This is the identifier-free
    catalogue read :func:`search_reactions` deliberately cannot serve:
    that function's ``missing_reaction_search_filter`` 422 keeps an
    accidental unbounded scan off a route whose other callers rely on it
    staying an exact/participant lookup. Relaxing that guard in place
    would make one route mean two different things depending on which
    query parameters happened to be present, so this is a sibling
    function and route instead -- the same relationship
    ``browse_transition_states`` has to ``search_transition_states``.

    Downstream of "which candidate reaction entries" this shares every
    helper with :func:`search_reactions` verbatim: SMILES resolution
    (:func:`_resolve_smiles_to_species_ids`), participant matching
    (:func:`_find_matching_reaction_entry_ids`), the bulk
    participant/availability loaders, and
    :func:`_materialize_and_sort_reaction_records` -- so a browse record
    and a search record are byte-identical in shape
    (:class:`ReactionScientificRecord`). ``has_kinetics`` /
    ``has_transition_state`` are query-time projections rather than
    stored columns, so they narrow the candidate set in Python once
    availability has been bulk-computed, the same way ``family`` narrows
    once ``ChemReaction`` rows are loaded.

    With neither ``reactant_smiles`` nor ``product_smiles`` supplied, the
    candidate set is every ``reaction_entry`` row in the corpus -- the gap
    this endpoint exists to close (``reactions/search`` has no unfiltered
    form).

    ``reactant_smiles`` / ``product_smiles`` are each matched as **one group against a single side** of a stored
    entry, under ``request.orientation`` (default ``as_queried``, see
    :class:`~app.schemas.reads.scientific_reactions.ReactionsBrowseRequest`). A group mixing a reactant and a product
    of one entry matches neither way.

    Partial resolution is a hard empty, not a degraded match: if any
    SMILES in either list fails to resolve to a species TCKDB has on
    file, the response is ``[]``. Silently matching only the SMILES that
    *did* resolve would answer a query the caller did not ask (fewer
    required species than they supplied) and serve it as if it were the
    one they did -- a wrong answer presented as a right one. Concretely:
    :func:`_resolve_smiles_to_species_ids` *preserves* duplicates and
    ordering -- it drops only the occurrences that fail to resolve, so
    its output is index/count-aligned with the raw request list -- which
    is what lets the length check below compare
    ``len(reactant_species_ids)`` directly against
    ``len(request.reactant_smiles)`` (no de-duplication needed first) and
    have the mismatch mean exactly "some requested SMILES occurrence did
    not resolve", with or without duplicates in the query. This mirrors
    the identical check :func:`search_reactions` already makes against
    ``request.reactants`` / ``request.products``.

    :param session: SQLAlchemy session.
    :param request: Parsed request model.
    :param entry_wall: Leave the entries that exist only for reference records out of the list (and count them), or in
        the reference list, one of them.
    :returns: ``ScientificReactionSearchResponse`` — same envelope shape
        ``search_reactions`` returns.
    :raises ValueError: 422 for pagination validation failures.
    """
    walled = entry_wall and reference_tier.wall_active()
    if walled:
        reference_tier.record_reference_entry_count(0, scope="reaction_entry")
    offset, limit = validate_pagination(request.offset, request.limit)
    if (
        not request.reactant_smiles
        and not request.product_smiles
        and request.orientation in (ReactionOrientationQuery.as_queried, ReactionOrientationQuery.opposite)
    ):
        raise CodedValueError(
            CODE_ORIENTATION_REQUIRES_REACTION_SIDES,
            f"orientation={request.orientation.value} needs reactant_smiles or product_smiles: an orientation says "
            "how an entry is written relative to the sides a query names. Name a side, or leave orientation out.",
            context={"orientation": request.orientation.value},
        )
    paging = Paging("/scientific/reactions/browse", request, offset=offset, limit=limit)

    reactant_species_ids = _resolve_smiles_to_species_ids(
        session, request.reactant_smiles
    )
    product_species_ids = _resolve_smiles_to_species_ids(
        session, request.product_smiles
    )
    # Correctness trap: with a LIST, "some ids resolved" is not "all ids
    # resolved". A reaction_entry can only ever contain species TCKDB has,
    # so any unresolved SMILES on a side makes that side unsatisfiable --
    # the whole response must be empty, not narrowed to the SMILES that did
    # resolve (which would silently drop a caller-required species from an
    # AND query and return a wrong answer that looks like a right one).
    # No de-duplication is needed first: `_resolve_smiles_to_species_ids`
    # preserves duplicates and skips only unresolved occurrences, so its
    # output length compared against the raw request list's length is
    # already exactly "did every occurrence resolve" -- the same check
    # `search_reactions` makes against `request.reactants` / `.products`.
    if request.reactant_smiles and len(reactant_species_ids) != len(
        request.reactant_smiles
    ):
        return _empty_browse_response(request, offset, limit)
    if request.product_smiles and len(product_species_ids) != len(
        request.product_smiles
    ):
        return _empty_browse_response(request, offset, limit)

    if reactant_species_ids or product_species_ids:
        candidate_entry_ids = _find_matching_reaction_entry_ids(
            session,
            reactant_species_ids=reactant_species_ids,
            product_species_ids=product_species_ids,
            orientation=request.orientation,
            match=ReactionMatchMode.contains,
        )
    else:
        # No structure filter at all: every reaction_entry row is a
        # candidate -- the unfiltered listing ``reactions/search`` cannot
        # serve.
        candidate_entry_ids = list(
            session.scalars(select(ReactionEntry.id)).all()
        )

    if not candidate_entry_ids:
        return _empty_browse_response(request, offset, limit)

    entries = session.scalars(
        select(ReactionEntry).where(ReactionEntry.id.in_(candidate_entry_ids))
    ).all()
    chem_reactions = {
        cr.id: cr
        for cr in session.scalars(
            select(ChemReaction).where(
                ChemReaction.id.in_({e.reaction_id for e in entries})
            )
        ).all()
    }
    entries = [e for e in entries if chem_reactions[e.reaction_id].merged_into_chem_reaction_id is None]

    family_filter: _FamilyFilter | None = None
    if request.family is not None:
        family = session.scalar(
            select(ReactionFamily).where(ReactionFamily.name == request.family)
        )
        if family is None:
            return _empty_browse_response(request, offset, limit)
        family_filter = _FamilyFilter.of(session, family, entries)
        entries = family_filter.candidates(entries)
    if walled:
        entries, reference_only = reference_tier.apply_entry_wall(session, SubmissionRecordType.reaction_entry, entries)
        if family_filter is not None:
            reference_only = family_filter.considered(reference_only)
        if reference_only and (request.has_kinetics is not None or request.has_transition_state is not None):
            # The same availability filters the listing applies below, so the count equals the reference list.
            availability = _compute_availability(session, [e.id for e in reference_only])
            reference_only = [
                e
                for e in reference_only
                if request.has_kinetics in (None, availability[e.id].has_kinetics)
                and request.has_transition_state in (None, availability[e.id].has_transition_state)
            ]
        reference_tier.count_reference_entries(
            session,
            SubmissionRecordType.reaction_entry,
            reference_only,
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        )
    if not entries:
        return _empty_browse_response(
            request, offset, limit, family_filter=family_filter.report([], []) if family_filter is not None else None
        )

    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.reaction_entry,
        record_ids=[e.id for e in entries],
    )
    visible = visible_statuses(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    unconsidered: list[ReactionEntry] = []
    if family_filter is not None:
        entries, unconsidered = family_filter.set_aside_unconsidered(entries)
        unconsidered = [e for e in unconsidered if badges[e.id].status in visible]
        if unconsidered and (request.has_kinetics is not None or request.has_transition_state is not None):
            # The same availability filters the listing applies below, so the count is of entries it would list.
            unavailable = _compute_availability(session, [e.id for e in unconsidered])
            unconsidered = [
                e
                for e in unconsidered
                if request.has_kinetics in (None, unavailable[e.id].has_kinetics)
                and request.has_transition_state in (None, unavailable[e.id].has_transition_state)
            ]
    record_hidden_by_default(
        hidden_by_default_from_statuses(
            (badges[e.id].status for e in entries),
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        )
    )
    entries = [e for e in entries if badges[e.id].status in visible]
    entries = paging.snapshot(entries, id_of=lambda e: e.id)
    if not entries:
        return _empty_browse_response(
            request,
            offset,
            limit,
            family_filter=family_filter.report([], unconsidered) if family_filter is not None else None,
        )

    availability_by_entry = _compute_availability(session, [e.id for e in entries])
    if request.has_kinetics is not None:
        entries = [
            e
            for e in entries
            if availability_by_entry[e.id].has_kinetics == request.has_kinetics
        ]
    if request.has_transition_state is not None:
        entries = [
            e
            for e in entries
            if availability_by_entry[e.id].has_transition_state
            == request.has_transition_state
        ]
    family_report = family_filter.report(entries, unconsidered) if family_filter is not None else None
    if not entries:
        return _empty_browse_response(request, offset, limit, family_filter=family_report)

    participants_by_entry = _load_participants(session, [e.id for e in entries])
    species_by_entry = _entry_species_ids(session, [e.id for e in entries])
    all_participant_species_entry_ids = {
        se
        for participants in participants_by_entry.values()
        for se, _, _ in participants
    }
    smiles_by_entry_species = _resolve_participant_smiles(
        session, all_participant_species_entry_ids
    )
    formulas_by_entry_species = _resolve_participant_formulas(
        session, all_participant_species_entry_ids
    )
    refs_by_entry_species = _resolve_participant_refs(
        session, all_participant_species_entry_ids
    )
    species_refs_by_entry_species = _resolve_participant_species_refs(session, all_participant_species_entry_ids)
    labels_by_entry_species = _resolve_participant_labels(
        session, all_participant_species_entry_ids
    )
    species_id_by_entry_species = _resolve_participant_species_ids(
        session, all_participant_species_entry_ids
    )

    entry_orientation_by_entry: dict[int, EntryOrientation | None] = {}
    for e in entries:
        entry_orientation_by_entry[e.id] = _entry_orientation(
            entry_species=species_by_entry[e.id],
            entry_entries=_participant_entries(participants_by_entry[e.id]),
            reactant_species_ids=reactant_species_ids,
            product_species_ids=product_species_ids,
            named_entries=None,
            requested=request.orientation,
            match=ReactionMatchMode.contains,
        )

    family_name_by_id: dict[int, str] = {}
    family_ids = {
        e.reaction_family_id
        for e in entries
        if e.reaction_family_id is not None
    }
    if family_ids:
        family_name_by_id = {
            f.id: f.name
            for f in session.scalars(
                select(ReactionFamily).where(ReactionFamily.id.in_(family_ids))
            ).all()
        }

    records = _materialize_and_sort_reaction_records(
        entries=entries,
        chem_reactions=chem_reactions,
        participants_by_entry=participants_by_entry,
        refs_by_entry_species=refs_by_entry_species,
        species_refs_by_entry_species=species_refs_by_entry_species,
        labels_by_entry_species=labels_by_entry_species,
        smiles_by_entry_species=smiles_by_entry_species,
        formulas_by_entry_species=formulas_by_entry_species,
        species_id_by_entry_species=species_id_by_entry_species,
        badges=badges,
        availability_by_entry=availability_by_entry,
        entry_orientation_by_entry=entry_orientation_by_entry,
        family_name_by_id=family_name_by_id,
        deposit_position_by_entry=reaction_entry_deposit_positions(session, [e.id for e in entries]),
    )

    summary = review_summary(badges[e.id] for e in entries)

    page = paging.window(records, key_of=_reaction_key({e.id: e.created_at for e in entries}))
    page_records = _with_family_derivations(session, page.items, family_filter)

    return ScientificReactionSearchResponse(
        request=RequestEcho(
            filter=_browse_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=[],
        ),
        review_summary=summary,
        records=page_records,
        family_filter=family_report,
        pagination=build_pagination(
            offset=offset,
            limit=limit,
            returned=len(page_records),
            total=page.total,
            page=page,
        ),
        **page.envelope(),
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


_Slot = frozenset[int]


def _resolve_smiles_to_species_ids(
    session: Session, smiles_list: list[str]
) -> list[_Slot]:
    """One slot per resolved query SMILES: every live species that holds its identity key and drawn charge.

    A species is its identity key, charge and multiplicity, so ``O=O`` and ``[O][O]`` name the same key and a SMILES
    carries no multiplicity; a participant matches a slot when it is any species in it. A label or unparseable text
    draws no charge and matches at any. A species merged into another is kept but is not what a query resolves to.
    An unresolved SMILES contributes no slot.
    """
    if not smiles_list:
        return []
    flat = {s: query_identity_and_charge(s) for s in smiles_list}
    keys = {key for key, _ in flat.values()}
    rows = session.execute(
        select(Species.identity_inchi_fixedh, Species.charge, Species.id).where(
            Species.identity_inchi_fixedh_md5.in_({hashlib.md5(k.encode()).hexdigest() for k in keys}),
            Species.identity_inchi_fixedh.in_(keys),
            Species.merged_into_species_id.is_(None),
        )
    ).all()
    by_key: dict[tuple[str, int | None], set[int]] = defaultdict(set)
    for row in rows:
        by_key[(row.identity_inchi_fixedh, row.charge)].add(row.id)
        by_key[(row.identity_inchi_fixedh, None)].add(row.id)
    return [frozenset(by_key[flat[s]]) for s in smiles_list if flat[s] in by_key]


def _assignable(slots: list[_Slot], stored: list[int]) -> bool:
    """Whether every slot can take its own stored species (bipartite matching, augmenting paths)."""
    taken: dict[int, int] = {}

    def place(i: int, seen: set[int]) -> bool:
        for j, species_id in enumerate(stored):
            if species_id not in slots[i] or j in seen:
                continue
            seen.add(j)
            if j not in taken or place(taken[j], seen):
                taken[j] = i
                return True
        return False

    return all(place(i, set()) for i in range(len(slots)))


def _side_matches(
    stored: list[int], queried: list[_Slot], match: ReactionMatchMode
) -> bool:
    """Test one role (reactants or products) of one orientation.

    Each queried slot is the set of species its SMILES can mean. ``exact`` is multiset equality — each slot met by its
    own stored species, none left over. ``contains`` is set containment: every slot is met by a stored species,
    counts ignored. An empty ``queried`` is contained in anything, which is what makes a one-sided ``contains`` query
    leave the other side free.
    """
    if match is ReactionMatchMode.exact:
        return len(stored) == len(queried) and _assignable(queried, stored)
    stored_set = set(stored)
    return all(slot & stored_set for slot in queried)


def _orientation_matches(
    *,
    stored_reactants: list[int],
    stored_products: list[int],
    queried_reactants: list[_Slot],
    queried_products: list[_Slot],
    match: ReactionMatchMode,
) -> bool:
    """Test both roles of a single orientation under ``match`` semantics."""
    return _side_matches(stored_reactants, queried_reactants, match) and _side_matches(
        stored_products, queried_products, match
    )


def _find_matching_reaction_entry_ids(
    session: Session,
    *,
    reactant_species_ids: list[_Slot],
    product_species_ids: list[_Slot],
    orientation: ReactionOrientationQuery,
    match: ReactionMatchMode,
) -> list[int]:
    """Find reaction_entry IDs whose structure participants match the query.

    Two independent axes, and they compose:

    * ``orientation`` picks which way(s) the stored entry may be written relative to the query:
      ``as_queried``, ``opposite``, or (default) ``any``.
    * ``match`` picks how a side is compared once an orientation is chosen:
      ``contains`` (set containment per role, the default) or ``exact``
      (multiset equality on both roles).

    Under ``any`` + ``contains``, containment is tested both ways and an entry matching either is returned.
    """
    if orientation == ReactionOrientationQuery.as_queried:
        orientations = [(reactant_species_ids, product_species_ids)]
    elif orientation == ReactionOrientationQuery.opposite:
        orientations = [(product_species_ids, reactant_species_ids)]
    else:
        orientations = [
            (reactant_species_ids, product_species_ids),
            (product_species_ids, reactant_species_ids),
        ]

    # Pull all participants for entries that touch any of the supplied
    # species ids; then test the multiset-match in Python. For v0 dataset
    # sizes this is acceptable; scaling to large indices should add a
    # canonical participant-hash column.
    all_relevant_species = set().union(*reactant_species_ids, *product_species_ids)
    if not all_relevant_species:
        return []

    candidate_entries = session.scalars(
        select(ReactionEntryStructureParticipant.reaction_entry_id)
        .join(SpeciesEntry, SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id)
        .where(SpeciesEntry.species_id.in_(all_relevant_species))
        .distinct()
    ).all()
    if not candidate_entries:
        return []

    # Load participants for candidates, joined to species_id.
    rows = session.execute(
        select(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            SpeciesEntry.species_id,
        )
        .join(
            SpeciesEntry,
            SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id,
        )
        .where(
            ReactionEntryStructureParticipant.reaction_entry_id.in_(candidate_entries)
        )
    ).all()

    grouped: dict[int, dict[ReactionRole, list[int]]] = defaultdict(
        lambda: {ReactionRole.reactant: [], ReactionRole.product: []}
    )
    for entry_id, role, species_id in rows:
        grouped[entry_id][role].append(species_id)

    matching: list[int] = []
    for entry_id, sides in grouped.items():
        for left, right in orientations:
            if _orientation_matches(
                stored_reactants=sides[ReactionRole.reactant],
                stored_products=sides[ReactionRole.product],
                queried_reactants=left,
                queried_products=right,
                match=match,
            ):
                matching.append(entry_id)
                break
    return matching


def _load_participants(
    session: Session, entry_ids: list[int]
) -> dict[int, list[tuple[int, ReactionRole, int]]]:
    """Return per-entry list of (species_entry_id, role, participant_index) tuples."""
    rows = session.execute(
        select(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.species_entry_id,
            ReactionEntryStructureParticipant.role,
            ReactionEntryStructureParticipant.participant_index,
        ).where(
            ReactionEntryStructureParticipant.reaction_entry_id.in_(entry_ids)
        )
    ).all()
    grouped: dict[int, list[tuple[int, ReactionRole, int]]] = {
        eid: [] for eid in entry_ids
    }
    for entry_id, species_entry_id, role, idx in rows:
        grouped[entry_id].append((species_entry_id, role, idx))
    return grouped


def _resolve_participant_smiles(
    session: Session, species_entry_ids: set[int]
) -> dict[int, str]:
    """Map species_entry_id → canonical SMILES via the parent Species row."""
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(SpeciesEntry.id, Species.smiles)
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(SpeciesEntry.id.in_(species_entry_ids))
    ).all()
    return dict(rows)


def _resolve_participant_formulas(
    session: Session, species_entry_ids: set[int]
) -> dict[int, str | None]:
    """Map species_entry_id -> Hill-notation formula (RDKit cartridge).

    Mirrors ``ReactionFullSpeciesParticipant.formula`` -- same expression
    (:func:`app.services.scientific_read.common.molecular_formula_expr`),
    so a search row and a ``/full`` participant row agree.
    """
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(SpeciesEntry.id, molecular_formula_expr(Species.smiles, Species.kind))
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(SpeciesEntry.id.in_(species_entry_ids))
    ).all()
    return dict(rows)


def _resolve_participant_species_ids(
    session: Session, species_entry_ids: set[int]
) -> dict[int, int]:
    """Map species_entry_id -> parent species_id.

    Needed to key into ``chem_reaction.reaction_participant``, which is
    keyed by species_id, not species_entry_id.
    """
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(SpeciesEntry.id, SpeciesEntry.species_id).where(
            SpeciesEntry.id.in_(species_entry_ids)
        )
    ).all()
    return dict(rows)


def _resolve_participant_refs(
    session: Session, species_entry_ids: set[int]
) -> dict[int, str]:
    """Map species_entry_id → public_ref."""
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(SpeciesEntry.id, SpeciesEntry.public_ref).where(
            SpeciesEntry.id.in_(species_entry_ids)
        )
    ).all()
    return dict(rows)


def _resolve_participant_species_refs(session: Session, species_entry_ids: set[int]) -> dict[int, str]:
    """Map species_entry_id to the public ref of its species."""
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(SpeciesEntry.id, Species.public_ref)
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(SpeciesEntry.id.in_(species_entry_ids))
    ).all()
    return dict(rows)


def _resolve_participant_labels(
    session: Session, species_entry_ids: set[int]
) -> dict[int, tuple[str | None, dict]]:
    """Map species_entry_id → (the entry discriminator or ``None``, the computed facets).

    One batched query for every participant of a page of reactions, so serving the facets adds no per-participant
    query.

    A participant's ``smiles`` is the parent *species*' and is shared by
    every entry under it, so two participants that are different
    stereoisomers of one species are indistinguishable without this.
    """
    if not species_entry_ids:
        return {}
    rows = session.execute(
        select(
            SpeciesEntry.id,
            STEREO_DISPLAY.label("stereo_display"),
            SpeciesEntry.electronic_state_kind,
            SpeciesEntry.electronic_state_label,
            SpeciesEntry.term_symbol,
            SpeciesEntry.isotope_key,
            *ENTRY_FACET_COLUMNS,
        ).where(SpeciesEntry.id.in_(species_entry_ids))
    ).all()
    return {row.id: (species_entry_label_for(row), entry_facets_of(row)) for row in rows}


def _compute_availability(
    session: Session, entry_ids: list[int]
) -> dict[int, ReactionAvailability]:
    if not entry_ids:
        return {}

    # The availability flags and the kinetics count answer "what would the list show", so under
    # ``?profile=curated`` they count only the records the review floor leaves visible. With no floor every predicate is
    # ``None`` and the statements are the ones they always were.
    kinetics_ids_by_entry: dict[int, list[int]] = {}
    for entry_id, kinetics_id in session.execute(
        where_visible(
            select(Kinetics.reaction_entry_id, Kinetics.id).where(Kinetics.reaction_entry_id.in_(entry_ids)),
            review_floor_predicate(Kinetics.id, SubmissionRecordType.kinetics),
        ).order_by(Kinetics.id)
    ).all():
        kinetics_ids_by_entry.setdefault(entry_id, []).append(kinetics_id)
    kinetics_count_by_entry = {entry_id: len(ids) for entry_id, ids in kinetics_ids_by_entry.items()}
    # The levels follow the list each entry's own page opens on, which is narrower than the count: it also leaves out
    # what the default status filter and the withdrawal rule hide.
    kinetics_listed = listed_record_ids(session, SubmissionRecordType.kinetics, kinetics_ids_by_entry)
    kinetics_lots = kinetics_energy_lot_ids(session, {i for ids in kinetics_listed.values() for i in ids})
    levels = capped_levels(
        session,
        {entry_id: [kinetics_lots.get(i) for i in kinetics_listed.get(entry_id, [])] for entry_id in entry_ids},
    )

    has_ts_set = set(
        session.scalars(
            where_visible(
                select(TransitionState.reaction_entry_id).where(TransitionState.reaction_entry_id.in_(entry_ids)),
                review_floor_predicate(TransitionState.id, SubmissionRecordType.transition_state),
            ).distinct()
        ).all()
    )

    # has_path_search: any calculation of type path_search reachable via a
    # transition state attached to this reaction entry.
    has_path_search_set: set[int] = set()
    if has_ts_set:
        from app.db.models.transition_state import TransitionStateEntry

        path_search = (
            select(TransitionState.reaction_entry_id)
            .join(TransitionStateEntry, TransitionStateEntry.transition_state_id == TransitionState.id)
            .join(Calculation, Calculation.transition_state_entry_id == TransitionStateEntry.id)
            .where(
                TransitionState.reaction_entry_id.in_(entry_ids),
                Calculation.type == CalculationType.path_search,
            )
        )
        for id_column, record_type in (
            (TransitionState.id, SubmissionRecordType.transition_state),
            (TransitionStateEntry.id, SubmissionRecordType.transition_state_entry),
        ):
            path_search = where_visible(path_search, review_floor_predicate(id_column, record_type))
        # The path search itself is evidence of the entry: withheld only when rejected or deprecated.
        path_search = where_visible(path_search, linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation))
        rows = session.execute(path_search.distinct()).all()
        has_path_search_set = {row[0] for row in rows}

    # has_atom_map: the reaction states which atom of its reactants and
    # products is which atom of its transition state. Advertised
    # here so a search result already distinguishes a mapped reaction from an
    # unmapped one; an unmapped reaction is a true record, just an incomplete
    # one, and the flag is what makes the incompleteness visible.
    has_atom_map_set = set(
        session.scalars(
            where_visible(
                select(ReactionAtomMap.reaction_entry_id).where(ReactionAtomMap.reaction_entry_id.in_(entry_ids)),
                # A map of a transition-state entry the floor hides is not counted.
                review_floor_predicate(
                    ReactionAtomMap.transition_state_entry_id, SubmissionRecordType.transition_state_entry
                ),
            ).distinct()
        ).all()
    )

    return {
        eid: ReactionAvailability(
            has_kinetics=kinetics_count_by_entry.get(eid, 0) > 0,
            has_transition_state=eid in has_ts_set,
            has_path_search=eid in has_path_search_set,
            has_atom_map=eid in has_atom_map_set,
            kinetics_count=kinetics_count_by_entry.get(eid, 0),
            energy_levels=levels[eid][0],
            energy_levels_more=levels[eid][1],
        )
        for eid in entry_ids
    }


def _participant_entries(
    participants: list[tuple[int, ReactionRole, int]],
) -> dict[ReactionRole, list[int]]:
    """An entry's species-entry ids by role."""
    return {
        role: [species_entry_id for species_entry_id, r, _ in participants if r == role]
        for role in (ReactionRole.reactant, ReactionRole.product)
    }


def _entries_holding_named(
    session: Session,
    entry_ids: list[int],
    named: NamedEntries,
    requested: ReactionOrientationQuery,
) -> list[int]:
    """The entries written the way ``requested`` allows relative to the species entries the query names."""
    kept: list[int] = []
    for entry_id, participants in _load_participants(session, entry_ids).items():
        held = _participant_entries(participants)
        as_written, swapped = entry_readings(
            held[ReactionRole.reactant], held[ReactionRole.product], named.reactants, named.products
        )
        fits = {
            ReactionOrientationQuery.as_queried: as_written,
            ReactionOrientationQuery.opposite: swapped,
        }.get(requested, as_written or swapped)
        if fits:
            kept.append(entry_id)
    return kept


def _entry_orientation(
    *,
    entry_species: dict[ReactionRole, list[int]],
    entry_entries: dict[ReactionRole, list[int]],
    reactant_species_ids: list[_Slot],
    product_species_ids: list[_Slot],
    named_entries: NamedEntries | None,
    requested: ReactionOrientationQuery | None,
    match: ReactionMatchMode,
) -> EntryOrientation | None:
    """How the entry is written relative to the query; ``None`` when the query names neither side.

    A query that names species entries is read at entry level: ``as_queried`` or ``opposite`` when exactly one way
    round holds the named entries (counted) on the sides they are named for. When they decide nothing the species are
    compared. An entry whose two sides hold the same species is ``symmetric`` when they are the same species entries
    and ``same_species_different_entries`` when they are different entries of the species, which a query naming
    species cannot tell apart. Otherwise the requested orientation; for ``any``, ``as_queried`` when the query matches
    the entry as written *under the same* ``match`` semantics the matcher used, else ``opposite``.
    """
    if not reactant_species_ids and not product_species_ids:
        return None
    if named_entries:
        named = named_entry_orientation(
            entry_entries[ReactionRole.reactant],
            entry_entries[ReactionRole.product],
            named_entries.reactants,
            named_entries.products,
        )
        if named is not None:
            return named
    if Counter(entry_species[ReactionRole.reactant]) == Counter(entry_species[ReactionRole.product]):
        return same_species_orientation(entry_entries[ReactionRole.reactant], entry_entries[ReactionRole.product])
    if requested == ReactionOrientationQuery.as_queried:
        return EntryOrientation.as_queried
    if requested == ReactionOrientationQuery.opposite:
        return EntryOrientation.opposite

    if _orientation_matches(
        stored_reactants=entry_species[ReactionRole.reactant],
        stored_products=entry_species[ReactionRole.product],
        queried_reactants=reactant_species_ids,
        queried_products=product_species_ids,
        match=match,
    ):
        return EntryOrientation.as_queried
    return EntryOrientation.opposite


def _entry_species_ids(
    session: Session, entry_ids: list[int]
) -> dict[int, dict[ReactionRole, list[int]]]:
    """Per-entry species_id lists keyed by role."""
    if not entry_ids:
        return {}
    rows = session.execute(
        select(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            SpeciesEntry.species_id,
        )
        .join(
            SpeciesEntry,
            SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id,
        )
        .where(
            ReactionEntryStructureParticipant.reaction_entry_id.in_(entry_ids)
        )
    ).all()
    grouped: dict[int, dict[ReactionRole, list[int]]] = {
        eid: {ReactionRole.reactant: [], ReactionRole.product: []}
        for eid in entry_ids
    }
    for entry_id, role, species_id in rows:
        grouped[entry_id][role].append(species_id)
    return grouped


def _collapsed_participants(
    participants: list[tuple[int, ReactionRole, int]],
    role: ReactionRole,
    refs_by_entry_species: dict[int, str],
    species_refs_by_entry_species: dict[int, str],
    labels_by_entry_species: dict[int, tuple[str | None, dict]],
    smiles_by_entry_species: dict[int, str],
    formulas_by_entry_species: dict[int, str | None],
) -> list[ReactionParticipantSummary]:
    """One row per DISTINCT species entry on one side, carrying how many times it occurs.

    The deposit stores one structure-participant row per occurrence (``H + H -> H2`` has two rows for the one H
    entry). Serving a row per occurrence while each also carried the species-level coefficient made a consumer that
    rebuilds the equation from the rows read ``2 H + 2 H`` (4 H). ``stoichiometry`` is now this entry's own count on
    this side, ``participant_index`` the first position it was written at.
    """
    return [
        ReactionParticipantSummary(
            species_entry_id=se,
            species_entry_ref=refs_by_entry_species.get(se, ""),
            species_ref=species_refs_by_entry_species.get(se),
            species_entry_label=labels_by_entry_species.get(se, (None, {}))[0],
            **labels_by_entry_species.get(se, (None, {}))[1],
            smiles=smiles_by_entry_species.get(se, ""),
            formula=formulas_by_entry_species.get(se),
            stoichiometry=count,
            participant_index=first_index,
        )
        for se, count, first_index in collapse_occurrences(participants, role)
    ]


def reaction_entry_deposit_positions(
    session: Session, entry_ids: list[int]
) -> dict[int, int]:
    """1-based deposit position of each entry among ALL entries of its reaction.

    Ordered by ``(created_at, id)`` over every ``reaction_entry`` of the same
    reaction; read filters, paging and review status do not enter, so an entry
    keeps its number however it is reached.
    """
    if not entry_ids:
        return {}
    ranked = (
        select(
            ReactionEntry.id.label("entry_id"),
            func.row_number()
            .over(
                partition_by=ReactionEntry.reaction_id,
                order_by=(ReactionEntry.created_at, ReactionEntry.id),
            )
            .label("position"),
        )
        .where(
            ReactionEntry.reaction_id.in_(
                select(ReactionEntry.reaction_id).where(ReactionEntry.id.in_(entry_ids))
            )
        )
    ).subquery()
    rows = session.execute(
        select(ranked.c.entry_id, ranked.c.position).where(ranked.c.entry_id.in_(entry_ids))
    ).all()
    return {entry_id: int(position) for entry_id, position in rows}


@dataclass
class _FamilyFilter:
    """One request's family filter: the family asked for and how each candidate entry stands against it."""

    family: ReactionFamily
    split: FamilyFilterClassification

    @classmethod
    def of(cls, session: Session, family: ReactionFamily, entries: list[ReactionEntry]) -> _FamilyFilter:
        return cls(family, classify_for_family_filter(session, entries, family.id))

    def candidates(self, entries: list[ReactionEntry]) -> list[ReactionEntry]:
        """The entries that match, and the undeclared ones the filter could not consider (set aside later, once the
        listing's own visibility has been applied, so the counts are of entries the listing would show)."""
        return [e for e in entries if e.id in self.split.kept]

    def considered(self, entries: list[ReactionEntry]) -> list[ReactionEntry]:
        return [e for e in entries if e.id not in self.split.not_considered]

    def set_aside_unconsidered(self, entries: list[ReactionEntry]) -> tuple[list[ReactionEntry], list[ReactionEntry]]:
        return (
            [e for e in entries if e.id not in self.split.not_considered],
            [e for e in entries if e.id in self.split.not_considered],
        )

    def report(self, entries: list[ReactionEntry], unconsidered: list[ReactionEntry]) -> FamilyFilterReport:
        return FamilyFilterReport(
            family=self.family.name,
            display_name=reaction_family_display_name(self.family.name),
            origin=origin_of(self.family.name),
            matched_declared=sum(1 for e in entries if e.id in self.split.declared),
            matched_derived=sum(1 for e in entries if e.id in self.split.derived),
            not_considered_missing=sum(1 for e in unconsidered if e.id in self.split.missing),
            not_considered_stale=sum(1 for e in unconsidered if e.id in self.split.stale),
        )

    def match_of(self, entry_id: int) -> FamilyMatch | None:
        match = self.split.match_of(entry_id)
        return FamilyMatch(match) if match else None


def _with_family_derivations(
    session: Session, records: list[ReactionScientificRecord], family_filter: _FamilyFilter | None = None
) -> list[ReactionScientificRecord]:
    """The returned page's records with the families the server derives for them and the family each shows.

    Only the page is derived. ``family_display`` comes from the kept derivation when it is current and from the
    derivation made here otherwise.
    """
    ids = [r.reaction_entry_id for r in records]
    derived = derive_for_entries(session, ids, with_evidence=False)
    displays = family_displays(session, ids, derivations=derived)
    return [
        r.model_copy(
            update={
                "family_derivation": derived[r.reaction_entry_id],
                "family_display": displays[r.reaction_entry_id],
                "family_match": family_filter.match_of(r.reaction_entry_id) if family_filter is not None else None,
            }
        )
        for r in records
    ]


def _materialize_and_sort_reaction_records(
    *,
    entries: list[ReactionEntry],
    chem_reactions: dict[int, ChemReaction],
    participants_by_entry: dict[int, list[tuple[int, ReactionRole, int]]],
    refs_by_entry_species: dict[int, str],
    species_refs_by_entry_species: dict[int, str],
    labels_by_entry_species: dict[int, tuple[str | None, dict]],
    smiles_by_entry_species: dict[int, str],
    formulas_by_entry_species: dict[int, str | None],
    species_id_by_entry_species: dict[int, int],
    badges: dict[int, RecordReviewBadge],
    availability_by_entry: dict[int, ReactionAvailability],
    entry_orientation_by_entry: dict[int, EntryOrientation | None],
    family_name_by_id: dict[int, str],
    deposit_position_by_entry: dict[int, int],
) -> list[ReactionScientificRecord]:
    """Project bulk-loaded per-entry data into sorted ``ReactionScientificRecord`` rows.

    Shared by :func:`search_reactions` and :func:`browse_reactions` so a
    search row and a browse row are byte-identical in shape -- only the
    candidate-set construction differs between the two callers; everything
    from "which entries survived the review filter" onward is this one
    function. Sort order is the display order: ``review_rank`` ASC,
    ``created_at`` DESC, ``id`` DESC. Evidence availability orders nothing.
    """
    records: list[ReactionScientificRecord] = []
    for e in entries:
        chem = chem_reactions[e.reaction_id]
        participants = participants_by_entry[e.id]
        reactants = _collapsed_participants(
            participants,
            ReactionRole.reactant,
            refs_by_entry_species,
            species_refs_by_entry_species,
            labels_by_entry_species,
            smiles_by_entry_species,
            formulas_by_entry_species,
        )
        products = _collapsed_participants(
            participants,
            ReactionRole.product,
            refs_by_entry_species,
            species_refs_by_entry_species,
            labels_by_entry_species,
            smiles_by_entry_species,
            formulas_by_entry_species,
        )
        equation = format_reaction_equation(
            [(idx, smiles_by_entry_species.get(se, "")) for se, role, idx in participants if role == ReactionRole.reactant],
            [(idx, smiles_by_entry_species.get(se, "")) for se, role, idx in participants if role == ReactionRole.product],
        )
        records.append(
            ReactionScientificRecord(
                reaction_id=chem.id,
                reaction_ref=chem.public_ref,
                reaction_entry_id=e.id,
                reaction_entry_ref=e.public_ref,
                equation=equation,
                entry_orientation=entry_orientation_by_entry[e.id],
                family=(
                    family_name_by_id.get(e.reaction_family_id)
                    if e.reaction_family_id is not None
                    else None
                ),
                family_display_name=(
                    reaction_family_display_name(family_name_by_id[e.reaction_family_id])
                    if e.reaction_family_id in family_name_by_id
                    else None
                ),
                depositor_supplied=reaction_entry_depositor_supplied(
                    e.reaction_family_raw, e.reaction_family_source_note
                ),
                deposit_position=deposit_position_by_entry[e.id],
                review=badges[e.id],
                reactants=reactants,
                products=products,
                availability=availability_by_entry[e.id],
            )
        )

    entry_created_at = {e.id: e.created_at for e in entries}

    def sort_key(rec: ReactionScientificRecord) -> tuple:
        return (
            REVIEW_RANK[rec.review.status],
            -entry_created_at[rec.reaction_entry_id].timestamp(),
            -rec.reaction_entry_id,
        )

    records.sort(key=sort_key)
    return records


def _reaction_key(entry_created_at: dict[int, datetime]):
    """The display-order key of a reaction record: review rank, newest deposit, newest id."""

    def key(rec: ReactionScientificRecord) -> tuple:
        return (
            REVIEW_RANK[rec.review.status],
            -entry_created_at[rec.reaction_entry_id].timestamp(),
            -rec.reaction_entry_id,
        )

    return key


def _filter_echo(request: ReactionSearchRequest) -> dict[str, object]:
    echo: dict[str, object] = {}
    if request.reactants:
        echo["reactants"] = list(request.reactants)
    if request.products:
        echo["products"] = list(request.products)
    if request.reactant_entry_refs:
        echo["reactant_entry_refs"] = list(request.reactant_entry_refs)
    if request.product_entry_refs:
        echo["product_entry_refs"] = list(request.product_entry_refs)
    echo["orientation"] = request.orientation.value
    echo["match"] = request.match.value
    if request.family is not None:
        echo["family"] = request.family
    if request.reaction_ref is not None:
        echo["reaction_ref"] = request.reaction_ref
    if request.reaction_entry_ref is not None:
        echo["reaction_entry_ref"] = request.reaction_entry_ref
    if request.min_review_status is not None:
        echo["min_review_status"] = request.min_review_status.value
    if request.include_rejected:
        echo["include_rejected"] = True
    if request.include_deprecated:
        echo["include_deprecated"] = True
    return echo


def _empty_response(
    request: ReactionSearchRequest,
    includes: set[str],
    offset: int,
    limit: int,
    family_filter: FamilyFilterReport | None = None,
) -> ScientificReactionSearchResponse:
    return ScientificReactionSearchResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=review_summary([]),
        records=[],
        family_filter=family_filter,
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
    )


def _browse_filter_echo(request: ReactionsBrowseRequest) -> dict[str, object]:
    echo: dict[str, object] = {}
    if request.reactant_smiles:
        echo["reactant_smiles"] = list(request.reactant_smiles)
    if request.product_smiles:
        echo["product_smiles"] = list(request.product_smiles)
    echo["orientation"] = request.orientation.value if request.orientation is not None else None
    if request.family is not None:
        echo["family"] = request.family
    if request.has_kinetics is not None:
        echo["has_kinetics"] = request.has_kinetics
    if request.has_transition_state is not None:
        echo["has_transition_state"] = request.has_transition_state
    if request.min_review_status is not None:
        echo["min_review_status"] = request.min_review_status.value
    if request.include_rejected:
        echo["include_rejected"] = True
    if request.include_deprecated:
        echo["include_deprecated"] = True
    return echo


def _empty_browse_response(
    request: ReactionsBrowseRequest,
    offset: int,
    limit: int,
    family_filter: FamilyFilterReport | None = None,
) -> ScientificReactionSearchResponse:
    return ScientificReactionSearchResponse(
        request=RequestEcho(
            filter=_browse_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=[],
        ),
        review_summary=review_summary([]),
        records=[],
        family_filter=family_filter,
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
    )
