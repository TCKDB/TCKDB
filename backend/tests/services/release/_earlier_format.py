"""Freeze a release the way it was frozen under an earlier manifest format, for the tests that read it back."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session
from tckdb_schemas.fragments.version import VersionRef

from app.db.models.dataset_release import DatasetRelease, ReleaseManifest
from app.services.release import artifacts as artifacts_module
from app.services.release import manifest as manifest_module
from app.services.release.manifest import freeze_manifest
from app.services.release.records import SubjectCandidates

DATASET_RELEASE = "tckdb.dataset_release"


def freeze_under_format_three(session: Session, release: DatasetRelease, *, created_by: int) -> ReleaseManifest:
    """Freeze under dataset-release format 3, which holds no ``reference_tier`` block and no column for one.

    The artifacts are rendered under the candidate rule of that format: every record a subject owns is a candidate,
    reference tier or not. The format tag is the earlier one, and the stored block is cleared past the append-only
    trigger, as it is on a row frozen before the column existed.
    """
    from pytest import MonkeyPatch

    real_candidates = artifacts_module.candidate_ids_for_subjects

    def every_owned_record_is_a_candidate(*args, **kwargs) -> SubjectCandidates:
        grouped = real_candidates(*args, **kwargs)
        merged: dict[int, list[int]] = {}
        for by_subject in (grouped.scientific, grouped.reference):
            for subject_id, ids in by_subject.items():
                merged.setdefault(subject_id, []).extend(ids)
        return SubjectCandidates({k: sorted(v) for k, v in merged.items()}, {})

    with MonkeyPatch.context() as patch:
        patch.setattr(artifacts_module, "candidate_ids_for_subjects", every_owned_record_is_a_candidate)
        patch.setattr(artifacts_module, "reference_tier_ids", lambda *args, **kwargs: set())
        patch.setattr(manifest_module.versions, "MANIFEST_FORMAT", VersionRef(name=DATASET_RELEASE, version=3))
        manifest = freeze_manifest(session, release, created_by=created_by)
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(
        text("UPDATE release_manifest SET reference_tier_json = NULL WHERE id = :id"), {"id": manifest.id}
    )
    session.execute(text("SET LOCAL session_replication_role = origin"))
    session.expire_all()
    return manifest


def freeze_under_format_four(session: Session, release: DatasetRelease, *, created_by: int) -> ReleaseManifest:
    """Freeze under dataset-release format 4, whose selected record lines state no ``review.rests_on``."""
    from pytest import MonkeyPatch

    with MonkeyPatch.context() as patch:
        patch.setattr(artifacts_module, "selected_rests_on", lambda *args, **kwargs: {})
        patch.setattr(manifest_module.versions, "MANIFEST_FORMAT", VersionRef(name=DATASET_RELEASE, version=4))
        return freeze_manifest(session, release, created_by=created_by)
