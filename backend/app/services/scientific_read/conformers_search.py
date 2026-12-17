"""Service implementation for /api/v1/scientific/conformers/search.

Returns records at the conformer-group grain (one record per
`conformer_group` row that matches the filter set). Shares the
`ScientificConformerGroupRecord` shape with the group detail endpoint
so search and detail callers parse responses with one set of code.

Composition mirrors the calculations / TS search services:

1. Validate include / sort / pagination via shared helpers.
2. Reject empty-filter request with 422 ``missing_filter``.
3. Resolve owner/parent/scheme refs to integer ids (422 on malformed /
   wrong-prefix; empty short-circuit on unknown refs).
4. Build the candidate SQL query joining ``conformer_group`` to its
   observations, selections, calculations, and provenance tables.
5. Leave out the groups made only of constrained optimisations (the points along a reaction path), unless the request
   lists them or names a group or an observation, and count the ones the search would otherwise have shown.
6. Bulk-load review badges; apply the visible-statuses gate.
7. Sort deterministically (review rank → created_at desc → id desc).
8. Slice for pagination, then materialize each page row via the
   shared :func:`build_group_record` helper.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session

from app.db.models.calculation import (
    Calculation,
    CalculationGeometryValidation,
    CalculationOutputGeometry,
    CalculationSCFStability,
)
from app.db.models.common import (
    CalculationType,
    SubmissionRecordType,
)
from app.db.models.species import (
    ConformerAssignmentScheme,
    ConformerGroup,
    ConformerObservation,
    ConformerSelection,
    Species,
    SpeciesEntry,
)
from app.schemas.reads.scientific_common import (
    REVIEW_RANK,
    RecordReviewBadge,
    browse_order,
)
from app.schemas.reads.scientific_conformer import (
    ScientificConformerGroupRecord,
)
from app.schemas.reads.scientific_conformer_search import (
    ConformerEvidenceMatch,
    ConformersSearchRequest,
    RequestEcho,
    ScientificConformersSearchResponse,
)
from app.services.conformer_basin_store import constrained_only_group_ids
from app.services.scientific_read import levels_of_theory
from app.services.scientific_read.calculation_provenance_filters import apply_calculation_provenance_filter
from app.services.scientific_read.common import (
    build_pagination,
    fetch_review_badges,
    linked_evidence_predicate,
    reject_client_sort,
    review_summary,
    validate_includes,
    validate_pagination,
    visible_statuses,
    where_visible,
)
from app.services.scientific_read.conformers import (
    _INTERNAL_INCLUDE_TOKENS,
    _LEGAL_INCLUDE_TOKENS,
    build_group_record,
)
from app.services.scientific_read.handles import resolve_filter_ref
from app.services.scientific_read.hidden_by_default import (
    hidden_by_default_from_statuses,
    record_hidden_by_default,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.keyset import Paging

# Filter knobs that count as "meaningful" for the at-least-one-filter rule.
_MEANINGFUL_FILTER_FIELDS: tuple[str, ...] = (
    "species_ref",
    "species_entry_ref",
    "conformer_group_ref",
    "conformer_observation_ref",
    "selection_kind",
    "has_selection",
    "assignment_scheme_ref",
    "wide_basin",
    "min_span_deg",
    "has_observations",
    "has_calculations",
    "has_geometries",
    "has_opt",
    "has_freq",
    "has_sp",
    "has_geometry_validation",
    "has_scf_stability",
    # ``evidence_match`` is deliberately absent: it modifies what the
    # ``has_*`` filters mean but selects nothing on its own, so it must
    # not satisfy the at-least-one-filter rule.
    "scientific_origin",
    "method",
    "basis",
    "software",
    "software_version",
    "workflow_tool",
    "workflow_tool_version",
)


_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")


def search_conformers(
    session: Session, request: ConformersSearchRequest
) -> ScientificConformersSearchResponse:
    """Multi-axis conformer-group search (MVP).

    :raises ValueError: 422 for sort, pagination, include, malformed
        handle / handle-type-mismatch, or missing-filter violations.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    paging = Paging("/scientific/conformers/search", request, offset=offset, limit=limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/conformers/search",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    _enforce_at_least_one_filter(request)

    # --- ref resolution -----------------------------------------------------
    species_id, short_circuit = _resolve_filter_ref(
        session, Species, request.species_ref, "species"
    )
    if short_circuit:
        return _empty_response(request, includes, offset, limit)

    species_entry_id, short_circuit = _resolve_filter_ref(
        session, SpeciesEntry, request.species_entry_ref, "species_entry"
    )
    if short_circuit:
        return _empty_response(request, includes, offset, limit)

    conformer_group_id, short_circuit = _resolve_filter_ref(
        session,
        ConformerGroup,
        request.conformer_group_ref,
        "conformer_group",
    )
    if short_circuit:
        return _empty_response(request, includes, offset, limit)

    conformer_observation_id, short_circuit = _resolve_filter_ref(
        session,
        ConformerObservation,
        request.conformer_observation_ref,
        "conformer_observation",
    )
    if short_circuit:
        return _empty_response(request, includes, offset, limit)

    assignment_scheme_id, short_circuit = _resolve_filter_ref(
        session,
        ConformerAssignmentScheme,
        request.assignment_scheme_ref,
        "conformer_assignment_scheme",
    )
    if short_circuit:
        return _empty_response(request, includes, offset, limit)

    # --- candidate query ----------------------------------------------------
    stmt = select(ConformerGroup.id, ConformerGroup.created_at)
    stmt = _apply_identity_filters(
        stmt,
        species_id=species_id,
        species_entry_id=species_entry_id,
        conformer_group_id=conformer_group_id,
        conformer_observation_id=conformer_observation_id,
    )
    stmt = _apply_selection_filters(
        stmt,
        selection_kind=request.selection_kind,
        has_selection=request.has_selection,
        assignment_scheme_id=assignment_scheme_id,
    )
    stmt = _apply_basin_shape_filters(stmt, wide_basin=request.wide_basin, min_span_deg=request.min_span_deg)
    stmt = _apply_observation_filters(
        stmt,
        has_observations=request.has_observations,
        scientific_origin=request.scientific_origin,
    )
    stmt = _apply_evidence_filters(stmt, request)
    stmt = _apply_method_basis_software_filters(stmt, request)

    rows = session.execute(stmt).all()
    candidate_ids = [row.id for row in rows]
    created_at_by_id = {row.id: row.created_at for row in rows}

    if not candidate_ids:
        return _empty_response(request, includes, offset, limit)

    # --- review badges and the constrained-only exclusion ---------------------
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.conformer_group,
        record_ids=candidate_ids,
    )
    visible = visible_statuses(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    # Before the review gate, the hidden-by-default notice, the snapshot and the window, so the total, the review
    # summary and the cursors describe the list the caller gets.
    constrained_omitted = 0
    if not (request.include_constrained or conformer_group_id is not None or conformer_observation_id is not None):
        constrained = constrained_only_group_ids(session, candidate_ids)
        constrained_omitted = sum(1 for cid in constrained if badges[cid].status in visible)
        candidate_ids = [cid for cid in candidate_ids if cid not in constrained]
        if not candidate_ids:
            return _empty_response(request, includes, offset, limit, constrained_omitted=constrained_omitted)

    # --- review filter ------------------------------------------------------
    record_hidden_by_default(
        hidden_by_default_from_statuses(
            (badges[cid].status for cid in candidate_ids),
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        )
    )
    visible_ids = [
        cid for cid in candidate_ids if badges[cid].status in visible
    ]
    if not visible_ids:
        return _empty_response(request, includes, offset, limit, constrained_omitted=constrained_omitted)

    visible_ids = paging.snapshot(visible_ids, id_of=lambda cid: cid)
    summary = review_summary(badges[cid] for cid in visible_ids)

    # --- deterministic sort -------------------------------------------------
    page = paging.window(
        visible_ids,
        key_of=lambda cid: (
            REVIEW_RANK[badges[cid].status],
            -created_at_by_id[cid].timestamp(),
            -cid,
        ),
    )
    total = page.total
    page_ids = page.items

    records = _materialize_records(session, page_ids, badges, includes)

    return ScientificConformersSearchResponse(
        request=RequestEcho(
            filter=_request_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=summary,
        records=records,
        pagination=build_pagination(
            offset=offset, limit=limit, returned=len(records), total=total, page=page
        ),
        constrained_groups_omitted=constrained_omitted,
        **page.envelope(),
    )


# ---------------------------------------------------------------------------
# Filter rule + ref resolution
# ---------------------------------------------------------------------------


def _enforce_at_least_one_filter(request: ConformersSearchRequest) -> None:
    """Reject requests with no meaningful filter.

    Bool filters default to ``None`` — an explicit ``False`` from the
    caller is a meaningful filter (e.g. ``has_selection=false`` selects
    groups *without* selections), so only ``None`` skips here.
    """
    for name in _MEANINGFUL_FILTER_FIELDS:
        value = getattr(request, name)
        if value is None:
            continue
        return
    raise ValueError(
        "missing_filter: at least one of "
        f"{sorted(_MEANINGFUL_FILTER_FIELDS)!r} must be supplied to "
        "/scientific/conformers/search."
    )


def _resolve_filter_ref(
    session: Session,
    model_cls: type,
    ref: str | None,
    kind_label: str,
) -> tuple[int | None, bool]:
    """Resolve an optional ``*_ref`` filter to (resolved_id, short_circuit)."""
    if ref is None:
        return None, False
    resolved = resolve_filter_ref(
        session, model_cls, ref, kind_label=kind_label
    )
    if resolved is None:
        return None, True
    return resolved, False


# ---------------------------------------------------------------------------
# WHERE-clause builders
# ---------------------------------------------------------------------------


def _evidence_visible(id_column, record_type) -> tuple:
    """The evidence-rule condition as a tuple of 0 or 1 elements (empty without a review floor)."""
    predicate = linked_evidence_predicate(id_column, record_type)
    return () if predicate is None else (predicate,)


def _apply_identity_filters(
    stmt,
    *,
    species_id: int | None,
    species_entry_id: int | None,
    conformer_group_id: int | None,
    conformer_observation_id: int | None,
):
    if conformer_group_id is not None:
        stmt = stmt.where(ConformerGroup.id == conformer_group_id)
    if species_entry_id is not None:
        stmt = stmt.where(ConformerGroup.species_entry_id == species_entry_id)
    elif species_id is not None:
        # Narrow to groups whose species_entry belongs to the species.
        stmt = stmt.join(
            SpeciesEntry,
            SpeciesEntry.id == ConformerGroup.species_entry_id,
        ).where(SpeciesEntry.species_id == species_id)
    if conformer_observation_id is not None:
        # Match the group that owns this observation.
        # The observation is linked evidence: a rejected / deprecated one named by ref matches nothing.
        stmt = stmt.where(
            exists().where(
                and_(
                    ConformerObservation.conformer_group_id == ConformerGroup.id,
                    ConformerObservation.id == conformer_observation_id,
                    *_evidence_visible(ConformerObservation.id, SubmissionRecordType.conformer_observation),
                )
            )
        )
    return stmt


def _apply_selection_filters(
    stmt,
    *,
    selection_kind,
    has_selection: bool | None,
    assignment_scheme_id: int | None,
):
    if has_selection is not None and selection_kind is None and assignment_scheme_id is None:
        ex = exists().where(
            ConformerSelection.conformer_group_id == ConformerGroup.id
        )
        stmt = stmt.where(ex if has_selection else ~ex)
    if selection_kind is not None or assignment_scheme_id is not None:
        clauses = [
            ConformerSelection.conformer_group_id == ConformerGroup.id,
        ]
        if selection_kind is not None:
            clauses.append(ConformerSelection.selection_kind == selection_kind)
        if assignment_scheme_id is not None:
            clauses.append(
                ConformerSelection.assignment_scheme_id
                == assignment_scheme_id
            )
        ex = exists().where(and_(*clauses))
        # If has_selection is explicitly False alongside kind/scheme it's
        # contradictory; treat it as "must NOT exist" — caller wanted
        # absence of that specific selection.
        if has_selection is False:
            stmt = stmt.where(~ex)
        else:
            stmt = stmt.where(ex)
    return stmt


def _apply_observation_filters(
    stmt,
    *,
    has_observations: bool | None,
    scientific_origin,
):
    if scientific_origin is not None:
        # ``A group matches scientific_origin=X iff it has at least one
        # observation with that origin.''
        stmt = stmt.where(
            _shown_observations_of_group().where(ConformerObservation.scientific_origin == scientific_origin).exists()
        )
        # scientific_origin implies observations exist; if the caller
        # also said has_observations=False, that's a contradiction —
        # honor the explicit boolean and let the conjunction be empty.
    if has_observations is not None:
        ex = _shown_observations_of_group().exists()
        stmt = stmt.where(ex if has_observations else ~ex)
    return stmt


def _apply_basin_shape_filters(stmt, *, wide_basin: bool | None, min_span_deg: float | None):
    """The stored shape of a basin (``basin_is_clique``, ``basin_span_deg``), derived from its optimised members.

    ``wide_basin=true`` is ``basin_is_clique IS FALSE``; ``wide_basin=false`` is ``IS TRUE``; a group with no
    optimised member has NULL and matches neither. Ordering is the route's, unchanged: nothing here ranks.
    """
    if wide_basin is not None:
        stmt = stmt.where(
            ConformerGroup.basin_is_clique.is_(False) if wide_basin else ConformerGroup.basin_is_clique.is_(True)
        )
    if min_span_deg is not None:
        stmt = stmt.where(ConformerGroup.basin_span_deg >= min_span_deg)
    return stmt


def _shown_observations_of_group():
    """``select(ConformerObservation.id)`` over this group's observations the active profile shows.

    A rejected or deprecated observation, and every calculation reached through one, contributes nothing to a
    filter match under curated (the evidence rule); a not-reviewed one does. Without a review floor the
    statement is unchanged.
    """
    sub = select(ConformerObservation.id).where(ConformerObservation.conformer_group_id == ConformerGroup.id)
    return where_visible(
        sub, linked_evidence_predicate(ConformerObservation.id, SubmissionRecordType.conformer_observation)
    )


def _shown_calculations_of_group():
    """``select(Calculation.id)`` over the shown calculations of this group's shown observations."""
    sub = (
        select(Calculation.id)
        .join(
            ConformerObservation,
            ConformerObservation.id == Calculation.conformer_observation_id,
        )
        .where(ConformerObservation.conformer_group_id == ConformerGroup.id)
    )
    sub = where_visible(
        sub, linked_evidence_predicate(ConformerObservation.id, SubmissionRecordType.conformer_observation)
    )
    return where_visible(sub, linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation))


# The evidence family, in the order the filters are applied. Each entry is
# ``(request field, extra WHERE clause, extra JOIN)`` against ``Calculation``.
# One table drives both quantifier modes so ``any`` and ``all`` can never
# disagree about *which* evidence a name refers to.
_EVIDENCE_FILTERS: tuple[tuple[str, Any, Any], ...] = (
    ("has_calculations", None, None),
    ("has_opt", Calculation.type == CalculationType.opt, None),
    ("has_freq", Calculation.type == CalculationType.freq, None),
    ("has_sp", Calculation.type == CalculationType.sp, None),
    (
        "has_geometries",
        None,
        (
            CalculationOutputGeometry,
            CalculationOutputGeometry.calculation_id == Calculation.id,
        ),
    ),
    (
        "has_geometry_validation",
        None,
        (
            CalculationGeometryValidation,
            CalculationGeometryValidation.calculation_id == Calculation.id,
        ),
    ),
    (
        "has_scf_stability",
        None,
        (
            CalculationSCFStability,
            CalculationSCFStability.calculation_id == Calculation.id,
        ),
    ),
)


def _apply_evidence_filters(stmt, request: ConformersSearchRequest):
    """Evidence filters at the conformer-group grain.

    ``request.evidence_match`` chooses the quantifier over the group's
    observations (see :class:`ConformerEvidenceMatch` for the full
    contract):

    - ``any_observation`` (default): ``has_freq=true`` matches a group
      where at least one observation has a ``freq`` calculation;
      ``has_freq=false`` matches a group where none does. This is the
      historical behaviour and is unchanged, so callers that never pass
      ``evidence_match`` see exactly what they saw before.
    - ``all_observations``: ``has_freq=true`` matches a group with at
      least one observation where *every* observation has a ``freq``
      calculation; ``has_freq=false`` matches a group with at least one
      observation where *at least one* lacks it (incomplete coverage).

    A group with no observations matches neither direction under
    ``all_observations`` — an empty basin is not vacuously complete.
    """
    all_observations = (
        request.evidence_match is ConformerEvidenceMatch.all_observations
    )
    for field_name, extra_clause, extra_join in _EVIDENCE_FILTERS:
        want = getattr(request, field_name)
        if want is None:
            continue
        if all_observations:
            stmt = stmt.where(
                _every_observation_clause(
                    want, extra_clause=extra_clause, extra_join=extra_join
                )
            )
        else:
            ex = _calc_exists_in_group(
                extra_clause=extra_clause, extra_join=extra_join
            )
            stmt = stmt.where(ex if want else ~ex)
    return stmt


def _calc_exists_in_group(*, extra_clause=None, extra_join=None):
    """Build an EXISTS clause: a calculation reachable via this conformer
    group (via observation linkage), with optional extra filters."""
    sub = _shown_calculations_of_group()
    if extra_join is not None:
        sub = sub.join(*extra_join)
    if extra_clause is not None:
        sub = sub.where(extra_clause)
    return sub.exists()


def _every_observation_clause(want: bool, *, extra_clause=None, extra_join=None):
    """Clause for the ``all_observations`` quantifier.

    Expressed as "the group has an observation, and (no / some)
    observation lacks the evidence" rather than a COUNT comparison so it
    stays a pair of correlated EXISTS the planner can short-circuit.

    The leading "has an observation" term is load-bearing: without it
    ``NOT EXISTS(observation lacking freq)`` is *true* for a group with
    zero observations, and an empty basin would be reported as fully
    covered.
    """
    observation_in_group = (
        ConformerObservation.conformer_group_id == ConformerGroup.id
    )

    evidence_on_observation = where_visible(
        select(Calculation.id).where(Calculation.conformer_observation_id == ConformerObservation.id),
        linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation),
    )
    if extra_join is not None:
        evidence_on_observation = evidence_on_observation.join(*extra_join)
    if extra_clause is not None:
        evidence_on_observation = evidence_on_observation.where(extra_clause)
    evidence_on_observation = evidence_on_observation.correlate(
        ConformerObservation
    )

    observation_shown = linked_evidence_predicate(
        ConformerObservation.id, SubmissionRecordType.conformer_observation
    )
    shown_observations = where_visible(
        select(ConformerObservation.id).where(observation_in_group), observation_shown
    )
    has_any_observation = shown_observations.correlate(ConformerGroup).exists()
    observation_lacking_evidence = (
        shown_observations.where(~evidence_on_observation.exists()).correlate(ConformerGroup).exists()
    )
    if want:
        return and_(has_any_observation, ~observation_lacking_evidence)
    return and_(has_any_observation, observation_lacking_evidence)


def _apply_method_basis_software_filters(
    stmt, request: ConformersSearchRequest
):
    """Provenance filters narrow conformer groups to those whose
    calculation evidence includes a row matching the supplied
    method/basis/software/workflow. Hidden observations and calculations contribute nothing to a match."""
    return apply_calculation_provenance_filter(stmt, request, _shown_calculations_of_group())


# ---------------------------------------------------------------------------
# Materialization
# ---------------------------------------------------------------------------


def _materialize_records(
    session: Session,
    page_ids: list[int],
    badges: dict[int, RecordReviewBadge],
    includes: set[str],
) -> list[ScientificConformerGroupRecord]:
    if not page_ids:
        return []
    groups = session.scalars(
        select(ConformerGroup).where(ConformerGroup.id.in_(page_ids))
    ).all()
    by_id = {g.id: g for g in groups}
    # Levels of theory for every group on the page in one grouped
    # statement, joined through ``conformer_observation``. Resolved here
    # rather than inside ``build_group_record`` because the builder holds
    # one group and would therefore issue one statement per record --
    # exactly the slope ``test_record_builder_statement_cost.py`` fails on.
    levels_index = levels_of_theory.for_conformer_groups(session, page_ids)
    records: list[ScientificConformerGroupRecord] = []
    for cid in page_ids:
        cg = by_id.get(cid)
        if cg is None:  # pragma: no cover — race with delete
            continue
        records.append(
            build_group_record(
                session,
                cg=cg,
                cg_badge=badges[cid],
                includes=includes,
                levels_map=levels_index.for_owner(cid),
            )
        )
    return records


# ---------------------------------------------------------------------------
# Empty + echo helpers
# ---------------------------------------------------------------------------


def _empty_response(
    request: ConformersSearchRequest,
    includes: set[str],
    offset: int,
    limit: int,
    *,
    constrained_omitted: int = 0,
) -> ScientificConformersSearchResponse:
    return ScientificConformersSearchResponse(
        request=RequestEcho(
            filter=_request_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=review_summary([]),
        records=[],
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
        constrained_groups_omitted=constrained_omitted,
    )


def _request_filter_echo(request: ConformersSearchRequest) -> dict[str, Any]:
    """Return the caller's filter inputs verbatim (post-parse).

    ``evidence_match`` is always echoed, including when the caller did
    not supply it. It changes what the ``has_*`` filters mean, so a
    response that reported the filters without reporting the quantifier
    would be ambiguous in exactly the way this parameter exists to fix.
    """
    out: dict[str, Any] = {}
    for name in (*_MEANINGFUL_FILTER_FIELDS, "evidence_match", "include_constrained", "include_rejected", "include_deprecated", "min_review_status"):
        value = getattr(request, name)
        if value is None:
            continue
        out[name] = value.value if hasattr(value, "value") else value
    return out


__all__ = [
    "search_conformers",
]
