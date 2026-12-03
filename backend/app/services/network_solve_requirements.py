"""What the stored network solves hold against the rules a computed solve is deposited under.

Used by the ``network_solve_method`` revision and by ``scripts/ops/network_solve_requirements_preflight.py``. It reads
with plain SQL and casts the method to text, so it gives the same answer before and after the column changes type.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlalchemy as sa

#: The members of the PostgreSQL enum ``network_solve_method``, in declaration order.
METHOD_TOKENS: tuple[str, ...] = (
    "modified_strong_collision",
    "reservoir_state",
    "chemically_significant_eigenvalues",
    "simulation_least_squares",
    "other",
)

_SOLVES = sa.text(
    "SELECT s.public_ref, s.kind::text, s.me_method::text, s.note, s.software_release_id IS NOT NULL, r.version, "
    "EXISTS (SELECT 1 FROM network_solve_bath_gas b WHERE b.solve_id = s.id), "
    "EXISTS (SELECT 1 FROM record_review v WHERE v.record_type = 'network_solve' AND v.record_id = s.id "
    "AND v.first_approved_at IS NOT NULL) "
    "FROM network_solve s LEFT JOIN software_release r ON r.id = s.software_release_id "
    "ORDER BY s.id"
)


def method_token(text: str | None) -> str | None:
    """The token a stored method text is a spelling of, or ``None``.

    A spelling is the token itself in any letter case, with spaces or hyphens where the token has underscores and
    with surrounding whitespace. Nothing else maps: an abbreviation or a program name is not a spelling.
    """
    if text is None:
        return None
    token = re.sub(r"[\s-]+", "_", text.strip().lower())
    return token if token in METHOD_TOKENS else None


@dataclass
class SolveRequirementsPlan:
    """What converting ``network_solve.me_method`` to the enum would do.

    :ivar examined: Solves read.
    :ivar respelled: ``(solve public ref, stored text, token)`` for each solve whose stored text is not already its token.
    :ivar respelled_approved: The public refs of the respelled solves that were ever approved.
    :ivar mapping: ``{stored text: token}`` over every distinct stored text.
    :ivar problems: One line per solve that stops the conversion, naming the solve by public ref.
    """

    examined: int = 0
    respelled: list[tuple[str, str, str]] = field(default_factory=list)
    respelled_approved: list[str] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def plan_network_solve_requirements(bind) -> SolveRequirementsPlan:
    """Read every solve and say what would be respelled and what stops the conversion.

    A solve stops it when its method text is a spelling of no token, when its method is ``other`` and it has no
    note, or when it is a computed solve with no software release, a software release with no version, no method
    or no bath gas.
    """
    plan = SolveRequirementsPlan()
    for public_ref, kind, method, note, has_release, version, has_bath_gas, approved in bind.execute(_SOLVES):
        plan.examined += 1
        reasons: list[str] = []
        token = method_token(method)
        if method is not None and token is None:
            reasons.append(f"method text {method!r} is a spelling of no token")
        elif token is not None:
            plan.mapping[method] = token
            if method != token:
                plan.respelled.append((public_ref, method, token))
                if approved:
                    plan.respelled_approved.append(public_ref)
            if token == "other" and not (note or "").strip():
                reasons.append("method 'other' has no note")
        if kind == "computed":
            if not has_release:
                reasons.append("no software release")
            elif version is None:
                reasons.append("software release has no version")
            if method is None:
                reasons.append("no method")
            if not has_bath_gas:
                reasons.append("no bath gas")
        if reasons:
            plan.problems.append(f"{public_ref} ({kind}): {'; '.join(reasons)}")
    return plan
