"""A network's states lie on one surface: the same atoms and the same total charge."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_write_db
from app.api.error_contract import CodedValueError
from app.db.models.calculation import Calculation
from app.db.models.common import MoleculeKind
from app.db.models.network import Network
from app.db.models.species import Species, SpeciesEntry
from app.db.models.submission import Submission
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.workflows.network_pdep import persist_network_pdep_upload, refuse_inconsistent_state_surface
from tests.workflows.test_network_pdep_upload import _full_payload

MISMATCH = "network_state_surface_mismatch"
UNDETERMINED = "network_state_surface_undetermined"
WELL = "network_well_not_single_species"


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
        "reference_state_key": "entrance",
        "state_keys": ["entrance", "well_odd"],
        "surfaces": {"entrance": "C2H5O2.q0", "well_odd": "C2H6O2.q0"},
        "not_listed_count": 0,
    }
    assert "well_odd" in str(error) and "C2H6O2.q0" in str(error) and "id=" not in str(error)


def test_the_same_atoms_at_another_charge_are_refused_and_write_no_network(db_conn) -> None:
    error = _refused(db_conn, _with_well(ANION))
    assert error.code == MISMATCH
    assert error.context["surfaces"] == {"entrance": "C2H5O2.q0", "well_odd": "C2H5O2.q-1"}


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
    assert body["context"]["state_keys"] == ["entrance", "well_odd"]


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


DEUTERATED = {"smiles": "[2H]CCO[O]", "charge": 0, "multiplicity": 2}


def test_a_state_with_another_isotope_count_is_refused_with_the_isotopic_formulas(db_conn) -> None:
    error = _refused(db_conn, _with_well(DEUTERATED))
    assert error.code == MISMATCH
    assert error.context == {
        "reference_state_key": "entrance",
        "state_keys": ["entrance", "well_odd"],
        "surfaces": {"entrance": "C2H5O2.q0", "well_odd": "C2H5O2.q0"},
        "isotopic_surfaces": {"entrance": "C2H5O2.q0", "well_odd": "C2H4[2H]O2.q0"},
        "not_listed_count": 0,
    }
    assert "C2H4[2H]O2.q0" in str(error)


def _fake_states(formulas: list[str]):
    """States ``s0..`` of one species each, and the species-key namespace they resolve in."""
    entries = {
        f"sp{i}": SimpleNamespace(
            id=i, isotope_key=None, species=SimpleNamespace(kind=MoleculeKind.molecule, smiles=smiles, charge=0)
        )
        for i, smiles in enumerate(formulas)
    }
    states = [
        SimpleNamespace(key=f"s{i}", participants=[SimpleNamespace(species_key=f"sp{i}", stoichiometry=1)])
        for i in range(len(formulas))
    ]
    return states, entries


def test_the_mismatch_lists_the_reference_and_at_most_nine_states_that_differ() -> None:
    alkanes = ["C" * n for n in range(1, 16)]
    with pytest.raises(CodedValueError) as excinfo:
        refuse_inconsistent_state_surface(*_fake_states(["NN", "NN", *alkanes]))
    context = excinfo.value.context
    assert context["reference_state_key"] == "s0"
    assert context["state_keys"] == ["s0", *[f"s{i}" for i in range(2, 11)]]
    assert list(context["surfaces"]) == context["state_keys"]
    assert context["not_listed_count"] == 6
    assert "6 more" in str(excinfo.value) and "'s11'" not in str(excinfo.value)


def test_the_reference_is_the_surface_most_states_are_on() -> None:
    with pytest.raises(CodedValueError) as excinfo:
        refuse_inconsistent_state_surface(*_fake_states(["C", "NN", "NN"]))
    assert excinfo.value.context["reference_state_key"] == "s1"
    assert excinfo.value.context["state_keys"] == ["s1", "s0"]


def _two_species_well() -> dict:
    payload = _full_payload(include_solve=False)
    next(state for state in payload["states"] if state["key"] == "entrance")["kind"] = "well"
    for channel in payload["channels"]:
        channel.pop("kind", None)
    return payload


def _coefficient_two_well() -> dict:
    payload = _full_payload(include_solve=False)
    well = next(state for state in payload["states"] if state["key"] == "well_RO2")
    well["participants"][0]["stoichiometry"] = 2
    return payload


def test_a_well_of_two_species_is_refused_and_writes_no_network(db_conn) -> None:
    error = _refused(db_conn, _two_species_well())
    assert error.code == WELL
    assert error.context == {"state_key": "entrance", "participant_count": 2, "molecule_count": 2}
    assert "id=" not in str(error)


def test_a_well_with_coefficient_two_is_refused_and_writes_no_network(db_conn) -> None:
    error = _refused(db_conn, _coefficient_two_well())
    assert error.code == WELL
    assert error.context == {"state_key": "well_RO2", "participant_count": 1, "molecule_count": 2}


def test_over_http_a_well_of_two_species_is_a_422_with_the_code(client) -> None:
    response = client.post("/api/v1/uploads/networks/pdep", json=_two_species_well())
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == WELL
    assert body["context"]["state_key"] == "entrance"


def _counts(session) -> dict[str, int]:
    return {
        model.__name__: session.scalar(select(func.count()).select_from(model))
        for model in (Network, Species, SpeciesEntry, Calculation, Submission)
    }


@pytest.mark.parametrize("payload", [_with_well(EXTRA_H), _with_well(LUMP), _two_species_well()])
def test_a_refused_upload_over_http_leaves_no_row_of_the_request(client, db_session, payload) -> None:
    """The write dependency is a savepoint that rolls back on an error, as the real one rolls back its transaction."""

    def write_db():
        savepoint = db_session.begin_nested()
        try:
            yield db_session
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

    client.app.dependency_overrides[get_write_db] = write_db
    before = _counts(db_session)
    assert before["Network"] == 0

    accepted = client.post("/api/v1/uploads/networks/pdep", json=_full_payload(include_solve=False))
    assert accepted.status_code == 201, accepted.text
    after_accepted = _counts(db_session)
    assert all(after_accepted[name] > before[name] for name in before), after_accepted

    response = client.post("/api/v1/uploads/networks/pdep", json=payload)
    assert response.status_code == 422, response.text
    db_session.expire_all()
    assert _counts(db_session) == after_accepted
