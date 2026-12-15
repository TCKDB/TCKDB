"""What each barrierless method needs to count as backed, read from stored rows (every expectation is a literal)."""

from __future__ import annotations

import pytest

from app.db.models.calculation import CalculationScanCoordinate
from app.db.models.common import (
    CalculationType,
    CaptureModel,
    EvidenceBasis,
    EvidenceGap,
    KineticsArtifactKind,
    KineticsCalculationRole,
    RateTreatment,
    SubmissionRecordType,
)
from app.db.models.kinetics import KineticsArtifact, KineticsBarrierlessTreatment, KineticsSourceCalculation
from app.services.evidence_basis import derive_evidence
from tests.services.scientific_read._factories import make_lot
from tests.services.test_evidence_basis import LOG, WITH_OUTPUTS, _calc, _Reaction

PARTIAL = EvidenceBasis.partial_calculations
G = EvidenceGap

#: Energies of the reactants and the product, logged: all a barrierless record links beside what its method needs.
_ENERGIES = [("reactant_energy", "r1", LOG), ("reactant_energy", "r2", LOG), ("product_energy", "p1", LOG)]


def _file(session, kinetics, kind: KineticsArtifactKind) -> None:
    session.add(
        KineticsArtifact(kinetics_id=kinetics.id, kind=kind, uri="s3://b/x", sha256="0" * 64, bytes=1, filename="f")
    )


def _build(session, method: RateTreatment, *, files=(), scan=False, scan_kind="bond", high_pressure=None, **columns):
    world = _Reaction(session)
    kinetics = world.kinetics(_ENERGIES)
    session.add(KineticsBarrierlessTreatment(kinetics_id=kinetics.id, method=method, **columns))
    for kind in files:
        _file(session, kinetics, kind)
    if scan:
        entry, _ = world.owners["p1"]
        calc = _calc(session, logged=LOG, type=CalculationType.scan, entry=entry)
        session.add(
            CalculationScanCoordinate(
                calculation_id=calc.id, coordinate_index=1, coordinate_kind=scan_kind, atom1_index=1, atom2_index=2,
                atom3_index=3 if scan_kind in ("angle", "dihedral") else None,
                atom4_index=4 if scan_kind == "dihedral" else None,
            )
        )
        session.add(
            KineticsSourceCalculation(
                kinetics_id=kinetics.id, calculation_id=calc.id, role=KineticsCalculationRole.reaction_path_scan
            )
        )
    session.flush()
    return world, kinetics


def _evidence(session, kinetics):
    result = derive_evidence(session, SubmissionRecordType.kinetics, [kinetics.id])[kinetics.id]
    return result.basis, list(result.gaps)


def _vrc(session, **overrides):
    lot = make_lot(session)
    columns = {
        "sampling_level_of_theory_id": lot.id,
        "correction_level_of_theory_id": lot.id,
        "correction_potential_used": True,
        "dynamical_correction_factor": 0.85,
    }
    columns.update(overrides)
    files = columns.pop("files", (KineticsArtifactKind.mess_input, KineticsArtifactKind.vrc_flux))
    return _build(session, RateTreatment.vrc_tst, files=files, **columns)


def test_a_complete_vrc_tst_record_is_backed_without_a_transition_state(db_session) -> None:
    _, kinetics = _vrc(db_session)
    assert _evidence(db_session, kinetics) == (WITH_OUTPUTS, [])


@pytest.mark.parametrize(
    ("overrides", "gap"),
    [
        ({"files": (KineticsArtifactKind.vrc_flux,)}, G.kinetics_barrierless_mess_input_missing),
        ({"files": (KineticsArtifactKind.mess_input,)}, G.kinetics_barrierless_flux_file_missing),
        ({"sampling_level_of_theory_id": None}, G.kinetics_barrierless_sampling_level_not_stated),
        ({"correction_level_of_theory_id": None}, G.kinetics_barrierless_correction_level_not_stated),
        ({"dynamical_correction_factor": None}, G.kinetics_barrierless_correction_factor_not_stated),
    ],
    ids=["mess-input", "flux", "sampling-level", "correction-level", "factor"],
)
def test_each_item_vrc_tst_needs_is_its_own_gap(db_session, overrides, gap) -> None:
    _, kinetics = _vrc(db_session, **overrides)
    assert _evidence(db_session, kinetics) == (PARTIAL, [gap])


def test_no_correction_potential_needs_no_correction_level(db_session) -> None:
    _, kinetics = _vrc(db_session, correction_potential_used=False, correction_level_of_theory_id=None)
    assert _evidence(db_session, kinetics) == (WITH_OUTPUTS, [])


def test_a_scanned_variational_rate_needs_its_scan(db_session) -> None:
    _, with_scan = _build(db_session, RateTreatment.variational_tst_scan, scan=True)
    _, without = _build(db_session, RateTreatment.variational_tst_scan)
    assert _evidence(db_session, with_scan) == (WITH_OUTPUTS, [])
    assert _evidence(db_session, without) == (PARTIAL, [G.kinetics_barrierless_scan_not_linked])


def test_a_dihedral_scan_is_not_a_scan_along_a_bond(db_session) -> None:
    _, kinetics = _build(db_session, RateTreatment.variational_tst_scan, scan=True, scan_kind="dihedral")
    assert _evidence(db_session, kinetics) == (PARTIAL, [G.kinetics_barrierless_scan_not_linked])


def test_phase_space_theory_needs_both_parameters(db_session) -> None:
    _, stated = _build(
        db_session,
        RateTreatment.phase_space_theory,
        pst_potential_prefactor_hartree_bohr_n=12.5,
        pst_potential_exponent=6,
    )
    _, missing = _build(db_session, RateTreatment.phase_space_theory, pst_potential_exponent=6)
    assert _evidence(db_session, stated) == (WITH_OUTPUTS, [])
    assert _evidence(db_session, missing) == (PARTIAL, [G.kinetics_barrierless_model_parameters_not_stated])


@pytest.mark.parametrize(
    ("columns", "gaps"),
    [
        ({"capture_model": CaptureModel.langevin, "capture_polarizability_angstrom3": 2.6}, []),
        (
            {
                "capture_model": CaptureModel.su_chesnavich,
                "capture_polarizability_angstrom3": 2.6,
                "capture_dipole_debye": 1.8,
            },
            [],
        ),
        ({"capture_model": CaptureModel.su_chesnavich, "capture_polarizability_angstrom3": 2.6}, ["model"]),
        ({"capture_model": CaptureModel.langevin}, ["model"]),
        ({}, ["model"]),
    ],
    ids=["langevin", "dipole-model-complete", "dipole-model-without-dipole", "no-polarizability", "nothing"],
)
def test_capture_needs_what_its_model_needs(db_session, columns, gaps) -> None:
    _, kinetics = _build(db_session, RateTreatment.capture, **columns)
    expected = [G.kinetics_barrierless_model_parameters_not_stated] if gaps else []
    assert _evidence(db_session, kinetics) == (PARTIAL if gaps else WITH_OUTPUTS, expected)


def test_an_inverse_laplace_transform_is_backed_only_if_its_cited_rate_is(db_session) -> None:
    _, backed = _vrc(db_session)
    _, unbacked = _vrc(db_session, files=())
    _, on_backed = _build(db_session, RateTreatment.inverse_laplace_transform, high_pressure_kinetics_id=backed.id)
    _, on_unbacked = _build(db_session, RateTreatment.inverse_laplace_transform, high_pressure_kinetics_id=unbacked.id)
    _, uncited = _build(db_session, RateTreatment.inverse_laplace_transform)
    assert _evidence(db_session, on_backed) == (WITH_OUTPUTS, [])
    assert _evidence(db_session, on_unbacked) == (PARTIAL, [G.kinetics_barrierless_high_pressure_rate_not_backed])
    assert _evidence(db_session, uncited) == (PARTIAL, [G.kinetics_barrierless_high_pressure_rate_not_cited])


def test_a_chain_of_transforms_is_not_backed(db_session) -> None:
    _, backed = _vrc(db_session)
    _, first = _build(db_session, RateTreatment.inverse_laplace_transform, high_pressure_kinetics_id=backed.id)
    _, second = _build(db_session, RateTreatment.inverse_laplace_transform, high_pressure_kinetics_id=first.id)
    assert _evidence(db_session, second) == (PARTIAL, [G.kinetics_barrierless_high_pressure_rate_not_backed])


def test_a_record_without_a_treatment_has_no_barrierless_gaps(db_session) -> None:
    kinetics = _Reaction(db_session).kinetics(_ENERGIES)
    assert _evidence(db_session, kinetics)[1] == []
