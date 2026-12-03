# ruff: noqa: F811, F401
"""A reaction-family name close to a listed one is refused on every path that accepts a family name.

Every refusal is paired with an acceptance of the same payload: a route that refuses everything, or a payload
that is wrong elsewhere, cannot pass.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import func, select
from tckdb_schemas.workflows.transition_state_upload import TransitionStateUploadRequest

from app.db.models.reaction import ReactionEntry
from app.db.models.upload_job import UploadJob
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from tests.api.test_api_kinetics_declarations import (
    REACTION,
    _bundle,
    _corpus_entry_states,
    _standalone,
    corpus,
)

CODE = "reaction_family_near_match"
NEAR = "H_Abstracton"
NOTE = "named in our group notes"
_NEAR_ONLY = {"reaction_family": NEAR, "reaction_family_source_note": NOTE}
_NEAR_FLAGGED = {**_NEAR_ONLY, "reaction_family_not_listed": True}
_FAR = {"reaction_family": "My Own family", "reaction_family_source_note": NOTE}

_SIDES = {
    "reactants": REACTION["reactants"],
    "products": REACTION["products"],
}


def _entries(db_session) -> int:
    return db_session.scalar(select(func.count()).select_from(ReactionEntry))


def _jobs(db_session) -> int:
    return db_session.scalar(select(func.count()).select_from(UploadJob))


def _strings_outside_the_marked_field(value):
    """Every key and string of a response body except what sits under ``depositor_supplied``."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != "depositor_supplied":
                yield key
                yield from _strings_outside_the_marked_field(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings_outside_the_marked_field(item)


def _assert_near_match_refusal(response, *, supplied: str = NEAR, suggested: str = "H_Abstraction") -> None:
    assert response.status_code == 422, response.text[:600]
    body = response.json()
    assert body["code"] == CODE, body
    assert body["context"]["depositor_supplied"] == {"reaction_family": supplied}
    assert body["context"]["suggested_families"][0] == suggested
    assert len(body["context"]["suggested_families"]) <= 3
    detail = body["detail"]
    assert isinstance(detail, list) and len(detail) == 1, detail
    assert detail[0]["loc"][-1] == "reaction_family", detail[0]["loc"]
    assert suggested in detail[0]["msg"]
    assert supplied not in detail[0]["msg"]
    assert [text for text in _strings_outside_the_marked_field(body) if supplied in text] == []


# --- the payload for each path, with a family block merged in -------------------------------------------------


def _reaction(family: dict) -> dict:
    return {**_SIDES, **family}


def _kinetics(family: dict) -> dict:
    return _standalone(reaction={**REACTION, **family})


def _computed(family: dict) -> dict:
    return _bundle(root=family)


def _transition_state(family: dict) -> dict:
    payload = copy.deepcopy(TransitionStateUploadRequest.model_json_schema()["examples"][0])
    payload["reaction"] = {**payload["reaction"], **family}
    return payload


def _network(family: dict) -> dict:
    return {"name": "n", "reactions": [{"reaction": {**REACTION, **family}}]}


def _network_pdep(family: dict) -> dict:
    payload = copy.deepcopy(NetworkPDepUploadRequest.model_json_schema()["examples"][0])
    payload["species"] += [
        {"key": "c2h4", "species_entry": {"smiles": "C=C", "charge": 0, "multiplicity": 1}},
        {"key": "h", "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
    ]
    payload["micro_reactions"] = [
        {
            "key": "r1",
            "reactants": [{"species_key": "c2h5"}],
            "products": [{"species_key": "c2h4"}, {"species_key": "h"}],
            **family,
        }
    ]
    return payload


_ROUTES = {
    "reactions": ("/api/v1/uploads/reactions", "/api/v1/jobs/reaction", _reaction),
    "kinetics": ("/api/v1/uploads/kinetics", "/api/v1/jobs/kinetics", _kinetics),
    "computed-reaction": ("/api/v1/uploads/computed-reaction", "/api/v1/jobs/computed-reaction", _computed),
    "transition-states": ("/api/v1/uploads/transition-states", "/api/v1/jobs/transition-state", _transition_state),
    "networks": ("/api/v1/uploads/networks", "/api/v1/jobs/network", _network),
    "networks-pdep": ("/api/v1/uploads/networks/pdep", "/api/v1/jobs/network/pdep", _network_pdep),
}


@pytest.fixture(params=sorted(_ROUTES))
def route(request):
    return _ROUTES[request.param]


# --- the reproduction ------------------------------------------------------------------------------------------


def test_a_misspelt_listed_name_is_not_stored_as_a_new_depositor_family(client, db_session):
    response = client.post("/api/v1/uploads/reactions", json=_reaction(_NEAR_ONLY))
    _assert_near_match_refusal(response)
    assert _entries(db_session) == 0


# --- the synchronous routes ---------------------------------------------------------------------------------


def test_a_near_miss_is_refused_and_the_same_payload_is_accepted_when_the_name_is_declared_not_listed(
    client, db_session, route
):
    sync, _, build = route
    refused = client.post(sync, json=build(_NEAR_ONLY))
    _assert_near_match_refusal(refused)
    accepted = client.post(sync, json=build(_NEAR_FLAGGED))
    assert accepted.status_code == 201, accepted.text[:600]


def test_the_same_payload_with_the_listed_name_is_accepted(client, db_session, route):
    sync, _, build = route
    assert client.post(sync, json=build({"reaction_family": "H_Abstraction"})).status_code == 201


@pytest.mark.parametrize("declared", ["yes", "true", 1])
def test_the_declaration_must_be_a_boolean(client, db_session, route, declared):
    sync, _, build = route
    response = client.post(sync, json=build({**_NEAR_ONLY, "reaction_family_not_listed": declared}))
    assert response.status_code == 422, response.text[:600]
    assert response.json()["code"] != CODE
    assert response.json()["detail"][0]["loc"][-1] == "reaction_family_not_listed"
    assert _entries(db_session) == 0


def test_a_far_name_with_a_note_is_accepted_without_the_field(client, db_session, route):
    sync, _, build = route
    assert client.post(sync, json=build(_FAR)).status_code == 201


def test_a_far_name_without_a_note_is_refused_for_the_missing_note(client, db_session, route):
    sync, _, build = route
    response = client.post(sync, json=build({"reaction_family": "My Own family"}))
    assert response.status_code == 422
    assert response.json()["code"] != CODE
    assert "reaction_family_source_note" in response.text


def test_a_normalised_listed_name_is_accepted_without_the_field(client, db_session, route):
    sync, _, build = route
    assert client.post(sync, json=build({"reaction_family": "H abstraction"})).status_code == 201


# --- the stored entry -----------------------------------------------------------------------------------------


def test_a_declared_not_listed_name_is_stored_as_depositor_text_and_a_listed_name_as_the_listed_family(
    client, db_session
):
    flagged = client.post("/api/v1/uploads/reactions", json=_reaction(_NEAR_FLAGGED))
    listed = client.post("/api/v1/uploads/reactions", json=_reaction({"reaction_family": "H abstraction"}))
    assert flagged.status_code == listed.status_code == 201
    flagged_entry = db_session.get(ReactionEntry, flagged.json()["id"])
    listed_entry = db_session.get(ReactionEntry, listed.json()["id"])
    assert (flagged_entry.reaction_family, flagged_entry.reaction_family_raw) == (None, NEAR)
    assert flagged_entry.reaction_family_source_note == NOTE
    assert listed_entry.reaction_family.name == "H_Abstraction"
    assert listed_entry.reaction_family_raw is None


def test_the_field_on_a_listed_name_changes_nothing(client, db_session):
    response = client.post(
        "/api/v1/uploads/reactions", json=_reaction({"reaction_family": "H_Abstraction", "reaction_family_not_listed": True})
    )
    assert response.status_code == 201
    assert db_session.get(ReactionEntry, response.json()["id"]).reaction_family.name == "H_Abstraction"


def test_the_field_without_a_family_is_refused(client, db_session):
    response = client.post("/api/v1/uploads/reactions", json=_reaction({"reaction_family_not_listed": True}))
    assert response.status_code == 422
    assert "reaction_family_not_listed requires reaction_family" in response.text


# --- the asynchronous routes refuse before queueing -------------------------------------------------------------


def test_an_async_route_refuses_a_near_miss_before_queueing_and_queues_it_when_declared(client, db_session, route):
    _, job, build = route
    refused = client.post(job, json=build(_NEAR_ONLY))
    _assert_near_match_refusal(refused)
    assert _jobs(db_session) == 0
    queued = client.post(job, json=build(_NEAR_FLAGGED))
    assert queued.status_code == 202, queued.text[:600]
    assert _jobs(db_session) == 1
    assert db_session.scalar(select(UploadJob)).payload is not None


def test_a_queued_payload_keeps_the_declaration_so_the_worker_accepts_it_again(client, db_session):
    queued = client.post("/api/v1/jobs/reaction", json=_reaction(_NEAR_FLAGGED))
    assert queued.status_code == 202
    from app.schemas.workflows.reaction_upload import ReactionUploadRequest

    stored = db_session.scalar(select(UploadJob)).payload
    assert stored["reaction_family_not_listed"] is True
    assert ReactionUploadRequest.model_validate(stored).reaction_family == NEAR


# --- bundles -----------------------------------------------------------------------------------------------------


def _contribution_bundle(family: dict) -> dict:
    return {
        "bundle_format": "tckdb-contribution-bundle",
        "bundle_version": 1,
        "bundle_kind": "kinetics",
        "created_at": "2026-09-29T00:00:00Z",
        "source_instance": {"instance_kind": "local", "instance_name": "lab", "schema_version": "d5b8e2f4a916"},
        "exporter": {"local_user_label": "depositor"},
        "submission": {"title": "t", "summary": "s"},
        "records": {"kinetics_uploads": [_kinetics(family)]},
        "manifest": {"sha256": None, "files": []},
    }


@pytest.mark.parametrize("path", ["/api/v1/bundles/dry-run", "/api/v1/bundles/submit"])
def test_a_bundle_refuses_a_near_miss_in_dry_run_and_submit(client, db_session, path):
    refused = client.post(path, json=_contribution_bundle(_NEAR_ONLY))
    _assert_near_match_refusal(refused)
    assert _entries(db_session) == 0
    accepted = client.post(path, json=_contribution_bundle(_NEAR_FLAGGED))
    assert accepted.status_code in (200, 201), accepted.text[:600]


# --- the anchored path ---------------------------------------------------------------------------------------------


def _anchored(client, corpus, family: dict):
    from tests.api.test_api_kinetics_declarations import _post_stored_entry_rate

    return _post_stored_entry_rate(client, corpus, reaction={**REACTION, **family})


def _kinetics_rows(db_session) -> int:
    from app.db.models.kinetics import Kinetics

    return db_session.scalar(select(func.count()).select_from(Kinetics))


def test_an_anchored_rate_naming_a_near_miss_is_refused_before_it_is_anchored(client, db_session, corpus):
    _corpus_entry_states(db_session, corpus, "H_Abstraction")
    refused = _anchored(client, corpus, _NEAR_ONLY)
    _assert_near_match_refusal(refused)
    assert _kinetics_rows(db_session) == 0
    assert corpus.entry.reaction_family.name == "H_Abstraction"


def test_an_anchored_rate_declaring_a_not_listed_name_conflicts_with_the_listed_family_the_entry_states(
    client, db_session, corpus
):
    _corpus_entry_states(db_session, corpus, "H_Abstraction")
    refused = _anchored(client, corpus, _NEAR_FLAGGED)
    assert refused.status_code == 422, refused.text[:400]
    body = refused.json()
    assert body["code"] == "reaction_family_conflict"
    assert body["context"] == {"recorded_family": "H_Abstraction"}
    assert NEAR not in refused.text
    assert _kinetics_rows(db_session) == 0


def test_an_anchored_rate_declaring_a_not_listed_name_for_an_entry_that_states_none_says_it_was_not_applied(
    client, db_session, corpus
):
    response = _anchored(client, corpus, _NEAR_FLAGGED)
    assert response.status_code == 201, response.text[:400]
    warning = next(w for w in response.json()["warnings"] if w["code"] == "reaction_family_not_applied")
    assert warning["context"] == {"depositor_supplied": {"reaction_family": NEAR}}
    db_session.refresh(corpus.entry)
    assert (corpus.entry.reaction_family_id, corpus.entry.reaction_family_raw) == (None, None)


def test_an_anchored_rate_declaring_the_text_the_entry_already_states_is_accepted_without_a_warning(
    client, db_session, corpus
):
    corpus.entry.reaction_family_raw = NEAR
    corpus.entry.reaction_family_source_note = NOTE
    db_session.flush()
    response = _anchored(client, corpus, _NEAR_FLAGGED)
    assert response.status_code == 201, response.text[:400]
    assert [w["code"] for w in response.json().get("warnings", [])].count("reaction_family_not_applied") == 0
    refused = _anchored(client, corpus, _NEAR_ONLY)
    _assert_near_match_refusal(refused)


# --- the exported bundle ----------------------------------------------------------------------------------------


def test_an_exported_bundle_declares_a_stored_depositor_family_not_listed_so_it_can_be_imported_again(db_session):
    from app.db.models.common import ArrheniusAUnits, KineticsDirection
    from app.schemas.workflows.contribution_bundle import ContributionBundle
    from app.services.contribution_bundle_export import export_kinetics_bundle
    from tests.services.scientific_read._factories import (
        make_chem_reaction,
        make_kinetics,
        make_reaction_entry,
        make_species,
        make_species_entry,
        next_inchi_key,
    )

    reactant = make_species(db_session, smiles="A", inchi_key=next_inchi_key("FNR"))
    product = make_species(db_session, smiles="B", inchi_key=next_inchi_key("FNP"))
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant], products=[product]),
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )
    entry.reaction_family_raw = NEAR
    entry.reaction_family_source_note = NOTE
    kinetics = make_kinetics(
        db_session, reaction_entry=entry, direction=KineticsDirection.forward, a=1.0e10, a_units=ArrheniusAUnits.per_s
    )
    db_session.flush()

    bundle = export_kinetics_bundle(
        db_session, kinetics_ids=[kinetics.id], title="Family", summary="Round trip.", exporter_label="tester"
    )
    (upload,) = ContributionBundle.model_validate(bundle.model_dump(mode="json")).records.kinetics_uploads
    assert upload.reaction.reaction_family == NEAR
    assert upload.reaction.reaction_family_not_listed is True
