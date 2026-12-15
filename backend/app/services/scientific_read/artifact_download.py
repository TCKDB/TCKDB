"""Resolve downloadable artifacts by digest: calculation artifacts, then the files stored on a kinetics record.

Any authenticated caller may fetch any stored artifact; review status and
ownership do not narrow the result.

The authentication gate is unconditional, because raw logs carry scratch
paths, usernames and scheduler ids that TCKDB does not strip: nothing here
becomes anonymous.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact
from app.db.models.kinetics import KineticsArtifact


def resolve_downloadable_artifact_by_sha256(
    session: Session, sha256: str, user: AppUser
) -> CalculationArtifact | KineticsArtifact | None:
    """Return the artifact row for *sha256*, or ``None`` if there is none.

    A calculation artifact is preferred. A digest that only a kinetics record's stored file (a MESS input, a flux
    file) holds resolves to that file's row, which is always stored as uploaded.

    Authentication is the gate. Any authenticated caller may fetch any
    stored artifact's bytes; ``user`` is accepted so callers need not
    change and so a future per-record embargo has somewhere to live, but
    nothing about *who* is asking narrows the result today.

    Why review status does not gate this
    ------------------------------------
    Unredacted ESS logs carry producer-side scratch paths, usernames and
    cluster hostnames, so they must not be served anonymously. That
    supports **authentication** as the gate and says nothing about
    curation. Review status answers a different question -- "should you
    trust this science" -- and is already surfaced as trust and review
    badges on every record. Using it to gate *access to the evidence*
    would conflate trustworthiness with confidentiality, and an archive
    whose files only their uploader can open is not doing the job an
    archive exists for.

    What holds: anonymous callers still get 401 (the route's
    ``get_current_user`` dependency, unconditional, no opt-out), the
    stored bytes are still verified against their digest on every read,
    and a verification failure is still recorded as a custody break.
    """

    calculation_artifact = session.scalar(
        select(CalculationArtifact)
        .where(
            CalculationArtifact.sha256 == sha256,
            CalculationArtifact.bytes.is_not(None),
        )
        # Duplicate upload-event rows can point at one content-addressed
        # object (563 rows, 392 digests on the hosted instance). Any of
        # them names the same bytes; the earliest is chosen so the
        # filename and expected byte count are deterministic.
        .order_by(CalculationArtifact.id.asc())
    )
    if calculation_artifact is not None:
        return calculation_artifact
    return session.scalar(
        select(KineticsArtifact).where(KineticsArtifact.sha256 == sha256).order_by(KineticsArtifact.id.asc())
    )


@dataclass(frozen=True)
class RecordedMasking:
    """What upload masking recorded for the rows that share one stored object."""

    #: Digests of the files as uploaded, sorted; empty when no row records one.
    originals: tuple[str, ...]
    #: ``<rule>; version=<n>`` for each rule recorded, sorted.
    rules: tuple[str, ...]


def recorded_masking(session: Session, sha256: str) -> RecordedMasking:
    """The originals and rules recorded on every row that points at the object with this digest.

    Rows that differ only in masked values share the object and each records its own original, so this is a set.
    It spans every such row, whoever uploaded it: the object's bytes are served to any authenticated caller.
    """
    rows = session.execute(
        select(
            CalculationArtifact.original_sha256,
            CalculationArtifact.masking_rule,
            CalculationArtifact.masking_rule_version,
        )
        .where(CalculationArtifact.sha256 == sha256, CalculationArtifact.original_sha256.is_not(None))
        .distinct()
    ).all()
    return RecordedMasking(
        originals=tuple(sorted({original for original, _, _ in rows})),
        rules=tuple(sorted({f"{rule.value}; version={version}" for _, rule, version in rows})),
    )
