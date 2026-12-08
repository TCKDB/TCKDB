"""A deposited table and the computed error of its fits, through the upload and read routes."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api.deps import get_write_db
from app.db.models.network import Network
from app.db.models.network_pdep import NetworkKinetics
from tests.workflows.test_network_table import (
    _OFFSET,
    _flat_chebyshev,
    _flat_plog,
    _payload,
    _points,
    _table,
)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

URL = "/api/v1/uploads/networks/pdep"


@pytest.fixture(autouse=True)
def _write_dependency_rolls_back_a_refused_request(client, db_session):
    def write_db():
        savepoint = db_session.begin_nested()
        try:
            yield db_session
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

    client.app.dependency_overrides[get_write_db] = write_db
    yield
    client.app.dependency_overrides.pop(get_write_db, None)


def _refs(session) -> dict[str, str]:
    return {row.model_kind.value: row.public_ref for row in session.scalars(select(NetworkKinetics))}


def _upload(client, *fits: dict) -> dict:
    response = client.post(URL, json=_payload(*fits))
    assert response.status_code == 201, response.text[:1500]
    return response.json()


def _read(client, ref: str, **params) -> dict:
    response = client.get(f"/api/v1/scientific/network-kinetics/{ref}", params=params)
    assert response.status_code == 200, response.text[:1500]
    return response.json()["record"]


def test_a_fit_reads_back_with_its_computed_error_marked_as_tckdbs(client, db_session) -> None:
    _upload(client, _table(), _flat_chebyshev(), _flat_plog())
    refs = _refs(db_session)

    (error,) = _read(client, refs["chebyshev"])["fit_errors"]
    assert error["origin"] == "computed_by_tckdb"
    assert error["table_representation_key"] == "table"
    assert (error["points_used"], error["points_outside_range"]) == (12, 0)
    metrics = {m["metric"]: m["value"] for m in error["metrics"]}
    assert set(metrics) == {"max_log10_error", "rms_log10_error", "max_relative_error"}
    assert metrics["max_log10_error"] == pytest.approx(_OFFSET)
    assert metrics["rms_log10_error"] == pytest.approx(_OFFSET)

    (plog_error,) = _read(client, refs["plog"])["fit_errors"]
    assert (plog_error["points_used"], plog_error["points_outside_range"]) == (8, 4)


def test_the_table_reads_back_with_its_points_and_no_error_of_its_own(client, db_session) -> None:
    _upload(client, _table(), _flat_chebyshev())
    record = _read(client, _refs(db_session)["tabulated"], include="points")
    assert record["network_kinetics"]["model_kind"] == "tabulated"
    assert record["network_kinetics"]["rate_units"] == "cm3_mol_s"
    assert record["network_kinetics"]["point_count"] == len(_points())
    assert len(record["points"]) == len(_points())
    assert record["fit_errors"] == []


def test_a_fit_that_was_not_measured_reads_with_no_error(client, db_session) -> None:
    body = _upload(client, _table(points=_points(temperatures=(300.0, 600.0), pressures=(0.1, 1.0))), _flat_chebyshev())
    assert [w["code"] for w in body["warnings"] if w["code"].startswith("network_fit_error")] == [
        "network_fit_error_not_computed"
    ]
    assert _read(client, _refs(db_session)["chebyshev"])["fit_errors"] == []


def test_the_warning_for_a_stated_error_that_disagrees_carries_tckdbs_own_sentence(client) -> None:
    payload = _payload(_table(), _flat_chebyshev())
    payload["solve"]["validation"] = {
        "version": 1,
        "entries": [
            {
                "kind": "representation_validation",
                "metric": "rms_log10_error",
                "value": 0.9,
                "domain": {
                    "temperature_min_k": 300.0,
                    "temperature_max_k": 2000.0,
                    "pressure_min_bar": 0.01,
                    "pressure_max_bar": 100.0,
                },
                "reference_dataset": "my private dataset name",
                "channel_keys": ["association_path"],
            }
        ],
    }
    response = client.post(URL, json=payload)
    assert response.status_code == 201, response.text[:1500]
    (warning,) = [w for w in response.json()["warnings"] if w["code"] == "network_fit_error_disagrees_with_stated"]
    assert "my private dataset name" not in warning["message"]
    assert "rms_log10_error" in warning["message"]


def test_a_malformed_table_is_a_coded_422_naming_its_point(client, db_session) -> None:
    points = _points()
    points[4]["rate_value"] = -3.0
    before = len(db_session.scalars(select(Network)).all())
    response = client.post(URL, json=_payload(_table(points=points)))
    assert response.status_code == 422, response.text[:1500]
    body = response.json()
    assert body["code"] == "network_table_point_not_positive_finite"
    assert body["context"]["field"] == "solve.channel_kinetics[0].tabulated.points[4]"
    assert len(db_session.scalars(select(Network)).all()) == before


def _duplicate_point(fit: dict) -> dict:
    fit["tabulated"]["points"].append(dict(fit["tabulated"]["points"][0]))
    return fit


def _outside_own_range(fit: dict) -> dict:
    fit["tmin_k"], fit["tmax_k"] = 500.0, 2000.0
    return fit


def _atm(fit: dict) -> dict:
    fit["pressure_units"] = "atm"
    return fit


def _refit(fit: dict) -> dict:
    fit["representation"]["fit_origin"] = "refit"
    return fit


@pytest.mark.parametrize(
    ("code", "fit", "field"),
    [
        ("network_table_point_duplicate", _duplicate_point(_table()), "solve.channel_kinetics[0].tabulated.points[12]"),
        (
            "network_table_point_outside_stated_range",
            _outside_own_range(_table()),
            "solve.channel_kinetics[0].tabulated.points[0]",
        ),
        ("network_table_rate_units_missing", _table(units=None), "solve.channel_kinetics[0].rate_units"),
        ("network_table_rate_units_contradict_order", _table(units="per_s"), "solve.channel_kinetics[0].rate_units"),
        ("network_table_axis_units_not_bar_kelvin", _atm(_table()), "solve.channel_kinetics[0].pressure_units"),
        ("network_table_origin_refit", _refit(_table()), "solve.channel_kinetics[0].representation"),
    ],
)
def test_each_table_refusal_is_a_coded_422_naming_its_field(client, code: str, fit: dict, field: str) -> None:
    response = client.post(URL, json=_payload(fit))
    assert response.status_code == 422, response.text[:1500]
    body = response.json()
    assert body["code"] == code
    assert body["context"]["field"] == field


def test_a_table_does_not_break_the_network_wide_evaluation_of_its_fits(client, db_session) -> None:
    _upload(client, _table(), _flat_chebyshev(), _flat_plog())
    network = db_session.scalars(select(Network)).one()
    response = client.post(
        f"/api/v1/scientific/networks/{network.public_ref}/kinetics/evaluate",
        json={"temperature_k": [500.0], "pressure_bar": [1.0]},
    )
    assert response.status_code == 200, response.text[:1500]
    kinds = sorted(fit["model_kind"] for fit in response.json()["fits"])
    assert kinds == ["chebyshev", "plog"]
