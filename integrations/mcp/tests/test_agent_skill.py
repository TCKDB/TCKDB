"""The agent skill in ``integrations/skill`` names only tools, routes, fields and outcomes that exist."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tckdb_mcp.server import list_tools_payload

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / "integrations/skill/tckdb"
OPENAPI = json.loads((REPO / "backend/tests/api/golden/openapi.json").read_text())
TEXT = "\n".join(p.read_text() for p in sorted(SKILL.glob("*.md")))
TOOLS = {t["name"]: t["inputSchema"]["properties"] for t in list_tools_payload()}


def test_every_named_tool_exists() -> None:
    named = set(re.findall(r"`(tckdb_\w+)`", TEXT))
    assert len(named) > 15
    assert named <= TOOLS.keys()


def test_every_named_route_exists() -> None:
    named = re.findall(r"`(GET|POST) (/[^`?]+)", TEXT)
    assert len(named) > 10
    missing = [(m, p) for m, p in named if m.lower() not in OPENAPI["paths"].get(f"/api/v1{p}", {})]
    assert missing == []


def test_every_selection_outcome_is_explained() -> None:
    schemas = OPENAPI["components"]["schemas"]
    outcomes = set(schemas["ThermoSelectionOutcome"]["enum"]) | set(schemas["KineticsSelectionOutcome"]["enum"])
    assert set(re.findall(r"^\| `(\w+)` \|", TEXT.split("## Reading a selection")[1], re.M)) >= outcomes


def test_the_filters_it_teaches_are_offered() -> None:
    thermo = TOOLS["tckdb_select_species_entry_thermo"]
    kinetics = TOOLS["tckdb_select_reaction_entry_kinetics"]
    for name in ("method", "basis", "software", "workflow_tool", "method_family", "dft_rung_min", "dft_rung_max"):
        assert f"`{name}`" in TEXT
        assert name in thermo["filters"]["properties"] and name in kinetics["filters"]["properties"]
    assert {"target", "ordering", "profile", "min_review_status"} <= thermo.keys()
    assert {"reactant_side", "target", "coefficient_basis", "pressure", "collider"} <= kinetics.keys()
    # The skill says these two searches lack the method filters; drop that sentence when they gain them.
    for tool in ("tckdb_search_thermo", "tckdb_search_kinetics"):
        assert "level_of_theory_ref" in TOOLS[tool] and "method" not in TOOLS[tool]


def test_linked_files_exist() -> None:
    links = re.findall(r"\]\((\w+\.md)\)", TEXT)
    assert links and all((SKILL / link).is_file() for link in links)
