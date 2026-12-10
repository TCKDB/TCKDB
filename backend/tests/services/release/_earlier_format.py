"""Freeze a release the way it was frozen before a manifest format gained a block, for the tests that read it back."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session
from tckdb_schemas.fragments.version import VersionRef

from app.db.models.dataset_release import DatasetRelease, ReleaseManifest
from app.services.release import manifest as manifest_module
from app.services.release.manifest import freeze_manifest

DATASET_RELEASE = "tckdb.dataset_release"


def freeze_under_format_three(session: Session, release: DatasetRelease, *, created_by: int) -> ReleaseManifest:
    """Freeze under dataset-release format 3, which holds no ``reference_tier`` block and no column for one.

    The artifacts and the document are rendered as they are now; the format tag is the earlier one, and the stored block
    is cleared past the append-only trigger, as it is on a row frozen before the column existed.
    """
    from pytest import MonkeyPatch

    with MonkeyPatch.context() as patch:
        patch.setattr(manifest_module.versions, "MANIFEST_FORMAT", VersionRef(name=DATASET_RELEASE, version=3))
        manifest = freeze_manifest(session, release, created_by=created_by)
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(
        text("UPDATE release_manifest SET reference_tier_json = NULL WHERE id = :id"), {"id": manifest.id}
    )
    session.execute(text("SET LOCAL session_replication_role = origin"))
    session.expire_all()
    return manifest
