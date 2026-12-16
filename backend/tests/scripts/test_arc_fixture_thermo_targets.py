"""The thermodynamic target of every thermo species in the recorded ARC runs, pinned one row each.

A regeneration of the fixtures that moves any species to another kind, branch, decider or rotor count fails here and
names the species. The producer's own declaration (thermo_target_declared in each .meta.json) is checked
against the same table, so the in-tree rule and the producer agree on every row.
"""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from tckdb_schemas.chemistry import (
    BRANCH_RIGID_ACYCLIC,
    BRANCH_RING,
    BRANCH_ROTORS_UNUSED,
    BRANCH_SCAN_USED,
    ROTOR_TREATMENTS,
    SOURCE_PRODUCER_FACTS,
    SOURCE_STRUCTURE,
    RotorFacts,
    thermo_target_from_structure,
)

from scripts.arc_ingestion.thermo_target import delocalised_scan_count, species_thermo_target

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "arc_runs"

ENSEMBLE, SINGLE = "equilibrium_ensemble", "single_conformer"
RIGID, SCAN_USED, ROTORS_UNUSED, RING = BRANCH_RIGID_ACYCLIC, BRANCH_SCAN_USED, BRANCH_ROTORS_UNUSED, BRANCH_RING
STRUCTURE, PRODUCER = SOURCE_STRUCTURE, SOURCE_PRODUCER_FACTS


class Pin(NamedTuple):
    """One thermo species: what it is, what decides its target, and the target."""

    scenario: str
    key: str
    smiles: str
    kind: str
    branch: str
    source: str
    rotors_used: int
    rotor_scans: int
    conformer_key: str | None


#: (scenario, species key, smiles, kind, branch, source, rotors used by the statmech, rotor scans, conformer_key)
_TABLE: list[Pin] = [Pin(*row) for row in [
    ('reaction_1', 'r0_CHO', '[CH]=O', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('reaction_1', 'r1_CH4', 'C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('reaction_1', 'p0_CH2O', 'C=O', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('reaction_1', 'p1_CH3', '[CH3]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('scan_1', 'r0_rmgrxn1142r1sbrOsbr', '[O]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('scan_1', 'r1_rmgrxn1142r2CCCC', 'CCCC', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('scan_1', 'p0_rmgrxn1142p1sbrOHsbr', '[OH]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('scan_1', 'p1_rmgrxn1142p2sbrCH2sbrCCC', '[CH2]CCC', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('neb_1', 'r0_iC3H7', 'C[CH]C', SINGLE, ROTORS_UNUSED, STRUCTURE, 0, 0, 'r0_iC3H7_conf0'),
    ('neb_1', 'p0_nC3H7', '[CH2]CC', SINGLE, ROTORS_UNUSED, STRUCTURE, 0, 0, 'p0_nC3H7_conf0'),
    ('rotor_scan_1', 'r0_rxn188C', 'C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_1', 'r1_rxn188OH', '[OH]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_1', 'p0_rxn188CH3', '[CH3]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_1', 'p1_rxn188O', 'O', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_2', 'r0_rxn209C', 'C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_2', 'r1_rxn209COO', 'CO[O]', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_2', 'p0_rxn209COO', 'COO', ENSEMBLE, SCAN_USED, PRODUCER, 2, 2, None),
    ('rotor_scan_2', 'p1_rxn209CH3', '[CH3]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_3', 'r0_rxn210CC', 'CC', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_3', 'r1_rxn210H', '[H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_3', 'p0_rxn210HH', '[H][H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_3', 'p1_rxn210CCH2', 'C[CH2]', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_4', 'r0_rxn298OO', '[O]O', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_4', 'r1_rxn298CCCC', 'CC(C)C', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_4', 'p0_rxn298OO', 'OO', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_4', 'p1_rxn298CCCC', 'C[C](C)C', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_5', 'r0_rxn30CCCCO', 'CC(C)C=O', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_5', 'r1_rxn30H', '[H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_5', 'p0_rxn30CCCCO', 'C[C](C)C=O', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_5', 'p1_rxn30HH', '[H][H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_6', 'r0_rxn392CO', 'CO', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_6', 'r1_rxn392CHC', '[CH]=C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_6', 'p0_rxn392CC', 'C=C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_6', 'p1_rxn392CO', 'C[O]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_7', 'r0_rxn476CCSO', 'CC(S)O', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_7', 'r1_rxn476CH3', '[CH3]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_7', 'p0_rxn476C', 'C', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_7', 'p1_rxn476CCSO', 'C[C](S)O', SINGLE, ROTORS_UNUSED, STRUCTURE, 0, 0, 'p1_rxn476CCSO_conf0'),
    ('rotor_scan_8', 'r0_rxn682H', '[H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_8', 'r1_rxn682CN', 'CN', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_8', 'p0_rxn682HH', '[H][H]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_8', 'p1_rxn682CNH', 'C[NH]', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_9', 'r0_rxn998CCC', 'C=CC', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_9', 'r1_rxn998CCHC', 'C[CH]C', ENSEMBLE, SCAN_USED, PRODUCER, 2, 2, None),
    ('rotor_scan_9', 'p0_rxn998CCC', 'CCC', ENSEMBLE, SCAN_USED, PRODUCER, 2, 2, None),
    ('rotor_scan_9', 'p1_rxn998CH2CC', '[CH2]C=C', ENSEMBLE, SCAN_USED, PRODUCER, 1, 1, None),
    ('rotor_scan_10', 'r0_rmgrxn1142r1sbrOsbr', '[O]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_10', 'r1_rmgrxn1142r2CCCC', 'CCCC', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
    ('rotor_scan_10', 'p0_rmgrxn1142p1sbrOHsbr', '[OH]', ENSEMBLE, RIGID, STRUCTURE, 0, 0, None),
    ('rotor_scan_10', 'p1_rmgrxn1142p2sbrCH2sbrCCC', '[CH2]CCC', ENSEMBLE, SCAN_USED, PRODUCER, 3, 3, None),
]]

_SCENARIOS = ["reaction_1", "scan_1", "neb_1"] + [f"rotor_scan_{i}" for i in range(1, 11)]


def _one(scenario: str, pattern: str) -> Path:
    found = sorted((FIXTURES / scenario / "tckdb_payloads" / "computed_reaction").glob(pattern))
    assert len(found) == 1, f"{scenario}: expected one {pattern}, found {[p.name for p in found]}"
    return found[0]


def _payloads() -> dict[str, dict[str, Any]]:
    return {s: json.loads(_one(s, "*.payload.json").read_text(encoding="utf-8")) for s in _SCENARIOS}


def _metas() -> dict[str, dict[str, Any]]:
    return {s: json.loads(_one(s, "*.meta.json").read_text(encoding="utf-8")) for s in _SCENARIOS}


def _thermo_species(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in payload["species"] if s.get("thermo")]


def _rotor_counts(species: dict[str, Any]) -> tuple[int, int]:
    """Rotors the statmech uses and rotor scans the payload carries, read from the payload alone."""
    torsions = (species.get("statmech") or {}).get("torsions") or []
    used = sum(1 for t in torsions if t.get("treatment_kind") in ROTOR_TREATMENTS)
    scans = sum(1 for c in species.get("calculations") or [] if c.get("type") == "scan")
    return used, scans


def mismatches(payloads: dict[str, dict[str, Any]], table: list[Pin]) -> list[str]:
    """Every way the payloads' thermo species differ from the pinned rows; empty when they agree."""
    pinned = {(p.scenario, p.key): p for p in table}
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for scenario, payload in payloads.items():
        for species in _thermo_species(payload):
            ident = (scenario, species["key"])
            seen.add(ident)
            pin = pinned.get(ident)
            if pin is None:
                problems.append(f"{scenario} {species['key']}: not in the table")
                continue
            stated = species["thermo"].get("thermodynamic_target")
            expected = {"kind": pin.kind} | ({"conformer_key": pin.conformer_key} if pin.conformer_key else {})
            if stated != expected:
                problems.append(f"{scenario} {species['key']}: states {stated}, pinned {expected}")
            if (smiles := species["species_entry"]["smiles"]) != pin.smiles:
                problems.append(f"{scenario} {species['key']}: smiles {smiles!r}, pinned {pin.smiles!r}")
            counts = _rotor_counts(species)
            if counts != (pin.rotors_used, pin.rotor_scans):
                problems.append(f"{scenario} {species['key']}: rotors used/scans {counts}, pinned {(pin.rotors_used, pin.rotor_scans)}")
            decided = thermo_target_from_structure(smiles, rotor_facts=RotorFacts(*counts))
            if (decided.kind, decided.branch, decided.source) != (pin.kind, pin.branch, pin.source):
                problems.append(
                    f"{scenario} {species['key']}: the rule gives {(decided.kind, decided.branch, decided.source)}, "
                    f"pinned {(pin.kind, pin.branch, pin.source)}"
                )
    problems += [f"{s} {k}: pinned but not in the payload" for s, k in sorted(set(pinned) - seen)]
    return problems


def test_every_thermo_species_matches_its_pinned_target():
    assert mismatches(_payloads(), _TABLE) == []


def test_the_table_covers_every_scenario_and_species_once():
    assert len(_TABLE) == 50
    assert len({(p.scenario, p.key) for p in _TABLE}) == 50
    assert {p.scenario for p in _TABLE} == set(_SCENARIOS)
    on_disk = {s.name for s in FIXTURES.iterdir() if (s / "tckdb_payloads").is_dir()}
    assert on_disk == set(_SCENARIOS), "a scenario directory is not in the table, or the table names one that is gone"
    assert sum(len(_thermo_species(p)) for p in _payloads().values()) == 50


def test_the_pinned_distribution():
    assert Counter((p.kind, p.source) for p in _TABLE) == {
        (ENSEMBLE, STRUCTURE): 26,
        (ENSEMBLE, PRODUCER): 21,
        (SINGLE, STRUCTURE): 3,
    }
    assert {(p.scenario, p.smiles) for p in _TABLE if p.kind == SINGLE} == {
        ("neb_1", "C[CH]C"),
        ("neb_1", "[CH2]CC"),
        ("rotor_scan_7", "C[C](S)O"),
    }
    assert all(p.rotors_used == p.rotor_scans == 0 for p in _TABLE if p.kind == SINGLE)
    assert all(p.rotors_used > 0 for p in _TABLE if p.source == PRODUCER)
    assert all((p.conformer_key is not None) == (p.kind == SINGLE) for p in _TABLE)


def test_the_in_tree_rule_gives_the_stated_target_of_every_species():
    for scenario, payload in _payloads().items():
        for species in _thermo_species(payload):
            branch, target = species_thermo_target(species)
            assert target == species["thermo"]["thermodynamic_target"], f"{scenario} {species['key']}"
            pin = next(p for p in _TABLE if (p.scenario, p.key) == (scenario, species["key"]))
            assert branch == pin.branch, f"{scenario} {species['key']}"


def test_the_producer_declaration_agrees_with_the_table():
    declared = 0
    for scenario, meta in _metas().items():
        by_key: dict[str, dict[str, Any]] = {}
        for warning in meta["warnings"]:
            if warning["code"] != "thermo_target_declared":
                continue
            key = re.fullmatch(r"species\[(.+)\]\.thermo\.thermodynamic_target", warning["field"]).group(1)
            assert key not in by_key, f"{scenario} {key}: declared twice"
            by_key[key] = warning["context"]
        pins = {p.key: p for p in _TABLE if p.scenario == scenario}
        assert set(by_key) == set(pins), f"{scenario}: the producer declared a different set of species"
        for key, context in by_key.items():
            pin = pins[key]
            assert (context["kind"], context["branch"], context["source"]) == (pin.kind, pin.branch, pin.source), f"{scenario} {key}"
            assert context.get("conformer_key") == pin.conformer_key, f"{scenario} {key}"
            assert context["rotors_used"] == context["rotor_facts"]["rotors_used"] == pin.rotors_used, f"{scenario} {key}"
            assert context["rotor_facts"]["rotor_scans"] == pin.rotor_scans, f"{scenario} {key}"
            declared += 1
    assert declared == 50


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda t: t.update(kind=SINGLE, conformer_key="r1_CH4_conf0"), id="kind"),
        pytest.param(lambda t: t.update(conformer_key="elsewhere"), id="conformer_key"),
    ],
)
def test_a_changed_target_is_named(change):
    payloads = _payloads()
    assert mismatches(payloads, _TABLE) == []
    changed = copy.deepcopy(payloads)
    species = next(s for s in changed["reaction_1"]["species"] if s["key"] == "r1_CH4")
    change(species["thermo"]["thermodynamic_target"])
    problems = mismatches(changed, _TABLE)
    assert len(problems) == 1 and problems[0].startswith("reaction_1 r1_CH4: states"), problems


def test_a_changed_rotor_count_is_named():
    changed = copy.deepcopy(_payloads())
    species = next(s for s in changed["scan_1"]["species"] if s["species_entry"]["smiles"] == "CCCC")
    species["calculations"] = [c for c in species["calculations"] if c["type"] != "scan"][:]
    problems = mismatches(changed, _TABLE)
    assert any(p.startswith("scan_1 r1_rmgrxn1142r2CCCC: rotors used/scans") for p in problems), problems


def test_a_species_missing_from_the_table_is_named():
    problems = mismatches(_payloads(), [p for p in _TABLE if p.key != "r1_CH4"])
    assert any("r1_CH4: not in the table" in p for p in problems)


def test_the_in_tree_delocalised_count_agrees_with_the_producer_on_every_scanned_species():
    """The scans on a delocalised bond the in-tree rule counts are the ones the producer declared, species by species."""
    compared = 0
    nonzero: dict[tuple[str, str], int] = {}
    metas = _metas()
    for scenario, payload in _payloads().items():
        declared = {
            re.fullmatch(r"species\[(.+)\]\.thermo\.thermodynamic_target", w["field"]).group(1): w["context"]
            for w in metas[scenario]["warnings"]
            if w["code"] == "thermo_target_declared"
        }
        for species in _thermo_species(payload):
            if not _rotor_counts(species)[1]:
                continue
            counted = delocalised_scan_count(species)
            assert counted == declared[species["key"]]["rotor_facts"]["delocalised_scans"], f"{scenario} {species['key']}"
            compared += 1
            if counted:
                nonzero[(scenario, species["species_entry"]["smiles"])] = counted
    assert compared == 21
    assert nonzero == {("rotor_scan_9", "[CH2]C=C"): 1, ("rotor_scan_5", "C[C](C)C=O"): 1}
