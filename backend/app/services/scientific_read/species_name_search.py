"""Find species by name (``GET /scientific/species/name-search``).

The query text is only ever a bound parameter: exact is an equality on the normalised key, prefix is a code-point
range (``>= q`` and ``< q_next``). No ``LIKE``, no regular expression, no outbound lookup. A species merged into
another is answered with the survivor; a species is listed only when it has a live entry the read profile shows and
that is not reference-only. Those entries are counted, and listed apart under ``include_reference=true``.
"""

from __future__ import annotations

from sqlalchemy import and_, collate, exists, func, select, text
from sqlalchemy.orm import Session, aliased

from app.api.config import settings
from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.species import Species, SpeciesEntry
from app.db.models.species_name import SpeciesName
from app.schemas.reads.scientific_common import OrderEcho, browse_order
from app.schemas.reads.scientific_species_name_search import (
    NAME_ORDER_STATEMENT,
    NameMatchMode,
    ReferenceSpeciesNameMatch,
    SpeciesNameMatch,
    SpeciesNameSearchRequestEcho,
    SpeciesNameSearchResponse,
)
from app.services.scientific_read import reference_list, reference_tier
from app.services.scientific_read.common import molecular_formula_expr, visible_statuses
from app.services.scientific_read.sql_review import join_review, visible_review_filter
from app.services.species_name_normalisation import (
    is_valid_query_key,
    normalise_name,
    prefix_upper_bound,
)

QUERY_INVALID_MESSAGE = (
    "species_name_query_invalid: the query must be 2 to 64 characters of letters, digits, spaces and - , ' ( ) [ ] + . :"
)


#: Longer raw input is refused before it is normalised.
_MAX_RAW_LENGTH = 256


def _name_order() -> OrderEcho:
    return browse_order("name_key", "species_ref").model_copy(update={"statement": NAME_ORDER_STATEMENT})


def validate_query(raw: str) -> str:
    """The normalised key of ``raw``. Raises ``ValueError`` (422) without echoing the input."""
    if len(raw) > _MAX_RAW_LENGTH:
        raise ValueError(QUERY_INVALID_MESSAGE)
    key = normalise_name(raw)
    if not is_valid_query_key(raw, key):
        raise ValueError(QUERY_INVALID_MESSAGE)
    return key


def _key_predicate(key: str, match: NameMatchMode):
    """The name-key condition: equality for exact, a code-point range for prefix. ``"C"`` collation by column definition."""
    name_key_c = SpeciesName.name_key
    if match is NameMatchMode.exact:
        return name_key_c == key
    predicate = name_key_c >= key
    upper = prefix_upper_bound(key)
    return and_(predicate, name_key_c < upper) if upper is not None else predicate


def _statement(*, key: str, match: NameMatchMode, visible: set[RecordReviewStatus], limit: int):
    """One row per (normalised name, surviving species), alphabetical, at most ``limit`` rows."""
    named = aliased(Species)
    survivor = aliased(Species)
    key_predicate = _key_predicate(key, match)

    entries = select(SpeciesEntry.id).where(
        SpeciesEntry.species_id == survivor.id, SpeciesEntry.merged_into_species_entry_id.is_(None)
    )
    entries, review = join_review(entries, SpeciesEntry.id, SubmissionRecordType.species_entry)
    entries = entries.where(visible_review_filter(review, visible, record_type=SubmissionRecordType.species_entry))
    if reference_tier.wall_active():
        # Before DISTINCT ON, ORDER BY and LIMIT, so the page and ``truncated`` are those of the listed species.
        entries = entries.where(reference_tier.entry_listed_predicate(reference_tier.reference_only_species_entry(SpeciesEntry.id)))

    inner = (
        select(
            SpeciesName.id.label("name_id"),
            SpeciesName.name.label("name"),
            SpeciesName.name_key.label("name_key"),
            SpeciesName.kind.label("kind"),
            SpeciesName.source_kind.label("source_kind"),
            survivor.id.label("species_id"),
            survivor.public_ref.label("species_ref"),
            survivor.smiles.label("smiles"),
            survivor.kind.label("molecule_kind"),
        )
        .join(named, named.id == SpeciesName.species_id)
        .join(survivor, survivor.id == func.coalesce(named.merged_into_species_id, named.id))
        .where(
            SpeciesName.retired_at.is_(None),
            key_predicate,
            survivor.merged_into_species_id.is_(None),
            exists(entries),
        )
        # The same name on a merged species and on its survivor is one match.
        .distinct(SpeciesName.name_key, survivor.id)
        .order_by(SpeciesName.name_key, survivor.id, SpeciesName.id)
        .subquery("name_matches")
    )
    order = (inner.c.name_key, collate(inner.c.species_ref, "C"), inner.c.name_id)
    page = select(inner).order_by(*order).limit(limit + 1).subquery("name_page")
    # The formula (an RDKit call) is computed for the listed rows only, not for every match.
    return select(page, molecular_formula_expr(page.c.smiles, page.c.molecule_kind).label("formula")).order_by(
        page.c.name_key, collate(page.c.species_ref, "C"), page.c.name_id
    )


def _reference_count_statement(*, key: str, match: NameMatchMode, statuses: set[RecordReviewStatus]):
    """How many live reference-only entries the survivors of every name match hold, a status the request keeps."""
    named = aliased(Species)
    survivor = aliased(Species)
    stmt = (
        select(func.count(SpeciesEntry.id.distinct()))
        .select_from(SpeciesName)
        .join(named, named.id == SpeciesName.species_id)
        .join(survivor, survivor.id == func.coalesce(named.merged_into_species_id, named.id))
        .join(SpeciesEntry, SpeciesEntry.species_id == survivor.id)
    )
    stmt, review = join_review(stmt, SpeciesEntry.id, SubmissionRecordType.species_entry)
    return stmt.where(
        SpeciesName.retired_at.is_(None),
        _key_predicate(key, match),
        survivor.merged_into_species_id.is_(None),
        SpeciesEntry.merged_into_species_entry_id.is_(None),
        visible_review_filter(review, statuses, record_type=SubmissionRecordType.species_entry),
        reference_tier.reference_only_species_entry(SpeciesEntry.id),
    )


def search_species_names(session: Session, *, q: str, match: NameMatchMode, limit: int) -> SpeciesNameSearchResponse:
    key = validate_query(q)
    visible = visible_statuses(min_review_status=None, include_rejected=False, include_deprecated=False)
    # The read's own time limit, never looser than the session's; the savepoint rollback puts the session's back.
    session_limit = session.scalar(text("SELECT setting::bigint FROM pg_settings WHERE name = 'statement_timeout'"))
    limit_ms = int(settings.name_search_statement_timeout_ms)
    if session_limit:
        limit_ms = min(limit_ms, int(session_limit))
    savepoint = session.begin_nested()
    try:
        session.execute(text(f"SET LOCAL statement_timeout = {limit_ms}"))
        # JIT compilation costs more than this read takes to run.
        session.execute(text("SET LOCAL jit = off"))
        rows = session.execute(_statement(key=key, match=match, visible=visible, limit=limit)).all()
        if reference_tier.wall_active() and not reference_tier.listing_is_reference():
            statuses = reference_tier.count_statuses(include_rejected=False, include_deprecated=False)
            counted = session.scalar(_reference_count_statement(key=key, match=match, statuses=statuses))
            reference_tier.record_reference_entry_count(int(counted or 0), scope=SubmissionRecordType.species_entry.value)
    finally:
        savepoint.rollback()
    truncated = len(rows) > limit
    matches = []
    for row in rows[:limit]:
        matches.append(
            SpeciesNameMatch(
                species_ref=row.species_ref,
                formula=row.formula,
                smiles=row.smiles,
                name=row.name,
                kind=row.kind,
                source_kind=row.source_kind,
            )
        )
    return SpeciesNameSearchResponse(
        request=SpeciesNameSearchRequestEcho(query_key=key, match=match, limit=limit),
        matches=matches,
        truncated=truncated,
        order=_name_order(),
    )


def attach_reference_matches(
    payload: SpeciesNameSearchResponse, session: Session, *, q: str, match: NameMatchMode, limit: int
) -> SpeciesNameSearchResponse:
    """With ``include_reference=true``, add the species listed only by reference-only entries; otherwise return ``payload``.

    The same search again under the reference listing, with the same ``limit``: it is never paged.
    """
    if not (reference_tier.include_reference() and reference_tier.wall_active()):
        return payload
    with reference_list.reference_listing():
        second = search_species_names(session, q=q, match=match, limit=limit)
    payload.reference_entries = reference_list.reference_entry_items(second.matches, ReferenceSpeciesNameMatch)
    payload.reference_truncated = second.truncated
    return payload
