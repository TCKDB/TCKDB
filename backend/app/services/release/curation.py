"""Write paths for curated selections and dataset releases.

Every function here is either an insert or a status transition on the release
row. Nothing in this module writes to a scientific table, and that is enforced
by a test, not just by discipline: a curated selection must never change the
number it selects, or the selection stops being an opinion about the data and
becomes part of it.

``release_selection`` is append-only at three levels — no UPDATE/DELETE in this
module, a database trigger that rejects both, and a UNIQUE constraint on
``supersedes_selection_id`` that keeps supersession chains linear. Superseding
therefore *appends*, and the earlier curator's reasoning stays readable
forever.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, literal_column, or_, select, union_all
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models.common import (
    DatasetReleaseStatus,
    RecordReviewStatus,
    ReleaseSelectionAction,
    SubmissionRecordType,
)
from app.db.models.dataset_release import (
    SELECTABLE_RECORD_TYPES,
    CurationPolicy,
    DatasetRelease,
    ReleaseSelection,
)
from app.db.models.record_review import RecordReview
from app.db.models.species import SpeciesEntry
from app.schemas.reads.scientific_common import REVIEW_FLOOR_ORDER
from app.services import review_sources
from app.services.data_license import DEFAULT_DATA_LICENSE, record_licenses
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, derive_evidence
from app.services.record_refs import resolve_record_public_refs
from app.services.release.artifacts import release_record_universe
from app.services.release.record_rights import linked_rights
from app.services.release.records import (
    CANDIDATE_SOURCES,
    RECORD_TABLES,
    CandidateOwner,
    public_refs_for,
    stored_bases,
)
from app.services.rights import license_permits
from app.services.scientific_read.profile import CURATED_REVIEW_FLOOR
from app.services.scientific_read.reference_tier import is_reference_tier
from app.services.species_merge import canonical_id


class ReleaseCurationError(ValueError):
    """Raised when a curation request is not coherent.

    The base carries the *malformed request* meaning and reaches a client as
    422: the body said something the curator can correct and resend. The two
    subclasses below exist because that is not true of every refusal on this
    router, and answering 422 for a condition no corrected body repairs
    invites a client to resend the same request forever.
    """


class ReleaseStateConflict(ReleaseCurationError):
    """The request is coherent; the release is not in the state it assumes.

    409, and the status is a property of *this class* rather than of the
    route that catches it. That distinction is not cosmetic: it is exactly
    the confusion :mod:`app.api.code_catalogue` recorded against
    ``curation_policy_version_conflict``, whose entry had to explain that
    reading the raise site said 422 while the one route that could reach it
    wrapped it in 409. Both of those codes now raise this class, so the raise
    site and the wire agree.

    Membership test: *no corrected body makes this request succeed.* A
    curator must publish the release, cut a new one, supersede a different
    row, or accept the DOI already cited. Nothing they can retype helps,
    which is what separates a conflict from a malformed payload.
    """


class ReleaseRecordNotFound(ReleaseCurationError):
    """A public ref the request named resolves to no row -- 404.

    This router already answers 404 for an unknown release, an unknown
    selection and an unknown curation policy. A candidate record was the
    fourth ``unknown_*`` on the same router and the only one answering 422,
    which is an inconsistency inside a single file rather than between two.
    """


def _naive_utcnow() -> datetime:
    """Timezone-naive UTC, matching the ``DateTime(timezone=False)`` columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


#: House default for the **code** license: MIT, matching ``LICENSE``. Kept
#: beside the data default because the pair is the point — the program and the
#: corpus are separate works, reused by different people for different reasons,
#: and conflating them is how attribution gets lost.
DEFAULT_CODE_LICENSE = "MIT"


# ---------------------------------------------------------------------------
# Curation policy
# ---------------------------------------------------------------------------


def resolve_curation_policy(
    session: Session,
    *,
    name: str,
    version: str,
    description: str,
    criteria: dict | None = None,
    created_by: int | None = None,
) -> CurationPolicy:
    """Look up or create the ``(name, version)`` policy row.

    Identity semantics: the same policy version resolves to the same row for
    every release that cites it. Re-registering an existing ``(name, version)``
    with a *different* body is rejected rather than silently updated — a
    published release states which policy version governed it, and quietly
    rewriting that policy would retroactively change what the release claims.

    :raises ReleaseCurationError: the policy version already exists with a
        different description or criteria.
    """
    existing = session.scalars(
        select(CurationPolicy).where(
            CurationPolicy.name == name, CurationPolicy.version == version
        )
    ).first()
    payload = dict(criteria or {})
    if existing is not None:
        if existing.description != description or existing.criteria_json != payload:
            raise ReleaseStateConflict(
                "curation_policy_version_conflict: policy "
                f"{name!r} version {version!r} already exists with different "
                "content. Publish a new version instead of editing a version "
                "that released datasets already cite."
            )
        return existing

    policy = CurationPolicy(
        name=name,
        version=version,
        description=description,
        criteria_json=payload,
        created_by=created_by,
    )
    session.add(policy)
    session.flush()
    return policy


# ---------------------------------------------------------------------------
# Dataset release
# ---------------------------------------------------------------------------


def create_release(
    session: Session,
    *,
    tag: str,
    title: str,
    curation_policy: CurationPolicy,
    data_license: str = DEFAULT_DATA_LICENSE,
    code_license: str = DEFAULT_CODE_LICENSE,
    citation_text: str,
    contact: str,
    description: str | None = None,
    changelog_entry: str | None = None,
    created_by: int | None = None,
) -> DatasetRelease:
    """Open a new draft release.

    ``data_license`` and ``code_license`` default to the house pair
    (:data:`DEFAULT_DATA_LICENSE`, :data:`DEFAULT_CODE_LICENSE`) so that a
    caller who does not think about licensing still cuts a release the
    community may legally reuse and is obliged to cite. An explicit value
    always wins: an operator publishing under different terms passes them and
    they are stored verbatim.

    Deliberately has no ``doi`` parameter. A DOI is minted by depositing the
    published artifacts somewhere durable, is not retractable, and therefore
    must not be assertable at draft time; see :func:`record_doi` and
    ``backend/docs/deployment/cutting_a_dataset_release.md``.

    A blank license is still refused, and deliberately not by this function:
    the route's request model rejects an empty string, and the column's
    ``data_license_nonblank`` / ``code_license_nonblank`` check constraints
    reject a space-only one (only spaces — PostgreSQL's one-argument
    ``btrim`` does not strip tabs or newlines; see
    ``tests/services/release/test_release_licensing.py`` for that measured
    boundary). The default answers "the caller said nothing"; it must never
    paper over "the caller said *no license*", which is a different and much
    louder claim.

    :raises ReleaseCurationError: ``tag`` is already taken.
    """
    if session.scalars(
        select(DatasetRelease).where(DatasetRelease.tag == tag)
    ).first() is not None:
        raise ReleaseStateConflict(f"release_tag_taken: {tag!r} already exists.")

    release = DatasetRelease(
        tag=tag,
        title=title,
        description=description,
        status=DatasetReleaseStatus.draft,
        curation_policy_id=curation_policy.id,
        data_license=data_license,
        code_license=code_license,
        citation_text=citation_text,
        contact=contact,
        changelog_entry=changelog_entry,
        created_by=created_by,
    )
    session.add(release)
    session.flush()
    return release


def publish_release(session: Session, release: DatasetRelease) -> DatasetRelease:
    """Move a draft release to ``published`` and stamp ``published_at``.

    Re-checks every standing selection against the approval floor. Selections
    are validated when appended, but review is a moving target: a record can be
    deprecated or rejected between being selected and the release going out,
    and publishing it then would put an unapproved value under a citable
    recommendation.

    A standing selection whose record has become reference tier since it was
    pinned is refused first, under its own code.

    Re-checks the rights basis too, and over a *wider* set than the
    selections: everything the release will ship. ``candidate_records.ndjson``
    carries every scientific candidate for every covered subject, selected or
    not, so a gate on selections alone would still publish unlicensed bytes --
    an ordinary upload for a released species between selection and
    publication is enough. See :func:`_assert_standing_selections_still_releasable`.

    A standing selection whose record now has a rejected or deprecated required
    source is refused as ``selection_source_withdrawn``, for the whole selection in one statement.

    :raises ReleaseCurationError: the release is not a draft, a standing
        selection now names a reference-tier record, one below the approval
        floor or one with a withdrawn required source, or a record the release
        would ship has no compatible rights basis.
    """
    if release.status is not DatasetReleaseStatus.draft:
        raise ReleaseStateConflict(
            f"release_not_draft: cannot publish a release in status "
            f"{release.status.value!r}."
        )
    _assert_standing_selections_not_reference_tier(session, release)
    _assert_standing_selections_still_approved(session, release)
    _assert_standing_selections_source_free(session, release)
    _assert_standing_selections_still_releasable(session, release)
    release.status = DatasetReleaseStatus.published
    release.published_at = _naive_utcnow()
    session.flush()
    return release


def _standing_selections(session: Session, release: DatasetRelease) -> list[ReleaseSelection]:
    """The selections that will ship: not superseded, not a withdrawal."""
    rows = list(
        session.scalars(
            select(ReleaseSelection)
            .where(ReleaseSelection.dataset_release_id == release.id)
            .order_by(ReleaseSelection.id)
        )
    )
    superseded_ids = {
        row.supersedes_selection_id for row in rows if row.supersedes_selection_id
    }
    return [
        row
        for row in rows
        if row.id not in superseded_ids
        and row.action is not ReleaseSelectionAction.withdraw
    ]


def _assert_standing_selections_not_reference_tier(
    session: Session, release: DatasetRelease
) -> None:
    """No selection that will ship may name a record whose stored basis is now reference tier."""
    standing = _standing_selections(session, release)
    reasons = _reference_tier_reasons(
        session, {(row.record_type, row.record_id) for row in standing}
    )
    for row in standing:
        reason = reasons.get((row.record_type, row.record_id))
        if reason is not None:
            raise ReleaseCurationError(
                f"release_selection_reference_tier: selection {row.public_ref} cannot "
                f"be published -- {reason}"
            )


def _assert_standing_selections_still_approved(
    session: Session, release: DatasetRelease
) -> None:
    """Every selection that will ship must still be approved at publish time.

    One review statement for the whole selection and one evidence read per product type present.
    """
    standing = _standing_selections(session, release)
    refusals = _approval_refusals(session, {(row.record_type, row.record_id) for row in standing})
    for row in standing:
        reason = refusals.get((row.record_type, row.record_id))
        if reason is not None:
            try:
                raise ReleaseCurationError(reason)
            except ReleaseCurationError as exc:
                raise ReleaseCurationError(
                    f"selection_no_longer_approved: selection {row.public_ref} cannot "
                    f"be published -- {exc}"
                ) from exc


_Key = tuple[SubmissionRecordType, int]

_WITHDRAWN_SQL_MARKER = "/* withdrawn_source */"


def _withdrawn_selected(session: Session, pairs: set[_Key]) -> set[_Key]:
    """The ``(record type, id)`` of ``pairs`` with a rejected or deprecated required source, in one statement.

    A union over the product types present of :func:`review_sources.withdrawn_predicate`, so the cost does not
    grow with the number of records. A type that rests on nothing runs no statement.
    """
    ids_by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for record_type, record_id in pairs:
        ids_by_type[record_type].append(record_id)
    branches = []
    for record_type, ids in sorted(ids_by_type.items(), key=lambda item: item[0].value):
        if record_type not in RECORD_TABLES:
            continue
        table = Base.metadata.tables[RECORD_TABLES[record_type]]
        withdrawn = review_sources.withdrawn_predicate(table.c.id, record_type)
        if withdrawn is None:
            continue
        branches.append(
            select(literal_column(f"'{record_type.value}'").label("record_type"), table.c.id.label("record_id"))
            .where(table.c.id.in_(sorted(ids)), withdrawn)
        )
    if not branches:
        return set()
    session.flush()
    # The marker names the statement for the cost tests.
    statement = union_all(branches[0].prefix_with(_WITHDRAWN_SQL_MARKER), *branches[1:])
    return {(SubmissionRecordType(record_type), record_id) for record_type, record_id in session.execute(statement)}


def _withdrawn_roots_named(session: Session, pairs: set[_Key]) -> dict[_Key, list[str]]:
    """Per record of ``pairs``, the rejected or deprecated records that withdraw it as ``<type> <ref> (<status>)``.

    The roots :func:`review_sources.withdrawn_roots` reports, so a record resting on one through a chain names it.
    Public refs only. Read on the refusal path, so a refusal costs a few statements of its own.
    """
    ids_by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for record_type, record_id in pairs:
        ids_by_type[record_type].append(record_id)
    found: dict[_Key, list[review_sources.Root]] = {}
    for record_type, ids in sorted(ids_by_type.items(), key=lambda item: item[0].value):
        for record_id, roots in review_sources.withdrawn_roots(session, record_type, ids).items():
            found[(record_type, record_id)] = roots
    root_keys = {(kind, root_id) for roots in found.values() for kind, root_id, _, _ in roots}
    refs = resolve_record_public_refs(session, sorted(root_keys, key=lambda k: (k[0].value, k[1])))
    return {
        key: sorted(
            {
                f"{kind.value} {refs[(kind, root_id)]} ({status.value})"
                if (kind, root_id) in refs
                else f"{kind.value} ({status.value})"
                for kind, root_id, status, _ in roots
            }
        )
        for key, roots in found.items()
    }


def _withdrawn_refusal(session: Session, pairs: set[_Key]) -> dict[_Key, str]:
    """For each record of ``pairs``, ``<record ref> rests on <sources>``, naming only public refs."""
    roots = _withdrawn_roots_named(session, pairs)
    refs: dict[_Key, str | None] = {}
    for record_type in {record_type for record_type, _ in pairs}:
        by_id = public_refs_for(session, record_type=record_type, record_ids=[i for t, i in pairs if t is record_type])
        refs.update({(record_type, record_id): ref for record_id, ref in by_id.items()})
    return {
        key: f"{refs.get(key) or key[0].value} rests on "
        + (", ".join(roots[key]) if roots.get(key) else "a withdrawn source")
        for key in pairs
    }


def _assert_record_sources_not_withdrawn(
    session: Session, *, record_type: SubmissionRecordType, record_id: int
) -> None:
    """A release may not recommend a record resting on a rejected or deprecated source.

    :raises ReleaseCurationError: ``selection_source_withdrawn``, naming the record and each source by public ref.
    """
    key = (record_type, record_id)
    if key not in _withdrawn_selected(session, {key}):
        return
    raise ReleaseCurationError(
        f"selection_source_withdrawn: {_withdrawn_refusal(session, {key})[key]}. A release may not recommend a "
        "record resting on a rejected or deprecated source; select a different candidate."
    )


def _assert_standing_selections_source_free(session: Session, release: DatasetRelease) -> None:
    """No selection that will ship may rest on a rejected or deprecated source: one statement for the lot."""
    standing = _standing_selections(session, release)
    withdrawn = _withdrawn_selected(session, {(row.record_type, row.record_id) for row in standing})
    if not withdrawn:
        return
    first = next(row for row in standing if (row.record_type, row.record_id) in withdrawn)
    key = (first.record_type, first.record_id)
    raise ReleaseCurationError(
        f"selection_source_withdrawn: selection {first.public_ref} cannot be published -- "
        f"{_withdrawn_refusal(session, {key})[key]}."
    )


def _assert_standing_selections_still_releasable(
    session: Session, release: DatasetRelease
) -> None:
    """Everything the release will ship must have a compatible rights basis.

    Two sets, two code families, one reader:

    * the **standing selections** -- refused as ``rights_basis_missing`` /
      ``rights_basis_incompatible``, the same codes the selection was checked
      against when appended (an attestation can be superseded to a different
      license in between);
    * the **rest of the candidate set** -- every other scientific record that
      ``candidate_records.ndjson`` would carry, refused as
      ``candidate_rights_basis_missing`` / ``candidate_rights_basis_incompatible``
      so a curator can tell "the record you chose" from "a record you did not
      choose but the release ships anyway".

    The set is taken from :func:`release_record_universe`, the same function
    the renderer uses, so the gate covers exactly what the file contains.
    **Refuse, never filter**, among scientific candidates: dropping an unattested one from the file would
    falsify the release's claim that every scientific candidate is retrievable. A reference-tier record is not a
    candidate; the file leaves it out and the manifest counts it under ``reference_tier``.
    """
    universe = release_record_universe(session, release)
    standing = {(row.record_type, row.record_id) for row in universe.state.active}
    _assert_records_have_rights_basis(
        session, pairs=standing, data_license=release.data_license, candidate=False
    )
    _assert_records_have_rights_basis(
        session,
        pairs=universe.candidate_pairs - standing,
        data_license=release.data_license,
        candidate=True,
    )


def withdraw_release(
    session: Session, release: DatasetRelease, *, reason: str
) -> DatasetRelease:
    """Retract a published release, keeping the row and its manifest.

    A withdrawn release is *not* deleted: a citation must never dangle. The
    status is what tells a reader not to rely on it.

    :raises ReleaseCurationError: the release is not published, or no reason
        was given.
    """
    if release.status is not DatasetReleaseStatus.published:
        raise ReleaseStateConflict(
            f"release_not_published: cannot withdraw a release in status "
            f"{release.status.value!r}."
        )
    if not reason.strip():
        raise ReleaseCurationError("withdraw_reason_required: a reason is required.")
    release.status = DatasetReleaseStatus.withdrawn
    release.withdrawn_at = _naive_utcnow()
    release.withdrawn_reason = reason
    session.flush()
    return release


def record_doi(session: Session, release: DatasetRelease, *, doi: str) -> DatasetRelease:
    """Attach a DOI minted out-of-band for an already-published release.

    Kept separate from :func:`create_release` and :func:`publish_release` on
    purpose: TCKDB does not mint DOIs, it records one after a deposit has
    actually been made. Overwriting an existing DOI is refused — that would
    silently repoint a citation.

    :raises ReleaseCurationError: the release is not published, or already has
        a different DOI.
    """
    if release.status is not DatasetReleaseStatus.published:
        raise ReleaseStateConflict(
            "release_not_published: only a published release can carry a DOI."
        )
    if release.doi is not None and release.doi != doi:
        raise ReleaseStateConflict(
            "doi_already_recorded: this release already cites a different DOI."
        )
    release.doi = doi
    session.flush()
    return release


# ---------------------------------------------------------------------------
# Selections
# ---------------------------------------------------------------------------


def canonical_subject_id(
    session: Session, subject_type: SubmissionRecordType, subject_id: int
) -> int:
    """The subject a selection about ``subject_id`` is a selection for.

    A species entry merged into another is kept (its selections are append-only history and stay as written), and
    everything it held, results included, moved to the survivor. A selection whose subject merged into S therefore
    counts as a selection for S; the rows themselves are never rewritten.
    """
    if subject_type is not SubmissionRecordType.species_entry:
        return subject_id
    return canonical_id(session, SpeciesEntry, subject_id)


def subject_ids_standing_for(
    session: Session, subject_type: SubmissionRecordType, subject_id: int
) -> list[int]:
    """The subject and every merged-away row that forwards to it, whose selections all count for the subject."""
    canonical = canonical_subject_id(session, subject_type, subject_id)
    ids = [canonical]
    if subject_type is SubmissionRecordType.species_entry:
        ids.extend(
            session.scalars(
                select(SpeciesEntry.id).where(SpeciesEntry.merged_into_species_entry_id == canonical)
            )
        )
    return ids


def lock_record_for_selection(
    session: Session, *, record_type: SubmissionRecordType, record_id: int
) -> None:
    """Lock the selected record's row, refusing a record that is not there.

    An admin deletion locks the same row before checking that no selection names the record, so a selection appended
    here either sees the record gone or makes the deletion refuse; it cannot land in between.
    """
    table = Base.metadata.tables[RECORD_TABLES[record_type]]
    found = session.execute(
        select(table.c.id).where(table.c.id == record_id).with_for_update()
    ).first()
    if found is None:
        raise ReleaseRecordNotFound(
            f"unknown_record: no {record_type.value} record matches the request."
        )


def _assert_subject_matches(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    subject_type: SubmissionRecordType,
    subject_id: int,
) -> None:
    """The selected candidate must actually belong to the stated subject.

    Without this a release could claim "the TCKDB thermo for ethanol" while
    pointing at a record attached to something else entirely — a mistake no
    downstream consumer could detect.
    """
    owners = CANDIDATE_SOURCES[record_type]
    owner = next((o for o in owners if o.subject_type is subject_type), None)
    if owner is None:
        allowed = " or ".join(o.subject_type.value for o in owners)
        raise ReleaseCurationError(
            f"subject_type_mismatch: a {record_type.value} selection is about a "
            f"{allowed}, not a {subject_type.value}."
        )
    actual = session.scalars(
        select(getattr(owner.model, owner.fk_attr)).where(owner.model.id == record_id)
    ).first()
    if actual != canonical_subject_id(session, subject_type, subject_id):
        raise ReleaseCurationError(
            "record_subject_mismatch: the selected record does not belong to "
            "the stated subject."
        )


#: Public-ref prefix → selectable record type. Mirrors
#: ``app.services.public_refs.PREFIXES``; a drift-guard test keeps them in step.
SELECTABLE_REF_PREFIXES: dict[str, SubmissionRecordType] = {
    "thm": SubmissionRecordType.thermo,
    "sm": SubmissionRecordType.statmech,
    "trn": SubmissionRecordType.transport,
    "kin": SubmissionRecordType.kinetics,
    "nsolve": SubmissionRecordType.network_solve,
    "tse": SubmissionRecordType.transition_state_entry,
}


@dataclass(frozen=True)
class ResolvedCandidate:
    """A candidate record addressed by public ref, with its subject derived."""

    record_type: SubmissionRecordType
    record_id: int
    subject_type: SubmissionRecordType
    subject_id: int


def owner_of(record: object, owners: tuple[CandidateOwner, ...]) -> tuple[CandidateOwner, int] | None:
    """The owner whose foreign key is set on ``record``, with the subject id.

    For a type with two owners the database guarantees exactly one is set
    (statmech's ``statmech_exactly_one_subject``); ``None`` means none is, which
    the database makes unreachable and which the caller refuses as
    ``record_has_no_subject``.
    """
    for owner in owners:
        owner_id = getattr(record, owner.fk_attr)
        if owner_id is not None:
            return owner, owner_id
    return None


def resolve_selectable_record(session: Session, record_ref: str) -> ResolvedCandidate:
    """Resolve a candidate's public ref and derive the subject it belongs to.

    Curators address candidates by public ref, never by database id — the same
    rule the rest of the API follows. The *subject* is derived from the record
    rather than supplied, so "the TCKDB thermo for ethanol" cannot be recorded
    against a record that belongs to something else.

    :raises ReleaseCurationError: the prefix is not a selectable record type,
        or no record matches the ref.
    """
    prefix = record_ref.split("_", 1)[0] if "_" in record_ref else ""
    record_type = SELECTABLE_REF_PREFIXES.get(prefix)
    if record_type is None:
        raise ReleaseCurationError(
            f"record_ref_not_selectable: {record_ref!r} does not name a "
            "selectable record. Selectable prefixes: "
            + ", ".join(sorted(SELECTABLE_REF_PREFIXES))
            + "."
        )

    table = Base.metadata.tables[RECORD_TABLES[record_type]]
    row = session.execute(
        select(table.c.id).where(table.c.public_ref == record_ref)
    ).first()
    if row is None:
        raise ReleaseRecordNotFound(f"unknown_record: no record matches {record_ref!r}.")
    record_id = row[0]

    owners = CANDIDATE_SOURCES[record_type]
    record = session.get(owners[0].model, record_id)
    found = owner_of(record, owners) if record is not None else None
    if found is None:
        allowed = " or ".join(o.subject_type.value for o in owners)
        raise ReleaseCurationError(
            f"record_has_no_subject: {record_ref!r} is not attached to a "
            f"{allowed}, so a release cannot recommend it *for* anything."
        )
    subject_type, subject_id = found[0].subject_type, found[1]
    return ResolvedCandidate(
        record_type=record_type,
        record_id=record_id,
        subject_type=subject_type,
        subject_id=subject_id,
    )


def _reference_tier_reasons(
    session: Session, pairs: set[tuple[SubmissionRecordType, int]]
) -> dict[tuple[SubmissionRecordType, int], str]:
    """Why each reference-tier record among ``pairs`` cannot be pinned; a record that is not reference tier is absent.

    The tier is the record's *stored* evidence basis, the one every read applies. A record with no review row has no
    basis and is reference tier. A type that carries no basis (a transition state entry) is never reference tier.
    """
    reasons: dict[tuple[SubmissionRecordType, int], str] = {}
    by_type: dict[SubmissionRecordType, list[int]] = {}
    for record_type, record_id in pairs:
        by_type.setdefault(record_type, []).append(record_id)
    for record_type, ids in by_type.items():
        bases = stored_bases(session, record_type=record_type, record_ids=ids)
        refs = public_refs_for(session, record_type=record_type, record_ids=sorted(bases))
        for record_id, basis in bases.items():
            if not is_reference_tier(basis):
                continue
            stated = basis.value if basis is not None else "none stored"
            reasons[(record_type, record_id)] = (
                f"{refs.get(record_id) or f'a {record_type.value} record'} is a reference-tier record "
                f"(evidence basis: {stated}), and a release holds only scientific records. "
                "Select a scientific candidate."
            )
    return reasons


def _assert_record_is_not_reference_tier(
    session: Session, *, record_type: SubmissionRecordType, record_id: int
) -> None:
    """A release may only recommend a scientific record, never a reference-tier one.

    An approved record is never reference tier, so this refuses only a record the approval check would also refuse.
    It runs first so that the reason stated is the tier, not the missing approval.

    :raises ReleaseCurationError: ``release_selection_reference_tier``.
    """
    reason = _reference_tier_reasons(session, {(record_type, record_id)}).get((record_type, record_id))
    if reason is not None:
        raise ReleaseCurationError(f"release_selection_reference_tier: {reason}")


def _assert_record_is_approved(
    session: Session, *, record_type: SubmissionRecordType, record_id: int
) -> None:
    """A release may only recommend a record a human reviewer has approved.

    Two independent reasons, either of which is sufficient:

    1. **Integrity.** The accepted-science trigger freezes a product row only
       once it has been approved. An unapproved record can still be edited in
       place, so a release that selects one can have the value under its own
       recommendation changed after publication — silently, and after the
       manifest was checksummed. Restricting selections to approved records is
       what makes "a released value cannot drift by edit" actually true rather
       than accidentally true.
    2. **Coherence.** ``profile=curated`` refuses to *show* a record below the
       approval floor. A published release recommending one would have the API
       simultaneously hiding a record and endorsing it.

    A product record that leaves a field unstated that approval needs is refused too, whatever its status: a
    release recommends only a record that states what a citation of it relies on. The gaps are derived from the
    record's stored columns here, not read from the review row.

    :raises ReleaseCurationError: no review row exists, its status is below
        :data:`app.services.scientific_read.profile.CURATED_REVIEW_FLOOR`, or it has a named evidence gap.
    """
    reason = _approval_refusals(session, {(record_type, record_id)}).get((record_type, record_id))
    if reason is not None:
        raise ReleaseCurationError(reason)


def _approval_refusals(session: Session, pairs: set[_Key]) -> dict[_Key, str]:
    """Why each record of ``pairs`` is not approved enough to select; a record that is approved and complete is absent.

    One statement reads the review rows of the whole set, and one :func:`derive_evidence` call per product type present
    reads the gaps of the records at or above the floor, so the cost follows the number of types and not of records.
    """
    if not pairs:
        return {}
    ordered = sorted(pairs, key=lambda key: (key[0].value, key[1]))
    ids_by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for record_type, record_id in ordered:
        ids_by_type[record_type].append(record_id)
    rows = session.execute(
        select(RecordReview.record_type, RecordReview.record_id, RecordReview.status).where(
            or_(
                *(
                    and_(RecordReview.record_type == record_type, RecordReview.record_id.in_(ids))
                    for record_type, ids in ids_by_type.items()
                )
            )
        )
    )
    statuses = {(record_type, record_id): status for record_type, record_id, status in rows}
    refusals: dict[_Key, str] = {}
    approved: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for key in ordered:
        status = statuses.get(key, RecordReviewStatus.not_reviewed)
        if REVIEW_FLOOR_ORDER[status] > REVIEW_FLOOR_ORDER[CURATED_REVIEW_FLOOR]:
            refusals[key] = (
                "record_not_approved: a release may only select a record at or "
                f"above {CURATED_REVIEW_FLOOR.value!r} review status; this one is "
                f"{status.value!r}. Review the record first, or select a different "
                "candidate."
            )
        elif key[0] in PRODUCT_RECORD_TYPES:
            approved[key[0]].append(key[1])
    for record_type, ids in approved.items():
        for record_id, evidence in derive_evidence(session, record_type, ids).items():
            if evidence.gaps:
                refusals[(record_type, record_id)] = (
                    "record_has_evidence_gaps: a release may only select a record that states what approval needs; "
                    f"this one leaves {', '.join(gap.value for gap in evidence.gaps)} unstated. State the field on "
                    "the record, or select a different candidate."
                )
    return refusals


def _assert_record_has_rights_basis(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    data_license: str,
) -> None:
    """A release may only ship a record somebody agreed to license under its terms.

    The record is followed to every submission that links it, and each of
    those must carry a *standing* rights attestation (latest, not superseded)
    whose ``license_id`` matches ``data_license`` exactly, case-insensitively.
    Every linked submission must pass -- a record that arrived twice, once
    with agreement and once without, is refused, because the release cannot
    say which deposit it is republishing.

    A record with no submission link at all is refused as missing. There is
    nothing to attest against: the historical path is a curator creating a
    ``migration`` submission, linking the record, and attesting that.

    :raises ReleaseCurationError: ``rights_basis_missing`` or
        ``rights_basis_incompatible``.
    """
    _assert_records_have_rights_basis(
        session,
        pairs={(record_type, record_id)},
        data_license=data_license,
        candidate=False,
    )


def _assert_records_have_rights_basis(
    session: Session,
    *,
    pairs: set[tuple[SubmissionRecordType, int]],
    data_license: str,
    candidate: bool,
) -> None:
    """Batch form of :func:`_assert_record_has_rights_basis`.

    ``candidate=True`` reports under the ``candidate_*`` codes -- same test,
    different question: not "may the record you chose ship?" but "may the
    record you did *not* choose, which ships beside it, ship?".
    """
    if not pairs:
        return
    rights = linked_rights(session, pairs=pairs)
    effective = record_licenses(
        session, {(record_type.value, record_id) for record_type, record_id in pairs}, default=data_license
    )
    refs: dict[tuple[SubmissionRecordType, int], str | None] = {}
    by_type: dict[SubmissionRecordType, list[int]] = {}
    for record_type, record_id in pairs:
        by_type.setdefault(record_type, []).append(record_id)
    for record_type, ids in by_type.items():
        found = public_refs_for(session, record_type=record_type, record_ids=sorted(ids))
        for record_id in ids:
            refs[(record_type, record_id)] = found.get(record_id)

    for pair in sorted(pairs, key=lambda p: (p[0].value, refs.get(p) or "", p[1])):
        record_type, record_id = pair
        record = refs.get(pair) or f"a {record_type.value} record"
        links = rights.get(pair, [])
        if not links:
            if candidate:
                raise ReleaseCurationError(
                    f"candidate_rights_basis_missing: {record} would ship as a "
                    "candidate but is linked to no submission, so nobody has "
                    "agreed to license it. Attach it to a submission and record "
                    "a rights attestation before publishing."
                )
            raise ReleaseCurationError(
                f"rights_basis_missing: {record} is linked to no submission, so "
                "nobody has agreed to license it. A release may only ship a "
                "record whose deposit carries a rights attestation."
            )
        for link in links:
            if link.attestation is None:
                if candidate:
                    raise ReleaseCurationError(
                        f"candidate_rights_basis_missing: {record} would ship as "
                        f"a candidate but its deposit {link.submission_ref} has no "
                        "rights attestation. Record one before publishing."
                    )
                raise ReleaseCurationError(
                    f"rights_basis_missing: deposit {link.submission_ref} of "
                    f"{record} carries no rights attestation, so nobody has "
                    "agreed to license it. Record one -- the depositor's "
                    "agreement, or a curator's basis -- before selecting it."
                )
            licence = effective[pair[0].value, pair[1]]
            if not license_permits(link.attestation.license_id, licence.identifier):
                attested = link.attestation.license_id
                ships_under = licence.identifier
                derived = (
                    f", because it is derived from {' and '.join(licence.derived_from_programs)} output"
                    if licence.derived_from_programs
                    else ", the release license"
                )
                if candidate:
                    raise ReleaseCurationError(
                        f"candidate_rights_basis_incompatible: {record} would ship "
                        f"as a candidate but its deposit {link.submission_ref} is "
                        f"attested under {attested!r}, and it would ship under "
                        f"{ships_under!r}{derived}."
                    )
                raise ReleaseCurationError(
                    f"rights_basis_incompatible: deposit {link.submission_ref} of "
                    f"{record} is attested under {attested!r}, and this record "
                    f"ships under {ships_under!r}{derived}. Compatibility is an "
                    "exact match of license identifiers, except that a "
                    "CC-BY-4.0 attestation also covers CC-BY-NC-4.0; record a new "
                    "attestation naming that license, or cut the release under "
                    "the attested one."
                )


def add_selection(
    session: Session,
    *,
    release: DatasetRelease,
    record_type: SubmissionRecordType,
    record_id: int,
    subject_type: SubmissionRecordType,
    subject_id: int,
    rationale: str,
    selected_by: int,
    curation_policy: CurationPolicy | None = None,
) -> ReleaseSelection:
    """Append a first selection of ``record_id`` for ``subject_id``.

    :raises ReleaseCurationError: the release is not a draft, the record type
        is not selectable, the record is reference tier, the record is below
        the approval floor, a required source of the record is rejected or
        deprecated (``selection_source_withdrawn``), no
        compatible rights basis stands for its deposit, the record or subject
        does not exist or does not match, or the subject already has a
        standing selection in this release (use :func:`supersede_selection` —
        changing a decision appends).
    """
    _assert_draft(release)
    if record_type not in SELECTABLE_RECORD_TYPES:
        raise ReleaseCurationError(
            f"record_type_not_selectable: {record_type.value} cannot be named by "
            "a release selection."
        )
    if not rationale.strip():
        raise ReleaseCurationError("rationale_required: a selection needs a reason.")

    lock_record_for_selection(session, record_type=record_type, record_id=record_id)
    _assert_record_is_not_reference_tier(session, record_type=record_type, record_id=record_id)
    _assert_record_is_approved(
        session, record_type=record_type, record_id=record_id
    )
    _assert_record_sources_not_withdrawn(session, record_type=record_type, record_id=record_id)
    _assert_record_has_rights_basis(
        session,
        record_type=record_type,
        record_id=record_id,
        data_license=release.data_license,
    )
    _assert_subject_matches(
        session,
        record_type=record_type,
        record_id=record_id,
        subject_type=subject_type,
        subject_id=subject_id,
    )
    # A new decision is about the row that holds the results.
    subject_id = canonical_subject_id(session, subject_type, subject_id)

    standing = current_selection(
        session,
        release=release,
        subject_type=subject_type,
        subject_id=subject_id,
        record_type=record_type,
    )
    if standing is not None:
        raise ReleaseStateConflict(
            "selection_already_stands: this subject already has a standing "
            "selection in this release. Supersede it rather than adding a "
            "second one -- selections are append-only, not additive."
        )

    selection = ReleaseSelection(
        dataset_release_id=release.id,
        curation_policy_id=(curation_policy or release.curation_policy).id,
        record_type=record_type,
        record_id=record_id,
        subject_type=subject_type,
        subject_id=subject_id,
        action=ReleaseSelectionAction.select,
        rationale=rationale,
        selected_by=selected_by,
    )
    session.add(selection)
    session.flush()
    return selection


def supersede_selection(
    session: Session,
    *,
    superseded: ReleaseSelection,
    record_id: int,
    rationale: str,
    selected_by: int,
    curation_policy: CurationPolicy | None = None,
) -> ReleaseSelection:
    """Append a replacement for a standing selection.

    The superseded row is not touched. Its rationale, its curator and its
    timestamp stay exactly as written — which is the whole reason changing a
    decision is an insert.

    :raises ReleaseCurationError: the release is not a draft, the row has
        already been superseded, the replacement is reference tier or below the
        approval floor, a required source of it is rejected or deprecated
        (``selection_source_withdrawn``), or it does not belong to the same subject.
    """
    release = superseded.dataset_release
    _assert_draft(release)
    _assert_not_already_superseded(session, superseded)
    if not rationale.strip():
        raise ReleaseCurationError("rationale_required: a supersession needs a reason.")
    if record_id == superseded.record_id:
        raise ReleaseCurationError(
            "supersedes_same_record: superseding with the same record records no "
            "decision. Withdraw it, or select a different candidate."
        )

    lock_record_for_selection(
        session, record_type=superseded.record_type, record_id=record_id
    )
    _assert_record_is_not_reference_tier(
        session, record_type=superseded.record_type, record_id=record_id
    )
    _assert_record_is_approved(
        session, record_type=superseded.record_type, record_id=record_id
    )
    _assert_record_sources_not_withdrawn(
        session, record_type=superseded.record_type, record_id=record_id
    )
    _assert_record_has_rights_basis(
        session,
        record_type=superseded.record_type,
        record_id=record_id,
        data_license=release.data_license,
    )
    _assert_subject_matches(
        session,
        record_type=superseded.record_type,
        record_id=record_id,
        subject_type=superseded.subject_type,
        subject_id=superseded.subject_id,
    )

    selection = ReleaseSelection(
        dataset_release_id=release.id,
        curation_policy_id=(
            curation_policy.id if curation_policy else superseded.curation_policy_id
        ),
        record_type=superseded.record_type,
        record_id=record_id,
        subject_type=superseded.subject_type,
        subject_id=canonical_subject_id(session, superseded.subject_type, superseded.subject_id),
        action=ReleaseSelectionAction.supersede,
        supersedes_selection_id=superseded.id,
        rationale=rationale,
        selected_by=selected_by,
    )
    session.add(selection)
    session.flush()
    return selection


def withdraw_selection(
    session: Session,
    *,
    superseded: ReleaseSelection,
    rationale: str,
    selected_by: int,
) -> ReleaseSelection:
    """Append a withdrawal: the release now recommends nothing for this subject.

    :raises ReleaseCurationError: the release is not a draft or the row has
        already been superseded.
    """
    release = superseded.dataset_release
    _assert_draft(release)
    _assert_not_already_superseded(session, superseded)
    if not rationale.strip():
        raise ReleaseCurationError("rationale_required: a withdrawal needs a reason.")
    lock_record_for_selection(
        session, record_type=superseded.record_type, record_id=superseded.record_id
    )

    selection = ReleaseSelection(
        dataset_release_id=release.id,
        curation_policy_id=superseded.curation_policy_id,
        record_type=superseded.record_type,
        # A withdrawal repeats the record it retires. Naming a different one
        # would read as a selection while acting as a removal.
        record_id=superseded.record_id,
        subject_type=superseded.subject_type,
        subject_id=canonical_subject_id(session, superseded.subject_type, superseded.subject_id),
        action=ReleaseSelectionAction.withdraw,
        supersedes_selection_id=superseded.id,
        rationale=rationale,
        selected_by=selected_by,
    )
    session.add(selection)
    session.flush()
    return selection


def current_selection(
    session: Session,
    *,
    release: DatasetRelease,
    subject_type: SubmissionRecordType,
    subject_id: int,
    record_type: SubmissionRecordType,
) -> ReleaseSelection | None:
    """The standing selection for a subject, or ``None`` if there is none.

    Computed from the append-only chain — head of chain, not withdrawn — rather
    than read off a mutable flag.
    """
    rows = list(
        session.scalars(
            select(ReleaseSelection)
            .where(
                ReleaseSelection.dataset_release_id == release.id,
                ReleaseSelection.subject_type == subject_type,
                ReleaseSelection.subject_id.in_(subject_ids_standing_for(session, subject_type, subject_id)),
                ReleaseSelection.record_type == record_type,
            )
            .order_by(ReleaseSelection.id)
        )
    )
    superseded_ids = {
        row.supersedes_selection_id for row in rows if row.supersedes_selection_id
    }
    for row in reversed(rows):
        if row.id in superseded_ids:
            continue
        if row.action is ReleaseSelectionAction.withdraw:
            return None
        return row
    return None


def _assert_draft(release: DatasetRelease) -> None:
    if release.status is not DatasetReleaseStatus.draft:
        raise ReleaseStateConflict(
            "release_not_draft: selections may only be appended while a release "
            "is a draft. A published release is immutable, checksummed and cited."
        )


def _assert_not_already_superseded(
    session: Session, selection: ReleaseSelection
) -> None:
    replacement = session.scalars(
        select(ReleaseSelection).where(
            ReleaseSelection.supersedes_selection_id == selection.id
        )
    ).first()
    if replacement is not None:
        raise ReleaseStateConflict(
            "selection_already_superseded: this selection has already been "
            "replaced; supersede the row that currently stands."
        )


__all__ = [
    "SELECTABLE_REF_PREFIXES",
    "ReleaseCurationError",
    "ReleaseRecordNotFound",
    "ReleaseStateConflict",
    "ResolvedCandidate",
    "add_selection",
    "canonical_subject_id",
    "create_release",
    "current_selection",
    "publish_release",
    "record_doi",
    "resolve_curation_policy",
    "resolve_selectable_record",
    "subject_ids_standing_for",
    "supersede_selection",
    "withdraw_release",
    "withdraw_selection",
]
