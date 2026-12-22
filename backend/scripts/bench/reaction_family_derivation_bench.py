"""Cost and recall of reaction-family derivation, per route.

Run from ``backend/``::

    python scripts/bench/reaction_family_derivation_bench.py

It times the product-match route over the ARC fixture reactions, over the sample of RMG's training reactions of every
family, over every template reaction of the in-repo RMG formic-acid model (with RMG's own family label as the recall
reference) and over a few large cases, and the atom-map route on the one fixture
that states a map. The product-match numbers include reading the structures; the map numbers are the extra cost of
the map route on top of the product match for the same reaction.
"""

from __future__ import annotations

import collections
import json
import statistics
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
TRAINING = BACKEND / "tests" / "integration" / "fixtures" / "rmg_database_training" / "training_reactions.json"

from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES  # noqa: E402
from app.chemistry.reaction_families.reaction import ParticipantInput, derive_reaction  # noqa: E402
from tests.services._reaction_family_corpus import reactions  # noqa: E402
from tests.services.test_reaction_family_mapped import PAYLOAD, _map_input, _participants  # noqa: E402


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def summarise(label: str, milliseconds: list[float]) -> None:
    print(
        f"{label:<44} n={len(milliseconds):<5} p50={statistics.median(milliseconds):7.1f} ms  "
        f"p95={percentile(milliseconds, 0.95):7.1f} ms  max={max(milliseconds):7.1f} ms"
    )


def timed(*args, **kwargs) -> tuple[float, object]:
    start = time.perf_counter()
    result = derive_reaction(*args, **kwargs)
    return (time.perf_counter() - start) * 1000, result


LARGE = {
    "eicosane + OH, H abstraction": ([("C" * 20, 1), ("[OH]", 2)], [("C" * 9 + "[CH]" + "C" * 10, 2), ("O", 1)]),
    "decyl radical, 1,5 H shift": ([("[CH2]CCCCCCCCC", 2)], [("C[CH]CCCCCCCC", 2)]),
    "undecenyl radical, ring closure": ([("[CH2]CCCCC=CCCCC", 2)], [("C1CCCCC1[CH]CCCC", 2)]),
    "decane + OH, no family fits": ([("CCCCCCCCCC", 1), ("[OH]", 2)], [("CCCCCCCCCCO", 1), ("[H]", 2)]),
    "dodecane-1,12-diyl biradical, ring closure": ([("[CH2]CCCCCCCCCC[CH2]", 3)], [("C1CCCCCCCCCCC1", 1)]),
    "three reactants, Baeyer-Villiger": (
        [("CCCCC(=O)CCCC", 1), ("CCCCOO", 1), ("CCCC(=O)O", 1)],
        [("CCCCC(O)(OOCCCC)CCCC", 1), ("CCCC(=O)O", 1)],
    ),
    "TNT + OH, H abstraction": (
        [("Cc1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]", 1), ("[OH]", 2)],
        [("[CH2]c1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]", 2), ("O", 1)],
    ),
    "trinitrobenzyl + H, recombination": (
        [("[CH2]c1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]", 2), ("[H]", 2)],
        [("Cc1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]", 1)],
    ),
    "caffeine + H, H abstraction": (
        [("Cn1c(=O)c2c(ncn2C)n(C)c1=O", 1), ("[H]", 2)],
        [("Cn1c(=O)c2c(ncn2[CH2])n(C)c1=O", 2), ("[H][H]", 1)],
    ),
    "pyrene + H, addition": ([("c1cc2ccc3cccc4ccc(c1)c2c34", 1), ("[H]", 2)], [("[CH]1Cc2cccc3ccc4cccc1c4c23", 2)]),
    "coronene + H, addition": (
        [("c1cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 1), ("[H]", 2)],
        [("[CH]1Cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 2)],
    ),
    "pentacene + H, addition": (
        [("c1ccc2cc3cc4cc5ccccc5cc4cc3cc2c1", 1), ("[H]", 2)],
        [("[CH]1C=c2cc3cc4cc5ccccc5cc4cc3cc2=CC1", 2)],
    ),
    "C17 conjugated radical, no match on any form": (
        [("[CH2]" + "C=C" * 8, 2)],
        [("C=C" * 8 + "[CH2]", 2)],
    ),
    "C17 conjugated radical + OH, recombination": (
        [("[CH2]" + "C=C" * 8, 2), ("[OH]", 2)],
        [("OC" + "C=C" * 8, 1)],
    ),
}


def main() -> None:
    cold, _ = timed(
        [ParticipantInput("C", 0, 1, True), ParticipantInput("[OH]", 0, 2, True)],
        [ParticipantInput("[CH3]", 0, 2, True), ParticipantInput("O", 0, 1, True)],
    )
    print(f"first derivation in the process (loads and compiles the family data): {cold:.0f} ms\n")
    arc_times: list[float] = []
    arc_root = BACKEND / "tests" / "fixtures" / "arc_runs"
    for path in sorted(arc_root.glob("*/tckdb_payloads/computed_reaction/*.payload.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = {s["key"]: s["species_entry"] for s in payload["species"]}

        def side(keys: list[str], entries: dict = entries) -> list[ParticipantInput]:
            return [ParticipantInput(entries[k]["smiles"], 0, entries[k]["multiplicity"], True) for k in keys]

        elapsed, _ = timed(side(payload["reactant_keys"]), side(payload["product_keys"]), with_evidence=True)
        arc_times.append(elapsed)
    summarise("product match, ARC fixtures (with evidence)", arc_times)

    fixture = json.loads(TRAINING.read_text(encoding="utf-8"))

    def members(indices: list[int], electrons: int) -> list[ParticipantInput]:
        chosen = [fixture["species"][i] for i in indices]
        return [ParticipantInput(s["smiles"], s["charge"], s["multiplicity"], True) for s in chosen] + [
            ParticipantInput("[e-]", -1, 2, False, is_electron=True) for _ in range(electrons)
        ]

    training_times = [
        timed(
            members(r["reactants"], max(0, -r.get("electrons", 0))),
            members(r["products"], max(0, r.get("electrons", 0))),
            with_evidence=False,
        )[0]
        for r in fixture["reactions"]
    ]
    summarise("product match, RMG training sample", training_times)
    slowest = sorted(zip(training_times, (r["label"] for r in fixture["reactions"]), strict=True), reverse=True)[:8]
    for elapsed, label in slowest:
        print(f"    {elapsed:7.1f} ms  {label}")

    corpus_times: list[float] = []
    recall: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0, 0])
    for reaction in reactions():
        if reaction.family not in IMPLEMENTED_FAMILIES:
            continue
        left = [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in reaction.reactants]
        right = [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in reaction.products]
        elapsed, result = timed(left, right, with_evidence=False)
        row = recall[reaction.family]
        if result.status != "derived":
            row[2] += 1
            continue
        corpus_times.append(elapsed)
        row[0] += 1
        row[1] += reaction.family in {m.family for m in result.matches}
    summarise("product match, RMG formic-acid model", corpus_times)
    print("\nrecall of RMG's own family label (derived reactions only):")
    for family, (total, hit, unreadable) in sorted(recall.items()):
        print(f"  {family:<28} {hit}/{total}  (structures unreadable: {unreadable})")

    print()
    for label, (left_specs, right_specs) in LARGE.items():
        left = [ParticipantInput(smiles, 0, mult, True) for smiles, mult in left_specs]
        right = [ParticipantInput(smiles, 0, mult, True) for smiles, mult in right_specs]
        elapsed, result = timed(left, right, with_evidence=True)
        found = sorted({m.family for m in result.matches}) or "no family"
        print(f"{label:<44} {elapsed:7.1f} ms  {found}  inconclusive={result.inconclusive}")
    print()
    payload = json.loads(PAYLOAD.read_text(encoding="utf-8"))
    left = _participants(payload, payload["reactant_keys"])
    right = _participants(payload, payload["product_keys"])
    mapped = _map_input(payload, payload["atom_map"]["participants"])
    plain = [timed(left, right, with_evidence=True)[0] for _ in range(20)]
    with_map = [timed(left, right, [mapped], with_evidence=True)[0] for _ in range(20)]
    summarise("product match, mapped fixture", plain)
    summarise("product match + atom map, mapped fixture", with_map)
    extra = [b - a for a, b in zip(sorted(plain), sorted(with_map), strict=True)]
    summarise("atom-map route alone (difference)", [max(x, 0.0) for x in extra])


if __name__ == "__main__":
    main()
