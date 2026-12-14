"""The document formats TCKDB writes and reads, held in one registry keyed by (name, version).

Every document TCKDB serves or stores -- the dataset-release manifest, the recovery archive, the convenience export,
the ML export, the publication deposit -- opens with a ``format`` header: the format's ``name`` beside its integer
``version``, never one string with the version glued on. A reader asks the registry for the pair the document recorded;
a pair the registry does not hold is refused (:class:`~app.versioning.UnknownVersion`), and is never read as the current
format.

A format that a published release cites must stay readable for as long as that release stands, so it is registered as a
further version of its name with ``current=False`` (the release renderer registers one renderer per version). A format no
release cites is replaced, not kept. The dataset release is the one name with earlier versions.
"""

from __future__ import annotations

from typing import Any

from tckdb_schemas.fragments.version import VersionRef

from app.versioning import UnknownVersion, VersionRegistry

DATASET_RELEASE = "tckdb.dataset_release"
ARCHIVE = "tckdb.archive"
EXPORT = "tckdb.export"
ML_EXPORT = "tckdb.ml"
DEPOSIT = "tckdb.deposit"
REVIEW_POLICY = "record_review"

#: ``(name, version)`` -> the :class:`VersionRef` itself, for every format this release can read.
FORMATS: VersionRegistry[VersionRef] = VersionRegistry("document_formats", startup_checked=True)
for _name in (ARCHIVE, DEPOSIT):
    FORMATS.register(_name, 1, VersionRef(name=_name, version=1), current=True)
# Version 2 of the review policy: an approval needs every source the record rests on approved. Version 1 is not kept.
FORMATS.register(REVIEW_POLICY, 2, VersionRef(name=REVIEW_POLICY, version=2), current=True)
# Version 2 of the dataset release: a record's reaction states the seeded family under ``reaction_family`` and the
# family text the depositor typed under ``depositor_supplied``, and a network's record states its ``surface_key``.
# Version 3: each record line states the ``license`` it ships under, and the ``rights`` block counts records per
# licence and holds each notice text once.
# Version 4: reference-tier records are not candidates; the document counts them under ``reference_tier``.
# Version 5: each selected record line states ``review.rests_on``. Versions 2 to 4 stay readable for the releases frozen
# under them.
FORMATS.register(DATASET_RELEASE, 2, VersionRef(name=DATASET_RELEASE, version=2), current=False)
FORMATS.register(DATASET_RELEASE, 3, VersionRef(name=DATASET_RELEASE, version=3), current=False)
FORMATS.register(DATASET_RELEASE, 4, VersionRef(name=DATASET_RELEASE, version=4), current=False)
FORMATS.register(DATASET_RELEASE, 5, VersionRef(name=DATASET_RELEASE, version=5), current=True)
# Version 2 of the export and the ML export: no export picks a record any more. The native export lists every
# qualifying record (its manifest says ``records``, not ``collapse`` / ``selection_policy``), and the ML species export
# carries ``thermos``, a list, where version 1 carried the one thermo it had picked. Pre-release, so version 1 is not kept.
# Version 3: a reaction record carries no ``reversible``; each kinetics record states its own.
# Version 4: each record states the ``license`` it is shared under, and the document holds the notice text of any
# licence that cites one. Earlier versions are not kept.
# Version 5 of the export: a mechanism package's manifest maps each record ref to its licence identifier.
# Version 6 of the export and 5 of the ML export: a reference-tier record is left out and counted under ``reference_tier``;
# a mechanism manifest lists the ones it includes under ``reference_records``.
# Version 7 of the export and 6 of the ML export: each kinetics record states its ``representation_role``; the ML export
# leaves additive components out of ``kinetics`` and counts them.
FORMATS.register(EXPORT, 7, VersionRef(name=EXPORT, version=7), current=True)
FORMATS.register(ML_EXPORT, 6, VersionRef(name=ML_EXPORT, version=6), current=True)
FORMATS.validate()


def current_header(name: str) -> dict[str, Any]:
    """The ``format`` header a new document of *name* carries: its name and the current integer version."""
    ref = FORMATS.current(name)
    return {"name": ref.name, "version": ref.version}


def header_of(ref: VersionRef) -> dict[str, Any]:
    """A ``format`` header for an explicit ref (a stored one, for a renderer that reproduces an older document)."""
    return {"name": ref.name, "version": ref.version}


def reads_as(header: Any, name: str) -> VersionRef | None:
    """The registered ref *header* names, or ``None`` when it is not a well-formed header of *name* this release reads.

    A header that is not an object, names another format, carries a version that is not exactly an integer, or names a
    version the registry does not hold, is not read.
    """
    if not isinstance(header, dict) or header.get("name") != name or type(header.get("version")) is not int:
        return None
    try:
        FORMATS.get(name, header["version"])
    except UnknownVersion:
        return None
    return VersionRef(name=name, version=header["version"])
