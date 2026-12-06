"""Scan-coordinate conformance over the real ARC fixture corpus.

Every other test in ``test_scan_coordinate_conformance.py`` builds its own
geometry from a NeRF placement. This file runs the conformance check over the
real ``scan_result`` series committed under
``backend/tests/fixtures/arc_runs/*/tckdb_payloads/**/*.payload.json`` and
under ``backend/tests/fixtures/arc_legacy_relative_scan/``, and asserts the
classification and implied constant the register's own reasoning promises --
not a number chosen to make this pass.

The ``arc_runs`` payloads store the scanned coordinate itself, so every series
conforms. The ``arc_legacy_relative_scan`` payload is one run of an earlier
ARC that stored each point's offset from the scan's start; it is the real-data
evidence of that convention and of what ``dihedral_deg``'s sign did to it.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.db.models.calculation import Calculation
from app.db.models.common import CalculationType
from app.services.scan_coordinate_conformance import (
    CoordinateSeriesConformance,
    PointStatus,
    build_scan_coordinate_conformance_report,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ARC_RUNS_DIR = FIXTURES / "arc_runs"
LEGACY_PAYLOAD = FIXTURES / "arc_legacy_relative_scan" / "scan_1.payload.json"


def _count_scan_results(obj: object) -> int:
    """Recursively count non-empty ``scan_result`` keys anywhere in a payload."""
    count = 0
    if isinstance(obj, dict):
        if obj.get("scan_result"):
            count += 1
        for value in obj.values():
            count += _count_scan_results(value)
    elif isinstance(obj, list):
        for value in obj:
            count += _count_scan_results(value)
    return count


def _discover_scan_payloads() -> list[tuple[str, Path, Path]]:
    """Every ``.payload.json`` under ``arc_runs`` that carries a scan_result."""
    cases: list[tuple[str, Path, Path]] = []
    if not ARC_RUNS_DIR.exists():
        return cases
    for scenario_dir in sorted(p for p in ARC_RUNS_DIR.iterdir() if p.is_dir()):
        payloads_root = scenario_dir / "tckdb_payloads"
        if not payloads_root.exists():
            continue
        for payload_file in sorted(payloads_root.rglob("*.payload.json")):
            data = json.loads(payload_file.read_text())
            if _count_scan_results(data) == 0:
                continue
            meta_file = payload_file.with_name(
                payload_file.name.replace(".payload.json", ".meta.json")
            )
            case_id = f"{scenario_dir.name}/{payload_file.name}"
            cases.append((case_id, payload_file, meta_file))
    return cases


_SCAN_PAYLOAD_CASES = _discover_scan_payloads()


def _normalize_endpoint(endpoint: str) -> str:
    if endpoint.startswith("/api/"):
        return endpoint
    return f"/api/v1{endpoint}"


def _post(client, payload_file: Path, meta_file: Path, label: str) -> None:
    assert meta_file.exists(), f"{label}: missing companion .meta.json"
    meta = json.loads(meta_file.read_text())
    url = _normalize_endpoint(meta["endpoint"])
    response = client.post(url, json=json.loads(payload_file.read_text()))
    assert 200 <= response.status_code < 300, (
        f"{label}: POST {url} returned {response.status_code}, expected 2xx.\n"
        f"response: {response.text[:2000]}"
    )


def _series_of_every_scan(db_session) -> list[tuple[Calculation, CoordinateSeriesConformance]]:
    scan_calculations = db_session.scalars(
        select(Calculation).where(Calculation.type == CalculationType.scan)
    ).all()
    assert scan_calculations, "no scan calculations were persisted by the uploads above"
    return [
        (calc, series)
        for calc in scan_calculations
        for series in build_scan_coordinate_conformance_report(db_session, calc.id)
    ]


def test_the_fixture_corpus_carries_66_scan_series() -> None:
    """Guard the guard. If this drifts, the fixtures changed and every
    number this file asserts needs re-measuring, not trusting."""
    total = sum(
        _count_scan_results(json.loads(payload_file.read_text()))
        for _, payload_file, _ in _SCAN_PAYLOAD_CASES
    )
    assert total == 66, (
        f"expected 66 scan_result blocks across the arc_runs fixtures, found {total}. "
        "The numbers this file asserts below were measured against 66 and need re-deriving."
    )


def test_every_regenerated_arc_scan_series_conforms(client) -> None:
    """The regenerated runs store the scanned coordinate, so no series earns a disagreement."""
    assert _SCAN_PAYLOAD_CASES, "fixture discovery found nothing -- this test would pass vacuously"
    for case_id, payload_file, meta_file in _SCAN_PAYLOAD_CASES:
        _post(client, payload_file, meta_file, case_id)

    series = _series_of_every_scan(client._db_session)
    tally = Counter(s.classification.value for _, s in series)
    assert dict(tally) == {"conforms": 66}, dict(tally)
    for calc, s in series:
        assert s.n_points > 0 and s.n_not_applicable == 0 and s.n_not_checkable == 0, (calc.public_ref, s.coordinate_index)
        assert all(p.status is not PointStatus.deviates for p in s.points), (calc.public_ref, s.coordinate_index)


def test_adr_0020_conformance_over_the_legacy_relative_sweep_run(client) -> None:
    """The legacy fixture's series classify as the relative sweep the register names.

    A relative sweep stores each point's offset from the scan's start, so
    every checkable point is off by the same constant: the negative of the
    series' own ``start_value`` mod 360. With the ``dihedral_deg`` sign bug in
    place the recomputed "expected" dihedral was the negative of the true one
    and none of these classified as that pattern.
    """
    _post(client, LEGACY_PAYLOAD, LEGACY_PAYLOAD.with_name("scan_1.meta.json"), "arc_legacy_relative_scan")

    series = _series_of_every_scan(client._db_session)
    tally = Counter(s.classification.value for _, s in series)
    assert dict(tally) == {"consistent_with_legacy_relative_axis": 5}, dict(tally)
    for calc, s in series:
        assert s.implied_constant is not None and abs(s.implied_constant) >= 1.0, (calc.public_ref, s.implied_constant)
        assert all(p.status is PointStatus.deviates for p in s.points), (calc.public_ref, s.coordinate_index)
