"""Service implementation for /api/v1/scientific/kinetics/search.

Chemistry-first kinetics search composes the existing reaction discovery
and kinetics retrieval services so callers do not have to chain ids
manually.

Composition order (final response ordering):

1. Resolve reaction/reaction_entry candidates using the same matching
   rules as ``search_reactions`` (``orientation`` and ``match`` handling
   included, so ``match`` defaults to containment here too).
2. For each surviving reaction_entry, fetch its kinetics records with
   ``get_reaction_kinetics``.
3. Order the flat list of records by the RECORD's own review rank, then its
   own deposition time (``created_at`` DESC), then its own id DESC. The
   parent entry's review standing and id order nothing: a record is not
   ranked by who its parent is, and records of one entry are not kept
   together.
4. Paginate the flat list. Every matching record is returned; none is picked.

Non-TS-backed kinetics surface here exactly as in the detail endpoint —
TS-chain provenance fields are ``null`` and the records are not hidden.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models.common import SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.schemas.reads._method_family import echo_source_provenance
from app.schemas.reads.scientific_common import (
    REVIEW_RANK,
    ReviewStatusSummary,
    browse_order,
)
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.schemas.reads.scientific_kinetics_search import (
    KineticsSearchReactionContext,
    KineticsSearchRecord,
    KineticsSearchRequest,
    RequestEcho,
    ScientificKineticsSearchResponse,
)
from app.schemas.reads.scientific_reactions import ReactionSearchRequest
from app.services.scientific_read.common import (
    attach_rests_on,
    build_pagination,
    collect_bounded_pages,
    reject_client_sort,
    review_summary,
    validate_includes,
    validate_pagination,
    validate_temperature_range,
    withdrawn_among_parents,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.keyset import Paging
from app.services.scientific_read.kinetics import get_reaction_kinetics
from app.services.scientific_read.public_assessments import (
    attach_kinetics_trust,
)
from app.services.scientific_read.reactions import search_reactions

# ``trust`` is legal here: ``records[*].kinetics.trust`` is declared one
# level down, inside the ``kinetics`` wrapper, so the token must be accepted
# for the field to carry a value. The value is
# built for the returned page (see :func:`attach_kinetics_trust` below), and
# the route drops the key when the caller did not ask for it.
#
# It is **internal-tokenized**: ``include=all`` does not expand to it. The
# evaluator walks a 14-entry eager-load graph, and a convenience token must
# not buy that on a caller's behalf.
_LEGAL_INCLUDE_TOKENS: set[str] = {
    "provenance",
    "calculations",
    "artifacts",
    "review",
    "species",
    "transition_states",
    "path_search",
    "irc",
    "internal_ids",
    "all",
    "assessments",
    "trust",
}
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids", "assessments", "trust"}

# Tokens passed through to the kinetics detail endpoint (it has its own
# legal set; intersection prevents 422 noise from cross-endpoint tokens).
_KINETICS_LEGAL_INCLUDES_PASSTHROUGH = {
    "provenance",
    "calculations",
    "transition_states",
    "path_search",
    "irc",
    "review",
    "artifacts",
}

_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")


def search_kinetics(
    session: Session, request: KineticsSearchRequest, *, with_sources: bool = False
) -> ScientificKineticsSearchResponse:
    """Chemistry-first kinetics search.

    Returns kinetics records along with the resolved reaction/reaction_entry
    identity context. Composes :func:`search_reactions` and
    :func:`get_reaction_kinetics` — non-TS-backed kinetics surface with null
    TS-chain provenance; nothing is fabricated.

    :param session: SQLAlchemy session.
    :param request: Parsed request model.
    :returns: ``ScientificKineticsSearchResponse``.
    :raises ValueError: 422 for sort/pagination/include/temperature validation.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    paging = Paging("/scientific/kinetics/search", request, offset=offset, limit=limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/kinetics/search",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)
    validate_temperature_range(
        request.coverage_temperature_min_k,
        request.coverage_temperature_max_k,
        min_name="coverage_temperature_min_k",
        max_name="coverage_temperature_max_k",
    )

    # 1) Resolve reaction_entries.
    def fetch_reaction_page(page_offset: int, page_limit: int):
        return search_reactions(
            session,
            ReactionSearchRequest(
                reactants=request.reactants,
                products=request.products,
                reactant_entry_refs=request.reactant_entry_refs,
                product_entry_refs=request.product_entry_refs,
                orientation=request.orientation,
                match=request.match,
                family=request.family,
                reaction_ref=request.reaction_ref,
                reaction_entry_ref=request.reaction_entry_ref,
                min_review_status=None,
                include_rejected=request.include_rejected,
                include_deprecated=request.include_deprecated,
                offset=page_offset,
                limit=page_limit,
                include=[],
            ),
            scope_entries=True,
        )

    reaction_records = collect_bounded_pages(
        fetch_reaction_page,
        resource_name="reaction discovery candidates",
    )

    # Flatten reaction records into reaction context tuples.
    reaction_contexts: list[tuple[KineticsSearchReactionContext, int]] = []
    for r_record in reaction_records:
        ctx = KineticsSearchReactionContext(
            reaction_id=r_record.reaction_id,
            reaction_ref=r_record.reaction_ref,
            reaction_entry_id=r_record.reaction_entry_id,
            reaction_entry_ref=r_record.reaction_entry_ref,
            deposit_position=r_record.deposit_position,
            equation=r_record.equation,
            family=r_record.family,
            depositor_supplied=r_record.depositor_supplied,
            entry_orientation=r_record.entry_orientation,
            reactants=r_record.reactants,
            products=r_record.products,
            reaction_entry_review=r_record.review,
        )
        reaction_contexts.append((ctx, r_record.reaction_entry_id))

    if not reaction_contexts:
        return _empty_response(request, includes, offset, limit)

    # 2) Per entry, retrieve kinetics with review-then-newest ordering already applied.
    inner_includes = sorted(includes & _KINETICS_LEGAL_INCLUDES_PASSTHROUGH)

    withdrawn_ids = withdrawn_among_parents(
        session,
        Kinetics,
        Kinetics.reaction_entry_id,
        [entry_id for _, entry_id in reaction_contexts],
        SubmissionRecordType.kinetics,
    )
    flat: list[KineticsSearchRecord] = []
    for ctx, entry_id in reaction_contexts:
        def fetch_kinetics_page(
            page_offset: int,
            page_limit: int,
            reaction_entry_id: int = entry_id,
        ):
            return get_reaction_kinetics(
                session,
                reaction_entry_id=reaction_entry_id,
                request=KineticsReadRequest(
                    coverage_temperature_min_k=request.coverage_temperature_min_k,
                    coverage_temperature_max_k=request.coverage_temperature_max_k,
                    pressure_bar=request.pressure_bar,
                    model_kind=request.model_kind,
                    level_of_theory_id=request.level_of_theory_id,
                    level_of_theory_ref=request.level_of_theory_ref,
                    software=request.software,
                    method=request.method,
                    basis=request.basis,
                    software_version=request.software_version,
                    workflow_tool=request.workflow_tool,
                    workflow_tool_version=request.workflow_tool_version,
                    method_family=request.method_family,
                    dft_rung_min=request.dft_rung_min,
                    dft_rung_max=request.dft_rung_max,
                    scientific_origin=request.scientific_origin,
                    min_review_status=request.min_review_status,
                    include_rejected=request.include_rejected,
                    include_deprecated=request.include_deprecated,
                    include=inner_includes,
                    offset=page_offset,
                    limit=page_limit,
                ),
                withdrawn_ids=withdrawn_ids,
            )

        kinetics_records = collect_bounded_pages(
            fetch_kinetics_page,
            resource_name="kinetics candidates for one reaction entry",
        )
        for kinetics_record in kinetics_records:
            flat.append(
                KineticsSearchRecord(reaction=ctx, kinetics=kinetics_record)
            )

    if not flat:
        return _empty_response(request, includes, offset, limit)

    # 3) Display order over the flat list: the record's own review rank, deposition time and id. Nothing about the
    # parent entry takes part.
    flat = paging.snapshot(flat, id_of=lambda rec: rec.kinetics.kinetics_id)
    page = paging.window(
        flat,
        key_of=lambda rec: (
            REVIEW_RANK[rec.kinetics.review.status],
            -rec.kinetics.created_at.timestamp(),
            -rec.kinetics.kinetics_id,
        ),
    )
    returned = page.items

    # Trust is resolved for the returned page and for nothing else — see the
    # matching comment in ``thermo_search``. Forwarding the token into
    # ``get_reaction_kinetics`` would load the evidence graph once per
    # matched reaction entry, over every candidate the search walked.
    if "trust" in includes:
        attach_kinetics_trust(
            session,
            [(rec.kinetics, rec.kinetics.kinetics_id) for rec in returned],
        )

    if with_sources:
        attach_rests_on(
            session, SubmissionRecordType.kinetics, {rec.kinetics.kinetics_id: rec.kinetics.review for rec in returned}
        )

    summary = review_summary(rec.kinetics.review for rec in flat)

    return ScientificKineticsSearchResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=summary,
        records=returned,
        pagination=build_pagination(
            offset=offset,
            limit=limit,
            returned=len(returned),
            total=page.total,
            page=page,
        ),
        **page.envelope(),
    )


def _filter_echo(request: KineticsSearchRequest) -> dict[str, object]:
    echo: dict[str, object] = {}
    if request.reactants:
        echo["reactants"] = list(request.reactants)
    if request.products:
        echo["products"] = list(request.products)
    echo["orientation"] = request.orientation.value
    echo["match"] = request.match.value
    if request.family is not None:
        echo["family"] = request.family
    if request.coverage_temperature_min_k is not None:
        echo["coverage_temperature_min_k"] = request.coverage_temperature_min_k
    if request.coverage_temperature_max_k is not None:
        echo["coverage_temperature_max_k"] = request.coverage_temperature_max_k
    if request.pressure_bar is not None:
        echo["pressure_bar"] = request.pressure_bar
    if request.model_kind is not None:
        echo["model_kind"] = request.model_kind.value
    if request.level_of_theory_id is not None:
        echo["level_of_theory_id"] = request.level_of_theory_id
    if request.level_of_theory_ref is not None:
        echo["level_of_theory_ref"] = request.level_of_theory_ref
    if request.reaction_ref is not None:
        echo["reaction_ref"] = request.reaction_ref
    if request.reaction_entry_ref is not None:
        echo["reaction_entry_ref"] = request.reaction_entry_ref
    if request.software is not None:
        echo["software"] = request.software
    echo_source_provenance(request, echo)
    if request.min_review_status is not None:
        echo["min_review_status"] = request.min_review_status.value
    if request.include_rejected:
        echo["include_rejected"] = True
    if request.include_deprecated:
        echo["include_deprecated"] = True
    return echo


def _empty_response(
    request: KineticsSearchRequest,
    includes: set[str],
    offset: int,
    limit: int,
) -> ScientificKineticsSearchResponse:
    return ScientificKineticsSearchResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=ReviewStatusSummary(),
        records=[],
        pagination=build_pagination(
            offset=offset,
            limit=limit,
            returned=0,
            total=0,
        ),
    )
