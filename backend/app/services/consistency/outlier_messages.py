"""TCKDB's sentence for a stored outlier comparison, built from its stored numbers, codes and public refs.

A sentence never carries depositor text: method names, scheme names and notes are not stored in the result, so none can
reach it. A result that holds no figures (a record that was not judged) has no sentence here and reads as its code's
fixed sentence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.services import method_groups
from app.services.consistency import kinetics_outlier, thermo_outlier

_GROUP_LABELS = {
    method_groups.CC_BENCHMARK: "coupled-cluster class",
    method_groups.MULTIREFERENCE: "multireference method",
    method_groups.CC_STANDARD: "coupled-cluster method",
    method_groups.COMPOSITE: "composite method with a validated correction scheme",
    method_groups.COMPOSITE_UNVALIDATED: "composite method without a validated correction scheme",
    method_groups.DFT_BAC: "DFT or correlated wavefunction method with bond-additivity corrections",
    method_groups.DFT: "DFT without bond corrections",
    method_groups.CORRELATED_WAVEFUNCTION: "correlated wavefunction method other than coupled cluster",
    method_groups.SEMIEMPIRICAL: "semi-empirical, tight-binding, force-field, Hartree-Fock or CASSCF-type method",
    method_groups.UNCLASSIFIED: "unclassified method",
}

_LISTED_PEERS = 5
_LISTED_POINTS = 4


def _group(name: str | None) -> str:
    return _GROUP_LABELS.get(name or "", _GROUP_LABELS[method_groups.UNCLASSIFIED])


def _schemes(corrections: Iterable[Mapping[str, Any]], role: str) -> str:
    found = [str(c.get("scheme")) for c in corrections if c.get("role") == role]
    return ", ".join(found) if found else "none"


def _corrections(corrections: Sequence[Mapping[str, Any]]) -> str:
    return f"atom corrections {_schemes(corrections, 'atom')}; bond corrections {_schemes(corrections, 'bond')}"


def _thermo(code: str, findings: Sequence[Mapping[str, Any]]) -> str | None:
    found = thermo_outlier.assemble(f["message"] for f in findings)
    if "difference_kj_mol" not in found:
        return None
    rule = "the other value" if found["reference_rule"] == "single_other_value" else "the median of the other values"
    verdict = "within" if found["within_tolerance"] else "above"
    own = found["record"]
    text = (
        f"This record's computed formation enthalpy is {found['h298_kj_mol']:.1f} kJ/mol, "
        f"{found['difference_kj_mol']:+.1f} kJ/mol from {rule} ({found['reference_kj_mol']:.1f} kJ/mol, "
        f"{found['peer_count']} calculation-backed value(s) of its species entry). "
        f"The tolerance for these method groups is {found['tolerance_kj_mol']:g} kJ/mol, so the difference is {verdict} it. "
        f"This record: {_group(found['group'])}; {_corrections(own['corrections'])}."
    )
    others = [
        f"{p['ref']} ({p['h298_kj_mol']:.1f} kJ/mol, {_group(p['group'])}; {_corrections(p['corrections'])})"
        for p in found["peers"][:_LISTED_PEERS]
    ]
    if others:
        more = found["peer_count"] - len(others)
        text += " Compared with: " + "; ".join(others) + (f"; and {more} more" if more > 0 else "") + "."
    return text


def _point(point: Mapping[str, Any]) -> str:
    where = f"{point['temperature_k']:g} K"
    if point.get("pressure_bar") is not None:
        where += f" at {point['pressure_bar']:g} bar"
    direction = "above" if point["k"] > point["reference_k"] else "below"
    return f"{where}: x{point['factor']:.1f} {direction} the median of {point['peers']} (limit x{point['tolerance_factor']:.1f})"


def _kinetics(code: str, findings: Sequence[Mapping[str, Any]]) -> str | None:
    found = kinetics_outlier.assemble(f["message"] for f in findings)
    points = found["points"]
    if not points:
        return None
    flagged = [p for p in points if not p["within"]]
    if flagged:
        listed = "; ".join(_point(p) for p in flagged[:_LISTED_POINTS])
        more = len(flagged) - _LISTED_POINTS
        return (
            "This record's computed rate coefficient differs from the median of the other calculation-backed rates "
            f"of its reaction entry by more than the allowed factor at {len(flagged)} of {len(points)} compared "
            f"point(s): {listed}" + (f"; and {more} more" if more > 0 else "") + "."
        )
    widest = max(points, key=lambda p: p["factor"] / p["tolerance_factor"])
    return (
        "This record's computed rate coefficient is within the allowed factor of the median of the other "
        f"calculation-backed rates of its reaction entry at all {len(points)} compared point(s); the closest to the "
        f"limit is {_point(widest)}."
    )


def render_check_message(runner: str, code: str, findings: Sequence[Mapping[str, Any]] | None) -> str | None:
    """The sentence for a stored outlier result, or ``None`` when the check is not one or the result holds no figures."""
    if not findings:
        return None
    if runner == thermo_outlier.RUNNER:
        return _thermo(code, findings)
    if runner == kinetics_outlier.RUNNER:
        return _kinetics(code, findings)
    return None


__all__ = ["render_check_message"]
