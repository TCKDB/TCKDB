"""The thermal enthalpy increment H(T) - H(0 K) of one molecule from its rigid-rotor harmonic-oscillator model.

Translation contributes 5/2 RT (the PV term included). Rotation contributes RT for a linear molecule and 3/2 RT for a
nonlinear one, treated classically (about 0.2 kJ/mol high for H2 at 298 K, negligible for heavier molecules).
Vibration contributes sum N_A h nu / (exp(h nu / kT) - 1) over the modes with no zero-point term, because H(0 K) already
holds the zero-point energy. Electronic levels contribute their Boltzmann-weighted mean energy above the ground level.
Constants are CODATA 2018 (R = 8.314462618 J/mol/K, hc/k = 1.438776877 cm K).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import exp, expm1

GAS_CONSTANT_KJ_MOL_K = 8.314462618e-3
SECOND_RADIATION_CONSTANT_CM_K = 1.438776877
T298_K = 298.15

ATOM, LINEAR, NONLINEAR = "atom", "linear", "nonlinear"


@dataclass(frozen=True)
class ThermalIncrement:
    """The four terms of H(T) - H(0 K) in kJ/mol."""

    translation: float
    rotation: float
    vibration: float
    electronic: float

    @property
    def total(self) -> float:
        return self.translation + self.rotation + self.vibration + self.electronic


def thermal_increment(
    shape: str,
    frequencies_cm1: Sequence[float],
    electronic_levels: Sequence[tuple[float, int]] = (),
    temperature_k: float = T298_K,
) -> ThermalIncrement:
    """``shape`` is ``atom``, ``linear`` or ``nonlinear``; every frequency is positive; levels are (cm^-1, degeneracy)."""
    rt = GAS_CONSTANT_KJ_MOL_K * temperature_k
    rotation = {ATOM: 0.0, LINEAR: 1.0, NONLINEAR: 1.5}[shape] * rt
    vibration = 0.0
    for nu in frequencies_cm1:
        x = SECOND_RADIATION_CONSTANT_CM_K * nu / temperature_k
        vibration += rt * x / expm1(x)
    return ThermalIncrement(2.5 * rt, rotation, vibration, _electronic(electronic_levels, temperature_k))


def _electronic(levels: Sequence[tuple[float, int]], temperature_k: float) -> float:
    if not levels:
        return 0.0
    ground = min(e for e, _ in levels)
    weights = [g * exp(-SECOND_RADIATION_CONSTANT_CM_K * (e - ground) / temperature_k) for e, g in levels]
    energies = [SECOND_RADIATION_CONSTANT_CM_K * (e - ground) * GAS_CONSTANT_KJ_MOL_K for e, _ in levels]
    return sum(w * energy for w, energy in zip(weights, energies, strict=True)) / sum(weights)
