#!/usr/bin/env python
"""Report what the species identity-key data revision (``f2c8a5d3b7e1``) would do. Read-only.

Calls ``app.services.identity_merge.plan_species_identity_key``, the function the migration runs, in a read-only
transaction, and prints:

* ``renames``: species whose stored drawing becomes its display form, one for one;
* ``groups``: live species that share an identity key, charge and multiplicity and would merge (many to one), with
  the calculations and live reactions they hold;
* ``blocks``: what would stop the migration (a species or entry already merged, a reaction that would hold one species
  on both sides, an entry whose stereo cannot be carried, entries of different stationary-point kinds);
* ``merged_rows``: species and species entries already merged, by table;
* ``entry_stereo``: entries whose drawing changes or that stay on their own drawing (``stereo_frame_smiles``), and
  those that cannot carry their stereo.

Exit status: 0 nothing to change, 1 changes and no block, 2 the migration would stop.

Usage::

    python backend/scripts/ops/species_identity_preflight.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.services.identity_merge import plan_species_identity_key  # noqa: E402


def begin_read_only(session: Session) -> None:
    """Make the session's transaction refuse every write."""
    session.execute(text("SET TRANSACTION READ ONLY"))


def build_report(session: Session) -> dict:
    plan = plan_species_identity_key(session)
    return {
        "species_examined": plan.examined,
        "species_unparseable": plan.unparseable,
        "renames": [
            {"species_id": row.id, "public_ref": row.public_ref, "old": row.smiles, "new": new}
            for row, new, _inchi_key in plan.renames
        ],
        "groups": [
            {
                "key": g.key,
                "species_ids": sorted({g.survivor.id, *(r.id for r in g.losers)}),
                "survivor": g.survivor.id,
                "display": g.smiles,
                "charge": g.charge,
                "multiplicity": g.multiplicity,
                "calculations": g.calculations,
                "reactions": g.reactions,
            }
            for g in plan.groups
        ],
        "blocks": list(plan.findings),
        "merged_rows": dict(plan.merged_rows),
        "entry_stereo": [
            {
                "entry_id": e.id,
                "public_ref": e.public_ref,
                "old_descriptor": e.old_descriptor,
                "descriptor": e.descriptor,
                "stays_on_own_drawing": e.stays_on_own_drawing,
                "blocked": e.blocked,
            }
            for e in plan.entries
            if e.drawing_changed or e.stays_on_own_drawing
        ],
    }


def _print(report: dict) -> None:
    print(f"species examined: {report['species_examined']} (unparseable: {report['species_unparseable']})")
    print(f"renames (1:1): {len(report['renames'])}")
    for r in report["renames"]:
        print(f"  {r['public_ref']}: {r['old']} -> {r['new']}")
    print(f"groups (many:1): {len(report['groups'])}")
    for g in report["groups"]:
        print(
            f"  survivor {g['survivor']} of {g['species_ids']} as {g['display']} "
            f"(charge {g['charge']}, multiplicity {g['multiplicity']}): "
            f"{g['calculations']} calculations, {g['reactions']} reactions"
        )
    print(f"blocks: {len(report['blocks'])}")
    for b in report["blocks"]:
        print(f"  {b}")
    print(f"entries with a changed drawing or frame: {len(report['entry_stereo'])}")
    for e in report["entry_stereo"]:
        state = "blocked" if e["blocked"] else "stays on its own drawing" if e["stays_on_own_drawing"] else "carried"
        print(f"  {e['public_ref']}: {e['old_descriptor']} -> {e['descriptor']} ({state})")


def main() -> int:
    from app.api.deps import SessionLocal

    as_json = "--json" in sys.argv[1:]
    with SessionLocal() as session:
        begin_read_only(session)
        report = build_report(session)
        session.rollback()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    if report["blocks"]:
        return 2
    return 1 if report["renames"] or report["groups"] else 0


if __name__ == "__main__":
    sys.exit(main())
