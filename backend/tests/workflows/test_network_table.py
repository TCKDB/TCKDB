"""A tabulated k(T,P) on a network upload, and the error of each fit measured against it.

Wire tests refuse by exact code and name the field; persistence tests read the stored rows back and compare the
computed error with a value worked out by hand (every fit below has a constant k, so its distance from the table is
the offset the table was built with).
"""

from __future__ import annotations

import math
from copy import deepcopy

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.network_pdep import NetworkKinetics, NetworkKineticsFitError, NetworkKineticsPoint
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.services.scientific_read.network_kinetics import get_network_kinetics
from app.workflows.network_pdep import persist_network_pdep_upload
from tests.workflows.test_network_pdep_upload import _full_payload

NOT_COMPUTED = "network_fit_error_not_computed"
DISAGREES = "network_fit_error_disagrees_with_stated"

_T = (300.0, 600.0, 1000.0, 2000.0)
_P = (0.1, 1.0, 10.0)
_LOG_K = 5.0
_OFFSET = 0.2


def _observable(order: int) -> dict:
    return {
        "version": 1,
        "observable": "product_resolved_coefficient",
        "coefficient_basis": "kernel",
        "reaction_order": order,
        "degeneracy_applied": True,
    }


def _declare(fit: dict, *, det: str | None, rep: str, order: int, origin: str = "solver_output") -> dict:
    if det is not None:
        fit["determination"] = {"key": det, "representation_role": "complete", "observable": _observable(order)}
        fit["representation"] = {"version": 1, "key": rep, "fit_origin": origin}
    return fit


def _points(temperatures=_T, pressures=_P, log_k: float = _LOG_K + _OFFSET) -> list[dict]:
    return [{"temperature_k": t, "pressure_bar": p, "rate_value": 10**log_k} for t in temperatures for p in pressures]


def _table(*, det: str | None = "d_assoc", rep: str = "table", points=None, units: str | None = "cm3_mol_s") -> dict:
    fit = {
        "channel_key": "association_path",
        "model_kind": "tabulated",
        "tabulated": {"points": _points() if points is None else points},
    }
    if units is not None:
        fit["rate_units"] = units
    return _declare(fit, det=det, rep=rep, order=2)


def _flat_chebyshev(*, rep: str = "cheb", units: str = "cm3_mol_s", det: str = "d_assoc") -> dict:
    """k = 10**5 at every (T, P) inside 300-2000 K and 0.01-100 bar."""
    fit = {
        "channel_key": "association_path",
        "model_kind": "chebyshev",
        "chebyshev": {"n_temperature": 1, "n_pressure": 1, "coefficients": [[_LOG_K]]},
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
        "pmin_bar": 0.01,
        "pmax_bar": 100.0,
        "rate_units": units,
        "stores_log10_k": True,
    }
    return _declare(fit, det=det, rep=rep, order=2)


def _flat_plog(*, rep: str = "plog", det: str = "d_assoc") -> dict:
    """k = 10**5 at every temperature, between 1 and 10 bar."""
    fit = {
        "channel_key": "association_path",
        "model_kind": "plog",
        "plog": {
            "entries": [
                {"pressure_bar": p, "a": 10**_LOG_K, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 0.0}
                for p in (1.0, 10.0)
            ]
        },
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
        "rate_units": "cm3_mol_s",
    }
    return _declare(fit, det=det, rep=rep, order=2)


def _payload(*fits: dict) -> dict:
    payload = _full_payload(include_solve=True)
    payload["solve"]["channel_kinetics"] = list(fits)
    return payload


def _refusal(payload: dict) -> tuple[str, str, str]:
    """``(code, field, message)`` of the one coded refusal a payload must raise."""
    with pytest.raises(ValidationError) as caught:
        NetworkPDepUploadRequest(**payload)
    error = caught.value.errors()[0]["ctx"]["error"]
    return error.code, error.context["field"], str(error)


def _persist(db_conn, payload: dict) -> tuple[list[UploadWarning], list[NetworkKinetics], Session]:
    session = Session(db_conn)
    sink: list[UploadWarning] = []
    persist_network_pdep_upload(session, NetworkPDepUploadRequest(**payload), warnings=sink)
    session.flush()
    rows = session.scalars(select(NetworkKinetics).order_by(NetworkKinetics.id)).all()
    return sink, list(rows), session


def _errors(session: Session) -> dict[str, NetworkKineticsFitError]:
    """Stored fit errors keyed by the model kind of the fit they describe."""
    out = {}
    for row in session.scalars(select(NetworkKineticsFitError)):
        fit = session.get(NetworkKinetics, row.fit_kinetics_id)
        out[fit.model_kind.value] = row
    return out


# ---------------------------------------------------------------------------
# Wire contract
# ---------------------------------------------------------------------------


def test_a_table_alone_is_accepted() -> None:
    request = NetworkPDepUploadRequest(**_payload(_table(det=None)))
    (fit,) = request.solve.channel_kinetics
    assert fit.model_kind.value == "tabulated" and len(fit.tabulated.points) == len(_T) * len(_P)


def test_a_table_alone_in_a_determination_is_accepted() -> None:
    request = NetworkPDepUploadRequest(**_payload(_table()))
    assert request.solve.channel_kinetics[0].determination.key == "d_assoc"


def test_a_table_and_its_fits_are_representations_of_one_determination() -> None:
    request = NetworkPDepUploadRequest(**_payload(_table(), _flat_chebyshev(), _flat_plog()))
    assert [f.model_kind.value for f in request.solve.channel_kinetics] == ["tabulated", "chebyshev", "plog"]


@pytest.mark.parametrize("bad", [0.0, -1.0, math.nan, math.inf])
def test_a_rate_that_is_not_positive_and_finite_is_refused(bad: float) -> None:
    points = _points()
    points[3]["rate_value"] = bad
    code, field, message = _refusal(_payload(_table(points=points)))
    assert code == "network_table_point_not_positive_finite"
    assert field == "solve.channel_kinetics[0].tabulated.points[3]"
    assert "rate_value" in message


@pytest.mark.parametrize(("name", "bad"), [("temperature_k", 0.0), ("pressure_bar", -2.0), ("pressure_bar", math.nan)])
def test_a_temperature_or_pressure_that_is_not_positive_and_finite_is_refused(name: str, bad: float) -> None:
    points = _points()
    points[0][name] = bad
    code, field, message = _refusal(_payload(_table(points=points)))
    assert code == "network_table_point_not_positive_finite"
    assert field == "solve.channel_kinetics[0].tabulated.points[0]"
    assert name in message


@pytest.mark.parametrize(
    ("bounds", "index"),
    [
        ({"tmin_k": 500.0}, 0),
        ({"tmax_k": 900.0}, 6),
        ({"pmin_bar": 0.5}, 0),
        ({"pmax_bar": 5.0}, 2),
    ],
)
def test_a_point_outside_the_range_the_table_states_is_refused(bounds: dict, index: int) -> None:
    table = _table()
    table.update(bounds)
    code, field, _ = _refusal(_payload(table))
    assert code == "network_table_point_outside_stated_range"
    assert field == f"solve.channel_kinetics[0].tabulated.points[{index}]"


def test_a_table_whose_points_all_lie_inside_its_stated_range_is_accepted() -> None:
    table = _table()
    table.update({"tmin_k": 300.0, "tmax_k": 2000.0, "pmin_bar": 0.1, "pmax_bar": 10.0})
    NetworkPDepUploadRequest(**_payload(table))


def test_a_repeated_temperature_and_pressure_is_refused() -> None:
    points = _points()
    points.append(dict(points[2]))
    code, field, _ = _refusal(_payload(_table(points=points)))
    assert code == "network_table_point_duplicate"
    assert field == f"solve.channel_kinetics[0].tabulated.points[{len(points) - 1}]"


def test_a_table_without_rate_units_is_refused() -> None:
    code, field, _ = _refusal(_payload(_table(units=None)))
    assert code == "network_table_rate_units_missing"
    assert field == "solve.channel_kinetics[0].rate_units"


def test_rate_units_of_another_order_than_the_channels_source_are_refused() -> None:
    code, field, message = _refusal(_payload(_table(det=None, units="per_s")))
    assert code == "network_table_rate_units_contradict_order"
    assert field == "solve.channel_kinetics[0].rate_units"
    assert "order 2" in message


def test_rate_units_of_another_order_are_refused_inside_a_determination_too() -> None:
    code, field, _ = _refusal(_payload(_table(units="per_s")))
    assert code == "network_table_rate_units_contradict_order"
    assert field == "solve.channel_kinetics[0].rate_units"


def test_a_table_cannot_state_axes_that_are_not_bar_and_kelvin() -> None:
    fit = _table()
    fit["pressure_units"] = "atm"
    code, field, _ = _refusal(_payload(fit))
    assert code == "network_table_axis_units_not_bar_kelvin"
    assert field == "solve.channel_kinetics[0].pressure_units"


def test_a_table_is_not_a_refit() -> None:
    payload = _payload(_table())
    payload["solve"]["channel_kinetics"][0]["representation"]["fit_origin"] = "refit"
    code, field, _ = _refusal(payload)
    assert code == "network_table_origin_refit"
    assert field == "solve.channel_kinetics[0].representation"


def test_the_tabulated_block_goes_with_the_tabulated_kind_and_no_other() -> None:
    missing = _table()
    del missing["tabulated"]
    with pytest.raises(ValidationError, match="tabulated"):
        NetworkPDepUploadRequest(**_payload(missing))
    stray = _flat_plog()
    stray["tabulated"] = {"points": _points()}
    with pytest.raises(ValidationError, match="tabulated"):
        NetworkPDepUploadRequest(**_payload(stray))
    with pytest.raises(ValidationError):
        NetworkPDepUploadRequest(**_payload(_table(points=[])))


def test_a_refusal_never_carries_a_depositor_key() -> None:
    points = _points()
    points[0]["rate_value"] = -1.0
    _, _, message = _refusal(_payload(_table(points=points, rep="my_private_key")))
    assert "my_private_key" not in message and "association_path" not in message


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_a_table_is_stored_point_by_point_and_reads_back(db_conn) -> None:
    sink, rows, session = _persist(db_conn, _payload(_table()))
    (table,) = rows
    assert table.model_kind.value == "tabulated"
    assert table.rate_units.value == "cm3_mol_s"
    assert (table.pressure_units.value, table.temperature_units.value) == ("bar", "kelvin")
    stored = session.scalars(
        select(NetworkKineticsPoint).where(NetworkKineticsPoint.network_kinetics_id == table.id)
    ).all()
    assert len(stored) == len(_T) * len(_P)
    assert {(p.temperature_k, p.pressure_bar) for p in stored} == {(t, p) for t in _T for p in _P}
    assert all(p.rate_value == pytest.approx(10 ** (_LOG_K + _OFFSET)) for p in stored)
    read = get_network_kinetics(session, network_kinetics_handle=str(table.id), include=["points"]).record
    assert read.points is not None and len(read.points) == len(stored)
    assert read.network_kinetics.point_count == len(stored)
    assert read.fit_errors == []
    assert not [w for w in sink if w.code in {NOT_COMPUTED, DISAGREES}]
    assert session.scalars(select(NetworkKineticsFitError)).all() == []


def test_the_error_of_each_fit_against_the_table_is_computed_and_stored(db_conn) -> None:
    sink, rows, session = _persist(db_conn, _payload(_table(), _flat_chebyshev(), _flat_plog()))
    errors = _errors(session)
    assert set(errors) == {"chebyshev", "plog"}
    cheb, plog = errors["chebyshev"], errors["plog"]
    for row in (cheb, plog):
        assert row.max_log10_error == pytest.approx(_OFFSET)
        assert row.rms_log10_error == pytest.approx(_OFFSET)
        assert row.max_relative_error == pytest.approx(1 - 10**-_OFFSET)
    # The Chebyshev fit holds over every table point; the PLOG fit only between its own 1 and 10 bar anchors.
    assert (cheb.points_used, cheb.points_outside_range) == (12, 0)
    assert (plog.points_used, plog.points_outside_range) == (8, 4)
    table = next(r for r in rows if r.model_kind.value == "tabulated")
    assert cheb.table_kinetics_id == plog.table_kinetics_id == table.id
    assert not [w for w in sink if w.code in {NOT_COMPUTED, DISAGREES}]


def test_points_outside_a_fits_declared_range_do_not_enter_its_error(db_conn) -> None:
    far = [{"temperature_k": 100.0, "pressure_bar": p, "rate_value": 1.0} for p in (0.1, 1.0, 10.0)]
    far += [{"temperature_k": 5000.0, "pressure_bar": 1.0, "rate_value": 1.0}]
    _, _, session = _persist(db_conn, _payload(_table(points=_points() + far), _flat_chebyshev()))
    row = _errors(session)["chebyshev"]
    assert (row.points_used, row.points_outside_range) == (12, 4)
    assert row.max_log10_error == pytest.approx(_OFFSET)


def test_a_table_in_other_units_is_compared_in_the_fits_own(db_conn) -> None:
    avogadro = 6.02214076e23
    table = _table(units="cm3_molecule_s", points=_points(log_k=_LOG_K))
    for point in table["tabulated"]["points"]:
        point["rate_value"] = 10**_LOG_K / avogadro
    _, _, session = _persist(db_conn, _payload(table, _flat_chebyshev()))
    assert _errors(session)["chebyshev"].max_log10_error == pytest.approx(0.0, abs=1e-9)


def test_a_fit_and_a_table_of_different_determinations_are_not_compared(db_conn) -> None:
    other = _flat_chebyshev(det="d_other", rep="cheb")
    _, _, session = _persist(db_conn, _payload(_table(), other))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []


def test_fits_without_a_table_have_no_error_and_no_warning(db_conn) -> None:
    sink, _, session = _persist(db_conn, _payload(_flat_chebyshev(), _flat_plog()))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    assert not [w for w in sink if w.code in {NOT_COMPUTED, DISAGREES}]


def test_too_few_points_in_range_is_a_warning_and_no_error(db_conn) -> None:
    sparse = _points(temperatures=(300.0, 600.0), pressures=(0.1, 1.0))  # four points
    sink, rows, session = _persist(db_conn, _payload(_table(points=sparse), _flat_chebyshev()))
    assert len(rows) == 2
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "too_few_points"
    assert warning.context["points_in_range"] == 4
    assert warning.context["minimum"] == 6
    assert warning.field == "solve.channel_kinetics[1]"
    assert "my_private" not in warning.message


def test_a_fit_in_unusable_axis_units_is_a_warning_and_no_error(db_conn) -> None:
    fit = _flat_chebyshev()
    fit["pressure_units"] = "atm"
    sink, _, session = _persist(db_conn, _payload(_table(), fit))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "axis_units_not_bar_kelvin"


def test_a_fit_without_rate_units_is_a_warning_and_no_error(db_conn) -> None:
    fit = _flat_chebyshev()
    del fit["rate_units"]
    sink, _, session = _persist(db_conn, _payload(_table(), fit))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "rate_units_unusable"


@pytest.mark.parametrize("role", ["additive_component", "overlapping_contribution"])
def test_a_fit_that_is_not_a_complete_representation_is_not_measured_against_the_table(db_conn, role: str) -> None:
    fit = _flat_chebyshev()
    fit["determination"]["representation_role"] = role
    sink, _, session = _persist(db_conn, _payload(_table(), fit, _flat_plog()))
    assert set(_errors(session)) == {"plog"}
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "not_a_complete_representation"
    assert warning.field == "solve.channel_kinetics[1]"


def test_a_table_that_is_not_a_complete_representation_is_not_compared_with_any_fit(db_conn) -> None:
    table = _table()
    table["determination"]["representation_role"] = "additive_component"
    sink, _, session = _persist(db_conn, _payload(table, _flat_chebyshev()))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "not_a_complete_representation"


def test_a_plog_fit_without_a_stated_temperature_range_is_not_measured(db_conn) -> None:
    plog = _flat_plog()
    del plog["tmin_k"], plog["tmax_k"]
    sink, _, session = _persist(db_conn, _payload(_table(), plog))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    (warning,) = [w for w in sink if w.code == NOT_COMPUTED]
    assert warning.context["reason"] == "temperature_validity_not_declared"


def test_a_plog_fit_with_one_temperature_bound_is_not_measured(db_conn) -> None:
    plog = _flat_plog()
    del plog["tmax_k"]
    sink, _, session = _persist(db_conn, _payload(_table(), plog))
    assert session.scalars(select(NetworkKineticsFitError)).all() == []
    assert [w.context["reason"] for w in sink if w.code == NOT_COMPUTED] == ["temperature_validity_not_declared"]


def _stated(metric: str, value: float, **extra) -> dict:
    return {
        "version": 1,
        "entries": [
            {
                "kind": "representation_validation",
                "metric": metric,
                "value": value,
                "domain": {
                    "temperature_min_k": 300.0,
                    "temperature_max_k": 2000.0,
                    "pressure_min_bar": 0.01,
                    "pressure_max_bar": 100.0,
                },
                "reference_dataset": "the solver table",
                "channel_keys": ["association_path"],
                **extra,
            }
        ],
    }


def test_a_stated_error_that_disagrees_is_kept_and_warned_about(db_conn) -> None:
    payload = _payload(_table(), _flat_chebyshev())
    payload["solve"]["validation"] = _stated("max_log10_error", 0.01)
    sink, _, session = _persist(db_conn, payload)
    (warning,) = [w for w in sink if w.code == DISAGREES]
    assert warning.context["metric"] == "max_log10_error"
    assert warning.context["stated"] == 0.01
    assert warning.context["computed"] == pytest.approx(_OFFSET)
    assert warning.field == "solve.validation.entries[0]"
    from app.db.models.network_pdep import NetworkSolve

    stored = session.scalars(select(NetworkSolve)).one().validation_declaration
    assert stored["entries"][0]["value"] == 0.01  # as stated, never replaced
    assert _errors(session)["chebyshev"].max_log10_error == pytest.approx(_OFFSET)


def test_a_stated_error_within_the_tolerance_is_not_warned_about(db_conn) -> None:
    payload = _payload(_table(), _flat_chebyshev())
    payload["solve"]["validation"] = _stated("max_log10_error", _OFFSET + 0.04)
    sink, _, _ = _persist(db_conn, payload)
    assert not [w for w in sink if w.code == DISAGREES]


def test_a_stated_error_matching_any_fit_of_the_channel_is_not_warned_about(db_conn) -> None:
    far_plog = _flat_plog()
    for entry in far_plog["plog"]["entries"]:
        entry["a"] = 10 ** (_LOG_K + 1.0)  # 0.8 below the table
    payload = _payload(_table(), _flat_chebyshev(), far_plog)
    payload["solve"]["validation"] = _stated("max_log10_error", _OFFSET)  # the Chebyshev fit's error
    sink, _, _ = _persist(db_conn, payload)
    assert not [w for w in sink if w.code == DISAGREES]


def test_a_stated_error_with_nothing_computed_to_compare_is_silent(db_conn) -> None:
    payload = _payload(_flat_chebyshev())
    payload["solve"]["validation"] = _stated("max_log10_error", 9.0)
    sink, _, _ = _persist(db_conn, payload)
    assert not [w for w in sink if w.code == DISAGREES]


def test_other_evidence_is_never_compared_with_a_fit_error(db_conn) -> None:
    payload = _payload(_table(), _flat_chebyshev())
    payload["solve"]["validation"] = _stated("max_log10_error", 9.0)
    payload["solve"]["validation"]["entries"][0]["kind"] = "physical_validation"
    sink, _, _ = _persist(db_conn, payload)
    assert not [w for w in sink if w.code == DISAGREES]


def test_the_payload_is_not_changed_by_persisting_it(db_conn) -> None:
    payload = _payload(_table(), _flat_chebyshev(), _flat_plog())
    before = deepcopy(payload)
    _persist(db_conn, payload)
    assert payload == before


def test_deleting_the_solve_removes_the_table_its_points_and_the_stored_errors(db_conn) -> None:
    from app.db.models.app_user import AppUser
    from app.db.models.common import AppUserRole, SubmissionRecordType
    from app.db.models.network_pdep import NetworkSolve
    from app.services.record_deletion import delete_scientific_record

    _, _, session = _persist(db_conn, _payload(_table(), _flat_chebyshev(), _flat_plog()))
    solve = session.scalars(select(NetworkSolve)).one()
    admin = AppUser(username="fit-error-admin", role=AppUserRole.admin)
    session.add(admin)
    session.flush()

    delete_scientific_record(
        session,
        record_type=SubmissionRecordType.network_solve,
        public_ref=solve.public_ref,
        reason="removing a test deposit",
        actor=admin,
    )

    for model in (NetworkKinetics, NetworkKineticsPoint, NetworkKineticsFitError):
        assert session.scalars(select(model)).all() == []


def test_a_table_does_not_take_the_chebyshev_log_convention() -> None:
    table = _table()
    table["stores_log10_k"] = True
    with pytest.raises(ValidationError, match="stores_log10_k must be omitted"):
        NetworkPDepUploadRequest(**_payload(table))
