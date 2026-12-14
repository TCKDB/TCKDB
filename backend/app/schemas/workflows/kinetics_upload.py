import math
from typing import Annotated, Self

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import (
    A_UNIT_FACTORS,
    UNSTATED_RANGE_WINDOW_K,
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
    ArrheniusSumGroup,
    ArrheniusTerm,
    arrhenius_a_refusal,
    effective_units_refusal,
    judge_arrhenius_sums,
    summed_arrhenius_a_refusal,
    temperature_grid,
)
from tckdb_schemas.fragments.kinetics_bath_gas import (
    KineticsBathGasUpload,
    check_kinetics_bath_gas,
)
from tckdb_schemas.fragments.kinetics_evidence import (
    T0_K_DESCRIPTION,
    T0_K_MAX,
    # Re-exported: the class lives in the wire package, and importers
    # (``tests/services/test_conformer_selection_locator.py``) name it here.
    ConformerSelectionContentRef,  # noqa: F401
    KineticsInterpretationAssignmentUpload,
    KineticsTunnelingApplicationUpload,
    check_interpretation_set,
    check_tunneling_declaration_agrees,
    default_tunneling_model_from_application,
)
from tckdb_schemas.kinetics_declarations import (
    KineticsApplicabilityDeclaration,
    KineticsDeterminationDeclaration,
    KineticsProtocolDeclaration,
    kinetics_declaration_context,
    kinetics_declaration_error,
)
from tckdb_schemas.rights import DepositRights

from app.chemistry.network_kinetics_eval import KineticsEvaluationError, PlogEntry, evaluate_multi_plog
from app.chemistry.units import (
    convert_ea_to_kj_mol,
    validate_a_units_for_molecularity,
    validate_a_units_for_unstated_direction,
)
from app.db.models.common import (
    ActivationEnergyUnits,
    ArrheniusAUnits,
    KineticsDegeneracyConvention,
    KineticsDirection,
    KineticsModelKind,
    KineticsUncertaintyKind,
    PressureContext,
    ScientificOriginKind,
    TunnelingModel,
)
from app.schemas.common import SchemaBase
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.fragments.refs import LevelOfTheoryRef, SoftwareReleaseRef, WorkflowToolReleaseRef
from app.schemas.reaction_family import check_reaction_family_statement
from app.schemas.utils import normalize_optional_text, normalize_tunneling_model
from app.schemas.workflows.literature_upload import LiteratureUploadRequest


def _validate_a_units_orders(a_units: ArrheniusAUnits, orders: tuple[int, ...]) -> None:
    """One order (the side the direction names), or ``(reactant_order, product_order)`` when it names none."""
    if len(orders) == 1:
        validate_a_units_for_molecularity(a_units, orders[0])
    else:
        validate_a_units_for_unstated_direction(a_units, *orders)


def _validate_a_units_named(field: str, a_units: ArrheniusAUnits, orders: tuple[int, ...]) -> None:
    """Validate A-units against molecularity, naming the offending field on failure.

    Wraps :func:`validate_a_units_for_molecularity` so a rejected sibling
    A-factor (a ``multi_arrhenius`` term, PLOG entry, or falloff k0) reports
    which term failed without leaking database ids.

    Adding the field name must not cost the code
    -------------------------------------------
    The wrapped check raises :class:`~tckdb_schemas.coded_error.CodedValidationError`,
    which is a ``ValueError``, so the obvious ``except ValueError: raise
    ValueError(f"{field}: {exc}")`` re-raised a *plain* ``ValueError`` and
    the declared code was gone before any promotion rule could see it.
    order-2 ``a_units`` on a unimolecular ``plog_entries[1]`` reached the
    client as the generic ``request_validation_error`` -- these validators
    run while the request body is being parsed, so the fallback is the
    request one -- while the identical mistake on the main-line ``a_units``,
    which calls the check directly, arrived as
    ``arrhenius_a_units_molecularity_mismatch``. Same refusal, two contracts,
    decided by whether a wrapper happened to be in the way.

    So the coded case is caught first and re-raised *as itself*: same code,
    same context (plus the field, which is the machine-readable form of what
    the prefix says in prose), and ``str(exc)`` byte-identical to what the
    lossy version produced. ``message_prefix=False`` is what keeps it
    identical -- the default would insert the code ahead of the field and
    move a published message.

    Note what the prefix does *not* become. The message now starts with
    ``"plog_entries[1].a_units: "``, and a leading token is promoted to a code only
    where :mod:`app.api.code_catalogue` calls it a code. A field path is not
    catalogued, so it cannot be mistaken for one; the code arrives because
    the exception declares it, never because of where it sits in a sentence.
    """
    try:
        _validate_a_units_orders(a_units, orders)
    except CodedValidationError as exc:
        raise CodedValidationError(
            exc.code,
            f"{field}: {exc}",
            context={**exc.context, "field": field},
            message_prefix=False,
        ) from exc
    except ValueError as exc:
        # Defensive, and currently unreachable: every raise in
        # ``validate_a_units_for_molecularity`` is coded. Kept so that a
        # future uncoded ValueError still gets its field named rather than
        # silently losing the context this helper exists to add.
        raise ValueError(f"{field}: {exc}") from exc


class KineticsReactionParticipantUpload(SchemaBase):
    """Workflow-facing ordered participant slot for a kinetics upload.

    :param species_entry: Species-entry identity payload to resolve or create.
    :param note: Optional note stored on the structured participant row.
    """

    species_entry: SpeciesEntryIdentityPayload
    note: str | None = None

    @model_validator(mode="after")
    def normalize_note(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self


class KineticsReactionUpload(SchemaBase):
    """Workflow-facing reaction content embedded in a kinetics upload.

    :param reaction_family: Optional reaction-family label.
    :param reaction_family_source_note: Required when ``reaction_family`` is not a supported canonical family.
    :param reactants: Ordered structured participants on the reactant side.
    :param products: Ordered structured participants on the product side.
    """

    reaction_family: str | None = None
    reaction_family_source_note: str | None = None
    reaction_family_not_listed: StrictBool = Field(
        default=False,
        description=(
            "True when reaction_family is deliberately not a listed family although it is close to one; "
            "without it, a name close to a listed family is refused with the listed name(s). "
            "Requires reaction_family and, as for any unlisted name, reaction_family_source_note."
        ),
    )
    reactants: list[KineticsReactionParticipantUpload] = Field(min_length=1)
    products: list[KineticsReactionParticipantUpload] = Field(min_length=1)

    @field_validator("reaction_family", "reaction_family_source_note")
    @classmethod
    def normalize_reaction_family(cls, value: str | None) -> str | None:
        return normalize_optional_text(value)

    @model_validator(mode="after")
    def validate_reaction_family(self) -> Self:
        check_reaction_family_statement(
            self.reaction_family, self.reaction_family_source_note, self.reaction_family_not_listed
        )
        return self


class FalloffUpload(SchemaBase):
    """Pressure-dependent falloff parameters.

    The high-pressure-limit (k∞) Arrhenius parameters are the top-level
    ``a``/``n``/``reported_ea`` on the kinetics request; this block carries
    the low-pressure-limit (k0) Arrhenius and the broadening coefficients.
    Which broadening columns matter is set by the request ``model_kind``
    (``lindemann`` = none; ``troe`` = ``troe_*``; ``sri`` = ``sri_*``).
    """

    low_a: float
    low_a_units: ArrheniusAUnits | None = None
    low_n: float | None = None
    low_ea_kj_mol: float | None = None

    troe_alpha: float | None = None
    troe_t3: float | None = None
    troe_t1: float | None = None
    troe_t2: float | None = None

    sri_a: float | None = None
    sri_b: float | None = None
    sri_c: float | None = None
    sri_d: float | None = None
    sri_e: float | None = None

    note: str | None = None


class ThirdBodyEfficiencyUpload(SchemaBase):
    """A per-collider third-body efficiency for a falloff/third-body rate.

    The collider is given by scientific content (a species identity), which
    the workflow resolves to a graph-level species. ``efficiency`` scales
    the effective bath-gas concentration [M] contributed by that collider.
    """

    collider: SpeciesEntryIdentityPayload
    efficiency: float = Field(ge=0)


class PlogEntryUpload(SchemaBase):
    """One pressure entry of a standalone PLOG rate."""

    entry_index: int = Field(ge=1)
    pressure_bar: float = Field(gt=0)
    a: float
    a_units: ArrheniusAUnits | None = None
    n: float | None = None
    ea_kj_mol: float | None = None


class MultiArrheniusEntryUpload(SchemaBase):
    """One modified-Arrhenius term of a sum-of-Arrhenius rate.

    A Chemkin ``DUPLICATE`` channel's rate coefficient is the sum of these
    terms. Unlike a PLOG entry there is no pressure — the terms are summed,
    not interpolated. ``reported_ea``/``reported_ea_units`` are converted to
    ``ea_kj_mol`` by the workflow, mirroring the top-level Arrhenius fields.
    """

    entry_index: int = Field(ge=1)
    a: float
    a_units: ArrheniusAUnits | None = None
    n: float | None = None
    reported_ea: float | None = None
    reported_ea_units: ActivationEnergyUnits | None = None

    @model_validator(mode="after")
    def validate_reported_ea_pair(self) -> Self:
        has_value = self.reported_ea is not None
        has_units = self.reported_ea_units is not None
        if has_value != has_units:
            raise ValueError(
                "reported_ea and reported_ea_units must both be provided "
                "or both omitted."
            )
        return self


class ChebyshevUpload(SchemaBase):
    """A standalone Chebyshev k(T,P) surface.

    ``coefficients`` is the n_temperature × n_pressure coefficient matrix
    (list of rows).
    """

    n_temperature: int = Field(ge=1)
    n_pressure: int = Field(ge=1)
    tmin_k: float | None = Field(default=None, gt=0)
    tmax_k: float | None = Field(default=None, gt=0)
    pmin_bar: float | None = Field(default=None, gt=0)
    pmax_bar: float | None = Field(default=None, gt=0)
    coefficients: list[list[float]]

    @model_validator(mode="after")
    def validate_grid(self) -> Self:
        if len(self.coefficients) != self.n_temperature or any(
            len(row) != self.n_pressure for row in self.coefficients
        ):
            raise ValueError("Chebyshev coefficients must be an n_temperature x n_pressure matrix.")
        if any(not math.isfinite(value) for row in self.coefficients for value in row):
            raise ValueError("Chebyshev coefficients must all be finite.")
        if self.tmin_k is None or self.tmax_k is None or self.pmin_bar is None or self.pmax_bar is None:
            raise ValueError("Chebyshev kinetics requires finite T and P bounds.")
        if self.tmin_k > self.tmax_k or self.pmin_bar > self.pmax_bar:
            raise ValueError("Chebyshev bounds must be ordered.")
        return self


class KineticsUploadRequest(SchemaBase):
    """Workflow-facing kinetics upload payload.

    The backend resolves reaction identity/entry, optional literature, and
    optional software/workflow provenance, then creates the kinetics row.

    For computed kinetics, ``energy_level_of_theory`` declares the SP level
    of theory used for the electronic energies.  The backend automatically
    finds the matching SP calculations on each reaction participant's
    conformer and links them as source calculations.  If the lookup is
    ambiguous (e.g., multiple conformers), the upload fails with a clear
    error.

    :param reaction: Reaction described by scientific content.
    :param scientific_origin: Scientific origin category.
    :param model_kind: Kinetics functional form.
    :param is_third_body: True for a simple ``+M`` third-body reaction (no
        falloff), which raises the effective main-line Arrhenius A-units
        order by one.
    :param energy_level_of_theory: SP level of theory for source-calc auto-resolution. The kinetics energy level names method, basis and qualifiers. Spin treatment is per participant. When at least one participant is open-shell, closed-shell participants (singlets computed restricted, restricted-open, or unrestricted collapsing to restricted) do not constrain it; the open-shell participants must share one reference (unrestricted or restricted-open), and a stated spin treatment names that reference. When every participant is closed-shell, a stated spin treatment must match their spin treatment.
    :param bath_gas: Optional bath gas the rate was obtained for (species entries with mole
        fractions summing to 1; not valid at ``pressure_context='high_p_limit'``).
    :param literature: Optional literature submission payload.
    :param software_release: Optional software provenance reference (fitting tool).
    :param workflow_tool_release: Optional workflow-tool provenance reference.
    :param a: Optional Arrhenius pre-exponential factor.
    :param a_units: Optional units for the pre-exponential factor.
    :param n: Optional temperature exponent.
    :param t0_k: Reference temperature T0 in K, so that
        ``k = A (T/T0)^n exp(-Ea/RT)``. Defaults to 1 K.
    :param reported_ea: Optional activation energy in reported units.
    :param reported_ea_units: Units for ``reported_ea`` (required when reported).
    :param tmin_k: Optional minimum valid temperature in K.
    :param tmax_k: Optional maximum valid temperature in K.
    :param degeneracy: Optional finite, strictly positive reaction-path degeneracy.
    :param degeneracy_convention: Whether degeneracy is already included in the rate.
    :param tunneling_model: Optional tunneling model label.
    :param determination: Needs ``direction`` and a literature or workflow tool.
    :param applicability: Optional declaration of what the coefficient is.
    :param protocol: Optional declaration of how the rate was produced.
    :param note: Optional free-text note.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "reaction": {
                        "reactants": [
                            {
                                "species_entry": {
                                    "smiles": "[H]",
                                    "charge": 0,
                                    "multiplicity": 2
                                }
                            },
                            {
                                "species_entry": {
                                    "smiles": "[H]",
                                    "charge": 0,
                                    "multiplicity": 2
                                }
                            }
                        ],
                        "products": [
                            {
                                "species_entry": {
                                    "smiles": "[H][H]",
                                    "charge": 0,
                                    "multiplicity": 1
                                }
                            }
                        ]
                    },
                    "scientific_origin": "computed",
                    "model_kind": "modified_arrhenius",
                    "direction": "forward",
                    "reversible": False,
                    "a": 1230000000000.0,
                    "a_units": "cm3_mol_s",
                    "n": 0.0
                }
            ]
        },
    )

    reaction: KineticsReactionUpload
    scientific_origin: ScientificOriginKind
    model_kind: KineticsModelKind = KineticsModelKind.modified_arrhenius
    direction: KineticsDirection | None = None
    reversible: bool | None = Field(
        default=None,
        description="Whether the reverse rate follows from equilibrium (true) or the rate is one-way (false). "
        "Omitted: not stated.",
    )
    is_third_body: bool = False

    # Optional, attributed claims (never inferred, never defaulted, null when not
    # stated). Their rules are ``kinetics_declaration_error``, shared with the bundle
    # route, the workflows and the client builder.
    determination: KineticsDeterminationDeclaration | None = None
    applicability: KineticsApplicabilityDeclaration | None = None
    protocol: KineticsProtocolDeclaration | None = None

    energy_level_of_theory: LevelOfTheoryRef | None = None

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    # Deposit-time license agreement; see ``tckdb_schemas.rights``. Optional
    # so existing clients keep working -- absence bites at release time.
    rights: DepositRights | None = None

    # Public, opaque handle for a pressure-dependent network counterpart.
    # Upload payloads must never accept database primary keys;
    # the workflow resolves this handle to its internal FK.
    network_kinetics_ref: str | None = Field(default=None, min_length=1)

    a: float | None = None
    a_units: ArrheniusAUnits | None = None
    n: float | None = None
    t0_k: float = Field(
        default=1.0, gt=0, le=T0_K_MAX, allow_inf_nan=False, description=T0_K_DESCRIPTION
    )
    reported_ea: float | None = None
    reported_ea_units: ActivationEnergyUnits | None = None

    a_uncertainty: float | None = None
    a_uncertainty_kind: KineticsUncertaintyKind | None = None
    n_uncertainty: float | None = None
    d_reported_ea: float | None = None

    tmin_k: float | None = Field(default=None, gt=0)
    tmax_k: float | None = Field(default=None, gt=0)

    degeneracy: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    degeneracy_convention: KineticsDegeneracyConvention = (
        KineticsDegeneracyConvention.unknown
    )
    tunneling_model: TunnelingModel | None = None
    interpretation_assignments: list[KineticsInterpretationAssignmentUpload] = Field(default_factory=list)
    tunneling_application: KineticsTunnelingApplicationUpload | None = None
    pressure_context: PressureContext | None = None
    pressure_bar: float | None = Field(default=None, gt=0)
    bath_gas: list[KineticsBathGasUpload] = Field(
        default_factory=list,
        description=(
            "The bath gas this rate was obtained for, where the depositor states it: each "
            "component is a species entry (by content) with its mole fraction. The fractions sum "
            "to 1 and the same species is named once. Meaningless for a high-pressure-limit rate "
            "(refused). Empty means not stated; it is never inferred."
        ),
    )

    falloff: FalloffUpload | None = None
    third_body_efficiencies: list[ThirdBodyEfficiencyUpload] = Field(
        default_factory=list
    )
    plog_entries: list[PlogEntryUpload] = Field(default_factory=list)
    plog_terms: list[Annotated[list[PlogEntryUpload], Field(min_length=1)]] = Field(
        default_factory=list,
        description=(
            "The terms of a multi_plog record, at least two: each is a complete PLOG table (its own pressure grid, "
            "entries at one pressure summed) and the rate is the sum of the terms' PLOG values. Required for "
            "multi_plog and refused for every other model_kind."
        ),
    )
    arrhenius_entries: list[MultiArrheniusEntryUpload] = Field(default_factory=list)
    chebyshev: ChebyshevUpload | None = None
    note: str | None = None

    @field_validator("tunneling_model", mode="before")
    @classmethod
    def _normalize_tunneling(cls, v):
        return normalize_tunneling_model(v)

    @model_validator(mode="after")
    def normalize_optional_text_fields(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_pressure_context(self) -> Self:
        if (
            self.pressure_context == PressureContext.apparent_at_pressure
            and self.pressure_bar is None
        ):
            raise ValueError(
                "pressure_context='apparent_at_pressure' requires pressure_bar."
            )
        return self

    @model_validator(mode="after")
    def validate_reported_ea_pair(self) -> Self:
        has_value = self.reported_ea is not None
        has_units = self.reported_ea_units is not None
        if has_value != has_units:
            raise ValueError(
                "reported_ea and reported_ea_units must both be provided or both omitted."
            )
        return self

    @model_validator(mode="after")
    def validate_bath_gas(self) -> Self:
        """A stated bath gas is a composition the rate could have been obtained for.

        Not at the ``high_p_limit`` pressure context (the limit has no collider), each species at most
        once, and the mole fractions sum to 1.0 within 1e-9, as for a network solve's bath gas. An
        empty list is "not stated" and is never refused or inferred.
        """
        check_kinetics_bath_gas(
            pressure_context=self.pressure_context,
            mole_fractions=[bg.mole_fraction for bg in self.bath_gas],
            identities=[bg.species_entry.model_dump_json() for bg in self.bath_gas],
        )
        return self

    @model_validator(mode="after")
    def validate_temperature_range(self) -> Self:
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise ValueError("tmin_k must be less than or equal to tmax_k.")
        return self

    @model_validator(mode="after")
    def validate_multi_arrhenius(self) -> Self:
        """Bind ``multi_arrhenius`` to its sum-of-terms child rows.

        A DUPLICATE channel is a sum of at least two modified-Arrhenius
        terms; the scalar ``a`` must stay unset because the coefficient lives
        in the child entries, and the entry indices must be unique.
        """
        is_multi = self.model_kind == KineticsModelKind.multi_arrhenius
        if is_multi:
            if len(self.arrhenius_entries) < 2:
                raise ValueError(
                    "model_kind='multi_arrhenius' requires at least two "
                    "arrhenius_entries (a sum of modified-Arrhenius terms)."
                )
            if self.a is not None:
                raise ValueError(
                    "model_kind='multi_arrhenius' must not set the scalar 'a'; "
                    "the terms live in arrhenius_entries."
                )
        elif self.arrhenius_entries:
            raise ValueError(
                "arrhenius_entries are only valid when "
                "model_kind='multi_arrhenius'."
            )
        indices = [e.entry_index for e in self.arrhenius_entries]
        if len(set(indices)) != len(indices):
            raise ValueError("arrhenius_entries entry_index values must be unique.")
        return self

    @model_validator(mode="after")
    def validate_multi_plog(self) -> Self:
        """Bind ``multi_plog`` to its terms: at least two, no scalar ``a``, unique ``entry_index`` inside a term."""
        if self.model_kind != KineticsModelKind.multi_plog:
            return self
        if len(self.plog_terms) < 2:
            raise ValueError(
                "model_kind='multi_plog' requires at least two plog_terms (a sum of complete PLOG tables)."
            )
        if self.a is not None:
            raise ValueError(
                "model_kind='multi_plog' must not set the scalar 'a'; the terms live in plog_terms."
            )
        for term in self.plog_terms:
            indices = [e.entry_index for e in term]
            if len(set(indices)) != len(indices):
                raise ValueError("entry_index values must be unique within each of plog_terms.")
        return self

    @model_validator(mode="after")
    def validate_a_uncertainty_kind(self) -> Self:
        has_value = self.a_uncertainty is not None
        has_kind = self.a_uncertainty_kind is not None
        if has_value != has_kind:
            raise ValueError(
                "a_uncertainty and a_uncertainty_kind must both be provided "
                "or both omitted."
            )
        if (
            self.a_uncertainty_kind == KineticsUncertaintyKind.multiplicative
            and self.a_uncertainty is not None
            and self.a_uncertainty < 1.0
        ):
            raise ValueError(
                "Multiplicative a_uncertainty must be >= 1.0 (factor f, "
                "with the true value within [A/f, A*f])."
            )
        return self

    def _rate_side_counts(self) -> tuple[int, ...]:
        """Species on the side the coefficient is a rate *of*.

        A forward coefficient is a rate of the reactants, a reverse one of the products, so
        one count. A record that states no direction could be either, and none is assumed: it returns
        ``(reactants, products)`` (one count when they are equal) and the check accepts units of
        either side's order.
        """
        reactants, products = len(self.reaction.reactants), len(self.reaction.products)
        if self.direction == KineticsDirection.forward:
            return (reactants,)
        if self.direction == KineticsDirection.reverse:
            return (products,)
        return (reactants,) if reactants == products else (reactants, products)

    def _main_line_molecularities(self) -> tuple[int, ...]:
        """Effective concentration order(s) of the main-line Arrhenius rate.

        One order when the direction (or equal sides) fixes it, ``(reactant, product)`` orders when an
        unstated direction leaves it open.

        A *simple* third-body reaction (generic ``+M`` collider, no falloff)
        carries a ``[M]`` term on the main line, raising the order by one.
        Falloff reactions keep the side's count: their main line is the
        high-pressure limit k∞ (M excluded); the low-pressure limit k0 is
        one order higher and validated via ``falloff.low_a_units``.
        """
        sides = self._rate_side_counts()
        extra = 1 if self.is_third_body and self.falloff is None else 0
        return tuple(side + extra for side in sides)

    @model_validator(mode="after")
    def validate_third_body_is_meaningful(self) -> Self:
        """PLOG (plain or multi_plog) and Chebyshev are never third-body reactions.

        Both parameterizations already carry the full pressure dependence, so
        CHEMKIN does not admit a ``+M`` third-body designation on them.
        Accepting the flag was not merely cosmetic: it made
        :meth:`_main_line_molecularities` raise the expected A-unit order by
        one, so a PLOG entry carrying the CORRECT units for its molecularity
        was rejected while one carrying the units of the next order up was
        accepted.

        Declared ahead of the A-unit validators so the actionable message
        wins: validators run in definition order, and the inflated-order unit
        error would otherwise mask the real cause.
        """
        if self.is_third_body and self.model_kind in {
            KineticsModelKind.plog,
            KineticsModelKind.multi_plog,
            KineticsModelKind.chebyshev,
        }:
            raise ValueError(
                f"model_kind='{self.model_kind.value}' cannot be a third-body "
                "reaction: the parameterization already encodes the pressure "
                "dependence, and is_third_body would raise the expected A-unit "
                "order by one."
            )
        return self

    @model_validator(mode="after")
    def validate_a_units_vs_molecularity(self) -> Self:
        if self.a_units is None:
            return self
        orders = self._main_line_molecularities()
        _validate_a_units_orders(self.a_units, orders)
        return self

    @model_validator(mode="after")
    def validate_arrhenius_entries_a_units(self) -> Self:
        """Every summed ``multi_arrhenius`` term is the SAME reaction rate, so
        each term's ``a_units`` must match the main-line molecularity.
        """
        orders = self._main_line_molecularities()
        for entry in self.arrhenius_entries:
            if entry.a_units is None:
                continue
            _validate_a_units_named(
                f"arrhenius_entries[{entry.entry_index}].a_units",
                entry.a_units,
                orders,
            )
        return self

    @model_validator(mode="after")
    def validate_plog_entries_a_units(self) -> Self:
        """Each PLOG pressure entry's A is the reaction's rate at that pressure,
        so its ``a_units`` shares the main-line molecularity.
        """
        orders = self._main_line_molecularities()
        for entry in self.plog_entries:
            if entry.a_units is None:
                continue
            _validate_a_units_named(
                f"plog_entries[{entry.entry_index}].a_units",
                entry.a_units,
                orders,
            )
        return self

    @model_validator(mode="after")
    def validate_plog_terms_a_units(self) -> Self:
        """Each entry of each term is the rate at its pressure, so its ``a_units`` shares the main-line molecularity."""
        orders = self._main_line_molecularities()
        for t, term in enumerate(self.plog_terms):
            for i, entry in enumerate(term):
                if entry.a_units is None:
                    continue
                _validate_a_units_named(f"plog_terms[{t}][{i}].a_units", entry.a_units, orders)
        return self

    @model_validator(mode="after")
    def validate_falloff_low_a_units(self) -> Self:
        """The low-pressure-limit k0 Arrhenius is by definition one order higher
        than k∞, so ``falloff.low_a_units`` validates one order above the
        coefficient's side (reactants forward, products reverse, either when
        no direction is stated) regardless of ``is_third_body``.
        """
        if self.falloff is None or self.falloff.low_a_units is None:
            return self
        sides = self._rate_side_counts()
        _validate_a_units_named(
            "falloff.low_a_units", self.falloff.low_a_units, tuple(side + 1 for side in sides)
        )
        return self

    @model_validator(mode="after")
    def validate_model_scientific_content(self) -> Self:
        """A fit must carry parameters for the declared functional form."""
        scalar_models = {
            KineticsModelKind.arrhenius, KineticsModelKind.modified_arrhenius,
            KineticsModelKind.lindemann, KineticsModelKind.troe, KineticsModelKind.sri,
        }
        if self.model_kind in scalar_models and self.a is None:
            raise ValueError(
                f"model_kind='{self.model_kind.value}' requires scalar a: a declared "
                "functional form must carry its rate coefficient. (model_kind "
                "defaults to 'modified_arrhenius' when omitted.)"
            )
        if self.model_kind in {KineticsModelKind.lindemann, KineticsModelKind.troe, KineticsModelKind.sri} and self.falloff is None:
            raise ValueError(f"model_kind='{self.model_kind.value}' requires falloff parameters.")
        if self.model_kind == KineticsModelKind.plog and not self.plog_entries:
            raise ValueError("model_kind='plog' requires plog_entries.")
        if self.model_kind == KineticsModelKind.chebyshev and self.chebyshev is None:
            raise ValueError("model_kind='chebyshev' requires chebyshev.")
        # Which child blocks a functional form may carry, derived from what
        # CHEMKIN/Cantera actually permit rather than from tidiness.
        #
        # Per-collider third-body efficiencies belong to the ``+M`` term, NOT
        # to the rate expression. ``H + O2 + M <=> HO2 + M`` is a plain
        # modified-Arrhenius rate with an enhanced-efficiency list, and that
        # combination appears in every published combustion mechanism; a
        # DUPLICATE pair of such lines is equally routine. Efficiencies are
        # excluded only from PLOG and Chebyshev, whose parameterizations
        # already encode the bath-gas dependence — attaching efficiencies
        # there would double-count it (and Cantera rejects it outright).
        allowed_children = {
            KineticsModelKind.arrhenius: ("third_body_efficiencies",),
            KineticsModelKind.modified_arrhenius: ("third_body_efficiencies",),
            KineticsModelKind.multi_arrhenius: ("arrhenius_entries", "third_body_efficiencies"),
            KineticsModelKind.lindemann: ("falloff", "third_body_efficiencies"),
            KineticsModelKind.troe: ("falloff", "third_body_efficiencies"),
            KineticsModelKind.sri: ("falloff", "third_body_efficiencies"),
            KineticsModelKind.plog: ("plog_entries",), KineticsModelKind.chebyshev: ("chebyshev",),
            KineticsModelKind.multi_plog: ("plog_terms",),
        }[self.model_kind]
        present = {
            "falloff": self.falloff is not None,
            "third_body_efficiencies": bool(self.third_body_efficiencies),
            "plog_entries": bool(self.plog_entries),
            "plog_terms": bool(self.plog_terms),
            "arrhenius_entries": bool(self.arrhenius_entries),
            "chebyshev": self.chebyshev is not None,
        }
        forbidden = [name for name, has_value in present.items() if has_value and name not in allowed_children]
        if forbidden:
            raise ValueError(f"model_kind='{self.model_kind.value}' forbids {', '.join(forbidden)}.")
        return self

    @model_validator(mode="after")
    def validate_arrhenius_a(self) -> Self:
        """Each single expression has a finite ``a`` above zero; terms of a sum any finite sign."""
        rate_is_scalar_expression = self.model_kind not in {
            KineticsModelKind.plog,
            KineticsModelKind.multi_plog,
            KineticsModelKind.chebyshev,
        }
        refusal = arrhenius_a_refusal(self.a, field="a", alone=rate_is_scalar_expression)
        if refusal is None and self.falloff is not None:
            refusal = arrhenius_a_refusal(self.falloff.low_a, field="falloff.low_a", alone=True)
        if refusal is None:
            refusal = summed_arrhenius_a_refusal(
                ("sum", f"arrhenius_entries[{i}].a", e.a) for i, e in enumerate(self.arrhenius_entries)
            )
        if refusal is None:
            refusal = summed_arrhenius_a_refusal(
                (e.pressure_bar, f"plog_entries[{i}].a", e.a) for i, e in enumerate(self.plog_entries)
            )
        if refusal is None:
            # Entries of two terms at one pressure are not a sum: each term is its own table.
            refusal = summed_arrhenius_a_refusal(
                ((t, e.pressure_bar), f"plog_terms[{t}][{i}].a", e.a)
                for t, term in enumerate(self.plog_terms)
                for i, e in enumerate(term)
            )
        if refusal is not None:
            raise refusal
        return self

    def _arrhenius_sum_groups(self) -> list[ArrheniusSumGroup]:
        """The sums of the rate: a ``multi_arrhenius`` set's terms, and each PLOG pressure's entries.

        For ``multi_plog`` the pressure groups are per term.

        A term that states no ``a_units`` takes the record's, as an export does. ``a`` is taken to one unit, ``n`` and
        the activation energy default to zero, and ``T0`` is 1 K for a term of a sum.
        """

        def term(a: float, units: ArrheniusAUnits | None, n: float | None, ea_kj_mol: float | None) -> ArrheniusTerm:
            factor = 1.0 if units is None else A_UNIT_FACTORS[units.value][1]
            return ArrheniusTerm(a * factor, n or 0.0, ea_kj_mol or 0.0)

        groups: list[ArrheniusSumGroup] = []
        if self.model_kind == KineticsModelKind.multi_arrhenius and self.arrhenius_entries:
            units = [e.a_units or self.a_units for e in self.arrhenius_entries]
            groups.append(
                ArrheniusSumGroup(
                    "arrhenius_entries",
                    tuple(
                        term(
                            e.a,
                            u,
                            e.n,
                            None
                            if e.reported_ea is None or e.reported_ea_units is None
                            else convert_ea_to_kj_mol(e.reported_ea, e.reported_ea_units),
                        )
                        for e, u in zip(self.arrhenius_entries, units, strict=True)
                    ),
                    tuple(u.value if u is not None else None for u in units),
                )
            )
        by_pressure: dict[float, list[PlogEntryUpload]] = {}
        for entry in self.plog_entries:
            by_pressure.setdefault(entry.pressure_bar, []).append(entry)
        for pressure, entries in by_pressure.items():
            units = [e.a_units or self.a_units for e in entries]
            groups.append(
                ArrheniusSumGroup(
                    "plog_entries",
                    tuple(term(e.a, u, e.n, e.ea_kj_mol) for e, u in zip(entries, units, strict=True)),
                    tuple(u.value if u is not None else None for u in units),
                    pressure,
                )
            )
        for t, table in enumerate(self.plog_terms):
            by_term_pressure: dict[float, list[PlogEntryUpload]] = {}
            for entry in table:
                by_term_pressure.setdefault(entry.pressure_bar, []).append(entry)
            for pressure, entries in by_term_pressure.items():
                units = [e.a_units or self.a_units for e in entries]
                groups.append(
                    ArrheniusSumGroup(
                        f"plog_terms[{t}]",
                        tuple(term(e.a, u, e.n, e.ea_kj_mol) for e, u in zip(entries, units, strict=True)),
                        tuple(u.value if u is not None else None for u in units),
                        pressure,
                    )
                )
        return groups

    @model_validator(mode="after")
    def validate_arrhenius_sums(self) -> Self:
        """Every sum of terms (a DUPLICATE set, a PLOG pressure) is in one unit and is finite and above zero over its range."""
        refusal = judge_arrhenius_sums(
            self._arrhenius_sum_groups(), tmin_k=self.tmin_k, tmax_k=self.tmax_k
        ).refusal
        if refusal is not None:
            raise refusal
        return self

    @model_validator(mode="after")
    def validate_multi_plog_units(self) -> Self:
        """The terms of a ``multi_plog`` record are summed, so every entry of every term is in one unit of ``A``."""
        if not self.plog_terms:
            return self
        refusal = effective_units_refusal(
            [e.a_units or self.a_units for table in self.plog_terms for e in table], field="plog_terms"
        )
        if refusal is not None:
            raise refusal
        return self

    @model_validator(mode="after")
    def validate_multi_plog_total(self) -> Self:
        """The total of a ``multi_plog`` record is finite at every fitted pressure over the judged range.

        Each pressure group is positive and finite, so the total is positive; it can still overflow. The total is
        read with :func:`evaluate_multi_plog`; a point where one term has no rate (a range-less sum below zero in the
        window) is left to that sum's own warning.
        """
        if not self.plog_terms:
            return self
        units = self.plog_terms[0][0].a_units or self.a_units
        factor = 1.0 if units is None else A_UNIT_FACTORS[units.value][1]
        tables = [
            [PlogEntry(e.pressure_bar, e.a * factor, e.n or 0.0, e.ea_kj_mol or 0.0) for e in table]
            for table in self.plog_terms
        ]
        tmin, tmax = self.tmin_k, self.tmax_k
        stated = tmin is not None and tmax is not None
        if tmin is not None and tmax is not None:
            low, high = min(tmin, tmax), max(tmin, tmax)
        else:
            low, high = UNSTATED_RANGE_WINDOW_K
        for pressure in sorted({e.pressure_bar for table in self.plog_terms for e in table}):
            for temperature in temperature_grid(low, high):
                try:
                    k = evaluate_multi_plog(temperature, pressure, terms=tables).k
                except KineticsEvaluationError:
                    continue
                if not math.isfinite(k):
                    raise CodedValidationError(
                        W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
                        f"The total of plog_terms at {pressure} bar is not finite at {temperature:.6g} K "
                        f"(k = {k!r}); a summed rate must be finite and above zero at every temperature of "
                        f"{'its stated range ' if stated else ''}{low:g} to {high:g} K.",
                        context={
                            "field": "plog_terms",
                            "pressure_bar": pressure,
                            "temperature_k": temperature,
                            "k": str(k),
                            "reason": "not_finite",
                            "range": "stated" if stated else "window",
                            "tmin_k": low,
                            "tmax_k": high,
                        },
                    )
        return self

    def arrhenius_sum_warnings(self) -> list[tuple[str, str, dict]]:
        """``(field, code, context)`` for each warning the rate's sums earn; empty when none."""
        return [
            (group.field, code, context)
            for group in self._arrhenius_sum_groups()
            for code, context in judge_arrhenius_sums([group], tmin_k=self.tmin_k, tmax_k=self.tmax_k).warnings
        ]

    @model_validator(mode="before")
    @classmethod
    def default_tunneling_model_from_application(cls, data):
        """Fill the label from the evidence block at parse time (shared body)."""
        return default_tunneling_model_from_application(data)

    @model_validator(mode="after")
    def validate_tunneling_declaration_agrees(self) -> Self:
        """Cross-check the tunneling label against its evidence block (shared)."""
        check_tunneling_declaration_agrees(
            self.tunneling_model, self.tunneling_application
        )
        return self

    @model_validator(mode="after")
    def validate_interpretation_content(self) -> Self:
        """An interpretation set, once offered, must be complete (shared)."""
        check_interpretation_set(
            self.interpretation_assignments,
            n_reactants=len(self.reaction.reactants),
            n_products=len(self.reaction.products),
            has_tunneling_application=self.tunneling_application is not None,
        )
        return self

    @model_validator(mode="after")
    def validate_declarations(self) -> Self:
        """The declarations are coherent (``kinetics_declaration_error``)."""
        error = kinetics_declaration_error(
            self,
            has_source=self.literature is not None or self.workflow_tool_release is not None,
        )
        if error is not None:
            code, message = error
            raise CodedValidationError(
                code, message, context=kinetics_declaration_context(code, message), message_prefix=False
            )
        return self

    @model_validator(mode="after")
    def validate_t0_applies_to_a_scalar_rate(self) -> Self:
        """``t0_k`` is only for a plain (modified-)Arrhenius record.

        PLOG entries, sum-of-Arrhenius terms, Chebyshev surfaces and the
        low-pressure limit of a falloff rate carry no T0 of their own (they are
        at 1 K). Arkane and RMG give each falloff limit an independent T0, so
        accepting one value for a lindemann/troe/sri record would silently
        mis-store k0; those forms must send ``t0_k = 1``.
        """
        if self.t0_k != 1.0 and self.model_kind in {
            KineticsModelKind.plog,
            KineticsModelKind.multi_plog,
            KineticsModelKind.chebyshev,
            KineticsModelKind.multi_arrhenius,
            KineticsModelKind.lindemann,
            KineticsModelKind.troe,
            KineticsModelKind.sri,
        }:
            raise ValueError(
                f"t0_k must be 1 for model_kind='{self.model_kind.value}': its "
                "child rows or low-pressure limit carry no T0 of their own, so "
                "another value would mis-state part of the rate."
            )
        return self
