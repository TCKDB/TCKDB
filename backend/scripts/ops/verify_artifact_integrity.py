#!/usr/bin/env python
"""Verify that stored artifact bytes still match their digests, and record what they don't.

Corruption is otherwise found only when a reader stumbles on it, so an
artifact nobody downloads is checked by nothing. This pass closes that
gap for a *bounded* set of objects and writes an
``artifact_integrity_event`` for every break it finds, which the trust
evaluator then reads at read time.

**This is not a cron job.** It re-reads whole objects, so its cost scales
with stored volume while its value scales with what someone will
actually cite. Run it when TCKDB is about to make a citable claim about
a set of records — that is, when cutting a dataset release (see
``backend/docs/deployment/cutting_a_dataset_release.md``) — or on a
sample, continuously, if you want a detection-time distribution rather
than a guarantee.

Usage::

    # Everything a release cites — the intended trigger.
    python backend/scripts/ops/verify_artifact_integrity.py --release rel_...

    # One calculation, or one digest.
    python backend/scripts/ops/verify_artifact_integrity.py --calculation-ref calc_...
    python backend/scripts/ops/verify_artifact_integrity.py --sha256 abc123...

    # A 2% sample of the whole corpus, for continuous background coverage.
    python backend/scripts/ops/verify_artifact_integrity.py --all --sample 0.02

    # Report unreferenced objects alongside (never deletes).
    python backend/scripts/ops/verify_artifact_integrity.py --all --orphans

    # Move month-old unreferenced objects out of the way. Reversible:
    # they are copied to ``reclaimed/<digest>``, not deleted.
    python backend/scripts/ops/verify_artifact_integrity.py --all --reclaim-orphans

    # Finally delete what has sat in the hold for a quarter. Irreversible.
    python backend/scripts/ops/verify_artifact_integrity.py --all --purge-hold-days 90

    # Undo a reclaim: put one held object back at its content-addressed key.
    python backend/scripts/ops/verify_artifact_integrity.py --restore abc123...

    # See what would be read without reading it.
    python backend/scripts/ops/verify_artifact_integrity.py --all --dry-run

    # Accept a scope that is legitimately empty (a fresh deployment).
    python backend/scripts/ops/verify_artifact_integrity.py --all --allow-empty

Exit status separates the three ways this stops being a clean gate:
``1`` when a break was recorded, ``2`` when something in scope was **not
checked at all** -- an empty population, or a store that would not
answer -- and ``3`` when the run **repaired** something, which means
it put a held object back because a committed row referenced it. A
runbook gates on "not zero"; an operator triaging needs to know which,
because "the evidence is corrupt", "we could not look" and "we mislaid
your bytes and have put them back" call for entirely different
responses. ``--allow-empty`` is the explicit opt-out for a scope that is
legitimately empty.

**A pass has to mean something was checked.** The defect this script
carried was not a wrong answer but a confident one over an empty set:
``--release`` filtered on a ``record_type`` the enum excludes, matched
no digests, printed a clean summary and exited 0, and the release
runbook cited that as a gate. Everything below that distinguishes
"nothing was wrong" from "nothing was checked" is here because of it,
and because the same silence had three further forms -- any scope
resolving to zero digests, a storage outage counted as neither a break
nor a verification, and a digest recorded on the ``store_artifact``
dedup path, which by construction has no ``calculation_artifact`` row
to be found through and so could not be swept by digest at all.

Reclaiming orphans is deliberately two operators' decisions in sequence,
not one. Objects accumulate because ``store_artifact`` writes bytes
before the row that references them commits, so an unreferenced digest
may be an upload in flight rather than garbage; nothing in a single pass
can tell those apart with certainty, because there is no lock spanning
the database and the object store. So the first step only *moves* the
object, out of the content-addressed namespace and into a hold where it
can be put back, and the second step -- the one that destroys bytes --
re-reads the references and refuses any digest a row points at.

**The move can lose a race, and what that costs is a key, not bytes.**
``store_artifact`` deduplicates: an upload of bytes already at the
content-addressed key verifies and returns without writing, transaction
still open. So a genuine month-old orphan can be deduplicated against
mid-sweep and moved anyway, leaving a committed row pointing at a held
digest. The window is seconds and the bytes always survive it. Both age
gates have enforced floors for this reason -- at zero they stop being
guards -- and an object the store will not date is left alone rather than
assumed ancient.

**Losing that race is repaired, and the repair is recorded.** Any
invocation that touches the hold puts back every held object a committed
row references, re-reads it, and appends an
``artifact_integrity_event`` under the ``reclaim_restore`` detection
context. Refusing and leaving it to ``--restore <sha256>`` was the older
behaviour and it left a live wrong state: the row is legitimate, every
read of it records ``object_missing``, the trust layer hard-fails a
correct calculation, and nothing prompts anybody to look. The repair is
unambiguous -- the object belongs at that key, and a restore refuses an
occupied one, so it cannot clobber anything -- which is what separates it
from the remediations this script leaves to operators. The objection
that automatic repair hides a failed safety argument is answered by the
recorded row and the ``3`` exit code, not by leaving the damage in place.

The *reclaim* is reported and not recorded, which is a deliberate
asymmetry. A reclaimed object is by construction referenced by nothing,
so a row about it would name no evidence; and the only honest finding for
"no longer at its content-addressed key" is ``object_missing``, a break,
which would then hard-fail the next legitimate upload of those bytes on
the strength of a maintenance action. The restore is recordable precisely
because a committed row does point at the digest and the bytes are
re-read at the end of it.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.models.calculation import (  # noqa: E402
    ArtifactIntegrityEvent,
    Calculation,
    CalculationArtifact,
)
from app.db.models.common import (  # noqa: E402
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactStorageEncoding,
)
from app.db.models.external_source import ExternalSourceRecord  # noqa: E402
from app.db.models.kinetics import KineticsArtifact  # noqa: E402
from app.services.artifact_integrity import (  # noqa: E402
    digests_with_recorded_breaks,
    record_integrity_observation,
    record_integrity_verified,
)
from app.services.artifact_storage import (  # noqa: E402
    RECLAIM_HOLD_PREFIX,
    S3_BUCKET,
    ZSTD_KEY_SUFFIX,
    ArtifactIntegrityError,
    ArtifactStorageUnavailable,
    _get_s3_client,
    head_artifact_object,
    hold_artifact_object,
    load_artifact_bytes,
    purge_held_object,
    restore_held_object,
    stored_object_key,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _object_id(sha256: str, encoding: ArtifactStorageEncoding) -> str:
    """The name an object goes by in reports: the digest, plus ``.zst`` when it is stored compressed."""
    return sha256 + ZSTD_KEY_SUFFIX if encoding is ArtifactStorageEncoding.zstd else sha256


def _parse_object_id(name: str) -> tuple[str, ArtifactStorageEncoding] | None:
    """``(digest, encoding)`` from a key's last segment or a report name; ``None`` if it names no artifact object."""
    encoding = ArtifactStorageEncoding.identity
    stem = name
    if name.endswith(ZSTD_KEY_SUFFIX):
        stem, encoding = name[: -len(ZSTD_KEY_SUFFIX)], ArtifactStorageEncoding.zstd
    return (stem, encoding) if _SHA256_RE.fullmatch(stem) else None


def _referenced_ids(session: Session, only: set[str] | None = None) -> set[str]:
    """Object names a committed row points at: artifact rows by their encoding, ThermoML snapshots and kinetics files as raw."""
    ids = {
        _object_id(sha, ArtifactStorageEncoding(enc))
        for sha, enc in session.execute(
            select(CalculationArtifact.sha256, CalculationArtifact.storage_encoding).distinct()
        )
    }
    ids.update(session.scalars(select(ExternalSourceRecord.content_sha256).distinct()).all())
    ids.update(session.scalars(select(KineticsArtifact.sha256).distinct()).all())
    return ids if only is None else ids & only


@dataclass(frozen=True)
class _VerificationTarget:
    """One object to re-read, and what the database says it should be.

    Not a ``CalculationArtifact``, and the difference is the whole point
    of ``--sha256``. The unit of verification is the *object*, and an
    object can be in scope with no artifact row behind it: the
    ``store_dedup_verification`` context records a break against a digest
    whose referencing row is being refused, so it never commits. Making
    the sweep's scope a list of artifact rows meant the one digest most
    in need of a re-read by hand -- the one an operator was just told
    about, that no row points at -- resolved to an empty scope and a
    clean exit.

    ``expected_bytes`` may be ``None`` for such a target; the digest
    check still runs, and it is the digest that the key *is*.
    """

    sha256: str
    expected_bytes: int | None
    artifact_id: int | None
    artifact_recorded_at: datetime | None
    filename: str
    encoding: ArtifactStorageEncoding = ArtifactStorageEncoding.identity

    @classmethod
    def from_artifact(cls, row: CalculationArtifact) -> "_VerificationTarget":
        return cls(
            sha256=row.sha256,
            expected_bytes=row.bytes,
            artifact_id=row.id,
            artifact_recorded_at=row.created_at,
            filename=row.filename,
            encoding=ArtifactStorageEncoding(row.storage_encoding),
        )


def _scope_targets(
    session: Session,
    *,
    sha256: str | None,
    calculation_ref: str | None,
    release_ref: str | None,
    limit: int | None,
) -> list[_VerificationTarget]:
    """One target per distinct digest in scope.

    Per *digest*, not per row: the store is content-addressed, so reading
    the same object once for each of the twelve rows that share it would
    multiply the sweep's cost by twelve and learn nothing new.
    """
    statement = select(CalculationArtifact).order_by(CalculationArtifact.id)
    if sha256:
        statement = statement.where(CalculationArtifact.sha256 == sha256)
    if calculation_ref:
        statement = statement.join(
            Calculation, Calculation.id == CalculationArtifact.calculation_id
        ).where(Calculation.public_ref == calculation_ref)
    if release_ref:
        ids = _release_calculation_ids(session, release_ref)
        if not ids:
            raise _not_verified(
                f"dataset release {release_ref!r} cites no calculations; "
                "nothing to verify"
            )
        statement = statement.where(CalculationArtifact.calculation_id.in_(ids))

    seen: dict[str, _VerificationTarget] = {}
    for row in session.scalars(statement):
        seen.setdefault(row.sha256, _VerificationTarget.from_artifact(row))
        if limit is not None and len(seen) >= limit:
            break
    if sha256 and not seen:
        recorded = _recorded_only_target(session, sha256)
        if recorded is not None:
            seen[sha256] = recorded
    return list(seen.values())


def _recorded_only_target(
    session: Session, sha256: str
) -> _VerificationTarget | None:
    """A digest the custody record knows and ``calculation_artifact`` does not.

    ``store_artifact`` deduplicates: an upload of bytes already at the
    content-addressed key verifies before writing a row, so a break
    detected there is recorded against a digest whose only referencing
    row is in a transaction that is being rolled back. That digest is
    exactly the one an operator has been handed and asked to re-check,
    and routing ``--sha256`` solely through ``calculation_artifact``
    turned it into an empty scope and an exit 0 -- the same shape as the
    ``--release`` filter this script was fixed for.

    The read surface already refuses to resolve an explicit digest
    through the artifact table for this reason; see
    ``app.services.scientific_read.artifact_integrity_reads``.
    """
    event = session.scalars(
        select(ArtifactIntegrityEvent)
        .where(ArtifactIntegrityEvent.sha256 == sha256)
        .order_by(ArtifactIntegrityEvent.id.desc())
        .limit(1)
    ).first()
    if event is None:
        return None
    return _VerificationTarget(
        sha256=sha256,
        expected_bytes=event.expected_bytes,
        artifact_id=event.artifact_id,
        artifact_recorded_at=event.artifact_recorded_at,
        filename=f"(no artifact row; recorded during {event.detected_during.value})",
    )


def _release_calculation_ids(session: Session, release_ref: str) -> set[int]:
    """Every calculation a dataset release rests on, transitively.

    A release selects *products* — thermo, kinetics, statmech, transport,
    network solves — and saddle-point entries. It cannot select a
    calculation: ``SELECTABLE_RECORD_TYPES`` excludes it and a check
    constraint enforces that, so the earlier filter on
    ``record_type == calculation`` matched nothing and ``--release``
    swept an empty set while exiting 0. A release gate that verifies
    nothing and reports success is worse than no gate, because the
    runbook then cites it.

    Three hops, all of them things a reader can actually reach from the
    release:

    1. the selections that still stand (a withdrawn or superseded
       selection is not part of the release and its evidence is not what
       the release rests on);
    2. the calculations each selected record cites through its
       ``*_source_calculation`` table — the same helper the release
       artifact uses to print cited provenance, so the sweep and the
       published citation list cannot drift apart — plus, for a selected
       ``transition_state_entry``, the calculations attached to it;
    3. the transitive upstream closure over ``calculation_dependency``.
       A freq cited by a statmech was run on a geometry from an opt whose
       log is equally part of the evidence, and a reader following the
       provenance will land there.
    """
    from app.db.models.common import SubmissionRecordType
    from app.db.models.dataset_release import DatasetRelease
    from app.services.release.artifacts import load_selection_state
    from app.services.release.records import cited_calculation_ids

    release = session.scalars(
        select(DatasetRelease).where(DatasetRelease.public_ref == release_ref)
    ).first()
    if release is None:
        raise _not_verified(f"no dataset release with public_ref={release_ref!r}")

    by_type: dict[SubmissionRecordType, list[int]] = {}
    for selection in load_selection_state(session, release).active:
        by_type.setdefault(selection.record_type, []).append(selection.record_id)

    roots: set[int] = set()
    for record_type, record_ids in by_type.items():
        if record_type is SubmissionRecordType.transition_state_entry:
            roots.update(
                session.scalars(
                    select(Calculation.id).where(
                        Calculation.transition_state_entry_id.in_(sorted(set(record_ids)))
                    )
                ).all()
            )
            continue
        cited = cited_calculation_ids(
            session, record_type=record_type, record_ids=sorted(set(record_ids))
        )
        for ids in cited.values():
            roots.update(ids)
    return _dependency_closure(session, roots)


def _dependency_closure(session: Session, roots: set[int]) -> set[int]:
    """Add every calculation the roots depend on, however far up.

    One recursive CTE rather than a Python walk: the depth is unbounded
    and the sweep should not issue a query per level. Cycles cannot loop
    forever here because the CTE's ``UNION`` (not ``UNION ALL``) drops
    rows it has already produced.
    """
    if not roots:
        return set()
    from app.db.models.calculation import CalculationDependency

    seed = (
        select(Calculation.id)
        .where(Calculation.id.in_(sorted(roots)))
        .cte("evidence", recursive=True)
    )
    closure = seed.union(
        select(CalculationDependency.parent_calculation_id).join(
            seed, seed.c.id == CalculationDependency.child_calculation_id
        )
    )
    return set(session.scalars(select(closure.c.id)).all())


#: The outcome of a read that told us nothing about the object. Counted
#: apart from both breaks and verifications, because it is neither: the
#: store declined to answer, so the digest is exactly as unchecked as it
#: was before the sweep ran. Naming it here rather than as a bare string
#: is what lets :func:`main` refuse to call such a run a pass.
UNAVAILABLE = "unavailable"
REPAIRED = "repaired"


def _verify_one(
    session_factory,
    target: _VerificationTarget,
    *,
    client,
    bucket: str,
    previously_broken: frozenset[str] = frozenset(),
    context: ArtifactIntegrityDetectionContext = (
        ArtifactIntegrityDetectionContext.verification_sweep
    ),
    clean_read_detail: str | None = None,
) -> str | None:
    """Read one object and record what it shows. Returns the finding, or None.

    A clean read is recorded **only** when the digest already carries a
    break, because that read is what clears the hard fail. Writing a row
    for every clean read would turn an incident log into a read log.

    ``clean_read_detail`` overrides that rule for the one caller with a
    reason to: the restore in :func:`_restore_referenced_holds` is a
    change of custody whether or not anybody had yet read the object and
    found it gone, so its clean read is always recorded, under
    ``context`` and with that prose as the row's ``detail``.
    """
    try:
        content = load_artifact_bytes(
            target.sha256,
            encoding=target.encoding,
            expected_bytes=target.expected_bytes,
            client=client,
            bucket=bucket,
        )
        if clean_read_detail is not None or target.sha256 in previously_broken:
            record_integrity_verified(
                sha256=target.sha256,
                detected_during=context,
                observed_bytes=len(content),
                artifact_id=target.artifact_id,
                artifact_recorded_at=target.artifact_recorded_at,
                detail=(
                    clean_read_detail
                    if clean_read_detail is not None
                    else "re-read cleanly; supersedes the recorded break"
                ),
                session_factory=session_factory,
                storage_client=client,
                bucket=bucket,
                encoding=target.encoding,
            )
            return REPAIRED
        return None
    except ArtifactIntegrityError as exc:
        record_integrity_observation(
            sha256=exc.sha256,
            finding=exc.finding,
            detected_during=context,
            observed_sha256=exc.observed_sha256,
            expected_bytes=exc.expected_bytes,
            observed_bytes=exc.observed_bytes,
            artifact_id=target.artifact_id,
            artifact_recorded_at=target.artifact_recorded_at,
            detail=str(exc),
            session_factory=session_factory,
            storage_client=client,
            bucket=bucket,
            encoding=exc.encoding,
        )
        return exc.finding.value
    except ArtifactStorageUnavailable as exc:
        if not getattr(exc, "missing", False):
            # The store did not answer. That says nothing about the
            # object, so recording a custody break would be a lie -- and
            # it says nothing about the object's soundness either, so
            # calling the run a pass would be the opposite lie. It is
            # returned as its own outcome and counted as unchecked.
            print(f"  ! storage unavailable for {target.sha256}: {exc}")
            return UNAVAILABLE
        record_integrity_observation(
            sha256=target.sha256,
            finding=ArtifactIntegrityFinding.object_missing,
            detected_during=context,
            expected_bytes=target.expected_bytes,
            artifact_id=target.artifact_id,
            artifact_recorded_at=target.artifact_recorded_at,
            detail=str(exc),
            session_factory=session_factory,
            storage_client=client,
            bucket=bucket,
            encoding=target.encoding,
        )
        return ArtifactIntegrityFinding.object_missing.value


def _find_orphans(
    session: Session, *, client, bucket: str, min_age_days: int
) -> list[str]:
    """Content-addressed objects no row references and nobody wrote recently.

    Nearly free here because the bucket is already being enumerated.

    The age floor is what makes the answer mean anything. A digest may be
    unreferenced simply because the upload that will reference it has not
    committed yet -- ``store_artifact`` writes the object before the row,
    which is the correct order -- so "unreferenced right now" and
    "garbage" are different claims for as long as any transaction could
    still be in flight. An object nobody has referenced for a month is
    the second thing; an object written four seconds ago is not.
    """
    referenced = _referenced_ids(session)
    cutoff = datetime.now(timezone.utc) - timedelta(days=min_age_days)
    orphans: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            key = str(obj["Key"])
            if key.startswith(RECLAIM_HOLD_PREFIX):
                continue
            digest = key.rsplit("/", 1)[-1]
            if _parse_object_id(digest) is None or digest in referenced:
                continue
            if not _older_than(obj.get("LastModified"), cutoff):
                continue
            orphans.append(digest)
    return orphans


def _older_than(modified, cutoff) -> bool:
    """Is the store willing to say this object predates ``cutoff``?

    ``None`` is **not** old enough. A store that will not date an object
    has told us its age is unknown, and the age floor is the only thing
    standing between a reclaim and an upload still in flight -- so
    treating an undated object as ancient would quietly delete the guard
    for exactly the objects we know least about. Unknown age means leave
    it alone; an operator who wants it gone can say so by digest.
    """
    return modified is not None and modified <= cutoff


def _reclaim_orphans(
    session_factory, orphans: list[str], *, client, bucket: str
) -> list[str]:
    """Move orphans to the reclaim hold, re-reading the references first.

    Two checks, not one. The first was against the reference set captured
    before the bucket was enumerated, which is stale by the length of the
    enumeration; this one is taken immediately before the move, in a fresh
    session, so a row committed during the sweep is seen. Neither check
    can be perfect -- there is no lock spanning the database and the
    object store -- which is exactly why the move is a move: the failure
    mode of being wrong is an object under a different key, not an object
    that no longer exists.
    """
    if not orphans:
        return []
    with session_factory() as session:
        referenced = _referenced_ids(session, set(orphans))
    held: list[str] = []
    for digest in orphans:
        if digest in referenced:
            print(f"  ! skipping {digest}: referenced since the scan began")
            continue
        sha, encoding = _parse_object_id(digest)  # type: ignore[misc]
        if hold_artifact_object(sha, encoding=encoding, client=client, bucket=bucket):
            held.append(digest)
    return held


@dataclass
class _RestoreOutcome:
    """What the hold-repair pass did, in the three shapes it can end in."""

    #: Put back and re-read cleanly. The wrong state existed and is gone.
    restored: list[str]
    #: Put back, and the bytes did not verify. A custody break **was
    #: recorded**; this is not a repair. Only outcomes that wrote a break
    #: row belong here, because this list is what raises the exit code to
    #: ``EXIT_BREAK`` and that code promises a row exists to go and read.
    broken: list[str]
    #: Needs a human and produced no row: the restore could not proceed
    #: (the content-addressed key is occupied), or it did and the store
    #: then would not serve the re-read, which says nothing about the
    #: bytes either way. Reported, never silently retried away.
    blocked: list[str]

    def __bool__(self) -> bool:
        return bool(self.restored or self.broken or self.blocked)


def _held_digests(client, bucket: str) -> list[str]:
    """Every digest currently sitting in the reclaim hold."""
    digests: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=RECLAIM_HOLD_PREFIX):
        for obj in page.get("Contents", []):
            digest = str(obj["Key"]).rsplit("/", 1)[-1]
            if _parse_object_id(digest) is not None:
                digests.append(digest)
    return digests


def _target_for_digest(session: Session, digest: str) -> _VerificationTarget:
    """The committed row's account of an object, for the record about it."""
    sha, encoding = _parse_object_id(digest)  # type: ignore[misc]
    row = session.scalars(
        select(CalculationArtifact)
        .where(CalculationArtifact.sha256 == sha, CalculationArtifact.storage_encoding == encoding)
        .order_by(CalculationArtifact.id)
        .limit(1)
    ).first()
    if row is not None:
        return _VerificationTarget.from_artifact(row)
    return _VerificationTarget(  # pragma: no cover - caller filters on the row
        sha256=sha,
        encoding=encoding,
        expected_bytes=None,
        artifact_id=None,
        artifact_recorded_at=None,
        filename="(no artifact row)",
    )


def _restore_referenced_holds(
    session: Session,
    *,
    client,
    bucket: str,
    session_factory,
) -> _RestoreOutcome:
    """Put back any held object a committed row references, and record it.

    This is the repair for the one race the reclaim cannot close.
    ``store_artifact`` deduplicates -- an upload of bytes already at the
    content-addressed key verifies and returns without writing, with its
    transaction still open -- so a genuine month-old orphan can be
    deduplicated against mid-sweep, moved to the hold while that
    transaction is uncommitted, and then acquire a committed
    ``calculation_artifact`` row pointing at a digest whose object is no
    longer at its key.

    **Why this repairs rather than refuses.** The purge already declined
    to delete such a digest, which saved the bytes and nothing else: the
    row is legitimate, every read of it records ``object_missing``, the
    trust layer hard-fails a correct calculation, and that state persists
    for as long as it takes somebody to notice and run ``--restore`` by
    hand -- which nothing prompts them to do. Refusing leaves a live
    wrong state; the repair is unambiguous, because the object belongs at
    that key and :func:`restore_held_object` refuses an occupied one, so
    it cannot clobber anything. This is not the class of remediation
    this script leaves to operators: nothing here deletes, quarantines or
    overwrites evidence, and the corrupt-object case is untouched.

    **Why it records.** The real objection to automatic repair is that it
    hides a safety argument that lost its race. Recording the repair
    answers that objection, and
    an object moved out of the content-addressed namespace and back is a
    change of custody. So each restore appends an observation under
    ``reclaim_restore``, and the observation is a genuine re-read of the
    restored bytes: if they do not hash to the key, this records the
    break instead of a repair it did not earn.

    Note the reference set is read here and not reused from the caller:
    the point of the pass is to catch a row that committed *after* some
    earlier check.
    """
    held = _held_digests(client, bucket)
    if not held:
        return _RestoreOutcome([], [], [])
    referenced = _referenced_ids(session, set(held))
    outcome = _RestoreOutcome([], [], [])
    for digest in held:
        if digest not in referenced:
            continue
        sha, encoding = _parse_object_id(digest)  # type: ignore[misc]
        if head_artifact_object(sha, encoding=encoding, client=client, bucket=bucket):
            # Somebody re-uploaded the same bytes, so the key is already
            # populated and every row is reading a byte-identical copy.
            # There is no wrong state to repair and nothing to record.
            print(
                f"  = {digest} is referenced and held, but the key is already "
                "repopulated; leaving both copies alone"
            )
            outcome.blocked.append(digest)
            continue
        try:
            moved = restore_held_object(sha, encoding=encoding, client=client, bucket=bucket)
        except ArtifactStorageUnavailable as exc:
            print(f"  ! could not restore {digest}: {exc}")
            outcome.blocked.append(digest)
            continue
        if not moved:  # pragma: no cover - listed a moment ago
            outcome.blocked.append(digest)
            continue
        finding = _verify_one(
            session_factory,
            _target_for_digest(session, digest),
            client=client,
            bucket=bucket,
            context=ArtifactIntegrityDetectionContext.reclaim_restore,
            clean_read_detail=(
                "restored from the reclaim hold: a committed "
                "calculation_artifact row referenced this digest while the "
                "object was held, so the reclaim lost its documented race "
                "with store_artifact dedup. Re-read at its content-addressed "
                "key after the restore."
            ),
        )
        if finding == REPAIRED:
            print(f"  RESTORED {digest}: put back and re-read cleanly")
            outcome.restored.append(digest)
        elif finding == UNAVAILABLE:
            # The object is back at its key and the store then declined to
            # serve it. Nothing was recorded, so calling this a break would
            # promise a row that does not exist -- the same lie the sweep
            # already refuses to tell when an outage interrupts a read.
            print(
                f"  ! {digest} was put back, but the store would not serve "
                "the re-read; nothing recorded"
            )
            outcome.blocked.append(digest)
        else:
            print(f"  BREAK after restoring {digest}: {finding}")
            outcome.broken.append(digest)
    return outcome


def _purge_hold(
    session: Session, *, client, bucket: str, min_age_days: int
) -> list[str]:
    """Delete held objects that have sat in the hold long enough.

    This is the only irreversible operation in this script, and it is
    reachable only for objects that have been out of the
    content-addressed namespace for ``min_age_days``. Being held is most
    of the argument: an object that is not at its content-addressed key
    cannot be deduplicated against, so an upload of the same bytes
    repopulates the key rather than pointing at this copy.

    The reference re-check is the rest of it, and it is not decoration.
    A row *can* end up referencing a held digest -- an upload that
    deduplicated against the object moments before it was moved commits
    afterwards -- and this is the last thing standing between that row
    and the permanent loss of its bytes.

    :func:`_restore_referenced_holds` runs first and should have put any
    such object back already, which is what makes the wrong state get
    repaired instead of merely surviving. This check stays exactly as it
    was regardless, and deliberately: it is the guard on the only
    irreversible operation here, and a guard that trusts an earlier pass
    to have run is not a guard. Reaching it means the repair could not
    proceed -- an occupied key, an unreachable store -- and the right
    response to a failure of reasoning about an irreversible operation is
    still to keep the bytes and let a human look.
    """
    referenced = _referenced_ids(session)
    cutoff = datetime.now(timezone.utc) - timedelta(days=min_age_days)
    purged: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=RECLAIM_HOLD_PREFIX):
        for obj in page.get("Contents", []):
            digest = str(obj["Key"]).rsplit("/", 1)[-1]
            parsed = _parse_object_id(digest)
            if parsed is None:
                continue
            if digest in referenced:
                print(
                    f"  ! NOT purging {digest}: a row references it. Restore it "
                    f"with --restore {digest}"
                )
                continue
            if not _older_than(obj.get("LastModified"), cutoff):
                continue
            purge_held_object(parsed[0], encoding=parsed[1], client=client, bucket=bucket)
            purged.append(digest)
    return purged


def _restore_held(session: Session, digest: str, *, client, bucket: str) -> bool:
    """Put a held object back at its content-addressed key.

    The documented recovery for the one race the reclaim cannot close.
    Refuses when the key is already occupied: that is the ordinary
    outcome of somebody re-uploading the same bytes, and the copy sitting
    there is the one every row is reading. Overwriting it would either be
    a no-op or would destroy the evidence of a genuine corruption, and
    this script never does the second one.
    """
    parsed = _parse_object_id(digest)
    if parsed is None:
        print(f"  ! {digest} is not an artifact digest")
        return False
    sha, encoding = parsed
    if head_artifact_object(sha, encoding=encoding, client=client, bucket=bucket):
        print(
            f"  ! {digest} is already at its content-addressed key; leaving both "
            "copies alone"
        )
        return False
    if not restore_held_object(sha, encoding=encoding, client=client, bucket=bucket):
        print(f"  ! nothing held under {digest}")
        return False
    referenced = session.scalar(
        select(func.count())
        .select_from(CalculationArtifact)
        .where(CalculationArtifact.sha256 == sha, CalculationArtifact.storage_encoding == encoding)
    )
    print(f"  restored {digest} ({referenced or 0} row(s) reference it)")
    return True


#: Floors on the two age gates, enforced rather than merely defaulted.
#:
#: The gates are the whole safety argument, and both degenerate at zero:
#: ``--orphan-age-days 0`` reclaims objects an upload wrote a second ago
#: and has not yet committed a row for, and ``--purge-hold-days 0``
#: deletes a held object before an operator could plausibly notice it was
#: held. A default nobody is required to keep is not a guard, so these
#: are rejected rather than warned about. A week is longer than any
#: upload transaction this system can hold open and short enough that an
#: operator clearing a full bucket is not blocked for a month.
MIN_ORPHAN_AGE_DAYS = 7
MIN_HOLD_DAYS = 7


#: Exit codes. ``1`` keeps its documented meaning -- a break was recorded
#: -- so an existing runbook that gates on it is unaffected. ``2`` means the
#: run is not a pass although nothing was found wrong: part of the scope
#: was never read. A gate on "not zero" catches
#: both; triage needs them apart, because a corrupt object and a store
#: that would not answer call for opposite first moves.
#:
#: ``3`` is the third of those: the run *changed* something. A held
#: object a committed row referenced was put back, which means the
#: reclaim's documented race fired, and the state it left behind was a
#: legitimate calculation reading as corrupt. It is not ``0`` because a
#: repair that exits clean is a repair nobody reads about, and it is not
#: ``1`` because nothing is wrong with the evidence -- the difference
#: between "your bytes are bad" and "we mislaid your bytes and have put
#: them back" is exactly the kind of distinction the other two codes
#: exist to draw. Still non-zero, so a gate on "not zero" is unaffected.
EXIT_OK = 0
EXIT_BREAK = 1
EXIT_NOT_VERIFIED = 2
EXIT_REPAIRED = 3


def _not_verified(message: str) -> SystemExit:
    """Abort with the "nothing was checked" code, saying why.

    ``raise SystemExit("text")`` exits ``1``, which under the codes above
    would claim a break was recorded. Every precondition failure in this
    script is the other thing -- the run did not verify what it was asked
    to -- and that includes argparse's own usage errors, which already
    exit ``2``. So ``2`` reads consistently as "fix the invocation, the
    scope or the store, then run it again", whichever layer refused.
    """
    print(f"RESULT: NOT VERIFIED. {message}", file=sys.stderr)
    return SystemExit(EXIT_NOT_VERIFIED)


def _validate_age_floors(args) -> None:
    if args.orphan_age_days < MIN_ORPHAN_AGE_DAYS:
        raise _not_verified(
            f"--orphan-age-days must be at least {MIN_ORPHAN_AGE_DAYS}: an "
            "object younger than that may belong to an upload that has not "
            "committed its row yet"
        )
    if args.purge_hold_days is not None and args.purge_hold_days < MIN_HOLD_DAYS:
        raise _not_verified(
            f"--purge-hold-days must be at least {MIN_HOLD_DAYS}: the hold "
            "exists so a mistaken reclaim can be noticed and undone, and it "
            "cannot do that if it is emptied immediately"
        )


def _scope_description(args) -> str:
    """How the operator named this scope, for a refusal that can be acted on."""
    if args.sha256:
        return f"--sha256 {args.sha256}"
    if args.calculation_ref:
        return f"--calculation-ref {args.calculation_ref}"
    if args.release:
        return f"--release {args.release}"
    return "--all"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true", help="every stored digest")
    scope.add_argument("--sha256", help="one content-addressed digest")
    scope.add_argument("--calculation-ref", help="artifacts of one calculation")
    scope.add_argument("--release", help="artifacts cited by one dataset release")
    scope.add_argument(
        "--restore",
        metavar="SHA256",
        help="copy one held object back to its content-addressed key and stop",
    )
    parser.add_argument("--limit", type=int, default=None, help="cap digests read")
    parser.add_argument(
        "--sample",
        type=float,
        default=None,
        help="verify this fraction (0-1) of the in-scope digests, chosen at random",
    )
    parser.add_argument("--seed", type=int, default=None, help="sampling seed")
    parser.add_argument(
        "--orphans",
        action="store_true",
        help="also report objects in the bucket that no row references",
    )
    parser.add_argument(
        "--reclaim-orphans",
        action="store_true",
        help=(
            "move reported orphans to the reclaim hold (implies --orphans; "
            "reversible - nothing is deleted)"
        ),
    )
    parser.add_argument(
        "--orphan-age-days",
        type=int,
        default=30,
        help=(
            "only treat an unreferenced object as an orphan once it is this "
            "old, so an upload still in flight is never mistaken for garbage "
            f"(minimum {MIN_ORPHAN_AGE_DAYS})"
        ),
    )
    parser.add_argument(
        "--purge-hold-days",
        type=int,
        default=None,
        help=(
            "DELETE held objects that have been in the reclaim hold for at "
            f"least this many days (minimum {MIN_HOLD_DAYS}). Irreversible."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be read without reading or recording",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help=(
            "accept a scope that resolves to zero digests. Without this an "
            "empty scope exits "
            f"{EXIT_NOT_VERIFIED}, because a sweep that checked nothing is "
            "not a sweep that found nothing"
        ),
    )
    args = parser.parse_args()
    _validate_age_floors(args)

    from app.api.deps import SessionLocal

    client = _get_s3_client()
    bucket = S3_BUCKET

    if args.restore:
        with SessionLocal() as session:
            return EXIT_OK if _restore_held(
                session, args.restore, client=client, bucket=bucket
            ) else EXIT_BREAK

    with SessionLocal() as session:
        targets = _scope_targets(
            session,
            sha256=args.sha256,
            calculation_ref=args.calculation_ref,
            release_ref=args.release,
            limit=args.limit,
        )
        if args.sample is not None:
            rng = random.Random(args.seed)
            keep = max(1, round(len(targets) * args.sample)) if targets else 0
            targets = rng.sample(targets, keep)
        want_orphans = (args.orphans or args.reclaim_orphans) and not args.dry_run
        orphans = (
            _find_orphans(
                session,
                client=client,
                bucket=bucket,
                min_age_days=args.orphan_age_days,
            )
            if want_orphans
            else []
        )
        # Before the purge, and on any invocation that touches the hold at
        # all: the run that *creates* this state is a --reclaim-orphans
        # run, so that is the cheapest place to catch it, and waiting for
        # the next purge would leave a legitimate calculation hard-failing
        # for a quarter.
        restores = (
            _restore_referenced_holds(
                session,
                client=client,
                bucket=bucket,
                session_factory=SessionLocal,
            )
            if (want_orphans or args.purge_hold_days is not None)
            and not args.dry_run
            else _RestoreOutcome([], [], [])
        )
        purged = (
            _purge_hold(
                session,
                client=client,
                bucket=bucket,
                min_age_days=args.purge_hold_days,
            )
            if args.purge_hold_days is not None and not args.dry_run
            else []
        )
        # Which of these already carry a break, so a clean read of one
        # can be recorded as the observation that clears it.
        previously_broken = digests_with_recorded_breaks(
            session, [target.sha256 for target in targets]
        )

    print(f"bucket={bucket} digests_in_scope={len(targets)}")
    if args.dry_run:
        for target in targets:
            print(f"  would read {stored_object_key(target.sha256, target.encoding)}")
        # A dry run is a plan, and an empty plan for a named scope is the
        # cheapest place to find out the name was wrong.
        return EXIT_OK if targets else _refuse_empty_scope(args)

    findings: dict[str, int] = {}
    for target in targets:
        finding = _verify_one(
            SessionLocal,
            target,
            client=client,
            bucket=bucket,
            previously_broken=previously_broken,
        )
        if finding is None:
            continue
        findings[finding] = findings.get(finding, 0) + 1
        label = {REPAIRED: "REPAIRED", UNAVAILABLE: "UNCHECKED"}.get(finding, "BREAK")
        print(f"  {label} {finding}: sha={target.sha256} file={target.filename}")

    breaks = {
        name: count
        for name, count in findings.items()
        if name not in (REPAIRED, UNAVAILABLE)
    }
    break_count = sum(breaks.values())
    unchecked = findings.get(UNAVAILABLE, 0)
    repaired = findings.get(REPAIRED, 0)
    # ``verified`` counts objects whose bytes were actually read back and
    # hashed correctly on this run: the silently-clean ones plus the ones
    # whose clean read cleared a recorded break. It is printed first and
    # unconditionally, because it is the number that says whether this
    # run is evidence of anything at all.
    verified = len(targets) - sum(findings.values()) + repaired
    print(
        f"verified={verified} breaks={break_count} repaired={repaired} "
        f"unchecked={unchecked} in_scope={len(targets)}"
    )
    for name, count in sorted(findings.items()):
        print(f"  {name}: {count}")
    if orphans:
        print(
            f"unreferenced objects older than {args.orphan_age_days}d: {len(orphans)}"
        )
        for digest in orphans[:50]:
            print(f"  orphan {digest}")
    if args.reclaim_orphans:
        held = _reclaim_orphans(SessionLocal, orphans, client=client, bucket=bucket)
        print(
            f"moved to the reclaim hold ({RECLAIM_HOLD_PREFIX}): {len(held)} "
            "- bytes retained; undo any one of them with --restore <sha256>"
        )
    if purged:
        print(f"purged from the reclaim hold (DELETED): {len(purged)}")
    if restores:
        print(
            f"restored from the reclaim hold: {len(restores.restored)} "
            f"(broken on re-read: {len(restores.broken)}, "
            f"could not restore: {len(restores.blocked)})"
        )

    # After the orphan and purge reports, not before: those are useful
    # findings in their own right and an empty verification scope is no
    # reason to withhold them.
    if not targets and not restores:
        return _refuse_empty_scope(args)
    if break_count or restores.broken:
        print(
            f"RESULT: {break_count + len(restores.broken)} break(s) recorded. "
            "The owning calculations hard-fail; see "
            "/scientific/artifacts/integrity."
        )
        return EXIT_BREAK
    if restores.restored or restores.blocked:
        # Reported ahead of ``unchecked`` on purpose. An unreadable store
        # is a reason to run the sweep again; this is a statement that
        # the reclaim's race fired against real data, which is a thing to
        # go and read about whether or not the rest of the run was clean.
        verdict = "REPAIRED" if restores.restored else "NOT REPAIRED"
        print(
            f"RESULT: {verdict}. {len(restores.restored)} held object(s) a "
            "committed row references were put back at their "
            f"content-addressed key and re-read; {len(restores.blocked)} "
            "could not be. The reclaim lost its documented race with "
            "store_artifact dedup; each restore is recorded under the "
            "reclaim_restore detection context. Review before the next "
            "--reclaim-orphans run."
        )
        return EXIT_REPAIRED
    if unchecked:
        print(
            f"RESULT: NOT VERIFIED. {unchecked} of {len(targets)} digest(s) "
            "could not be read -- the store did not answer. Those objects are "
            "exactly as unchecked as before this ran, and this is not a pass. "
            "Re-run once the store is reachable."
        )
        return EXIT_NOT_VERIFIED
    print(f"RESULT: {verified} digest(s) verified, no breaks.")
    return EXIT_OK


def _refuse_empty_scope(args) -> int:
    """Nothing in scope is a scope error, never a clean bill of health.

    The three ways to land here are a mistyped ref, a release whose cited
    calculations retained no artifacts at all, and a corpus that really is
    empty. The first two are the failure the sweep is the
    guard against, and the third is indistinguishable from them without
    the operator saying so -- which is what ``--allow-empty`` is for, on
    the same reasoning as the age floors: a guard any invocation may
    silently satisfy is not a guard.
    """
    scope = _scope_description(args)
    if args.allow_empty:
        print(
            f"RESULT: {scope} matched no digests, accepted under "
            "--allow-empty. Nothing was verified."
        )
        return EXIT_OK
    print(
        f"RESULT: NOT VERIFIED. {scope} matched no digests, so nothing was "
        "checked. That is not the same as nothing being wrong. Confirm the "
        "scope is right -- a release whose cited calculations retained no "
        "artifacts has no evidence to verify, which is itself worth knowing "
        "-- then pass --allow-empty to accept it."
    )
    return EXIT_NOT_VERIFIED


if __name__ == "__main__":
    raise SystemExit(main())
