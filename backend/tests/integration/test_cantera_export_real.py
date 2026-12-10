"""The Cantera YAML export of the CHEMKIN round-trip fixtures, loaded by Cantera 3.2.0.

Each fixture is imported, stored and exported twice, each time as the route of that format assembles it: as
``mechanism.yaml`` and as CHEMKIN files. The YAML file is loaded with ``cantera.Solution``; the CHEMKIN files are
converted by ``ck2yaml`` and loaded too. The two are compared rate by rate and thermo property by thermo property
on a grid of 200 to 3000 K and 0.001 to 100 bar in two non-equimolar mixtures, and the YAML file is compared with
TCKDB's own evaluators on the stored rows.
"""

from __future__ import annotations

import re
from collections import Counter

import pytest
import yaml

from app.api.routes.scientific.export import CanteraExportRequest, mechanism_export
from app.chemistry.arrhenius import arrhenius_k
from app.chemistry.network_kinetics_eval import PlogEntry, evaluate_chebyshev, evaluate_plog
from app.db.models.common import KineticsModelKind
from app.services.consistency.engine import evaluate as evaluate_thermo
from app.services.scientific_read.cantera_serialize import CANTERA_FILE, CanteraOptions, serialize_cantera
from tests.integration import test_chemkin_round_trip as hand
from tests.integration import test_chemkin_round_trip_real as real
from tests.services.scientific_read._cantera_support import (
    GRID_P,
    GRID_T,
    TO_KMOL_M_S,
    WIDE_P,
    WIDE_T,
    cantera,
    compare_routes,
    load_chemkin,
    load_yaml,
    relative,
)

_KINETICS_REF = re.compile(r"kinetics=(\S+)")


def _to_kmol_m_s(units, order: int) -> float:
    """Stored A (or a mol, cm, s value when no unit is stored) to Cantera's kmol, m, s."""
    return TO_KMOL_M_S[units] if units is not None else 1.0e-3 ** (order - 1)


def _evaluator_agreement(gas, record_set) -> tuple[dict[str, float], Counter]:
    """Largest relative difference per stored form between Cantera's rate and TCKDB's evaluator on the stored row."""
    by_ref = {
        selected.kinetics.public_ref: selected.kinetics
        for record in record_set.reaction_records
        for selected in record.kinetics
    }
    worst: dict[str, float] = {}
    compared: Counter = Counter()
    seen: Counter = Counter()
    rows = []
    for i in range(gas.n_reactions):
        rxn = gas.reaction(i)
        ref = _KINETICS_REF.search(rxn.input_data["note"]).group(1)
        rows.append((i, rxn, by_ref[ref], seen[ref]))
        seen[ref] += 1

    def note(form: str, measured: float, expected: float) -> None:
        worst[form] = max(worst.get(form, 0.0), relative(measured, expected))
        compared[form] += 1

    for temperature in GRID_T:
        for pressure in GRID_P:
            gas.TPX = temperature, pressure, dict.fromkeys(gas.species_names, 1.0)
            kf = gas.forward_rate_constants
            bar = pressure / 1.0e5
            for i, rxn, k, term in rows:
                order = int(sum(rxn.reactants.values()))
                kind = k.model_kind
                if kind in (KineticsModelKind.arrhenius, KineticsModelKind.modified_arrhenius):
                    factor = _to_kmol_m_s(k.a_units, order + (1 if k.is_third_body else 0))
                    expected = arrhenius_k(temperature, a=k.a, n=k.n, ea_kj_mol=k.ea_kj_mol, t0_k=k.t0_k) * factor
                    note("third_body" if k.is_third_body else "arrhenius", kf[i], expected)
                elif kind is KineticsModelKind.multi_arrhenius:
                    entry = sorted(k.arrhenius_entries, key=lambda e: e.entry_index)[term]
                    factor = _to_kmol_m_s(entry.a_units or k.a_units, order)
                    note(
                        "multi_arrhenius",
                        kf[i],
                        arrhenius_k(temperature, a=entry.a, n=entry.n, ea_kj_mol=entry.ea_kj_mol) * factor,
                    )
                elif kind is KineticsModelKind.plog:
                    entries = [
                        PlogEntry(e.pressure_bar, e.a * _to_kmol_m_s(e.a_units or k.a_units, order), e.n or 0.0,
                                  e.ea_kj_mol or 0.0)
                        for e in k.plog_entries
                    ]
                    note("plog", kf[i], evaluate_plog(temperature, bar, entries=entries).k)
                elif kind is KineticsModelKind.chebyshev:
                    cb = k.chebyshev
                    if not (cb.tmin_k <= temperature <= cb.tmax_k and cb.pmin_bar <= bar <= cb.pmax_bar):
                        continue
                    flat = [float(v) for row in cb.coefficients for v in (row if isinstance(row, list) else [row])]
                    matrix = [flat[j * cb.n_pressure : (j + 1) * cb.n_pressure] for j in range(cb.n_temperature)]
                    point = evaluate_chebyshev(
                        temperature, bar, coefficients=matrix, tmin_k=cb.tmin_k, tmax_k=cb.tmax_k,
                        pmin_bar=cb.pmin_bar, pmax_bar=cb.pmax_bar,
                    )
                    note("chebyshev", kf[i], point.k * 1.0e-3 ** (order - 1))
                else:
                    # A falloff rate is compared through its two limits; TCKDB has no falloff evaluator.
                    f = k.falloff
                    high = arrhenius_k(temperature, a=k.a, n=k.n, ea_kj_mol=k.ea_kj_mol, t0_k=k.t0_k)
                    low = arrhenius_k(temperature, a=f.low_a, n=f.low_n, ea_kj_mol=f.low_ea_kj_mol)
                    note("falloff_high", rxn.rate.high_rate(temperature), high * _to_kmol_m_s(k.a_units, order))
                    note(
                        "falloff_low",
                        rxn.rate.low_rate(temperature),
                        low * _to_kmol_m_s(f.low_a_units, order + 1),
                    )
    return worst, compared


def _thermo_agreement(gas, record_set) -> tuple[float, int]:
    """Largest difference between Cantera's Cp, H and S of the loaded file and TCKDB's evaluator on the stored fit."""
    ct = cantera()
    by_ref = {sr.species.public_ref: sr.thermos[0].thermo for sr in record_set.species_records if sr.thermos}
    worst, compared = 0.0, 0
    for name in gas.species_names:
        species = gas.species(name)
        ref = re.search(r"ref=(\S+)", species.input_data["note"]).group(1)
        thermo = by_ref[ref]
        representation = "nasa9" if thermo.nasa is None else "nasa7"
        for temperature in GRID_T:
            for quantity, scale in (("cp", 1.0e3), ("h", 1.0e6), ("s", 1.0e3)):
                expected, reason = evaluate_thermo(thermo, representation, temperature, quantity)
                if reason:
                    continue
                measured = getattr(species.thermo, quantity)(temperature) / scale
                reference = ct.gas_constant / 1.0e3 * (temperature / 1.0e3 if quantity == "h" else 1.0)
                worst = max(worst, abs(measured - expected) / reference)
                compared += 1
    return worst, compared


def _database_ids(record_set, files: dict[str, str]) -> list[tuple[str, int]]:
    """Every species id written where a collider is named: before a ``/`` in CHEMKIN, as an efficiency key in YAML."""
    found = []
    for sr in record_set.species_records:
        for member, text in files.items():
            if re.search(rf"(?<![\w.+-]){sr.species.id}(/|: [-0-9.e+]+[,}}])", text):
                found.append((member, sr.species.id))
    return found


def _run(db_session, name: str) -> dict:
    cantera()
    if name == "hand":
        built = hand._import_payloads()[-1]
        species_refs, reaction_refs = hand._persist_and_approve(db_session, built)
        record_set, chemkin = hand._export_chemkin(db_session, species_refs, reaction_refs)
    else:
        built = real._import_payloads(real.CASES[name])[-1]
        species_refs, reaction_refs = real._persist(db_session, built)
        record_set, chemkin = real._export_chemkin(db_session, species_refs, reaction_refs)
    body = CanteraExportRequest(
        seed={"species_refs": sorted(species_refs), "reaction_refs": sorted(reaction_refs)},
        min_review_status=record_set.min_review_status,  # the same records the CHEMKIN export read
        **real.named_refs(db_session, species_refs, reaction_refs),
    )
    record_set, native = mechanism_export(
        body, db_session, options_type=CanteraOptions, serialize=serialize_cantera, include_reference=True
    )
    gas = load_yaml(native)
    rates, rates_compared = _evaluator_agreement(gas, record_set)
    thermo, thermo_compared = _thermo_agreement(gas, record_set)
    return {
        "species": gas.n_species,
        "reactions": gas.n_reactions,
        "types": Counter(r.reaction_type for r in gas.reactions()),
        "transport_model": gas.transport_model,
        "noted": Counter(
            r["type"] for r in yaml.safe_load(native.files[CANTERA_FILE])["reactions"] if "units_assumed=mol,cm,s" in r["note"]
        ),
        "gaps": sorted((g.kind, g.detail) for g in native.gaps),
        "chemkin_gaps": sorted((g.kind, g.detail) for g in chemkin.gaps),
        "lines": (native.reaction_lines, chemkin.reaction_lines),
        "counts": (native.counts(), chemkin.counts()),
        "routes": compare_routes(gas, load_chemkin(chemkin)),
        "database_ids_in_files": _database_ids(record_set, {**native.files, **chemkin.files}),
        "rates": rates,
        "rates_compared": rates_compared,
        "thermo": thermo,
        "thermo_compared": thermo_compared,
    }


_LINEARITY = (
    "transport",
    "linearity assumed nonlinear from atom count: neither a geometry of a calculation the transport cites nor a "
    "linked statmech record states it",
)

#: What Cantera 3.2.0 loads from each fixture's ``mechanism.yaml``.
EXPECTED = {
    "hand": {
        "species": 9,
        "reactions": 7,
        "types": {
            "Arrhenius": 3,
            "three-body-Arrhenius": 1,
            "falloff-Troe": 1,
            "pressure-dependent-Arrhenius": 1,
            "Chebyshev": 1,
        },
        "transport_model": "mixture-averaged",
        "gaps": [_LINEARITY] * 3,
        "units_assumed": {"Chebyshev coefficient units not recorded: written as mol, cm, s values": 1},
        "rate_type_mismatches": [],
        "rates_compared": {
            "arrhenius": 12,
            "multi_arrhenius": 24,
            "third_body": 12,
            "falloff_high": 12,
            "falloff_low": 12,
            "plog": 12,
            "chebyshev": 12,
        },
        "thermo_compared": 108,
    },
    "ammonia": {
        "species": 21,
        "reactions": 64,
        "types": {"Arrhenius": 45, "three-body-Arrhenius": 5, "falloff-Troe": 5, "Chebyshev": 9},
        "transport_model": "mixture-averaged",
        "gaps": [_LINEARITY] * 13,
        "units_assumed": {"Chebyshev coefficient units not recorded: written as mol, cm, s values": 9},
        "rate_type_mismatches": [("Arrhenius", "three-body-Arrhenius")],
        "rates_compared": {
            "arrhenius": 468,
            "multi_arrhenius": 72,
            "third_body": 60,
            "falloff_high": 60,
            "falloff_low": 60,
            "chebyshev": 18,
        },
        "thermo_compared": 252,
    },
    "formic": {
        "species": 123,
        "reactions": 3002,
        "types": {
            "Arrhenius": 1295,
            "three-body-Arrhenius": 10,
            "falloff-Lindemann": 4,
            "falloff-Troe": 8,
            "pressure-dependent-Arrhenius": 10,
            "three-body-pressure-dependent-Arrhenius": 1,
            "Chebyshev": 1674,
        },
        "transport_model": "none",
        "gaps": [],
        "units_assumed": {"Chebyshev coefficient units not recorded: written as mol, cm, s values": 1674},
        "rate_type_mismatches": [("Arrhenius", "three-body-Arrhenius")],
        "rates_compared": {
            "arrhenius": 15180,
            "multi_arrhenius": 360,
            "third_body": 120,
            "falloff_high": 144,
            "falloff_low": 144,
            "plog": 132,
            "chebyshev": 13392,
        },
        "thermo_compared": 1476,
    },
}


def _loads_with_every_species_and_reaction(expected, result):
    assert (result["species"], result["reactions"]) == (expected["species"], expected["reactions"])
    assert dict(result["types"]) == expected["types"]
    assert result["transport_model"] == expected["transport_model"]


def _the_two_formats_write_the_same_reactions_and_gaps(expected, result):
    assert result["lines"] == (expected["reactions"], expected["reactions"])
    assert result["gaps"] == result["chemkin_gaps"]
    assert result["counts"][0] == result["counts"][1]
    assumed = Counter(detail for kind, detail in result["gaps"] if kind == "kinetics_units_assumed")
    assert dict(assumed) == expected["units_assumed"]
    # Every Chebyshev fit of the imported mechanisms is stored without a unit, and each says so in the file.
    assert dict(result["noted"]) == {"Chebyshev": expected["types"]["Chebyshev"]}
    assert sum(assumed.values()) == expected["types"]["Chebyshev"]
    shared = [gap for gap in result["gaps"] if gap[0] != "kinetics_units_assumed"]
    assert shared == expected["gaps"]
    assert result["counts"][0]["gaps"] == len(expected["gaps"]) + sum(assumed.values())


def _the_native_file_and_the_converted_chemkin_export_agree(expected, result):
    """Rate by rate and thermo property by property, against ``ck2yaml`` (strict) of the CHEMKIN files."""
    routes = result["routes"]
    assert (routes["species"], routes["reactions"]) == (expected["species"], expected["reactions"])
    # ck2yaml writes ``A + B + C <=> D + C`` untyped and Cantera reads a three-body reaction with collider C; the
    # native file types it ``elementary``, as stored. The two rate constants are compared like any other.
    assert routes["rate_type_mismatches"] == expected["rate_type_mismatches"]
    # Largest measured on the wide grid: 5.7e-14 (forward rate constant and net rate of progress, formic acid model).
    assert routes["kf"] < 1e-12, routes["kf_reaction"]
    assert routes["net"] < 1e-12
    assert routes["points"] == expected["reactions"] * len(WIDE_T) * len(WIDE_P) * 2
    # The two mixtures give different rates only where a collider efficiency other than 1 is read by name.
    # Measured: 0.22 (hand-written), 0.24 (ammonia), 0.19 (formic acid).
    assert routes["collider_spread"] > 0.1
    assert result["database_ids_in_files"] == []
    # These fixtures store NASA-7 coefficients of at most nine digits, which both writers print exactly.
    assert (routes["cp_R"], routes["h_RT"], routes["s_R"]) == (0.0, 0.0, 0.0)


def _cantera_evaluates_the_file_as_tckdb_s_evaluators_do_the_stored_rows(expected, result):
    assert dict(result["rates_compared"]) == expected["rates_compared"]
    # Largest measured: 4.1e-9 (an Arrhenius rate of the formic acid model at 300 K). The activation energy passes
    # through cal/mol on the way to the file, and its rounding is multiplied by Ea/RT.
    assert max(result["rates"].values()) < 1e-8, result["rates"]
    assert result["thermo_compared"] == expected["thermo_compared"]
    # Cp, H and S in units of R: the file carries every stored digit, so the polynomials are the stored ones.
    assert result["thermo"] < 1e-13


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_cantera_export_of_a_stored_mechanism(db_session, name):
    """One test per mechanism: storing and exporting the formic acid model takes minutes."""
    expected, result = EXPECTED[name], _run(db_session, name)
    _loads_with_every_species_and_reaction(expected, result)
    _the_two_formats_write_the_same_reactions_and_gaps(expected, result)
    _the_native_file_and_the_converted_chemkin_export_agree(expected, result)
    _cantera_evaluates_the_file_as_tckdb_s_evaluators_do_the_stored_rows(expected, result)
