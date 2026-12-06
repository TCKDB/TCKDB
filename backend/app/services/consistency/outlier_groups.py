"""The method group of an energy level of theory, and the outlier tolerance each group carries.

A group is a plain label for the tolerance table below. It is not a ranking of methods, and nothing here orders, hides
or selects a record.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from tckdb_schemas.method_families import MethodFamily, classify_method, method_stem_key

from app.chemistry.basis_set_names import basis_identity_key

CC_BENCHMARK = "cc_benchmark"
COMPOSITE_OR_CC = "composite_or_cc"
COMPOSITE_UNVALIDATED = "composite_unvalidated"
DFT_BAC = "dft_bac"
DFT = "dft"
UNCLASSIFIED = "unclassified"

# Tolerances: TCKDB paper SI, outlier check.
TOLERANCE_KJ_MOL: dict[str, float] = {
    CC_BENCHMARK: 4.0,
    COMPOSITE_OR_CC: 8.0,
    COMPOSITE_UNVALIDATED: 13.0,
    DFT_BAC: 20.0,
    DFT: 25.0,
    UNCLASSIFIED: 25.0,
}

#: Composite recipes at coupled-cluster quality (method identity keys).
_CC_RECIPES = frozenset(
    {"w1", "w1u", "w1bd", "w1ro", "w2", "w2u", "w3", "w4", "heat", "heat-345(q)", "heat-345q", "heat-345qp", "anl0", "anl1"}
)
#: Composite recipes with a validated correction scheme.
_VALIDATED_COMPOSITES = frozenset({"g3", "g3x", "g4", "cbs-apno"})

_CCSDT_FAMILY = re.compile(r"^(?:[ur]|ro)?(?:dlpno-|pno-l|l)?ccsd\(t[*1]?\)(?:-f12[abc]?)?$")
_CARDINAL = re.compile(r"v([dtq56])z")
_LARGE_CARDINALS = frozenset("tq56")


@dataclass(frozen=True)
class LevelFacts:
    """What the grouping reads of one level of theory.

    ``scheme_kind`` and ``scheme_inputs`` are set only for a level bound to a composite scheme: the scheme's kind and
    the method of each input level.
    """

    method: str
    basis: str | None = None
    pno_truncation: str | None = None
    scheme_kind: str | None = None
    scheme_inputs: tuple[str, ...] = ()


def _is_ccsdt(method: str) -> bool:
    return bool(_CCSDT_FAMILY.match(method_stem_key(method)))


def _large_f12_basis(basis: str | None) -> bool:
    if not basis:
        return False
    match = _CARDINAL.search(basis_identity_key(basis) or "")
    return match is not None and match.group(1) in _LARGE_CARDINALS


def classify_level(facts: LevelFacts | None, *, bond_correction: bool) -> str:
    """The group of an energy level; ``bond_correction`` is whether a bond correction is attributed to the record."""
    if facts is None:
        return UNCLASSIFIED
    if facts.scheme_kind is not None and facts.scheme_kind != "named_method":
        extrapolated = facts.scheme_kind == "extrapolation" and facts.scheme_inputs
        return CC_BENCHMARK if extrapolated and all(_is_ccsdt(m) for m in facts.scheme_inputs) else UNCLASSIFIED
    key = method_stem_key(facts.method)
    if key in _CC_RECIPES:
        return CC_BENCHMARK
    family = classify_method(facts.method).family
    if family is MethodFamily.composite:
        return COMPOSITE_OR_CC if key in _VALIDATED_COMPOSITES else COMPOSITE_UNVALIDATED
    if _CCSDT_FAMILY.match(key):
        if "dlpno" in key:
            return CC_BENCHMARK if facts.pno_truncation == "tight" else COMPOSITE_OR_CC
        if "f12" in key and _large_f12_basis(facts.basis):
            return CC_BENCHMARK
        return COMPOSITE_OR_CC
    if family is MethodFamily.dft:
        return DFT_BAC if bond_correction else DFT
    return UNCLASSIFIED


def pair_tolerance(groups: Iterable[str]) -> float:
    """The tolerance for a comparison among records of these groups: the widest of them."""
    return max(TOLERANCE_KJ_MOL[group] for group in groups)


__all__ = [
    "CC_BENCHMARK",
    "COMPOSITE_OR_CC",
    "COMPOSITE_UNVALIDATED",
    "DFT",
    "DFT_BAC",
    "TOLERANCE_KJ_MOL",
    "UNCLASSIFIED",
    "LevelFacts",
    "classify_level",
    "pair_tolerance",
]
