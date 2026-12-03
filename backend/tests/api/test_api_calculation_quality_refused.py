"""An upload that still sends the removed calculation ``quality`` field is refused, on every contract that held it."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db.models.calculation import Calculation
from tests.api.test_api_applied_correction_reuse import _computed_species_payload
from tests.api.test_api_frequency_list_completeness import _CH5_SPECTRUM, _transition_state_payload
from tests.api.test_api_transport_upload import _transport_payload
from tests.workflows.test_computed_reaction_upload import _payload_with_ts_irc
from tests.workflows.test_network_pdep_upload import _parallel_path_payload

_H = {"smiles": "[H]", "charge": 0, "multiplicity": 2}
_BUNDLE_EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "bundles" / "thermo-bundle.json"


def _sp() -> dict:
    return {
        "type": "sp",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
        "sp_result": {"electronic_energy_hartree": -0.5},
        "output_geometries": [{"geometry": {"xyz_text": "1\nH\nH 0.0 0.0 0.0"}, "role": "final"}],
    }


def _sources() -> dict:
    return {
        "calculations": [{"key": "sp0", "calculation": _sp()}],
        "source_calculations": [{"calculation_key": "sp0", "role": "sp"}],
    }


def _conformer() -> dict:
    return {"species_entry": _H, "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"}, "calculation": _sp(), "label": "q"}


def _thermo() -> dict:
    return {
        "enthalpy_reference_kind": "formation_298k",
        "species_entry": _H,
        "scientific_origin": "computed",
        "h298_kj_mol": 218.0,
        **_sources(),
        "thermodynamic_target": {"kind": "equilibrium_ensemble"},
    }


def _statmech() -> dict:
    return {
        "species_entry": _H,
        "scientific_origin": "computed",
        "statmech_treatment": "rrho",
        "external_symmetry": 1,
        **_sources(),
    }


def _transport() -> dict:
    return _transport_payload(
        calculations=[{"key": "sp0", "calculation": _sp()}],
        source_calculations=[{"calculation_key": "sp0", "role": "full_transport"}],
    )


def _bundle() -> dict:
    bundle = json.loads(_BUNDLE_EXAMPLE.read_text())
    bundle["records"]["thermo_uploads"] = [_thermo()]
    return bundle


#: Every upload contract whose calculation object held ``quality``: (route, a payload the route accepts).
CONTRACTS: dict[str, tuple[str, Callable[[], dict]]] = {
    "computed_reaction": ("/api/v1/uploads/computed-reaction", _payload_with_ts_irc),
    "computed_species": ("/api/v1/uploads/computed-species", _computed_species_payload),
    "conformer": ("/api/v1/uploads/conformers", _conformer),
    "contribution_bundle": ("/api/v1/bundles/submit", _bundle),
    "network_pdep": ("/api/v1/uploads/networks/pdep", _parallel_path_payload),
    "statmech": ("/api/v1/uploads/statmech", _statmech),
    "thermo": ("/api/v1/uploads/thermo", _thermo),
    "transition_state": (
        "/api/v1/uploads/transition-states",
        lambda: _transition_state_payload(_CH5_SPECTRUM, label="q"),
    ),
    "transport": ("/api/v1/uploads/transport", _transport),
}


def _calculations(node) -> list[dict]:
    """Every calculation object in a payload: a dict that states a type and a software release."""
    found = []
    if isinstance(node, dict):
        if "type" in node and "software_release" in node:
            found.append(node)
        for value in node.values():
            found.extend(_calculations(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_calculations(value))
    return found


def _stored(client) -> int:
    return client._db_session.scalar(select(func.count()).select_from(Calculation))


def test_the_contract_table_names_nine_contracts():
    assert len(CONTRACTS) == 9


@pytest.mark.parametrize("name", sorted(CONTRACTS))
def test_the_payload_is_accepted_without_the_field(client, name):
    url, build = CONTRACTS[name]
    payload = build()
    assert _calculations(payload), "the payload holds no calculation: the refusal below would test nothing"
    resp = client.post(url, json=payload)
    assert resp.status_code == 201, resp.text
    assert _stored(client) >= 1


@pytest.mark.parametrize("name", sorted(CONTRACTS))
def test_each_calculation_that_sends_quality_is_refused_and_stores_nothing(client, name):
    url, build = CONTRACTS[name]
    clean = build()
    for index in range(len(_calculations(clean))):
        payload = copy.deepcopy(clean)
        _calculations(payload)[index]["quality"] = "raw"
        resp = client.post(url, json=payload)
        assert resp.status_code == 422, (index, resp.text)
        errors = [e for e in resp.json()["detail"] if e["loc"][-1] == "quality"]
        assert errors and all(e["type"] == "extra_forbidden" for e in errors), (index, resp.text)
    assert _stored(client) == 0
