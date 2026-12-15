"""What backs a computed rate that has no saddle point.

A rate with no saddle point states the method that produced it (``barrierless.method``) and what that method needs:

* ``vrc_tst``: the MESS input and the flux file as stored files, the sampling level of theory, the correction level
  (a level of theory, or ``none`` when no correction potential was used) and the dynamical correction factor
  ``0 < f <= 1`` (``1.0`` when none was applied). The sampled energies are not asked for. The files are stored, not
  parsed. The flux file is the one the master-equation input names, and carries the barrier label it belongs to.
* ``variational_tst_scan``: the per-point calculations the rate used (geometry and projected frequencies of each
  point), linked in the ``reaction_path_point`` role with an ordinal and a coordinate value, and the coordinate they
  are along, stated once.
* ``phase_space_theory``: the potential ``V(r) = -C / r**n`` as ``C`` and ``n``.
* ``capture``: the capture model and the properties it uses.
* ``inverse_laplace_transform``: the high-pressure-limit rate it starts from, cited by public ref.

``vrc_tst`` and ``phase_space_theory`` may state the symmetry factor given to the master-equation program with the parts
it is made of; :func:`tckdb_schemas.barrierless_symmetry.barrierless_symmetry_warnings` judges them.

A field is refused when it belongs to another method. A missing item is never refused: the deposit is accepted with a
warning and the record is not backed by calculations until it is complete.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Annotated, Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.common import SchemaBase
from tckdb_schemas.enums import (
    BARRIERLESS_RATE_TREATMENTS,
    CaptureModel,
    KineticsArtifactKind,
    PstPrefactorSource,
    PstTstLevel,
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
#: A scan or a path point is linked to a rate that states no barrierless method.
W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS = "kinetics_reaction_path_scan_needs_barrierless"
#: A path point states no ordinal or coordinate value, another link states one, or two points share an ordinal.
W_KINETICS_REACTION_PATH_POINT_INVALID = "kinetics_reaction_path_point_invalid"
#: A flux file states no barrier label, or another file states one.
W_KINETICS_BARRIERLESS_FILE_LABEL_INVALID = "kinetics_barrierless_file_label_invalid"
#: A symmetry factor is stated without the parts it is made of, or the facet counts are not stated together.
W_KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE = "kinetics_barrierless_symmetry_incomplete"

#: A symmetry factor or its parts contradict each other (more facets sampled than exist, identical fragments with
#: different symmetry numbers).
W_KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION = "kinetics_barrierless_symmetry_contradiction"

#: The most files one record carries.
MAX_FILES = 16

#: The widest value of a ``smallint`` and of an ``integer`` column: an out-of-range number is a 422, not a database error.
MAX_SMALLINT = 32767
MAX_INTEGER = 2147483647

#: What each method states, by family; a family used under another method is refused.
_VRC_FIELDS = (
    "sampling_level_of_theory",
    "correction_level",
    "dynamical_correction_factor",
    "sampling_relative_error",
    "facets_sampled",
    "facets_total",
)
_SYMMETRY_FIELDS = ("fragment_symmetry_numbers", "identical_fragments", "master_equation_symmetry_factor")
_PST_FIELDS = ("potential_prefactor_au", "potential_exponent", "tst_level", "prefactor_source")
_SCAN_FIELDS = ("path_coordinate",)
_CAPTURE_FIELDS = ("capture_model", "polarizability_angstrom3", "dipole_debye")

#: The file kinds that belong to a VRC-TST rate; ``mess_input`` and ``mess_output`` go with any method.
_VRC_FILE_KINDS = frozenset(
    {
        KineticsArtifactKind.vrc_flux,
        KineticsArtifactKind.vrc_sampling_template,
        KineticsArtifactKind.vrc_tst_input,
        KineticsArtifactKind.vrc_dividing_surfaces,
        KineticsArtifactKind.vrc_structure_input,
        KineticsArtifactKind.vrc_raw_flux,
    }
)

#: Treatments that have no saddle point at all; the others may be stated of a path through one.
_NO_SADDLE_POINT_TREATMENTS = frozenset({"vrc_tst", "variational_tst_scan", "capture"})

__all__ = [
    "MAX_FILES",
    "W_KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE",
    "W_KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD",
    "W_KINETICS_BARRIERLESS_FILE_LABEL_INVALID",
    "W_KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS",
    "W_KINETICS_BARRIERLESS_NOT_COMPUTED",
    "W_KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION",
    "W_KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION",
    "W_KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE",
    "W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE",
    "W_KINETICS_REACTION_PATH_POINT_INVALID",
    "W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS",
    "BarrierlessTreatmentIn",
    "KineticsArtifactIn",
    "PathCoordinateIn",
    "check_path_point_link",
    "check_bundle_has_no_barrierless_fit_beside_transition_state",
    "check_channel_treatment_has_no_saddle_point",
    "check_fit_has_no_saddle_point",
]


def _barrierless_refusal_error(code: str, detail: str, **context: object) -> CodedValidationError:
    return CodedValidationError(code, detail, context=dict(context), message_prefix=False)


class KineticsArtifactIn(ArtifactIn):
    """A file stored with a barrierless rate: a MESS input, a VRC-TST flux file or one of their companions.

    The transport of ``ArtifactIn`` (base64, optional zstd, declared sha256 and size) with a kind of its own. The
    server checks that the file is UTF-8 text and stores it as it came.

    ``mess_input`` and ``vrc_flux`` back a VRC-TST rate. The other kinds (``vrc_sampling_template``, ``vrc_tst_input``,
    ``vrc_dividing_surfaces``, ``vrc_structure_input``, ``vrc_raw_flux``, ``mess_output``) are optional attachments and
    never change what backs a rate.

    :param kind: What the file is.
    :param mess_barrier_label: ``vrc_flux`` only, and required there: the label of the barrier of the master-equation
        input the flux file belongs to (the name after ``Barrier`` in a MESS input). One barrierless channel has one
        label.
    """

    kind: KineticsArtifactKind  # type: ignore[assignment]
    mess_barrier_label: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^\S+$")

    @model_validator(mode="after")
    def validate_label_belongs_to_a_flux_file(self) -> Self:
        """A ``vrc_flux`` file states the barrier label it belongs to; no other file does."""
        is_flux = self.kind is KineticsArtifactKind.vrc_flux
        if is_flux == (self.mess_barrier_label is not None):
            return self
        raise _barrierless_refusal_error(
            W_KINETICS_BARRIERLESS_FILE_LABEL_INVALID,
            (
                "A vrc_flux file states mess_barrier_label, the label of the barrier of the master-equation input it "
                "belongs to."
                if is_flux
                else f"mess_barrier_label belongs to a vrc_flux file; a '{self.kind.value}' file states none."
            ),
            kind=self.kind.value,
        )


class PathCoordinateIn(SchemaBase):
    """The coordinate the per-point calculations of a variational rate are along, stated once.

    :param atom_indices: The two atoms of the bond, 1-based, in the numbering of the geometries of the points. The
        coordinate value of each point is the distance between them, in angstrom.
    """

    atom_indices: list[Annotated[int, Field(le=MAX_SMALLINT)]] = Field(min_length=2, max_length=2)

    @field_validator("atom_indices")
    @classmethod
    def validate_two_distinct_atoms(cls, value: list[int]) -> list[int]:
        """The bond joins two different atoms, numbered from 1."""
        if min(value) < 1 or value[0] == value[1]:
            raise ValueError("atom_indices are two different atoms, numbered from 1")
        return value


class BarrierlessTreatmentIn(SchemaBase):
    """The method of a rate with no saddle point, and what that method states.

    :param method: ``vrc_tst``, ``variational_tst_scan``, ``phase_space_theory``, ``capture`` or
        ``inverse_laplace_transform``.
    :param sampling_level_of_theory: ``vrc_tst``: the level of theory the dividing surfaces were sampled at.
    :param correction_level: ``vrc_tst``: the level of theory of the correction potential, or ``none`` when no
        correction potential was applied to the sampled one. Left out: not stated.
    :param dynamical_correction_factor: ``vrc_tst``: the dynamical correction factor ``f``, ``0 < f <= 1``; ``1.0``
        means none was applied. Left out: not stated.
    :param sampling_relative_error: ``vrc_tst``: the Monte Carlo uncertainty of the flux (1 sigma), as a fraction,
        greater than 0.
    :param fragment_symmetry_numbers: ``vrc_tst``, ``phase_space_theory``: the external rotational symmetry numbers
        of the two fragments (an atom is 1).
    :param identical_fragments: ``vrc_tst``, ``phase_space_theory``: whether the two fragments are the same species.
    :param facets_sampled: ``vrc_tst``: the sum of the sampler's face weights over the faces it sampled (the
        ``face_symm`` values of the sampled faces in VaReCoF).
    :param facets_total: ``vrc_tst``: the number of faces of the dividing surface (the product of the fragments'
        pivot-point counts in VaReCoF).
    :param master_equation_symmetry_factor: ``vrc_tst``, ``phase_space_theory``: the ``SymmetryFactor`` the
        master-equation input gives the barrier. It is judged against the parts above; a mismatch is a warning.
    :param potential_prefactor_au: ``phase_space_theory``: ``Cn`` of ``V(r) = -Cn / r**n``, in atomic units with ``r``
        in bohr.
    :param potential_exponent: ``phase_space_theory``: ``n`` of ``V(r) = -Cn / r**n``, greater than 2.
    :param tst_level: ``phase_space_theory``: the resolution of the number of states (``ej``, ``e``, ``t`` or ``j0``;
        MESS ``TSTLevel`` ``EJ``, ``E``, ``T``, ``J=0``).
    :param prefactor_source: ``phase_space_theory``: ``computed``, ``literature`` or ``estimated``. An estimated
        prefactor does not hold the record back; it is accepted with ``kinetics_barrierless_prefactor_estimated``
        and the rate reads as resting on an estimated model potential.
    :param path_coordinate: ``variational_tst_scan``: the bond the per-point calculations are along.
    :param capture_model: ``capture``: the model. ``langevin`` needs the polarizability; ``su_chesnavich`` and
        ``average_dipole_orientation`` need the polarizability and the dipole moment.
    :param polarizability_angstrom3: ``capture``: the polarizability of the neutral fragment, in cubic angstrom.
    :param dipole_debye: ``capture``: the dipole moment of the neutral fragment, in debye.
    :param high_pressure_kinetics_ref: ``inverse_laplace_transform``: public ref of the high-pressure-limit rate of
        the same reaction that the transform started from. Deposit that rate first.
    :param files: The MESS input (``mess_input``, any method), the flux file (``vrc_flux``, ``vrc_tst`` only) and the
        optional attachments (``vrc_sampling_template``, ``vrc_tst_input``, ``vrc_dividing_surfaces``,
        ``vrc_structure_input``, ``vrc_raw_flux``, ``mess_output``), stored with the record and not parsed.
    """

    method: RateTreatment
    sampling_level_of_theory: LevelOfTheoryRef | None = None
    correction_level: LevelOfTheoryRef | Literal["none"] | None = None
    dynamical_correction_factor: float | None = Field(default=None, allow_inf_nan=False)
    sampling_relative_error: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    fragment_symmetry_numbers: list[Annotated[int, Field(ge=1, le=MAX_SMALLINT)]] | None = Field(
        default=None, min_length=2, max_length=2
    )
    identical_fragments: bool | None = None
    facets_sampled: int | None = Field(default=None, ge=1, le=MAX_INTEGER)
    facets_total: int | None = Field(default=None, ge=1, le=MAX_INTEGER)
    master_equation_symmetry_factor: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    potential_prefactor_au: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    potential_exponent: int | None = Field(default=None, gt=2, le=32)
    tst_level: PstTstLevel | None = None
    prefactor_source: PstPrefactorSource | None = None
    path_coordinate: PathCoordinateIn | None = None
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
            raise _barrierless_refusal_error(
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
            raise _barrierless_refusal_error(
                W_KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE,
                f"dynamical_correction_factor must be greater than 0 and at most 1; got {value:g}.",
                field="dynamical_correction_factor",
            )
        return value

    @model_validator(mode="after")
    def validate_fields_belong_to_the_method(self) -> Self:
        """Each field and file stated belongs to the stated method."""
        method = self.method

        def stated(names: tuple[str, ...]) -> list[str]:
            return [name for name in names if getattr(self, name) is not None]

        misplaced: list[str] = []
        if method is not RateTreatment.vrc_tst:
            misplaced += stated(_VRC_FIELDS)
        if method not in (RateTreatment.vrc_tst, RateTreatment.phase_space_theory):
            misplaced += stated(_SYMMETRY_FIELDS)
        if method is not RateTreatment.phase_space_theory:
            misplaced += stated(_PST_FIELDS)
        if method is not RateTreatment.variational_tst_scan:
            misplaced += stated(_SCAN_FIELDS)
        if method is not RateTreatment.capture:
            misplaced += stated(_CAPTURE_FIELDS)
        if method is not RateTreatment.inverse_laplace_transform and self.high_pressure_kinetics_ref is not None:
            misplaced.append("high_pressure_kinetics_ref")
        if method is not RateTreatment.vrc_tst:
            kinds = sorted({f.kind.value for f in self.files if f.kind in _VRC_FILE_KINDS})
            misplaced += [f"files ({kind})" for kind in kinds]
        if misplaced:
            raise _barrierless_refusal_error(
                W_KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD,
                f"{', '.join(misplaced)} does not belong to a rate of method '{method.value}'. Remove it or correct "
                "the method.",
                method=method.value,
                fields=misplaced,
            )
        return self

    @model_validator(mode="after")
    def validate_one_barrier_label(self) -> Self:
        """One record is one barrierless channel: its flux files name one barrier of the master-equation input."""
        labels = sorted({f.mess_barrier_label for f in self.files if f.mess_barrier_label is not None})
        if len(labels) > 1:
            raise _barrierless_refusal_error(
                W_KINETICS_BARRIERLESS_FILE_LABEL_INVALID,
                "The flux files of one rate name more than one barrier of the master-equation input "
                f"({', '.join(labels)}). One rate is one barrierless channel; deposit each channel as its own rate.",
                kind=KineticsArtifactKind.vrc_flux.value,
                labels=labels,
            )
        return self

    @model_validator(mode="after")
    def validate_symmetry_is_stated_with_its_parts(self) -> Self:
        """A master-equation symmetry factor comes with the parts it is made of; the facet counts come together."""
        incomplete: list[str] = []
        if (self.facets_sampled is None) != (self.facets_total is None):
            incomplete.append("facets_sampled and facets_total are stated together")
        if self.master_equation_symmetry_factor is not None:
            needed = ["fragment_symmetry_numbers", "identical_fragments"]
            if self.method is RateTreatment.vrc_tst:
                needed += ["facets_sampled", "facets_total"]
            absent = [name for name in needed if getattr(self, name) is None]
            if absent:
                incomplete.append("master_equation_symmetry_factor needs " + ", ".join(absent))
        if incomplete:
            raise _barrierless_refusal_error(
                W_KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE,
                "; ".join(incomplete) + ". The factor given to the master-equation program is stated with the "
                "symmetry numbers and facet counts it is made of, not alone.",
                method=self.method.value,
                fields=incomplete,
            )
        return self

    @model_validator(mode="after")
    def validate_symmetry_parts_agree(self) -> Self:
        """No more facets are sampled than the surface has, and identical fragments share a symmetry number."""
        sentences: list[str] = []
        fields: list[str] = []
        if self.facets_sampled is not None and self.facets_total is not None and self.facets_sampled > self.facets_total:
            sentences.append("facets_sampled is greater than facets_total")
            fields += ["facets_sampled", "facets_total"]
        numbers = self.fragment_symmetry_numbers
        if self.identical_fragments is True and numbers is not None and numbers[0] != numbers[1]:
            sentences.append("identical_fragments is true and fragment_symmetry_numbers differ")
            fields += ["fragment_symmetry_numbers", "identical_fragments"]
        if sentences:
            raise _barrierless_refusal_error(
                W_KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION,
                "; ".join(sentences) + ". Identical fragments have equal symmetry numbers, and a dividing "
                "surface cannot have sampled more faces than it has.",
                method=self.method.value,
                fields=fields,
            )
        return self


def check_path_point_link(role: object, path_ordinal: int | None, path_coordinate_angstrom: float | None) -> None:
    """Refuse a source link whose path-point fields do not match its role.

    A ``reaction_path_point`` link states ``path_ordinal`` and ``path_coordinate_angstrom``; no other link does.

    :param role: The link's ``KineticsCalculationRole`` (or its value).
    :param path_ordinal: The point's position along the path, from 1.
    :param path_coordinate_angstrom: The coordinate value of the point, in angstrom.
    :raises CodedValidationError: ``kinetics_reaction_path_point_invalid``.
    """
    is_point = getattr(role, "value", role) == "reaction_path_point"
    stated = path_ordinal is not None and path_coordinate_angstrom is not None
    if is_point and not stated:
        raise _barrierless_refusal_error(
            W_KINETICS_REACTION_PATH_POINT_INVALID,
            "A calculation linked as reaction_path_point states path_ordinal and path_coordinate_angstrom.",
            fields=["path_ordinal", "path_coordinate_angstrom"],
        )
    if not is_point and (path_ordinal is not None or path_coordinate_angstrom is not None):
        raise _barrierless_refusal_error(
            W_KINETICS_REACTION_PATH_POINT_INVALID,
            "path_ordinal and path_coordinate_angstrom belong to a reaction_path_point link; "
            f"a '{getattr(role, 'value', role)}' link states neither.",
            fields=["path_ordinal", "path_coordinate_angstrom"],
        )


def check_fit_has_no_saddle_point(fit: Any) -> None:
    """Refuse a kinetics fit whose barrierless block sits beside a saddle point, or whose scan role has no block.

    :param fit: A ``BundleKineticsIn``.
    :raises CodedValidationError: ``kinetics_reaction_path_scan_needs_barrierless``,
        ``kinetics_reaction_path_point_invalid``, ``kinetics_barrierless_with_transition_state``, ``kinetics_barrierless_not_computed`` or
        ``kinetics_barrierless_protocol_contradiction``.
    """
    roles = {entry.role.value for entry in fit.source_calculations}
    path_roles = roles & {"reaction_path_scan", "reaction_path_point"}
    if fit.barrierless is None:
        if path_roles:
            raise _barrierless_refusal_error(
                W_KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS,
                f"A calculation linked as {' or '.join(sorted(path_roles))} backs the rate of a path with no saddle "
                "point; state barrierless.method (variational_tst_scan) or remove the link.",
                field="source_calculations",
            )
        return
    ordinals = [entry.path_ordinal for entry in fit.source_calculations if entry.path_ordinal is not None]
    if len(ordinals) != len(set(ordinals)):
        raise _barrierless_refusal_error(
            W_KINETICS_REACTION_PATH_POINT_INVALID,
            "Two reaction_path_point links state the same path_ordinal; each point of the path has its own.",
            fields=["path_ordinal"],
        )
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
        raise _barrierless_refusal_error(
            W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
            f"A rate with barrierless.method '{method}' has no saddle point, and this fit states one in "
            f"{', '.join(stated)}. Remove it, or remove the barrierless block.",
            fields=stated,
            method=method,
        )
    if fit.scientific_origin.value != "computed":
        raise _barrierless_refusal_error(
            W_KINETICS_BARRIERLESS_NOT_COMPUTED,
            f"barrierless states how a computed rate was obtained; this fit's scientific_origin is "
            f"'{fit.scientific_origin.value}'.",
            scientific_origin=fit.scientific_origin.value,
        )
    declared = None if fit.protocol is None else fit.protocol.method_kind
    if declared is not None and declared.value == "saddle_point_tst":
        raise _barrierless_refusal_error(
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
            raise _barrierless_refusal_error(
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
    raise _barrierless_refusal_error(
        W_KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
        f"A path with a transition_state_key has a saddle point, and treatment '{treatment.value}' has none. "
        "Correct the treatment or leave out the transition_state_key.",
        field="transition_state_key",
        method=treatment.value,
    )
