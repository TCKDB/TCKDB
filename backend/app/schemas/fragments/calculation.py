"""Backend hybrid module — upload-facing calculation fragments live in
``tckdb_schemas.fragments.calculation``; the FK-owner mixin and the
internal-resolved request shape stay backend-side because they carry
backend FK ids.
"""

from typing import TYPE_CHECKING, Self

from pydantic import model_validator
from tckdb_schemas.fragments.calculation import (
    CalculationConstraintCreate,
    CalculationConstraintPayload,
    CalculationParameterObservation,
    CalculationPayload,
    CalculationWithResultsPayload,
    FreqResultPayload,
    FrequencyModePayload,
    IRCPointPayload,
    IRCResultPayload,
    OptResultPayload,
    OutputGeometryEntry,
    PathSearchPointPayload,
    PathSearchResultPayload,
    SCFStabilityContent,
    SCFStabilityPayload,
    SpinDiagnosticPayload,
    SPResultPayload,
    WavefunctionDiagnosticPayload,
)
from tckdb_schemas.structure_declarations import ActualProtocolDeclaration

from app.db.models.common import (
    CalculationType,
    OutputLogAbsence,
)
from app.schemas.common import SchemaBase
from app.schemas.fragments.execution_environment import ExecutionEnvironmentManifestPayload
from app.schemas.fragments.refs import (
    LevelOfTheoryRef,
    SoftwareReleaseRef,
    WorkflowToolReleaseRef,
)


class CalculationOwnerRequiredMixin:
    """Shared validator for calculation schemas that require exactly one owner."""

    if TYPE_CHECKING:
        # Provided by the concrete Pydantic models that mix this in. Declared
        # here for the type checker only — real annotations would make Pydantic
        # collect them as fields on the mixin itself.
        species_entry_id: int | None
        transition_state_entry_id: int | None

    @model_validator(mode="after")
    def validate_exactly_one_owner(self) -> Self:
        owner_count = sum(
            value is not None
            for value in (self.species_entry_id, self.transition_state_entry_id)
        )
        if owner_count != 1:
            raise ValueError(
                "Exactly one of species_entry_id or transition_state_entry_id must be set"
            )
        return self


class CalculationCreateRequest(CalculationOwnerRequiredMixin, SchemaBase):
    """Reusable upload-oriented request for calculation creation.

    :param type: Calculation type.
    :param species_entry_id: Species-entry owner id when the calculation belongs to a species entry.
    :param transition_state_entry_id: Transition-state-entry owner id when applicable.
    :param software_release: Required software release reference.
    :param workflow_tool_release: Optional workflow tool provenance reference.
    :param level_of_theory: Required level-of-theory reference.
    :param literature_id: Optional literature provenance id.
    """

    type: CalculationType

    species_entry_id: int | None = None
    transition_state_entry_id: int | None = None

    software_release: SoftwareReleaseRef | None = None
    #: ``True`` only for an assembled composite: arithmetic over
    #: other deposited calculations, which no program ran. Every other request
    #: must name its software.
    software_optional: bool = False
    workflow_tool_release: WorkflowToolReleaseRef | None = None
    level_of_theory: LevelOfTheoryRef

    literature_id: int | None = None
    execution_environment: ExecutionEnvironmentManifestPayload | None = None
    #: The recipe the calculation actually ran, as the depositor declared it; stored as made.
    actual_protocol_declaration: ActualProtocolDeclaration | None = None
    #: The depositor's statement that the program wrote no native output log; stored as made.
    output_log_absence: OutputLogAbsence | None = None

    @model_validator(mode="after")
    def validate_software_present_unless_optional(self) -> Self:
        if self.software_release is None and not self.software_optional:
            raise ValueError("software_release is required")
        return self
