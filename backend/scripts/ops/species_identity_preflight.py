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
* ``entry_stereo``: entries whose drawing changes, and those that cannot carry their stereo;
* ``union_stereo``: entries whose descriptor changes when read again on their species' union stereo frame, species
  whose derived stereo kind changes with it (``app.services.union_stereo_migration``), and what would stop that step (a
  contradiction, a letter that cannot be read again, a shared key).

Exit status: 0 nothing to change, 1 changes and no block, 2 the migration would stop, 3 the database is past the
revisions this preflight reads (it says so in one sentence and reports nothing).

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
from app.services.union_stereo_migration import plan_union_stereo  # noqa: E402


def begin_read_only(session: Session) -> None:
    """Make the session's transaction refuse every write."""
    session.execute(text("SET TRANSACTION READ ONLY"))


def past_supported_revision(session: Session) -> str | None:
    """The database's revision when its schema is later than the one the plan reads, else ``None``."""
    has_role = session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = 'reaction_participant' AND column_name = 'role')"
        )
    )
    return None if has_role else session.scalar(text("SELECT version_num FROM alembic_version"))


def build_report(session: Session) -> dict:
    plan = plan_species_identity_key(session)
    union = plan_union_stereo(session)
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
                "blocked": e.blocked,
            }
            for e in plan.entries
            if e.drawing_changed or e.blocked
        ],
        "union_stereo": {
            "entries_examined": union.examined,
            "changes": [
                {"public_ref": c.public_ref, "old_descriptor": c.old_descriptor, "descriptor": c.descriptor}
                for c in union.changes
            ],
            "kind_changes": [
                {"public_ref": k.public_ref, "old_kind": k.old_kind, "kind": k.kind} for k in union.kind_changes
            ],
            "stops": list(union.stops),
        },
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
    print(f"entries with a changed drawing: {len(report['entry_stereo'])}")
    for e in report["entry_stereo"]:
        print(f"  {e['public_ref']}: {e['old_descriptor']} -> {e['descriptor']} ({'blocked' if e['blocked'] else 'carried'})")
    union = report["union_stereo"]
    print(f"union stereo: {len(union['changes'])} of {union['entries_examined']} entries change, {len(union['stops'])} stops")
    for c in union["changes"]:
        print(f"  {c['public_ref']}: {c['old_descriptor']} -> {c['descriptor']}")
    print(f"species whose stereo kind changes: {len(union['kind_changes'])}")
    for k in union["kind_changes"]:
        print(f"  {k['public_ref']}: {k['old_kind']} -> {k['kind']}")
    for stop in union["stops"]:
        print(f"  stop: {stop}")


def main() -> int:
    from app.api.deps import SessionLocal

    as_json = "--json" in sys.argv[1:]
    with SessionLocal() as session:
        begin_read_only(session)
        revision = past_supported_revision(session)
        if revision is not None:
            session.rollback()
            print(
                f"This database is at revision {revision}, where reaction_participant has no role column: the "
                "species identity revision this preflight reports on was applied before it, so there is nothing to "
                "preflight.",
                file=sys.stderr,
            )
            return 3
        report = build_report(session)
        session.rollback()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    if report["blocks"] or report["union_stereo"]["stops"]:
        return 2
    union = report["union_stereo"]
    return 1 if report["renames"] or report["groups"] or union["changes"] or union["kind_changes"] else 0


if __name__ == "__main__":
    sys.exit(main())
