"""Superpose one atom frame on another by a proper rotation, and rotate a Cartesian Hessian with it.

Pure numerics, no database. A Hessian is unchanged by translation and transforms under a rigid rotation ``R`` of the
frame as ``H' = (I_N kron R) H (I_N kron R)^T``, so a matrix printed in one orientation can be rewritten in another
without changing a frequency.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from app.chemistry.normal_modes import unpack_lower_triangle


@dataclass(frozen=True)
class FrameAlignment:
    """The best proper rotation of ``moving`` onto ``fixed`` and what is left over after it.

    ``rotation`` maps a centred ``moving`` atom ``p`` to ``rotation @ p``, which is then compared with the centred
    ``fixed`` atom. ``mirror_fits`` is true when the proper fit is not within ``atol`` but a mirror image of
    ``moving`` is: the frames differ by a reflection, not by a motion.
    """

    rotation: np.ndarray
    angle_deg: float
    max_deviation_angstrom: float
    rms_deviation_angstrom: float
    mirror_fits: bool


def _kabsch(moving: np.ndarray, fixed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The proper rotation ``R`` minimising ``|fixed - R moving|`` for centred ``(N, 3)`` frames, and the per-atom residuals."""
    if len(moving) < 2:
        rotation = np.eye(3)
    else:
        left, _, right = np.linalg.svd(moving.T @ fixed)
        sign = 1.0 if np.linalg.det(right.T @ left.T) >= 0.0 else -1.0
        rotation = right.T @ np.diag([1.0, 1.0, sign]) @ left.T
    residuals = np.linalg.norm(fixed - moving @ rotation.T, axis=1)
    return rotation, residuals


def _angle_deg(rotation: np.ndarray) -> float:
    """The rotation angle, from ``sin`` and ``cos`` together so a small angle keeps its digits."""
    sine = 0.5 * float(np.linalg.norm([rotation[2, 1] - rotation[1, 2], rotation[0, 2] - rotation[2, 0], rotation[1, 0] - rotation[0, 1]]))
    return math.degrees(math.atan2(sine, 0.5 * (float(np.trace(rotation)) - 1.0)))


def align_frame(moving: np.ndarray, fixed: np.ndarray, *, atol: float) -> FrameAlignment:
    """Centre both ``(N, 3)`` frames (Angstrom, same atom order) and fit a proper rotation of ``moving`` onto ``fixed``.

    The residual is the per-atom Euclidean distance after the fit. A reflection is never applied; ``mirror_fits``
    reports whether one would have fitted within ``atol``.
    """
    moving = np.asarray(moving, dtype=float)
    fixed = np.asarray(fixed, dtype=float)
    if moving.shape != fixed.shape or moving.ndim != 2 or moving.shape[1] != 3:
        raise ValueError(f"frames must both be (N, 3), got {moving.shape} and {fixed.shape}")
    moving_c = moving - moving.mean(axis=0)
    fixed_c = fixed - fixed.mean(axis=0)

    rotation, residuals = _kabsch(moving_c, fixed_c)
    maximum = float(residuals.max())
    mirror_fits = False
    if maximum > atol:
        _, mirrored = _kabsch(-moving_c, fixed_c)
        mirror_fits = float(mirrored.max()) <= atol
    return FrameAlignment(
        rotation=rotation,
        angle_deg=_angle_deg(rotation),
        max_deviation_angstrom=maximum,
        rms_deviation_angstrom=float(math.sqrt(float(np.mean(residuals**2)))),
        mirror_fits=mirror_fits,
    )


def rotate_cartesian_hessian(packed: Sequence[float], natoms: int, rotation: np.ndarray) -> list[float]:
    """The packed lower triangle of ``(I_N kron R) H (I_N kron R)^T`` for a packed Cartesian Hessian ``H``."""
    hessian = unpack_lower_triangle(packed, natoms)
    block = np.kron(np.eye(natoms), np.asarray(rotation, dtype=float))
    rotated = block @ hessian @ block.T
    rotated = 0.5 * (rotated + rotated.T)
    rows, cols = np.tril_indices(3 * natoms)
    return [float(value) for value in rotated[rows, cols]]
