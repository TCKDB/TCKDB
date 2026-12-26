"""How many artifact bytes an account stores, from the database alone.

Both artifact tables are read, only the rows the account uploaded. An object's key is its ``(sha256, encoding)``:

- ``raw_bytes`` counts each distinct ``sha256`` once, at its uncompressed size;
- ``stored_bytes`` counts each distinct ``(sha256, encoding)`` once, at the size of that object.

A kinetics file is always held uncompressed. Rows with no uploader count for nobody.
"""

from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session

from app.db.models.calculation import CalculationArtifact
from app.db.models.common import ArtifactStorageEncoding
from app.db.models.kinetics import KineticsArtifact


class ArtifactUsage(NamedTuple):
    raw_bytes: int
    stored_bytes: int


def artifact_usage_for_user(session: Session, user_id: int) -> ArtifactUsage:
    """The account's artifact bytes, raw and as held in the object store; zero when it has none."""
    rows = union_all(
        select(
            CalculationArtifact.sha256,
            CalculationArtifact.storage_encoding.label("encoding"),
            CalculationArtifact.bytes.label("raw"),
            # NULL while the object is uncompressed.
            func.coalesce(CalculationArtifact.stored_bytes, CalculationArtifact.bytes).label("stored"),
        ).where(CalculationArtifact.created_by == user_id),
        select(
            KineticsArtifact.sha256,
            literal(ArtifactStorageEncoding.identity, CalculationArtifact.storage_encoding.type),
            KineticsArtifact.bytes,
            KineticsArtifact.bytes,
        ).where(KineticsArtifact.created_by == user_id),
    ).subquery()
    objects = (
        select(rows.c.sha256, func.max(rows.c.raw).label("raw"), func.max(rows.c.stored).label("stored"))
        .group_by(rows.c.sha256, rows.c.encoding)
        .subquery()
    )
    contents = (
        select(func.max(objects.c.raw).label("raw"), func.sum(objects.c.stored).label("stored"))
        .group_by(objects.c.sha256)
        .subquery()
    )
    totals = select(
        func.coalesce(func.sum(contents.c.raw), 0),
        func.coalesce(func.sum(contents.c.stored), 0),
    )
    raw, stored = session.execute(totals).one()
    # PostgreSQL sums a bigint to numeric.
    return ArtifactUsage(int(raw), int(stored))
