"""Stand-in rows and Cantera loaders shared by the Cantera export tests.

Validated against Cantera 3.2.0 (``backend/environment.yml``); the field names are those of the Cantera YAML input
reference at that version (``doc/sphinx/yaml/{general,phases,species,reactions}.md``).
"""

from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

from app.db.models.common import ArrheniusAUnits, KineticsModelKind
from app.services.scientific_read.cantera_serialize import CANTERA_FILE, CanteraOptions, serialize_cantera
from app.services.scientific_read.chemkin_serialize import ChemkinOptions, serialize_chemkin
from tests._ci_dependency import require_module
from tests.services.scientific_read.test_chemkin_serialize_kinetics import (
    _arr_entry,
    _kinetics,
    _reaction,
    _record_set,
    _species,
)

CANTERA_VERSION = "3.2.0"
_CANTERA_INSTALL = "conda install -c conda-forge cantera=3.2.0 (backend/environment.yml)"

#: Temperatures (K) and pressures (Pa) every loaded mechanism is evaluated at.
GRID_T = (300.0, 800.0, 1500.0, 2200.0)
GRID_P = (1.0e4, 101325.0, 1.0e6)

#: The grid the two formats are compared on: 200 to 3000 K and 0.001 to 100 bar.
WIDE_T = (200.0, 300.0, 500.0, 800.0, 1200.0, 1500.0, 2200.0, 3000.0)
WIDE_P = (1.0e2, 1.0e3, 1.0e4, 101325.0, 1.0e6, 1.0e7)


def mixtures(names: list[str]) -> list[dict[str, float]]:
    """Two non-equimolar mixtures of every species: weights of 1 to 10, and the same weights in reverse order.

    A collider efficiency other than 1 then changes the rate, and changes it differently in the two.
    """
    weights = [1.0 + 2.25 * ((7 * i) % 5) for i in range(len(names))]
    return [dict(zip(names, weights, strict=True)), dict(zip(names, reversed(weights), strict=True))]


#: Cantera reports a rate constant in kmol, m, s; a stored A in these units is that number times the factor.
TO_KMOL_M_S = {
    ArrheniusAUnits.per_s: 1.0,
    ArrheniusAUnits.cm3_mol_s: 1.0e-3,
    ArrheniusAUnits.cm3_molecule_s: 6.02214076e23 * 1.0e-3,
    ArrheniusAUnits.m3_mol_s: 1.0e3,
    ArrheniusAUnits.cm6_mol2_s: 1.0e-6,
    ArrheniusAUnits.cm6_molecule2_s: 6.02214076e23**2 * 1.0e-6,
    ArrheniusAUnits.m6_mol2_s: 1.0e6,
}


def cantera():
    """The pinned Cantera: skipped without it locally, a failure on CI."""
    ct = require_module("cantera", install=_CANTERA_INSTALL)
    assert ct.__version__ == CANTERA_VERSION, "revalidate the Cantera export before changing the engine pin"
    return ct


def export_both(species_records, reaction_records, *, include_transport=False, energy_units="cal/mol"):
    """One record set written by both serializers."""
    record_set = _record_set(species_records, reaction_records)
    yaml_export = serialize_cantera(
        record_set, options=CanteraOptions(energy_units=energy_units, include_transport=include_transport)
    )
    chemkin_export = serialize_chemkin(
        record_set, options=ChemkinOptions(energy_units=energy_units, include_transport=include_transport)
    )
    return yaml_export, chemkin_export


def export_yaml(species_records, reaction_records, **options):
    return serialize_cantera(_record_set(species_records, reaction_records), options=CanteraOptions(**options))


def mechanism(export) -> str:
    return export.files[CANTERA_FILE]


def reaction_block(export) -> list[str]:
    """The lines of the ``reactions`` section, without the heading."""
    lines = mechanism(export).splitlines()
    if "reactions:" not in lines:
        return []
    return lines[lines.index("reactions:") + 1 :]


def species_block(export, name: str) -> list[str]:
    """The lines of one species entry."""
    lines = mechanism(export).splitlines()
    start = lines.index(f'- name: "{name}"')
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith("  ")), len(lines))
    return lines[start:end]


def load_yaml(export):
    """The exported ``mechanism.yaml`` as a ``cantera.Solution``."""
    ct = cantera()
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, CANTERA_FILE)
        with open(path, "w") as fh:
            fh.write(mechanism(export))
        return ct.Solution(path)


def load_chemkin(export):
    """The exported CHEMKIN files converted by ``ck2yaml`` (strict) and loaded."""
    ct = cantera()
    from cantera import ck2yaml

    with tempfile.TemporaryDirectory() as tmp:
        paths = {}
        for name, content in export.files.items():
            paths[name] = os.path.join(tmp, name)
            with open(paths[name], "w") as fh:
                fh.write(content)
        out = os.path.join(tmp, "from_chemkin.yaml")
        ck2yaml.convert(
            input_file=paths["chem.inp"],
            thermo_file=paths.get("therm.dat"),
            transport_file=paths.get("tran.dat"),
            out_name=out,
            quiet=True,
            permissive=False,
        )
        return ct.Solution(out)


def relative(a: float, b: float) -> float:
    scale = max(abs(a), abs(b))
    return 0.0 if scale == 0.0 else abs(a - b) / scale


def _sides(rxn) -> tuple[dict, dict]:
    """Reactants and products with a named collider counted on both sides.

    Cantera reads an untyped ``A + B + C <=> D + C`` as a three-body reaction with collider ``C`` and drops ``C``
    from both sides; the native file types the same reaction ``elementary`` and keeps it. The rate law is the same.
    """
    reactants, products = dict(rxn.reactants), dict(rxn.products)
    collider = rxn.third_body.name if rxn.third_body is not None else "M"
    if collider != "M" and not rxn.reaction_type.startswith("falloff"):
        reactants[collider] = reactants.get(collider, 0.0) + 1.0
        products[collider] = products.get(collider, 0.0) + 1.0
    return reactants, products


def compare_routes(gas_yaml, gas_chemkin) -> dict:
    """Largest differences between the native YAML and the ``ck2yaml`` conversion of the CHEMKIN export.

    Species are matched by name and reactions by position: both files are written from one plan, in one order.
    Thermo is compared as Cp/R, H/RT and S/R per species; kinetics as the forward rate constant and the net rate
    of progress per reaction, in two non-equimolar mixtures at every point of the wide grid. ``collider_spread``
    is the largest relative change of a forward rate constant between the two mixtures at one temperature and
    pressure: it is zero unless a collider efficiency other than 1 is read.
    """
    ct = cantera()
    assert gas_yaml.species_names == gas_chemkin.species_names
    assert gas_yaml.n_reactions == gas_chemkin.n_reactions
    for i in range(gas_yaml.n_reactions):
        ours, theirs = gas_yaml.reaction(i), gas_chemkin.reaction(i)
        assert (*_sides(ours), ours.reversible, ours.duplicate) == (
            *_sides(theirs),
            theirs.reversible,
            theirs.duplicate,
        ), ours.equation
    worst = {"cp_R": 0.0, "h_RT": 0.0, "s_R": 0.0, "kf": 0.0, "net": 0.0, "kf_reaction": None}
    worst["collider_spread"], worst["points"] = 0.0, 0
    compositions = mixtures(gas_yaml.species_names)
    rate_types = []
    for i in range(gas_yaml.n_reactions):
        rate_types.append((gas_yaml.reaction(i).reaction_type, gas_chemkin.reaction(i).reaction_type))
    for temperature in WIDE_T:
        for name in gas_yaml.species_names:
            a, b = gas_yaml.species(name).thermo, gas_chemkin.species(name).thermo
            if not (a.min_temp <= temperature <= a.max_temp):
                continue
            rt = ct.gas_constant * temperature
            worst["cp_R"] = max(worst["cp_R"], relative(a.cp(temperature), b.cp(temperature)))
            worst["h_RT"] = max(worst["h_RT"], abs(a.h(temperature) - b.h(temperature)) / rt)
            worst["s_R"] = max(worst["s_R"], abs(a.s(temperature) - b.s(temperature)) / ct.gas_constant)
        for pressure in WIDE_P:
            per_mixture = []
            for composition in compositions:
                for gas in (gas_yaml, gas_chemkin):
                    gas.TPX = temperature, pressure, composition
                kf_a, kf_b = gas_yaml.forward_rate_constants, gas_chemkin.forward_rate_constants
                net_a, net_b = gas_yaml.net_rates_of_progress, gas_chemkin.net_rates_of_progress
                fwd_a = gas_yaml.forward_rates_of_progress
                per_mixture.append(kf_a)
                for i in range(gas_yaml.n_reactions):
                    difference = relative(kf_a[i], kf_b[i])
                    if difference > worst["kf"]:
                        worst["kf"], worst["kf_reaction"] = difference, gas_yaml.reaction(i).equation
                    # The net rate is a difference of two rates, so it is compared on the scale of the forward one.
                    scale = max(abs(fwd_a[i]), abs(net_a[i]), 1e-300)
                    worst["net"] = max(worst["net"], abs(net_a[i] - net_b[i]) / scale)
                    worst["points"] += 1
            for first, second in zip(*per_mixture, strict=True):
                worst["collider_spread"] = max(worst["collider_spread"], relative(first, second))
    worst["rate_type_mismatches"] = sorted({pair for pair in rate_types if pair[0] != pair[1]})
    worst["species"] = gas_yaml.n_species
    worst["reactions"] = gas_yaml.n_reactions
    return worst


# ---------------------------------------------------------------------------
# Stand-in rows
# ---------------------------------------------------------------------------


def world():
    """H, O2, HO2, N2 and Ar, each with a constant-Cp NASA-7 thermo and no transport."""
    return [
        _species(1, "[H]", "H"),
        _species(2, "[O][O]", "O2"),
        _species(3, "[O]O", "HO2"),
        _species(4, "N#N", "N2"),
        _species(5, "[Ar]", "Ar"),
    ]


def rate(direction="forward", **kw):
    base = {
        "model_kind": KineticsModelKind.modified_arrhenius,
        "a": 1.0e12,
        "a_units": ArrheniusAUnits.cm3_mol_s,
        "n": 0.5,
        "ea_kj_mol": 10.0,
        "direction": direction,
        # Stated, so a stand-in rate is written ``<=>`` without a ``kinetics_reversible`` gap.
        "reversible": True,
    }
    base.update(kw)
    return _kinetics(**base)


def efficiency(species_id: int, value: float) -> SimpleNamespace:
    return SimpleNamespace(collider_species_id=species_id, efficiency=value)


def falloff(**kw) -> SimpleNamespace:
    base = {
        "low_a": 1.0e16,
        "low_a_units": ArrheniusAUnits.cm6_mol2_s,
        "low_n": -1.0,
        "low_ea_kj_mol": 2.0,
        "troe_alpha": None,
        "troe_t3": None,
        "troe_t1": None,
        "troe_t2": None,
        "sri_a": None,
        "sri_b": None,
        "sri_c": None,
        "sri_d": None,
        "sri_e": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def plog_entry(
    index: int, pressure_bar: float, a: float, n: float, ea_kj_mol: float, *, term_index: int = 0
) -> SimpleNamespace:
    """One PLOG entry; a ``multi_plog`` term is numbered from 1, a plain table is term 0."""
    return SimpleNamespace(
        term_index=term_index,
        entry_index=index,
        pressure_bar=pressure_bar,
        a=a,
        a_units=ArrheniusAUnits.cm3_mol_s,
        n=n,
        ea_kj_mol=ea_kj_mol,
    )


def chebyshev(**kw) -> SimpleNamespace:
    base = {
        "n_temperature": 2,
        "n_pressure": 2,
        "tmin_k": 300.0,
        "tmax_k": 2500.0,
        "pmin_bar": 0.01,
        "pmax_bar": 100.0,
        "coefficients": [[8.0, 0.5], [0.25, -0.125]],
    }
    base.update(kw)
    return SimpleNamespace(**base)


def transport(**kw) -> SimpleNamespace:
    base = {
        "sigma_angstrom": 3.458,
        "epsilon_over_k_k": 107.4,
        "dipole_debye": None,
        "polarizability_angstrom3": None,
        "rotational_relaxation": None,
    }
    base.update(kw)
    base.setdefault("public_ref", "trn_fake")
    return SimpleNamespace(transport=SimpleNamespace(**base), license=None, reference=None)


__all__ = [
    "CANTERA_VERSION",
    "GRID_P",
    "GRID_T",
    "TO_KMOL_M_S",
    "WIDE_P",
    "WIDE_T",
    "_arr_entry",
    "_reaction",
    "cantera",
    "chebyshev",
    "compare_routes",
    "efficiency",
    "export_both",
    "export_yaml",
    "falloff",
    "load_chemkin",
    "load_yaml",
    "mechanism",
    "mixtures",
    "plog_entry",
    "rate",
    "reaction_block",
    "relative",
    "species_block",
    "transport",
    "world",
]
