"""How much room is left, measured before a write is refused.

WHY THIS FILE EXISTS
    TCKDB learned its object store was full by *being refused*. Nothing
    warned while it was getting full, so the first notice was a depositor's
    failed upload. This is the before-the-fact half. A headroom number that
    is too large produces a green ``/status`` and no warning, which is
    indistinguishable from a store with plenty of room, so the tests here
    are about the ways the number can be wrong while still looking
    plausible.

WHAT IS AND IS NOT FAKED
    Only a SeaweedFS store answers a capacity question, so its probe is
    faked and what is tested is the arithmetic: which arm wins, what
    happens when the store says nothing, and that "said nothing" never
    becomes "said zero". A store with no ``S3_SEAWEEDFS_MASTER_URL`` is
    asked nothing at all.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import urllib.request

import pytest

from app.services import artifact_storage
from app.services import artifact_storage_headroom as headroom
from app.services import artifact_storage_seaweedfs as seaweedfs

BUCKET = "tckdb-artifacts-test"
CEILING = artifact_storage.MAX_ARTIFACT_BYTES
MASTER = "http://seaweedfs:9333"
_MIB = 1024**2


def _headroom(**kwargs):
    return headroom.current_headroom(bucket=BUCKET, **kwargs)


def _seaweed(disk: int, slots: int) -> seaweedfs.SeaweedCapacity:
    return seaweedfs.SeaweedCapacity(
        disk_free_bytes=disk,
        disk_room_bytes=disk,
        below_min_free=False,
        slot_room_bytes=slots,
        volume_size_limit_bytes=64 * _MIB,
        free_slots=0,
        max_slots=3,
    )


def _answers(monkeypatch, capacity) -> None:
    monkeypatch.setattr(seaweedfs, "report_capacity", lambda **_kw: capacity)


def test_there_is_no_admin_api_probe_module() -> None:
    """The only capacity sources are the SeaweedFS master and volume server."""
    assert importlib.util.find_spec("app.services.artifact_storage_admin") is None


def test_an_unconfigured_store_is_asked_nothing(monkeypatch) -> None:
    """No master URL, no network call and no opinion.

    S3 has no capacity query, so a store TCKDB cannot ask is never guessed
    at: ``None``, not a ``Headroom`` of zero, which would warn forever on
    every deployment that is not SeaweedFS.
    """

    # Recorded rather than raised: the probe swallows every exception, so an
    # assertion error inside it would let a regression pass unseen.
    network: list[str] = []

    def _record(*_a, **_kw):
        network.append("request")

    monkeypatch.setattr(urllib.request, "urlopen", _record)
    monkeypatch.setattr(seaweedfs, "report_capacity", _record)
    assert _headroom() is None
    assert _headroom(seaweedfs_master_url="") is None
    assert network == []


def test_the_report_carries_only_what_seaweedfs_can_say(monkeypatch) -> None:
    _answers(monkeypatch, _seaweed(7 * _MIB, 9 * _MIB))
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert {f.name for f in dataclasses.fields(report)} == {
        "bytes",
        "source",
        "measured_at",
        "free_bytes",
        "volume_slot_bytes",
    }
    assert report.source in {"free_space", "volume_slots"}


def test_seaweedfs_slots_are_an_arm_of_their_own(monkeypatch) -> None:
    """On 4.47: refused with 63.6 MiB of disk free and no slot room.
    As one number, "free space" would have read 63.6 MiB and not warned."""
    _answers(monkeypatch, _seaweed(66_736_128, 0))
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert report.bytes == 0
    assert report.source == "volume_slots"
    assert report.free_bytes == 66_736_128
    assert report.volume_slot_bytes == 0
    assert report.is_low


def test_seaweedfs_disk_is_the_free_space_arm(monkeypatch) -> None:
    _answers(monkeypatch, _seaweed(3_833_856, 7 * 64 * _MIB))
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert report.source == "free_space"
    assert report.bytes == 3_833_856


def test_seaweedfs_with_no_opinion_is_no_opinion(monkeypatch) -> None:
    _answers(monkeypatch, None)
    assert _headroom(seaweedfs_master_url=MASTER) is None


@pytest.mark.parametrize(
    "free,low",
    [
        (CEILING - 1, True),
        (CEILING, False),
        (CEILING + 1, False),
    ],
)
def test_the_predicate_is_the_largest_artifact_tckdb_accepts(
    monkeypatch, free, low
) -> None:
    """``headroom < MAX_ARTIFACT_BYTES``, on the boundary.

    Not a percentage. "80 % full" invites an operator to read a store as
    safe when the next maximum-size write will fail; this says exactly that the
    store can or cannot take one more artifact of the maximum size the
    upload path will accept.
    """
    _answers(monkeypatch, _seaweed(free, free + 10 * _MIB))
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert report.is_low is low


def test_a_probe_that_raises_does_not_take_status_with_it(monkeypatch) -> None:
    """The probe promises never to raise. This is what happens if it lies.

    ``/status`` exists to answer while things are broken, so the capacity
    warning is the last thing that may turn it into a 500.
    """

    def _explode(**_kw):
        raise RuntimeError("the probe grew a new failure mode")

    monkeypatch.setattr(seaweedfs, "report_capacity", _explode)
    assert _headroom(seaweedfs_master_url=MASTER) is None


def test_below_seaweedfs_minimum_free_the_warning_names_disk_not_slots(monkeypatch) -> None:
    """On 4.47 (fixture ``below_min_free``): at 0.77 % free every
    volume goes read-only and the master's slot count collapses to 0 free.
    The slot arm must not take the blame; "add slots" would do nothing."""
    _answers(
        monkeypatch,
        seaweedfs.SeaweedCapacity(
            disk_free_bytes=8_265_728,
            disk_room_bytes=0,
            below_min_free=True,
            slot_room_bytes=0,
            volume_size_limit_bytes=64 * _MIB,
            free_slots=0,
            max_slots=16,
        ),
    )
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert report.source == "free_space"
    assert report.bytes == 0
    assert report.volume_slot_bytes is None


def test_seaweedfs_usable_disk_excludes_the_minimum_free(monkeypatch) -> None:
    """On 500 GB writes stop at 5 GB free, so 5.04 GB "free" is 40 MB of
    usable room: below the artifact ceiling, so the warning fires.
    Reading raw free space, it would not fire until writes had stopped."""
    _answers(
        monkeypatch,
        seaweedfs.SeaweedCapacity(
            disk_free_bytes=5_040_000_000,
            disk_room_bytes=40_000_000,
            below_min_free=False,
            slot_room_bytes=400 * 1024 * _MIB,
            volume_size_limit_bytes=1024 * _MIB,
            free_slots=400,
            max_slots=466,
        ),
    )
    report = _headroom(seaweedfs_master_url=MASTER)
    assert report is not None
    assert report.source == "free_space"
    assert report.bytes == 40_000_000
    assert report.is_low
