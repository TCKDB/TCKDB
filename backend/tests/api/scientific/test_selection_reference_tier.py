"""A selection never considers a reference-tier record, and says how many it left out.

Each test runs for thermo, kinetics, statmech and network selection. A subject holds scientific records (calculation
output files behind them) and reference-tier ones (stored with none); the selection answers over the scientific ones only.
"""

from __future__ import annotations

import importlib

import pytest

from app.services.scientific_read.ref_guard import ReferenceSubjectShown, refuse_reference_selection_subjects
from tests.api.scientific._selection_reference_world import KINDS, build_case

LOADERS = {
    "thermo": "app.services.thermo_selection.loader",
    "kinetics": "app.services.kinetics_selection.loader",
    "statmech": "app.services.statmech_selection.loader",
    "network": "app.services.network_selection.loader",
}


def not_shown(n: int) -> dict:
    return {"not_shown": n, "counted": "records", "include_reference": "not_applicable"}


@pytest.fixture(params=KINDS)
def kind(request):
    return request.param


@pytest.fixture
def case_for(db_session, request):
    def make(kind: str, **counts):
        world = request.getfixturevalue("world") if kind == "kinetics" else None
        return build_case(kind, db_session, world=world, **counts)

    return make


def test_selection_picks_the_scientific_record_and_never_names_the_reference_one(client, case_for, kind):
    """Kills: removing the reference split from one selection loader."""
    case = case_for(kind)
    for manifest in (False, True):
        response = case.post(client, manifest=manifest)
        assert response.status_code == 200, response.text
        for ref in case.reference_refs:
            assert ref not in response.text, (manifest, ref)
        assert any(ref in response.text for ref in case.scientific_refs), manifest
    body = case.post(client).json()
    assert body["outcome"] == "sole_eligible_candidate"
    assert body["funnel"]["considered"] == 1


def test_selection_counts_the_reference_record(client, case_for, kind):
    """Kills: a count that is always zero."""
    case = case_for(kind)
    body = case.post(client).json()
    assert body["reference_tier"] == not_shown(1)
    assert body["request"]["include_reference"] is False
    assert case.post(client, manifest=True).json()["population"]["reference_tier"] == not_shown(1)


@pytest.mark.parametrize("n", [1, 2])
def test_only_reference_records_select_nothing_and_are_counted(client, case_for, kind, n):
    case = case_for(kind, scientific=0, reference=n)
    response = case.post(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == EMPTY_OUTCOME[kind]
    assert body["candidates" if kind != "network" else "solves"] == [] and body["funnel"]["considered"] == 0
    assert body["reference_tier"] == not_shown(n)
    for ref in case.reference_refs:
        assert ref not in response.text
    manifest = case.post(client, manifest=True)
    assert manifest.json()["population"]["reference_tier"] == not_shown(n)
    for ref in case.reference_refs:
        assert ref not in manifest.text


#: What each selection already answers for a population with no candidate in it.
EMPTY_OUTCOME = {
    "thermo": "no_applicable_candidate",
    "kinetics": "no_applicable_candidate",
    "statmech": "no_candidates",
    "network": "no_applicable_candidate",
}


def test_the_count_is_reported_under_the_curated_profile(client, db_session, case_for, kind):
    case = case_for(kind)
    case.approve_parents(db_session)
    response = case.post(client, profile="curated")
    assert response.status_code == 200, response.text
    assert response.json()["reference_tier"] == not_shown(1)
    for ref in case.reference_refs:
        assert ref not in response.text
    assert case.post(client, manifest=True, profile="curated").json()["population"]["reference_tier"] == not_shown(1)


def test_include_reference_changes_nothing_and_is_not_applicable(client, case_for, kind):
    case = case_for(kind)
    plain = case.post(client)
    asked = case.post(client, include_reference="true")
    assert asked.status_code == 200, asked.text
    left, right = plain.json(), asked.json()
    assert left["request"].pop("include_reference") is False
    assert right["request"].pop("include_reference") is True
    assert left == right
    assert right["reference_tier"]["include_reference"] == "not_applicable"
    for ref in case.reference_refs:
        assert ref not in asked.text
    assert case.post(client, manifest=True).content == case.post(client, manifest=True, include_reference="true").content


def test_network_selection_never_picks_a_reported_solve(client, case_for):
    """A reported solve is a literature value: it neither competes nor is listed, whether or not a computed solve exists."""
    both = case_for("network")
    body = both.post(client).json()
    assert body["outcome"] == "sole_eligible_candidate"
    assert {s["solve_ref"] for s in body["solves"]} == {ref for ref in both.scientific_refs if ref.startswith("nsolve_")}
    assert body["reference_tier"] == not_shown(1)


def test_a_lone_reported_solve_is_not_selected(client, case_for):
    alone = case_for("network", scientific=0)
    body = alone.post(client).json()
    assert body["outcome"] == EMPTY_OUTCOME["network"] and body["solves"] == []
    assert body["selection"] is None or not any(body["selection"].values())


def test_a_reference_subject_reaching_a_selection_raises(client, case_for, kind, monkeypatch):
    """Kills: disabling the fail-closed guard on a selection. The loader's split is taken out, so the record is served."""
    case = case_for(kind)
    monkeypatch.setattr(importlib.import_module(LOADERS[kind]), "split_reference", lambda badges, ids: (list(ids), []))
    with pytest.raises(ReferenceSubjectShown):
        case.post(client)
    with pytest.raises(ReferenceSubjectShown):
        case.post(client, manifest=True)


def test_the_guard_checks_refs_in_a_real_response_and_a_real_manifest(client, db_session, case_for, kind):
    """A guard that looked at nothing would pass a clean document too: the count says it found the candidates."""
    case = case_for(kind)
    for manifest in (False, True):
        response = case.post(client, manifest=manifest)
        assert response.status_code == 200, response.text
        checked = refuse_reference_selection_subjects(db_session, response.json(), family=kind)
        assert checked > 0, (kind, manifest)
