"""A kinetics item of a lookup states which side its rate consumes.

``/lookup/reaction-kinetics`` lists the rates of every entry of a reaction, whichever way round each entry is written,
so a rate there is unreadable without its own ``rate_orientation``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.db.models.species import SpeciesEntry

pytestmark = pytest.mark.usefixtures("backed_deposits")

CH4 = {"smiles": "C", "charge": 0, "multiplicity": 1}
OH = {"smiles": "[OH]", "charge": 0, "multiplicity": 2}
CH3 = {"smiles": "[CH3]", "charge": 0, "multiplicity": 2}
H2O = {"smiles": "O", "charge": 0, "multiplicity": 1}


def _deposit(client, reactants, products, direction, a, reversible=None) -> None:
    payload = {
        "reaction": {
            "reactants": [{"species_entry": s} for s in reactants],
            "products": [{"species_entry": s} for s in products],
        },
        "direction": direction,
        "scientific_origin": "experimental",
        "model_kind": "modified_arrhenius",
        "a": a,
        "a_units": "cm3_mol_s",
        "n": 0.0,
        "reported_ea": 10.0,
        "reported_ea_units": "kj_mol",
    }
    if reversible is not None:
        payload["reversible"] = reversible
    response = client.post("/api/v1/uploads/kinetics", json=payload)
    assert response.status_code == 201, response.text


@pytest.fixture
def three_rates(client):
    """CH4 + OH -> CH3 + H2O forward (A = 1e10) and reverse (2e10), and the mirror entry forward (3e10).

    Every deposit writes its own reaction entry, so the reaction has three.
    """
    _deposit(client, [CH4, OH], [CH3, H2O], "forward", 1.0e10, reversible=False)
    _deposit(client, [CH4, OH], [CH3, H2O], "reverse", 2.0e10)
    _deposit(client, [CH3, H2O], [CH4, OH], "forward", 3.0e10, reversible=True)


def _lookup(client, reactants, products) -> dict:
    response = client.get(
        "/api/v1/lookup/reaction-kinetics",
        params={
            "reactants": [s["smiles"] for s in reactants],
            "products": [s["smiles"] for s in products],
            "reactant_multiplicities": [s["multiplicity"] for s in reactants],
            "product_multiplicities": [s["multiplicity"] for s in products],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _entry_refs_by_smiles(db_session, body) -> dict[str, str]:
    """SMILES -> species-entry ref, for the species entries the entry items list."""
    refs = {}
    for item in body["results"]:
        if item["resource_type"] != "reaction_entry":
            continue
        for participant in item["summary"]["participants"]:
            refs[participant["smiles"]] = db_session.get(SpeciesEntry, participant["species_entry_id"]).public_ref
    return refs


def test_each_rate_of_a_reaction_written_both_ways_states_its_own_sides(client, db_session, three_rates):
    body = _lookup(client, [CH4, OH], [CH3, H2O])
    entries = [r for r in body["results"] if r["resource_type"] == "reaction_entry"]
    rates = {r["summary"]["a"]: r["summary"] for r in body["results"] if r["resource_type"] == "kinetics"}
    assert sorted(e["summary"]["orientation_vs_query"] for e in entries) == ["as_queried", "as_queried", "opposite"]
    assert sorted(rates) == [1.0e10, 2.0e10, 3.0e10]

    ref = _entry_refs_by_smiles(db_session, body)
    assert set(ref) == {"C", "[OH]", "[CH3]", "O"}

    def sides(summary) -> tuple[list[str], list[str]]:
        block = summary["rate_orientation"]
        assert all(s["stoichiometry"] == 1 for s in block["consumes"] + block["produces"])
        return (
            sorted(s["species_entry_ref"] for s in block["consumes"]),
            sorted(s["species_entry_ref"] for s in block["produces"]),
        )

    methane_side = sorted([ref["C"], ref["[OH]"]])
    methyl_side = sorted([ref["[CH3]"], ref["O"]])
    assert sides(rates[1.0e10]) == (methane_side, methyl_side)
    assert sides(rates[2.0e10]) == (methyl_side, methane_side)
    assert sides(rates[3.0e10]) == (methyl_side, methane_side)

    assert [(rates[a]["direction"], rates[a]["reversible"], rates[a]["rate_orientation"]["basis"]) for a in sorted(rates)] == [
        ("forward", False, "entry_as_written"),
        ("reverse", None, "entry_reversed"),
        ("forward", True, "entry_as_written"),
    ]
    assert len({rates[a]["rate_orientation"]["reaction_entry_ref"] for a in rates}) == 3


def test_the_kinetics_lookup_of_one_entry_carries_the_same_block(client, three_rates):
    body = _lookup(client, [CH4, OH], [CH3, H2O])
    summaries = {}
    for item in body["results"]:
        if item["resource_type"] != "reaction_entry":
            continue
        response = client.get("/api/v1/lookup/kinetics", params={"reaction_entry_id": item["summary"]["reaction_entry_id"]})
        assert response.status_code == 200, response.text
        for rate in response.json()["results"]:
            summaries[rate["summary"]["a"]] = (
                item["summary"]["orientation_vs_query"],
                rate["summary"]["direction"],
                rate["summary"]["rate_orientation"]["basis"],
            )
    assert summaries == {
        1.0e10: ("as_queried", "forward", "entry_as_written"),
        2.0e10: ("as_queried", "reverse", "entry_reversed"),
        3.0e10: ("opposite", "forward", "entry_as_written"),
    }


# ---------------------------------------------------------------------------------------------------------------------
# No module builds a kinetics record as a plain dict without the block
# ---------------------------------------------------------------------------------------------------------------------

BACKEND_ROOT = Path(__file__).resolve().parents[2]

#: Modules that write a rate's values into a plain dict and are not a read of a kinetics record.
NOT_A_KINETICS_READ = {
    "app/services/contribution_bundle_export.py": "an upload payload",
    "app/services/kinetics_selection/models.py": "a manifest's recorded input; the manifest states the reactant side",
    "app/services/network_selection/export.py": "a network rate between states, which has no entry direction",
}


def _writes_a_rate_into_a_dict(tree: ast.AST) -> bool:
    """A dict literal, or a ``d["key"] = ...`` store, keyed ``ea_kj_mol`` or keyed both ``direction`` and ``model_kind``."""
    keys: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys |= {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                keys.add(node.slice.value)
    return "ea_kj_mol" in keys or {"direction", "model_kind"} <= keys


def test_the_scan_sees_both_ways_of_writing_a_rate_into_a_dict():
    assert _writes_a_rate_into_a_dict(ast.parse('def f(k):\n    return {"a": k.a, "ea_kj_mol": k.ea_kj_mol}\n'))
    assert _writes_a_rate_into_a_dict(ast.parse('def f(k):\n    s = {}\n    s["ea_kj_mol"] = k.ea_kj_mol\n    return s\n'))
    assert _writes_a_rate_into_a_dict(ast.parse('X = {"direction": 1, "model_kind": 2}\n'))
    assert not _writes_a_rate_into_a_dict(ast.parse('X = {"direction": 1}\nY = row["ea_kj_mol"]\n'))


def test_a_module_that_writes_a_rate_into_a_dict_writes_its_orientation_too():
    without = set()
    for path in sorted((BACKEND_ROOT / "app").rglob("*.py")):
        relative = path.relative_to(BACKEND_ROOT).as_posix()
        if relative.startswith("app/schemas/"):
            continue
        source = path.read_text()
        if _writes_a_rate_into_a_dict(ast.parse(source)) and '"rate_orientation"' not in source:
            without.add(relative)
    assert without == set(NOT_A_KINETICS_READ)
