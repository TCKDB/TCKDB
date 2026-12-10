"""The CHEMKIN and the Cantera export write, withhold and list the same records.

Each case is one malformed or edge record beside a control reaction. Both formats must write the same species and
reactions, report the same gaps in the same words and load into Cantera as the same mechanism. The cases under
``DIFFERENCES`` are the ones a format cannot express; each is named in the export guide.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.chemistry.network_kinetics_eval import evaluate_chebyshev
from app.db.models.common import ArrheniusAUnits, KineticsModelKind, MoleculeKind
from app.services.scientific_read.chemkin_serialize import validate_chemkin_mechanism
from tests.services.scientific_read._cantera_support import (
    TO_KMOL_M_S,
    WIDE_P,
    WIDE_T,
    _arr_entry,
    _reaction,
    chebyshev,
    compare_routes,
    efficiency,
    export_both,
    falloff,
    load_chemkin,
    load_yaml,
    mechanism,
    plog_entry,
    rate,
    transport,
    world,
)
from tests.services.scientific_read.test_cantera_serialize import (
    _chebyshev,
    _falloff_rate,
    _nasa9_interval,
    _plog,
    _third_body,
)
from tests.services.scientific_read.test_chemkin_serialize_kinetics import _species

GUIDE = Path(__file__).resolve().parents[4] / "docs" / "guides" / "exporting_a_mechanism.md"

ALL = ["H1", "O2", "H1O2", "N2", "Ar1"]
NO_ENTRY = "a participant has no species entry in the file (see its composition or thermo gap)"
NO_TRANSPORT_ENTRY = "no species entry to carry the transport record (see its composition or thermo gap)"
NO_TRANSPORT_RECORD = "no transport record, and other species of the file have one"
A_ASSUMED = "A units not recorded: written as the mol, cm, s value"
CHEBYSHEV_ASSUMED = "Chebyshev coefficient units not recorded: written as mol, cm, s values"


def _control():
    return _reaction(["O2-e", "Ar-e"], ["Ar-e", "O2-e"], rate(), ref="R0")


def _one(kinetics, *, sides=(["H-e", "O2-e"], ["HO2-e"]), species=None, **options):
    """The control reaction and one reaction ``R1`` with ``kinetics`` over the five-species world."""
    return species or world(), [_control(), _reaction(*sides, kinetics, ref="R1")], options


def _without_thermo(index):
    species = world()
    species[index].thermos = []
    return species


def _changed(index, **fields):
    species = world()
    for name, value in fields.items():
        owner, attribute = name.split("__")
        setattr(getattr(species[index], owner), attribute, value)
    return species


def _liquid():
    species = world()
    species[2].thermos[0].thermo.phase = "liquid"
    return species


def _with_transport(index, record, *, thermo=True):
    species = world()
    species[0].transports = [transport()]
    species[index].transports = [record]
    if not thermo:
        species[index].thermos = []
    return species


def _all_with_transport():
    species = world()
    for sr in species:
        sr.transports = [transport()]
    return species


def _ions():
    """H+, OH- and H2O, as ``H+ + OH- -> H2O``."""
    cation, anion, water = _species(1, "[H+]", "Hp"), _species(2, "[OH-]", "OHm"), _species(3, "O", "H2O")
    cation.species.charge, anion.species.charge = 1, -1
    return [cation, anion, water], [_reaction(["Hp-e", "OHm-e"], ["H2O-e"], rate(), ref="R1")], {}


def _wide(smiles, *, charge=0):
    """The world and one species whose composition does not fit the four fixed element fields of a NASA-7 card."""
    species = [*world(), _species(6, smiles, "X")]
    species[5].species.charge = charge
    return species, [_control(), _reaction(["X-e"], ["X-e"], rate(a_units=ArrheniusAUnits.per_s), ref="R1")], {}


def _two_entries_of_one_collider():
    """The world and a second entry of N2: one species, two entries in the file, and a rate with N2 as collider."""
    species = world()
    second = _species(6, "N#N", "N2b")
    second.species = species[3].species
    return [*species, second], [_control(), _reaction(["H-e", "O2-e"], ["HO2-e"], _third_body(), ref="R1")], {}


def _free_electron():
    species = [*world(), _species(6, "", "e", MoleculeKind.electron)]
    species[5].species.charge = -1
    return species, [_control(), _reaction(["H-e", "e-e"], ["H-e", "e-e"], rate(), ref="R1")], {}


def _isotopologue():
    species = world()
    species[0].species_entry.isotope_key = "[2H]"
    return species, [_control(), _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")], {}


#: case -> (builder, species in the file, reaction lines, [(kind, ref, detail)]).
CASES = {
    "a plain rate": (lambda: _one(rate()), ALL, 2, []),
    "a third-body rate with efficiencies": (lambda: _one(_third_body()), ALL, 2, []),
    "a collider with two entries in the file": (_two_entries_of_one_collider, [*ALL, "N2-2"], 2, []),
    "a Troe rate": (
        lambda: _one(_falloff_rate(KineticsModelKind.troe, troe_alpha=0.6, troe_t3=100.0, troe_t1=1000.0)),
        ALL,
        2,
        [],
    ),
    "a PLOG rate": (lambda: _one(_plog()), ALL, 2, []),
    "a Chebyshev rate": (lambda: _one(_chebyshev()), ALL, 2, []),
    "a Chebyshev rate in molecule units": (
        lambda: _one(_chebyshev(a_units=ArrheniusAUnits.cm3_molecule_s)),
        ALL,
        2,
        [],
    ),
    "a sum of two terms": (
        lambda: _one(
            rate(
                model_kind=KineticsModelKind.multi_arrhenius,
                a=None,
                arrhenius_entries=[
                    _arr_entry(1, 1.0e12, 0.0, 5.0),
                    _arr_entry(2, 2.0e10, 0.5, 1.0),
                ],
            )
        ),
        ALL,
        3,
        [],
    ),
    "no direction": (
        lambda: _one(rate(None)),
        ALL,
        1,
        [("kinetics_direction", "R1-e", "direction not recorded: no line written")],
    ),
    "reversible not stated": (
        lambda: _one(rate(reversible=None)),
        ALL,
        2,
        [("kinetics_reversible", "R1-e", "reversible not stated: written <=> (assumed)")],
    ),
    "an irreversible rate": (lambda: _one(rate(reversible=False)), ALL, 2, []),
    "a sum with no term": (
        lambda: _one(rate(model_kind=KineticsModelKind.multi_arrhenius, arrhenius_entries=[])),
        ALL,
        1,
        [("kinetics", "R1-e", "multi_arrhenius kinetics has no Arrhenius terms")],
    ),
    "no pre-exponential factor": (
        lambda: _one(rate(a=None)),
        ALL,
        1,
        [("kinetics", "R1-e", "no pre-exponential factor recorded")],
    ),
    "an infinite A": (
        lambda: _one(rate(a=float("inf"))),
        ALL,
        1,
        [("kinetics", "R1-e", "A / T0**n is not finite for T0=1.0, n=0.5")],
    ),
    "an efficiency that is not a number": (
        lambda: _one(rate(is_third_body=True, third_body_efficiencies=[efficiency(4, float("nan"))])),
        ALL,
        1,
        [("kinetics", "R1-e", "a rate parameter is missing or not finite")],
    ),
    "efficiencies with no third body": (
        lambda: _one(rate(third_body_efficiencies=[efficiency(4, 2.0)])),
        ALL,
        1,
        [
            (
                "kinetics",
                "R1-e",
                "collider efficiencies on a rate with no third body cannot be written to a mechanism file",
            )
        ],
    ),
    "a third-body PLOG rate": (
        lambda: _one(SimpleNamespace(**{**vars(_plog()), "is_third_body": True})),
        ALL,
        1,
        [("kinetics", "R1-e", "a third-body PLOG or Chebyshev rate cannot be written to a mechanism file")],
    ),
    "a third-body Chebyshev rate": (
        lambda: _one(_chebyshev(is_third_body=True)),
        ALL,
        1,
        [("kinetics", "R1-e", "a third-body PLOG or Chebyshev rate cannot be written to a mechanism file")],
    ),
    "a collider that is not in the export": (
        lambda: _one(rate(is_third_body=True, third_body_efficiencies=[efficiency(99, 2.0)])),
        ALL,
        1,
        [("kinetics", "R1-e", "a third-body collider has no species entry in the file")],
    ),
    "a collider with no thermo": (
        lambda: _one(
            rate(is_third_body=True, third_body_efficiencies=[efficiency(4, 2.0)]), species=_without_thermo(3)
        ),
        ["H1", "O2", "H1O2", "Ar1"],
        1,
        [
            ("thermo_nasa", "N2-e", "no thermo record"),
            ("kinetics", "R1-e", "a third-body collider has no species entry in the file"),
        ],
    ),
    "a Troe rate without T3": (
        lambda: _one(_falloff_rate(KineticsModelKind.troe, troe_alpha=0.6, troe_t1=1000.0)),
        ALL,
        1,
        [("kinetics", "R1-e", "Troe record lacks alpha, T3 or T1")],
    ),
    "an SRI rate without c": (
        lambda: _one(_falloff_rate(KineticsModelKind.sri, sri_a=0.5, sri_b=1.0)),
        ALL,
        1,
        [("kinetics", "R1-e", "SRI record lacks a, b or c")],
    ),
    "an SRI rate with d and no e": (
        lambda: _one(_falloff_rate(KineticsModelKind.sri, sri_a=0.5, sri_b=1.0, sri_c=2.0, sri_d=0.1)),
        ALL,
        1,
        [("kinetics", "R1-e", "SRI record states only one of d and e")],
    ),
    "a falloff rate with no low-pressure limit": (
        lambda: _one(rate(model_kind=KineticsModelKind.lindemann)),
        ALL,
        1,
        [("kinetics", "R1-e", "falloff record has no low-pressure limit")],
    ),
    "a low-pressure A with no unit": (
        lambda: _one(rate(model_kind=KineticsModelKind.lindemann, falloff=falloff(low_a_units=None))),
        ALL,
        1,
        [
            (
                "kinetics",
                "R1-e",
                "low-pressure A units not recorded: its unit is of another order than the high-pressure A's and "
                "is not taken from it",
            )
        ],
    ),
    "a falloff rate of two signs": (
        lambda: _one(
            rate(
                model_kind=KineticsModelKind.lindemann,
                a=1.0e13,
                a_units=ArrheniusAUnits.per_s,
                falloff=falloff(low_a=-1.0e16, low_a_units=ArrheniusAUnits.cm3_mol_s),
            ),
            sides=(["HO2-e"], ["H-e", "O2-e"]),
        ),
        ALL,
        1,
        [("kinetics", "R1-e", "the high- and low-pressure A have opposite signs: a falloff rate is of one sign")],
    ),
    "a PLOG rate with no entry": (
        lambda: _one(rate(model_kind=KineticsModelKind.plog, a=None)),
        ALL,
        1,
        [("kinetics", "R1-e", "PLOG record has no pressure entries")],
    ),
    "a PLOG rate that is negative at one pressure": (
        lambda: _one(
            rate(
                model_kind=KineticsModelKind.plog,
                a=None,
                plog_entries=[plog_entry(1, 0.1, 1.0e10, 0.0, 5.0), plog_entry(2, 10.0, -1.0e11, 0.1, 6.0)],
            )
        ),
        ALL,
        1,
        [
            (
                "kinetics",
                "R1-e",
                "the PLOG rate at 10.0 bar is not positive at 200.0 K: a mechanism reader refuses the reaction",
            )
        ],
    ),
    "a Chebyshev rate with no block": (
        lambda: _one(rate(model_kind=KineticsModelKind.chebyshev, a=None, chebyshev=None)),
        ALL,
        1,
        [("kinetics", "R1-e", "Chebyshev record has no coefficient block")],
    ),
    "a Chebyshev matrix of the wrong shape": (
        lambda: _one(
            rate(model_kind=KineticsModelKind.chebyshev, a=None, chebyshev=chebyshev(coefficients=[[8.0, 0.5]]))
        ),
        ALL,
        1,
        [("kinetics", "R1-e", "Chebyshev coefficients are not an n_temperature x n_pressure matrix")],
    ),
    "a Chebyshev rate without its pressure range": (
        lambda: _one(rate(model_kind=KineticsModelKind.chebyshev, a=None, chebyshev=chebyshev(pmax_bar=None))),
        ALL,
        1,
        [("kinetics", "R1-e", "Chebyshev record lacks its temperature or pressure range")],
    ),
    "a reference temperature out of range": (
        lambda: _one(rate(t0_k=1.0e300, n=5.0)),
        ALL,
        1,
        [
            (
                "kinetics",
                "R1-e",
                "A / T0**n is out of numeric range for T0=1e+300, n=5.0",
            )
        ],
    ),
    "an A with no unit": (
        lambda: _one(rate(a_units=None)),
        ALL,
        2,
        [("kinetics_units_assumed", "R1-e", A_ASSUMED)],
    ),
    "Chebyshev coefficients with no unit": (
        lambda: _one(_chebyshev(a_units=None)),
        ALL,
        2,
        [("kinetics_units_assumed", "R1-e", CHEBYSHEV_ASSUMED)],
    ),
    "a PLOG entry with no unit": (
        lambda: _one(
            rate(
                model_kind=KineticsModelKind.plog,
                a=None,
                a_units=None,
                plog_entries=[SimpleNamespace(**{**vars(plog_entry(1, 0.1, 1.0e10, 0.0, 5.0)), "a_units": None})],
            )
        ),
        ALL,
        2,
        [("kinetics_units_assumed", "R1-e", A_ASSUMED)],
    ),
    "a side with no participant": (
        lambda: _one(rate(), sides=([], ["HO2-e"])),
        ALL,
        1,
        [("kinetics", "R1-e", "a side of the reaction has no participant")],
    ),
    "a participant with no thermo": (
        lambda: _one(rate(), species=_without_thermo(2)),
        ["H1", "O2", "N2", "Ar1"],
        1,
        [("thermo_nasa", "HO2-e", "no thermo record"), ("kinetics", "R1-e", NO_ENTRY)],
    ),
    "a participant with liquid thermo": (
        lambda: _one(rate(), species=_liquid()),
        ["H1", "O2", "N2", "Ar1"],
        1,
        [
            ("thermo_nasa", "HO2-e", "a mechanism file requires gas phase"),
            ("kinetics", "R1-e", NO_ENTRY),
        ],
    ),
    "a participant whose structure does not parse": (
        lambda: _one(rate(), species=_changed(2, species__smiles="not a smiles")),
        ["H1", "O2", "N2", "Ar1"],
        1,
        [
            ("composition", "HO2-e", "cannot parse SMILES for elemental composition: 'not a smiles'"),
            ("kinetics", "R1-e", NO_ENTRY),
        ],
    ),
    "a pseudo-species participant": (
        lambda: _one(rate(), species=_changed(2, species__kind=MoleculeKind.pseudo)),
        ["H1", "O2", "N2", "Ar1"],
        1,
        [("composition", "HO2-e", "a pseudo-species has no atom-resolved composition"), ("kinetics", "R1-e", NO_ENTRY)],
    ),
    "a free electron participant": (
        _free_electron,
        ALL,
        1,
        [("composition", "e-e", "a free electron is not written by this export"), ("kinetics", "R1-e", NO_ENTRY)],
    ),
    "an isotope-labelled species": (
        _isotopologue,
        ALL,
        2,
        [
            (
                "composition",
                "H-e",
                "isotope labels are not written: the composition names the elements, not their isotopes",
            )
        ],
    ),
    "ions": (_ions, ["H1", "H1O1", "H2O1"], 1, []),
    "a species of five elements": (lambda: _wide("OC(F)Cl"), [*ALL, "C1H2O1F1Cl1"], 2, []),
    "an ion of four elements": (lambda: _wide("[O-]C(F)Cl", charge=-1), [*ALL, "C1H1O1F1Cl1"], 2, []),
    "a species of more than 999 hydrogens": (lambda: _wide("C" * 600), [*ALL, "C600H1202"], 2, []),
    "transport on a species with no thermo": (
        lambda: _one(rate(), species=_with_transport(3, transport(), thermo=False), include_transport=True),
        ["H1", "O2", "H1O2", "Ar1"],
        2,
        [
            ("thermo_nasa", "N2-e", "no thermo record"),
            ("transport", "O2-e", NO_TRANSPORT_RECORD),
            ("transport", "HO2-e", NO_TRANSPORT_RECORD),
            ("transport", "Ar-e", NO_TRANSPORT_RECORD),
            ("transport", "N2-e", NO_TRANSPORT_ENTRY),
        ],
    ),
    "transport for some species": (
        lambda: _one(rate(), species=_with_transport(3, transport()), include_transport=True),
        ALL,
        2,
        [
            ("transport", "O2-e", NO_TRANSPORT_RECORD),
            ("transport", "HO2-e", NO_TRANSPORT_RECORD),
            ("transport", "Ar-e", NO_TRANSPORT_RECORD),
        ],
    ),
    "transport for every species": (
        lambda: _one(rate(), species=_all_with_transport(), include_transport=True),
        ALL,
        2,
        [
            (
                "transport",
                "HO2-e",
                "linearity assumed nonlinear from atom count: neither a geometry of a calculation the transport "
                "cites nor a linked statmech record states it",
            )
        ],
    ),
    "transport without the Lennard-Jones pair": (
        lambda: _one(rate(), species=_with_transport(3, transport(sigma_angstrom=None)), include_transport=True),
        ALL,
        2,
        [
            ("transport", "N2-e", "selected transport lacks the LJ sigma/epsilon pair"),
            ("transport", "O2-e", NO_TRANSPORT_RECORD),
            ("transport", "HO2-e", NO_TRANSPORT_RECORD),
            ("transport", "Ar-e", NO_TRANSPORT_RECORD),
        ],
    ),
}

#: Cases in which transport is written for some species of the file only.
PARTIAL_TRANSPORT = {
    "transport on a species with no thermo",
    "transport for some species",
    "transport without the Lennard-Jones pair",
}


def _details(export) -> list[tuple[str, str, str]]:
    return [(g.kind, g.ref, g.detail) for g in export.gaps]


def _chemkin_species(export) -> list[str]:
    lines = export.files["chem.inp"].splitlines()
    return [line.split()[0] for line in lines[lines.index("SPECIES") + 1 : lines.index("END", lines.index("SPECIES"))]]


def _yaml_species(export) -> list[str]:
    return yaml.safe_load(mechanism(export))["phases"][0]["species"]


@pytest.mark.parametrize("case", list(CASES))
def test_both_formats_write_withhold_and_list_the_same_records(case):
    build, species, reaction_lines, gaps = CASES[case]
    species_records, reactions, options = build()

    native, chemkin = export_both(species_records, reactions, **options)

    assert _details(native) == _details(chemkin) == gaps
    assert _yaml_species(native) == _chemkin_species(chemkin) == species
    assert native.reaction_lines == chemkin.reaction_lines == reaction_lines
    assert native.counts() == chemkin.counts()
    assert (native.species, native.species_entries) == (chemkin.species, chemkin.species_entries)
    assert native.reactions_with_kinetics == chemkin.reactions_with_kinetics
    assert native.planned_reaction_lines == chemkin.planned_reaction_lines
    assert native.transport["reason_code"] == chemkin.transport["reason_code"]
    partial = case in PARTIAL_TRANSPORT
    assert (chemkin.transport["reason_code"] == "not_every_species_has_transport") is partial
    if partial:
        # A partial tran.dat is not written; the native file keeps the entries it has and names no transport model.
        assert (native.transport["written"], chemkin.transport["written"]) == (True, False)
        assert "  transport:" in mechanism(native) and "  transport: mixture-averaged" not in mechanism(native)
    else:
        assert native.transport["written"] == chemkin.transport["written"]
    assert ("tran.dat" in chemkin.files) is chemkin.transport["written"]
    validate_chemkin_mechanism(chemkin.files)

    gas_native, gas_chemkin = load_yaml(native), load_chemkin(chemkin)
    worst = compare_routes(gas_native, gas_chemkin)
    assert (worst["species"], worst["reactions"]) == (len(species), reaction_lines)
    assert worst["rate_type_mismatches"] == []
    assert worst["kf"] < 1e-7 and worst["net"] < 1e-7
    assert [sp.charge for sp in gas_native.species()] == [sp.charge for sp in gas_chemkin.species()]
    assert [sp.composition for sp in gas_native.species()] == [sp.composition for sp in gas_chemkin.species()]


def test_a_composition_wider_than_the_card_fields_is_written_in_the_extended_form():
    _, chemkin = export_both(*_wide("[O-]C(F)Cl", charge=-1)[:2])
    card = chemkin.files["therm.dat"].split("! C1H1O1F1Cl1")[1].splitlines()[1:6]
    assert card[0] == "C1H1O1F1Cl1" + " " * 33 + "G   200.000  3500.000 1000.00      1&"
    assert card[1] == "O 1 C 1 F 1 CL 1 H 1 E 1"
    assert [line[79] for line in card[2:]] == ["2", "3", "4"]
    # A composition that fits keeps the fixed fields, and no continuation line.
    fits = chemkin.files["therm.dat"].split("! H1O2")[1].splitlines()[1:3]
    assert fits[0][24:44] == "O   2H   1" + " " * 10
    assert not fits[0].endswith("&") and fits[1][79] == "2"


def test_a_partial_tran_dat_is_not_written_and_the_manifest_counts_the_lines():
    species_records, reactions, options = CASES["transport for some species"][0]()
    native, chemkin = export_both(species_records, reactions, **options)
    assert sorted(chemkin.files) == ["chem.inp", "therm.dat"]
    assert chemkin.transport == {
        "written": False,
        "reason_code": "not_every_species_has_transport",
        "reason": (
            "no tran.dat was written because a transport line could be written for 2 of 5 species, and a reader "
            "needs one for every species of the mechanism (see the transport gaps)"
        ),
    }
    assert native.transport["written"] is True
    assert [sp.name for sp in load_yaml(native).species() if sp.transport is not None] == ["H1", "N2"]


def test_a_collider_with_two_entries_in_the_file_is_written_once_per_entry():
    species_records, reactions, options = _two_entries_of_one_collider()
    native, chemkin = export_both(species_records, reactions, **options)
    assert "    N2/2.00000000E+00/ N2-2/2.00000000E+00/ Ar1/5.00000000E-01/" in chemkin.files["chem.inp"].splitlines()
    assert yaml.safe_load(mechanism(native))["reactions"][1]["efficiencies"] == {"N2": 2.0, "N2-2": 2.0, "Ar1": 0.5}
    for gas in (load_yaml(native), load_chemkin(chemkin)):
        assert gas.reaction(1).third_body.efficiencies == {"N2": 2.0, "N2-2": 2.0, "Ar1": 0.5}


#: A units -> (the stored coefficient ``a00`` becomes ``a00 + log10(factor)`` in mol, cm, s; consumed side; produced side).
CHEBYSHEV_UNITS = {
    ArrheniusAUnits.per_s: (1.0, ["HO2-e"], ["H-e", "O2-e"]),
    ArrheniusAUnits.cm3_mol_s: (1.0, ["H-e", "O2-e"], ["HO2-e"]),
    ArrheniusAUnits.cm3_molecule_s: (6.02214076e23, ["H-e", "O2-e"], ["HO2-e"]),
    ArrheniusAUnits.m3_mol_s: (1.0e6, ["H-e", "O2-e"], ["HO2-e"]),
    ArrheniusAUnits.cm6_mol2_s: (1.0, ["H-e", "H-e", "O2-e"], ["H2O2-e"]),
    ArrheniusAUnits.cm6_molecule2_s: (6.02214076e23**2, ["H-e", "H-e", "O2-e"], ["H2O2-e"]),
    ArrheniusAUnits.m6_mol2_s: (1.0e12, ["H-e", "H-e", "O2-e"], ["H2O2-e"]),
}
CHEBYSHEV_FIT = {
    "n_temperature": 3,
    "n_pressure": 2,
    "tmin_k": 290.0,
    "tmax_k": 3100.0,
    "pmin_bar": 0.0007,
    "pmax_bar": 130.0,
    "coefficients": [[8.123456789012345, 0.5123456789012345], [-1.0987654321098765, 0.1], [0.2, -0.05]],
}


def test_every_a_unit_has_a_chebyshev_case():
    assert set(CHEBYSHEV_UNITS) == set(ArrheniusAUnits)


@pytest.mark.parametrize("direction", ["forward", "reverse"])
@pytest.mark.parametrize("units", list(CHEBYSHEV_UNITS), ids=lambda u: u.value)
def test_a_chebyshev_fit_in_any_unit_is_the_stored_fit_in_both_formats(units, direction):
    factor, consumed, produced = CHEBYSHEV_UNITS[units]
    fit = chebyshev(**{**CHEBYSHEV_FIT, "coefficients": [list(row) for row in CHEBYSHEV_FIT["coefficients"]]})
    record = rate(direction, model_kind=KineticsModelKind.chebyshev, a=None, n=None, ea_kj_mol=None,
                  a_units=units, chebyshev=fit)
    # A reverse record is the rate of the entry's products: the entry is written the other way round.
    sides = (consumed, produced) if direction == "forward" else (produced, consumed)

    species = [*world(), _species(6, "OO", "H2O2")]
    native, chemkin = export_both(species, [_reaction(*sides, record, ref="R1")])

    assert _details(native) == _details(chemkin) == []
    a00 = CHEBYSHEV_FIT["coefficients"][0][0] + math.log10(factor)
    assert yaml.safe_load(mechanism(native))["reactions"][0]["data"][0] == [a00, 0.5123456789012345]
    assert f"    CHEB / 3 2 {a00:.16E} 5.1234567890123450E-01 " in chemkin.files["chem.inp"]
    gases = load_yaml(native), load_chemkin(chemkin)
    for gas in gases:
        assert dict(gas.reaction(0).reactants) == {
            species_name(ref): float(consumed.count(ref)) for ref in consumed
        }
    for temperature in WIDE_T:
        for pressure in WIDE_P:
            stored = evaluate_chebyshev(
                temperature,
                pressure / 1.0e5,
                coefficients=CHEBYSHEV_FIT["coefficients"],
                tmin_k=290.0,
                tmax_k=3100.0,
                pmin_bar=0.0007,
                pmax_bar=130.0,
            ).k
            for gas in gases:
                gas.TP = temperature, pressure
                assert gas.forward_rate_constants[0] == pytest.approx(stored * TO_KMOL_M_S[units], rel=1e-12)


def species_name(entry_ref: str) -> str:
    return {"H-e": "H1", "O2-e": "O2", "HO2-e": "H1O2", "H2O2-e": "H2O2"}[entry_ref]


def test_the_ions_load_with_their_charge_from_both_formats():
    species_records, reactions, options = CASES["ions"][0]()
    native, chemkin = export_both(species_records, reactions, **options)
    for gas in (load_yaml(native), load_chemkin(chemkin)):
        assert [(sp.name, sp.charge) for sp in gas.species()] == [("H1", 1.0), ("H1O1", -1.0), ("H2O1", 0.0)]
        assert gas.element_names == ["H", "O", "E"]


# ---------------------------------------------------------------------------
# What one format cannot express
# ---------------------------------------------------------------------------


def _nasa9_participant():
    species = world()
    species[2].thermos = [
        SimpleNamespace(
            model_kind="nasa9",
            nasa=None,
            nasa9_intervals=[_nasa9_interval(1, 200.0, 6000.0)],
            thermo=SimpleNamespace(public_ref="thm_fake", phase="gas", reference_pressure_bar=1.01325),
            license=None, reference=None,
        )
    ]
    return species, [_control(), _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")], {}


#: guide sentence -> (builder, CHEMKIN species, CHEMKIN lines, CHEMKIN gaps, Cantera species, Cantera lines).
#: The Cantera file has no gap in any of these.
DIFFERENCES = {
    "NASA-9 thermo. CHEMKIN holds NASA-7 only": (
        _nasa9_participant,
        ["H1", "O2", "N2", "Ar1"],
        1,
        [
            ("thermo_nasa", "HO2-e", "selected thermo has no NASA-7 block (unsupported representation)"),
            ("kinetics", "R1-e", NO_ENTRY),
        ],
        ALL,
        2,
    ),
}


@pytest.mark.parametrize(
    "sentence",
    [
        "The CHEMKIN export writes no `tran.dat` then.",
        "The `public_ref` naming policy, and a species name of more than 18 characters. The CHEMKIN export refuses both.",
        "Cantera's `ck2yaml` reads it; a strict CHEMKIN-II reader will not. No other reader was tested.",
        "Both files hold the converted fit to a relative 1e-12 of the stored one",
    ],
)
def test_the_guide_states_what_the_chemkin_files_do_not_hold(sentence):
    assert sentence in re.sub(r"\s+", " ", GUIDE.read_text().replace("\n- ", " ").replace("\n  ", " "))


@pytest.mark.parametrize("sentence", list(DIFFERENCES))
def test_a_record_one_format_cannot_express_is_a_gap_there_and_named_in_the_guide(sentence):
    build, chemkin_species, chemkin_lines, chemkin_gaps, native_species, native_lines = DIFFERENCES[sentence]
    species_records, reactions, options = build()

    native, chemkin = export_both(species_records, reactions, **options)

    assert _details(native) == []
    assert (_yaml_species(native), native.reaction_lines) == (native_species, native_lines)
    assert _details(chemkin) == chemkin_gaps
    assert (_chemkin_species(chemkin), chemkin.reaction_lines) == (chemkin_species, chemkin_lines)
    assert load_yaml(native).n_species == len(native_species)
    assert load_chemkin(chemkin).n_species == len(chemkin_species)
    validate_chemkin_mechanism(chemkin.files)
    assert sentence in re.sub(r"\s+", " ", GUIDE.read_text())
