"""The result of a single-record scientific check, as the review queue states it.

``SCIENTIFIC_CHECK_MESSAGES`` holds, for each result code, the sentence a read shows. The sentence is TCKDB's,
written for the code; no depositor text reaches it. A check that stores figures (the outlier comparisons) may be shown
with a sentence built in code from those figures instead, passed as ``message``.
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
    "h298_differs_from_other_calculations": (
        "This record's computed formation enthalpy differs from the other calculation-backed values of its species "
        "entry by more than the tolerance for their method groups."
    ),
    "h298_within_tolerance_of_other_calculations": (
        "This record's computed formation enthalpy is within the tolerance for their method groups of the other "
        "calculation-backed values of its species entry."
    ),
    "no_other_calculation_backed_h298": (
        "This species entry has no other calculation-backed formation enthalpy with the same stated reference and "
        "target, so there was nothing to compare with."
    ),
    "record_not_calculation_backed_not_judged": (
        "This record is not a computed value backed by calculations, so it was not compared with other records."
    ),
    "record_without_h298_not_judged": "This thermo record stores no formation enthalpy at 298.15 K, so it was not compared.",
    "enthalpy_reference_not_stated_not_judged": (
        "This thermo record does not state what its enthalpy is referenced to, so it was not compared."
    ),
    "thermodynamic_target_not_stated_not_judged": (
        "This thermo record does not state the thermodynamic target of its values, so it was not compared."
    ),
    "formation_0k_and_298k_disagree": (
        "This thermo record's formation enthalpy at 0 K and at 298.15 K do not agree with the thermal enthalpy "
        "increments of its species and of its elements by more than the tolerance."
    ),
    "formation_0k_and_298k_agree": (
        "This thermo record's formation enthalpy at 0 K and at 298.15 K agree, within the tolerance, with the "
        "thermal enthalpy increments of its species and of its elements."
    ),
    "formation_298k_absent_not_judged": (
        "This thermo record stores no formation enthalpy at 298.15 K, so its two formation enthalpies were not "
        "compared."
    ),
    "formation_0k_absent_not_judged": (
        "This thermo record stores no formation enthalpy at 0 K, so its two formation enthalpies were not compared."
    ),
    "species_out_of_scope_not_judged": (
        "This thermo record's species is charged, isotope-labelled or unreadable, so its two formation enthalpies "
        "were not compared."
    ),
    "phase_not_gas_not_judged": (
        "This thermo record is not stated as gas phase, so its two formation enthalpies were not compared."
    ),
    "element_outside_reference_table_not_judged": (
        "This thermo record's species contains an element with no stored reference-state increment, so its two "
        "formation enthalpies were not compared."
    ),
    "statmech_not_cited_not_judged": (
        "This thermo record cites no statmech record to give its species' thermal enthalpy increment, so its two "
        "formation enthalpies were not compared."
    ),
    "statmech_increment_unavailable_not_judged": (
        "The statmech record this thermo record cites cannot give its species' thermal enthalpy increment, so its "
        "two formation enthalpies were not compared."
    ),
    "rate_differs_from_other_calculations": (
        "This record's computed rate coefficient differs from the median of the other calculation-backed rates of its "
        "reaction entry by more than the allowed factor."
    ),
    "rate_within_factor_of_other_calculations": (
        "This record's computed rate coefficient is within the allowed factor of the median of the other "
        "calculation-backed rates of its reaction entry."
    ),
    "no_other_comparable_rate": (
        "This reaction entry has no other calculation-backed rate with the same direction, reaction order and "
        "pressure, so there was nothing to compare with."
    ),
    "no_shared_temperature": (
        "No other calculation-backed rate of this reaction entry covers a comparison temperature that this record "
        "covers, so nothing was compared."
    ),
    "rate_not_evaluable_not_judged": (
        "This record's rate could not be evaluated from what it stores, so it was not compared."
    ),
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
    message: str = Field(description="TCKDB's sentence for the code and, where the check stores figures, those figures.")
    checked_at: datetime | None = Field(
        default=None, description="When the check ran. Null when it has not run on this record."
    )


def check_result_read(
    check: str,
    outcome: ScientificCheckOutcome,
    code: str,
    checked_at: datetime | None,
    message: str | None = None,
):
    """The read of a stored result, with the sentence of its code, or ``message`` when the check built one."""
    return ScientificCheckResultRead(
        check=check,
        outcome=outcome,
        code=code,
        message=message or SCIENTIFIC_CHECK_MESSAGES.get(code, _UNDESCRIBED),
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
