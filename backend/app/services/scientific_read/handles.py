"""Handle resolution: integer PKs and public refs are interchangeable.

A *handle* is a string that names a row by either:

- its integer primary key (``"42"``), or
- its public ref (``"spe_..."``, ``"rxe_..."``, ``"lot_..."``, ...).

Routes that historically accepted ``{id}`` path parameters keep working
because integer strings are parsed as PKs. Search endpoints gain
``*_ref`` query/body fields that resolve to the same row as their
``*_id`` siblings.

Errors raised here use the project's existing `ValueError` → 422 and
`NotFoundError` → 404 convention. The exception ``args[0]`` is formatted
as ``"<stable_code>: <human message>"`` so callers see a stable error
code in ``response.json()["detail"]``.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Callable

from sqlalchemy import func, null, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql import ColumnElement

from app.api.error_contract import CodedValueError
from app.api.errors import not_found
from app.db.models.calculation import Calculation
from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.composite_scheme import CompositeScheme
from app.db.models.energy_correction import (
    EnergyCorrectionScheme,
    FrequencyScaleFactor,
)
from app.db.models.geometry import Geometry
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from app.db.models.literature import Literature
from app.db.models.network import Network
from app.db.models.network_pdep import NetworkKinetics, NetworkSolve
from app.db.models.reaction import ChemReaction, ReactionEntry
from app.db.models.record_review import RecordReview
from app.db.models.species import (
    ConformerGroup,
    ConformerObservation,
    Species,
    SpeciesEntry,
)
from app.db.models.statmech import Statmech
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.db.models.transport import Transport
from app.schemas.reads.scientific_common import REVIEW_FLOOR_ORDER
from app.services.public_refs import PREFIXES
from app.services.record_deletion import raise_if_deleted, raise_if_deleted_id, record_type_for_model
from app.services.scientific_read.hidden_by_default import record_forwarded_ref
from app.services.species_merge import MERGE_COLUMNS

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    pass


# ---------------------------------------------------------------------------
# Handle grammar
# ---------------------------------------------------------------------------


_INTEGER_RE = re.compile(r"^[1-9]\d*$")
# Public refs are <prefix>_<base32 lowercase body, 26 chars in current spec>.
# Allow alphanumerics in the body to stay forward-compatible with future
# encodings; the body length is validated by attempting a row lookup, not
# by a strict regex.
_REF_RE = re.compile(r"^([a-z]+)_([A-Za-z0-9]+)$")


def is_integer_handle(value: str) -> bool:
    """Return True iff *value* is a positive integer string (PK form)."""
    return bool(_INTEGER_RE.match(value))


def is_ref_handle(value: str) -> bool:
    """Return True iff *value* matches the ``<prefix>_<body>`` grammar."""
    return bool(_REF_RE.match(value))


def parse_handle(value: str) -> tuple[str, Any]:
    """Classify *value* as ``("id", int)`` or ``("ref", str)``.

    Whitespace-only or empty input is rejected with ``invalid_handle``.
    Strings that match neither shape are also ``invalid_handle``.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_handle: handle must be a non-empty string")
    stripped = value.strip()
    if is_integer_handle(stripped):
        return ("id", int(stripped))
    if is_ref_handle(stripped):
        return ("ref", stripped)
    raise ValueError(
        f"invalid_handle: {stripped!r} is neither an integer id nor a "
        "<prefix>_<body> public ref"
    )


def handle_type_mismatch_error(
    kind_label: str,
    expected_prefix: str,
    prefix: str,
    *,
    noun: str,
) -> CodedValueError:
    """The 422 for a public ref carrying the wrong resource's prefix.

    ``handle_type_mismatch`` names a relationship — two prefixes that are
    not the same one — and names neither of them, which is the case
    :class:`~app.api.code_catalogue.Shape.relationship` is about. The two
    prefixes and the resource expected therefore go in ``context``, where
    a client can read them without parsing the sentence. Nothing here is a
    database id: a prefix is a schema-level constant and the supplied ref
    is the caller's own input.

    ``message_prefix=True`` keeps ``str(exc)`` -- and so the response's
    ``detail`` -- identical to a ``ValueError(f"handle_type_mismatch:
    ...")``. The ``code`` is declared on the exception rather than promoted
    out of the sentence, so the catalogue entry is on
    :attr:`~app.api.code_catalogue.Surface.coded_exception`.

    :param noun: ``"handle"`` on a path lookup, ``"ref"`` on a filter --
        the two call sites word it differently and the published prose is
        preserved exactly, prefix included.
    """
    return CodedValueError(
        "handle_type_mismatch",
        f"expected a {kind_label} {noun} "
        f"(prefix {expected_prefix!r}) but got prefix {prefix!r}",
        context={
            "expected_kind": kind_label,
            "expected_prefix": expected_prefix,
            "supplied_prefix": prefix,
        },
    )


def prefix_for(model_cls: type) -> str:
    """Return the public-ref prefix registered for *model_cls* (e.g. ``'spe'``).

    Raises ``KeyError`` (server-side bug) if the model has no prefix —
    that indicates ``PREFIXES`` is missing an entry, which should be
    fixed in ``app.services.public_refs``.
    """
    return PREFIXES[model_cls.__name__]


# ---------------------------------------------------------------------------
# Merged rows forward one hop
# ---------------------------------------------------------------------------


_UNSET: object = object()


def _id_and_marker(model_cls: type):
    """``(id, merged-into id)`` for a model that can be merged away; ``(id, NULL)`` for any other, so one lookup serves both."""
    column_name = MERGE_COLUMNS.get(model_cls)
    marker = getattr(model_cls, column_name) if column_name is not None else null()
    return model_cls.id, marker


def forward_merged(session: Session, model_cls: type, row_id: int, *, into: object = _UNSET) -> int:
    """The row a species, species entry or reaction stands for: itself, or the row it was merged into.

    A merged row is kept with its public ref, so a citation of it still resolves; it forwards one hop
    (a trigger refuses a chain) to the survivor, which holds the results. The forwarding is reported in the
    response's ``request.merged_refs``. Any other model is returned unchanged.
    """
    column_name = MERGE_COLUMNS.get(model_cls)
    if column_name is None:
        return row_id
    if into is _UNSET:
        into = session.scalar(select(getattr(model_cls, column_name)).where(model_cls.id == row_id))
    if into is None:
        return row_id
    refs = dict(
        session.execute(
            select(model_cls.id, model_cls.public_ref).where(model_cls.id.in_([row_id, into]))
        ).all()
    )
    record_forwarded_ref(refs[row_id], refs[into])
    return into


# ---------------------------------------------------------------------------
# Path-handle resolution (404 on missing)
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Curated-profile withheld set on detail-by-ref reads
# ---------------------------------------------------------------------------


#: ORM class → review vocabulary term, for handles that address a record the
#: endpoint then *returns*.
#:
#: Two exclusions, both deliberate.
#:
#: **Structure, vocabulary and provenance** — geometry, level of theory,
#: literature, frequency scale factors, energy-correction schemes — carry no
#: ``record_review`` row and make no reviewable claim of their own. Gating them
#: would make ``profile=curated`` 404 on the level of theory that a curated
#: record cites. The requirement attaches to the claim a record makes, not to
#: its type.
#:
#: **Scoping parents** — ``species``, ``species_entry``, ``chem_reaction``,
#: ``reaction_entry`` — are absent even though they *are* reviewable. Their
#: handles appear as the path parameter of subresource reads
#: (``/species-entries/{ref}/thermo``), where they say *which* records to look
#: under, not what is returned. Gating them would hide an approved thermo
#: behind an identity row that merely had not been reviewed yet — and on a
#: corpus where everything starts ``not_reviewed``, it would 404 the entire
#: curated surface. The floor for those reads is applied where it belongs, to
#: the products themselves, by ``visible_statuses``.
_REVIEWABLE_HANDLE_TYPES: dict[type, SubmissionRecordType] = {
    Calculation: SubmissionRecordType.calculation,
    Statmech: SubmissionRecordType.statmech,
    Transport: SubmissionRecordType.transport,
    ConformerGroup: SubmissionRecordType.conformer_group,
    ConformerObservation: SubmissionRecordType.conformer_observation,
    TransitionState: SubmissionRecordType.transition_state,
    TransitionStateEntry: SubmissionRecordType.transition_state_entry,
    Network: SubmissionRecordType.network,
    NetworkSolve: SubmissionRecordType.network_solve,
}


#: ORM class → ``(fk column, parent ORM class)`` for records whose review state
#: lives on a *parent*.
#:
#: ``network_kinetics`` is a returned record with its own detail endpoint, but
#: it has no ``record_review`` row in principle: a set of k(T,P) coefficients is
#: reviewed as part of the ``network_solve`` that produced it, never on its own.
#: Left out of the map entirely it sailed through the curated gate: a withheld ``network_kinetics`` returned 200
#: while its own parent correctly 404'd. Judged by its solve, it is served or withheld exactly as the solve is.
_PARENT_DERIVED_HANDLE_TYPES: dict[type, tuple[str, type]] = {
    NetworkKinetics: ("solve_id", NetworkSolve),
}


def _resolve_review_target(
    session: Session, model_cls: type, row_id: int
) -> tuple[SubmissionRecordType, int] | None:
    """The ``(record_type, record_id)`` whose review governs this handle.

    Returns ``None`` for handles the curated gate does not cover at all.
    """
    record_type = _REVIEWABLE_HANDLE_TYPES.get(model_cls)
    if record_type is not None:
        return record_type, row_id

    derived = _PARENT_DERIVED_HANDLE_TYPES.get(model_cls)
    if derived is None:
        return None
    fk_column, parent_cls = derived
    # The parent FK is NOT NULL and the caller has already checked that the row exists, so there is always a parent.
    parent_id = session.scalar(
        select(getattr(model_cls, fk_column)).where(model_cls.id == row_id)
    )
    return _REVIEWABLE_HANDLE_TYPES[parent_cls], parent_id


def status_hidden_under_profile(status: RecordReviewStatus, *, profile: Any = None) -> bool:
    """Whether a record at ``status`` is hidden by the read profile's review floor.

    The record floor: which RECORDS a list, search, browse or select returns, and which subject a list-gated response may
    name. With no floor (exploratory, or outside a scientific request) nothing is hidden.

    Detail-by-ref is not decided here. A detail read serves any record that is not in the withheld
    set (``common.evidence_withheld_under_profile``: ``rejected`` and ``deprecated``), badged; see
    :func:`_gated_status`.

    ``profile`` defaults to the request's profile; callers outside the request context (streams,
    which captured their profile eagerly) pass it explicitly.
    """
    from app.services.scientific_read.profile import current_read_profile

    resolved = profile if profile is not None else current_read_profile()
    floor = resolved.review_floor
    if floor is None:
        return False
    return REVIEW_FLOOR_ORDER[status] > REVIEW_FLOOR_ORDER[floor]


def _gated_status(
    session: Session, model_cls: type, row_id: int, *, floor: bool
) -> RecordReviewStatus | None:
    """The review status that keeps this record out of the answer under the active profile, or ``None`` if it is served.

    ``floor=False`` (a detail read): the withheld set, ``rejected`` and ``deprecated`` under a profile with a review floor;
    a ``not_reviewed`` or ``under_review`` record (or one with no review row) is served, badged.
    ``floor=True`` (a select target, a candidate population): the approved record floor, as for a list. No floor, or an
    ungated type, answers ``None`` and issues no review query.
    """
    from app.services.scientific_read.common import evidence_withheld_under_profile
    from app.services.scientific_read.profile import current_read_profile

    if current_read_profile().review_floor is None:
        return None
    target = _resolve_review_target(session, model_cls, row_id)
    if target is None:
        return None
    record_type, record_id = target

    review = session.scalars(
        select(RecordReview).where(
            RecordReview.record_type == record_type,
            RecordReview.record_id == record_id,
        )
    ).first()
    status = review.status if review is not None else RecordReviewStatus.not_reviewed
    hidden = status_hidden_under_profile(status) if floor else evidence_withheld_under_profile(status)
    return status if hidden else None


def _enforce_handle_gate(
    session: Session, model_cls: type, row_id: int, kind_label: str, ref: str | None = None, *, floor: bool = False
) -> None:
    """Under ``profile=curated``, answer 404 for a record the gate keeps out: the withheld set for a detail read.

    Search endpoints get the record floor from ``visible_statuses``, but roughly half the read services never call it:
    every detail-by-ref read resolves a handle and returns the row directly. This is the one function every
    detail-by-ref read passes through, so the rule cannot be forgotten by an endpoint. Records whose review state lives on
    a parent are judged by that parent, see :data:`_PARENT_DERIVED_HANDLE_TYPES`.

    The detail of a record that is merely ``not_reviewed`` or
    ``under_review`` is served, and the response carries its review badge; only the withheld set answers 404. Lists,
    searches, browses and selects keep the approved floor: a select resolves the records it selects over (``floor=True``,
    :func:`resolve_selection_handle`) as a list does.

    The response is the same 404 ``handle_not_found`` an unknown ref produces, including the ref the caller supplied
    (``ref``), so the two cannot be told apart by their detail text either. That is deliberate: a record kept out is
    simply not part of the addressable surface, and a distinguishable "exists but is withheld" would leak review state
    to anonymous callers.

    :raises NotFoundError: the record is kept out.
    """
    status = _gated_status(session, model_cls, row_id, floor=floor)
    if status is None:
        if not floor:
            _enforce_reference_tier(session, model_cls, row_id, kind_label, ref)
        return

    logger.info(
        "path_handle_withheld_under_profile kind=%s row_id=%d status=%s floor=%s",
        kind_label,
        row_id,
        status.value,
        floor,
    )
    raise not_found(kind_label, ref=ref, code="handle_not_found")


def _enforce_reference_tier(session: Session, model_cls: type, row_id: int, kind_label: str, ref: str | None) -> None:
    """Under the reference-tier wall, answer 404 ``record_is_reference_tier`` for a reference-tier product record.

    With ``include_reference=true`` the record is served and its ref is registered so the response places it under
    ``reference_record``. No wall (outside a read request, a select, an export, a release): nothing happens and no
    statement is issued. The ref is echoed only when the caller supplied it.
    """
    from app.services.scientific_read import reference_tier

    if not reference_tier.wall_active():
        return
    target = _resolve_review_target(session, model_cls, row_id)
    if target is None or not reference_tier.wall_active(target[0]):
        return
    record_type, record_id = target
    basis = session.scalar(
        select(RecordReview.evidence_basis).where(
            RecordReview.record_type == record_type, RecordReview.record_id == record_id
        )
    )
    if not reference_tier.is_reference_tier(basis):
        return
    if reference_tier.include_reference():
        import dataclasses

        from app.services.scientific_read.profile import (
            current_read_profile,
            set_current_read_profile,
        )
        from app.services.scientific_read.ref_guard import current_ref_guard_context

        # The answer is the reference view of this record: what it holds (its fits, its warnings) is built without the
        # wall, and the response places it under ``reference_record``.
        set_current_read_profile(dataclasses.replace(current_read_profile(), reference_wall=False))

        context = current_ref_guard_context()
        if context is not None:
            context.reference_subject_refs.add(
                ref or session.scalar(select(model_cls.public_ref).where(model_cls.id == row_id))
            )
        return
    logger.info("path_handle_reference_tier kind=%s row_id=%d", kind_label, row_id)
    raise reference_tier.reference_tier_not_found(kind_label, ref=ref, record_type=record_type)


def resolve_path_handle(
    session: Session,
    model_cls: type,
    handle: str,
    *,
    kind_label: str,
    floor: bool = False,
) -> int:
    """Resolve a path-level handle (integer PK or public ref) to an integer id.

    Used by detail routes like ``/species-entries/{handle}/thermo``. Under ``curated`` a detail read answers 404 for the
    withheld set only; ``floor=True`` applies the approved record floor instead, for a select target
    (see :func:`resolve_selection_handle`).

    - Integer handle: SELECT by id. Missing → 404.
    - Public ref with the expected prefix: SELECT by ``public_ref``.
      Missing → 404. Wrong prefix → 422 ``handle_type_mismatch``.
    - Malformed handle: 422 ``invalid_handle``.

    :param session: SQLAlchemy session.
    :param model_cls: ORM class whose row is being addressed.
    :param handle: raw string from the path parameter.
    :param kind_label: human-readable resource label for error messages
        (e.g. ``"species_entry"``).
    :returns: integer primary key of the resolved row.
    :raises ValueError: 422 for malformed or wrong-type handles.
    :raises NotFoundError: 404 when the row does not exist.
    """
    kind, parsed = parse_handle(handle)
    expected_prefix = prefix_for(model_cls)

    if kind == "id":
        row_id = int(parsed)
        found = session.execute(
            select(*_id_and_marker(model_cls)).where(model_cls.id == row_id)
        ).first()
        if found is None:
            # A row an admin deleted answers 410 ``record_deleted``, as its ref does.
            deleted_type = record_type_for_model(model_cls)
            if deleted_type is not None:
                raise_if_deleted_id(session, record_type=deleted_type, record_id=row_id)
            # F7/F18: log the integer id server-side so operators can
            # still correlate 404s with traffic; do not echo it back
            # to the public caller. The stable ``handle_not_found``
            # code is shared with the ref branch so unknown-integer
            # and unknown-ref responses are indistinguishable above
            # the network-timing layer.
            logger.info(
                "path_handle_not_found kind=%s lookup=id row_id=%d",
                kind_label,
                row_id,
            )
            raise not_found(kind_label, code="handle_not_found")
        row_id = forward_merged(session, model_cls, row_id, into=found[1])
        _enforce_handle_gate(session, model_cls, row_id, kind_label, floor=floor)
        return row_id

    # kind == "ref"
    ref = parsed
    prefix = ref.split("_", 1)[0]
    if prefix != expected_prefix:
        raise handle_type_mismatch_error(
            kind_label, expected_prefix, prefix, noun="handle"
        )
    found = session.execute(
        select(*_id_and_marker(model_cls)).where(model_cls.public_ref == ref)
    ).first()
    row_id = found[0] if found is not None else None
    if row_id is None:
        # A ref an admin deleted answers 410 ``record_deleted`` rather than 404.
        raise_if_deleted(session, record_type=None, public_ref=ref)
        # The ref is public-by-design, so echoing it back is fine and
        # actually useful for client debugging.
        logger.info(
            "path_handle_not_found kind=%s lookup=ref ref=%s",
            kind_label,
            ref,
        )
        # ``row_id`` is deliberately not passed: the specific log line
        # above already carries more than the helper would, and the ref
        # is the half a 404 may echo.
        raise not_found(kind_label, ref=ref, code="handle_not_found")
    row_id = forward_merged(session, model_cls, row_id, into=found[1])
    _enforce_handle_gate(session, model_cls, row_id, kind_label, ref=ref, floor=floor)
    return row_id


def resolve_selection_handle(session: Session, model_cls: type, handle: str, *, kind_label: str) -> int:
    """Resolve a ref a SELECT request names (its target, scope or candidate population) to an integer id.

    A select chooses among records, so the approved record floor decides which records it can name, exactly as for a list
    (lists, searches and selects keep the floor; only a detail read follows the withheld set). Errors and the 404
    for a record below the floor are those of :func:`resolve_path_handle`.
    """
    return resolve_path_handle(session, model_cls, handle, kind_label=kind_label, floor=True)


# ---------------------------------------------------------------------------
# Query-filter ref resolution (empty result on missing)
# ---------------------------------------------------------------------------


def resolve_filter_ref(
    session: Session,
    model_cls: type,
    ref: str,
    *,
    kind_label: str,
) -> int | None:
    """Resolve a ``*_ref`` *filter* to an integer id, or ``None`` if absent.

    Used for ``*_ref`` query/body filter parameters where an unknown ref
    is a well-formed query with no matching data — the caller should
    convert the ``None`` result into an empty record set rather than 404.

    - Malformed or wrong-prefix ref: 422 (``invalid_handle`` /
      ``handle_type_mismatch``).
    - Unknown ref of the right prefix: returns ``None``.

    :returns: resolved integer id, or ``None`` if the ref does not exist.
    :raises ValueError: 422 for malformed or wrong-type refs.
    """
    if not is_ref_handle(ref):
        raise ValueError(
            f"invalid_handle: {ref!r} is not a <prefix>_<body> public ref"
        )
    expected_prefix = prefix_for(model_cls)
    prefix = ref.split("_", 1)[0]
    if prefix != expected_prefix:
        raise handle_type_mismatch_error(
            kind_label, expected_prefix, prefix, noun="ref"
        )
    found = session.execute(
        select(*_id_and_marker(model_cls)).where(model_cls.public_ref == ref)
    ).first()
    return forward_merged(session, model_cls, found[0], into=found[1]) if found is not None else None


# ---------------------------------------------------------------------------
# id + ref pair reconciliation
# ---------------------------------------------------------------------------


# Sentinel return when an explicit ref filter resolved to a non-existent row.
# Services should treat this as "match nothing" and short-circuit to an
# empty result set per the unknown-filter rule.
NO_MATCH: object = object()


def reconcile_id_ref(
    session: Session,
    model_cls: type,
    *,
    id_value: int | None,
    ref_value: str | None,
    kind_label: str,
    conflict_code: str,
    canonicalize: Callable[[int], int] | None = None,
) -> int | object | None:
    """Reconcile sibling ``*_id`` and ``*_ref`` filter inputs.

    ``canonicalize``, when given, maps each resolved id to the row it stands
    for before the two are compared and returned (a merged level of theory
    stands for the row it was merged into). Without it, behaviour is
    unchanged.

    Returns one of:

    - ``None`` if both inputs are ``None`` (filter not supplied).
    - The integer id if only ``id_value`` was supplied (no DB hit).
    - The integer id if only ``ref_value`` was supplied and resolved.
    - The integer id if both were supplied **and** they resolve to the
      same row.
    - ``NO_MATCH`` (the module-level sentinel) if only ``ref_value`` was
      supplied but no row exists for it. Services convert this to an
      empty result set.

    :raises ValueError: 422 if the ref is malformed / wrong-typed, or
        if the id and ref were both supplied but disagree
        (``conflict_code``).
    """
    if id_value is None and ref_value is None:
        return None
    if canonicalize is None and model_cls in MERGE_COLUMNS:
        def canonicalize(row_id: int) -> int:
            return forward_merged(session, model_cls, row_id)

    if canonicalize is not None and id_value is not None:
        id_value = canonicalize(int(id_value))
    if ref_value is None:
        return int(id_value)
    resolved = resolve_filter_ref(
        session, model_cls, ref_value, kind_label=kind_label
    )
    if canonicalize is not None and resolved is not None:
        resolved = canonicalize(resolved)
    if id_value is None:
        return resolved if resolved is not None else NO_MATCH
    # Both supplied — require consistency.
    if resolved is None:
        # The ref points at no row; that contradicts the supplied id by
        # definition, which is a 422 conflict (not silent empty results).
        raise ValueError(
            f"{conflict_code}: the supplied {kind_label}_id and "
            f"{kind_label}_ref={ref_value!r} do not refer to the same row "
            f"(the ref does not exist)"
        )
    if resolved != int(id_value):
        # The row id the ref resolves to is deliberately absent. Echoing
        # it made this endpoint an oracle for the whole ref-to-id
        # mapping: supply a public ref and any wrong id, and the 422 hands
        # back the real one. That mapping is exactly what
        # ``internal_ids`` exists to withhold, so the one place in the
        # read layer that gave it away was a 422 nobody thought of as a
        # disclosure. The caller supplied both inputs and is told which
        # two disagreed, which is all it needs to fix the request.
        raise ValueError(
            f"{conflict_code}: the supplied {kind_label}_id and "
            f"{kind_label}_ref={ref_value!r} resolve to different rows"
        )
    return resolved


# ---------------------------------------------------------------------------
# Per-resource convenience wrappers — used by routes/services.
# ---------------------------------------------------------------------------


def resolve_species_entry_handle(session: Session, handle: str) -> int:
    """Resolve a species-entry path handle (int or ``spe_...``) → row id."""
    return resolve_path_handle(
        session, SpeciesEntry, handle, kind_label="species_entry"
    )


def resolve_reaction_entry_handle(session: Session, handle: str) -> int:
    """Resolve a reaction-entry path handle (int or ``rxe_...``) → row id."""
    return resolve_path_handle(
        session, ReactionEntry, handle, kind_label="reaction_entry"
    )


def resolve_geometry_handle(session: Session, handle: str) -> int:
    """Resolve a geometry path handle (int or ``geom_...``) → row id."""
    return resolve_path_handle(
        session, Geometry, handle, kind_label="geometry"
    )


def resolve_calculation_handle(session: Session, handle: str) -> int:
    """Resolve a calculation path handle (int or ``calc_...``) → row id."""
    return resolve_path_handle(
        session, Calculation, handle, kind_label="calculation"
    )


def resolve_transition_state_handle(session: Session, handle: str) -> int:
    """Resolve a transition-state path handle (int or ``ts_...``) → row id."""
    return resolve_path_handle(
        session, TransitionState, handle, kind_label="transition_state"
    )


def resolve_transition_state_entry_handle(session: Session, handle: str) -> int:
    """Resolve a transition-state-entry path handle (int or ``tse_...``) → row id."""
    return resolve_path_handle(
        session,
        TransitionStateEntry,
        handle,
        kind_label="transition_state_entry",
    )


def resolve_conformer_group_handle(session: Session, handle: str) -> int:
    """Resolve a conformer-group path handle (int or ``cg_...``) → row id."""
    return resolve_path_handle(
        session, ConformerGroup, handle, kind_label="conformer_group"
    )


def resolve_conformer_observation_handle(session: Session, handle: str) -> int:
    """Resolve a conformer-observation path handle (int or ``co_...``) → row id."""
    return resolve_path_handle(
        session,
        ConformerObservation,
        handle,
        kind_label="conformer_observation",
    )


def resolve_statmech_handle(session: Session, handle: str) -> int:
    """Resolve a statmech path handle (int or ``sm_...``) → row id."""
    return resolve_path_handle(
        session, Statmech, handle, kind_label="statmech"
    )


def resolve_transport_handle(session: Session, handle: str) -> int:
    """Resolve a transport path handle (int or ``trn_...``) → row id."""
    return resolve_path_handle(
        session, Transport, handle, kind_label="transport"
    )


def resolve_network_handle(session: Session, handle: str) -> int:
    """Resolve a network path handle (int or ``net_...``) → row id."""
    return resolve_path_handle(session, Network, handle, kind_label="network")


def resolve_network_solve_handle(session: Session, handle: str) -> int:
    """Resolve a network-solve path handle (int or ``nsolve_...``) → row id."""
    return resolve_path_handle(
        session, NetworkSolve, handle, kind_label="network_solve"
    )


def resolve_network_kinetics_handle(session: Session, handle: str) -> int:
    """Resolve a network-kinetics path handle (int or ``nkin_...``) → row id."""
    return resolve_path_handle(
        session, NetworkKinetics, handle, kind_label="network_kinetics"
    )


def resolve_literature_handle(session: Session, handle: str) -> int:
    """Resolve a literature path handle (int or ``lit_...``) → row id."""
    return resolve_path_handle(
        session, Literature, handle, kind_label="literature"
    )


def resolve_frequency_scale_factor_handle(session: Session, handle: str) -> int:
    """Resolve a frequency-scale-factor path handle (int or ``fsf_...``) → row id."""
    return resolve_path_handle(
        session,
        FrequencyScaleFactor,
        handle,
        kind_label="frequency_scale_factor",
    )


def resolve_energy_correction_scheme_handle(
    session: Session, handle: str
) -> int:
    """Resolve an energy-correction-scheme path handle (int or ``ecs_...``) → row id."""
    return resolve_path_handle(
        session,
        EnergyCorrectionScheme,
        handle,
        kind_label="energy_correction_scheme",
    )


def resolve_composite_scheme_handle(session: Session, handle: str) -> int:
    """Resolve a composite-scheme path handle (int or ``csch_...``) → row id."""
    return resolve_path_handle(
        session,
        CompositeScheme,
        handle,
        kind_label="composite_scheme",
    )


def canonical_level_of_theory_id(session: Session, lot_id: int) -> int:
    """The level of theory a row stands for: itself, or the row it was merged into.

    ``merge_duplicate_levels_of_theory.py`` keeps a merged row, with
    its ``public_ref``, and records the kept row in ``level_of_theory_merge``.
    It never merges into a row that is itself merged, so one hop is enough.
    """
    merged_into = session.scalar(
        select(LevelOfTheoryMerge.into_lot_id).where(
            LevelOfTheoryMerge.merged_lot_id == lot_id
        )
    )
    return merged_into if merged_into is not None else lot_id


def level_of_theory_ref_clause(ref: str) -> ColumnElement[bool]:
    """``LevelOfTheory`` rows a ``lot_...`` filter ref names, merges followed."""
    named = aliased(LevelOfTheory)
    return LevelOfTheory.id.in_(
        select(func.coalesce(LevelOfTheoryMerge.into_lot_id, named.id))
        .select_from(named)
        .outerjoin(LevelOfTheoryMerge, LevelOfTheoryMerge.merged_lot_id == named.id)
        .where(named.public_ref == ref)
    )


def resolve_level_of_theory_handle(session: Session, handle: str) -> int:
    """Resolve a level-of-theory path handle (int or ``lot_...``) → row id.

    A merged row's handle resolves to the row it was merged into, so a
    citation frozen before the merge (a published release) still resolves.
    """
    row_id = resolve_path_handle(
        session,
        LevelOfTheory,
        handle,
        kind_label="level_of_theory",
    )
    return canonical_level_of_theory_id(session, row_id)


def reconcile_species_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``species_id`` + ``species_ref`` filter pair."""
    return reconcile_id_ref(
        session,
        Species,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="species",
        conflict_code="species_handle_conflict",
    )


def reconcile_species_entry_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``species_entry_id`` + ``species_entry_ref`` filter pair."""
    return reconcile_id_ref(
        session,
        SpeciesEntry,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="species_entry",
        conflict_code="species_entry_handle_conflict",
    )


def reconcile_reaction_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``reaction_id`` + ``reaction_ref`` filter pair."""
    return reconcile_id_ref(
        session,
        ChemReaction,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="reaction",
        conflict_code="reaction_handle_conflict",
    )


def reconcile_reaction_entry_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``reaction_entry_id`` + ``reaction_entry_ref`` filter pair."""
    return reconcile_id_ref(
        session,
        ReactionEntry,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="reaction_entry",
        conflict_code="reaction_entry_handle_conflict",
    )


def reconcile_level_of_theory_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``level_of_theory_id`` + ``level_of_theory_ref`` filter pair.

    Merged rows resolve to the row they were merged into
    (:func:`canonical_level_of_theory_id`).
    """
    return reconcile_id_ref(
        session,
        LevelOfTheory,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="level_of_theory",
        conflict_code="level_of_theory_handle_conflict",
        canonicalize=lambda row_id: canonical_level_of_theory_id(session, row_id),
    )


def reconcile_calculation_pair(
    session: Session, *, id_value: int | None, ref_value: str | None
) -> int | object | None:
    """Reconcile ``calculation_id`` + ``calculation_ref`` filter pair."""
    return reconcile_id_ref(
        session,
        Calculation,
        id_value=id_value,
        ref_value=ref_value,
        kind_label="calculation",
        conflict_code="calculation_handle_conflict",
    )


__all__ = [
    "NO_MATCH",
    "canonical_level_of_theory_id",
    "is_integer_handle",
    "is_ref_handle",
    "level_of_theory_ref_clause",
    "parse_handle",
    "prefix_for",
    "reconcile_calculation_pair",
    "reconcile_id_ref",
    "reconcile_level_of_theory_pair",
    "reconcile_reaction_entry_pair",
    "reconcile_reaction_pair",
    "reconcile_species_entry_pair",
    "reconcile_species_pair",
    "resolve_calculation_handle",
    "resolve_conformer_group_handle",
    "resolve_conformer_observation_handle",
    "resolve_energy_correction_scheme_handle",
    "resolve_filter_ref",
    "resolve_frequency_scale_factor_handle",
    "resolve_geometry_handle",
    "resolve_level_of_theory_handle",
    "resolve_literature_handle",
    "resolve_network_handle",
    "resolve_network_kinetics_handle",
    "resolve_network_solve_handle",
    "resolve_path_handle",
    "resolve_reaction_entry_handle",
    "resolve_selection_handle",
    "resolve_species_entry_handle",
    "resolve_statmech_handle",
    "resolve_transition_state_entry_handle",
    "resolve_transition_state_handle",
    "resolve_transport_handle",
    "status_hidden_under_profile",
]
