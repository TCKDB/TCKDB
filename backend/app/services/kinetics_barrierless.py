"""Write the barrierless treatment of a kinetics record: its method, its stated fields and its files.

Nothing is inferred. A field is stored as the depositor stated it; what the method still needs is left to the
evidence derivation (:mod:`app.services.evidence_basis`), which names it as a gap, and to the deposit warnings written
from those gaps. A contradiction is refused: a cited rate that is not a high-pressure-limit rate of the same reaction.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.barrierless_symmetry import barrierless_symmetry_warnings
from tckdb_schemas.fragments.kinetics_barrierless import BarrierlessTreatmentIn

from app.api.error_contract import CodedValueError
from app.chemistry.species import element_counts_from_smiles
from app.db.models.common import (
    CaptureModel,
    PressureContext,
    PstPrefactorSource,
    PstTstLevel,
    RateTreatment,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics, KineticsBarrierlessTreatment
from app.db.models.reaction import ReactionEntryStructureParticipant
from app.schemas.upload_warning import UploadWarning
from app.services.artifact_persistence import persist_kinetics_artifacts
from app.services.calculation_resolution import resolve_level_of_theory_ref
from app.services.evidence_basis import derive_evidence
from app.services.network_solve_links import assert_record_citable
from app.services.upload_reference import W_UNKNOWN_KINETICS_REF, unknown_reference

#: The rate an inverse Laplace transform cites is a rate of another reaction.
W_KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION = "kinetics_barrierless_ilt_rate_of_other_reaction"
#: The rate an inverse Laplace transform cites is not declared a high-pressure-limit rate.
W_KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT = "kinetics_barrierless_ilt_rate_not_high_pressure_limit"
#: The rate an inverse Laplace transform cites is rejected or deprecated.
W_KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE = "kinetics_barrierless_ilt_rate_not_citable"
#: The rate an inverse Laplace transform cites is itself an inverse Laplace transform.
W_KINETICS_BARRIERLESS_ILT_CITES_ILT = "kinetics_barrierless_ilt_cites_ilt"

#: The path coordinate of a variational rate names an atom the adduct does not have.
W_KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID = "kinetics_barrierless_path_coordinate_invalid"

#: A capture rate is stated of a reaction with no charged species entry.
W_KINETICS_BARRIERLESS_CAPTURE_NEUTRAL = "kinetics_barrierless_capture_without_charged_fragment"
#: A phase-space-theory prefactor is stated as estimated.
W_KINETICS_BARRIERLESS_PREFACTOR_ESTIMATED = "kinetics_barrierless_prefactor_estimated"

__all__ = [
    "W_KINETICS_BARRIERLESS_CAPTURE_NEUTRAL",
    "W_KINETICS_BARRIERLESS_ILT_CITES_ILT",
    "W_KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE",
    "W_KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT",
    "W_KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION",
    "W_KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID",
    "W_KINETICS_BARRIERLESS_PREFACTOR_ESTIMATED",
    "adduct_atom_count",
    "barrierless_warnings",
    "persist_barrierless_treatment",
]


def _refusal_error(code: str, detail: str, **context: object) -> CodedValueError:
    return CodedValueError(code, detail, context=context, message_prefix=False)


def _cited_rate(session: Session, ref: str, *, reaction_id: int, field: str) -> Kinetics:
    cited = session.scalar(select(Kinetics).where(Kinetics.public_ref == ref))
    if cited is None:
        raise unknown_reference(
            code=W_UNKNOWN_KINETICS_REF,
            field=field,
            kind="kinetics",
            ref=ref,
            remedy="Deposit the high-pressure-limit rate first and cite the ref it returns.",
        )
    assert_record_citable(
        session,
        SubmissionRecordType.kinetics,
        cited.id,
        code=W_KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE,
        field=field,
        kinetics_ref=ref,
    )
    if cited.reaction_entry.reaction_id != reaction_id:
        raise _refusal_error(
            W_KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION,
            f"{field}: the cited rate is a rate of another reaction. Cite the high-pressure-limit rate of this "
            "reaction.",
            field=field,
            kinetics_ref=ref,
        )
    if cited.pressure_context is not PressureContext.high_p_limit:
        raise _refusal_error(
            W_KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT,
            f"{field}: the cited rate does not declare pressure_context 'high_p_limit', and an inverse Laplace "
            "transform starts from a high-pressure-limit rate.",
            field=field,
            kinetics_ref=ref,
            pressure_context=None if cited.pressure_context is None else cited.pressure_context.value,
        )
    treatment = cited.barrierless_treatment
    if treatment is not None and treatment.method is RateTreatment.inverse_laplace_transform:
        raise _refusal_error(
            W_KINETICS_BARRIERLESS_ILT_CITES_ILT,
            f"{field}: the cited rate is itself an inverse Laplace transform. Cite the high-pressure-limit rate it "
            "started from, or the rate that was computed directly.",
            field=field,
            kinetics_ref=ref,
        )
    return cited


def adduct_atom_count(session: Session, reaction_entry_id: int) -> int | None:
    """The number of atoms (hydrogens counted) of the species alone on its side of the reaction entry.

    ``None`` when no species is alone against a separated pair, or its SMILES cannot be read.
    """
    participants = session.scalars(
        select(ReactionEntryStructureParticipant).where(
            ReactionEntryStructureParticipant.reaction_entry_id == reaction_entry_id
        )
    ).all()
    for participant in participants:
        side = [p for p in participants if p.role == participant.role]
        other = [p for p in participants if p.role != participant.role]
        if len(side) == 1 and len(other) > 1:
            try:
                return sum(element_counts_from_smiles(participant.species_entry.species.smiles).values())
            except ValueError:
                return None
    return None


def _check_path_coordinate(session: Session, kinetics: Kinetics, treatment: BarrierlessTreatmentIn, field: str) -> None:
    """The two atoms of the path coordinate are atoms of the adduct."""
    if treatment.path_coordinate is None:
        return
    count = adduct_atom_count(session, kinetics.reaction_entry_id)
    atoms = treatment.path_coordinate.atom_indices
    if count is not None and max(atoms) > count:
        raise _refusal_error(
            W_KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID,
            f"{field}.path_coordinate: atom {max(atoms)} is not an atom of the adduct, which has {count} atoms.",
            field=f"{field}.path_coordinate.atom_indices",
            atom_count=count,
        )


def persist_barrierless_treatment(
    session: Session,
    kinetics: Kinetics,
    treatment: BarrierlessTreatmentIn,
    *,
    reaction_id: int,
    created_by: int | None,
    field: str,
) -> KineticsBarrierlessTreatment:
    """Write the treatment row and the stored files of ``kinetics``.

    :param reaction_id: The reaction of the record's entry; a cited rate is held to the reaction, not to one entry.
    :param field: The payload path of the ``barrierless`` block, named in a refusal.
    :raises CodedValueError: the cited rate is of another reaction, not a high-pressure-limit rate, withdrawn, or
        itself an inverse Laplace transform.
    """
    _check_path_coordinate(session, kinetics, treatment, field)
    cited = (
        _cited_rate(
            session,
            treatment.high_pressure_kinetics_ref,
            reaction_id=reaction_id,
            field=f"{field}.high_pressure_kinetics_ref",
        )
        if treatment.high_pressure_kinetics_ref is not None
        else None
    )
    sampling = (
        resolve_level_of_theory_ref(session, treatment.sampling_level_of_theory)
        if treatment.sampling_level_of_theory is not None
        else None
    )
    # ``correction_level`` is a level of theory or the explicit ``none``; a level resolves, ``none`` is a flag.
    correction_level = treatment.correction_level
    correction = (
        resolve_level_of_theory_ref(session, correction_level)
        if correction_level is not None and correction_level != "none"
        else None
    )
    symmetry_numbers = treatment.fragment_symmetry_numbers or (None, None)
    path_atoms = (
        treatment.path_coordinate.atom_indices if treatment.path_coordinate is not None else (None, None)
    )
    row = KineticsBarrierlessTreatment(
        kinetics_id=kinetics.id,
        method=RateTreatment(treatment.method.value),
        sampling_level_of_theory_id=None if sampling is None else sampling.id,
        correction_level_of_theory_id=None if correction is None else correction.id,
        correction_none=True if correction_level == "none" else None,
        dynamical_correction_factor=treatment.dynamical_correction_factor,
        sampling_relative_error=treatment.sampling_relative_error,
        fragment_symmetry_number_a=symmetry_numbers[0],
        fragment_symmetry_number_b=symmetry_numbers[1],
        identical_fragments=treatment.identical_fragments,
        facets_sampled=treatment.facets_sampled,
        facets_total=treatment.facets_total,
        master_equation_symmetry_factor=treatment.master_equation_symmetry_factor,
        pst_potential_prefactor_au=treatment.potential_prefactor_au,
        pst_potential_exponent=treatment.potential_exponent,
        pst_tst_level=None if treatment.tst_level is None else PstTstLevel(treatment.tst_level.value),
        pst_prefactor_source=(
            None if treatment.prefactor_source is None else PstPrefactorSource(treatment.prefactor_source.value)
        ),
        path_coordinate_atom_1=path_atoms[0],
        path_coordinate_atom_2=path_atoms[1],
        capture_model=None if treatment.capture_model is None else CaptureModel(treatment.capture_model.value),
        capture_polarizability_angstrom3=treatment.polarizability_angstrom3,
        capture_dipole_debye=treatment.dipole_debye,
        high_pressure_kinetics_id=None if cited is None else cited.id,
    )
    session.add(row)
    session.flush()
    if treatment.files:
        persist_kinetics_artifacts(
            session, kinetics_id=kinetics.id, artifacts=list(treatment.files), created_by=created_by
        )
    return row


def barrierless_warnings(session: Session, kinetics_ids: Sequence[tuple[int, str]]) -> list[UploadWarning]:
    """One warning per item a barrierless record leaves out, with the code of the gap it is stored as.

    :param kinetics_ids: ``(record id, payload path of its barrierless block)`` of each barrierless record the
        deposit wrote.
    """
    if not kinetics_ids:
        return []
    session.flush()
    evidence = derive_evidence(session, SubmissionRecordType.kinetics, (record_id for record_id, _ in kinetics_ids))
    warnings: list[UploadWarning] = []
    for record_id, field in kinetics_ids:
        found = evidence.get(record_id)
        if found is None:
            continue
        for gap in found.gaps:
            warnings.append(UploadWarning.from_code(field=field, code=gap.value))
        if _capture_without_charged_fragment(session, record_id):
            warnings.append(UploadWarning.from_code(field=field, code=W_KINETICS_BARRIERLESS_CAPTURE_NEUTRAL))
        warnings.extend(_symmetry_warnings(session, record_id, field))
        if _prefactor_is_estimated(session, record_id):
            warnings.append(
                UploadWarning.from_code(field=f"{field}.prefactor_source", code=W_KINETICS_BARRIERLESS_PREFACTOR_ESTIMATED)
            )
    return warnings


def _symmetry_warnings(session: Session, kinetics_id: int, field: str) -> list[UploadWarning]:
    """The symmetry warning of a record that states a master-equation factor with its parts, from the shared check."""
    kinetics = session.get(Kinetics, kinetics_id)
    treatment = None if kinetics is None else kinetics.barrierless_treatment
    if (
        treatment is None
        or treatment.master_equation_symmetry_factor is None
        or treatment.fragment_symmetry_number_a is None
        or treatment.fragment_symmetry_number_b is None
        or treatment.identical_fragments is None
    ):
        return []
    return [
        UploadWarning.from_code(field=f"{field}.master_equation_symmetry_factor", code=code, context=context)
        for code, context in barrierless_symmetry_warnings(
            method=treatment.method,
            fragment_symmetry_numbers=(treatment.fragment_symmetry_number_a, treatment.fragment_symmetry_number_b),
            identical_fragments=treatment.identical_fragments,
            master_equation_symmetry_factor=treatment.master_equation_symmetry_factor,
            facets_sampled=treatment.facets_sampled,
            facets_total=treatment.facets_total,
            dynamical_correction_factor=treatment.dynamical_correction_factor,
        )
    ]


def _prefactor_is_estimated(session: Session, kinetics_id: int) -> bool:
    """Whether the record states its phase-space-theory prefactor as estimated."""
    kinetics = session.get(Kinetics, kinetics_id)
    treatment = None if kinetics is None else kinetics.barrierless_treatment
    return treatment is not None and treatment.pst_prefactor_source is PstPrefactorSource.estimated


def _capture_without_charged_fragment(session: Session, kinetics_id: int) -> bool:
    """Whether the record states a capture model and no species of its reaction entry carries a charge.

    The capture models describe an ion and a neutral; a rate of neutral fragments is accepted and flagged.
    """
    kinetics = session.get(Kinetics, kinetics_id)
    treatment = None if kinetics is None else kinetics.barrierless_treatment
    if kinetics is None or treatment is None or treatment.method is not RateTreatment.capture:
        return False
    return not any(
        participant.species_entry.species.charge != 0 for participant in kinetics.reaction_entry.structure_participants
    )
