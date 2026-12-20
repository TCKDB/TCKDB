"""Calculation and artifact search refuse a key they do not declare, on both verbs.

A misspelt filter must not return 200 with the filter ignored: that quietly broadens the result. Each test names the
mutation it kills.
"""

from __future__ import annotations

import pytest

from app.schemas.reads.scientific_artifact_search import ScientificArtifactSearchRequest
from app.schemas.reads.scientific_calculation_search import CalculationsSearchRequest

CALCULATIONS = "/api/v1/scientific/calculations/search"
ARTIFACTS = "/api/v1/scientific/artifacts/search"
LEGACY_CALCULATIONS = "/api/v1/calculations"


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (CALCULATIONS, {"species_entry_ref": "spe_x", "has_resutl": "true"}),
        (ARTIFACTS, {"calculation_ref": "calc_x", "artifact_kinds": "output_log"}),
        (LEGACY_CALCULATIONS, {"specis_entry_id": "1"}),
    ],
)
def test_get_unknown_query_key_is_a_422(client, path, params):
    """Kills: a GET search that ignores an undeclared key and answers unfiltered."""
    misspelt = next(key for key in params if key in {"has_resutl", "artifact_kinds", "specis_entry_id"})
    response = client.get(path, params=params)
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_query_parameter"
    assert misspelt in response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (CALCULATIONS, {"species_entry_ref": "spe_x", "has_resutl": True}),
        (ARTIFACTS, {"calculation_ref": "calc_x", "artifact_kinds": ["output_log"]}),
    ],
)
def test_post_unknown_body_key_is_a_422(client, path, body):
    """Kills: dropping ``extra="forbid"`` from the calculation or artifact search request."""
    response = client.post(path, json=body)
    assert response.status_code == 422
    assert any(
        item["type"] == "extra_forbidden" and item["loc"][-1] in {"has_resutl", "artifact_kinds"}
        for item in response.json()["detail"]
    )


@pytest.mark.parametrize("key", ["has_sha256", "has_bytes"])
def test_removed_artifact_presence_filters_are_refused(client, key):
    """Kills: re-adding ``has_sha256`` or ``has_bytes`` to the artifact search, on GET or POST."""
    response = client.get(ARTIFACTS, params={"calculation_ref": "calc_x", key: "true"})
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_query_parameter"
    assert key in response.json()["detail"]

    response = client.post(ARTIFACTS, json={"calculation_ref": "calc_x", key: True})
    assert response.status_code == 422
    assert any(item["type"] == "extra_forbidden" and item["loc"][-1] == key for item in response.json()["detail"])


@pytest.mark.parametrize("path", [CALCULATIONS, ARTIFACTS])
def test_post_query_string_keeps_its_own_refusal(client, path):
    """Kills: the POST query-string refusal being replaced by the GET one."""
    response = client.post(path, params={"method": "x"}, json={})
    assert response.json()["code"] == "post_search_fields_must_be_in_body"


@pytest.mark.parametrize("model", [CalculationsSearchRequest, ScientificArtifactSearchRequest])
def test_every_declared_field_is_still_accepted_on_get(client, model):
    """Kills: a GET allow-list that drifts from the request model (a declared filter refused)."""
    path = CALCULATIONS if model is CalculationsSearchRequest else ARTIFACTS
    for field in sorted(model.model_fields):
        answer = client.get(path, params={field: "x"})
        assert "unknown_query_parameter" not in answer.text, field
