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
    EvidenceGap.kinetics_barrierless_mess_input_missing: EvidenceGapSpec(
        field="mess_input",
        message="No MESS input file is stored with this rate, which was obtained by VRC-TST. A flux file alone is not a rate: the master-equation input is what turns it into one.",
    ),
    EvidenceGap.kinetics_barrierless_flux_file_missing: EvidenceGapSpec(
        field="vrc_flux",
        message="No VRC-TST flux file is stored with this rate.",
    ),
    EvidenceGap.kinetics_barrierless_sampling_level_not_stated: EvidenceGapSpec(
        field="sampling_level_of_theory",
        message="No sampling level of theory is stated for this VRC-TST rate.",
    ),
    EvidenceGap.kinetics_barrierless_correction_level_not_stated: EvidenceGapSpec(
        field="correction_level",
        message="No correction level is stated for this VRC-TST rate: a level of theory, or none when no correction potential was used.",
    ),
    EvidenceGap.kinetics_barrierless_correction_factor_not_stated: EvidenceGapSpec(
        field="dynamical_correction_factor",
        message="No dynamical correction factor is stated for this VRC-TST rate (1.0 when none was applied).",
    ),
    EvidenceGap.kinetics_barrierless_path_points_not_linked: EvidenceGapSpec(
        field="source_calculations (reaction_path_point)",
        message="Fewer than two calculations of the points of this variational rate are linked, each a frequency calculation of the adduct with its own ordinal.",
    ),
    EvidenceGap.kinetics_barrierless_path_coordinate_not_stated: EvidenceGapSpec(
        field="path_coordinate",
        message="The coordinate the points of this variational rate are along is not stated.",
    ),
    EvidenceGap.kinetics_barrierless_model_parameters_not_stated: EvidenceGapSpec(
        field="potential_prefactor_au, potential_exponent, capture_model, polarizability_angstrom3, dipole_debye",
        message="The parameters of the model potential behind this rate are not all stated.",
    ),
    EvidenceGap.kinetics_barrierless_high_pressure_rate_not_cited: EvidenceGapSpec(
        field="high_pressure_kinetics_ref",
        message="No high-pressure-limit rate is cited for this inverse Laplace transform.",
    ),
    EvidenceGap.kinetics_barrierless_high_pressure_rate_not_backed: EvidenceGapSpec(
        field="high_pressure_kinetics_ref",
        message="The high-pressure-limit rate this inverse Laplace transform cites is not itself backed by calculations with output files.",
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
