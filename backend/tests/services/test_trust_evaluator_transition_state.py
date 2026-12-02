"""Tests for ``computed_transition_state_v2``.

These tests pin the contract of the deterministic transition-state
trust/evidence evaluator. Each test uses
the per-test rollback transaction in ``conftest.py`` and direct ORM
inserts; no upload pipeline is exercised.
"""

from __future__ import annotations

import hashlib
import itertools

import pytest
from sqlalchemy.orm import Session

from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationDependency,
    CalculationFreqResult,
    CalculationGeometryValidation,
    CalculationInputGeometry,
    CalculationIRCResult,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationPathSearchResult,
    CalculationScanResult,
    CalculationSPResult,
)
from app.db.models.common import (
    ArtifactKind,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationType,
    IRCDirection,
    MoleculeKind,
    PathSearchMethod,
    ReactionRole,
    StereoKind,
    TransitionStateEntryStatus,
    ValidationStatus,
)
from app.db.models.geometry import Geometry
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
)
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.services.trust import (
    COMPUTED_TRANSITION_STATE,
    EvidenceBadge,
    EvidenceCheckKind,
    EvidenceOutcome,
    HardFailReason,
    evaluate_computed_transition_state_entry,
    evaluate_loaded_transition_state_entry,
)
from app.services.trust.ts_scoped import not_assessed_on_lists_context
from tests.services.scientific_read._factories import break_custody

_TS_COUNTER = itertools.count(1)


#: The evaluator's context on a surface that lists entries: no declared target, no scoped assessment.
_LIST = not_assessed_on_lists_context()


def _next_token() -> str:
    return f"ts-trust-{next(_TS_COUNTER)}"


def _next_inchi_key() -> str:
    return f"INCHIKEY{next(_TS_COUNTER):04d}-AAA"


def _next_geom_hash() -> str:
    return hashlib.sha256(_next_token().encode()).hexdigest()


def _make_species(db_session: Session, smiles: str | None = None) -> Species:
    # Species identity is (smiles, charge, multiplicity), so each
    # fixture species needs a distinct smiles or it collides with sibling /
    # cross-test species on the shared DB. Trust evaluation never parses
    # smiles, so a unique placeholder is sufficient here.
    sp = Species(
        kind=MoleculeKind.molecule,
        smiles=smiles if smiles is not None else _next_token(),
        inchi_key=_next_inchi_key(),
        charge=0,
        multiplicity=1,
        stereo_kind=StereoKind.achiral,
    )
    db_session.add(sp)
    db_session.flush()
    return sp


def _make_species_entry(db_session: Session, species: Species) -> SpeciesEntry:
    entry = SpeciesEntry(species_id=species.id, unmapped_smiles=species.smiles)
    db_session.add(entry)
    db_session.flush()
    return entry


def _make_lot(db_session: Session) -> LevelOfTheory:
    raw = _next_token()
    lot = LevelOfTheory(
        method="wb97xd",
        basis="def2tzvp",
        lot_hash=hashlib.sha256(raw.encode()).hexdigest(),
    )
    db_session.add(lot)
    db_session.flush()
    return lot


def _make_software_release(db_session: Session) -> SoftwareRelease:
    sw = Software(name=_next_token())
    db_session.add(sw)
    db_session.flush()
    release = SoftwareRelease(software_id=sw.id, version="1.0")
    db_session.add(release)
    db_session.flush()
    return release


def _make_geometry(db_session: Session) -> Geometry:
    g = Geometry(natoms=3, geom_hash=_next_geom_hash(), xyz_text="dummy")
    db_session.add(g)
    db_session.flush()
    return g


def _make_reaction_entry(db_session: Session) -> ReactionEntry:
    reactant_species = _make_species(db_session)
    product_species = _make_species(db_session)
    reactant_entry = _make_species_entry(db_session, reactant_species)
    product_entry = _make_species_entry(db_session, product_species)
    reaction = ChemReaction(reversible=False)
    db_session.add(reaction)
    db_session.flush()
    entry = ReactionEntry(reaction_id=reaction.id)
    db_session.add(entry)
    db_session.flush()
    db_session.add_all(
        [
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=reactant_entry.id,
                role=ReactionRole.reactant,
                participant_index=1,
            ),
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=product_entry.id,
                role=ReactionRole.product,
                participant_index=1,
            ),
        ]
    )
    db_session.flush()
    return entry


def _make_ts_entry(
    db_session: Session,
    *,
    status: TransitionStateEntryStatus = TransitionStateEntryStatus.optimized,
    charge: int = 0,
    multiplicity: int = 2,
    unmapped_smiles: str | None = "[CH3]...[H]...[OH]",
) -> TransitionStateEntry:
    reaction_entry = _make_reaction_entry(db_session)
    ts = TransitionState(reaction_entry_id=reaction_entry.id)
    db_session.add(ts)
    db_session.flush()
    ts_entry = TransitionStateEntry(
        transition_state_id=ts.id,
        charge=charge,
        multiplicity=multiplicity,
        status=status,
        unmapped_smiles=unmapped_smiles,
    )
    db_session.add(ts_entry)
    db_session.flush()
    return ts_entry


def _attach_ts_opt_calc(
    db_session: Session,
    ts_entry: TransitionStateEntry,
    *,
    geom_validation: ValidationStatus | None = ValidationStatus.passed,
    artifacts: bool = True,
    workflow_tool: bool = False,
) -> Calculation:
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.opt,
        transition_state_entry_id=ts_entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationOutputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            output_order=1,
            role=CalculationGeometryRole.final,
        )
    )
    db_session.add(
        CalculationOptResult(
            calculation_id=calc.id,
            final_energy_hartree=-100.0,
            converged=True,
        )
    )
    if artifacts:
        db_session.add(
            CalculationArtifact(
                calculation_id=calc.id,
                kind=ArtifactKind.output_log,
                uri="s3://test/opt-log",
                sha256="3" * 64,
                bytes=1,
                filename="opt.log",
            )
        )
    if geom_validation is not None:
        db_session.add(
            CalculationGeometryValidation(
                calculation_id=calc.id,
                validation_status=geom_validation,
                species_smiles="CCO",
                is_isomorphic=True,
            )
        )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_ts_freq_calc(
    db_session: Session,
    ts_entry: TransitionStateEntry,
    opt_calc: Calculation | None = None,
    *,
    n_imag: int | None = 1,
    imag_freq_cm1: float | None = -550.0,
    reaction_coordinate_mode_index: int | None = None,
    imaginary_mode_structural_flag: bool | None = None,
) -> Calculation:
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.freq,
        transition_state_entry_id=ts_entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationFreqResult(
            calculation_id=calc.id,
            n_imag=n_imag,
            imag_freq_cm1=imag_freq_cm1,
            zpe_hartree=0.05,
            reaction_coordinate_mode_index=reaction_coordinate_mode_index,
            imaginary_mode_structural_flag=imaginary_mode_structural_flag,
        )
    )
    if opt_calc is not None:
        db_session.add(
            CalculationDependency(
                parent_calculation_id=opt_calc.id,
                child_calculation_id=calc.id,
                dependency_role=CalculationDependencyRole.freq_on,
            )
        )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_ts_sp_calc(
    db_session: Session,
    ts_entry: TransitionStateEntry,
    opt_calc: Calculation,
) -> Calculation:
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.sp,
        transition_state_entry_id=ts_entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationSPResult(
            calculation_id=calc.id,
            electronic_energy_hartree=-100.5,
        )
    )
    db_session.add(
        CalculationDependency(
            parent_calculation_id=opt_calc.id,
            child_calculation_id=calc.id,
            dependency_role=CalculationDependencyRole.single_point_on,
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_ts_irc_calc(
    db_session: Session,
    ts_entry: TransitionStateEntry,
    opt_calc: Calculation,
) -> Calculation:
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.irc,
        transition_state_entry_id=ts_entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationIRCResult(
            calculation_id=calc.id,
            direction=IRCDirection.both,
            has_forward=True,
            has_reverse=True,
        )
    )
    db_session.add(
        CalculationDependency(
            parent_calculation_id=opt_calc.id,
            child_calculation_id=calc.id,
            dependency_role=CalculationDependencyRole.irc_start,
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_path_search_parent(
    db_session: Session,
    ts_entry: TransitionStateEntry,
    opt_calc: Calculation,
) -> Calculation:
    """A path_search calc that produced the TS opt; linked via optimized_from."""
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.path_search,
        transition_state_entry_id=ts_entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationPathSearchResult(
            calculation_id=calc.id,
            method=PathSearchMethod.neb,
            converged=True,
        )
    )
    # TS opt was optimized_from the path_search parent.
    db_session.add(
        CalculationDependency(
            parent_calculation_id=calc.id,
            child_calculation_id=opt_calc.id,
            dependency_role=CalculationDependencyRole.optimized_from,
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_scan_child_of_opt(
    db_session: Session,
    opt_calc: Calculation,
    *,
    software_release_id: int | None = -1,
) -> Calculation:
    """A scan calc run *from* the TS opt; linked via scan_parent.

    Per ``_DEPENDENCY_ROLE_TO_PARENT_TYPE``, ``scan_parent`` fixes the
    parent's type to ``opt`` and the child is the ``scan`` -- so the TS
    opt is the *parent*, not the child, of this edge. Owned by a throwaway
    species_entry (``calculation`` requires exactly one owner -- the
    ``one_owner`` CheckConstraint) rather than ``transition_state_entry_id``,
    so this only reaches the TS's source set through dependency traversal,
    never through direct attachment.

    ``software_release_id`` defaults to the sentinel ``-1``, meaning "make
    a fresh software_release" (the normal case); pass ``None`` explicitly
    to leave the scan without one, which callers use as a probe for
    whether the scan actually landed in the source set (see
    ``_attach_irc_followup``'s docstring for the same pattern).
    """
    lot = _make_lot(db_session)
    if software_release_id == -1:
        software_release_id = _make_software_release(db_session).id
    owner = _make_species_entry(db_session, _make_species(db_session))
    calc = Calculation(
        type=CalculationType.scan,
        species_entry_id=owner.id,
        lot_id=lot.id,
        software_release_id=software_release_id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(CalculationScanResult(calculation_id=calc.id, dimension=1))
    db_session.add(
        CalculationDependency(
            parent_calculation_id=opt_calc.id,
            child_calculation_id=calc.id,
            dependency_role=CalculationDependencyRole.scan_parent,
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _attach_irc_followup(
    db_session: Session,
    irc_calc: Calculation,
    *,
    software_release_id: int | None = None,
) -> Calculation:
    """A second-leg IRC continuing from ``irc_calc``; linked via irc_followup.

    Per ``_DEPENDENCY_ROLE_TO_PARENT_TYPE``, ``irc_followup`` fixes the
    parent's type to ``irc`` -- so the TS-owned ``irc_calc`` (itself
    reached via ``irc_start``) is the parent here, not the TS opt
    directly. Owned by a throwaway species_entry (``calculation`` requires
    exactly one owner -- the ``one_owner`` CheckConstraint) rather than
    ``transition_state_entry_id``, so this only reaches the TS's source
    set through dependency traversal, never through direct attachment.
    ``software_release_id`` defaults to ``None`` so tests can use "does
    the all-source software check still pass" as a probe for whether this
    calc actually landed in the source set.
    """
    lot = _make_lot(db_session)
    owner = _make_species_entry(db_session, _make_species(db_session))
    calc = Calculation(
        type=CalculationType.irc,
        species_entry_id=owner.id,
        lot_id=lot.id,
        software_release_id=software_release_id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationIRCResult(
            calculation_id=calc.id,
            direction=IRCDirection.forward,
            has_forward=True,
            has_reverse=False,
        )
    )
    db_session.add(
        CalculationDependency(
            parent_calculation_id=irc_calc.id,
            child_calculation_id=calc.id,
            dependency_role=CalculationDependencyRole.irc_followup,
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


# ---------- Tests ----------


def test_none_input_hard_fails():
    result = evaluate_loaded_transition_state_entry(None, context=_LIST)
    assert result.label is EvidenceBadge.hard_failed
    assert result.hard_fail_reason is HardFailReason.transition_state_entry_missing
    assert result.rubric == "computed_transition_state"
    assert result.rubric_version == 3
    assert result.record_type == "transition_state_entry"
    assert result.record_id is None


def test_rejected_status_hard_fails(db_session: Session):
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.rejected
    )
    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is EvidenceBadge.hard_failed
    assert result.hard_fail_reason is HardFailReason.ts_entry_status_rejected
    # The ts_status_not_rejected check still ran and reports the contradiction.
    assert result.checks["ts_status_not_rejected"] is EvidenceOutcome.missing


def test_invalid_multiplicity_hard_fails(db_session: Session):
    """The DB CheckConstraint blocks invalid multiplicity from ever flushing,
    so this case is intentionally tested at the unit level with a constructed
    (unflushed) object graph. The rubric mirrors the constraint so a future
    relaxation surfaces as a hard fail rather than a 500.
    """
    reaction_entry = _make_reaction_entry(db_session)
    ts = TransitionState(reaction_entry_id=reaction_entry.id)
    db_session.add(ts)
    db_session.flush()
    # Construct without flushing — the in-memory graph is fully usable by the
    # pure loaded evaluator without ever hitting the CheckConstraint.
    ts_entry = TransitionStateEntry(
        transition_state_id=ts.id,
        transition_state=ts,
        charge=0,
        multiplicity=0,
        status=TransitionStateEntryStatus.optimized,
        unmapped_smiles=None,
    )
    with db_session.no_autoflush:
        result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is EvidenceBadge.hard_failed
    assert result.hard_fail_reason is HardFailReason.multiplicity_invalid


def test_sparse_entry_low_completeness_no_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.guess, unmapped_smiles=None
    )
    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    assert result.label is not EvidenceBadge.hard_failed
    # Identity facts pass; supporting calculations missing → low ratio.
    assert result.checks["transition_state_parent_present"] is EvidenceOutcome.passed
    assert result.checks["supporting_calculations_present"] is EvidenceOutcome.missing
    assert result.label in {
        EvidenceBadge.unsupported,
        EvidenceBadge.sparse,
        EvidenceBadge.partial,
    }


def test_guess_with_n_imag_zero_warns_not_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.guess)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=0, imag_freq_cm1=None)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    # No imaginary mode means no reaction coordinate, so the designation
    # check is missing — but the rubric does not collapse to hard_failed
    # for guess-stage entries.
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.missing


def test_guess_with_n_imag_two_warns_not_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.guess)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=2, imag_freq_cm1=-300.0)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None


@pytest.mark.parametrize(
    "status",
    [TransitionStateEntryStatus.optimized, TransitionStateEntryStatus.validated],
)
def test_validated_with_n_imag_one_passes_freq_check(
    db_session: Session, status: TransitionStateEntryStatus
):
    ts_entry = _make_ts_entry(db_session, status=status)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=1, imag_freq_cm1=-550.0)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    # One imaginary mode needs no designation: there is nothing to
    # disambiguate, so the contract is satisfied trivially.
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.passed
    assert result.checks["imaginary_frequency_count_recorded"] is EvidenceOutcome.passed
    assert result.checks["imaginary_frequency_value_present"] is EvidenceOutcome.passed


def test_validated_with_n_imag_zero_is_a_visible_warning_not_a_hard_fail_and_not_a_certificate(db_session: Session):
    """Rubric v3: the badge issues no stationary-point verdict (it cannot pin the declared target), so a recorded zero
    imaginary-mode count is neither a hard fail nor a pass. It is a visible warning; the scoped judgement (it contradicts a
    saddle claim on its own geometry) is the structure assessment's, see ``test_saddle_witness_scoping.py``.
    """
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.validated
    )
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=0, imag_freq_cm1=None)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is not EvidenceBadge.hard_failed and result.hard_fail_reason is None
    assert result.checks["no_frequency_result_lacks_an_imaginary_mode"] is EvidenceOutcome.warning
    # presence is not certification: the count check still says only that a count was recorded
    assert result.checks["imaginary_frequency_count_recorded"] is EvidenceOutcome.passed


def test_undesignated_extra_modes_are_a_missing_designation_not_a_hard_fail(db_session: Session):
    """Several imaginary modes with no designated reaction coordinate do not hard-fail with
    ``frequency_source_reaction_coordinate_not_designated_for_validated_ts``. The badge issues no frequency
    verdict, so the fact surfaces as the missing ``reaction_coordinate_designated_for_ts`` check; the
    scoped treatment (unresolved ``reaction_coordinate_not_established``) is the structure assessment's.
    """
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.optimized
    )
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=3, imag_freq_cm1=-100.0)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is not EvidenceBadge.hard_failed and result.hard_fail_reason is None
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.missing
    assert "no_frequency_result_lacks_an_imaginary_mode" not in result.checks  # a warning check is recorded only when it fires
    # v4: the same fact is also visible as an advisory warning (completeness is still the required check above).
    assert result.checks[UNDESIGNATED] is EvidenceOutcome.warning


@pytest.mark.parametrize(
    "status",
    [TransitionStateEntryStatus.optimized, TransitionStateEntryStatus.validated],
)
def test_the_motivating_record_is_not_hard_failed_at_read_time(
    db_session: Session, status: TransitionStateEntryStatus
):
    """The round trip the one-owner-per-fact rule and the imaginary-mode protocol exist to close.

    -1300 / -42 / -13 cm⁻¹ with the reaction coordinate designated is
    accepted with a warning at upload. A surviving
    copy of the count-based rule would hard-fail exactly that record here, so
    the two tiers disagreed about the same deposit and the more permissive
    one silently won at upload time. The read layer now cites the stored
    designation instead of recounting, so it cannot.
    """
    ts_entry = _make_ts_entry(db_session, status=status)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(
        db_session,
        ts_entry,
        opt,
        n_imag=3,
        imag_freq_cm1=-1300.0,
        reaction_coordinate_mode_index=1,
        imaginary_mode_structural_flag=False,
    )
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    assert result.label is not EvidenceBadge.hard_failed
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.passed
    # The record was judged and not flagged, so the advisory check is
    # silent rather than absent.
    assert result.checks.get("extra_imaginary_modes_not_flagged") is not EvidenceOutcome.warning
    assert result.checks.get("extra_imaginary_modes_not_flagged") is not EvidenceOutcome.not_applicable


def test_a_recorded_structural_flag_warns_without_hard_failing(
    db_session: Session,
):
    """The structural flag is surfaced, not recomputed."""
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.validated
    )
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(
        db_session,
        ts_entry,
        opt,
        n_imag=2,
        imag_freq_cm1=-1300.0,
        reaction_coordinate_mode_index=1,
        imaginary_mode_structural_flag=True,
    )
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    assert result.checks["extra_imaginary_modes_not_flagged"] is EvidenceOutcome.warning


def test_missing_freq_is_missing_not_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(
        db_session, status=TransitionStateEntryStatus.optimized
    )
    _attach_ts_opt_calc(db_session, ts_entry)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    assert result.checks["ts_frequency_present"] is EvidenceOutcome.missing
    # n_imag checks become not_applicable when no freq result is in the set.
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.not_applicable


def test_irc_raises_completeness(db_session: Session):
    # Baseline: opt + freq.
    ts_entry_base = _make_ts_entry(db_session)
    opt_base = _attach_ts_opt_calc(db_session, ts_entry_base)
    _attach_ts_freq_calc(db_session, ts_entry_base, opt_base)
    db_session.refresh(ts_entry_base)
    baseline = evaluate_loaded_transition_state_entry(ts_entry_base, context=_LIST)

    # With IRC: same identity + opt + freq + irc.
    ts_entry_irc = _make_ts_entry(db_session)
    opt_irc = _attach_ts_opt_calc(db_session, ts_entry_irc)
    _attach_ts_freq_calc(db_session, ts_entry_irc, opt_irc)
    _attach_ts_irc_calc(db_session, ts_entry_irc, opt_irc)
    db_session.refresh(ts_entry_irc)
    with_irc = evaluate_loaded_transition_state_entry(ts_entry_irc, context=_LIST)

    assert with_irc.evidence_completeness > baseline.evidence_completeness
    assert with_irc.checks["irc_evidence_present"] is EvidenceOutcome.passed


def test_irc_evidence_present_check_label_names_calculation_not_validation(
    db_session: Session,
):
    """The check's human text must not read as a validation verdict.

    ``irc_evidence_present`` only checks that an IRC *calculation* is in
    the source set -- it says nothing about structured pass/fail
    validation evidence (`TransitionStateValidationEvidence`), which no
    ARC upload has ever deposited. The old text ("IRC evidence should be
    linked when available") was easy to misread as the latter; this
    pins the corrected wording without touching the stored check key.
    """
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    _attach_ts_irc_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    (irc_check,) = [
        c for c in result.check_results if c.name == "irc_evidence_present"
    ]
    assert irc_check.name == "irc_evidence_present"  # stored key: unchanged
    assert irc_check.explain is not None
    assert "IRC calculation present" in irc_check.explain
    assert "validation" in irc_check.explain.lower()


def test_path_search_raises_completeness(db_session: Session):
    ts_entry_base = _make_ts_entry(db_session)
    opt_base = _attach_ts_opt_calc(db_session, ts_entry_base)
    _attach_ts_freq_calc(db_session, ts_entry_base, opt_base)
    db_session.refresh(ts_entry_base)
    baseline = evaluate_loaded_transition_state_entry(ts_entry_base, context=_LIST)

    ts_entry_ps = _make_ts_entry(db_session)
    opt_ps = _attach_ts_opt_calc(db_session, ts_entry_ps)
    _attach_ts_freq_calc(db_session, ts_entry_ps, opt_ps)
    _attach_path_search_parent(db_session, ts_entry_ps, opt_ps)
    db_session.refresh(ts_entry_ps)
    with_ps = evaluate_loaded_transition_state_entry(ts_entry_ps, context=_LIST)

    assert with_ps.evidence_completeness > baseline.evidence_completeness
    assert with_ps.checks["path_search_evidence_present"] is EvidenceOutcome.passed


def test_no_irc_no_path_search_not_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.hard_fail_reason is None
    assert result.checks["irc_evidence_present"] is EvidenceOutcome.missing
    assert result.checks["path_search_evidence_present"] is EvidenceOutcome.missing
    # At least partial because identity, supporting calcs, lot/software all pass.
    assert result.label in {
        EvidenceBadge.partial,
        EvidenceBadge.mostly_supported,
        EvidenceBadge.well_supported,
    }


def test_scan_child_of_ts_opt_counts_as_path_search_evidence(db_session: Session):
    """A scan run *from* the TS opt (role=scan_parent, TS opt is the
    parent) must satisfy ``path_search_evidence_present``.

    Regression test: the check must not walk the wrong side of the
    ``scan_parent`` edge (treating the TS opt as the child), so a scan
    run from an already-optimized TS could never make this check pass.
    """
    ts_entry_base = _make_ts_entry(db_session)
    opt_base = _attach_ts_opt_calc(db_session, ts_entry_base)
    _attach_ts_freq_calc(db_session, ts_entry_base, opt_base)
    db_session.refresh(ts_entry_base)
    baseline = evaluate_loaded_transition_state_entry(ts_entry_base, context=_LIST)
    assert baseline.checks["path_search_evidence_present"] is EvidenceOutcome.missing

    ts_entry_scan = _make_ts_entry(db_session)
    opt_scan = _attach_ts_opt_calc(db_session, ts_entry_scan)
    _attach_ts_freq_calc(db_session, ts_entry_scan, opt_scan)
    _attach_scan_child_of_opt(db_session, opt_scan)
    db_session.refresh(ts_entry_scan)
    with_scan = evaluate_loaded_transition_state_entry(ts_entry_scan, context=_LIST)

    assert with_scan.checks["path_search_evidence_present"] is EvidenceOutcome.passed
    assert with_scan.evidence_completeness > baseline.evidence_completeness


def test_scan_child_of_ts_opt_lands_in_source_set(db_session: Session):
    """A scan child of the TS opt (role=scan_parent) must be pulled into
    the general source set, not just satisfy path_search_evidence_present.

    Distinct regression test from
    ``test_scan_child_of_ts_opt_counts_as_path_search_evidence`` above:
    that test's assertion is driven entirely by
    ``_check_ts_path_search_evidence_present``'s own hardcoded
    ``direction="downstream"`` argument to ``_ts_has_dependency_role_link``,
    which does not consult ``_TS_CALC_IS_PARENT_ROLES`` /
    ``_TS_CALC_IS_CHILD_ROLES`` at all -- so it stays green even if
    ``scan_parent`` is put back in the wrong bucket in
    ``_ts_source_calculations``, as long as the check's own direction
    argument is correct. This test instead probes
    ``_ts_source_calculations`` directly (the same way
    ``test_irc_followup_lands_in_source_set`` probes ``irc_followup``):
    the scan child is given no software_release, so if (and only if) the
    bucket move actually landed, the all-source
    ``source_calculation_software_present`` check flips to missing.
    """
    ts_entry_base = _make_ts_entry(db_session)
    opt_base = _attach_ts_opt_calc(db_session, ts_entry_base)
    _attach_ts_freq_calc(db_session, ts_entry_base, opt_base)
    db_session.refresh(ts_entry_base)
    baseline = evaluate_loaded_transition_state_entry(ts_entry_base, context=_LIST)
    assert (
        baseline.checks["source_calculation_software_present"]
        is EvidenceOutcome.passed
    )

    ts_entry_scan = _make_ts_entry(db_session)
    opt_scan = _attach_ts_opt_calc(db_session, ts_entry_scan)
    _attach_ts_freq_calc(db_session, ts_entry_scan, opt_scan)
    _attach_scan_child_of_opt(db_session, opt_scan, software_release_id=None)
    db_session.refresh(ts_entry_scan)
    with_scan = evaluate_loaded_transition_state_entry(ts_entry_scan, context=_LIST)

    assert (
        with_scan.checks["source_calculation_software_present"]
        is EvidenceOutcome.missing
    )


def test_path_search_parent_still_counts_as_path_search_evidence(db_session: Session):
    """A path_search parent reached via optimized_from still passes.

    Companion to the scan_parent regression test above: confirms the fix
    did not disturb the pre-existing (correct) optimized_from direction.
    """
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    _attach_path_search_parent(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.checks["path_search_evidence_present"] is EvidenceOutcome.passed


def test_irc_followup_lands_in_source_set(db_session: Session):
    """A second-leg IRC (role=irc_followup, parent is the TS-owned irc,
    not the TS opt) must still be pulled into the source set.

    Probed indirectly: the followup calc is given no software_release,
    so if (and only if) it is counted in the source set, the all-source
    ``source_calculation_software_present`` check flips to missing.
    Uses two independent TS entries (rather than adding the followup to
    an already-evaluated entry) so neither evaluation observes a
    relationship collection cached stale by the other's earlier read.
    """
    ts_entry_base = _make_ts_entry(db_session)
    opt_base = _attach_ts_opt_calc(db_session, ts_entry_base)
    _attach_ts_freq_calc(db_session, ts_entry_base, opt_base)
    _attach_ts_irc_calc(db_session, ts_entry_base, opt_base)
    db_session.refresh(ts_entry_base)
    baseline = evaluate_loaded_transition_state_entry(ts_entry_base, context=_LIST)
    assert (
        baseline.checks["source_calculation_software_present"]
        is EvidenceOutcome.passed
    )

    ts_entry_fu = _make_ts_entry(db_session)
    opt_fu = _attach_ts_opt_calc(db_session, ts_entry_fu)
    _attach_ts_freq_calc(db_session, ts_entry_fu, opt_fu)
    irc_fu = _attach_ts_irc_calc(db_session, ts_entry_fu, opt_fu)
    _attach_irc_followup(db_session, irc_fu, software_release_id=None)
    db_session.refresh(ts_entry_fu)
    with_followup = evaluate_loaded_transition_state_entry(ts_entry_fu, context=_LIST)

    assert (
        with_followup.checks["source_calculation_software_present"]
        is EvidenceOutcome.missing
    )


def test_source_calc_artifacts_lot_software(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry, artifacts=True)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    _attach_ts_sp_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.checks["source_calculation_lot_present"] is EvidenceOutcome.passed
    assert result.checks["source_calculation_software_present"] is EvidenceOutcome.passed
    assert result.checks["source_calculation_artifacts_present"] is EvidenceOutcome.passed


def test_source_calc_failed_geometry_validation_is_a_warning_not_a_hard_fail(db_session: Session):
    """Rubric v3: an automated geometry-validation ``fail`` is curator attention, never a hard fail."""
    ts_entry = _make_ts_entry(db_session)
    _attach_ts_opt_calc(db_session, ts_entry, geom_validation=ValidationStatus.fail)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is not EvidenceBadge.hard_failed
    assert result.hard_fail_reason is None
    # The signal is demoted, not erased: it stays visible as a warning outcome on the geometry check.
    assert (
        result.checks["geometry_validation_not_failed_for_source_calculations"]
        is EvidenceOutcome.warning
    )


def test_the_source_check_passes_while_one_source_keeps_custody_and_fails_when_none_does(db_session: Session):
    name = "source_calculation_has_non_hard_failed_evidence"
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry, geom_validation=None)
    freq = _attach_ts_freq_calc(db_session, ts_entry, opt)
    break_custody(db_session, opt)
    db_session.refresh(ts_entry)
    mixed = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert mixed.checks[name] is EvidenceOutcome.passed
    assert mixed.hard_fail_reason is None

    break_custody(db_session, freq)
    db_session.refresh(ts_entry)
    none_left = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert none_left.checks[name] is EvidenceOutcome.missing
    assert none_left.hard_fail_reason is HardFailReason.all_source_calculations_hard_failed


def test_all_source_calcs_hard_failed_collapses_to_hard_fail(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    # Single source calc with broken custody → calc-level hard fail.
    opt = _attach_ts_opt_calc(db_session, ts_entry, geom_validation=None)
    break_custody(db_session, opt)
    db_session.flush()
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is EvidenceBadge.hard_failed
    assert (
        result.hard_fail_reason
        is HardFailReason.all_source_calculations_hard_failed
    )


def test_loaded_matches_session_wrapper(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    loaded = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    via_wrapper = evaluate_computed_transition_state_entry(db_session, ts_entry.id)

    # Compare the public envelope (check_results contain non-comparable runner
    # references via the spec, but the check map / counts / label are the
    # public contract). Key order is compared too: the map's insertion order is
    # the rubric's declared check order, and both entrypoints must produce it.
    assert loaded.label is via_wrapper.label
    assert loaded.hard_fail_reason is via_wrapper.hard_fail_reason
    assert loaded.evidence_completeness == via_wrapper.evidence_completeness
    assert loaded.checks == via_wrapper.checks
    assert list(loaded.checks) == list(via_wrapper.checks)


def test_evaluator_does_not_mutate_records(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    pre_status = ts_entry.status
    pre_multiplicity = ts_entry.multiplicity
    pre_charge = ts_entry.charge

    evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)

    assert ts_entry.status is pre_status
    assert ts_entry.multiplicity == pre_multiplicity
    assert ts_entry.charge == pre_charge


def test_session_wrapper_returns_hard_fail_for_missing_id(db_session: Session):
    # An id that no row matches.
    result = evaluate_computed_transition_state_entry(db_session, 9_999_999)
    assert result.label is EvidenceBadge.hard_failed
    assert result.hard_fail_reason is HardFailReason.transition_state_entry_missing
    assert result.record_id == 9_999_999


def test_rubric_metadata_pinned():
    """Pin the public contract of the rubric metadata."""
    assert COMPUTED_TRANSITION_STATE.name == "computed_transition_state"
    # Version 2: the badge's qualifying refs are listed in the structure administrative key, version 2 (under_review
    # ranks equal to not_reviewed). A later change to what a check means is a further version bump.
    assert COMPUTED_TRANSITION_STATE.version == 3
    assert COMPUTED_TRANSITION_STATE.record_type == "transition_state_entry"
    assert len(COMPUTED_TRANSITION_STATE.checks) == 32
    # The undesignated-modes warning sits right after the zero-mode warning and carries no weight.
    names = [c.name for c in COMPUTED_TRANSITION_STATE.checks]
    i = names.index("no_frequency_result_lacks_an_imaginary_mode")
    assert names[i + 1] == "no_frequency_result_has_undesignated_imaginary_modes"
    assert COMPUTED_TRANSITION_STATE.checks[i + 1].kind is EvidenceCheckKind.warning
    # The scoped-assessment warning follows, carries no weight, and is the only check that reads the assessment.
    assert names[i + 2] == "declared_saddle_target_qualifies"
    assert COMPUTED_TRANSITION_STATE.checks[i + 2].kind is EvidenceCheckKind.warning


def test_calculation_dependencies_check_passes_when_freq_linked(db_session: Session):
    ts_entry = _make_ts_entry(db_session)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt)
    db_session.refresh(ts_entry)

    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.checks["calculation_dependencies_present"] is EvidenceOutcome.passed


def test_a_contradicting_result_stays_visible_whether_it_is_older_newer_or_alone(db_session: Session):
    """The contradiction is never hidden behind the representative result's ``passed`` and never certified away."""
    for order in ("zero_older", "zero_newer"):
        ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.validated)
        opt = _attach_ts_opt_calc(db_session, ts_entry)
        counts = (0, 1) if order == "zero_older" else (1, 0)
        for n in counts:
            _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=n, imag_freq_cm1=-500.0 if n else None)
        db_session.refresh(ts_entry)
        result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
        assert result.hard_fail_reason is None, order
        assert result.checks["no_frequency_result_lacks_an_imaginary_mode"] is EvidenceOutcome.warning, order


def test_a_null_count_is_unknown_it_neither_rescues_nor_condemns(db_session: Session):
    """An older zero-mode result plus a newer result with ``n_imag`` null. The unknown newer count must
    not read as a contradiction (the null-skipping representative must not make the entry hard-fail) and must not
    hide the older recorded zero either."""
    ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.validated)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=0, imag_freq_cm1=None)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=None, imag_freq_cm1=None)
    db_session.refresh(ts_entry)
    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.label is not EvidenceBadge.hard_failed and result.hard_fail_reason is None
    assert result.checks["no_frequency_result_lacks_an_imaginary_mode"] is EvidenceOutcome.warning


def test_only_null_counts_say_nothing(db_session: Session):
    ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.validated)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=None, imag_freq_cm1=None)
    db_session.refresh(ts_entry)
    result = evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)
    assert result.checks["no_frequency_result_lacks_an_imaginary_mode"] is EvidenceOutcome.not_applicable


UNDESIGNATED = "no_frequency_result_has_undesignated_imaginary_modes"


def _evaluate_with_freqs(db_session: Session, freqs: list[dict]):
    ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.validated)
    opt = _attach_ts_opt_calc(db_session, ts_entry)
    for kwargs in freqs:
        _attach_ts_freq_calc(db_session, ts_entry, opt, **kwargs)
    db_session.refresh(ts_entry)
    return evaluate_loaded_transition_state_entry(ts_entry, context=_LIST)


def test_an_older_undesignated_result_warns_even_when_a_newer_one_is_clean(db_session: Session):
    """Kills: the runner reads only the representative (latest) result. The newer 1-mode result is representative."""
    result = _evaluate_with_freqs(
        db_session,
        [{"n_imag": 3, "imag_freq_cm1": -100.0}, {"n_imag": 1, "imag_freq_cm1": -550.0}],
    )
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.passed  # representative is clean
    assert result.checks[UNDESIGNATED] is EvidenceOutcome.warning
    assert result.hard_fail_reason is None


def test_a_newer_undesignated_result_warns_too(db_session: Session):
    result = _evaluate_with_freqs(
        db_session,
        [{"n_imag": 1, "imag_freq_cm1": -550.0}, {"n_imag": 2, "imag_freq_cm1": -100.0}],
    )
    assert result.checks[UNDESIGNATED] is EvidenceOutcome.warning


def test_several_imaginary_modes_with_none_designated_warns(db_session: Session):
    result = _evaluate_with_freqs(db_session, [{"n_imag": 4, "imag_freq_cm1": -100.0}])
    assert result.checks[UNDESIGNATED] is EvidenceOutcome.warning


def test_several_imaginary_modes_with_one_designated_does_not_warn(db_session: Session):
    """Kills: firing on ``n_imag > 1`` regardless of the designation."""
    result = _evaluate_with_freqs(
        db_session, [{"n_imag": 3, "imag_freq_cm1": -100.0, "reaction_coordinate_mode_index": 1}]
    )
    assert UNDESIGNATED not in result.checks  # a warning check is recorded only when it fires
    assert result.checks["reaction_coordinate_designated_for_ts"] is EvidenceOutcome.passed


def test_one_imaginary_mode_without_a_designation_does_not_warn(db_session: Session):
    """Kills: the ``>= 2`` threshold drifting to ``>= 1``."""
    result = _evaluate_with_freqs(db_session, [{"n_imag": 1, "imag_freq_cm1": -550.0}])
    assert UNDESIGNATED not in result.checks


def test_zero_imaginary_modes_raise_only_the_existing_warning(db_session: Session):
    result = _evaluate_with_freqs(db_session, [{"n_imag": 0, "imag_freq_cm1": None}])
    assert result.checks["no_frequency_result_lacks_an_imaginary_mode"] is EvidenceOutcome.warning
    assert UNDESIGNATED not in result.checks


def test_only_null_counts_make_the_undesignated_warning_not_applicable_and_null_plus_one_is_absent(
    db_session: Session,
):
    """Kills: a null count treated as 'several'. A null count is unknown: it neither rescues nor condemns."""
    only_null = _evaluate_with_freqs(db_session, [{"n_imag": None, "imag_freq_cm1": None}])
    assert only_null.checks[UNDESIGNATED] is EvidenceOutcome.not_applicable
    null_and_one = _evaluate_with_freqs(
        db_session,
        [{"n_imag": None, "imag_freq_cm1": None}, {"n_imag": 1, "imag_freq_cm1": -550.0}],
    )
    assert UNDESIGNATED not in null_and_one.checks


def test_no_frequency_result_at_all_is_not_applicable(db_session: Session):
    result = _evaluate_with_freqs(db_session, [])
    assert result.checks[UNDESIGNATED] is EvidenceOutcome.not_applicable


def test_the_undesignated_warning_has_zero_weight_and_never_moves_the_label(db_session: Session):
    """Kills: the spec kind changed to optional/required, or a nonzero weight.

    Twin entries: the older result is undesignated (3 modes) in one and designated in the other; the newer, clean,
    representative result is identical, so every required/optional check reads the same. Only the warning differs.
    """
    warned = _evaluate_with_freqs(
        db_session,
        [{"n_imag": 3, "imag_freq_cm1": -100.0}, {"n_imag": 1, "imag_freq_cm1": -550.0}],
    )
    clean = _evaluate_with_freqs(
        db_session,
        [
            {"n_imag": 3, "imag_freq_cm1": -100.0, "reaction_coordinate_mode_index": 1},
            {"n_imag": 1, "imag_freq_cm1": -550.0},
        ],
    )
    assert warned.checks[UNDESIGNATED] is EvidenceOutcome.warning
    assert UNDESIGNATED not in clean.checks
    for field in ("label", "evidence_completeness", "passed_count", "possible_count", "is_certified"):
        assert getattr(warned, field) == getattr(clean, field), field
    assert warned.is_certified is False


def test_the_badge_never_hard_fails_on_a_frequency_result_of_any_shape(db_session: Session):
    """Neither latest-only nor every-result voting is sufficient, so the badge uses neither: no combination of recorded
    counts produces one of the two retired frequency hard fails."""
    retired = {
        HardFailReason.frequency_source_has_zero_imaginary_modes_for_validated_ts,
        HardFailReason.frequency_source_reaction_coordinate_not_designated_for_validated_ts,
    }
    for counts in [(0,), (0, 0), (3,), (0, 3), (None, 0), (1, 0, 3)]:
        ts_entry = _make_ts_entry(db_session, status=TransitionStateEntryStatus.validated)
        opt = _attach_ts_opt_calc(db_session, ts_entry)
        for n in counts:
            _attach_ts_freq_calc(db_session, ts_entry, opt, n_imag=n, imag_freq_cm1=None)
        db_session.refresh(ts_entry)
        assert evaluate_loaded_transition_state_entry(ts_entry, context=_LIST).hard_fail_reason not in retired, counts


def test_ts_dependency_role_buckets_agree_with_enforcement_table():
    """The TS rubric's parent/child role buckets must agree with
    ``_DEPENDENCY_ROLE_TO_PARENT_TYPE`` (the ground-truth direction table
    in ``app/services/calculation_resolution.py``), so the two cannot
    silently drift apart the way ``scan_parent`` once did.

    Both buckets are *fully derived* from the enforcement tables here --
    no role is named by hand as "belongs in bucket X" -- so a change to
    either table's role->type mapping (not just a change to
    ``rubrics.py``) is caught too. Pinning e.g. "irc_followup must be in
    the parent bucket" as a standalone assertion would stay green if
    someone later changed what the *enforcement table* says
    ``irc_followup``'s parent type is; deriving the expected bucket from
    the table itself cannot drift that way.
    """
    from app.services.calculation_resolution import (
        _DEPENDENCY_ROLE_TO_PARENT_TYPE,
        _OPTIMIZED_FROM_PARENT_TYPES,
    )
    from app.services.trust.rubrics import (
        _TS_CALC_IS_CHILD_ROLES,
        _TS_CALC_IS_PARENT_ROLES,
    )

    assert _TS_CALC_IS_CHILD_ROLES.isdisjoint(_TS_CALC_IS_PARENT_ROLES)

    # Parent-side: every role whose enforcement-table parent type is a
    # type a TS-owned calc can itself anchor as -- ``opt`` (the common
    # case: freq_on/single_point_on/irc_start/scan_parent all hang off
    # the TS opt) or ``irc`` (irc_followup's parent is the TS-owned irc
    # reached via irc_start, not the opt directly, but it is still the
    # *parent* side of that edge). Fully derived: this is exactly today's
    # _TS_CALC_IS_PARENT_ROLES with no role named by hand.
    expected_parent_roles = {
        role
        for role, parent_type in _DEPENDENCY_ROLE_TO_PARENT_TYPE.items()
        if parent_type in (CalculationType.opt, CalculationType.irc)
    }
    assert expected_parent_roles, "expected at least one opt/irc-parented role"
    assert _TS_CALC_IS_PARENT_ROLES == expected_parent_roles

    # Child-side: optimized_from is the one role absent from
    # _DEPENDENCY_ROLE_TO_PARENT_TYPE entirely, precisely because its
    # parent type is ambiguous (opt restart-from, or path_search
    # TS-guess) -- validated separately via _OPTIMIZED_FROM_PARENT_TYPES
    # in assert_dependency_role_type_compatible rather than the single-
    # type enforcement table. arkane_source is *also* absent from the
    # table (scientific metadata, no parent-type pin at all) but is not
    # a structural dependency role and must land in neither bucket, so
    # it is excluded explicitly rather than swept in as "not parent-side".
    assert _OPTIMIZED_FROM_PARENT_TYPES, "expected a non-empty parent-type allowlist"
    assert CalculationType.path_search in _OPTIMIZED_FROM_PARENT_TYPES
    assert CalculationType.opt in _OPTIMIZED_FROM_PARENT_TYPES
    roles_outside_enforcement_table = (
        set(CalculationDependencyRole) - set(_DEPENDENCY_ROLE_TO_PARENT_TYPE)
    )
    expected_child_roles = roles_outside_enforcement_table - {
        CalculationDependencyRole.arkane_source
    }
    assert expected_child_roles, "expected at least one role outside the table"
    assert _TS_CALC_IS_CHILD_ROLES == expected_child_roles
    assert CalculationDependencyRole.arkane_source not in (
        _TS_CALC_IS_CHILD_ROLES | _TS_CALC_IS_PARENT_ROLES
    )
