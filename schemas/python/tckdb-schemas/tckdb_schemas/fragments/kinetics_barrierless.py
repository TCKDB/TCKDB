"""What backs a computed rate that has no saddle point.

A rate with no saddle point states the method that produced it (``barrierless.method``) and what that method needs:

* ``vrc_tst``: the MESS input and the flux file as stored files, the sampling level of theory, the correction level of
  theory (left out when no correction potential was used) and the dynamical correction factor ``0 < f <= 1``.
  The sampled energies are not asked for. The files are stored, not parsed.
* ``variational_tst_scan``: the scan along the forming or breaking bond, linked in the ``reaction_path_scan`` role.
* ``phase_space_theory``: the potential ``V(r) = -C / r**n`` as ``C`` and ``n``.
* ``capture``: the capture model and the properties it uses.
* ``inverse_laplace_transform``: the high-pressure-limit rate it starts from, cited by public ref.

A field is refused when it belongs to another method. A missing item is never refused: the deposit is accepted with a
warning and the record is not backed by calculations until it is complete.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Any, Self

from pydantic import Field, field_validator, model_validator

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.common import SchemaBase
from tckdb_schemas.enums import (
    BARRIERLESS_RATE_TREATMENTS,
    CaptureModel,
    KineticsArtifactKind,
    RateTreatment,
)
from tckdb_schemas.fragments.artifact import ArtifactIn
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

#: The method is not one of the treatments of a rate with no saddle point.
W_KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS = "kinetics_barrierless_method_not_barrierless"
#: A field or file belongs to another method than the one stated.
W_KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD = "kinetics_barrierless_field_not_for_method"
#: The dynamical correction factor is not in ``(0, 1]``.
W_KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE = "kinetics_barrierless_correction_factor_out_of_range"
#: A barrierless method is stated together with a saddle point.
W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE = "kinetics_barrierless_with_transition_state"
#: A barrierless method is stated for a rate that is not computed.
W_KINETICS_BARRIERLESS_NOT_COMPUTED = "kinetics_barrierless_not_computed"
#: The protocol declaration says the rate is a saddle-point one.
W_KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION = "kinetics_barrierless_protocol_contradiction"
#: A scan is linked as the path of a rate that states no barrierless method.
W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS = "kinetics_reaction_path_scan_needs_barrierless"

#: The most files one record carries.
MAX_FILES = 16

#: What each method states, by family; a family used under another method is refused.
_VRC_FIELDS = (
    "sampling_level_of_theory",
    "correction_level_of_theory",
    "correction_potential_used",
    "dynamical_correction_factor",
)
_PST_FIELDS = ("potential_prefactor_hartree_bohr_n", "potential_exponent")
_CAPTURE_FIELDS = ("capture_model", "polarizability_angstrom3", "dipole_debye")

#: Treatments that have no saddle point at all; the others may be stated of a path through one.
_NO_SADDLE_POINT_TREATMENTS = frozenset({"vrc_tst", "variational_tst_scan", "capture"})

__all__ = [
    "MAX_FILES",
    "W_KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE",
    "W_KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD",
    "W_KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS",
    "W_KINETICS_BARRIERLESS_NOT_COMPUTED",
    "W_KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION",
    "W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE",
    "W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS",
    "BarrierlessTreatmentIn",
    "KineticsArtifactIn",
    "check_bundle_has_no_barrierless_fit_beside_transition_state",
    "check_channel_treatment_has_no_saddle_point",
    "check_fit_has_no_saddle_point",
]


class KineticsArtifactIn(ArtifactIn):
    """A file stored with a barrierless rate: a MESS input or a VRC-TST flux file.

    The transport of ``ArtifactIn`` (base64, optional zstd, declared sha256 and size) with a kind of its own. The
    server checks that the file is UTF-8 text and stores it as it came.
    """

    kind: KineticsArtifactKind  # type: ignore[assignment]


def _barrierless_refusal(code: str, detail: str, **context: object) -> CodedValidationError:
    return CodedValidationError(code, detail, context=dict(context), message_prefix=False)


class BarrierlessTreatmentIn(SchemaBase):
    """The method of a rate with no saddle point, and what that method states.

    :param method: ``vrc_tst``, ``variational_tst_scan``, ``phase_space_theory``, ``capture`` or
        ``inverse_laplace_transform``.
    :param sampling_level_of_theory: ``vrc_tst``: the level of theory the dividing surfaces were sampled at.
    :param correction_level_of_theory: ``vrc_tst``: the level of theory of the correction potential. Left out when
        ``correction_potential_used`` is ``false``.
    :param correction_potential_used: ``vrc_tst``: whether a correction potential was applied to the sampled one.
    :param dynamical_correction_factor: ``vrc_tst``: the dynamical correction factor ``f``, ``0 < f <= 1``.
    :param potential_prefactor_hartree_bohr_n: ``phase_space_theory``: ``C`` of ``V(r) = -C / r**n``, in hartree
        bohr**n.
    :param potential_exponent: ``phase_space_theory``: ``n`` of ``V(r) = -C / r**n``.
    :param capture_model: ``capture``: the model. ``langevin`` needs the polarizability; ``su_chesnavich`` and
        ``average_dipole_orientation`` need the polarizability and the dipole moment.
    :param polarizability_angstrom3: ``capture``: the polarizability of the neutral fragment, in cubic angstrom.
    :param dipole_debye: ``capture``: the dipole moment of the neutral fragment, in debye.
    :param high_pressure_kinetics_ref: ``inverse_laplace_transform``: public ref of the high-pressure-limit rate of
        the same reaction that the transform started from. Deposit that rate first.
    :param files: The MESS input (``mess_input``, any method) and the flux file (``vrc_flux``, ``vrc_tst`` only),
        stored with the record and not parsed.
    """

    method: RateTreatment
    sampling_level_of_theory: LevelOfTheoryRef | None = None
    correction_level_of_theory: LevelOfTheoryRef | None = None
    correction_potential_used: bool | None = None
    dynamical_correction_factor: float | None = Field(default=None, allow_inf_nan=False)
    potential_prefactor_hartree_bohr_n: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    potential_exponent: int | None = Field(default=None, ge=1, le=32)
    capture_model: CaptureModel | None = None
    polarizability_angstrom3: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    dipole_debye: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    high_pressure_kinetics_ref: str | None = Field(default=None, min_length=1)
    files: list[KineticsArtifactIn] = Field(default_factory=list, max_length=MAX_FILES)

    @field_validator("method")
    @classmethod
    def validate_method_is_barrierless(cls, value: RateTreatment) -> RateTreatment:
        """``method`` is the treatment of a rate with no saddle point, not of a path through one."""
        if value not in BARRIERLESS_RATE_TREATMENTS:
            raise _barrierless_refusal(
                W_KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS,
                f"'{value.value}' is the treatment of a path through a saddle point. A rate with no saddle point "
                "states one of "
                + ", ".join(f"'{m.value}'" for m in RateTreatment if m in BARRIERLESS_RATE_TREATMENTS)
                + ".",
                method=value.value,
            )
        return value

    @field_validator("dynamical_correction_factor")
    @classmethod
    def validate_correction_factor(cls, value: float | None) -> float | None:
        """``dynamical_correction_factor`` is greater than 0 and at most 1."""
        if value is not None and not (math.isfinite(value) and 0 < value <= 1):
            raise _barrierless_refusal(
                W_KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE,
                f"dynamical_correction_factor must be greater than 0 and at most 1; got {value:g}.",
                field="dynamical_correction_factor",
            )
        return value

    @model_validator(mode="after")
    def validate_fields_belong_to_the_method(self) -> Self:
        """Each field and file stated belongs to the stated method; no correction level beside no correction potential."""
        method = self.method

        def stated(names: tuple[str, ...]) -> list[str]:
            return [name for name in names if getattr(self, name) is not None]

        misplaced: list[str] = []
        if method is not RateTreatment.vrc_tst:
            misplaced += stated(_VRC_FIELDS)
        if method is not RateTreatment.phase_space_theory:
            misplaced += stated(_PST_FIELDS)
        if method is not RateTreatment.capture:
            misplaced += stated(_CAPTURE_FIELDS)
        if method is not RateTreatment.inverse_laplace_transform and self.high_pressure_kinetics_ref is not None:
            misplaced.append("high_pressure_kinetics_ref")
        if method is not RateTreatment.vrc_tst and any(f.kind is KineticsArtifactKind.vrc_flux for f in self.files):
            misplaced.append("files (vrc_flux)")
        if self.correction_potential_used is False and self.correction_level_of_theory is not None:
            misplaced.append("correction_level_of_theory (no correction potential was used)")
        if misplaced:
            raise _barrierless_refusal(
                W_KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD,
                f"{', '.join(misplaced)} does not belong to a rate of method '{method.value}'. Remove it or correct "
                "the method.",
                method=method.value,
                fields=misplaced,
            )
        return self


def check_fit_has_no_saddle_point(fit: Any) -> None:
    """Refuse a kinetics fit whose barrierless block sits beside a saddle point, or whose scan role has no block.

    :param fit: A ``BundleKineticsIn``.
    :raises CodedValidationError: ``kinetics_reaction_path_scan_needs_barrierless``,
        ``kinetics_barrierless_with_transition_state``, ``kinetics_barrierless_not_computed`` or
        ``kinetics_barrierless_protocol_contradiction``.
    """
    roles = {entry.role.value for entry in fit.source_calculations}
    if fit.barrierless is None:
        if "reaction_path_scan" in roles:
            raise _barrierless_refusal(
                W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS,
                "A calculation linked as reaction_path_scan backs the rate of a path with no saddle point; "
                "state barrierless.method (variational_tst_scan) or remove the link.",
                field="source_calculations",
            )
        return
    method = fit.barrierless.method.value
    stated: list[str] = []
    saddle_roles = roles & {"ts_energy", "freq", "irc"}
    if saddle_roles:
        stated.append("source_calculations (" + ", ".join(sorted(saddle_roles)) + ")")
    if fit.tunneling_model is not None or fit.tunneling_application is not None:
        stated.append("tunneling")
    if any(getattr(a, "role", None) == "transition_state" for a in fit.interpretation_assignments):
        stated.append("interpretation_assignments (transition_state)")
    if getattr(fit.determination, "transition_state_entry_ref", None) is not None:
        stated.append("determination.transition_state_entry_ref")
    if stated:
        raise _barrierless_refusal(
            W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
            f"A rate with barrierless.method '{method}' has no saddle point, and this fit states one in "
            f"{', '.join(stated)}. Remove it, or remove the barrierless block.",
            fields=stated,
            method=method,
        )
    if fit.scientific_origin.value != "computed":
        raise _barrierless_refusal(
            W_KINETICS_BARRIERLESS_NOT_COMPUTED,
            f"barrierless states how a computed rate was obtained; this fit's scientific_origin is "
            f"'{fit.scientific_origin.value}'.",
            scientific_origin=fit.scientific_origin.value,
        )
    declared = None if fit.protocol is None else fit.protocol.method_kind
    if declared is not None and declared.value == "saddle_point_tst":
        raise _barrierless_refusal(
            W_KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION,
            f"protocol.method_kind '{declared.value}' contradicts a rate with no saddle point "
            f"(barrierless.method '{method}').",
            method_kind=declared.value,
            method=method,
        )


def check_bundle_has_no_barrierless_fit_beside_transition_state(bundle: Any) -> None:
    """Refuse a bundle that carries a transition state and a barrierless fit.

    :param bundle: A ``ComputedReactionUploadRequest``.
    :raises CodedValidationError: ``kinetics_barrierless_with_transition_state``.
    """
    if bundle.transition_state is None:
        return
    for index, fit in enumerate(bundle.kinetics):
        if fit.barrierless is not None:
            raise _barrierless_refusal(
                W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
                f"kinetics[{index}] states barrierless.method '{fit.barrierless.method.value}', a rate with no "
                "saddle point, in a bundle that carries a transition_state. Deposit the barrierless rate in a "
                "bundle of its own.",
                field=f"kinetics[{index}].barrierless",
                method=fit.barrierless.method.value,
            )


def check_channel_treatment_has_no_saddle_point(treatment: Enum, transition_state_key: str | None) -> None:
    """Refuse a network path that states a saddle point and a treatment that has none.

    Phase space theory and an inverse Laplace transform may be stated of a path through a saddle point, as before.

    :param treatment: The treatment the path states, a ``RateTreatment``.
    :param transition_state_key: Local key of the path's saddle point, or ``None``.
    :raises CodedValidationError: ``kinetics_barrierless_with_transition_state``.
    """
    if transition_state_key is None or treatment.value not in _NO_SADDLE_POINT_TREATMENTS:
        return
    raise _barrierless_refusal(
        W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
        f"A path with a transition_state_key has a saddle point, and treatment '{treatment.value}' has none. "
        "Correct the treatment or leave out the transition_state_key.",
        field="transition_state_key",
        method=treatment.value,
    )
