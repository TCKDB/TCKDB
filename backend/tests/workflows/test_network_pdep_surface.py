"""A network's states lie on one surface: the same atoms and the same total charge."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.db.models.network import Network
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.workflows.network_pdep import persist_network_pdep_upload
from tests.workflows.test_network_pdep_upload import _full_payload

MISMATCH = "network_state_surface_mismatch"
UNDETERMINED = "network_state_surface_undetermined"


def _with_well(species_entry: dict, *, key: str = "odd") -> dict:
    """The C2H5 + O2 network plus one well on ``species_entry``, wired to ``exit``."""
    payload = _full_payload(include_solve=False)
    payload["species"].append({"key": key, "species_entry": species_entry})
    payload["states"].append({"key": f"well_{key}", "kind": "well", "participants": [{"species_key": key}]})
    payload["channels"].append(
        {
            "key": f"{key}_path",
            "source_state_key": f"well_{key}",
            "sink_state_key": "exit",
            "microreaction_paths": [{"micro_reaction_key": "rxn_ho2_elim", "transition_state_key": "ts_elim"}],
        }
    )
    return payload


EXTRA_H = {"smiles": "CCOO", "charge": 0, "multiplicity": 1}
ANION = {"smiles": "CCO[O-]", "charge": -1, "multiplicity": 1}
LUMP = {"molecule_kind": "pseudo", "smiles": "LUMP", "charge": 0, "multiplicity": 2}


def _refused(db_conn, payload: dict) -> CodedValueError:
    with Session(db_conn) as session, session.begin():
        before = session.scalar(select(func.count()).select_from(Network))
        with pytest.raises(CodedValueError) as excinfo:
            persist_network_pdep_upload(session, NetworkPDepUploadRequest(**payload))
        assert session.scalar(select(func.count()).select_from(Network)) == before
    return excinfo.value


def test_a_state_with_an_extra_hydrogen_is_refused_and_writes_no_network(db_conn) -> None:
    error = _refused(db_conn, _with_well(EXTRA_H))
    assert error.code == MISMATCH
    assert error.context == {
        "state_keys": ["entrance", "well_RO2", "exit", "well_odd"],
        "surfaces": {
            "entrance": "C2H5O2.q0",
            "well_RO2": "C2H5O2.q0",
            "exit": "C2H5O2.q0",
            "well_odd": "C2H6O2.q0",
        },
    }
    assert "well_odd" in str(error) and "C2H6O2.q0" in str(error) and "id=" not in str(error)


def test_the_same_atoms_at_another_charge_are_refused_and_write_no_network(db_conn) -> None:
    error = _refused(db_conn, _with_well(ANION))
    assert error.code == MISMATCH
    assert error.context["surfaces"]["well_odd"] == "C2H5O2.q-1"
    assert error.context["surfaces"]["well_RO2"] == "C2H5O2.q0"


def test_a_state_holding_a_pseudo_species_is_refused_and_writes_no_network(db_conn) -> None:
    error = _refused(db_conn, _with_well(LUMP))
    assert error.code == UNDETERMINED
    assert error.context == {"state_key": "well_odd", "species_keys": ["odd"]}
    assert "id=" not in str(error)


@pytest.mark.parametrize("species_entry", [EXTRA_H, ANION])
def test_over_http_a_state_off_the_surface_is_a_422_with_the_code(client, species_entry) -> None:
    response = client.post("/api/v1/uploads/networks/pdep", json=_with_well(species_entry))
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == MISMATCH
    assert body["context"]["state_keys"] == ["entrance", "well_RO2", "exit", "well_odd"]


def test_over_http_a_pseudo_species_in_a_state_is_a_422_with_the_code(client) -> None:
    response = client.post("/api/v1/uploads/networks/pdep", json=_with_well(LUMP))
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == UNDETERMINED
    assert body["context"] == {"state_key": "well_odd", "species_keys": ["odd"]}


def test_an_accepted_network_stores_its_surface_key(db_conn) -> None:
    with Session(db_conn) as session, session.begin():
        network = persist_network_pdep_upload(session, NetworkPDepUploadRequest(**_full_payload()))
        assert network.surface_key == "C2H5O2.q0"


def test_the_upload_schema_takes_no_surface_key() -> None:
    payload = _full_payload(include_solve=False)
    payload["surface_key"] = "C2H5O2.q0"
    with pytest.raises(ValueError, match="surface_key"):
        NetworkPDepUploadRequest(**payload)
