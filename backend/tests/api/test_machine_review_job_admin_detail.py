"""``GET /api/v1/admin/machine-review/jobs/{id}``: an admin reads what each review step was asked and returned."""

# ruff: noqa: F811
from __future__ import annotations

import json

import pytest

from app.api.config import settings as app_settings
from app.db.models.common import MachineReviewJobEventKind as Kind
from app.db.models.common import MachineReviewJobStatus
from app.db.models.machine_review_job import MachineReviewJob
from app.services.machine_review import jobs
from tests.api._machine_review_job_routes_support import (  # noqa: F401
    JOBS,
    anon_client,
    fake_mode,
    keys_anywhere,
    submission,
)
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

ADMIN_JOBS = "/api/v1/admin/machine-review/jobs"

pytestmark = pytest.mark.usefixtures("fake_mode")

ARGS = json.dumps({"record_type": "thermo", "record_ref": "1"})


def _job(db_session, submission, user_id) -> MachineReviewJob:
    job = MachineReviewJob(
        submission_id=submission.id,
        requested_by=user_id,
        provider_key="fake",
        executor="in_process",
        status=MachineReviewJobStatus.running,
    )
    db_session.add(job)
    db_session.flush()
    return job


def _tool_pair(db_session, job, output: str, name: str = "reference_enthalpy") -> None:
    jobs.append_event(
        db_session, job, Kind.tool_call, tool_name=name, outcome="ok", detail={"name": name, "arguments": ARGS}
    )
    jobs.append_event(
        db_session, job, Kind.tool_result, tool_name=name, outcome="ok", detail={"name": name, "output": output}
    )


def test_an_admin_reads_the_stored_arguments_and_output_exactly_as_stored(
    client, db_session, login_as, _api_admin_user, submission, monkeypatch
):
    monkeypatch.setattr(app_settings, "llm_precheck_store_full_context", True)
    login_as(_api_admin_user)
    job = _job(db_session, submission, _api_admin_user)
    jobs.append_event(db_session, job, Kind.claimed)
    output = json.dumps({"source": "TEST", "records": []})
    _tool_pair(db_session, job, output)

    response = client.get(f"{ADMIN_JOBS}/{job.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == job.id and body["details_stored"] is True
    events = body["events"]
    assert [e["seq"] for e in events] == [1, 2, 3]
    # The claimed entry never carries a payload, even with the switch on.
    assert (events[0]["detail"], events[0]["detail_stored"]) == (None, False)
    assert events[1]["detail"] == {"name": "reference_enthalpy", "arguments": ARGS}
    assert events[2]["detail"] == {"name": "reference_enthalpy", "output": output}
    assert events[1]["detail_stored"] is events[2]["detail_stored"] is True
    assert events[1]["tool_name"] == "reference_enthalpy" and events[1]["status_code"] == "ok"
    # The fields the poll route withholds stay withheld here too.
    assert not {"detail_json", "failure_detail", "budget_json", "context_hash"} & keys_anywhere(body)


@pytest.mark.parametrize("who", ["_api_curator_user", "_api_test_user"])
def test_a_curator_and_a_plain_user_are_refused_and_anonymous_is_unauthenticated(
    client, anon_client, db_session, login_as, request, who, _api_admin_user, submission
):
    job = _job(db_session, submission, _api_admin_user)
    login_as(request.getfixturevalue(who))
    assert client.get(f"{ADMIN_JOBS}/{job.id}").status_code == 403
    assert anon_client.get(f"{ADMIN_JOBS}/{job.id}").status_code == 401


def test_the_curator_and_poll_reads_gain_nothing(
    client, db_session, login_as, _api_admin_user, _api_curator_user, submission, monkeypatch
):
    monkeypatch.setattr(app_settings, "llm_precheck_store_full_context", True)
    job = _job(db_session, submission, _api_admin_user)
    _tool_pair(db_session, job, json.dumps({"sentinel": "SENTINEL-OUTPUT"}))
    for user in (_api_curator_user, _api_admin_user):
        login_as(user)
        response = client.get(f"{JOBS}/{job.id}")
        assert response.status_code == 200
        assert "SENTINEL-OUTPUT" not in response.text
        assert not {"detail", "detail_stored", "details_stored", "record_locations"} & keys_anywhere(response.json())


def test_with_the_switch_off_every_event_says_nothing_was_stored(
    client, db_session, login_as, _api_admin_user, submission, monkeypatch
):
    monkeypatch.setattr(app_settings, "llm_precheck_store_full_context", False)
    login_as(_api_admin_user)
    job = _job(db_session, submission, _api_admin_user)
    # append_event passes detail_json=None explicitly, which the JSON column stores as JSON null, not SQL NULL.
    _tool_pair(db_session, job, json.dumps({"ok": True}))

    body = client.get(f"{ADMIN_JOBS}/{job.id}").json()

    assert body["details_stored"] is False
    assert [(e["detail"], e["detail_stored"]) for e in body["events"]] == [(None, False), (None, False)]


def test_record_locations_name_the_species_entry_of_each_thermo_ref_a_reference_result_cites(
    client, db_session, login_as, _api_admin_user, submission, monkeypatch
):
    monkeypatch.setattr(app_settings, "llm_precheck_store_full_context", True)
    login_as(_api_admin_user)
    entry = make_species_entry(db_session, make_species(db_session, smiles="C1CC1"))
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    other = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=1.5)
    job = _job(db_session, submission, _api_admin_user)
    records = [{"public_ref": thermo.public_ref, "comparable": True}, {"public_ref": "thm_doesnotexist0000"}]
    _tool_pair(db_session, job, json.dumps({"source": "T", "records": records}))
    # The same ref in another tool's output is not a citation by the reference tool.
    _tool_pair(db_session, job, json.dumps({"records": [{"public_ref": other.public_ref}]}), name="get_record")
    # Output that is not JSON, or not an object, is ignored rather than failing the read.
    _tool_pair(db_session, job, "not json {")

    body = client.get(f"{ADMIN_JOBS}/{job.id}").json()

    assert body["record_locations"] == {
        thermo.public_ref: {"container_type": "species_entry", "container_ref": entry.public_ref}
    }


def test_after_seq_limits_the_events_but_not_the_job_wide_flag(
    client, db_session, login_as, _api_admin_user, submission, monkeypatch
):
    monkeypatch.setattr(app_settings, "llm_precheck_store_full_context", True)
    login_as(_api_admin_user)
    job = _job(db_session, submission, _api_admin_user)
    _tool_pair(db_session, job, json.dumps({"ok": True}))
    jobs.append_event(db_session, job, Kind.model_turn, outcome="ok")  # stored as JSON null: no detail given

    body = client.get(f"{ADMIN_JOBS}/{job.id}", params={"after_seq": 2}).json()

    assert [e["seq"] for e in body["events"]] == [3]
    assert body["events"][0]["detail_stored"] is False
    assert body["details_stored"] is True
    assert client.get(f"{ADMIN_JOBS}/{job.id}", params={"after_seq": -1}).status_code == 422


def test_an_unknown_job_is_404_with_its_code(client, login_as, _api_admin_user):
    login_as(_api_admin_user)
    response = client.get(f"{ADMIN_JOBS}/999999")
    assert response.status_code == 404 and response.json()["code"] == "machine_review_job_not_found"
