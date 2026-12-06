"""The named gaps of a product record, as a read states them.

``EVIDENCE_GAPS`` holds, for each gap code, the field that fills it and the sentence a read shows. The sentence is
TCKDB's, written for the code; no depositor text reaches it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import BaseModel

from app.db.models.common import EvidenceGap


@dataclass(frozen=True)
class EvidenceGapSpec:
    """``field`` is the record field (in the upload's own name) that states what the gap leaves out."""

    field: str
    message: str


EVIDENCE_GAPS: dict[EvidenceGap, EvidenceGapSpec] = {
    EvidenceGap.thermo_target_not_stated: EvidenceGapSpec(
        field="thermodynamic_target",
        message="No thermodynamic target is stated for this record.",
    ),
    EvidenceGap.thermo_enthalpy_reference_not_stated: EvidenceGapSpec(
        field="enthalpy_reference_kind",
        message="This record carries enthalpy values and states no enthalpy reference.",
    ),
}


class EvidenceGapRead(BaseModel):
    """One named gap: its code, the field that fills it, and TCKDB's sentence for it."""

    code: EvidenceGap
    field: str
    message: str


def evidence_gap_reads(codes: Iterable[str | EvidenceGap]) -> list[EvidenceGapRead]:
    """The reads of stored gap codes, in the order given."""
    out = []
    for code in codes:
        gap = EvidenceGap(code)
        spec = EVIDENCE_GAPS[gap]
        out.append(EvidenceGapRead(code=gap, field=spec.field, message=spec.message))
    return out


__all__ = ["EVIDENCE_GAPS", "EvidenceGapRead", "EvidenceGapSpec", "evidence_gap_reads"]
