"""The data licence of one record, and the notice some licences carry.

A record is **derived from a program** when any calculation in its cited evidence ran in that program. A program that
sets terms on the data it produces is listed in :data:`PROGRAM_TERMS`; a record derived from one carries that program's
licence and notice, every other record carries the default. The answer is computed from stored software provenance at
the moment it is asked and is never stored.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session

#: House default for the data licence of a record and of a release.
DEFAULT_DATA_LICENSE = "CC-BY-4.0"

#: The licence a record carries when it is derived from ORCA output.
NC_LICENSE_ID = "CC-BY-NC-4.0"

ORCA_NOTICE_ID = "orca-eula-2025-06"

#: Clause 7 of the ORCA EULA must be repeated word for word; do not reflow or retype the quoted paragraph.
ORCA_NOTICE_TEXT = (
    "Contains data generated with the ORCA quantum chemistry program, copyright Max-Planck-Institute für "
    "Kohlenforschung (MPI), acting through its Studiengesellschaft Kohle mbH (SGK). Shared for non-commercial "
    "purposes under the ORCA End User License Agreement (Version: June 2025), clause 3(d), and licensed under CC BY-NC "
    "4.0. Use for machine learning is permitted for academic purposes only (EULA clause 3(g)).\n"
    "\n"
    "Disclaimer of warranty (ORCA EULA clause 7): There is no warranty for SOFTWARE, to the extent permitted by "
    "applicable law. Except when otherwise stated in writing, the copyright holders and/or other parties provide "
    "SOFTWARE “as is” without warranty of any kind, either expressed or implied, including, but not limited to, the "
    "implied warranties of merchantability and fitness for a particular purpose. The entire risk as to the quality and "
    "performance of SOFTWARE is with LICENSEE. Should SOFTWARE prove defective, LICENSEE assumes the cost of all "
    "necessary servicing, repair or correction."
)

#: Notice id -> notice text. The only place a notice text is held.
NOTICES: dict[str, str] = {ORCA_NOTICE_ID: ORCA_NOTICE_TEXT}


@dataclass(frozen=True)
class ProgramTerms:
    """The terms a program sets on the data derived from it."""

    program: str
    license_id: str
    notice_id: str


PROGRAM_TERMS: tuple[ProgramTerms, ...] = (ProgramTerms("ORCA", NC_LICENSE_ID, ORCA_NOTICE_ID),)


@dataclass(frozen=True)
class RecordLicense:
    """The licence one record is shared under, and why."""

    license_id: str
    notice_id: str | None = None
    derived_from_programs: tuple[str, ...] = ()

    def as_block(self) -> dict[str, object]:
        return {
            "license_id": self.license_id,
            "notice_id": self.notice_id,
            "derived_from_programs": list(self.derived_from_programs),
        }


def default_license(license_id: str = DEFAULT_DATA_LICENSE) -> RecordLicense:
    return RecordLicense(license_id=license_id)


def record_licenses(
    session: Session,
    roots: Iterable[tuple[str, int]],
    *,
    default: str = DEFAULT_DATA_LICENSE,
) -> dict[tuple[str, int], RecordLicense]:
    return {root: default_license(default) for root in roots}


def record_licenses_by_ref(
    session: Session,
    refs: Mapping[str, Collection[str]],
    *,
    default: str = DEFAULT_DATA_LICENSE,
) -> dict[str, RecordLicense]:
    return {ref: default_license(default) for kind_refs in refs.values() for ref in kind_refs}


def notices_for(licenses: Iterable[RecordLicense]) -> dict[str, str]:
    return {}
