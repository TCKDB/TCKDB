"""Service-layer tests for get_reaction_kinetics."""

from __future__ import annotations

import pytest

from app.api.errors import NotFoundError, RecordReviewConflict
from app.db.models.app_user import AppUser
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    KineticsCalculationRole,
    KineticsDegeneracyConvention,
    KineticsModelKind,
    PressureContext,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import (
    KineticsInterpretationAssignment,
    KineticsSourceCalculation,
    KineticsTunnelingApplication,
)
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.services.record_review import ensure_record_review, set_record_review_status
from app.services.scientific_read.kinetics import get_reaction_kinetics
from app.services.scientific_read.transition_states import (
    _build_entry_evidence_summary,
)
from tests.services.scientific_read._factories import (
    _ensure_reviewer,
    attach_artifact,
    attach_dependency,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_lot,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
    set_review,
    unbacked,
)

make_kinetics = unbacked(make_kinetics)
make_statmech = unbacked(make_statmech)


def _link(db_session, *, kinetics, calculation, role):
    db_session.add(
        KineticsSourceCalculation(
            kinetics_id=kinetics.id,
            calculation_id=calculation.id,
            role=role,
        )
    )
    db_session.flush()


def _setup_entry(db_session):
    """Create a reaction entry with one reactant, one product, no kinetics yet."""
    rs = make_species(db_session, smiles="A", inchi_key=next_inchi_key("KA"))
    ps = make_species(db_session, smiles="B", inchi_key=next_inchi_key("KB"))
    chem = make_chem_reaction(db_session, reactants=[rs], products=[ps])
    return make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, rs)],
        product_entries=[make_species_entry(db_session, ps)],
    )


# ---------------------------------------------------------------------------
# Path scope + 404
# ---------------------------------------------------------------------------


def test_unknown_reaction_entry_id_raises_not_found(db_session):
    with pytest.raises(NotFoundError, match="reaction_entry not found"):
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=999_999,
            request=KineticsReadRequest(),
        )


def test_empty_kinetics_returns_200_empty_records(db_session):
    entry = _setup_entry(db_session)
    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(),
    )
    assert response.records == []
    assert response.pagination.total == 0
    assert response.reaction_entry_id == entry.id


def test_interpretations_include_exact_role_and_tunneling_evidence(db_session):
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    participant = entry.structure_participants[0]
    statmech = make_statmech(db_session, species_entry=participant.species_entry)
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=entry)
    )
    db_session.add_all(
        [
            KineticsInterpretationAssignment(
                kinetics_id=kinetics.id,
                subject_key="reactant:1",
                role="reactant",
                statmech_id=statmech.id,
                ensemble_policy="lowest_energy_conformer",
                standard_state_convention="ideal_gas_1_bar",
                degeneracy_interpretation="reaction_path_degeneracy",
            ),
            KineticsTunnelingApplication(
                kinetics_id=kinetics.id,
                model="wigner",
                transition_state_entry_id=ts_entry.id,
                imaginary_frequency_cm1=-1234.5,
            ),
        ]
    )
    db_session.flush()

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest(include=["interpretations"])
    )

    record = response.records[0]
    assert record.interpretation_assignments is not None
    assert record.interpretation_assignments[0].subject_key == "reactant:1"
    assert record.interpretation_assignments[0].statmech_ref == statmech.public_ref
    assert record.tunneling_application is not None
    assert record.tunneling_application.model == "wigner"
    assert record.tunneling_application.transition_state_entry_ref == ts_entry.public_ref


def test_sct_tunneling_evidence_is_returned_not_silently_dropped(db_session):
    """Both artifacts on a tunneling row need their own aliased join.

    Joining only ``result_artifact_id`` left every SCT path-integral field
    permanently null on reads even though the write path had persisted the id.
    """
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=entry)
    )
    result_calc = make_calculation(db_session, transition_state_entry_id=ts_entry.id)
    sct_calc = make_calculation(db_session, transition_state_entry_id=ts_entry.id)
    source_calc = make_calculation(db_session, transition_state_entry_id=ts_entry.id)
    result_artifact = attach_artifact(
        db_session, calculation=result_calc, sha256="a" * 64, uri="s3://bucket/result.log"
    )
    sct_artifact = attach_artifact(
        db_session, calculation=sct_calc, sha256="b" * 64, uri="s3://bucket/sct.dat"
    )
    db_session.add(
        KineticsTunnelingApplication(
            kinetics_id=kinetics.id,
            model="sct",
            transition_state_entry_id=ts_entry.id,
            source_calculation_id=source_calc.id,
            imaginary_frequency_cm1=-1234.5,
            result_artifact_id=result_artifact.id,
            sct_path_integral_artifact_id=sct_artifact.id,
        )
    )
    db_session.flush()

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest(include=["interpretations"])
    )
    block = response.records[0].tunneling_application
    assert block is not None
    assert block.result_artifact_calculation_ref == result_calc.public_ref
    assert block.result_artifact_sha256 == result_artifact.sha256
    assert block.sct_path_integral_artifact_calculation_ref == sct_calc.public_ref
    assert block.sct_path_integral_artifact_sha256 == sct_artifact.sha256
    # And the barriers/energies it returns name the calculation they came from.
    assert block.source_calculation_ref == source_calc.public_ref


# ---------------------------------------------------------------------------
# Temperature coverage reporting (does not order; review status, then newest)
# ---------------------------------------------------------------------------


def test_temperature_coverage_metadata_returned(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(
        db_session,
        reaction_entry=entry,
        tmin_k=300.0,
        tmax_k=1500.0,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(coverage_temperature_min_k=300.0, coverage_temperature_max_k=2000.0),
    )

    cov = response.records[0].temperature_coverage
    assert cov is not None
    assert cov.requested_min_k == 300.0
    assert cov.requested_max_k == 2000.0
    assert cov.record_min_k == 300.0
    assert cov.record_max_k == 1500.0
    assert cov.covers_requested_range is False
    assert cov.extrapolation_distance_k == 500.0


def test_coverage_is_reported_but_does_not_order_full_vs_partial(db_session):
    """Under the review-status-then-newest rule, temperature
    coverage is displayed on each record but does not rank them. The fully
    covering record is OLDER, so the old coverage-first order would have put
    it first; the newer partial record now leads."""
    from datetime import datetime, timedelta, timezone

    entry = _setup_entry(db_session)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    k_full = make_kinetics(
        db_session, reaction_entry=entry, tmin_k=300.0, tmax_k=2500.0
    )
    k_full.created_at = t0 - timedelta(days=5)
    k_partial = make_kinetics(
        db_session, reaction_entry=entry, tmin_k=300.0, tmax_k=1500.0
    )
    k_partial.created_at = t0 - timedelta(days=1)
    db_session.flush()

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(coverage_temperature_min_k=300.0, coverage_temperature_max_k=2000.0),
    )

    assert [r.kinetics_id for r in response.records] == [k_partial.id, k_full.id]
    by_id = {r.kinetics_id: r.temperature_coverage for r in response.records}
    assert by_id[k_full.id].covers_requested_range is True
    assert by_id[k_partial.id].covers_requested_range is False


def test_extrapolation_distance_is_reported_but_does_not_order(db_session):
    """The closer-to-covering record is older and does not
    wins on extrapolation distance; the distance is still reported."""
    from datetime import datetime, timedelta, timezone

    entry = _setup_entry(db_session)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    k_close = make_kinetics(
        db_session, reaction_entry=entry, tmin_k=300.0, tmax_k=1900.0
    )
    k_close.created_at = t0 - timedelta(days=5)
    k_far = make_kinetics(
        db_session, reaction_entry=entry, tmin_k=300.0, tmax_k=1000.0
    )
    k_far.created_at = t0 - timedelta(days=1)
    db_session.flush()

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(coverage_temperature_min_k=300.0, coverage_temperature_max_k=2000.0),
    )
    assert [r.kinetics_id for r in response.records] == [k_far.id, k_close.id]
    by_id = {r.kinetics_id: r.temperature_coverage for r in response.records}
    assert by_id[k_close.id].extrapolation_distance_k == 100.0
    assert by_id[k_far.id].extrapolation_distance_k == 1000.0


# ---------------------------------------------------------------------------
# Review (shallow)
# ---------------------------------------------------------------------------


def test_min_review_status_uses_shallow_kinetics_review(db_session):
    """Approved kinetics record passes filter even if its hypothetical TS calc
    would not pass — the rule is shallow."""
    entry = _setup_entry(db_session)
    k_approved = make_kinetics(db_session, reaction_entry=entry)
    k_under = make_kinetics(db_session, reaction_entry=entry, ea_kj_mol=20.0)
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k_approved.id,
        status=RecordReviewStatus.approved,
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k_under.id,
        status=RecordReviewStatus.under_review,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(min_review_status=RecordReviewStatus.approved),
    )
    assert [r.kinetics_id for r in response.records] == [k_approved.id]


def test_default_excludes_rejected_kinetics(db_session):
    entry = _setup_entry(db_session)
    k_rejected = make_kinetics(db_session, reaction_entry=entry)
    set_review(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k_rejected.id,
        status=RecordReviewStatus.rejected,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(),
    )
    assert response.records == []


# ---------------------------------------------------------------------------
# Evidence completeness
# ---------------------------------------------------------------------------


def test_evidence_completeness_returned_with_score_and_checklist(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(),
    )

    breakdown = response.records[0].evidence_completeness
    expected_keys = {
        "has_source_calculations",
        "has_transition_state_entry",
        "has_ts_opt_evidence",
        "has_ts_freq_evidence",
        "has_ts_sp_evidence",
        "has_path_search_or_irc_evidence",
        "has_uncertainty",
        "has_geometry_validation",
        "has_scf_stability",
    }
    assert set(breakdown.checklist.keys()) == expected_keys
    assert breakdown.max == 9
    assert 0 <= breakdown.score <= 9


def test_evidence_completeness_includes_uncertainty_when_present(db_session):
    from app.db.models.common import KineticsUncertaintyKind

    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)
    # Make a second kinetics with uncertainty
    k_with_unc = make_kinetics(db_session, reaction_entry=entry, ea_kj_mol=20.0)
    k_with_unc.a_uncertainty = 1.5
    k_with_unc.a_uncertainty_kind = KineticsUncertaintyKind.multiplicative
    db_session.flush()

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(),
    )

    by_id = {r.kinetics_id: r for r in response.records}
    assert by_id[k_with_unc.id].evidence_completeness.checklist["has_uncertainty"] is True


# ---------------------------------------------------------------------------
# Non-TS-backed
# ---------------------------------------------------------------------------


def test_non_ts_backed_kinetics_has_null_ts_provenance(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(
        db_session,
        reaction_entry=entry,
        scientific_origin=ScientificOriginKind.experimental,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(),
    )
    record = response.records[0]
    assert record.scientific_origin == ScientificOriginKind.experimental
    p = record.provenance
    assert p.transition_state_entry_id is None
    assert p.ts_opt_calculation_id is None
    assert p.ts_freq_calculation_id is None
    assert p.ts_sp_calculation_id is None
    assert p.path_search is None
    assert p.irc is None
    assert p.geometry_validation is None
    assert p.scf_stability is None
    # Non-TS provenance keys are still present (just None).
    assert p.literature is None
    assert p.software_release is None
    assert p.workflow_tool_release is None
    # ``levels`` is always present, and is all-null with a null
    # energy_source for a record with no TS chain at all.
    assert record.levels.geometry is None
    assert record.levels.frequency is None
    assert record.levels.energy is None
    assert record.levels.energy_source is None


# ---------------------------------------------------------------------------
# ``levels`` (TS-chain derivation) + the ts_opt provenance/TS-evidence
# divergence
# ---------------------------------------------------------------------------


def _ts_backed_kinetics(db_session, *, opt_lot, freq_lot, sp_lot):
    """Build a TS entry with opt/freq/sp calcs, freq+sp linked to one kinetics row.

    Roles are ``freq``/``ts_energy`` -- the only two
    ``_KINETICS_ROLE_COMPATIBILITY`` (``app/services/kinetics_resolution.py``)
    actually permits for a TS-owned calculation (``ts_energy`` -> ``sp``
    only, ``freq`` -> ``freq`` only). The opt is deliberately **not**
    linked as a kinetics source calculation -- no legal upload can do
    that -- and is instead reachable only via the ``freq_on`` /
    ``single_point_on`` ``calculation_dependency`` parent edges, the same
    shape a real ARC-style deposit produces.
    """
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session,
        transition_state=make_transition_state(db_session, reaction_entry=entry),
    )
    opt_calc = make_calculation(
        db_session,
        type=CalculationType.opt,
        transition_state_entry_id=ts_entry.id,
        lot_id=opt_lot.id,
    )
    freq_calc = make_calculation(
        db_session,
        type=CalculationType.freq,
        transition_state_entry_id=ts_entry.id,
        lot_id=freq_lot.id,
    )
    sp_calc = make_calculation(
        db_session,
        type=CalculationType.sp,
        transition_state_entry_id=ts_entry.id,
        lot_id=sp_lot.id,
    )
    attach_dependency(
        db_session, parent=opt_calc, child=freq_calc,
        role=CalculationDependencyRole.freq_on,
    )
    attach_dependency(
        db_session, parent=opt_calc, child=sp_calc,
        role=CalculationDependencyRole.single_point_on,
    )
    _link(db_session, kinetics=kinetics, calculation=freq_calc, role=KineticsCalculationRole.freq)
    _link(db_session, kinetics=kinetics, calculation=sp_calc, role=KineticsCalculationRole.ts_energy)
    return entry, kinetics, ts_entry, opt_calc, freq_calc, sp_calc


def test_kinetics_levels_derived_from_full_ts_chain(db_session):
    """geometry resolves through the cited freq's ``freq_on`` parent edge."""
    opt_lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    freq_lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    sp_lot = make_lot(db_session, method="ccsd(t)", basis="cc-pvtz")
    entry, kinetics, ts_entry, opt_calc, freq_calc, sp_calc = _ts_backed_kinetics(
        db_session, opt_lot=opt_lot, freq_lot=freq_lot, sp_lot=sp_lot
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    record = response.records[0]

    # No legal upload can cite an opt under a kinetics role, so the direct
    # citation stays null even though the record IS TS-backed.
    assert record.provenance.ts_opt_calculation_ref is None
    assert record.provenance.ts_freq_calculation_ref == freq_calc.public_ref
    assert record.provenance.ts_sp_calculation_ref == sp_calc.public_ref

    # ``levels.geometry`` still resolves -- via the freq_on parent edge.
    assert record.levels.geometry is not None
    assert record.levels.geometry.level_of_theory_id == opt_lot.id
    assert record.levels.frequency is not None
    assert record.levels.frequency.level_of_theory_id == freq_lot.id
    assert record.levels.energy is not None
    assert record.levels.energy.level_of_theory_id == sp_lot.id
    assert record.levels.energy_source == "sp"


def test_kinetics_levels_geometry_resolves_via_single_point_on_parent_edge(db_session):
    """No freq cited at all: geometry resolves via the cited sp's parent edge."""
    opt_lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    sp_lot = make_lot(db_session, method="ccsd(t)", basis="cc-pvtz")
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session,
        transition_state=make_transition_state(db_session, reaction_entry=entry),
    )
    opt_calc = make_calculation(
        db_session,
        type=CalculationType.opt,
        transition_state_entry_id=ts_entry.id,
        lot_id=opt_lot.id,
    )
    sp_calc = make_calculation(
        db_session,
        type=CalculationType.sp,
        transition_state_entry_id=ts_entry.id,
        lot_id=sp_lot.id,
    )
    attach_dependency(
        db_session, parent=opt_calc, child=sp_calc,
        role=CalculationDependencyRole.single_point_on,
    )
    _link(db_session, kinetics=kinetics, calculation=sp_calc, role=KineticsCalculationRole.ts_energy)

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    record = response.records[0]

    assert record.levels.geometry is not None
    assert record.levels.geometry.level_of_theory_id == opt_lot.id
    assert record.levels.frequency is None
    assert record.levels.energy is not None
    assert record.levels.energy.level_of_theory_id == sp_lot.id
    assert record.levels.energy_source == "sp"


def test_kinetics_levels_energy_falls_back_to_opt_when_no_sp_linked(db_session):
    """No sp cited: energy falls back to the freq_on-resolved opt's own level."""
    opt_lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    freq_lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session,
        transition_state=make_transition_state(db_session, reaction_entry=entry),
    )
    opt_calc = make_calculation(
        db_session,
        type=CalculationType.opt,
        transition_state_entry_id=ts_entry.id,
        lot_id=opt_lot.id,
    )
    freq_calc = make_calculation(
        db_session,
        type=CalculationType.freq,
        transition_state_entry_id=ts_entry.id,
        lot_id=freq_lot.id,
    )
    attach_dependency(
        db_session, parent=opt_calc, child=freq_calc,
        role=CalculationDependencyRole.freq_on,
    )
    _link(db_session, kinetics=kinetics, calculation=freq_calc, role=KineticsCalculationRole.freq)

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    record = response.records[0]

    assert record.levels.geometry is not None
    assert record.levels.geometry.level_of_theory_id == opt_lot.id
    assert record.levels.frequency is not None
    assert record.levels.frequency.level_of_theory_id == freq_lot.id
    assert record.levels.energy is not None
    assert record.levels.energy.level_of_theory_id == opt_lot.id
    assert record.levels.energy_source == "opt"


def test_kinetics_levels_geometry_null_when_no_dependency_edge_recorded(db_session):
    """A cited freq with no recorded parent-opt edge: geometry stays null.

    Reproduces the live disagreement noted in the reaction-entry-page plan
    (``kin_spkzatwjlvmmnja3i5im4fl7hq`` reports ``ts_opt_calculation_ref:
    null`` while its TS entry's ``evidence_summary.has_opt`` is ``True``)
    -- but as an *incomplete-deposit* case (no ``freq_on``/``single_point_on``
    edge recorded at all), not the resolvable case the two tests above
    cover. ``ts_opt_calculation_id`` is *always* null on this surface (no
    legal upload can cite an opt directly -- see
    ``_build_kinetics_levels``'s docstring); what distinguishes this case
    is that the dependency-edge fallback also has nothing to resolve.
    """
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session,
        transition_state=make_transition_state(db_session, reaction_entry=entry),
    )
    # The TS entry has an opt calculation on file ...
    make_calculation(
        db_session,
        type=CalculationType.opt,
        transition_state_entry_id=ts_entry.id,
        lot_id=make_lot(db_session, method="b3lyp", basis="6-31g").id,
    )
    # ... but the cited freq has no recorded freq_on edge to it (an
    # incomplete deposit -- the dependency was never recorded).
    freq_calc = make_calculation(
        db_session,
        type=CalculationType.freq,
        transition_state_entry_id=ts_entry.id,
        lot_id=make_lot(db_session, method="ccsd(t)", basis="cc-pvtz").id,
    )
    _link(db_session, kinetics=kinetics, calculation=freq_calc, role=KineticsCalculationRole.freq)

    # The TS entry's own evidence sees the opt calculation regardless.
    ts_evidence = _build_entry_evidence_summary(db_session, ts_entry.id)
    assert ts_evidence.has_opt is True

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    record = response.records[0]
    assert record.provenance.ts_opt_calculation_ref is None
    assert record.provenance.ts_opt_calculation_id is None

    # No freq_on edge to walk, so geometry stays null even though the
    # TS entry does have an opt on file.
    assert record.levels.geometry is None
    assert record.levels.frequency is not None
    # No sp cited and no resolvable opt, so energy has nothing to fall
    # back to either.
    assert record.levels.energy is None
    assert record.levels.energy_source is None


def test_non_ts_backed_kinetics_not_rejected_by_ts_evidence_false(db_session):
    """Non-TS-backed kinetics with all TS predicates false is still returned.

    It has no calculations, so it cannot be approved and is read at its own review status.
    """
    entry = _setup_entry(db_session)
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        scientific_origin=ScientificOriginKind.experimental,
    )
    ensure_record_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=k.id)
    with pytest.raises(RecordReviewConflict, match="^reference_record_not_approvable: "):
        set_record_review_status(
            db_session,
            record_type=SubmissionRecordType.kinetics,
            record_id=k.id,
            status=RecordReviewStatus.approved,
            actor=db_session.get(AppUser, _ensure_reviewer(db_session)),
        )

    assert (
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=entry.id,
            request=KineticsReadRequest(min_review_status=RecordReviewStatus.approved),
        ).records
        == []
    )
    # At a review floor it meets, the record is kept: no false transition-state predicate drops it.
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.kinetics,
        record_id=k.id,
        status=RecordReviewStatus.under_review,
        actor=db_session.get(AppUser, _ensure_reviewer(db_session)),
    )
    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(min_review_status=RecordReviewStatus.under_review),
    )

    assert [record.kinetics_ref for record in response.records] == [k.public_ref]
    record = response.records[0]
    assert record.evidence_completeness.checklist["has_transition_state_entry"] is False
    assert record.evidence_completeness.checklist["has_ts_opt_evidence"] is False
    assert get_reaction_kinetics(db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()).records == (
        response.records
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_client_supplied_sort_rejected(db_session):
    entry = _setup_entry(db_session)
    with pytest.raises(ValueError, match="client_sort_not_supported"):
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=entry.id,
            request=KineticsReadRequest(sort="anything"),
        )


def test_unknown_include_token_rejected(db_session):
    entry = _setup_entry(db_session)
    with pytest.raises(ValueError, match="unknown_include_token"):
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=entry.id,
            request=KineticsReadRequest(include=["banana"]),
        )


def test_temperature_min_greater_than_max_rejected(db_session):
    entry = _setup_entry(db_session)
    with pytest.raises(ValueError, match="invalid_temperature_range"):
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=entry.id,
            request=KineticsReadRequest(coverage_temperature_min_k=2000.0, coverage_temperature_max_k=300.0),
        )


def test_limit_max_enforced(db_session):
    """``limit_too_large`` -- the hosted cap, which is not the same refusal
    as a malformed limit and does not share its code."""
    entry = _setup_entry(db_session)
    with pytest.raises(ValueError, match="limit_too_large"):
        get_reaction_kinetics(
            db_session,
            reaction_entry_id=entry.id,
            request=KineticsReadRequest(limit=999),
        )


def test_model_kind_filter_excludes_other_kinds(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.arrhenius,
        n=None,
    )
    make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.modified_arrhenius,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(model_kind=KineticsModelKind.arrhenius),
    )
    assert all(r.model_kind == KineticsModelKind.arrhenius for r in response.records)
    assert len(response.records) == 1


def test_sort_is_deterministic(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)
    make_kinetics(db_session, reaction_entry=entry, ea_kj_mol=20.0)

    r1 = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    r2 = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    assert r1.model_dump() == r2.model_dump()


# ---------------------------------------------------------------------------
# Direction, sum-of-Arrhenius (multi_arrhenius), network bridge
# ---------------------------------------------------------------------------


def test_forward_and_reverse_directions_returned_distinctly(db_session):
    from app.db.models.common import ArrheniusAUnits, KineticsDirection
    from tests.services.scientific_read._factories import make_kinetics as _mk

    entry = _setup_entry(db_session)
    _mk(
        db_session,
        reaction_entry=entry,
        a=1.0e-11,
        a_units=ArrheniusAUnits.cm3_molecule_s,
        direction=KineticsDirection.forward,
    )
    _mk(
        db_session,
        reaction_entry=entry,
        a=2.0e-13,
        a_units=ArrheniusAUnits.cm3_molecule_s,
        direction=KineticsDirection.reverse,
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    directions = {r.direction for r in response.records}
    assert directions == {KineticsDirection.forward, KineticsDirection.reverse}
    assert len(response.records) == 2


def test_multi_arrhenius_terms_read_back(db_session):
    from app.db.models.common import ArrheniusAUnits, KineticsModelKind
    from tests.services.scientific_read._factories import (
        attach_kinetics_arrhenius_entry,
    )
    from tests.services.scientific_read._factories import (
        make_kinetics as _mk,
    )

    entry = _setup_entry(db_session)
    k = _mk(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.multi_arrhenius,
        a=None,  # scalar A stays unset — the terms live in child rows
        n=None,
        ea_kj_mol=None,
    )
    attach_kinetics_arrhenius_entry(
        db_session, kinetics=k, entry_index=1, a=1.0e12, n=0.0, ea_kj_mol=50.0,
        a_units=ArrheniusAUnits.cm3_mol_s,
    )
    attach_kinetics_arrhenius_entry(
        db_session, kinetics=k, entry_index=2, a=3.0e11, n=0.5, ea_kj_mol=60.0,
        a_units=ArrheniusAUnits.cm3_mol_s,
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    assert rec.model_kind == KineticsModelKind.multi_arrhenius
    assert rec.parameters.A is None  # scalar block empty for a DUPLICATE sum
    assert rec.multi_arrhenius is not None
    assert [t.entry_index for t in rec.multi_arrhenius] == [1, 2]
    assert [t.A for t in rec.multi_arrhenius] == [1.0e12, 3.0e11]
    assert [t.Ea_kj_mol for t in rec.multi_arrhenius] == [50.0, 60.0]


def test_single_arrhenius_has_no_multi_block(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)
    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    assert response.records[0].multi_arrhenius is None


def _make_network_kinetics_row(db_session, entry):
    """Build a minimal network_kinetics row to bridge to."""
    from app.db.models.common import (
        NetworkChannelKind,
        NetworkKineticsModelKind,
        NetworkStateKind,
    )
    from tests.services.scientific_read._factories import (
        make_network,
        make_network_channel,
        make_network_kinetics,
        make_network_solve,
        make_network_state,
    )

    net = make_network(db_session)
    src = make_network_state(
        db_session, network=net, kind=NetworkStateKind.well,
        composition_hash="a" * 64,
    )
    sink = make_network_state(
        db_session, network=net, kind=NetworkStateKind.bimolecular,
        composition_hash="b" * 64,
    )
    channel = make_network_channel(
        db_session, network=net, source_state=src, sink_state=sink,
        kind=NetworkChannelKind.dissociation,
    )
    solve = make_network_solve(db_session, network=net)
    return make_network_kinetics(
        db_session, channel=channel, solve=solve,
        model_kind=NetworkKineticsModelKind.plog,
    )


def test_network_bridge_ref_resolves_in_read(db_session):
    entry = _setup_entry(db_session)
    nk = _make_network_kinetics_row(db_session, entry)
    make_kinetics(
        db_session, reaction_entry=entry, network_kinetics_id=nk.id
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    prov = response.records[0].provenance
    assert prov.network_kinetics_id == nk.id
    assert prov.network_kinetics_ref == nk.public_ref


def test_no_network_bridge_is_null(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)
    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    prov = response.records[0].provenance
    assert prov.network_kinetics_id is None
    assert prov.network_kinetics_ref is None


# ---------------------------------------------------------------------------
# PLOG / Chebyshev / falloff / third-body read exposure
# ---------------------------------------------------------------------------


def test_plog_kinetics_surfaces_pressure_entries(db_session):
    from app.db.models.common import ArrheniusAUnits
    from tests.services.scientific_read._factories import (
        attach_kinetics_plog_entry,
    )

    entry = _setup_entry(db_session)
    # A standalone PLOG rate: scalar Arrhenius stays unset; k(T,P) lives in
    # the per-pressure entries.
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.plog,
        a=None,
        n=None,
        ea_kj_mol=None,
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=k, entry_index=1, pressure_bar=0.1,
        a=1.0e11, n=0.0, ea_kj_mol=30.0, a_units=ArrheniusAUnits.cm3_mol_s,
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=k, entry_index=2, pressure_bar=1.0,
        a=2.5e12, n=0.4, ea_kj_mol=42.0, a_units=ArrheniusAUnits.cm3_mol_s,
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    assert rec.model_kind == KineticsModelKind.plog
    assert rec.plog_entries is not None
    assert [e.entry_index for e in rec.plog_entries] == [1, 2]
    assert [e.pressure_bar for e in rec.plog_entries] == [0.1, 1.0]
    assert [e.A for e in rec.plog_entries] == [1.0e11, 2.5e12]
    assert [e.n for e in rec.plog_entries] == [0.0, 0.4]
    assert [e.Ea_kj_mol for e in rec.plog_entries] == [30.0, 42.0]
    # Other pdep blocks stay None.
    assert rec.chebyshev is None
    assert rec.falloff is None
    assert rec.third_body_efficiencies is None


def test_chebyshev_kinetics_surfaces_matrix_and_bounds(db_session):
    from tests.services.scientific_read._factories import (
        attach_kinetics_chebyshev,
    )

    entry = _setup_entry(db_session)
    coeffs = [[8.2, 0.5, -0.1], [0.3, 0.02, 0.001]]
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.chebyshev,
        a=None,
        n=None,
        ea_kj_mol=None,
    )
    attach_kinetics_chebyshev(
        db_session, kinetics=k, n_temperature=2, n_pressure=3,
        coefficients=coeffs, tmin_k=300.0, tmax_k=2000.0,
        pmin_bar=0.01, pmax_bar=100.0,
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    assert rec.model_kind == KineticsModelKind.chebyshev
    cb = rec.chebyshev
    assert cb is not None
    assert cb.n_temperature == 2
    assert cb.n_pressure == 3
    assert cb.tmin_k == 300.0
    assert cb.tmax_k == 2000.0
    assert cb.pmin_bar == 0.01
    assert cb.pmax_bar == 100.0
    assert cb.coefficients == coeffs
    assert not hasattr(cb, "stores_log10_k")
    assert rec.plog_entries is None
    assert rec.falloff is None


def test_troe_falloff_kinetics_surfaces_low_p_and_efficiencies(db_session):
    from app.db.models.common import ArrheniusAUnits
    from tests.services.scientific_read._factories import (
        attach_kinetics_falloff,
        attach_kinetics_third_body_efficiency,
        make_species,
    )

    entry = _setup_entry(db_session)
    # High-pressure limit lives on the scalar Arrhenius; falloff carries k0.
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.troe,
        a=1.0e13,
        a_units=ArrheniusAUnits.cm3_mol_s,
        n=0.0,
        ea_kj_mol=0.0,
    )
    attach_kinetics_falloff(
        db_session, kinetics=k, low_a=1.0e18,
        low_a_units=ArrheniusAUnits.cm6_mol2_s, low_n=-1.0, low_ea_kj_mol=0.0,
        troe_alpha=0.5, troe_t3=100.0, troe_t1=1000.0, troe_t2=2000.0,
    )
    collider = make_species(db_session, smiles="O", inchi_key=next_inchi_key("KW"))
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=k, collider_species=collider, efficiency=6.0
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    fo = rec.falloff
    assert fo is not None
    assert fo.kind == KineticsModelKind.troe
    assert fo.low_A == 1.0e18
    assert fo.low_A_units == ArrheniusAUnits.cm6_mol2_s
    assert fo.low_n == -1.0
    assert fo.low_Ea_kj_mol == 0.0
    assert fo.troe_alpha == 0.5
    assert fo.troe_t3 == 100.0
    assert fo.troe_t1 == 1000.0
    assert fo.troe_t2 == 2000.0
    assert fo.sri_a is None
    # High-pressure Arrhenius still on the top-level parameters block.
    assert rec.parameters.A == 1.0e13
    tbe = rec.third_body_efficiencies
    assert tbe is not None
    assert len(tbe) == 1
    assert tbe[0].collider_ref == collider.public_ref
    assert tbe[0].efficiency == 6.0


def test_simple_third_body_flag_and_efficiencies(db_session):
    from app.db.models.common import ArrheniusAUnits
    from tests.services.scientific_read._factories import (
        attach_kinetics_third_body_efficiency,
        make_species,
    )

    entry = _setup_entry(db_session)
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.modified_arrhenius,
        a=1.0e15,
        a_units=ArrheniusAUnits.cm6_mol2_s,
    )
    k.is_third_body = True
    db_session.flush()
    ar = make_species(db_session, smiles="[Ar]", inchi_key=next_inchi_key("KAr"))
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=k, collider_species=ar, efficiency=0.7
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    assert rec.is_third_body is True
    assert rec.third_body_efficiencies is not None
    assert rec.third_body_efficiencies[0].collider_ref == ar.public_ref
    assert rec.third_body_efficiencies[0].efficiency == 0.7
    assert rec.falloff is None
    assert rec.plog_entries is None


def test_third_body_efficiencies_order_is_deterministic_by_collider_ref(db_session):
    from app.db.models.common import ArrheniusAUnits
    from tests.services.scientific_read._factories import (
        attach_kinetics_third_body_efficiency,
        make_species,
    )

    entry = _setup_entry(db_session)
    k = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.modified_arrhenius,
        a=1.0e15,
        a_units=ArrheniusAUnits.cm6_mol2_s,
    )
    k.is_third_body = True
    db_session.flush()

    # Attach several colliders; insertion order is intentionally not sorted.
    c_water = make_species(db_session, smiles="O", inchi_key=next_inchi_key("KTW"))
    c_ar = make_species(db_session, smiles="[Ar]", inchi_key=next_inchi_key("KTA"))
    c_co2 = make_species(db_session, smiles="O=C=O", inchi_key=next_inchi_key("KTC"))
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=k, collider_species=c_water, efficiency=6.0
    )
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=k, collider_species=c_ar, efficiency=0.7
    )
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=k, collider_species=c_co2, efficiency=2.0
    )

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    tbe = response.records[0].third_body_efficiencies
    assert tbe is not None
    refs = [b.collider_ref for b in tbe]
    # Order is stable and sorted by collider_ref regardless of insertion order.
    assert refs == sorted(refs)
    assert set(refs) == {c_water.public_ref, c_ar.public_ref, c_co2.public_ref}


def test_plain_modified_arrhenius_has_null_pdep_blocks(db_session):
    entry = _setup_entry(db_session)
    make_kinetics(db_session, reaction_entry=entry)
    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    rec = response.records[0]
    # Regression: scalar Arrhenius still populated.
    assert rec.parameters.A == 1.2e-12
    assert rec.parameters.n == 2.1
    assert rec.parameters.Ea_kj_mol == 15.4
    # New pdep blocks all absent for a plain rate.
    assert rec.is_third_body is False
    assert rec.pressure_context is None
    assert rec.pressure_bar is None
    assert rec.plog_entries is None
    assert rec.chebyshev is None
    assert rec.falloff is None
    assert rec.third_body_efficiencies is None


def test_pressure_bar_filters_by_model_applicability_and_reports_coverage(db_session):
    from tests.services.scientific_read._factories import (
        attach_kinetics_chebyshev,
        attach_kinetics_plog_entry,
    )

    entry = _setup_entry(db_session)
    independent = make_kinetics(db_session, reaction_entry=entry)
    make_kinetics(
        db_session,
        reaction_entry=entry,
        pressure_context=PressureContext.high_p_limit,
    )
    exact = make_kinetics(
        db_session,
        reaction_entry=entry,
        pressure_context=PressureContext.apparent_at_pressure,
        pressure_bar=1.0,
    )
    make_kinetics(
        db_session,
        reaction_entry=entry,
        pressure_context=PressureContext.apparent_at_pressure,
        pressure_bar=10.0,
    )
    plog = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.plog,
        a=None,
        n=None,
        ea_kj_mol=None,
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=plog, entry_index=1, pressure_bar=0.1, a=1.0e10
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=plog, entry_index=2, pressure_bar=10.0, a=1.0e12
    )
    chebyshev = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.chebyshev,
        a=None,
        n=None,
        ea_kj_mol=None,
    )
    attach_kinetics_chebyshev(
        db_session,
        kinetics=chebyshev,
        n_temperature=1,
        n_pressure=1,
        coefficients=[[1.0]],
        pmin_bar=2.0,
        pmax_bar=20.0,
    )

    response = get_reaction_kinetics(
        db_session,
        reaction_entry_id=entry.id,
        request=KineticsReadRequest(pressure_bar=1.0),
    )

    by_id = {record.kinetics_id: record for record in response.records}
    assert set(by_id) == {independent.id, exact.id, plog.id}
    assert by_id[independent.id].pressure_coverage.basis == "pressure_independent"
    assert by_id[exact.id].pressure_coverage.basis == "exact_pressure"
    assert by_id[plog.id].pressure_coverage.basis == "bounded_pressure_surface"
    assert response.request.filter == {"pressure_bar": 1.0}


def test_deprecated_pressure_alias_is_canonicalized_and_conflicts_rejected():
    request = KineticsReadRequest(pressure=1.0)
    assert request.pressure_bar == 1.0

    with pytest.raises(ValueError, match="pressure_alias_conflict"):
        KineticsReadRequest(pressure_bar=1.0, pressure=10.0)


@pytest.mark.parametrize(
    ("stored_convention", "includes", "apply"),
    [
        (KineticsDegeneracyConvention.already_applied, True, False),
        (KineticsDegeneracyConvention.not_applied, False, True),
        (KineticsDegeneracyConvention.unknown, None, None),
    ],
)
def test_reaction_path_degeneracy_reports_explicit_convention(
    db_session, stored_convention, includes, apply
):
    entry = _setup_entry(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=entry, degeneracy=2.0)
    kinetics.degeneracy_convention = stored_convention
    db_session.flush()

    response = get_reaction_kinetics(
        db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()
    )
    convention = response.records[0].reaction_path_degeneracy
    assert convention is not None
    assert convention.value == 2.0
    assert convention.convention is stored_convention
    assert convention.reported_rate_coefficient_includes_degeneracy is includes
    assert convention.apply_to_rate_coefficient is apply
