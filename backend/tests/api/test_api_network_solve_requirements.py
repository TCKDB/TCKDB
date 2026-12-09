"""What a computed network solve must state: the software and its version, the master-equation method and the bath gas.

Every refusal is read from ``response.json()["code"]``, and a refused request writes no solve.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import func, select

from app.api.deps import get_write_db
from app.db.models.common import NetworkSolveKind, NetworkSolveMethod
from app.db.models.network_pdep import NetworkSolve
from app.db.models.software import SoftwareRelease
from tests.workflows.test_network_pdep_upload import _full_payload, _reported_payload

pytestmark = pytest.mark.usefixtures("backed_deposits")

URL = "/api/v1/uploads/networks/pdep"

SOFTWARE = "network_solve_software_missing"
METHOD = "network_solve_method_missing"
BATH_GAS = "network_solve_bath_gas_missing"
METHOD_NOTE = "network_solve_method_note_missing"

TOKENS = [
    "modified_strong_collision",
    "reservoir_state",
    "chemically_significant_eigenvalues",
    "simulation_least_squares",
    "other",
]


@pytest.fixture(autouse=True)
def _write_dependency_rolls_back_a_refused_request(client, db_session):
    """A savepoint that rolls back on an error, as the real write dependency rolls back its transaction."""

    def write_db():
        savepoint = db_session.begin_nested()
        try:
            yield db_session
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

    client.app.dependency_overrides[get_write_db] = write_db
    yield
    client.app.dependency_overrides.pop(get_write_db, None)


def _post(client, payload: dict) -> dict:
    response = client.post(URL, json=payload)
    assert response.status_code == 201, response.text[:1500]
    return response.json()


def _refused(client, payload: dict) -> dict:
    before = client._db_session.scalar(select(func.count()).select_from(NetworkSolve))
    response = client.post(URL, json=payload)
    assert response.status_code == 422, response.text[:1500]
    assert client._db_session.scalar(select(func.count()).select_from(NetworkSolve)) == before
    return response.json()


def _solve(session) -> NetworkSolve:
    return session.scalars(select(NetworkSolve).order_by(NetworkSolve.id.desc())).first()


def _without(*fields: str) -> dict:
    payload = _full_payload()
    for field in fields:
        del payload["solve"][field]
    return payload


# ---------------------------------------------------------------------------
# The base payload states all three
# ---------------------------------------------------------------------------


def test_the_complete_computed_solve_is_accepted_and_stores_what_it_stated(client, db_session) -> None:
    payload = _full_payload()
    assert payload["solve"]["software_release"] == {"name": "Arkane", "version": "3.2.0"}
    _post(client, payload)

    solve = _solve(db_session)
    assert solve.kind is NetworkSolveKind.computed
    assert solve.me_method is NetworkSolveMethod.reservoir_state
    release = db_session.get(SoftwareRelease, solve.software_release_id)
    assert (release.software.name, release.version) == ("Arkane", "3.2.0")
    assert len(solve.bath_gases) == 1


# ---------------------------------------------------------------------------
# Software and version
# ---------------------------------------------------------------------------


def test_a_computed_solve_with_no_software_release_is_refused(client) -> None:
    body = _refused(client, _without("software_release"))
    assert body["code"] == SOFTWARE
    assert body["context"] == {"field": "solve.software_release"}


def test_a_computed_solve_whose_software_release_has_no_version_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["software_release"] = {"name": "Arkane"}
    body = _refused(client, payload)
    assert body["code"] == SOFTWARE
    assert body["context"] == {"field": "solve.software_release.version"}


def test_a_workflow_tool_release_does_not_stand_in_for_the_software_release(client) -> None:
    payload = _without("software_release")
    payload["solve"]["workflow_tool_release"] = {"name": "Arkane", "version": "3.2.0"}
    assert _refused(client, payload)["code"] == SOFTWARE


# ---------------------------------------------------------------------------
# Method
# ---------------------------------------------------------------------------


def test_a_computed_solve_with_no_method_is_refused(client) -> None:
    body = _refused(client, _without("me_method"))
    assert body["code"] == METHOD
    assert body["context"] == {"field": "solve.me_method"}


@pytest.mark.parametrize("token", TOKENS)
def test_each_method_token_is_stored_and_read_back(client, db_session, token) -> None:
    payload = _full_payload()
    payload["solve"]["me_method"] = token
    if token == "other":
        payload["solve"]["note"] = "Stochastic simulation of the master equation."
    _post(client, payload)

    solve = _solve(db_session)
    assert solve.me_method is NetworkSolveMethod(token)
    stored = db_session.scalar(
        select(func.count()).select_from(NetworkSolve).where(NetworkSolve.me_method == NetworkSolveMethod(token))
    )
    assert stored == 1
    core = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}").json()["record"]["network_solve"]
    assert core["me_method"] == token


def test_the_method_list_is_the_five_tokens() -> None:
    assert [member.value for member in NetworkSolveMethod] == TOKENS


@pytest.mark.parametrize(
    "free_text", ["modified strong collision", "Reservoir State", "RRKM/ME", "CSE", "chemrate", ""]
)
def test_free_text_in_the_method_field_is_refused_and_the_refusal_lists_the_tokens(client, free_text) -> None:
    payload = _full_payload()
    payload["solve"]["me_method"] = free_text
    body = _refused(client, payload)
    assert body["code"] == "request_validation_error"
    (error,) = body["detail"]
    assert error["loc"] == ["body", "solve", "me_method"]
    assert error["type"] == "enum"
    for token in TOKENS:
        assert f"'{token}'" in error["msg"]


def test_the_method_other_needs_a_note(client, db_session) -> None:
    payload = _full_payload()
    payload["solve"]["me_method"] = "other"
    body = _refused(client, payload)
    assert body["code"] == METHOD_NOTE
    assert body["context"] == {"field": "solve.note"}

    payload["solve"]["note"] = "   "
    assert _refused(client, payload)["code"] == METHOD_NOTE


def test_a_reported_solve_that_states_other_also_needs_the_note(client) -> None:
    payload = _reported_payload()
    payload["solve"]["me_method"] = "other"
    assert _refused(client, payload)["code"] == METHOD_NOTE
    payload["solve"]["note"] = "The paper names its own stochastic solver."
    _post(client, payload)


# ---------------------------------------------------------------------------
# Method against protocol.reduction_method
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "reduction"),
    [
        ("reservoir_state", "reservoir_state"),
        ("modified_strong_collision", "modified_strong_collision"),
        ("chemically_significant_eigenvalues", "chemically_significant_eigenvalues"),
        ("simulation_least_squares", "other"),
        ("other", "other"),
        # An inverse Laplace transform is a channel's rate treatment, so it names no competing method.
        ("reservoir_state", "inverse_laplace"),
    ],
)
def test_a_reduction_method_that_agrees_with_the_method_is_accepted(client, method, reduction) -> None:
    payload = _full_payload()
    payload["solve"].update(me_method=method, note="Stated.", protocol={"version": 1, "reduction_method": reduction})
    _post(client, payload)


@pytest.mark.parametrize(
    ("method", "reduction"),
    [
        ("reservoir_state", "modified_strong_collision"),
        ("modified_strong_collision", "chemically_significant_eigenvalues"),
        ("simulation_least_squares", "reservoir_state"),
        ("other", "reservoir_state"),
        ("reservoir_state", "other"),
    ],
)
def test_a_reduction_method_that_names_a_different_method_is_refused(client, method, reduction) -> None:
    payload = _full_payload()
    payload["solve"].update(me_method=method, note="Stated.", protocol={"version": 1, "reduction_method": reduction})
    body = _refused(client, payload)
    assert body["code"] == "network_declaration_invalid"
    assert body["context"] == {"field": "solve.protocol.reduction_method"}


# ---------------------------------------------------------------------------
# Bath gas
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("shape", ["absent", "empty"])
def test_a_computed_solve_with_no_bath_gas_is_refused_under_its_own_code(client, shape) -> None:
    payload = _full_payload()
    if shape == "absent":
        del payload["solve"]["bath_gas"]
    else:
        payload["solve"]["bath_gas"] = []
    body = _refused(client, payload)
    assert body["code"] == BATH_GAS
    assert body["context"] == {"field": "solve.bath_gas"}


def test_a_bath_gas_that_does_not_sum_to_one_keeps_the_sum_code(client) -> None:
    payload = _full_payload()
    payload["solve"]["bath_gas"][0]["mole_fraction"] = 0.6
    assert _refused(client, payload)["code"] == "kinetics_bath_gas_mole_fraction_sum"


# ---------------------------------------------------------------------------
# What was already required stays required
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["tmin_k", "tmax_k", "pmin_bar", "pmax_bar"])
def test_the_temperature_and_pressure_range_is_required_of_every_solve(client, field) -> None:
    for payload in (_full_payload(), _reported_payload()):
        del payload["solve"][field]
        body = _refused(client, payload)
        (error,) = body["detail"]
        assert (error["loc"], error["type"]) == (["body", "solve", field], "missing")


def test_a_computed_solve_with_no_energy_transfer_for_its_well_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["energy_transfer"] = []
    body = _refused(client, payload)
    (error,) = body["detail"]
    assert error["msg"].startswith("Value error, energy_transfer must cover exactly one entry per (well")
    assert "Missing: [('well_RO2', 'Ar')]" in error["msg"]


# ---------------------------------------------------------------------------
# A reported solve is asked for none of them
# ---------------------------------------------------------------------------


def test_a_reported_solve_states_none_of_them_and_is_accepted(client, db_session) -> None:
    payload = _reported_payload()
    for field in ("software_release", "me_method", "bath_gas"):
        assert field not in payload["solve"]
    _post(client, payload)

    solve = _solve(db_session)
    assert solve.kind is NetworkSolveKind.reported
    assert (solve.software_release_id, solve.me_method, solve.bath_gases) == (None, None, [])


@pytest.mark.parametrize(("field", "code"), [("software_release", SOFTWARE), ("me_method", METHOD), ("bath_gas", BATH_GAS)])
def test_each_rule_is_a_rule_of_the_computed_kind_only(client, field, code) -> None:
    computed = _without(field)
    assert _refused(client, computed)["code"] == code

    reported = _reported_payload()
    assert reported["solve"]["kind"] == "reported"
    assert field not in reported["solve"]
    _post(client, copy.deepcopy(reported))


def test_the_refusals_are_checked_in_a_fixed_order(client) -> None:
    assert _refused(client, _without("software_release", "me_method", "bath_gas"))["code"] == SOFTWARE
    assert _refused(client, _without("me_method", "bath_gas"))["code"] == METHOD
    assert _refused(client, _without("bath_gas"))["code"] == BATH_GAS


# ---------------------------------------------------------------------------
# The search filter takes the enum
# ---------------------------------------------------------------------------


def test_the_solve_method_filter_takes_a_token_and_refuses_free_text(client, db_session) -> None:
    _post(client, _full_payload())
    solve = _solve(db_session)

    found = client.get("/api/v1/scientific/network-solves/search?solve_method=reservoir_state")
    assert found.status_code == 200, found.text
    assert [row["network_solve"]["network_solve_ref"] for row in found.json()["records"]] == [solve.public_ref]

    other = client.get("/api/v1/scientific/network-solves/search?solve_method=modified_strong_collision")
    assert other.status_code == 200, other.text
    assert other.json()["records"] == []

    refused = client.get("/api/v1/scientific/network-solves/search?solve_method=reservoir%20state")
    assert refused.status_code == 422, refused.text
