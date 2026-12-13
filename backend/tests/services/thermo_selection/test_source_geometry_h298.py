"""A thermo source is judged on the optimization it ran on, and a withheld optimization is not read."""

from __future__ import annotations

import pytest

from app.db.models.calculation import CalculationDependency, CalculationGeometryValidation
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    RecordReviewStatus,
    SubmissionRecordType,
    ThermoCalculationRole,
    ValidationStatus,
)
from app.services.scientific_read.profile import (
    ProfileRecommendation,
    ReadProfile,
    ResolvedReadProfile,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.selection_kernel.evidence_view import evidence_subject
from app.services.thermo_selection.loader import unavailable_evidence
from app.services.trust import EvidenceOutcome, evaluate_loaded_thermo
from tests.services.scientific_read._factories import attach_thermo_source_calculation, make_calculation, set_review
from tests.services.thermo_selection._support import make_thermo, species_entry_for

PRESENT = "geometry_validation_present_for_source_calculations"
NOT_FAILED = "geometry_validation_not_failed_for_source_calculations"


def _thermo_on_an_opt(db_session, *, validation: ValidationStatus | None):
    """A computed thermo whose freq source ran on an opt that carries ``validation`` (``None``: no row)."""
    entry = species_entry_for(db_session, "Methane")
    thermo = make_thermo(db_session, entry)
    opt = make_calculation(db_session, type=CalculationType.opt, species_entry_id=entry.id)
    freq = make_calculation(db_session, type=CalculationType.freq, species_entry_id=entry.id)
    db_session.add(
        CalculationDependency(
            parent_calculation_id=opt.id,
            child_calculation_id=freq.id,
            dependency_role=CalculationDependencyRole.freq_on,
        )
    )
    if validation is not None:
        db_session.add(
            CalculationGeometryValidation(
                calculation_id=opt.id, species_smiles="C", is_isomorphic=True, validation_status=validation
            )
        )
    attach_thermo_source_calculation(db_session, thermo=thermo, calculation=freq, role=ThermoCalculationRole.freq)
    db_session.flush()
    db_session.refresh(thermo)
    return thermo, opt


def _curated():
    return set_current_read_profile(
        ResolvedReadProfile(profile=ReadProfile.curated, recommendation=ProfileRecommendation.approved_floor_only)
    )


def _withheld_view(db_session, thermo, opt, status):
    set_review(db_session, record_type=SubmissionRecordType.calculation, record_id=opt.id, status=status)
    token = _curated()
    try:
        unavailable = unavailable_evidence(db_session, [thermo])
        assert opt.public_ref in unavailable
        return evaluate_loaded_thermo(evidence_subject(thermo, unavailable))
    finally:
        reset_current_read_profile(token)


@pytest.mark.parametrize("status", [RecordReviewStatus.rejected, RecordReviewStatus.deprecated])
def test_a_source_on_a_withheld_opt_is_not_judged_on_it_under_curated(db_session, status):
    """Kills: ``unavailable_evidence`` leaving out the parents a source rests on."""
    thermo, opt = _thermo_on_an_opt(db_session, validation=ValidationStatus.fail)
    shown = evaluate_loaded_thermo(thermo)  # non-vacuous: nothing is withheld
    assert (shown.checks[PRESENT], shown.checks[NOT_FAILED]) == (EvidenceOutcome.passed, EvidenceOutcome.warning)

    withheld = _withheld_view(db_session, thermo, opt, status)
    assert (withheld.checks[PRESENT], withheld.checks[NOT_FAILED]) == (
        EvidenceOutcome.missing,
        EvidenceOutcome.not_applicable,
    )


@pytest.mark.parametrize("status", [RecordReviewStatus.rejected, RecordReviewStatus.deprecated])
def test_withholding_an_unvalidated_opt_does_not_raise_the_score(db_session, status):
    """Kills: a withheld parent turning a missing geometry check into not_applicable."""
    thermo, opt = _thermo_on_an_opt(db_session, validation=None)
    shown = evaluate_loaded_thermo(thermo)
    withheld = _withheld_view(db_session, thermo, opt, status)
    assert shown.checks[PRESENT] is EvidenceOutcome.missing
    assert withheld.checks[PRESENT] is EvidenceOutcome.missing
    assert withheld.evidence_completeness <= shown.evidence_completeness
