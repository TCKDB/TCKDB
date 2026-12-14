"""A Hessian whose frame differs from the bound input geometry only by a rigid motion is stored, rotated into it.

Inputs are synthesised ORCA ``.hess`` texts: a spring-network Hessian (exact at any geometry, translation- and
rotation-invariant) written at a rotated "artifact" frame, with the calculation's input geometry as the frame to bind to.
"""

from __future__ import annotations

import base64

import numpy as np
import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

from app.chemistry.normal_modes import (
    FRAME_CONSISTENCY_TOLERANCE_CM1,
    atomic_mass,
    rigid_body_curvature_cm1,
    rigid_body_subspace,
    solve_vibrational_modes,
    unpack_lower_triangle,
)
from app.db.models.calculation import Calculation, CalculationHessian
from app.db.models.common import ArtifactKind
from app.schemas.fragments.artifact import ArtifactIn
from app.services import hessian_extraction
from app.services.hessian_parsing import BOHR_TO_ANGSTROM, parse_orca_hess_force_constants
from tests.services.test_hessian_and_scan_geometry_checks import (
    _LOT,
    _SOFTWARE,
    _USER_ID,
    _bundle,
    _geom,
    _hessian_rows,
    _isolated_session,
    _upload,
)
from tests.services.test_rigid_frame_alignment import CH3OH, ELEMENTS, CHFClBr, _rotation, _spring_hessian

ALIGNED = "hessian_frame_aligned_to_input_geometry"
MISMATCH = "hessian_not_stored_geometry_mismatch"
CHFCLBR_ELEMENTS = ["C", "H", "F", "Cl", "Br"]


def _xyz(elements: list[str], coords: np.ndarray) -> str:
    rows = "\n".join(f"{e} {x:.10f} {y:.10f} {z:.10f}" for e, (x, y, z) in zip(elements, coords, strict=True))
    return f"{len(elements)}\nbound\n{rows}"


def _hess_text(elements: list[str], coords: np.ndarray, hessian: np.ndarray) -> str:
    """An ORCA ``.hess``: the full matrix in five-column blocks and the ``$atoms`` frame in bohr."""
    dim = hessian.shape[0]
    lines = ["$orca_hessian_file", "", "$hessian", str(dim)]
    for start in range(0, dim, 5):
        cols = range(start, min(start + 5, dim))
        lines.append("".join(f"{c:>24d}" for c in cols))
        for row in range(dim):
            lines.append(f"{row:>5d}" + "".join(f"{hessian[row, c]:>24.14E}" for c in cols))
    lines += ["", "$atoms", str(len(elements))]
    for element, (x, y, z) in zip(elements, coords, strict=True):
        lines.append(
            f"{element:<3s} {atomic_mass(element, None):>14.6f} "
            + " ".join(f"{v / BOHR_TO_ANGSTROM:>22.14f}" for v in (x, y, z))
        )
    return "\n".join(lines) + "\n"


def _artifact(text: str) -> ArtifactIn:
    return ArtifactIn(
        kind=ArtifactKind.hessian, filename="job.hess", content_base64=base64.b64encode(text.encode()).decode()
    )


def _freq_calc(session, *, smiles: str, xyz: str) -> Calculation:
    _upload(
        session,
        _bundle(
            smiles=smiles,
            multiplicity=1,
            conformer_xyz=xyz,
            additional=[
                {
                    "key": "freq0",
                    "type": "freq",
                    "software_release": _SOFTWARE,
                    "level_of_theory": _LOT,
                    "freq_result": {"n_imag": 0, "zpe_hartree": 0.05},
                    "input_geometries": [_geom(xyz)],
                }
            ],
        ),
    )
    session.flush()
    return session.scalars(
        select(Calculation).where(Calculation.created_by == _USER_ID, Calculation.type == "freq")
    ).one()


def _hook(session, calc, text: str):
    return hessian_extraction.try_extract_hessian_from_artifact_upload(session, calc, _artifact(text))


def _stored(session) -> np.ndarray:
    row = session.scalars(select(CalculationHessian)).one()
    return unpack_lower_triangle(row.lower_triangle_hartree_bohr2, row.natoms)


def _frequencies(hessian: np.ndarray, coords: np.ndarray, elements: list[str]) -> np.ndarray:
    masses = [atomic_mass(e, None) for e in elements]
    modes = solve_vibrational_modes(hessian, masses, rigid_body_subspace(coords, masses))
    return np.array([m.frequency_cm1 for m in modes])


def _artifact_frame(rotation: np.ndarray, shift=(0.0, 0.0, 0.0)) -> np.ndarray:
    return CH3OH @ rotation.T + np.asarray(shift)


def _methanol_case(rotation: np.ndarray, shift=(0.0, 0.0, 0.0)):
    moved = _artifact_frame(rotation, shift)
    return moved, _hess_text(ELEMENTS, moved, _spring_hessian(moved))


def test_a_065_degree_rotated_hess_is_stored_with_the_aligned_warning(db_conn) -> None:
    moved, text = _methanol_case(_rotation((1.0, 0.3, 0.2), 0.65))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))
        # The frame sits outside the lab-frame tolerance, so only the alignment can store it.
        assert float(np.abs(moved - CH3OH).max()) > hessian_extraction._COORD_ATOL_ANGSTROM

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == ALIGNED
        assert warning.context["rotation_angle_deg"] == pytest.approx(0.65, abs=1e-3)
        assert warning.context["max_deviation_angstrom"] < 1e-6
        assert warning.context["rms_deviation_angstrom"] < 1e-6
        assert warning.context["tolerance_angstrom"] == 0.001
        assert warning.context["depositor_supplied"] == {"artifact_filename": "job.hess"}
        assert warning.message == render_message(ALIGNED, warning.context)
        assert "0.65" in warning.message
        assert "job.hess" not in warning.message

        stored = _stored(session)
        assert np.allclose(stored, _spring_hessian(CH3OH), atol=1e-9)
        masses = [atomic_mass(e, None) for e in ELEMENTS]
        curvature = rigid_body_curvature_cm1(stored, masses, rigid_body_subspace(CH3OH, masses))
        assert max(abs(c) for c in curvature) < FRAME_CONSISTENCY_TOLERANCE_CM1
        assert np.allclose(_frequencies(stored, CH3OH, ELEMENTS), _frequencies(_spring_hessian(moved), moved, ELEMENTS), atol=1e-6)


def test_a_90_degree_rotated_hess_is_stored_and_its_frequencies_match(db_conn) -> None:
    moved, text = _methanol_case(_rotation((0.2, 0.5, 1.0), 90.0))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == ALIGNED
        assert warning.context["rotation_angle_deg"] == pytest.approx(90.0, abs=1e-3)
        stored = _stored(session)
        masses = [atomic_mass(e, None) for e in ELEMENTS]
        subspace = rigid_body_subspace(CH3OH, masses)
        assert max(abs(c) for c in rigid_body_curvature_cm1(stored, masses, subspace)) < FRAME_CONSISTENCY_TOLERANCE_CM1
        # Left in the artifact frame, the same matrix is inconsistent with the bound geometry.
        unrotated = _spring_hessian(moved)
        assert max(abs(c) for c in rigid_body_curvature_cm1(unrotated, masses, subspace)) > FRAME_CONSISTENCY_TOLERANCE_CM1
        assert np.allclose(_frequencies(stored, CH3OH, ELEMENTS), _frequencies(unrotated, moved, ELEMENTS), atol=1e-6)


def test_a_translated_frame_is_stored_with_zero_angle(db_conn) -> None:
    moved, text = _methanol_case(np.eye(3), shift=(1.0, -2.0, 0.5))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == ALIGNED
        assert warning.context["rotation_angle_deg"] == pytest.approx(0.0, abs=1e-3)
        assert np.allclose(_stored(session), _spring_hessian(CH3OH), atol=1e-9)
        assert "only by a translation" in warning.message
        assert "rotation of" not in warning.message


def test_one_atom_moved_002_after_rotation_is_refused_with_the_residual(db_conn) -> None:
    moved = _artifact_frame(_rotation((1.0, 0.3, 0.2), 0.65))
    moved[5, 0] += 0.02
    text = _hess_text(ELEMENTS, moved, _spring_hessian(moved))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == MISMATCH
        assert warning.context["reason"] == "frame"
        assert 0.01 < warning.context["aligned_max_deviation_angstrom"] < 0.03
        assert warning.context["tolerance_angstrom"] == 0.001
        assert warning.context["reflection"] is False
        assert "0.0" in warning.message and "0.001" in warning.message
        assert _hessian_rows(session) == 0


def test_a_mirror_image_is_refused_as_a_reflection(db_conn) -> None:
    mirror = CHFClBr * np.array([1.0, 1.0, -1.0])
    text = _hess_text(CHFCLBR_ELEMENTS, mirror, _spring_hessian(mirror))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="C(F)(Cl)Br", xyz=_xyz(CHFCLBR_ELEMENTS, CHFClBr))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == MISMATCH
        assert warning.context["reason"] == "frame"
        assert warning.context["reflection"] is True
        assert "mirror image" in warning.message
        assert _hessian_rows(session) == 0


def test_a_rotated_copy_of_the_same_chiral_case_is_stored(db_conn) -> None:
    """The refusal above is the mirror, not the molecule: the proper rotation of this geometry binds."""
    moved = CHFClBr @ _rotation((0.3, 1.0, 0.1), 40.0).T
    text = _hess_text(CHFCLBR_ELEMENTS, moved, _spring_hessian(moved))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="C(F)(Cl)Br", xyz=_xyz(CHFCLBR_ELEMENTS, CHFClBr))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == ALIGNED
        assert np.allclose(_stored(session), _spring_hessian(CHFClBr), atol=1e-9)


def test_swapped_element_order_is_refused_without_an_alignment(db_conn) -> None:
    swapped = ["C", "O", "H", "H", "H", "H"]
    swapped[0], swapped[1] = swapped[1], swapped[0]
    text = _hess_text(swapped, CH3OH, _spring_hessian(CH3OH))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == MISMATCH
        assert warning.context["reason"] == "frame"
        assert "aligned_max_deviation_angstrom" not in warning.context
        assert warning.context["tolerance_angstrom"] == 0.001
        assert "different atoms or atom order" in warning.message
        assert _hessian_rows(session) == 0


def test_an_aligned_frame_refused_by_the_composition_guard_returns_only_the_refusal(db_conn, monkeypatch) -> None:
    """The aligned warning is for a stored matrix only: a refused insert gives the refusal, never both."""
    from app.api.error_contract import CodedValueError

    def refuse(*args, **kwargs):
        raise CodedValueError("calculation_geometry_composition_mismatch", "refused")

    monkeypatch.setattr(hessian_extraction, "assert_calculation_geometry_composition", refuse)
    _, text = _methanol_case(_rotation((1.0, 0.3, 0.2), 0.65))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        warning = _hook(session, calc, text)

        assert warning is not None and warning.code == MISMATCH
        assert warning.context["reason"] == "species_contradiction"
        assert _hessian_rows(session) == 0


def test_an_aligned_frame_that_loses_the_unique_race_returns_no_warning(db_conn, monkeypatch) -> None:
    """Another request stored this calculation's Hessian first: nothing was stored here, so nothing is reported."""
    from sqlalchemy.exc import IntegrityError

    class _Orig(Exception):
        sqlstate = "23505"

    def lose(*args, **kwargs):
        raise IntegrityError("INSERT", {}, _Orig())

    monkeypatch.setattr(hessian_extraction, "CalculationHessian", lose)
    _, text = _methanol_case(_rotation((1.0, 0.3, 0.2), 0.65))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        assert _hook(session, calc, text) is None
        assert _hessian_rows(session) == 0


def test_a_matching_frame_gives_no_warning_and_an_identical_matrix(db_conn) -> None:
    text = _hess_text(ELEMENTS, CH3OH, _spring_hessian(CH3OH))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        assert _hook(session, calc, text) is None

        row = session.scalars(select(CalculationHessian)).one()
        assert row.lower_triangle_hartree_bohr2 == parse_orca_hess_force_constants(text)[1]


def test_a_frame_inside_the_lab_tolerance_is_stored_unrotated(db_conn) -> None:
    """A small rotation that already passes the lab-frame check is bound as it is, with no warning."""
    moved, text = _methanol_case(_rotation((1.0, 0.3, 0.2), 0.1))
    assert 0.0005 < float(np.abs(moved - CH3OH).max()) < hessian_extraction._COORD_ATOL_ANGSTROM
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))

        assert _hook(session, calc, text) is None

        row = session.scalars(select(CalculationHessian)).one()
        assert row.lower_triangle_hartree_bohr2 == parse_orca_hess_force_constants(text)[1]


def test_a_hessian_already_stored_is_left_alone_without_a_warning(db_conn) -> None:
    """Only a store this request made is reported."""
    _, text = _methanol_case(_rotation((1.0, 0.3, 0.2), 0.65))
    with _isolated_session(db_conn) as session:
        calc = _freq_calc(session, smiles="CO", xyz=_xyz(ELEMENTS, CH3OH))
        assert _hook(session, calc, text) is not None
        assert _hook(session, calc, text) is None
        assert _hessian_rows(session) == 1
