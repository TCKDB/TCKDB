"""The fields a POST search tool can send are fields the backend request model declares.

The calculation, artifact and statmech search request models forbid extra fields (422 ``extra_forbidden``), so a tool
field the model lacks would break the tool. The request schemas come from the OpenAPI golden.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tckdb_mcp.tools.scientific_reads import SEARCH_TOOLS

_MODELS = {
    "tckdb_calculation_search": "CalculationsSearchRequest",
    "tckdb_artifact_search": "ScientificArtifactSearchRequest",
    "tckdb_statmech_search": "StatmechSearchRequest",
}


def _schemas() -> dict[str, Any]:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "backend" / "tests" / "api" / "golden" / "openapi.json"
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))["components"]["schemas"]
    raise AssertionError("the OpenAPI golden was not found; this test must not pass vacuously")


@pytest.mark.parametrize(("tool", "model"), sorted(_MODELS.items()))
def test_tool_fields_are_declared_by_the_request_model(tool, model):
    """Kills: a search tool offering a field its request model lacks (the backend answers extra_forbidden)."""
    schema = _schemas()[model]
    assert schema.get("additionalProperties") is False, f"{model} no longer forbids extra fields"
    assert SEARCH_TOOLS[tool].method == "POST" and SEARCH_TOOLS[tool].fields
    assert sorted(SEARCH_TOOLS[tool].fields - set(schema["properties"])) == []
