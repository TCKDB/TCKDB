"""``conformer_basin_wide``: a converged optimisation that lands in a basin whose optimised structures are not all
within the matching tolerance of each other is told so, and the warning is stored on its conformer observation.

Butane at 0, 18 and 36 degrees with a 20 degree heavy-atom tolerance: 0 and 36 do not match each other, both match 18.
The basin is kept whole; the warning changes no group, shape, review status or selection.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.db.models.species import ConformerGroup, ConformerObservation
from app.services import conformer_resolution
from tests.services.test_conformer_basin_linkage import _BUTANE, butane

CODE = "conformer_basin_wide"
_CONFORMERS = "/api/v1/uploads/conformers"
_COMPUTED_SPECIES = "/api/v1/uploads/computed-species"
_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LEVEL = {"method": "B3LYP", "basis": "6-31G(d)"}
_ENTRY = {"smiles": _BUTANE, "charge": 0, "multiplicity": 1}


def _xyz(structure) -> str:
    lines = [str(len(structure.atoms)), "butane"]
    lines += [f"{s} {x:.6f} {y:.6f} {z:.6f}" for s, x, y, z in structure.atoms]
    return "\n".join(lines)


def _payload(degrees: float, calc_type: str = "opt") -> dict:
    calculation: dict = {"type": calc_type, "software_release": _SOFTWARE, "level_of_theory": _LEVEL}
    if calc_type == "sp":
        calculation["sp_result"] = {"electronic_energy_hartree": -158.4}
    return {
        "species_entry": dict(_ENTRY),
        "geometry": {"xyz_text": _xyz(butane("s", degrees, calc_type))},
        "calculation": calculation,
    }


def _post(client, degrees: float, calc_type: str = "opt") -> tuple[dict, list[dict]]:
    response = client.post(_CONFORMERS, json=_payload(degrees, calc_type))
    assert response.status_code in (200, 201), response.text[:800]
    body = response.json()
    return body, [w for w in body["warnings"] if w["code"] == CODE]


def _stored(client) -> list[DepositWarning]:
    return list(client._db_session.scalars(select(DepositWarning).where(DepositWarning.code == CODE)).all())


def test_the_deposit_that_makes_a_basin_wide_is_warned_and_the_warning_is_stored_on_its_observation(client) -> None:
    _, first = _post(client, 0.0)
    _, second = _post(client, 18.0)
    assert first == [] and second == [] and _stored(client) == []

    body, (warning,) = _post(client, 36.0)
    assert warning["field"] == "geometry"
    assert warning["context"]["span_deg"] == pytest.approx(36.0, abs=1.0)
    assert warning["context"]["tolerance_heavy_deg"] == 20.0
    assert warning["context"]["tolerance_terminal_h_deg"] == 30.0
    assert warning["context"]["optimised_structures"] == 3
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "20 degrees" in warning["message"] and f"{warning['context']['span_deg']:.1f} degrees" in warning["message"]
    # The sentence is built from these four values alone: no id, nothing the depositor typed.
    assert set(warning["context"]) == {
        "span_deg", "tolerance_heavy_deg", "tolerance_terminal_h_deg", "optimised_structures"
    }

    session = client._db_session
    (stored,) = _stored(client)
    assert stored.record_type is SubmissionRecordType.conformer_observation
    assert stored.record_id == body["id"]
    assert stored.message == warning["message"]

    # Nothing else changed: one group, kept whole, with the stored shape.
    (group,) = session.scalars(select(ConformerGroup)).all()
    assert group.basin_is_clique is False
    assert group.basin_span_deg == pytest.approx(warning["context"]["span_deg"], abs=0.05)
    assert len(session.scalars(select(ConformerObservation)).all()) == 3

    ref = session.get(ConformerObservation, body["id"]).public_ref
    read = client.get(f"/api/v1/scientific/conformer-observations/{ref}")
    assert read.status_code == 200, read.text[:500]
    (record_warnings,) = [r for r in read.json()["record_warnings"] if r["record_ref"] == ref]
    assert [item["code"] for item in record_warnings["items"]] == [CODE]
    assert record_warnings["items"][0]["message"] == warning["message"]


def test_every_later_optimised_deposit_into_the_wide_basin_is_warned(client) -> None:
    for degrees in (0.0, 18.0, 36.0):
        _post(client, degrees)
    body, (warning,) = _post(client, 10.0)
    assert warning["context"]["optimised_structures"] == 4
    assert {w.record_id for w in _stored(client)} >= {body["id"]}
    assert len(_stored(client)) == 2


def test_a_deposit_that_bridges_two_basins_into_a_wide_one_is_warned(client) -> None:
    _, a = _post(client, 0.0)
    _, c = _post(client, 36.0)
    assert a == [] and c == []
    body, (warning,) = _post(client, 18.0)
    assert warning["context"]["span_deg"] == pytest.approx(36.0, abs=1.0)
    (stored,) = _stored(client)
    assert stored.record_id == body["id"]


def test_two_optimised_structures_within_tolerance_are_a_clique_and_earn_nothing(client) -> None:
    _, first = _post(client, 0.0)
    _, second = _post(client, 12.0)
    assert first == [] and second == [] and _stored(client) == []
    (group,) = client._db_session.scalars(select(ConformerGroup)).all()
    assert group.basin_is_clique is True


def test_a_single_point_filed_into_a_wide_basin_earns_nothing(client) -> None:
    for degrees in (0.0, 18.0, 36.0):
        _post(client, degrees)
    before = len(_stored(client))
    body, found = _post(client, 18.0, "sp")
    assert found == []
    assert len(_stored(client)) == before == 1
    session = client._db_session
    (wide,) = session.scalars(select(ConformerGroup).where(ConformerGroup.basin_is_clique.is_(False))).all()
    assert body["conformer_group_id"] == wide.id, "the single point is filed into the wide basin"


def test_the_computed_species_route_warns_per_conformer(client) -> None:
    def conformer(key: str, degrees: float) -> dict:
        return {
            "key": key,
            "geometry": {"xyz_text": _xyz(butane(key, degrees))},
            "primary_calculation": {
                "key": f"{key}_opt",
                "type": "opt",
                "software_release": _SOFTWARE,
                "level_of_theory": _LEVEL,
                "opt_result": {"converged": True, "final_energy_hartree": -158.4},
            },
        }

    payload = {
        "species_entry": dict(_ENTRY),
        "conformers": [conformer("a", 0.0), conformer("b", 18.0), conformer("c", 36.0)],
    }
    response = client.post(_COMPUTED_SPECIES, json=payload)
    assert response.status_code in (200, 201), response.text[:800]
    (warning,) = [w for w in response.json()["warnings"] if w["code"] == CODE]
    assert warning["field"] == "conformers['c'].geometry"
    session = client._db_session
    (stored,) = _stored(client)
    assert stored.record_type is SubmissionRecordType.conformer_observation
    last = session.scalars(select(ConformerObservation.id).order_by(ConformerObservation.id.desc())).first()
    assert stored.record_id == last


def test_the_sentence_falls_back_when_the_context_is_missing() -> None:
    assert "20" not in render_message(CODE, None)
    assert render_message(CODE, {"span_deg": "wide"}) == render_message(CODE, None)


def test_the_warning_is_built_only_for_a_defining_structure_in_a_basin_that_is_not_a_clique() -> None:
    from app.chemistry.basin_linkage import BasinShape
    from app.chemistry.basin_matching import BasinMatchParams

    params = BasinMatchParams.from_scheme_params(dict(conformer_resolution.TORSION_BASIN_PARAMS))
    wide = BasinShape(medoid_key=2, is_clique=False, span_deg=36.04, distance_sums={1: 1.0, 2: 0.5, 3: 1.0})
    clique = BasinShape(medoid_key=1, is_clique=True, span_deg=12.0, distance_sums={1: 0.2, 2: 0.2})
    assert conformer_resolution.wide_basin_warning(clique, params, defining=True, field="geometry") is None
    assert conformer_resolution.wide_basin_warning(wide, params, defining=False, field="geometry") is None
    assert conformer_resolution.wide_basin_warning(None, params, defining=True, field="geometry") is None
    warning = conformer_resolution.wide_basin_warning(wide, params, defining=True, field="geometry")
    assert warning.code == CODE and warning.context["span_deg"] == 36.0


def test_every_workflow_that_settles_a_basin_passes_the_warning_on() -> None:
    """Each caller of ``settle_conformer_basin`` keeps what it returns and appends it to a warning list."""
    import ast
    from pathlib import Path

    workflows = Path(conformer_resolution.__file__).resolve().parents[1] / "workflows"
    callers = 0
    for path in sorted(workflows.glob("*.py")):
        tree = ast.parse(path.read_text())
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "settle_conformer_basin"
        ]
        if not calls:
            continue
        callers += len(calls)
        assigned = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign) and node.value in calls and isinstance(node.targets[0], ast.Name)
        ]
        assert len(assigned) == len(calls), f"{path.name} drops the basin warning"
        for node in assigned:
            assert any(kw.arg == "field" for kw in node.value.keywords), f"{path.name} names no field"
            name = node.targets[0].id
            appended = [
                call
                for call in ast.walk(tree)
                if isinstance(call, ast.Call)
                and getattr(call.func, "attr", None) == "append"
                and any(isinstance(arg, ast.Name) and arg.id == name for arg in call.args)
            ]
            assert appended, f"{path.name} never appends {name}"
    assert callers == 4, f"{callers} callers of settle_conformer_basin: a route was added or removed"
