"""End-to-end upload tests against real ARC-generated payloads.

Each scenario directory under ``backend/tests/fixtures/arc_runs/`` carries
the minimal upstream artifacts from a real ARC run:

    arc_runs/<scenario>/
        output.yml          ARC's scientific summary (reference only)
        input.yml           ARC project config (reference only)
        tckdb_payloads/
            <kind>/<name>.payload.json   what we POST
            <kind>/<name>.meta.json      endpoint, and the producer's warnings

The payloads are unedited ``tckdb-arc-upload --offline`` output (see
``MANIFEST.yml``); the meta files record no server response, so the counts a
response must carry are read from the payload itself.

Tests POST every ``.payload.json`` under ``tckdb_payloads/`` to the endpoint
recorded in its sibling ``.meta.json``. Genuine ARC data must always upsert
cleanly: when the upload schema evolves and a fixture starts failing, that
failure is the signal to regenerate the fixtures from the original ARC run
directories (kept outside the repo). Refusal of a componentless
transition-state ``bac_total`` is covered by
``test_api_bac_total_requires_components.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

ARC_RUNS_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "arc_runs"


def _discover_payloads() -> list[tuple[str, Path, Path]]:
    cases: list[tuple[str, Path, Path]] = []
    if not ARC_RUNS_DIR.exists():
        return cases
    for scenario_dir in sorted(p for p in ARC_RUNS_DIR.iterdir() if p.is_dir()):
        payloads_root = scenario_dir / "tckdb_payloads"
        if not payloads_root.exists():
            continue
        for payload_file in sorted(payloads_root.rglob("*.payload.json")):
            meta_file = payload_file.with_name(
                payload_file.name.replace(".payload.json", ".meta.json")
            )
            case_id = f"{scenario_dir.name}/{payload_file.relative_to(payloads_root)}"
            cases.append((case_id, payload_file, meta_file))
    return cases


_PAYLOAD_CASES = _discover_payloads()


def _normalize_endpoint(endpoint: str) -> str:
    if endpoint.startswith("/api/"):
        return endpoint
    return f"/api/v1{endpoint}"


def test_every_manifest_scenario_has_one_payload() -> None:
    manifest = yaml.safe_load((ARC_RUNS_DIR / "MANIFEST.yml").read_text(encoding="utf-8"))
    scenarios = set(manifest["scenarios"])
    assert len(scenarios) == 13
    assert sorted(case_id.partition("/")[0] for case_id, _, _ in _PAYLOAD_CASES) == sorted(scenarios)
    for _, payload_file, meta_file in _PAYLOAD_CASES:
        assert meta_file.exists(), payload_file


@pytest.mark.parametrize(
    "case_id,payload_file,meta_file",
    _PAYLOAD_CASES,
    ids=[c[0] for c in _PAYLOAD_CASES],
)
def test_arc_run_payload_uploads_cleanly(
    case_id: str,
    payload_file: Path,
    meta_file: Path,
    client,
) -> None:
    """A real ARC payload upserts, and the response carries what the payload holds."""
    if not meta_file.exists():
        pytest.fail(f"{case_id}: missing companion .meta.json at {meta_file}")

    with meta_file.open() as fh:
        meta = json.load(fh)
    with payload_file.open() as fh:
        payload = json.load(fh)

    url = _normalize_endpoint(meta["endpoint"])

    resp = client.post(url, json=payload)

    assert 200 <= resp.status_code < 300, (
        f"{case_id}: POST {url} returned {resp.status_code}, expected 2xx.\n"
        f"response: {resp.text[:2000]}"
    )

    body = resp.json()

    # IDs are DB-state-dependent; assert the response shape and the counts
    # the payload fixes.
    species = payload["species"]
    assert body.get("type") == meta["payload_kind"] == "computed_reaction", case_id
    assert body.get("species_count") == len(species), case_id
    assert len(body["species_entry_ids"]) == len(species), case_id
    assert len(body["thermo_ids"]) == sum(1 for s in species if s.get("thermo")), case_id
    assert len(body["kinetics_ids"]) == len(payload["kinetics"]) >= 1, case_id


def test_neb_1_deposits_its_orca_neb_path_search(client, db_session) -> None:
    """The ORCA NEB run's TS guess is stored with its path-search record and points."""
    from sqlalchemy import func, select

    from app.db.models.calculation import (
        CalculationPathSearchPoint,
        CalculationPathSearchResult,
    )
    from app.db.models.common import PathSearchMethod

    (payload_file,) = (ARC_RUNS_DIR / "neb_1" / "tckdb_payloads").rglob("*.payload.json")
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    sent = payload["transition_state"]["calculations"][0]["path_search_result"]
    assert sent["method"] == "neb"

    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert 200 <= resp.status_code < 300, resp.text[:2000]

    stored = db_session.scalars(select(CalculationPathSearchResult)).all()
    assert [r.method for r in stored] == [PathSearchMethod.neb]
    result = stored[0]
    assert result.n_points == sent["n_points"] == len(sent["points"])
    assert result.climbing_image_index == sent["climbing_image_index"]
    assert result.converged is True
    assert result.is_double_ended is True
    assert db_session.scalar(
        select(func.count()).select_from(CalculationPathSearchPoint)
        .where(CalculationPathSearchPoint.calculation_id == result.calculation_id)
    ) == len(sent["points"])


def test_arc_runs_aggregate_conformer_consolidation(client, db_session) -> None:
    """Upload every scenario; verify same species across runs consolidates.

    The load-bearing invariant is: independent ARC runs that compute the same
    chemical species (matched by InChI key) must share a single
    ``conformer_group``, with one or more ``conformer_observation`` rows
    accumulating across uploads. Methyl radical and methane appear in four
    scenarios each in the curated fixture set, so each must end up with at
    least four observations under a single group.

    Only the scenarios whose payload carries one of the two species are uploaded
    (picked from the payload's own SMILES, not from a list of names): the
    observations counted below can come from no other upload. That every
    payload uploads as recorded and succeeds is
    ``test_arc_run_payload_uploads_cleanly`` above.
    """
    from sqlalchemy import func, select

    from app.db.models.species import (
        ConformerGroup,
        ConformerObservation,
        Species,
        SpeciesEntry,
    )

    assert _PAYLOAD_CASES, "no ARC run fixtures discovered"

    # Standard InChI keys for the two species that overlap across four
    # scenarios in the curated fixture set. Cross-referenced in MANIFEST.yml.
    overlap_targets = {
        "methyl_radical": ("WCYWZMWISLQXQU-UHFFFAOYSA-N", 4),
        "methane":        ("VNWKTOKETHGBQD-UHFFFAOYSA-N", 4),
    }
    target_smiles = {"methyl_radical": "[CH3]", "methane": "C"}

    def _smiles_in(node) -> set[str]:
        if isinstance(node, dict):
            found = {v for k, v in node.items() if k == "smiles" and isinstance(v, str)}
            return found.union(*(_smiles_in(v) for v in node.values()))
        if isinstance(node, list):
            return set().union(*(_smiles_in(v) for v in node))
        return set()

    selected = []
    carriers: dict[str, int] = dict.fromkeys(overlap_targets, 0)
    for case in _PAYLOAD_CASES:
        smiles = _smiles_in(json.loads(case[1].read_text()))
        hits = [label for label in overlap_targets if target_smiles[label] in smiles]
        if hits:
            selected.append(case)
            for label in hits:
                carriers[label] += 1
    for label, (_key, expected_scenario_count) in overlap_targets.items():
        assert carriers[label] >= expected_scenario_count, (
            f"{label}: only {carriers[label]} fixture payloads carry it, the fixtures promise "
            f"{expected_scenario_count}"
        )

    for case_id, payload_file, meta_file in selected:
        with meta_file.open() as fh:
            meta = json.load(fh)
        with payload_file.open() as fh:
            payload = json.load(fh)
        url = _normalize_endpoint(meta["endpoint"])
        resp = client.post(url, json=payload)
        assert 200 <= resp.status_code < 300, (
            f"{case_id}: {resp.status_code}\n{resp.text[:500]}"
        )

    for label, (inchi_key, expected_scenario_count) in overlap_targets.items():
        species = db_session.scalar(
            select(Species).where(Species.inchi_key == inchi_key)
        )
        assert species is not None, (
            f"{label} ({inchi_key}) should exist after uploads"
        )
        entries = db_session.scalars(
            select(SpeciesEntry).where(SpeciesEntry.species_id == species.id)
        ).all()
        assert entries, f"{label}: Species has no SpeciesEntry"

        obs_count = db_session.scalar(
            select(func.count(ConformerObservation.id))
            .join(
                ConformerGroup,
                ConformerObservation.conformer_group_id == ConformerGroup.id,
            )
            .where(ConformerGroup.species_entry_id.in_([e.id for e in entries]))
        )
        assert obs_count >= expected_scenario_count, (
            f"{label}: expected >={expected_scenario_count} conformer_observations "
            f"(one per contributing scenario), got {obs_count}"
        )

        # Consolidation: all entries for this Species should share at most
        # one conformer_group each (uniqueness is enforced by
        # uq_conformer_group_species_entry_id, but we assert it explicitly
        # to make the invariant visible in the test).
        group_count = db_session.scalar(
            select(func.count(ConformerGroup.id))
            .where(ConformerGroup.species_entry_id.in_([e.id for e in entries]))
        )
        assert group_count == len(entries), (
            f"{label}: expected one conformer_group per species_entry "
            f"({len(entries)}), got {group_count}"
        )


@pytest.mark.parametrize("scenario", ["rotor_scan_8", "reaction_1"])
def test_arc_run_kinetics_source_geometry_check_passes(scenario, client, db_session) -> None:
    """Species sources rest on validated opts through their freq_on / single_point_on edges."""
    from app.services.trust.evaluator import evaluate_computed_kinetics
    from app.services.trust.models import EvidenceOutcome

    (payload_file,) = (ARC_RUNS_DIR / scenario / "tckdb_payloads").rglob("*.payload.json")
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert 200 <= resp.status_code < 300, resp.text[:2000]

    for kinetics_id in resp.json()["kinetics_ids"]:
        checks = evaluate_computed_kinetics(db_session, kinetics_id).checks
        assert checks["geometry_validation_present_for_source_calculations"] is EvidenceOutcome.passed


@pytest.mark.parametrize("scenario", ["rotor_scan_8", "reaction_1"])
def test_arc_run_thermo_and_statmech_source_geometry_check_passes(scenario, client, db_session) -> None:
    """Species thermo and statmech sources rest on validated opts through their freq_on / single_point_on edges."""
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.services.trust.evaluator import evaluate_computed_statmech, evaluate_computed_thermo
    from app.services.trust.models import EvidenceOutcome

    (payload_file,) = (ARC_RUNS_DIR / scenario / "tckdb_payloads").rglob("*.payload.json")
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert 200 <= resp.status_code < 300, resp.text[:2000]

    check = "geometry_validation_present_for_source_calculations"
    body = resp.json()

    # A single atom has no geometry to validate; every molecule must pass.
    single_atoms = {"[H]"}
    seen = {}
    for thermo_id in body["thermo_ids"]:
        smiles = db_session.get(Thermo, thermo_id).species_entry.species.smiles
        seen[("thermo", smiles)] = evaluate_computed_thermo(db_session, thermo_id).checks[check]
    for statmech_id in body["statmech_ids"]:
        statmech = db_session.get(Statmech, statmech_id)
        if statmech.species_entry_id is not None:
            smiles = statmech.species_entry.species.smiles
            seen[("statmech", smiles)] = evaluate_computed_statmech(db_session, statmech_id).checks[check]

    assert seen
    expected = {
        key: EvidenceOutcome.not_applicable if key[1] in single_atoms else EvidenceOutcome.passed for key in seen
    }
    assert seen == expected


def test_arc_run_rejected_rotor_statmech_has_no_scan_source_to_find(client, db_session) -> None:
    """A statmech whose only rotors the producer rejected is not judged on scan evidence."""
    from app.db.models.statmech import Statmech
    from app.services.trust.evaluator import evaluate_computed_statmech
    from app.services.trust.models import EvidenceOutcome

    (payload_file,) = (ARC_RUNS_DIR / "rotor_scan_7" / "tckdb_payloads").rglob("*.payload.json")
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert 200 <= resp.status_code < 300, resp.text[:2000]

    check = "scan_source_present_if_torsions_present"
    rejected_only: list[EvidenceOutcome] = []
    scanned: list[EvidenceOutcome] = []
    for statmech_id in resp.json()["statmech_ids"]:
        statmech = db_session.get(Statmech, statmech_id)
        if not statmech.torsions:
            continue
        outcome = evaluate_computed_statmech(db_session, statmech_id).checks[check]
        if all(t.invalidated_reason is not None for t in statmech.torsions):
            rejected_only.append(outcome)
        elif all(t.invalidated_reason is None for t in statmech.torsions):
            scanned.append(outcome)

    assert rejected_only, "the fixture must carry a statmech whose only torsions were rejected"
    assert scanned, "the fixture must carry a statmech with treated, scanned torsions"
    assert set(rejected_only) == {EvidenceOutcome.not_applicable}
    assert set(scanned) == {EvidenceOutcome.passed}
