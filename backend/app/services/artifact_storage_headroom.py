"""How much room is left, asked *before* a write is refused.

The gap this closes
-------------------
TCKDB learns its object store is full by **being refused**, and that
observation is durable (:mod:`app.services.artifact_storage_capacity`).
Nothing warned while the store was *getting* full, so the first notice an
operator got was a depositor's failed upload. This module is the
before-the-fact half: a number, its source, and when it was measured,
computed on each ``/status`` poll.

What it reports, and what it deliberately does not
--------------------------------------------------
**It reports headroom in bytes, not a percentage.** "80 % full" invites an
operator to read a store as safe when the next largest write will fail. The
predicate here is instead::

    headroom < MAX_ARTIFACT_BYTES

-- *the store no longer has room for the largest artifact TCKDB will
accept*. That is a statement about the next real upload rather than about
a ratio, and it is the same ceiling the upload path enforces, so the
warning and the refusal are talking about the same object.

Two arms, either of which may have no opinion
---------------------------------------------
S3 has no capacity query, so the only source is a SeaweedFS store named by
``S3_SEAWEEDFS_MASTER_URL``
(:func:`app.services.artifact_storage_seaweedfs.report_capacity`).
``headroom = min(arms)`` over the arms that answered:

``free_space``
    The usable disk on the SeaweedFS volume server, less the 1 % that
    ``weed mini`` keeps free, since writes stop there.
``volume_slots``
    Room left in the store's volume slots. Measured on 4.47, a store ran
    out of slots with 63 MiB of disk still free, so the slot arm is its own
    arm with its own remedy ("more volume slots", not "free disk") rather
    than folded into free space.

If neither arm has an opinion (AWS S3, any store with no master URL
configured, a timeout) this returns ``None`` without making a request and
``/status`` says nothing. Never raises: a probe that could turn a healthy
deployment red would be a worse bug than the silence it was added to fix.

Cost, and where it is paid
--------------------------
There is no scheduler in this backend, so this runs inline in the
``/status`` request thread. It is two small HTTP reads against the
SeaweedFS master and volume server, not cached: free space is the number
that actually moves.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from app.services import artifact_storage, artifact_storage_seaweedfs

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Headroom:
    """Bytes of room left, and where the number came from.

    ``source`` names the arm that produced the minimum, so an operator
    reading the warning knows whether to free disk or to add volume slots:
    two different actions, and the whole reason a single "full" boolean was
    not enough.
    """

    #: The minimum across the arms that had an opinion. May be negative
    #: rather than clamped to zero, which would read as "exactly no room"
    #: and hide how far past the line it is.
    bytes: int
    #: ``"free_space"`` or ``"volume_slots"``.
    source: str
    #: When the arms were combined, UTC.
    measured_at: datetime
    #: Per-arm detail. ``None`` means that arm had no opinion.
    free_bytes: Optional[int]
    #: Room left in volume slots for the bucket. ``None`` when the store
    #: did not answer, or when the disk is below its minimum free space and
    #: the slot count says nothing about slots.
    volume_slot_bytes: Optional[int]

    @property
    def is_low(self) -> bool:
        """No room left for the largest artifact TCKDB will accept."""
        return self.bytes < artifact_storage.MAX_ARTIFACT_BYTES


def current_headroom(
    *,
    bucket: str,
    seaweedfs_master_url: str = "",
    now: Optional[Callable[[], datetime]] = None,
) -> Optional[Headroom]:
    """The smallest headroom any arm can vouch for, or ``None``.

    ``None`` means *no opinion*: no arm answered. It is not "there is
    room" and must never be rendered as one.

    Never raises. Every failure inside is a missing arm, and a missing arm
    is silence rather than a guess.
    """
    if not seaweedfs_master_url:
        return None
    now = now or (lambda: datetime.now(timezone.utc))

    try:
        seaweed = artifact_storage_seaweedfs.report_capacity(
            master_url=seaweedfs_master_url, bucket=bucket
        )
    except Exception as exc:  # pragma: no cover - defensive
        # The probe promises never to raise. If it ever breaks that promise
        # it must not take /status with it.
        logger.warning("headroom probe failed (%r); no headroom opinion", exc)
        return None
    if seaweed is None:
        return None

    # Usable disk: free less weed mini's 1 % minimum, below which every
    # write is refused. Measured on 4.47; see the SeaweedFS module.
    free_bytes = seaweed.disk_room_bytes
    # Below that minimum the master's slot count collapses to the volumes in
    # use, so the slot arm would read 0 and take the blame for a disk
    # problem. Leave it out; disk answers alone.
    slot_bytes = None if seaweed.below_min_free else seaweed.slot_room_bytes

    arms: list[tuple[str, int]] = [("free_space", free_bytes)]
    if slot_bytes is not None:
        arms.append(("volume_slots", slot_bytes))

    # ``min`` on the value, ties resolved by the order above: free space
    # precedes volume slots because with no disk left, more slots would not
    # help.
    source, value = min(arms, key=lambda arm: arm[1])
    return Headroom(
        bytes=value,
        source=source,
        measured_at=now(),
        free_bytes=free_bytes,
        volume_slot_bytes=slot_bytes,
    )


__all__ = ["Headroom", "current_headroom"]
