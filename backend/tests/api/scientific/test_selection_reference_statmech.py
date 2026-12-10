"""Statmech selection and the reference-tier count: an explicit population, a transition-state owner, a named reference model."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.statmech import Statmech
from tests.api.scientific._selection_reference_world import build_case, demote
from tests.services.scientific_read._factories import stamp_not_reviewed
from tests.services.statmech_selection.test_request import make
from tests.services.statmech_selection.test_service import build_ts_scene, restatus

URL = "/api/v1/scientific/statmech/select"
NOT_SHOWN_ONE = {"not_shown": 1, "counted": "records", "include_reference": "not_applicable"}


def named(case, *refs):
    return make(case.body, population={"kind": "model_revisions", "model_refs": list(refs)})


def test_an_explicit_population_counts_the_targets_reference_models(client, db_session):
    case = build_case("statmech", db_session)
    (scientific,) = (ref for ref in case.scientific_refs if ref.startswith("smd_"))
    response = client.post(URL, json=named(case, scientific))
    assert response.status_code == 200, response.text
    body = response.json()
    assert [c["candidate_ref"] for c in body["candidates"]] == [scientific]
    assert body["reference_tier"] == NOT_SHOWN_ONE
    for ref in case.reference_refs:
        assert ref not in response.text
    manifest = client.post(URL + "/manifest", json=named(case, scientific))
    assert manifest.json()["population"]["reference_tier"] == NOT_SHOWN_ONE


def test_the_explicit_population_count_matches_the_open_one(client, db_session):
    case = build_case("statmech", db_session, reference=2)
    (scientific,) = (ref for ref in case.scientific_refs if ref.startswith("smd_"))
    open_count = client.post(URL, json=case.body).json()["reference_tier"]
    assert open_count["not_shown"] == 2
    assert client.post(URL, json=named(case, scientific)).json()["reference_tier"] == open_count


def test_naming_a_reference_model_is_an_unknown_candidate(client, db_session):
    case = build_case("statmech", db_session, scientific=0, reference=2)
    assert case.reference_refs
    for ref in sorted(case.reference_refs):
        response = client.post(URL, json=named(case, ref))
        assert response.status_code == 404, (ref, response.text)
        assert response.json()["code"] == "unknown_statmech_candidate_ref", ref


def reference_model_of(session, scene, status=RecordReviewStatus.not_reviewed):
    row = Statmech(transition_state_entry_id=scene.entry.id, scientific_origin=scene.host.scientific_origin, external_symmetry=1, optical_isomers=1)
    session.add(row)
    session.flush()
    stamp_not_reviewed(session, SubmissionRecordType.statmech, row.id, backed=False)
    demote(session, SubmissionRecordType.statmech, row.id)
    restatus(session, SubmissionRecordType.statmech, row.id, status)
    return row


def test_a_transition_state_owner_in_good_standing_counts_its_reference_model(client, db_session):
    scene = build_ts_scene(db_session)
    reference_model_of(db_session, scene)
    body = client.post(URL, json=scene.body).json()
    assert [c["owner_ref"] for c in body["candidates"]] == [scene.entry.public_ref]
    assert body["reference_tier"] == NOT_SHOWN_ONE


def test_a_rejected_transition_state_owner_counts_no_reference_model(client, db_session):
    scene = build_ts_scene(db_session)
    reference_model_of(db_session, scene)
    restatus(db_session, SubmissionRecordType.transition_state_entry, scene.entry.id, RecordReviewStatus.rejected)
    response = client.post(URL, json=scene.body)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reference_tier"]["not_shown"] == 0
    assert client.post(URL + "/manifest", json=scene.body).json()["population"]["reference_tier"]["not_shown"] == 0
    assert body["outcome"] == "no_candidates" and body["funnel"]["removed_by_eligibility"] == 1


def test_a_below_floor_transition_state_owner_counts_no_reference_model(client, db_session):
    scene = build_ts_scene(db_session)
    reference_model_of(db_session, scene, status=RecordReviewStatus.under_review)
    restatus(db_session, SubmissionRecordType.transition_state_entry, scene.entry.id, RecordReviewStatus.not_reviewed)
    request = {**scene.body, "min_review_status": "under_review"}
    response = client.post(URL, json=request)
    assert response.status_code == 200, response.text
    assert response.json()["reference_tier"]["not_shown"] == 0
    # the same request with the owner at the floor counts it: the gate, not the floor on the model, is what removes it
    restatus(db_session, SubmissionRecordType.transition_state_entry, scene.entry.id, RecordReviewStatus.under_review)
    assert client.post(URL, json=request).json()["reference_tier"]["not_shown"] == 1
