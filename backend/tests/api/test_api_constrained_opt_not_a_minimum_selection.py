"""A constrained optimisation is not a minimum, so structure selection does not credit it as one.

Shaped like ``test_api_constrained_opt_not_stationary``: ``CH3 + H -> CH4`` with the adduct carrying one real minimum
and a path point whose optimisation froze the forming C-H bond. Each conformer states a basin whose energy is its own
optimisation, evaluated at that optimisation's output, with a frequency of zero imaginary modes on the same geometry.
A validated-minimum selection must keep the claim of the unconstrained minimum and refuse it to the path point.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.api.test_api_barrierless_kinetics import _LOT, _SOFTWARE, _post
from tests.api.test_api_constrained_opt_not_stationary import _path_bundle

_CODE = "constrained_optimization_is_not_a_minimum"
_WTR = {"name": "ARC", "version": "1.1.0"}


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    def fake(content: bytes, sha256: str, **_kwargs) -> str:
        return f"s3://test-bucket/{sha256[:2]}/{sha256}"

    monkeypatch.setattr("app.services.artifact_persistence.store_artifact", fake)


def _basin(opt: str, freq: str) -> dict:
    return {
        "key": f"{opt}-basin",
        "target_kind": "conformer_basin",
        "quantity": "electronic_energy",
        "evaluated_geometry": {"calculation_key": opt},
        "sources": [
            {"role": "geometry_optimization", "calculation_key": opt},
            {"role": "energy", "calculation_key": opt},
            {"role": "curvature", "calculation_key": freq},
        ],
        "workflow_tool_release": _WTR,
    }


def _bundle() -> dict:
    payload = _path_bundle(constrained=True, imaginary_on=())
    adduct = next(sp for sp in payload["species"] if sp["key"] == "ch4")
    conformers = {c["key"]: c for c in adduct["conformers"]}
    for key, opt in (("ch4-conf", "ch4-opt"), ("ch4-conf-pt1", "ch4-opt-pt1")):
        calculation = conformers[key]["calculation"]
        # A converged optimisation with an energy: held back by nothing but its constraint rows.
        calculation["opt_converged"] = True
        calculation["opt_final_energy_hartree"] = -40.5
    adduct["calculations"].append(
        {
            "key": "ch4-freq",
            "type": "freq",
            "geometry_key": "ch4-geom",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "freq_n_imag": 0,
        }
    )
    for calculation in adduct["calculations"]:
        if calculation["key"] == "ch4-pt1":
            calculation["freq_n_imag"] = 0
    conformers["ch4-conf"]["structure_determinations"] = [_basin("ch4-opt", "ch4-freq")]
    conformers["ch4-conf-pt1"]["structure_determinations"] = [_basin("ch4-opt-pt1", "ch4-pt1")]
    return payload


def _constrained_determination_ref(db_session) -> str:
    """The public ref of the determination whose energy source is the optimisation that froze a coordinate."""
    return db_session.execute(
        text(
            "SELECT d.public_ref FROM structure_determination d "
            "JOIN structure_determination_source s ON s.determination_id = d.id AND s.role = 'energy' "
            "JOIN calculation_constraint k ON k.calculation_id = s.calculation_id"
        )
    ).scalar_one()


def test_a_path_point_basin_on_a_constrained_opt_is_not_a_minimum_and_the_minimum_keeps_its_claim(
    client, db_session
) -> None:
    _post(client, _bundle())
    entry_ref = db_session.execute(
        text("SELECT e.public_ref FROM species_entry e JOIN species s ON s.id = e.species_id WHERE s.smiles = 'C'")
    ).scalar_one()
    path_point = _constrained_determination_ref(db_session)

    response = client.post(f"/api/v1/scientific/species-entries/{entry_ref}/conformers/select", json={})
    assert response.status_code == 200, response.text[:2000]
    units = {u["unit_ref"]: u for u in response.json()["units"]}
    assert len(units) == 2 and path_point in units

    blocked = units[path_point]
    assert blocked["blocking"] == [_CODE] and blocked["eligible"] is False
    (minimum,) = (u for ref, u in units.items() if ref != path_point)
    assert minimum["blocking"] == [] and minimum["eligible"] is True
    assert minimum["claim"]["claim"] == "local_minimum" and minimum["claim"]["supported"] is True
