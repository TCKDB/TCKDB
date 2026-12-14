"""Pure evaluation of pressure-dependent k(T,P) from stored PDep fits.

Two parameterizations are supported, matching what
``app/db/models/network_pdep.py`` (``NetworkKineticsChebyshev`` /
``NetworkKineticsPlog``) actually stores:

* **Chebyshev** — a double Chebyshev-polynomial expansion of ``log10 k``
  (or, when ``stores_log10_k is False``, of ``k`` directly) in two
  *reduced* variables, one for temperature and one for pressure. Reduced
  variables map the fit's own ``[Tmin, Tmax]`` / ``[Pmin, Pmax]`` onto
  ``[-1, 1]``. This is the convention used throughout the pressure-
  dependent-kinetics literature and by every mainstream combustion-kinetics
  tool that reads Chebyshev PDep blocks — Chemkin, Cantera, and RMG/Arkane
  all implement the identical mapping:

      T̃ = (2/T − 1/Tmin − 1/Tmax) / (1/Tmax − 1/Tmin)
      P̃ = (2 log10(P) − log10(Pmin) − log10(Pmax)) / (log10(Pmax) − log10(Pmin))
      log10 k(T, P) = Σ_i Σ_j α_ij · φ_i(T̃) · φ_j(P̃)

  where ``φ_n`` is the Chebyshev polynomial of the first kind and ``α``
  is indexed ``[temperature_order][pressure_order]`` — the same axis
  order the read surface projects
  (``NetworkKineticsChebyshevCoefficient.temperature_order`` /
  ``.pressure_order``). See R.J. Kee et al., "Chemkin Theory Manual" §
  Chebyshev Reaction Rate Expressions, and the Cantera documentation
  page of the same name (cantera.org/science/reactions.html), both of
  which state this exact mapping; the underlying method is due to
  P.K. Venkatesh et al., *AIChE J.* 43(5), 1331-1340 (1997), "Bimolecular
  reaction rates from double Chebyshev polynomial fits". A reduced
  variable *outside* ``[-1, 1]`` (a request outside the fit's stated
  range) is not a domain error for the recurrence used below — it is
  exactly what "extrapolating a polynomial fit" means, so it is computed
  and flagged, never refused outright or silently clamped.

* **PLOG** ("pressure-logarithmic" / p-dependent Arrhenius) — a table of
  ordinary modified-Arrhenius expressions, each keyed to one fitted
  pressure. ``k(T)`` at an arbitrary pressure is obtained by evaluating
  the two bracketing pressure-keyed Arrhenius expressions at the
  requested temperature and interpolating **linearly in log10(k) against
  log10(P)** between them — never a linear interpolation in ``k`` itself,
  and never against natural-log ``P``. This is the Chemkin/Cantera PLOG
  convention (Cantera: "PlogRate" / "pressure-dependent-Arrhenius";
  original description: A.W. Jasper & J.A. Miller-style multi-pressure
  Arrhenius tables, formalized in Chemkin-Pro's ``PLOG`` keyword). Two or
  more entries sharing the same fitted pressure (the schema's
  ``entry_index`` discriminator) are *summed* at that pressure before
  interpolating — the Chemkin ``DUPLICATE`` convention for PLOG. Outside
  the table's own pressure range, the convention is flat extrapolation:
  the nearest single bracketing Arrhenius expression is used unchanged
  (never extrapolated in log-log slope), and the point is flagged
  ``in_range=False``. Validity on the **pressure** axis is judged
  against the table's own fitted pressures (``min(entries.pressure_bar)``
  .. ``max(...)``), not the parent row's declared ``pmin_bar``/
  ``pmax_bar`` — deliberately: the fitted pressures are exactly where
  the interpolation has real anchors, and are always present (a PLOG
  row cannot exist with zero entries), whereas ``pmin_bar``/``pmax_bar``
  are optional metadata that need not exactly bracket the table. Judging
  by the entries is the scientifically tighter, more honest claim: it is
  never wider than the metadata could claim, only ever equal or
  narrower. Validity on the **temperature** axis, by contrast, has no
  per-entry analogue to fall back on — a PLOG entry is a modified-
  Arrhenius expression valid over *some* T range that the table itself
  does not encode point-by-point — so it is judged against the parent
  row's declared ``tmin_k``/``tmax_k`` (the same bounds Chebyshev uses).
  When those are not recorded, the temperature axis cannot be judged and
  is treated as unbounded (never the reason a point is flagged
  out-of-range) rather than refusing evaluation outright.

The PLOG and ``multi_plog`` evaluator lives in ``tckdb_schemas.fragments.kinetics_plog`` and is re-exported here.

No database or HTTP dependency: every function here takes plain floats /
sequences and returns a plain result. The caller (a service module) owns
resolving a ``NetworkKinetics`` row, reading its JSONB/child-table shape,
and deciding what "no data" means for that row.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from tckdb_schemas.fragments.kinetics_arrhenius import GAS_CONSTANT_J_MOL_K
from tckdb_schemas.fragments.kinetics_plog import (
    EvaluatedKPoint,
    KineticsEvaluationError,
    PlogEntry,
    evaluate_multi_plog,
    evaluate_plog,
)


def modified_arrhenius_k(
    temperature_k: float, *, a: float, n: float, ea_kj_mol: float
) -> float:
    """Evaluate the modified-Arrhenius expression ``k = A * T^n * exp(-Ea/RT)``.

    :param temperature_k: Temperature, K. Must be > 0.
    :param a: Pre-exponential factor.
    :param n: Temperature exponent.
    :param ea_kj_mol: Activation energy, kJ/mol.
    """
    if not (temperature_k > 0) or math.isnan(temperature_k) or math.isinf(temperature_k):
        raise KineticsEvaluationError(
            f"temperature_k must be a finite positive number, got {temperature_k!r}"
        )
    ea_over_r_kelvin = ea_kj_mol * 1000.0 / GAS_CONSTANT_J_MOL_K
    return a * temperature_k**n * math.exp(-ea_over_r_kelvin / temperature_k)


# ---------------------------------------------------------------------------
# Chebyshev
# ---------------------------------------------------------------------------


def chebyshev_reduced_temperature(
    temperature_k: float, *, tmin_k: float, tmax_k: float
) -> float:
    """Map ``temperature_k`` onto the fit's reduced temperature variable.

    ``T̃ = (2/T - 1/Tmin - 1/Tmax) / (1/Tmax - 1/Tmin)``. Note the mapping
    is built on **inverse** temperature (1/T), not T itself — a Chebyshev
    PDep fit is linear in reciprocal temperature by convention (matching
    the Arrhenius ``exp(-Ea/RT)`` form), and mapping T directly onto
    ``[-1, 1]`` instead is the classic way to get this formula backwards:
    it still returns a plausible-looking number, just the wrong one.
    """
    if not (temperature_k > 0) or not math.isfinite(temperature_k):
        raise KineticsEvaluationError(
            f"temperature_k must be a finite positive number, got "
            f"{temperature_k!r}"
        )
    if not (tmin_k > 0 and tmax_k > 0 and tmax_k > tmin_k):
        raise KineticsEvaluationError(
            f"invalid Chebyshev temperature bounds: tmin_k={tmin_k!r}, "
            f"tmax_k={tmax_k!r}"
        )
    return (2.0 / temperature_k - 1.0 / tmin_k - 1.0 / tmax_k) / (
        1.0 / tmax_k - 1.0 / tmin_k
    )


def chebyshev_reduced_pressure(
    pressure_bar: float, *, pmin_bar: float, pmax_bar: float
) -> float:
    """Map ``pressure_bar`` onto the fit's reduced pressure variable.

    ``P̃ = (2 log10(P) - log10(Pmin) - log10(Pmax)) / (log10(Pmax) - log10(Pmin))``.
    Built on ``log10(P)``, not P itself — pressure dependence in PDep
    theory is logarithmic (falloff scales with ``log(P)``, not P
    linearly), so a Chebyshev PDep fit's pressure axis is always a
    log-pressure axis.
    """
    if not (pressure_bar > 0) or not math.isfinite(pressure_bar):
        raise KineticsEvaluationError(
            f"pressure_bar must be a finite positive number, got "
            f"{pressure_bar!r}"
        )
    if not (pmin_bar > 0 and pmax_bar > 0 and pmax_bar > pmin_bar):
        raise KineticsEvaluationError(
            f"invalid Chebyshev pressure bounds: pmin_bar={pmin_bar!r}, "
            f"pmax_bar={pmax_bar!r}"
        )
    log_p, log_pmin, log_pmax = (
        math.log10(pressure_bar),
        math.log10(pmin_bar),
        math.log10(pmax_bar),
    )
    return (2.0 * log_p - log_pmin - log_pmax) / (log_pmax - log_pmin)


def _chebyshev_polynomial_values(order_count: int, x: float) -> list[float]:
    """``[T_0(x), T_1(x), ..., T_{order_count-1}(x)]`` via the standard
    three-term recurrence ``T_n(x) = 2x T_{n-1}(x) - T_{n-2}(x)``.

    Deliberately *not* ``cos(n * arccos(x))`` — that closed form is only
    real-valued for ``|x| <= 1`` and would raise/NaN for exactly the
    out-of-range (extrapolated) points this module must still be able to
    evaluate. The recurrence is the polynomial itself; it stays real and
    well-defined for any real ``x``, which is what makes it able to
    represent "extrapolated, and flagged as such" instead of "refused".
    """
    if order_count <= 0:
        return []
    values = [1.0]
    if order_count == 1:
        return values
    values.append(x)
    for _ in range(2, order_count):
        values.append(2.0 * x * values[-1] - values[-2])
    return values


def evaluate_chebyshev(
    temperature_k: float,
    pressure_bar: float,
    *,
    coefficients: Sequence[Sequence[float]],
    tmin_k: float,
    tmax_k: float,
    pmin_bar: float,
    pmax_bar: float,
    stores_log10_k: bool | None = True,
) -> EvaluatedKPoint:
    """Evaluate a Chebyshev PDep fit at one (T, P) point.

    :param coefficients: ``coefficients[i][j]`` is ``alpha_ij``, the
        coefficient on ``T_i(T̃) * T_j(P̃)`` — indexed
        ``[temperature_order][pressure_order]``, matching the read
        surface's ``NetworkKineticsChebyshevCoefficient`` projection and
        the stored ``network_kinetics_chebyshev.coefficients`` JSONB
        matrix's row/column order.
    :param stores_log10_k: ``True`` (the default, matching every PDep
        Chebyshev convention this codebase has seen — Chemkin, Cantera,
        RMG/Arkane all fit ``log10 k``) means the double sum is
        ``log10 k`` and the returned ``k`` is ``10**sum``. ``None`` is
        treated the same as ``True``: a fit that never recorded which
        convention it used is read under the near-universal one, the
        same "assumed program default, stated as such" policy this
        codebase already applies to an unrecorded Hessian method. Only
        an explicit ``False`` switches to "the sum *is* k directly".
    :raises KineticsEvaluationError: empty/ragged coefficient matrix, or
        non-finite/invalid T or P bounds.
    """
    if not coefficients or not coefficients[0]:
        raise KineticsEvaluationError(
            "Chebyshev coefficient matrix is empty; this channel's fit "
            "carries no coefficients to evaluate (a channel/fit with no "
            "kinetics must not be evaluated as if it had a k of 0)."
        )
    n_temperature = len(coefficients)
    n_pressure = len(coefficients[0])
    for row in coefficients:
        if len(row) != n_pressure:
            raise KineticsEvaluationError(
                "Chebyshev coefficient matrix is ragged: every row must "
                f"have {n_pressure} entries."
            )

    t_tilde = chebyshev_reduced_temperature(
        temperature_k, tmin_k=tmin_k, tmax_k=tmax_k
    )
    p_tilde = chebyshev_reduced_pressure(
        pressure_bar, pmin_bar=pmin_bar, pmax_bar=pmax_bar
    )
    phi_t = _chebyshev_polynomial_values(n_temperature, t_tilde)
    phi_p = _chebyshev_polynomial_values(n_pressure, p_tilde)

    total = 0.0
    for i in range(n_temperature):
        row = coefficients[i]
        phi_ti = phi_t[i]
        for j in range(n_pressure):
            total += row[j] * phi_ti * phi_p[j]

    k = total if stores_log10_k is False else 10.0**total
    in_range = (tmin_k <= temperature_k <= tmax_k) and (
        pmin_bar <= pressure_bar <= pmax_bar
    )
    return EvaluatedKPoint(
        temperature_k=temperature_k, pressure_bar=pressure_bar, k=k, in_range=in_range
    )


__all__ = [
    "GAS_CONSTANT_J_MOL_K",
    "EvaluatedKPoint",
    "KineticsEvaluationError",
    "PlogEntry",
    "chebyshev_reduced_pressure",
    "chebyshev_reduced_temperature",
    "evaluate_chebyshev",
    "evaluate_multi_plog",
    "evaluate_plog",
    "modified_arrhenius_k",
]
