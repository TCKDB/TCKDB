"""CLI entrypoint: parse an Arkane PDep run into a NetworkPDepUploadRequest.

Dry-run only -- never touches a database or server. Emits the validated
payload as JSON (or, with ``--no-validate``, the raw dict) plus a coverage
report on stderr.

Usage::

    conda run -n tckdb_env python -m scripts.pdep_ingestion.cli RUN_DIR \
        [--out payload.json] [--artifacts] [--network-only] [--no-validate] \
        [--transport-sources sources.json] [--data-root DIR]

The Arkane input gives each species' Lennard-Jones sigma and epsilon but not where they came from. Say so in a
``--transport-sources`` file, a JSON object from species label (as in ``input.py``) to its origin::

    {"N2H4": {"scientific_origin": "computed",
              "literature": {"doi": "10.xxxx/yyyy"},
              "note": "Entry N2H4 of the RMG transport library OneDMinN2."}}

``scientific_origin`` is ``computed``, ``experimental`` or ``estimated``; ``literature`` is a DOI or ISBN, or
``kind`` and ``title`` with the other fields of the upload's literature fragment; ``note`` is optional. Numbers
are never taken from the file. A label the run does not define is an error. A species with parameters in the input
and no entry gets no transport block, is not cited in ``solve.transport_sources``, and is named in the coverage
report; the upload then warns that its Lennard-Jones parameters are not linked.

The one energy-transfer model the run declares for the whole network has its own entry, under the reserved key
``energy_transfer`` (so ``energy_transfer`` cannot be a species label), with the same fields::

    {"energy_transfer": {"scientific_origin": "estimated",
                         "note": "by analogy to N3H5, private communication (J. Jasper, Argonne)"}}

With an entry, the deposit states that origin, literature and note instead of the fixed note; without one it states
no origin. An entry for a run with no energyTransferModel is an error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .builder import build_network_pdep_payload, load_energy_transfer_declaration, load_transport_declaration


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="Arkane run directory")
    parser.add_argument("--out", type=Path, default=None, help="Write JSON payload here")
    parser.add_argument(
        "--artifacts", action="store_true", help="Embed ESS log files as artifacts"
    )
    parser.add_argument(
        "--network-only",
        action="store_true",
        help="Skip species input.py declares but the network does not name",
    )
    parser.add_argument(
        "--no-validate",
        action="store_true",
        help=(
            "Skip Pydantic validation (emit raw dict). The app is still imported to read an IRC log's level "
            "with --artifacts"
        ),
    )
    parser.add_argument(
        "--transport-sources",
        type=Path,
        default=None,
        help="JSON file stating the origin of each species' collision parameters (see the module docstring)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="Directory searched for Log() files and data files not found under RUN_DIR/Data",
    )
    args = parser.parse_args(argv)

    try:
        declaration = load_transport_declaration(args.transport_sources) if args.transport_sources else None
        et_declaration = load_energy_transfer_declaration(args.transport_sources) if args.transport_sources else None
        payload, gap = build_network_pdep_payload(
            args.run_dir,
            include_artifacts=args.artifacts,
            network_only=args.network_only,
            transport_declaration=declaration,
            energy_transfer_declaration=et_declaration,
            data_root=args.data_root,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    # Coverage / gap report on stderr.
    print("=== PDep ingestion coverage ===", file=sys.stderr)
    print(f"species built  ({len(gap.species_built)}): {gap.species_built}", file=sys.stderr)
    if gap.species_skipped:
        print(f"species skipped: {gap.species_skipped}", file=sys.stderr)
    print(f"TS full ab-initio ({len(gap.ts_built)}): {gap.ts_built}", file=sys.stderr)
    if gap.ts_stub_no_geometry:
        print(f"TS stubs (no geometry -> micro_reaction only): {gap.ts_stub_no_geometry}", file=sys.stderr)
    if gap.ts_irc_logs:
        print(f"TS IRC logs attached ({len(gap.ts_irc_logs)}): {gap.ts_irc_logs}", file=sys.stderr)
    print(f"species with statmech ({len(gap.species_with_statmech)}): {gap.species_with_statmech}", file=sys.stderr)
    print(f"torsions emitted for: {gap.torsions_emitted}", file=sys.stderr)
    if gap.treatment_unstated:
        print(
            f"rotor treatment not stated (hindered rotors without a scan calculation): {gap.treatment_unstated}",
            file=sys.stderr,
        )
    print(
        f"transport blocks with a declared origin ({len(gap.transport_declared)}): {gap.transport_declared}",
        file=sys.stderr,
    )
    if gap.transport_undeclared:
        print(
            f"NO TRANSPORT BLOCK (collision parameters in the input, no origin declared) "
            f"({len(gap.transport_undeclared)}): {gap.transport_undeclared}",
            file=sys.stderr,
        )
    if gap.energy_transfer_origin_declared is not None:
        print(
            f"energy-transfer origin declared: {gap.energy_transfer_origin_declared}"
            + ("" if gap.energy_transfer_origin_declared else " (the deposit states no origin)"),
            file=sys.stderr,
        )
    print(f"micro_reactions: {gap.micro_reactions}", file=sys.stderr)
    print(f"channels built: {gap.channels_built}", file=sys.stderr)
    print(
        f"channels well-skipping ({len(gap.channels_well_skipping)}): "
        f"{gap.channels_well_skipping}",
        file=sys.stderr,
    )
    if gap.channels_unmapped:
        print(f"channels unmapped: {gap.channels_unmapped}", file=sys.stderr)
    if gap.channels_duplicate:
        print(f"channels duplicate (skipped): {gap.channels_duplicate}", file=sys.stderr)
    if gap.pdep_non_chebyshev:
        print(f"pdepreaction non-Chebyshev (skipped): {gap.pdep_non_chebyshev}", file=sys.stderr)
    print(f"states: {len(payload['states'])}", file=sys.stderr)
    print(f"channel_kinetics: {len(payload['solve']['channel_kinetics'])}", file=sys.stderr)
    if gap.unstorable_fields:
        print(f"UNSTORABLE (schema gap): {gap.unstorable_fields}", file=sys.stderr)
    else:
        print("UNSTORABLE (schema gap): none", file=sys.stderr)
    if gap.data_files_from_data_root:
        print(f"data files from the data root: {gap.data_files_from_data_root}", file=sys.stderr)
    if gap.followups:
        print(f"FOLLOW-UPS: {gap.followups}", file=sys.stderr)

    validated_ok = None
    if not args.no_validate:
        try:
            from app.schemas.workflows.network_pdep_upload import (
                NetworkPDepUploadRequest,
            )

            request = NetworkPDepUploadRequest.model_validate(payload)
            payload = request.model_dump(mode="json", exclude_none=True)
            validated_ok = True
            print("VALIDATION: PASS (schema-valid NetworkPDepUploadRequest)", file=sys.stderr)
        except Exception as exc:
            validated_ok = False
            print("VALIDATION: FAIL", file=sys.stderr)
            print(repr(exc), file=sys.stderr)

    text = json.dumps(payload, indent=2, sort_keys=False)
    if args.out:
        args.out.write_text(text)
        print(f"wrote payload -> {args.out}", file=sys.stderr)
    else:
        # Only print full payload to stdout when not writing a file, and keep
        # it terse if huge.
        if len(text) < 200_000:
            print(text)
        else:
            print(f"[payload {len(text)} bytes; use --out to write]", file=sys.stderr)

    if validated_ok is False:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
