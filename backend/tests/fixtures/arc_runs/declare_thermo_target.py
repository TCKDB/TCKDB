#!/usr/bin/env python
"""State ``thermodynamic_target`` on every thermo block of the recorded ARC payloads.

The target is read from each payload's own content, per species:

==========================================  ======================
What the payload shows                      Target
==========================================  ======================
a rotor scan the statmech uses              ``equilibrium_ensemble``
rotors, none used by the statmech           ``single_conformer``
no rotor and no ring                        ``equilibrium_ensemble``
a ring and no rotor                         ``single_conformer``
==========================================  ======================

The rule is ``scripts.arc_ingestion.thermo_target.arc_thermo_target``. A rotor
scan the statmech uses is a ``statmech.torsions`` entry treated as a hindered
or free rotor; a rotor scan is a scan calculation in the payload. A
``single_conformer`` target names the species' conformer;
a species with several conformers and no way to tell which one the thermo uses
is reported and left unchanged.

Usage (from ``backend/``)::

    python tests/fixtures/arc_runs/declare_thermo_target.py           # rewrite in place
    python tests/fixtures/arc_runs/declare_thermo_target.py --check   # exit 1 on any difference
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rdkit import RDLogger

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.arc_ingestion.thermo_target import arc_thermo_target

FIXTURE_ROOT = Path(__file__).resolve().parent
ROTOR_TREATMENTS = frozenset({"hindered_rotor", "free_rotor"})


class Undecided(ValueError):
    """The payload does not carry enough to state a target for a species."""


@dataclass(frozen=True)
class Decision:
    """The branch a species falls in and the target it gives."""

    species_key: str
    smiles: str
    branch: str
    target: dict[str, Any]


def _conformer_key(species: dict[str, Any]) -> str:
    """The conformer the thermo uses: the only one, or the one whose optimisation the statmech cites."""
    conformers = species.get("conformers") or []
    if len(conformers) == 1:
        return conformers[0]["key"]
    cited = {
        link["calculation_key"]
        for block in (species.get("thermo") or {}, species.get("statmech") or {})
        for link in block.get("source_calculations") or []
        if link.get("role") == "opt"
    }
    matches = [c["key"] for c in conformers if (c.get("calculation") or {}).get("key") in cited]
    if len(matches) != 1:
        raise Undecided(f"{len(conformers)} conformers and no single one the thermo cites")
    return matches[0]


def decide(species: dict[str, Any]) -> Decision:
    """The target one species' thermo block states, from the payload's own content."""
    smiles = species["species_entry"]["smiles"]
    statmech = species.get("statmech") or {}
    used = [t for t in statmech.get("torsions") or [] if t.get("treatment_kind") in ROTOR_TREATMENTS]
    scans = [c for c in species.get("calculations") or [] if c.get("type") == "scan"]
    try:
        branch, kind = arc_thermo_target(smiles, rotors_used=len(used), rotor_scans=len(scans))
    except ValueError as exc:
        raise Undecided(str(exc)) from exc
    target: dict[str, Any] = {"kind": kind}
    if kind == "single_conformer":
        target["conformer_key"] = _conformer_key(species)
    return Decision(species["key"], smiles, branch, target)


def payload_paths() -> list[Path]:
    return sorted(FIXTURE_ROOT.glob("*/tckdb_payloads*/**/*.payload.json"))


def apply(path: Path, *, write: bool) -> tuple[list[Decision], list[str], bool]:
    """Decide every thermo-carrying species of one payload.

    :returns: The decisions, the species left undecided, and whether the file differs from the rule.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    decisions: list[Decision] = []
    undecided: list[str] = []
    changed = False
    for species in payload.get("species") or []:
        thermo = species.get("thermo")
        if not thermo:
            continue
        try:
            decision = decide(species)
        except Undecided as exc:
            undecided.append(f"{species['key']}: {exc}")
            continue
        decisions.append(decision)
        if thermo.get("thermodynamic_target") != decision.target:
            thermo["thermodynamic_target"] = decision.target
            changed = True
    if changed and write:
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return decisions, undecided, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 if a payload differs from the rule")
    args = parser.parse_args(argv)
    RDLogger.DisableLog("rdApp.warning")

    stale = False
    stuck = False
    for path in payload_paths():
        decisions, undecided, changed = apply(path, write=not args.check)
        stale = stale or changed
        stuck = stuck or bool(undecided)
        print(path.relative_to(FIXTURE_ROOT))
        for d in decisions:
            named = f" -> {d.target['conformer_key']}" if "conformer_key" in d.target else ""
            print(f"  {d.species_key}  {d.smiles}  |  {d.branch}  |  {d.target['kind']}{named}")
        for line in undecided:
            print(f"  UNDECIDED {line}")
    if stuck:
        return 2
    return 1 if (stale and args.check) else 0


if __name__ == "__main__":
    sys.exit(main())
