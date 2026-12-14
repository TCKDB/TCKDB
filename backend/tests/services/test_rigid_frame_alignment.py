"""Rigid alignment of one atom frame onto another, and the block-wise rotation of a Hessian."""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.chemistry.normal_modes import (
    atomic_mass,
    rigid_body_subspace,
    solve_vibrational_modes,
    unpack_lower_triangle,
)
from app.chemistry.rigid_frame_alignment import align_frame, rotate_cartesian_hessian

#: CH3OH-like: C, O, then four H (Angstrom).
ELEMENTS = ["C", "O", "H", "H", "H", "H"]
CH3OH = np.array(
    [
        [-0.0467, 0.6643, 0.0000],
        [-0.0467, -0.7527, 0.0000],
        [-1.0864, 0.9926, 0.0000],
        [0.4474, 1.0786, 0.8895],
        [0.4474, 1.0786, -0.8895],
        [0.8644, -1.0719, 0.0000],
    ]
)
#: A chiral, non-planar five-atom case: C with H, F, Cl, Br.
CHFClBr = np.array(
    [
        [0.0, 0.0, 0.0],
        [0.0, 0.0, 1.09],
        [1.30, 0.0, -0.45],
        [-0.85, 1.50, -0.60],
        [-0.95, -1.70, -0.80],
    ]
)


def _rotation(axis, degrees: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=float)
    axis = axis / np.linalg.norm(axis)
    theta = math.radians(degrees)
    skew = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + math.sin(theta) * skew + (1.0 - math.cos(theta)) * (skew @ skew)


def _pack(matrix: np.ndarray) -> list[float]:
    rows, cols = np.tril_indices(matrix.shape[0])
    return [float(v) for v in matrix[rows, cols]]


def _spring_hessian(coords: np.ndarray, k: float = 0.3) -> np.ndarray:
    """All-pairs harmonic springs at rest length: translation- and rotation-invariant, exact at this geometry."""
    n = len(coords)
    hessian = np.zeros((3 * n, 3 * n))
    for i in range(n):
        for j in range(i + 1, n):
            u = coords[i] - coords[j]
            u = u / np.linalg.norm(u)
            block = k * np.outer(u, u)
            hessian[3 * i : 3 * i + 3, 3 * i : 3 * i + 3] += block
            hessian[3 * j : 3 * j + 3, 3 * j : 3 * j + 3] += block
            hessian[3 * i : 3 * i + 3, 3 * j : 3 * j + 3] -= block
            hessian[3 * j : 3 * j + 3, 3 * i : 3 * i + 3] -= block
    return hessian


def _frequencies(hessian: np.ndarray, coords: np.ndarray, elements: list[str]) -> np.ndarray:
    masses = [atomic_mass(e, None) for e in elements]
    modes = solve_vibrational_modes(hessian, masses, rigid_body_subspace(coords, masses))
    return np.array([m.frequency_cm1 for m in modes])


def test_align_frame_recovers_a_065_degree_rotation() -> None:
    rotation = _rotation((1.0, 0.3, 0.2), 0.65)
    moved = CH3OH @ rotation.T
    # moved -> original is the inverse rotation; moved is the "artifact", CH3OH the "bound" frame.
    fit = align_frame(moved, CH3OH, atol=1e-3)
    assert fit.angle_deg == pytest.approx(0.65, abs=1e-6)
    assert fit.max_deviation_angstrom < 1e-9
    assert fit.rms_deviation_angstrom < 1e-9
    assert fit.mirror_fits is False
    assert np.linalg.det(fit.rotation) == pytest.approx(1.0)
    assert np.allclose(fit.rotation, rotation.T, atol=1e-10)


def test_align_frame_recovers_a_rotation_plus_translation() -> None:
    rotation = _rotation((0.0, 0.0, 1.0), 90.0)
    moved = CH3OH @ rotation.T + np.array([1.0, -2.0, 0.5])
    fit = align_frame(moved, CH3OH, atol=1e-3)
    assert fit.angle_deg == pytest.approx(90.0, abs=1e-6)
    assert fit.max_deviation_angstrom < 1e-9


def test_a_translation_alone_has_a_zero_angle() -> None:
    fit = align_frame(CH3OH + 1.0, CH3OH, atol=1e-3)
    assert fit.angle_deg == pytest.approx(0.0, abs=1e-6)
    assert fit.max_deviation_angstrom < 1e-9


def test_a_chiral_mirror_image_is_not_fitted_by_a_proper_rotation() -> None:
    mirror = CHFClBr * np.array([1.0, 1.0, -1.0])
    fit = align_frame(mirror, CHFClBr, atol=1e-3)
    assert fit.max_deviation_angstrom > 0.1
    assert fit.mirror_fits is True
    assert np.linalg.det(fit.rotation) == pytest.approx(1.0)


def test_a_planar_mirror_image_is_fitted_by_a_proper_rotation() -> None:
    planar = np.array([[0.0, 0.0, 0.0], [1.2, 0.0, 0.0], [-0.55, 0.95, 0.0], [-0.55, -0.95, 0.0]])
    mirror = planar * np.array([1.0, 1.0, -1.0])
    fit = align_frame(mirror, planar, atol=1e-3)
    assert fit.max_deviation_angstrom < 1e-9
    assert fit.mirror_fits is False


def test_a_real_difference_leaves_a_residual() -> None:
    moved = CH3OH @ _rotation((1.0, 0.3, 0.2), 0.65).T
    moved[5, 0] += 0.02
    fit = align_frame(moved, CH3OH, atol=1e-3)
    assert 0.01 < fit.max_deviation_angstrom < 0.03


def test_a_single_atom_gets_the_identity_rotation() -> None:
    fit = align_frame(np.array([[1.0, 2.0, 3.0]]), np.array([[0.0, 0.0, 0.0]]), atol=1e-3)
    assert np.allclose(fit.rotation, np.eye(3))
    assert fit.angle_deg == 0.0
    assert fit.max_deviation_angstrom == 0.0


def test_block_rotation_matches_an_independent_per_block_reference() -> None:
    rotation = _rotation((0.0, 0.0, 1.0), 90.0)
    rng = np.random.default_rng(7)
    raw = rng.normal(size=(6, 6))
    hessian = 0.5 * (raw + raw.T)
    rotated = unpack_lower_triangle(rotate_cartesian_hessian(_pack(hessian), 2, rotation), 2)

    reference = np.zeros((6, 6))
    for i in range(2):
        for j in range(2):
            block = hessian[3 * i : 3 * i + 3, 3 * j : 3 * j + 3]
            expected = np.zeros((3, 3))
            for a in range(3):
                for b in range(3):
                    for c in range(3):
                        for d in range(3):
                            expected[a, b] += rotation[a, c] * block[c, d] * rotation[b, d]
            reference[3 * i : 3 * i + 3, 3 * j : 3 * j + 3] = expected
    assert np.allclose(rotated, reference, atol=1e-14)
    kron = np.kron(np.eye(2), rotation)
    assert np.allclose(rotated, kron @ hessian @ kron.T, atol=1e-14)


def test_rotated_spring_hessian_equals_one_built_at_the_bound_geometry_and_keeps_its_frequencies() -> None:
    rotation = _rotation((1.0, 0.3, 0.2), 37.0)
    artifact_frame = CH3OH @ rotation.T + np.array([0.4, 0.1, -0.9])
    fit = align_frame(artifact_frame, CH3OH, atol=1e-3)
    at_artifact = _spring_hessian(artifact_frame)

    rotated = unpack_lower_triangle(rotate_cartesian_hessian(_pack(at_artifact), 6, fit.rotation), 6)

    assert np.allclose(rotated, _spring_hessian(CH3OH), atol=1e-12)
    assert np.allclose(
        _frequencies(rotated, CH3OH, ELEMENTS), _frequencies(at_artifact, artifact_frame, ELEMENTS), atol=1e-8
    )
