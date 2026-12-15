"""What each barrierless method needs to count as backed, read from stored rows (every expectation is a literal)."""

from __future__ import annotations

import pytest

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
        KineticsArtifact(
            kinetics_id=kinetics.id,
            kind=kind,
            uri="s3://b/x",
            sha256="0" * 64,
            bytes=1,
            filename="f",
            mess_barrier_label="B1" if kind is KineticsArtifactKind.vrc_flux else None,
        )
    )


def _point(session, world, kinetics, ordinal: int, *, on="p1", type=CalculationType.freq, value=None) -> None:
    entry, _ = world.owners[on]
    calc = _calc(session, logged=LOG, type=type, entry=entry)
    session.add(
        KineticsSourceCalculation(
            kinetics_id=kinetics.id,
            calculation_id=calc.id,
            role=KineticsCalculationRole.reaction_path_point,
            path_ordinal=ordinal,
            path_coordinate_angstrom=1.0 + 0.5 * ordinal if value is None else value,
        )
    )


def _build(session, method: RateTreatment, *, files=(), points=(), point_on="p1", point_type=CalculationType.freq, **columns):
    world = _Reaction(session)
    kinetics = world.kinetics(_ENERGIES)
    session.add(KineticsBarrierlessTreatment(kinetics_id=kinetics.id, method=method, **columns))
    for kind in files:
        _file(session, kinetics, kind)
    for ordinal in points:
        _point(session, world, kinetics, ordinal, on=point_on, type=point_type)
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


def test_a_correction_stated_as_none_is_a_stated_level(db_session) -> None:
    _, kinetics = _vrc(db_session, correction_none=True, correction_level_of_theory_id=None)
    assert _evidence(db_session, kinetics) == (WITH_OUTPUTS, [])


def test_optional_files_never_stand_in_for_the_required_ones(db_session) -> None:
    optional = tuple(
        kind
        for kind in KineticsArtifactKind
        if kind not in (KineticsArtifactKind.mess_input, KineticsArtifactKind.vrc_flux)
    )
    _, kinetics = _vrc(db_session, files=optional)
    assert _evidence(db_session, kinetics) == (
        PARTIAL,
        [G.kinetics_barrierless_mess_input_missing, G.kinetics_barrierless_flux_file_missing],
    )
    _, complete = _vrc(
        db_session, files=(KineticsArtifactKind.mess_input, KineticsArtifactKind.vrc_flux, *optional)
    )
    assert _evidence(db_session, complete) == (WITH_OUTPUTS, [])


_COORDINATE = {"path_coordinate_atom_1": 1, "path_coordinate_atom_2": 5}


def test_a_scanned_variational_rate_needs_two_points_and_its_coordinate(db_session) -> None:
    _, two = _build(db_session, RateTreatment.variational_tst_scan, points=(1, 2), **_COORDINATE)
    _, three = _build(db_session, RateTreatment.variational_tst_scan, points=(1, 2, 3), **_COORDINATE)
    _, one = _build(db_session, RateTreatment.variational_tst_scan, points=(1,), **_COORDINATE)
    _, none = _build(db_session, RateTreatment.variational_tst_scan, **_COORDINATE)
    _, no_coordinate = _build(db_session, RateTreatment.variational_tst_scan, points=(1, 2))
    assert _evidence(db_session, two) == (WITH_OUTPUTS, [])
    assert _evidence(db_session, three) == (WITH_OUTPUTS, [])
    assert _evidence(db_session, one) == (PARTIAL, [G.kinetics_barrierless_path_points_not_linked])
    assert _evidence(db_session, none) == (PARTIAL, [G.kinetics_barrierless_path_points_not_linked])
    assert _evidence(db_session, no_coordinate) == (PARTIAL, [G.kinetics_barrierless_path_coordinate_not_stated])


def test_a_variational_rate_with_neither_has_both_gaps(db_session) -> None:
    _, kinetics = _build(db_session, RateTreatment.variational_tst_scan)
    assert _evidence(db_session, kinetics) == (
        PARTIAL,
        [G.kinetics_barrierless_path_points_not_linked, G.kinetics_barrierless_path_coordinate_not_stated],
    )


def test_points_of_a_separated_fragment_or_of_another_type_are_not_the_path(db_session) -> None:
    _, fragment = _build(
        db_session, RateTreatment.variational_tst_scan, points=(1, 2), point_on="r1", **_COORDINATE
    )
    _, not_freq = _build(
        db_session, RateTreatment.variational_tst_scan, points=(1, 2), point_type=CalculationType.sp, **_COORDINATE
    )
    assert _evidence(db_session, fragment) == (PARTIAL, [G.kinetics_barrierless_path_points_not_linked])
    assert _evidence(db_session, not_freq) == (PARTIAL, [G.kinetics_barrierless_path_points_not_linked])


def test_one_ordinal_is_one_point(db_session) -> None:
    world, kinetics = _build(db_session, RateTreatment.variational_tst_scan, points=(1,), **_COORDINATE)
    # Two links with the same ordinal cannot both be stored (a database constraint), so a second ordinal is needed.
    _point(db_session, world, kinetics, 2)
    db_session.flush()
    assert _evidence(db_session, kinetics) == (WITH_OUTPUTS, [])


def test_phase_space_theory_needs_both_parameters(db_session) -> None:
    _, stated = _build(
        db_session,
        RateTreatment.phase_space_theory,
        pst_potential_prefactor_au=12.5,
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
