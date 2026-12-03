from typing import Self

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator
from tckdb_schemas.rights import DepositRights

from app.schemas.common import SchemaBase
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.reaction_family import check_reaction_family_statement
from app.schemas.utils import normalize_optional_text


class ReactionParticipantUpload(SchemaBase):
    """Workflow-facing ordered participant slot for a reaction entry.

    :param species_entry_id: Existing species-entry id to reuse directly.
    :param species_entry: Species-entry identity payload to resolve or create.
    :param note: Optional note stored on the structured participant row.
    """

    species_entry_id: int | None = None
    species_entry: SpeciesEntryIdentityPayload | None = None
    note: str | None = None

    @model_validator(mode="after")
    def validate_reference_choice(self) -> Self:
        self.note = normalize_optional_text(self.note)
        if (self.species_entry_id is None) == (self.species_entry is None):
            raise ValueError(
                "Provide exactly one of species_entry_id or species_entry."
            )
        return self


class ReactionUploadRequest(SchemaBase):
    """Workflow-facing reaction upload payload.

    The backend resolves the graph identity into ``ChemReaction`` and
    ``ReactionParticipant`` rows, then creates a new ``ReactionEntry`` with
    ordered structured participants for the resolved species-entry forms.

    :param reaction_family: Optional reaction-family label.
    :param reaction_family_source_note: Required when ``reaction_family`` is not a supported canonical family.
    :param reactants: Ordered structured participants on the reactant side.
    :param products: Ordered structured participants on the product side.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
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
                }
            ]
        },
    )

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
    reactants: list[ReactionParticipantUpload] = Field(min_length=1)
    products: list[ReactionParticipantUpload] = Field(min_length=1)

    # Deposit-time license agreement; see ``tckdb_schemas.rights``. Optional
    # so existing clients keep working -- absence bites at release time.
    rights: DepositRights | None = None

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
