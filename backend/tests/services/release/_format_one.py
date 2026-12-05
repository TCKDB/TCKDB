"""A frozen release whose manifest names the retired dataset-release format 1, for tests of what refuses it."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.dataset_release import DatasetRelease


def refreeze_as_format_one(session: Session, release: DatasetRelease) -> None:
    """Rewrite the release's stored manifest format to version 1, past the append-only triggers.

    Only the stored tag changes: the artifact bytes and their digests stay as published, which is what a release
    frozen before format 2 holds.
    """
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(
        text("UPDATE release_manifest SET manifest_format_version = 1 WHERE dataset_release_id = :id"),
        {"id": release.id},
    )
    session.execute(text("SET LOCAL session_replication_role = origin"))
    session.expire_all()
