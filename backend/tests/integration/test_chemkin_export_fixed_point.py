"""Export -> import -> export is a fixed point: the second export is the first, record refs aside."""

from __future__ import annotations

import re

from tests._ci_dependency import require_module

require_module("tckdb_chemkin", install="pip install --no-deps -r backend/requirements-adapters.txt")

from tckdb_chemkin.identity import IdentityResolver
from tckdb_chemkin.normalizer import normalize_mechanism
from tckdb_chemkin.parser import parse_mechanism
from tckdb_chemkin.payloads import ImportConfig, build_all_payloads
from tckdb_chemkin.transport import parse_transport_file

from tests.integration.test_chemkin_round_trip import _export_chemkin, _import_payloads, _persist_and_approve

_REF = re.compile(r"ref=\S+")


def _without_refs(files: dict[str, str]) -> dict[str, str]:
    return {name: _REF.sub("ref=", text) for name, text in files.items()}


def _reaction_lines(chem_inp: str) -> list[str]:
    body = chem_inp.split("REACTIONS", 1)[1]
    return [line for line in body.splitlines()[1:] if "=" in line and not line.lstrip().startswith("!")]


def _payloads_from(files: dict[str, str]):
    mech = parse_mechanism(files["chem.inp"], thermo_text=files["therm.dat"])
    mech.transport = parse_transport_file(files["tran.dat"])
    resolver = IdentityResolver()
    resolver.resolve_mechanism(mech)
    return build_all_payloads(
        mech, resolver, ImportConfig(scientific_origin="experimental"), normalized=normalize_mechanism(mech)
    )


def test_export_import_export_is_a_fixed_point(db_session):
    _, _, _, built = _import_payloads()
    first_round = db_session.begin_nested()
    _, first = _export_chemkin(db_session, *_persist_and_approve(db_session, built))
    first_round.rollback()
    db_session.expire_all()

    _, second = _export_chemkin(db_session, *_persist_and_approve(db_session, _payloads_from(first.files)))

    assert len(_reaction_lines(first.files["chem.inp"])) >= len(built.kinetics) > 0
    assert [g for g in second.gaps if g.kind in ("kinetics", "kinetics_direction")] == []
    assert _without_refs(second.files) == _without_refs(first.files)
