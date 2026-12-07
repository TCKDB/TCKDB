"""D3 compares rates against thermo only when every participant declares one shared enthalpy reference."""
import json

from app.db.models.common import EnthalpyReferenceKind
from app.services.consistency.kinetics import compare_kinetics
from tests.services.test_advisory_numerical import _reaction

GRID = [300, 700, 1500]


def _evaluations(result):
    rows = [json.loads(f.message) for f in result.findings]
    return [row for row in rows if "temperature_k" in row]


def _compare(kinds, **reaction):
    forward, reverse, mapping = _reaction(**reaction)
    for key, kind in kinds.items():
        mapping[key].enthalpy_reference_kind = kind
    return forward, reverse, mapping, compare_kinetics(forward, reverse, mapping, temperature_grid=GRID)


def _assert_skipped(result, reason):
    rows = _evaluations(result)
    assert len(rows) == len(GRID)
    assert {row["reason"] for row in rows} == {reason}
    assert not any("k_forward" in row or "equilibrium_kc" in row for row in rows)


def test_an_undeclared_participant_is_skipped_as_unrecorded():
    declared = EnthalpyReferenceKind.formation_298k
    *_, result = _compare({1: declared, 2: None})
    _assert_skipped(result, "enthalpy_reference_unrecorded")


def test_no_declared_participant_is_skipped_as_unrecorded():
    *_, result = _compare({1: None, 2: None})
    _assert_skipped(result, "enthalpy_reference_unrecorded")


def test_mixed_declared_bases_are_skipped_as_mixed():
    # Only one reference kind exists; a synthetic string reaches the helper's mixed branch.
    *_, result = _compare({1: EnthalpyReferenceKind.formation_298k, 2: "other_basis"})
    _assert_skipped(result, "enthalpy_reference_mixed")


def test_declared_participants_are_still_compared():
    declared = EnthalpyReferenceKind.formation_298k
    *_, result = _compare({1: declared, 2: declared})
    rows = _evaluations(result)
    assert len(rows) == len(GRID)
    assert all(row["reason"] is None and "k_forward" in row for row in rows)


def test_reference_reason_precedence():
    declared = EnthalpyReferenceKind.formation_298k
    forward, reverse, mapping, _ = _compare({1: declared, 2: None})
    reverse.direction = "forward"
    _assert_skipped(compare_kinetics(forward, reverse, mapping, temperature_grid=GRID), "not_opposite_directions")

    forward, reverse, mapping, _ = _compare({1: declared, 2: None})
    for thermo in mapping.values():
        thermo.reference_pressure_bar = None
    _assert_skipped(
        compare_kinetics(forward, reverse, mapping, temperature_grid=GRID), "enthalpy_reference_unrecorded"
    )


def test_a_participant_without_a_fit_reports_missing_nasa_thermo_before_the_reference():
    declared = EnthalpyReferenceKind.formation_298k
    forward, reverse, mapping, _ = _compare({1: declared, 2: None})
    mapping[2].nasa = None
    mapping[2].nasa9_intervals = []
    mapping[2].wilhoit = None
    _assert_skipped(compare_kinetics(forward, reverse, mapping, temperature_grid=GRID), "missing_nasa_thermo")
