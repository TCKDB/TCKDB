"""What the shared readers do for the calculations of a computed-species deposit and of a network deposit.

Each test here fails if one step of ``read_uploaded_calculation_artifacts`` (or the call to it) is dropped or
reordered, on the route that uses it: the input geometry read from a deck, a log read against the deck stored with
it, the user the Hessian reader is told about, and the charge and multiplicity check. The Hessian refusal of the
network route says why it cannot be fixed there.
"""

from __future__ import annotations

import base64

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

import app.services.calculation_artifact_reading as reading
from app.db.models.calculation import CalculationArtifact, CalculationInputGeometry, CalculationParameter
from app.db.models.common import (
    ArtifactKind,
    CalculationInputGeometrySource,
    ParameterSource,
    SubmissionRecordType,
)
from app.db.models.deposit_warning import DepositWarning
from tests.api.test_api_artifact_charge_multiplicity_hook import GAUSSIAN_TRIPLET_LOG
from tests.api.test_api_artifact_hessian_hook import GAUSSIAN_LOG as GAUSSIAN_FREQ_LOG
from tests.api.test_api_network_pdep_output_logs import _deposit, _payload
from tests.api.test_api_output_log_per_calculation import G16, LEVEL, LINK1, WATER, stub_store_artifact  # noqa: F401

_COMPUTED_SPECIES = "/api/v1/uploads/computed-species"
_WATER_DECK = "%mem=2GB\n# opt wb97xd/def2svp\n\nwater opt\n\n0 1\nO 0.0 0.0 0.2\nH 0.0 0.8 -0.4\nH 0.0 -0.8 -0.4\n\n"
_HYDRAZINE_DECK = (
    "%mem=2GB\n# opt wb97xd/def2tzvp\n\nhydrazine opt\n\n0 1\n"
    "N 0.0 0.0 0.72\nN 0.0 0.0 -0.72\nH 0.9 0.3 1.1\nH -0.5 0.8 1.1\nH 0.9 -0.3 -1.1\nH -0.5 -0.8 -1.1\n\n"
)
# Job 2 of the multi-job log: a deck for it is what tells it apart from job 3 at the same level.
_JOB2_DECK = "%mem=2GB\n# sp wb97xd/def2svp geom=allcheck guess=read int=finegrid scf=verytight\n\nwater\n\n0 1\n"

pytestmark = pytest.mark.usefixtures("stub_store_artifact")


def _file(kind: str, filename: str, content: bytes | str) -> dict:
    raw = content.encode() if isinstance(content, str) else content
    return {"kind": kind, "filename": filename, "content_base64": base64.b64encode(raw).decode("ascii")}


def _species_bundle(*, primary_artifacts: list[dict] | None = None, additional: list[dict] | None = None) -> dict:
    primary = {
        "key": "opt0",
        "type": "opt",
        "software_release": G16,
        "level_of_theory": LEVEL,
        "opt_result": {"converged": True},
    }
    if primary_artifacts:
        primary["artifacts"] = primary_artifacts
    return {
        "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": WATER},
                "primary_calculation": primary,
                "additional_calculations": additional or [],
            }
        ],
    }


def _calculation(payload: dict, key: str) -> dict:
    """The payload's calculation with this local key, whether or not it carries artifacts yet."""
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("key") == key and "type" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    (calculation,) = found
    return calculation


def _calculation_of(session, filename: str) -> int:
    (calculation_id,) = session.scalars(
        select(CalculationArtifact.calculation_id).where(CalculationArtifact.filename == filename)
    ).all()
    return calculation_id


def _extracted_input_geometries(session, calculation_id: int) -> list[CalculationInputGeometry]:
    return list(
        session.scalars(
            select(CalculationInputGeometry).where(
                CalculationInputGeometry.calculation_id == calculation_id,
                CalculationInputGeometry.source == CalculationInputGeometrySource.extracted_from_artifact,
            )
        ).all()
    )


def _log_settings(session, calculation_id: int) -> set[tuple[str | None, str | None]]:
    return {
        (row.canonical_key, row.canonical_value)
        for row in session.scalars(
            select(CalculationParameter).where(
                CalculationParameter.calculation_id == calculation_id,
                CalculationParameter.source == ParameterSource.parser,
                CalculationParameter.artifact_kind == ArtifactKind.output_log,
            )
        ).all()
    }


def _codes(body: dict, code: str) -> list[dict]:
    return [w for w in body["warnings"] if w["code"] == code]


# ---------------------------------------------------------------------------
# the starting geometry of an opt calculation is read from its own deck
# ---------------------------------------------------------------------------


def test_computed_species_reads_the_starting_geometry_from_the_opt_deck(client) -> None:
    body = client.post(
        _COMPUTED_SPECIES, json=_species_bundle(primary_artifacts=[_file("input", "water_opt.gjf", _WATER_DECK)])
    )
    assert body.status_code == 201, body.text
    session = client._db_session
    assert len(_extracted_input_geometries(session, _calculation_of(session, "water_opt.gjf"))) == 1


def test_network_deposit_reads_the_starting_geometry_from_the_opt_deck(client) -> None:
    payload = _payload()
    _calculation(payload, "N2H4_opt")["artifacts"] = [_file("input", "n2h4_opt.gjf", _HYDRAZINE_DECK)]
    _deposit(client, payload)
    session = client._db_session
    assert len(_extracted_input_geometries(session, _calculation_of(session, "n2h4_opt.gjf"))) == 1


# ---------------------------------------------------------------------------
# a log is read against the deck stored with it, so the artifacts are stored before any reader runs
# ---------------------------------------------------------------------------


def _bound_sp(session, filename: str, body: dict) -> None:
    assert _codes(body, "output_log_job_not_bound") == []
    assert ("scf.convergence", "very_tight") in _log_settings(session, _calculation_of(session, filename))


def test_computed_species_reads_a_multi_job_log_against_the_deck_uploaded_with_it(client) -> None:
    sp = {
        "key": "sp-a",
        "type": "sp",
        "software_release": G16,
        "level_of_theory": LEVEL,
        "sp_result": {"electronic_energy_hartree": -76.0},
        "artifacts": [_file("input", "job2.gjf", _JOB2_DECK), _file("output_log", "link1.log", LINK1)],
    }
    resp = client.post(_COMPUTED_SPECIES, json=_species_bundle(additional=[sp]))
    assert resp.status_code == 201, resp.text
    _bound_sp(client._db_session, "link1.log", resp.json())


def test_network_deposit_reads_a_multi_job_log_against_the_deck_uploaded_with_it(client) -> None:
    payload = _payload()
    sp = _calculation(payload, "N2H4_sp")
    sp["software_release"] = G16
    sp["level_of_theory"] = LEVEL
    sp["artifacts"] = [_file("input", "job2.gjf", _JOB2_DECK), _file("output_log", "link1.log", LINK1)]
    body = _deposit(client, payload)
    _bound_sp(client._db_session, "link1.log", body)


# ---------------------------------------------------------------------------
# the Hessian reader is told who is depositing
# ---------------------------------------------------------------------------


@pytest.fixture
def hessian_calls(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    real = reading.try_extract_hessian_from_artifact_upload

    def spy(session, calculation, artifact_in, **kwargs):
        calls.append(kwargs)
        return real(session, calculation, artifact_in, **kwargs)

    monkeypatch.setattr(reading, "try_extract_hessian_from_artifact_upload", spy)
    return calls


def test_computed_species_tells_the_hessian_reader_who_is_depositing(client, hessian_calls, _api_test_user) -> None:
    freq = {
        "key": "freq-a",
        "type": "freq",
        "software_release": G16,
        "level_of_theory": LEVEL,
        "freq_result": {"n_imag": 0},
        "artifacts": [_file("output_log", "freq.log", LINK1)],
    }
    resp = client.post(_COMPUTED_SPECIES, json=_species_bundle(additional=[freq]))
    assert resp.status_code == 201, resp.text
    assert hessian_calls and {call["written_by"] for call in hessian_calls} == {_api_test_user}


def test_network_deposit_tells_the_hessian_reader_who_is_depositing(client, hessian_calls, _api_test_user) -> None:
    _deposit(client, _payload())
    assert hessian_calls and {call["written_by"] for call in hessian_calls} == {_api_test_user}


def test_computed_reaction_tells_the_hessian_reader_who_is_depositing(client, monkeypatch, _api_test_user) -> None:
    import app.workflows.computed_reaction as workflow
    from tests.workflows.test_computed_reaction_upload import _payload_with_aec_carriers

    calls: list[dict] = []
    real = workflow.try_extract_hessian_from_artifact_upload

    def spy(session, calculation, artifact_in, **kwargs):
        calls.append(kwargs)
        return real(session, calculation, artifact_in, **kwargs)

    monkeypatch.setattr(workflow, "try_extract_hessian_from_artifact_upload", spy)
    payload = _payload_with_aec_carriers()
    payload["species"][2]["calculations"] = [
        {
            "key": "freq-a",
            "type": "freq",
            "geometry_key": "ch4-geom",
            "software_release": G16,
            "level_of_theory": LEVEL,
            "artifacts": [_file("output_log", "freq.log", LINK1)],
        }
    ]
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    assert calls and {call.get("written_by") for call in calls} == {_api_test_user}


# ---------------------------------------------------------------------------
# a Hessian the network route cannot bind says so, in words the depositor can act on
# ---------------------------------------------------------------------------


def test_a_network_hessian_is_refused_because_the_route_takes_no_input_geometry(client) -> None:
    payload = _payload()
    _calculation(payload, "N2H4_freq")["artifacts"] = [_file("output_log", "hessian_freq.log", GAUSSIAN_FREQ_LOG)]

    body = _deposit(client, payload)

    refusals = _codes(body, "hessian_not_stored_no_unique_input_geometry")
    assert refusals
    for warning in refusals:
        assert warning["field"] == "calculations['N2H4_freq'].artifacts"
        assert warning["context"]["reason"] == "route_takes_no_input_geometry"
        assert warning["message"] == render_message(warning["code"], warning["context"])
        assert "does not take an input geometry" in warning["message"]
        assert "exactly one is needed" not in warning["message"] and "0 input geometries" not in warning["message"]


def test_the_standalone_artifact_route_still_says_how_many_input_geometries_it_found() -> None:
    message = render_message(
        "hessian_not_stored_no_unique_input_geometry", {"reason": "input_geometry_count", "input_geometries": 0}
    )
    assert "0 input geometries" in message and "exactly one is needed" in message


# ---------------------------------------------------------------------------
# the charge and multiplicity a log states are checked on the network route too
# ---------------------------------------------------------------------------


def test_network_deposit_flags_a_log_that_states_another_multiplicity(client) -> None:
    payload = _payload()
    _calculation(payload, "N2H4_freq")["artifacts"] = [_file("output_log", "triplet.out", GAUSSIAN_TRIPLET_LOG)]

    body = _deposit(client, payload)

    (warning,) = _codes(body, "multiplicity_mismatch")
    assert warning["field"] == "species_entry.multiplicity"
    session = client._db_session
    (row,) = session.scalars(select(DepositWarning).where(DepositWarning.code == "multiplicity_mismatch")).all()
    assert row.record_type is SubmissionRecordType.calculation
    assert row.record_id == _calculation_of(session, "triplet.out")


# ---------------------------------------------------------------------------
# a warning of the parameter reader says which calculation it is about, on the routes that carry many
# ---------------------------------------------------------------------------

_OTHER_LEVEL_DECK = "%mem=2GB\n# opt b3lyp/6-31g\n\nwater opt\n\n0 1\nO 0.0 0.0 0.2\nH 0.0 0.8 -0.4\nH 0.0 -0.8 -0.4\n\n"
_LEVEL_CODE = "level_of_theory_disagrees_with_artifact"


def test_computed_species_places_a_level_disagreement_under_its_calculation(client) -> None:
    body = client.post(
        _COMPUTED_SPECIES, json=_species_bundle(primary_artifacts=[_file("input", "other.gjf", _OTHER_LEVEL_DECK)])
    )
    assert body.status_code == 201, body.text
    fields = {w["field"] for w in _codes(body.json(), _LEVEL_CODE)}
    assert fields == {"calculations['opt0'].level_of_theory"}


def test_computed_reaction_places_a_level_disagreement_under_its_calculation(client) -> None:
    from tests.workflows.test_computed_reaction_upload import _payload_with_aec_carriers

    payload = _payload_with_aec_carriers()
    payload["species"][2]["calculations"] = [
        {
            "key": "opt-a",
            "type": "opt",
            "geometry_key": "ch4-geom",
            "software_release": G16,
            "level_of_theory": LEVEL,
            "artifacts": [_file("input", "other.gjf", _OTHER_LEVEL_DECK)],
        }
    ]
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    fields = {w["field"] for w in _codes(resp.json(), _LEVEL_CODE)}
    assert fields == {"calculations['opt-a'].level_of_theory"}


def test_network_places_a_level_disagreement_under_its_calculation(client) -> None:
    payload = _payload()
    _calculation(payload, "N2H4_opt")["artifacts"] = [_file("input", "other.gjf", _OTHER_LEVEL_DECK)]
    fields = {w["field"] for w in _codes(_deposit(client, payload), _LEVEL_CODE)}
    assert fields == {"calculations['N2H4_opt'].level_of_theory"}
