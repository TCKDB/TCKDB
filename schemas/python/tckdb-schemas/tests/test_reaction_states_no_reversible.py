"""A reaction block states no reversibility; a kinetics fit may."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tckdb_schemas.enums import KineticsDirection
from tckdb_schemas.workflows.computed_reaction_upload import BundleKineticsIn, ComputedReactionUploadRequest
from tckdb_schemas.workflows.transition_state_upload import TSReactionUpload

_SIDES = {
    "reactants": [{"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}}],
    "products": [{"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}}],
}


def test_neither_reaction_carrying_model_has_the_field() -> None:
    assert "reversible" not in TSReactionUpload.model_fields
    assert "reversible" not in ComputedReactionUploadRequest.model_fields


@pytest.mark.parametrize("value", [True, False])
def test_a_transition_state_reaction_that_sends_it_is_refused(value: bool) -> None:
    with pytest.raises(ValidationError) as caught:
        TSReactionUpload(reversible=value, **_SIDES)
    assert [(e["type"], e["loc"]) for e in caught.value.errors()] == [("extra_forbidden", ("reversible",))]


def test_a_bundle_fit_states_it_optionally_with_no_default() -> None:
    field = BundleKineticsIn.model_fields["reversible"]
    assert not field.is_required() and field.default is None


def test_a_direction_is_forward_or_reverse() -> None:
    assert [d.value for d in KineticsDirection] == ["forward", "reverse"]
