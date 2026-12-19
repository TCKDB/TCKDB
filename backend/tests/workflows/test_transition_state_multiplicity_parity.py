"""Transition-state multiplicity parity on the network PDep route, and the shared parity helper."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.chemistry.species import multiplicity_parity_allowed
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.services.reaction_resolution import W_TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH
from app.workflows.network_pdep import persist_network_pdep_upload
from tests.workflows.test_network_pdep_upload import _full_payload


@pytest.mark.parametrize(
    ("electrons", "multiplicity", "allowed"),
    [(10, 1, True), (10, 3, True), (10, 2, False), (19, 2, True), (19, 1, False), (19, 3, False)],
)
def test_parity_helper(electrons: int, multiplicity: int, allowed: bool) -> None:
    assert multiplicity_parity_allowed(electrons, multiplicity) is allowed


def test_the_canonical_network_saddle_point_is_a_doublet() -> None:
    """The HO2-elimination saddle point of ethylperoxy (C2H5O2, 33 electrons) is a doublet.

    That the doublet is accepted is checked by
    ``test_network_pdep_upload.py::test_pdep_workflow_allows_balanced_micro_reaction``,
    which persists this same payload; the refusals below pin the parity
    rule from the other side.
    """
    assert _full_payload(include_solve=False)["transition_states"][0]["multiplicity"] == 2


@pytest.mark.parametrize("multiplicity", [1, 3])
def test_network_pdep_saddle_point_with_the_wrong_parity_is_refused(db_conn, multiplicity: int) -> None:
    payload = _full_payload(include_solve=False)
    payload["transition_states"][0]["multiplicity"] = multiplicity
    with Session(db_conn) as session, session.begin():
        with pytest.raises(CodedValueError) as excinfo:
            persist_network_pdep_upload(session, NetworkPDepUploadRequest(**payload))
    assert excinfo.value.code == W_TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH
    assert excinfo.value.context == {"electron_count": 33, "multiplicity": multiplicity}
