"""``output_log_cut_off`` and ``output_log_ends_in_failure``: a stored log that does not end the way its program ends
a finished run is named to the depositor, on every route that takes an ``output_log``. The upload stays 201."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import context_problems, render_message

from app.db.models.calculation import Calculation, CalculationSPResult
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning, DepositWarningRetirement
from app.schemas.workflows.contribution_bundle import ContributionBundle
from app.services.deposit_warnings import current_warnings
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (fixture)
from tests.api.test_api_artifact_zstd_uploads import _pdep_payload, zstd_artifact
from tests.api.test_api_output_log_not_fully_read_warning import _bundle, _create, _log
from tests.workflows.test_computed_reaction_upload import _payload_with_aec_carriers

CUT = "output_log_cut_off"
FAILED = "output_log_ends_in_failure"
ENDING_CODES = (CUT, FAILED)
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GAUSSIAN = (FIXTURES / "gaussian" / "water_default_g16.log").read_bytes()
GAUSSIAN_CUT = GAUSSIAN[: len(GAUSSIAN) * 6 // 10]
GAUSSIAN_FAILED = GAUSSIAN_CUT + b"\n Error termination via Lnk1e in /g16/l502.exe at Mon Jan  1 00:00:00 2024.\n"
ORCA = (FIXTURES / "orca" / "sp_hf_default_grid_orca.out").read_bytes()
ORCA_CUT = ORCA[: len(ORCA) // 2]
TERACHEM_FAILED = (FIXTURES / "terachem" / "failed_freq_job.out").read_bytes()
MOLPRO_FAILED = (FIXTURES / "molpro" / "c4h6o" / "input.out").read_bytes()

pytestmark = pytest.mark.usefixtures("stub_store_artifact")


def _ending(body: dict) -> list[dict]:
    return [w for w in body["warnings"] if w["code"] in ENDING_CODES]


def _attach(client, calc_id: int, *artifacts: bytes | dict) -> list[dict]:
    items = [a if isinstance(a, dict) else _log(a, f"job{i}.out") for i, a in enumerate(artifacts)]
    response = client.post(artifacts_url(client, calc_id), json={"artifacts": items})
    assert response.status_code == 201, response.text[:600]
    return _ending(response.json())


def _rows(client, calc_id: int | None = None, *, current: bool = True) -> list[DepositWarning]:
    statement = select(DepositWarning).where(DepositWarning.code.in_(ENDING_CODES)).order_by(DepositWarning.id)
    if calc_id is not None:
        statement = statement.where(
            DepositWarning.record_type == SubmissionRecordType.calculation, DepositWarning.record_id == calc_id
        )
    if current:
        statement = current_warnings(statement)
    return list(client._db_session.scalars(statement))


def test_a_cut_log_attached_to_a_conformer_calculation_is_warned(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    (warning,) = _attach(client, calc_id, _log(GAUSSIAN_CUT, "secret-name.log"))

    assert warning["code"] == CUT
    assert warning["field"] == "artifacts[0]"
    assert warning["context"]["program"] == "gaussian"
    assert warning["context"]["artifact_ref"]
    assert warning["context"]["depositor_supplied"] == {"filename": "secret-name.log"}
    assert warning["message"] == render_message(CUT, warning["context"])
    assert "Gaussian" in warning["message"] and "Upload the complete file" in warning["message"]
    assert "secret-name" not in warning["message"]
    assert context_problems(CUT, warning["context"]) == []

    (row,) = _rows(client, calc_id)
    assert (row.message, row.context) == (warning["message"], warning["context"])


def test_a_complete_log_earns_neither_warning(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    assert _attach(client, calc_id, GAUSSIAN) == []
    assert _rows(client, calc_id, current=False) == []


def test_an_input_deck_is_not_judged(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    deck = {**_log(b"# hf/3-21g\n\ntitle\n\n0 1\nH 0 0 0\n\n", "job.gjf"), "kind": "input"}
    assert _attach(client, calc_id, deck) == []


@pytest.mark.parametrize(
    ("software", "log"), [("TeraChem", TERACHEM_FAILED), ("Molpro", MOLPRO_FAILED), ("Gaussian", GAUSSIAN_FAILED)],
    ids=["terachem", "molpro", "gaussian"],
)
def test_a_failed_log_is_stored_and_named_and_no_value_changes(client, software, log) -> None:
    calc_id = _create(client, "sp", software, sp_energy=-40.5)
    (warning,) = _attach(client, calc_id, log)
    assert warning["code"] == FAILED
    assert warning["message"] == render_message(FAILED, warning["context"])
    assert software in warning["message"]
    assert client._db_session.get(CalculationSPResult, calc_id).electronic_energy_hartree == -40.5


def test_a_zstd_upload_of_a_cut_log_gets_the_same_warning(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    (warning,) = _attach(client, calc_id, zstd_artifact(GAUSSIAN_CUT, filename="run.log"))
    assert warning["code"] == CUT


def test_two_cut_logs_in_one_request_give_two_stored_warnings(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    found = _attach(client, calc_id, _log(GAUSSIAN_CUT, "a.log"), _log(GAUSSIAN_CUT, "a.log"))
    assert [w["field"] for w in found] == ["artifacts[0]", "artifacts[1]"]
    assert len(_rows(client, calc_id)) == 2


@pytest.mark.parametrize("first", [GAUSSIAN_CUT, GAUSSIAN_FAILED], ids=["cut", "failed"])
def test_a_later_complete_log_of_the_same_program_retires_the_warning(client, first) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    assert len(_attach(client, calc_id, first)) == 1
    (row,) = _rows(client, calc_id)

    assert _attach(client, calc_id, GAUSSIAN) == []
    assert _rows(client, calc_id) == []
    retirement = client._db_session.scalar(
        select(DepositWarningRetirement).where(DepositWarningRetirement.deposit_warning_id == row.id)
    )
    assert retirement.retired_reason_code == "artifact_attached"


@pytest.mark.parametrize("later", [ORCA, GAUSSIAN_FAILED, GAUSSIAN_CUT + b" more\n"], ids=["orca", "failed", "cut"])
def test_a_later_log_that_is_of_another_program_or_unfinished_retires_nothing(client, later) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    (first,) = _attach(client, calc_id, GAUSSIAN_CUT)
    _attach(client, calc_id, later)
    assert first["context"]["artifact_ref"] in [row.context["artifact_ref"] for row in _rows(client, calc_id)]


def test_a_complete_log_leaves_the_warnings_of_other_programs(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    _attach(client, calc_id, GAUSSIAN_CUT)
    _attach(client, calc_id, ORCA_CUT)
    _attach(client, calc_id, GAUSSIAN)
    assert [row.context["program"] for row in _rows(client, calc_id)] == ["orca"]


def test_a_cut_log_sent_with_a_complete_one_keeps_its_warning(client) -> None:
    calc_id = _create(client, "sp", "Gaussian")
    (warning,) = _attach(client, calc_id, GAUSSIAN_CUT, GAUSSIAN)
    assert warning["field"] == "artifacts[0]"
    assert len(_rows(client, calc_id)) == 1


def test_computed_species_upload(client) -> None:
    response = client.post("/api/v1/uploads/computed-species", json=_bundle("Gaussian", GAUSSIAN_CUT))
    assert response.status_code == 201, response.text[:600]
    (warning,) = _ending(response.json())
    assert (warning["code"], warning["field"]) == (CUT, "calculations['sp0'].artifacts[0]")
    sp_id = response.json()["conformers"][0]["additional_calculations"][0]["calculation_id"]
    assert [row.message for row in _rows(client, sp_id)] == [warning["message"]]


def test_computed_species_upload_of_a_complete_log(client) -> None:
    response = client.post("/api/v1/uploads/computed-species", json=_bundle("Gaussian", GAUSSIAN))
    assert response.status_code == 201, response.text[:600]
    assert _ending(response.json()) == []


@pytest.mark.parametrize("log,expected", [(GAUSSIAN_CUT, [CUT, CUT]), (GAUSSIAN, [])], ids=["cut", "complete"])
def test_computed_reaction_upload_warns_a_participant_and_a_transition_state_calculation(client, log, expected) -> None:
    payload = _payload_with_aec_carriers()
    participant = payload["species"][0]["calculations"][0]
    transition_state = payload["transition_state"]["calculations"][-1]
    for calculation in (participant, transition_state):
        calculation["artifacts"] = [_log(log, "run.log")]
    response = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert response.status_code == 201, response.text[:600]
    found = _ending(response.json())
    assert [w["code"] for w in found] == expected
    if expected:
        assert {w["field"] for w in found} == {
            f"calculations['{participant['key']}'].artifacts[0]",
            "calculations['ts-sp'].artifacts[0]",
        }
        rows = _rows(client)
        assert len({row.record_id for row in rows}) == 2
        assert {client._db_session.get(Calculation, row.record_id).type.value for row in rows} >= {"sp"}


@pytest.mark.parametrize("log,expected", [(GAUSSIAN_CUT, [CUT]), (GAUSSIAN, [])], ids=["cut", "complete"])
def test_network_pdep_upload(client, log, expected) -> None:
    payload = _pdep_payload()
    payload["species"][0]["conformers"][0]["calculation"]["artifacts"] = [_log(log, "run.log")]
    response = client.post("/api/v1/uploads/networks/pdep", json=payload)
    assert response.status_code == 201, response.text[:600]
    assert [w["code"] for w in _ending(response.json())] == expected
    assert len(_rows(client)) == len(expected)


def test_contribution_bundles_carry_no_artifacts() -> None:
    """A bundle cannot hold a log, so there is nothing to judge on the bundle routes. If bundles gain artifacts,
    this fails: give their logs the ending check too."""
    definitions = ContributionBundle.model_json_schema().get("$defs", {})
    assert definitions
    assert "ArtifactIn" not in definitions
