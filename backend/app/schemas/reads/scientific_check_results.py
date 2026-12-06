"""The result of a single-record scientific check, as the review queue states it.

``SCIENTIFIC_CHECK_MESSAGES`` holds, for each result code, the sentence a read shows. The sentence is TCKDB's,
written for the code; neither the stored findings nor any depositor text reaches it.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models.common import ScientificCheckOutcome

SCIENTIFIC_CHECK_MESSAGES: dict[str, str] = {
    "wide_basin": (
        "The optimised structures of this conformer group are linked end to end, but not all of them are within "
        "the matching tolerance of each other."
    ),
    "all_defining_members_within_tolerance": (
        "No two defining structures of this conformer group are further apart than the matching tolerance,"
        " so it is not wide."
    ),
    "no_defining_member_not_judged": (
        "This conformer group has no fully optimised structure, so its basin shape was not judged."
    ),
    "geometry_declares_isotope_entry_is_protium": (
        "A geometry of this species entry's calculations declares a non-standard isotope, but the entry declares "
        "none."
    ),
    "no_geometry_not_judged": (
        "This species entry has no calculation geometry, so its isotope identity was not judged."
    ),
    "no_conflict_found": (
        "No geometry of this species entry's calculations declares an isotope the entry does not."
    ),
    "entry_declares_isotopes_not_judged": (
        "This species entry declares isotopes of its own, so its geometries were not compared with it."
    ),
    "gibbs_point_identity_broken": (
        "A stored Gibbs energy of this thermo record differs from the enthalpy minus temperature times the entropy "
        "stored in the same row by more than floating-point rounding."
    ),
    "gibbs_point_identity_holds": (
        "Every stored Gibbs energy of this thermo record equals the enthalpy minus temperature times the entropy "
        "stored in the same row, to floating-point precision."
    ),
    "gibbs_point_identity_not_assessable": (
        "Not every Gibbs energy of this thermo record could be compared with the enthalpy and entropy stored in "
        "the same row, and none differs, so the identity was not judged."
    ),
    "no_stored_gibbs_values": "This thermo record stores no Gibbs energy, so there was nothing to compare.",
    "check_engine_unavailable": "The check could not run because the engine it needs is not available on this server.",
    "check_refused_input": "The check could not run because it refused this record's stored values.",
    "check_failed": "The check could not run because it failed on this record.",
    "never_run": "The check has not run on this record yet.",
}

_UNDESCRIBED = "The check stored a result this server has no description for."


class ScientificCheckResultRead(BaseModel):
    """The latest result of one scientific check on one record."""

    check: str = Field(description="The check's name, as the scientific check register names its runner.")
    outcome: ScientificCheckOutcome = Field(
        description=(
            "passed: the check judged the record and found nothing. finding: it found a disagreement. "
            "not_judged: the record is outside what the check judges, which is never agreement. "
            "not_run: the check did not run or has not run yet; the code says which."
        )
    )
    code: str = Field(description="The machine-readable reason for the outcome. Match on this, never on message.")
    message: str = Field(description="TCKDB's sentence for the code.")
    checked_at: datetime | None = Field(
        default=None, description="When the check ran. Null when it has not run on this record."
    )


def check_result_read(check: str, outcome: ScientificCheckOutcome, code: str, checked_at: datetime | None):
    """The read of a stored result, with the sentence of its code."""
    return ScientificCheckResultRead(
        check=check,
        outcome=outcome,
        code=code,
        message=SCIENTIFIC_CHECK_MESSAGES.get(code, _UNDESCRIBED),
        checked_at=checked_at,
    )


def never_run_read(check: str) -> ScientificCheckResultRead:
    """The read for an applicable check that has no stored result."""
    return check_result_read(check, ScientificCheckOutcome.not_run, "never_run", None)


__all__ = [
    "SCIENTIFIC_CHECK_MESSAGES",
    "ScientificCheckResultRead",
    "check_result_read",
    "never_run_read",
]
