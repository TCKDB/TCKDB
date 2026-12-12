"""``TCKDBClient.approval_plan``: what approving a submission would do, read before it is done."""

from __future__ import annotations

from typing import get_type_hints
from urllib.parse import urlsplit

import httpx
import pytest
import tckdb_client
from conftest import make_client
from tckdb_client import TCKDBClient, curation_types
from tckdb_client._parity import (
    COVERAGE_BY_OPERATION,
    find_openapi_golden,
    load_openapi,
)
from tckdb_client.errors import TCKDBAuthenticationError, TCKDBConflictError

PLAN = {
    "submission_ref": "sub_abc123def456",
    "refusal_code": "submission_approval_blocked",
    "would_approve": [{"record_type": "thermo", "record_ref": "thm_a"}],
    "would_deprecate": [],
    "would_refuse": [
        {
            "record_type": "kinetics",
            "record_ref": "kin_a",
            "evidence_basis": "calculations",
            "evidence_gaps": [],
            "reason": "required_sources_not_approved",
            "required_sources": [
                {"record_type": "calculation", "record_ref": "calc_a", "role": "sp", "review_status": "under_review"}
            ],
            "superseded_record_refs": [],
        }
    ],
    "already_approved": [],
    "blocking_records": [],
    "calculations_left_in_place": [],
    "skipped_in_use_records": [],
    "skipped_superseded_records": [],
    "superseded_records_kept": [],
}


def test_the_plan_is_read_from_the_submissions_route_by_its_id():
    client, recorder = make_client(lambda request: httpx.Response(200, json=PLAN))

    assert client.approval_plan(7) == PLAN
    (sent,) = recorder.requests
    assert sent.method == "GET"
    assert urlsplit(sent.url).path.endswith("/api/v1/submissions/7/approval-plan")
    assert urlsplit(sent.url).query == ""


def test_a_refused_plan_entry_keeps_its_reason_code():
    client, _ = make_client(lambda request: httpx.Response(200, json=PLAN))

    (refused,) = client.approval_plan(7)["would_refuse"]
    assert refused["reason"] == "required_sources_not_approved"


def test_a_state_conflict_is_raised_as_a_conflict():
    body = {"code": "state_conflict", "detail": "state_conflict"}
    client, _ = make_client(lambda request: httpx.Response(409, json=body))

    with pytest.raises(TCKDBConflictError) as raised:
        client.approval_plan(7)
    assert raised.value.code == "state_conflict"


def test_the_plan_needs_an_api_key():
    client, recorder = make_client(lambda request: httpx.Response(200, json=PLAN), api_key=None)

    with pytest.raises(TCKDBAuthenticationError):
        client.approval_plan(7)
    assert recorder.requests == []


def test_the_result_is_annotated_and_the_route_is_typed_in_the_ledger():
    assert get_type_hints(TCKDBClient.approval_plan)["return"] is curation_types.SubmissionApprovalPlan
    entry = COVERAGE_BY_OPERATION[("GET", "/api/v1/submissions/{submission_id}/approval-plan")]
    assert entry.status == "typed"
    assert entry.client_method == "approval_plan"


def test_the_plan_type_holds_exactly_the_keys_the_golden_declares():
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    schemas = load_openapi(path)["components"]["schemas"]
    assert set(get_type_hints(curation_types.SubmissionApprovalPlan)) == set(
        schemas["SubmissionApprovalPlanRead"]["properties"]
    )
    for alias, schema in {
        "PlannedRecord": "SubmissionPlannedRecordRead",
        "UnapprovedRecord": "SubmissionUnapprovedRecordRead",
        "RequiredSource": "SubmissionRequiredSourceRead",
        "BlockingRecord": "SubmissionBlockingRecordRead",
    }.items():
        assert set(get_type_hints(getattr(curation_types, alias))) == set(schemas[schema]["properties"]), alias


def test_the_plan_type_is_exported():
    assert "SubmissionApprovalPlan" in tckdb_client.__all__
    assert tckdb_client.SubmissionApprovalPlan is curation_types.SubmissionApprovalPlan
