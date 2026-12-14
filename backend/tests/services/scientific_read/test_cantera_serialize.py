"""The Cantera YAML writer: the text it writes for each stored form, and what Cantera makes of it.

The literal tests need no Cantera. The load tests use the pinned Cantera (3.2.0): each form is loaded with
``cantera.Solution`` and its rate constant compared with TCKDB's own evaluator and with the CHEMKIN export of the
same record set converted by ``ck2yaml``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from app.api.error_contract import CodedValueError
from app.chemistry.arrhenius import arrhenius_k
from app.chemistry.network_kinetics_eval import PlogEntry, evaluate_chebyshev, evaluate_multi_plog, evaluate_plog
from app.db.models.common import (
    ArrheniusAUnits,
    KineticsDirection,
    KineticsModelKind,
    KineticsRepresentationRole,
    MoleculeKind,
)
from app.services.scientific_read.cantera_serialize import (
    CANTERA_FILE,
    thermo_cantera_incompatibilities,
    validate_cantera_mechanism,
)
from app.services.scientific_read.chemkin_serialize import validate_chemkin_mechanism
from app.services.scientific_read.mechanism_plan import refuse_export_without_reaction_line
from tests.services.scientific_read._cantera_support import (
    GRID_P,
    GRID_T,
    TO_KMOL_M_S,
    _arr_entry,
    _reaction,
    cantera,
    chebyshev,
    compare_routes,
    efficiency,
    export_both,
    export_yaml,
    falloff,
    load_chemkin,
    load_yaml,
    mechanism,
    plog_entry,
    rate,
    reaction_block,
    relative,
    species_block,
    transport,
    world,
)
from tests.services.scientific_read.test_chemkin_serialize_kinetics import _species

#: Ea of the stand-in rate (10 kJ/mol) in cal/mol, as the shared conversion writes it.
EA_CAL = "2390.057361376673"

#: The two routes print the same stored numbers, CHEMKIN with nine significant digits and YAML with all of them, so
#: a rate constant differs by at most the half-unit of each printed parameter. Largest measured below: 5.5e-9.
ROUTE_RTOL = 1e-7


def _h_o2_ho2(k, **kw):
    return _reaction(["H-e", "O2-e"], ["HO2-e"], k, ref="R1", **kw)


# ---------------------------------------------------------------------------
# The file, literally
# ---------------------------------------------------------------------------


def test_the_whole_file_of_a_one_reaction_mechanism():
    export = export_yaml(world()[:3], [_h_o2_ho2(rate())])
    nasa = [
        "  thermo:",
        "    model: NASA7",
        "    temperature-ranges: [200.0, 1000.0, 3500.0]",
        "    data:",
        "    - [3.5, 0.0, 0.0, 0.0, 0.0, -1000.0, 5.0]",
        "    - [3.5, 0.0, 0.0, 0.0, 0.0, -1000.0, 5.0]",
    ]
    assert mechanism(export).splitlines() == [
        "generator: TCKDB",
        "units: {length: cm, time: s, quantity: mol, activation-energy: cal/mol}",
        "description: |",
        "  TCKDB data license of the records in this file: CC-BY-4.0 (4 records).",
        "",
        "phases:",
        "- name: gas",
        "  thermo: ideal-gas",
        "  elements: [H, O]",
        '  species: ["H1", "O2", "H1O2"]',
        "  kinetics: gas",
        "  reactions: all",
        "  state: {T: 300.0, P: 1.0 atm}",
        "",
        "species:",
        '- name: "H1"',
        "  composition: {H: 1}",
        *nasa,
        '  note: "SMILES=[H]  MULT=1 ref=H"',
        '- name: "O2"',
        "  composition: {O: 2}",
        *nasa,
        '  note: "SMILES=[O][O]  MULT=1 ref=O2"',
        '- name: "H1O2"',
        "  composition: {H: 1, O: 2}",
        *nasa,
        '  note: "SMILES=[O]O  MULT=1 ref=HO2"',
        "",
        "reactions:",
        '- equation: "H1 + O2 <=> H1O2"',
        "  type: elementary",
        f"  rate-constant: {{A: 1000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        '  note: "ref=R1-e kinetics=k"',
    ]
    assert export.files.keys() == {CANTERA_FILE}
    assert export.gaps == []
    assert export.reaction_lines == 1


def test_the_file_is_yaml_with_the_documented_sections():
    document = yaml.safe_load(mechanism(export_yaml(world()[:3], [_h_o2_ho2(rate())])))
    assert list(document) == ["generator", "units", "description", "phases", "species", "reactions"]
    assert document["units"] == {"length": "cm", "time": "s", "quantity": "mol", "activation-energy": "cal/mol"}
    (phase,) = document["phases"]
    assert phase["species"] == ["H1", "O2", "H1O2"]
    assert [sp["name"] for sp in document["species"]] == ["H1", "O2", "H1O2"]
    assert document["species"][2]["composition"] == {"H": 1, "O": 2}
    assert document["reactions"][0]["rate-constant"] == {"A": 1.0e12, "b": 0.5, "Ea": 2390.057361376673}


@pytest.mark.parametrize(
    ("requested", "unit", "ea"),
    [
        ("cal/mol", "cal/mol", EA_CAL),
        ("kcal/mol", "kcal/mol", "2.3900573613766727"),
        ("j/mol", "J/mol", "10000.0"),
        ("kj/mol", "kJ/mol", "10.0"),
        ("K", "K", "1202.7235504494272"),
        ("kelvins", "K", "1202.7235504494272"),
        ("KJoules/Mole", "kJ/mol", "10.0"),
    ],
)
def test_the_units_block_names_the_unit_the_activation_energy_is_written_in(requested, unit, ea):
    export = export_yaml(world()[:3], [_h_o2_ho2(rate())], energy_units=requested)
    lines = mechanism(export).splitlines()
    assert lines[1] == f"units: {{length: cm, time: s, quantity: mol, activation-energy: {unit}}}"
    assert f"  rate-constant: {{A: 1000000000000.0, b: 0.5, Ea: {ea}}}" in lines


@pytest.mark.parametrize("requested", ["furlongs", "kcal", "", "cal/mol "])
def test_an_energy_unit_no_writer_knows_is_refused_by_both(requested):
    for serialize in (export_yaml, lambda *a, **kw: export_both(*a, **kw)):
        with pytest.raises(CodedValueError) as refused:
            serialize(world()[:3], [_h_o2_ho2(rate())], energy_units=requested)
        assert refused.value.code == "export_energy_unit_unknown"
        assert refused.value.context == {
            "accepted": [
                "cal/mol", "cal/mole", "j/mol", "joules/mole", "k", "kcal/mol", "kcal/mole", "kelvins", "kj/mol",
                "kjoules/mole",
            ]
        }
        assert str(refused.value) == (
            "energy_units is not a unit this export writes. Accepted: cal/mol, cal/mole, j/mol, joules/mole, k, "
            "kcal/mol, kcal/mole, kelvins, kj/mol, kjoules/mole."
        )


def test_a_number_keeps_every_stored_digit_and_reads_as_a_float():
    k = rate(a=1.2345678901234567e-11, a_units=ArrheniusAUnits.cm3_molecule_s, n=0.0, ea_kj_mol=0.0)
    export = export_yaml(world()[:3], [_h_o2_ho2(k)])
    # 1.2345678901234567e-11 cm3/molecule/s times Avogadro's number, every digit of the double.
    assert "  rate-constant: {A: 7434741612099.67, b: 0.0, Ea: 0.0}" in reaction_block(export)
    big = export_yaml(world()[:3], [_h_o2_ho2(rate(a=1.0e22))])
    assert f"  rate-constant: {{A: 1.0e+22, b: 0.5, Ea: {EA_CAL}}}" in reaction_block(big)


# ---------------------------------------------------------------------------
# Direction and arrow: the rules of the shared plan
# ---------------------------------------------------------------------------


def test_a_reverse_record_is_written_from_the_side_it_consumes():
    export = export_yaml(world()[:3], [_h_o2_ho2(rate(KineticsDirection.reverse))])
    assert reaction_block(export)[0] == '- equation: "H1O2 <=> H1 + O2"'


def test_a_record_with_no_direction_is_a_gap_and_never_an_entry():
    export = export_yaml(world()[:3], [_h_o2_ho2(rate(None))])
    assert "reactions:" not in mechanism(export).splitlines()
    assert "  kinetics: gas" not in mechanism(export).splitlines()
    (gap,) = export.gaps
    assert (gap.kind, gap.ref) == ("kinetics_direction", "R1-e")
    assert gap.detail == "direction not recorded: no line written"
    assert export.reaction_lines == 0
    assert export.direction_gaps == 1


@pytest.mark.parametrize(
    ("record", "arrow", "gaps"),
    [
        (True, "<=>", []),
        (False, "=>", []),
        (None, "<=>", [("kinetics_reversible", "R1-e", "reversible not stated: written <=> (assumed)")]),
    ],
)
def test_the_arrow_is_the_record_s_own_statement_and_an_unstated_one_is_reported(record, arrow, gaps):
    export = export_yaml(world()[:3], [_h_o2_ho2(rate(reversible=record))])
    assert reaction_block(export)[0] == f'- equation: "H1 + O2 {arrow} H1O2"'
    assert [(g.kind, g.ref, g.detail) for g in export.gaps] == gaps


def test_an_export_with_no_entry_and_a_direction_gap_is_refused_in_cantera_s_words():
    export = export_yaml(world()[:3], [_h_o2_ho2(rate(None))])
    with pytest.raises(CodedValueError) as refused:
        refuse_export_without_reaction_line(export)
    assert refused.value.code == "export_no_reaction_direction"
    assert refused.value.context == {"reactions": 1, "without_direction": 1}
    assert str(refused.value) == (
        "This export would write no reaction line: 1 of its 1 reaction(s) has a kinetics record that does not "
        "state forward or reverse. A Cantera reaction entry is a rate in one direction."
    )


def _mixed_case():
    """One reaction naming a species with no thermo, and one whose rate states no direction."""
    species = world()[:4]
    species[3].thermos = []
    return species, [
        _reaction(["H-e", "N2-e"], ["N2-e", "H-e"], rate(), ref="R1"),
        _reaction(["H-e", "O2-e"], ["HO2-e"], rate(None), ref="R2"),
    ]


def test_the_direction_refusal_is_decided_before_a_withheld_rate_so_both_formats_refuse_alike():
    yaml_export, chemkin_export = export_both(*_mixed_case())
    assert (yaml_export.reaction_lines, chemkin_export.reaction_lines) == (0, 0)
    for export in (yaml_export, chemkin_export):
        assert [g for g in _gap_details(export) if g[0] == "kinetics"] == [
            ("kinetics", "R1-e", "a participant has no species entry in the file (see its composition or thermo gap)")
        ]
        refuse_export_without_reaction_line(export)

    species, reactions = _mixed_case()
    for export in export_both(species, reactions[1:]):
        with pytest.raises(CodedValueError) as refused:
            refuse_export_without_reaction_line(export)
        assert refused.value.code == "export_no_reaction_direction"
        assert refused.value.context == {"reactions": 1, "without_direction": 1}


def test_a_file_with_no_species_entry_is_refused_in_both_formats():
    from app.services.scientific_read.mechanism_plan import refuse_export_without_species

    species = world()[:3]
    for sr in species[:2]:
        sr.thermos = []
    species[2].thermos[0].thermo.phase = "liquid"
    for export in export_both(species, []):
        with pytest.raises(CodedValueError) as refused:
            refuse_export_without_species(export)
        assert refused.value.code == "export_no_species_entry"
        assert refused.value.context == {"species": 3, "species_entries": 0}
        assert str(refused.value) == (
            "This export would hold no species: none of its 3 species has a thermo record a species entry can be "
            "written from, and a mechanism file with no species does not load."
        )


def test_a_cantera_file_with_species_and_no_reaction_is_not_refused():
    from app.services.scientific_read.mechanism_plan import refuse_export_without_species

    export = export_yaml(world()[:2], [])
    refuse_export_without_species(export)
    refuse_export_without_reaction_line(export)
    assert load_yaml(export).n_species == 2


def test_both_formats_report_the_same_gaps_counts_and_lines_for_one_record_set():
    reactions = [
        _reaction(["HO2-e"], ["H-e", "O2-e"], rate(), ref="R1"),
        _reaction(["H-e", "O2-e"], ["HO2-e"], rate(None), ref="R2"),
        _reaction(
            ["H-e", "O2-e"],
            ["HO2-e"],
            rate(model_kind=KineticsModelKind.multi_arrhenius, arrhenius_entries=[]),
            ref="R4",
        ),
        _reaction(["H-e", "O2-e"], ["HO2-e"], rate(t0_k=1.0e300, n=5.0), ref="R5"),
    ]
    yaml_export, chemkin_export = export_both(world()[:3], reactions)
    assert [(g.kind, g.ref, g.detail) for g in yaml_export.gaps] == [
        (g.kind, g.ref, g.detail) for g in chemkin_export.gaps
    ]
    assert [(g.kind, g.ref) for g in yaml_export.gaps] == [
        ("kinetics_direction", "R2-e"),
        ("kinetics", "R4-e"),
        ("kinetics", "R5-e"),
    ]
    assert yaml_export.counts() == chemkin_export.counts()
    assert yaml_export.counts() == {
        "gaps": 3,
        "gaps_by_kind": {"kinetics": 2, "kinetics_direction": 1},
        "reaction_lines": 1,
    }
    assert yaml_export.reactions_with_kinetics == chemkin_export.reactions_with_kinetics == 4


# ---------------------------------------------------------------------------
# Kinetics forms
# ---------------------------------------------------------------------------


def _third_body():
    return rate(
        a=1.0e16,
        a_units=ArrheniusAUnits.cm6_mol2_s,
        is_third_body=True,
        third_body_efficiencies=[efficiency(4, 2.0), efficiency(5, 0.5)],
    )


def _falloff_rate(kind, **fo):
    return rate(
        model_kind=kind,
        a=1.0e13,
        a_units=ArrheniusAUnits.per_s,
        falloff=falloff(low_a_units=ArrheniusAUnits.cm3_mol_s, **fo),
        third_body_efficiencies=[efficiency(4, 2.0)],
    )


def _plog():
    return rate(
        model_kind=KineticsModelKind.plog,
        a=None,
        n=None,
        ea_kj_mol=None,
        plog_entries=[plog_entry(1, 0.1, 1.0e10, 0.0, 5.0), plog_entry(2, 10.0, 1.0e11, 0.1, 6.0)],
    )


def _chebyshev(**kw):
    return rate(model_kind=KineticsModelKind.chebyshev, a=None, n=None, ea_kj_mol=None, chebyshev=chebyshev(), **kw)


def _two_terms():
    return rate(
        model_kind=KineticsModelKind.multi_arrhenius,
        a=None,
        n=None,
        ea_kj_mol=None,
        arrhenius_entries=[_arr_entry(1, 1.0e12, 0.0, 0.0), _arr_entry(2, -2.0e11, 0.0, 5.0)],
    )


def _forms():
    """One reaction per stored kinetics form."""
    return [
        _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1"),
        _reaction(["H-e", "O2-e"], ["HO2-e"], _third_body(), ref="R2"),
        _reaction(
            ["HO2-e"],
            ["H-e", "O2-e"],
            _falloff_rate(KineticsModelKind.troe, troe_alpha=0.6, troe_t3=100.0, troe_t1=1000.0, troe_t2=5000.0),
            ref="R3",
        ),
        _reaction(["H-e", "N2-e"], ["N2-e", "H-e"], _plog(), ref="R4"),
        _reaction(["H-e", "Ar-e"], ["Ar-e", "H-e"], _chebyshev(), ref="R5"),
        _reaction(["O2-e", "N2-e"], ["N2-e", "O2-e"], _two_terms(), ref="R6"),
        _reaction(["O2-e", "Ar-e"], ["Ar-e", "O2-e"], rate(KineticsDirection.reverse, reversible=False), ref="R7"),
    ]


def test_every_form_is_written_in_cantera_s_field_names():
    export = export_yaml(world(), _forms())
    assert export.gaps == []
    assert reaction_block(export) == [
        '- equation: "H1 + O2 <=> H1O2"',
        "  type: elementary",
        f"  rate-constant: {{A: 1000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        '  note: "ref=R1-e kinetics=k"',
        '- equation: "H1 + O2 + M <=> H1O2 + M"',
        "  type: three-body",
        f"  rate-constant: {{A: 1.0e+16, b: 0.5, Ea: {EA_CAL}}}",
        '  efficiencies: {"Ar1": 0.5, "N2": 2.0}',
        '  note: "ref=R2-e kinetics=k"',
        '- equation: "H1O2 (+M) <=> H1 + O2 (+M)"',
        "  type: falloff",
        f"  high-P-rate-constant: {{A: 10000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        "  low-P-rate-constant: {A: 1.0e+16, b: -1.0, Ea: 478.0114722753346}",
        "  Troe: {A: 0.6, T3: 100.0, T1: 1000.0, T2: 5000.0}",
        '  efficiencies: {"N2": 2.0}',
        '  note: "ref=R3-e kinetics=k"',
        '- equation: "H1 + N2 <=> N2 + H1"',
        "  type: pressure-dependent-Arrhenius",
        "  rate-constants:",
        "  - {P: 0.1 bar, A: 10000000000.0, b: 0.0, Ea: 1195.0286806883364}",
        "  - {P: 10.0 bar, A: 100000000000.0, b: 0.1, Ea: 1434.0344168260037}",
        '  note: "ref=R4-e kinetics=k"',
        '- equation: "H1 + Ar1 <=> Ar1 + H1"',
        "  type: Chebyshev",
        "  temperature-range: [300.0, 2500.0]",
        "  pressure-range: [0.01 bar, 100.0 bar]",
        "  data:",
        "  - [8.0, 0.5]",
        "  - [0.25, -0.125]",
        '  note: "ref=R5-e kinetics=k"',
        '- equation: "O2 + N2 <=> N2 + O2"',
        "  type: elementary",
        "  rate-constant: {A: 1000000000000.0, b: 0.0, Ea: 0.0}",
        "  duplicate: true",
        '  note: "ref=R6-e kinetics=k"',
        '- equation: "O2 + N2 <=> N2 + O2"',
        "  type: elementary",
        "  rate-constant: {A: -200000000000.0, b: 0.0, Ea: 1195.0286806883364}",
        "  negative-A: true",
        "  duplicate: true",
        '  note: "ref=R6-e kinetics=k"',
        '- equation: "Ar1 + O2 => O2 + Ar1"',
        "  type: elementary",
        f"  rate-constant: {{A: 1000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        '  note: "ref=R7-e kinetics=k"',
    ]
    assert export.reaction_lines == 8


@pytest.mark.parametrize(
    ("kind", "fields", "line"),
    [
        (KineticsModelKind.lindemann, {}, None),
        (
            KineticsModelKind.troe,
            {"troe_alpha": 0.6, "troe_t3": 100.0, "troe_t1": 1000.0},
            "  Troe: {A: 0.6, T3: 100.0, T1: 1000.0}",
        ),
        (
            KineticsModelKind.sri,
            {"sri_a": 0.5, "sri_b": 100.0, "sri_c": 1000.0},
            "  SRI: {A: 0.5, B: 100.0, C: 1000.0}",
        ),
        (
            KineticsModelKind.sri,
            {"sri_a": 0.5, "sri_b": 100.0, "sri_c": 1000.0, "sri_d": 1.5, "sri_e": 0.25},
            "  SRI: {A: 0.5, B: 100.0, C: 1000.0, D: 1.5, E: 0.25}",
        ),
    ],
)
def test_a_falloff_record_writes_the_broadening_it_stores(kind, fields, line):
    export = export_yaml(world(), [_reaction(["HO2-e"], ["H-e", "O2-e"], _falloff_rate(kind, **fields), ref="R1")])
    block = reaction_block(export)
    assert block[:4] == [
        '- equation: "H1O2 (+M) <=> H1 + O2 (+M)"',
        "  type: falloff",
        f"  high-P-rate-constant: {{A: 10000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        "  low-P-rate-constant: {A: 1.0e+16, b: -1.0, Ea: 478.0114722753346}",
    ]
    assert [ln for ln in block if ln.startswith(("  Troe", "  SRI"))] == ([line] if line else [])
    rxn = load_yaml(export).reaction(0)
    expected = {"lindemann": "falloff-Lindemann", "troe": "falloff-Troe", "sri": "falloff-SRI"}[kind.value]
    assert rxn.reaction_type == expected


def test_a_rate_stored_at_another_reference_temperature_is_written_at_one_kelvin():
    k = rate(a=2.0e12, n=2.0, t0_k=300.0, ea_kj_mol=0.0)
    export = export_yaml(world()[:3], [_h_o2_ho2(k)])
    # 2.0e12 / 300**2
    assert "  rate-constant: {A: 22222222.222222224, b: 2.0, Ea: 0.0}" in reaction_block(export)
    gas = load_yaml(export)
    gas.TP = 1200.0, 101325.0
    expected = arrhenius_k(1200.0, a=2.0e12, n=2.0, ea_kj_mol=0.0, t0_k=300.0) * 1.0e-3
    assert relative(gas.forward_rate_constants[0], expected) < 1e-12


def test_stated_conditions_with_no_rate_field_are_carried_in_the_note():
    bath = SimpleNamespace(species_entry_id=4, mole_fraction=1.0, species_entry=SimpleNamespace(public_ref="N2-e"))
    k = rate(tmin_k=300.0, tmax_k=2000.0, pressure_bar=1.5, bath_gases=[bath])
    k.pressure_context = SimpleNamespace(value="apparent_at_pressure")
    export = export_yaml(world(), [_h_o2_ho2(k)])
    assert reaction_block(export)[-1] == (
        '  note: "ref=R1-e kinetics=k tmin_k=300.0 tmax_k=2000.0 pressure_context=apparent_at_pressure '
        'pressure_bar=1.5 bath_gas=N2:1.0"'
    )


# ---------------------------------------------------------------------------
# What Cantera YAML cannot hold: named gaps
# ---------------------------------------------------------------------------


def _gap_details(export) -> list[tuple[str, str, str]]:
    return [(g.kind, g.ref, g.detail) for g in export.gaps]


@pytest.mark.parametrize(
    ("kinetics", "detail"),
    [
        (
            lambda: rate(
                model_kind=KineticsModelKind.plog,
                a=None,
                plog_entries=[plog_entry(1, 1.0, 1.0e10, 0.0, 0.0)],
                third_body_efficiencies=[efficiency(4, 2.0)],
            ),
            "collider efficiencies on a rate with no third body cannot be written to a mechanism file",
        ),
        (
            lambda: _chebyshev(is_third_body=True),
            "a third-body PLOG or Chebyshev rate cannot be written to a mechanism file",
        ),
        (
            lambda: rate(is_third_body=True, third_body_efficiencies=[efficiency(99, 2.0)]),
            "a third-body collider has no species entry in the file",
        ),
        (
            lambda: rate(
                model_kind=KineticsModelKind.chebyshev, a=None, chebyshev=chebyshev(coefficients=[[8.0, 0.5]])
            ),
            "Chebyshev coefficients are not an n_temperature x n_pressure matrix",
        ),
        (
            lambda: rate(model_kind=KineticsModelKind.chebyshev, a=None, chebyshev=chebyshev(pmax_bar=None)),
            "Chebyshev record lacks its temperature or pressure range",
        ),
        (lambda: rate(model_kind=KineticsModelKind.plog, a=None), "PLOG record has no pressure entries"),
        (lambda: rate(model_kind=KineticsModelKind.troe), "falloff record has no low-pressure limit"),
        (
            lambda: _falloff_rate(KineticsModelKind.troe, troe_alpha=0.6, troe_t1=1000.0),
            "Troe record lacks alpha, T3 or T1",
        ),
        (
            lambda: _falloff_rate(KineticsModelKind.sri, sri_a=0.5, sri_b=1.0, sri_c=2.0, sri_e=0.1),
            "SRI record states only one of d and e",
        ),
        (lambda: rate(a=None), "no pre-exponential factor recorded"),
        (
            lambda: rate(representation_role=KineticsRepresentationRole.additive_component),
            "an additive component is one term of a summed rate, not the reaction's rate",
        ),
        (
            lambda: rate(is_third_body=True, third_body_efficiencies=[efficiency(4, float("nan"))]),
            "a rate parameter is missing or not finite",
        ),
    ],
)
def test_a_rate_a_mechanism_file_cannot_hold_is_a_named_gap_and_no_entry_in_either_format(kinetics, detail):
    kept = _reaction(["O2-e", "Ar-e"], ["Ar-e", "O2-e"], rate(), ref="R0")
    export, chemkin = export_both(world(), [kept, _reaction(["H-e", "O2-e"], ["HO2-e"], kinetics(), ref="R1")])
    assert _gap_details(export) == _gap_details(chemkin) == [("kinetics", "R1-e", detail)]
    assert export.reaction_lines == chemkin.reaction_lines == 1
    assert [ln for ln in reaction_block(export) if ln.startswith("- equation")] == [
        '- equation: "O2 + Ar1 <=> Ar1 + O2"'
    ]
    assert chemkin.files["chem.inp"].split("MOLES\n")[1] == (
        f"O2 + Ar1 <=> Ar1 + O2   1.00000000E+12 5.00000000E-01 {float(EA_CAL):.8E}\nEND\n"
    )
    if _cantera_installed():
        validate_cantera_mechanism(export.files)
        validate_chemkin_mechanism(chemkin.files)


def _cantera_installed() -> bool:
    try:
        import cantera  # noqa: F401
    except ImportError:
        return False
    return True


A_UNITS_ASSUMED = "A units not recorded: written as the mol, cm, s value"
CHEBYSHEV_UNITS_ASSUMED = "Chebyshev coefficient units not recorded: written as mol, cm, s values"


def test_an_a_with_no_recorded_units_is_written_as_stored_and_named():
    export = export_yaml(world()[:3], [_h_o2_ho2(rate(a_units=None))])
    assert _gap_details(export) == [("kinetics_units_assumed", "R1-e", A_UNITS_ASSUMED)]
    assert reaction_block(export) == [
        '- equation: "H1 + O2 <=> H1O2"',
        "  type: elementary",
        f"  rate-constant: {{A: 1000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        '  note: "ref=R1-e kinetics=k units_assumed=mol,cm,s"',
    ]
    assert export.reaction_lines == 1
    assert export.counts()["gaps_by_kind"] == {"kinetics_units_assumed": 1}


def _unit_less_plog():
    k = _plog()
    for entry in k.plog_entries:
        entry.a_units = None
    k.a_units = None
    return k


def _unit_less_terms():
    k = _two_terms()
    for entry in k.arrhenius_entries:
        entry.a_units = None
    k.a_units = None
    return k


@pytest.mark.parametrize(
    ("build", "detail", "written"),
    [
        (lambda: _chebyshev(a_units=None), CHEBYSHEV_UNITS_ASSUMED, "  - [8.0, 0.5]"),
        (_unit_less_plog, A_UNITS_ASSUMED, "  - {P: 0.1 bar, A: 10000000000.0, b: 0.0, Ea: 1195.0286806883364}"),
        (_unit_less_terms, A_UNITS_ASSUMED, "  rate-constant: {A: 1000000000000.0, b: 0.0, Ea: 0.0}"),
        (
            lambda: rate(
                model_kind=KineticsModelKind.lindemann,
                a=1.0e13,
                a_units=None,
                falloff=falloff(low_a_units=ArrheniusAUnits.cm3_mol_s),
            ),
            A_UNITS_ASSUMED,
            f"  high-P-rate-constant: {{A: 10000000000000.0, b: 0.5, Ea: {EA_CAL}}}",
        ),
    ],
    ids=["chebyshev", "plog", "sum", "falloff-high"],
)
def test_every_value_written_without_a_stored_unit_is_a_gap_of_its_own_kind_and_noted_in_the_file(
    build, detail, written
):
    export = export_yaml(world(), [_reaction(["H-e", "N2-e"], ["N2-e", "H-e"], build(), ref="R1")])
    assert _gap_details(export) == [("kinetics_units_assumed", "R1-e", detail)]
    block = reaction_block(export)
    assert written in block
    notes = [line for line in block if line.startswith("  note: ")]
    assert notes and all(line.endswith('units_assumed=mol,cm,s"') for line in notes)
    load_yaml(export)


def test_a_rate_with_stored_units_carries_no_assumption_in_its_note():
    export = export_yaml(world(), _forms())
    assert not [line for line in reaction_block(export) if "units_assumed" in line]
    assert "kinetics_units_assumed" not in export.counts()["gaps_by_kind"]


def test_a_low_pressure_a_with_no_stored_unit_is_withheld_and_never_given_the_high_pressure_unit():
    k = rate(
        model_kind=KineticsModelKind.troe,
        a=1.0e-11,
        a_units=ArrheniusAUnits.cm3_molecule_s,
        falloff=falloff(low_a=1.0e-30, low_a_units=None, troe_alpha=0.6, troe_t3=100.0, troe_t1=1000.0),
    )
    export = export_yaml(world()[:3], [_h_o2_ho2(k)])
    assert _gap_details(export) == [
        (
            "kinetics",
            "R1-e",
            "low-pressure A units not recorded: its unit is of another order than the high-pressure A's and is not "
            "taken from it",
        )
    ]
    assert export.reaction_lines == 0
    assert "reactions:" not in mechanism(export)


def test_the_low_pressure_a_is_converted_by_its_own_unit():
    k = rate(
        model_kind=KineticsModelKind.lindemann,
        a=1.0e-11,
        a_units=ArrheniusAUnits.cm3_molecule_s,
        falloff=falloff(low_a=1.0e-30, low_a_units=ArrheniusAUnits.cm6_molecule2_s),
    )
    export = export_yaml(world()[:3], [_h_o2_ho2(k)])
    assert export.gaps == []
    block = reaction_block(export)
    # 1e-11 cm3/molecule/s times Avogadro's number; 1e-30 cm6/molecule2/s times its square.
    assert f"  high-P-rate-constant: {{A: 6022140759999.999, b: 0.5, Ea: {EA_CAL}}}" in block
    assert "  low-P-rate-constant: {A: 3.626617933325338e+17, b: -1.0, Ea: 478.0114722753346}" in block


def test_a_plog_entry_is_converted_by_its_own_unit():
    k = _plog()
    k.plog_entries[0].a = 1.0e-11
    k.plog_entries[0].a_units = ArrheniusAUnits.cm3_molecule_s
    export = export_yaml(world(), [_reaction(["H-e", "N2-e"], ["N2-e", "H-e"], k, ref="R1")])
    assert export.gaps == []
    assert reaction_block(export)[3:5] == [
        "  - {P: 0.1 bar, A: 6022140759999.999, b: 0.0, Ea: 1195.0286806883364}",
        "  - {P: 10.0 bar, A: 100000000000.0, b: 0.1, Ea: 1434.0344168260037}",
    ]


def _opposite_signs():
    return rate(
        model_kind=KineticsModelKind.lindemann,
        a=1.0e13,
        a_units=ArrheniusAUnits.per_s,
        falloff=falloff(low_a=-1.0e16, low_a_units=ArrheniusAUnits.cm3_mol_s),
    )


def _plog_never_positive_at_one_pressure():
    k = _plog()
    k.plog_entries[1].a = -1.0e11
    return k


@pytest.mark.parametrize(
    ("build", "sides", "detail"),
    [
        (
            _opposite_signs,
            (["HO2-e"], ["H-e", "O2-e"]),
            "the high- and low-pressure A have opposite signs: a falloff rate is of one sign",
        ),
        (
            _plog_never_positive_at_one_pressure,
            (["H-e", "N2-e"], ["N2-e", "H-e"]),
            "the PLOG rate at 10.0 bar is not positive at 200.0 K: a mechanism reader refuses the reaction",
        ),
    ],
    ids=["falloff-signs", "plog-negative"],
)
def test_one_rate_cantera_would_refuse_is_withheld_and_the_files_still_load(build, sides, detail):
    good = _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")
    bad = _reaction(*sides, build(), ref="R2")
    export, chemkin = export_both(world(), [good, bad])
    assert _gap_details(export) == _gap_details(chemkin) == [("kinetics", "R2-e", detail)]
    assert export.reaction_lines == chemkin.reaction_lines == 1
    assert load_yaml(export).n_reactions == load_chemkin(chemkin).n_reactions == 1


@pytest.mark.parametrize(
    ("build", "sides"),
    [
        (_opposite_signs, (["HO2-e"], ["H-e", "O2-e"])),
        (_plog_never_positive_at_one_pressure, (["H-e", "N2-e"], ["N2-e", "H-e"])),
    ],
    ids=["falloff-signs", "plog-negative"],
)
def test_cantera_refuses_the_rates_the_writer_withholds(monkeypatch, build, sides):
    """The two rules above are Cantera's own: written anyway, either reaction makes the whole file unloadable."""
    from app.services.scientific_read import mechanism_plan
    from app.services.scientific_read.mechanism_plan import RateReview

    ct = cantera()
    monkeypatch.setattr(mechanism_plan, "review_rate", lambda *args: RateReview())
    good = _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")
    export, chemkin = export_both(world(), [good, _reaction(*sides, build(), ref="R2")])
    assert export.reaction_lines == chemkin.reaction_lines == 2
    with pytest.raises(ct.CanteraError):
        load_yaml(export)
    with pytest.raises(ct.CanteraError):
        load_chemkin(chemkin)


def test_a_sum_term_is_written_with_every_digit_and_a_negative_term_carries_the_flag():
    """Kills: a term of a sum rounded, or a negative term written without ``negative-A: true``."""
    k = rate(
        model_kind=KineticsModelKind.multi_arrhenius,
        a=None,
        n=None,
        ea_kj_mol=None,
        arrhenius_entries=[_arr_entry(1, 1.2345678912345e13, 0.0, 0.0), _arr_entry(2, -2.3456789123456e12, 0.0, 5.0)],
    )
    export = export_yaml(world(), [_reaction(["O2-e", "N2-e"], ["N2-e", "O2-e"], k, ref="R1")])
    text = "\n".join(reaction_block(export))
    assert "A: 12345678912345.0" in text and "A: -2345678912345.6" in text
    assert text.count("negative-A: true") == 1
    load_yaml(export)


def test_a_plog_pressure_with_a_negative_entry_and_a_positive_sum_loads_from_both_exports():
    """Kills: a PLOG pressure withheld or unloadable for holding a negative entry whose sum stays positive."""
    k = _plog()
    k.plog_entries = [
        plog_entry(1, 0.1, 1.0e10, 0.0, 5.0),
        plog_entry(2, 10.0, 1.0e13, 0.0, 6.0),
        plog_entry(3, 10.0, -1.0e12, 0.0, 6.0),
    ]
    export, chemkin = export_both(world(), [_reaction(["H-e", "N2-e"], ["N2-e", "H-e"], k, ref="R1")])
    assert export.gaps == chemkin.gaps == []
    assert export.reaction_lines == chemkin.reaction_lines == 1
    assert "A: -1000000000000.0" in "\n".join(reaction_block(export))
    assert load_yaml(export).n_reactions == load_chemkin(chemkin).n_reactions == 1


def test_a_negative_falloff_pair_is_written_with_the_negative_a_flag_and_loads():
    k = rate(
        model_kind=KineticsModelKind.lindemann,
        a=-1.0e13,
        a_units=ArrheniusAUnits.per_s,
        falloff=falloff(low_a=-1.0e16, low_a_units=ArrheniusAUnits.cm3_mol_s),
    )
    export = export_yaml(world()[:3], [_reaction(["HO2-e"], ["H-e", "O2-e"], k, ref="R1")])
    assert export.gaps == []
    assert "  negative-A: true" in reaction_block(export)
    load_yaml(export)


@pytest.mark.parametrize(
    ("symbol", "written"),
    [("N", "N"), ("Y", "Y"), ("No", '"No"'), ("On", '"On"'), ("E", "E"), ("C-13", '"C-13"'), ("True", '"True"')],
)
def test_a_key_a_yaml_reader_would_take_for_a_boolean_is_quoted(symbol, written):
    from app.services.scientific_read.cantera_serialize import _key

    assert _key(symbol) == written


def test_nobelium_is_written_as_a_quoted_element():
    species = world()[:1]
    species[0].species.smiles = "[No]"
    lines = mechanism(export_yaml(species, [])).splitlines()
    assert '  elements: ["No"]' in lines
    assert '  composition: {"No": 1}' in lines


def test_in_kelvin_the_file_evaluates_as_tckdb_s_arrhenius_to_rounding():
    """An activation energy in K is Ea/R with the gas constant of TCKDB's evaluators, and Cantera divides it by T."""
    gas = load_yaml(export_yaml(world()[:3], [_h_o2_ho2(rate(ea_kj_mol=250.0))], energy_units="K"))
    worst = 0.0
    for temperature in GRID_T:
        gas.TP = temperature, 101325.0
        expected = arrhenius_k(temperature, a=1.0e12, n=0.5, ea_kj_mol=250.0) * 1.0e-3
        worst = max(worst, relative(gas.forward_rate_constants[0], expected))
    assert worst < 1e-13
    drift = load_yaml(export_yaml(world()[:3], [_h_o2_ho2(rate(ea_kj_mol=250.0))], energy_units="cal/mol"))
    drift.TP = 300.0, 101325.0
    reference = arrhenius_k(300.0, a=1.0e12, n=0.5, ea_kj_mol=250.0) * 1.0e-3
    # In any other unit Cantera divides by its own gas constant, which has more digits than 8.314462618.
    assert 1e-10 < relative(drift.forward_rate_constants[0], reference) < 1e-8


def test_a_dropped_rate_does_not_leave_its_duplicate_partner_marked():
    """The duplicate mark is decided after the format's own gaps, so a marked reaction always has a marked partner."""
    written = _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")
    dropped = _reaction(["H-e", "O2-e"], ["HO2-e"], rate(a=None), ref="R2")
    export = export_yaml(world()[:3], [written, dropped])
    assert "  duplicate: true" not in reaction_block(export)
    both = export_yaml(world()[:3], [written, _reaction(["HO2-e"], ["H-e", "O2-e"], rate(), ref="R2")])
    assert reaction_block(both).count("  duplicate: true") == 2


# ---------------------------------------------------------------------------
# Species: thermo, composition, transport
# ---------------------------------------------------------------------------


def test_the_low_range_of_a_nasa7_fit_is_written_first_and_cantera_reads_it_below_the_midpoint():
    species = world()[:1]
    nasa = species[0].thermos[0].nasa
    nasa.t_low, nasa.t_mid, nasa.t_high = 200.0, 1000.0, 6000.0
    for i, (low, high) in enumerate(
        [(2.5, 3.5), (0.0, 0.0), (0.0, 0.0), (0.0, 0.0), (0.0, 0.0), (-745.0, -1745.0), (4.0, 2.0)], start=1
    ):
        setattr(nasa, f"a{i}", low)
        setattr(nasa, f"b{i}", high)
    export = export_yaml(species, [])
    block = species_block(export, "H1")
    start = block.index("  thermo:")
    assert block[start : start + 6] == [
        "  thermo:",
        "    model: NASA7",
        "    temperature-ranges: [200.0, 1000.0, 6000.0]",
        "    data:",
        "    - [2.5, 0.0, 0.0, 0.0, 0.0, -745.0, 4.0]",
        "    - [3.5, 0.0, 0.0, 0.0, 0.0, -1745.0, 2.0]",
    ]
    ct = cantera()
    with pytest.warns(UserWarning, match="discontinuity"):
        thermo = load_yaml(export).species("H1").thermo
    assert thermo.cp(500.0) / ct.gas_constant == pytest.approx(2.5, rel=1e-12)
    assert thermo.cp(2000.0) / ct.gas_constant == pytest.approx(3.5, rel=1e-12)


def _nasa9_interval(index, t_min, t_max, shift=0.0):
    coefficients = [0.0, 0.0, 3.5 + shift, 0.0, 0.0, 0.0, 0.0, -1000.0, 5.0]
    return SimpleNamespace(
        interval_index=index, t_min_k=t_min, t_max_k=t_max, **{f"a{i + 1}": c for i, c in enumerate(coefficients)}
    )


def _nasa9_species(intervals, *, nasa=None, model_kind="nasa9"):
    sr = _species(1, "[H]", "H")
    sr.thermos = [
        SimpleNamespace(
            model_kind=model_kind,
            nasa=nasa,
            nasa9_intervals=intervals,
            thermo=SimpleNamespace(public_ref="thm_fake", phase="gas", reference_pressure_bar=1.01325),
            license=None, reference=None,
        )
    ]
    return sr


def test_a_nasa9_thermo_is_written_as_cantera_s_nasa9_model():
    intervals = [_nasa9_interval(2, 1000.0, 6000.0, shift=0.5), _nasa9_interval(1, 200.0, 1000.0)]
    export = export_yaml([_nasa9_species(intervals)], [])
    assert species_block(export, "H1") == [
        '- name: "H1"',
        "  composition: {H: 1}",
        "  thermo:",
        "    model: NASA9",
        "    temperature-ranges: [200.0, 1000.0, 6000.0]",
        "    data:",
        "    - [0.0, 0.0, 3.5, 0.0, 0.0, 0.0, 0.0, -1000.0, 5.0]",
        "    - [0.0, 0.0, 4.0, 0.0, 0.0, 0.0, 0.0, -1000.0, 5.0]",
        '  note: "SMILES=[H]  MULT=1 ref=H"',
    ]
    assert export.gaps == []
    ct = cantera()
    thermo = load_yaml(export).species("H1").thermo
    assert isinstance(thermo, ct.Nasa9PolyMultiTempRegion)
    # Cp/R is the third coefficient of each interval.
    assert thermo.cp(500.0) / ct.gas_constant == pytest.approx(3.5, rel=1e-12)
    assert thermo.cp(3000.0) / ct.gas_constant == pytest.approx(4.0, rel=1e-12)


def test_a_record_holding_both_polynomials_is_written_as_its_own_kind():
    from tests.services.scientific_read.test_chemkin_serialize_kinetics import _nasa

    intervals = [_nasa9_interval(1, 200.0, 6000.0)]
    as_nasa9 = export_yaml([_nasa9_species(intervals, nasa=_nasa(), model_kind="nasa9")], [])
    as_nasa7 = export_yaml([_nasa9_species(intervals, nasa=_nasa(), model_kind="nasa")], [])
    assert "    model: NASA9" in species_block(as_nasa9, "H1")
    assert "    model: NASA7" in species_block(as_nasa7, "H1")


@pytest.mark.parametrize(
    ("intervals", "reason"),
    [
        (
            [_nasa9_interval(1, 200.0, 1000.0), _nasa9_interval(2, 1200.0, 6000.0)],
            "NASA-9 intervals are not contiguous: Cantera holds one boundary between adjacent intervals",
        ),
        ([_nasa9_interval(1, 1000.0, 200.0)], "incomplete or invalid NASA-9 bounds/coefficients"),
        ([], "selected thermo has no NASA-7 or NASA-9 block (unsupported representation)"),
    ],
)
def test_a_thermo_cantera_yaml_cannot_hold_is_a_gap_and_the_species_is_left_out(intervals, reason):
    export = export_yaml([_nasa9_species(intervals), *world()[1:3]], [_h_o2_ho2(rate())])
    assert _gap_details(export) == [
        ("thermo_nasa", "H-e", reason),
        ("kinetics", "R1-e", "a participant has no species entry in the file (see its composition or thermo gap)"),
    ]
    lines = mechanism(export).splitlines()
    assert '  species: ["O2", "H1O2"]' in lines
    assert '- name: "H1"' not in lines
    assert "reactions:" not in lines
    assert export.reaction_lines == 0


@pytest.mark.parametrize(
    ("phase", "pressure", "reason"),
    [
        (None, 1.01325, "unknown phase"),
        ("liquid", 1.01325, "a mechanism file requires gas phase"),
        ("gas", None, "unknown reference pressure"),
        (
            "gas",
            1.0,
            "a mechanism file requires reference_pressure_bar=1.01325 (1 atm); no pressure conversion is performed",
        ),
    ],
)
def test_the_reference_state_rule_is_the_one_the_chemkin_export_applies(phase, pressure, reason):
    from app.services.scientific_read.chemkin_serialize import thermo_chemkin_incompatibilities

    selected = _species(1, "[H]", "H").thermos[0]
    selected.thermo = SimpleNamespace(public_ref="thm_fake", phase=phase, reference_pressure_bar=pressure)
    assert thermo_cantera_incompatibilities(selected) == [reason]
    assert thermo_chemkin_incompatibilities(selected.thermo, selected.nasa) == [
        reason.replace("Cantera export", "CHEMKIN")
    ]


def test_a_pseudo_species_has_no_entry_and_says_why():
    pseudo = _species(9, "bath", "PS", kind=MoleculeKind.pseudo)
    export = export_yaml([*world()[:3], pseudo], [])
    assert _gap_details(export) == [("composition", "PS-e", "a pseudo-species has no atom-resolved composition")]
    assert '  species: ["H1", "O2", "H1O2"]' in mechanism(export).splitlines()


def test_a_charged_species_carries_its_charge_as_electrons():
    cation = _species(1, "[H+]", "Hp")
    cation.species.charge = 1
    export = export_yaml([cation], [])
    assert "  elements: [H, E]" in mechanism(export).splitlines()
    assert species_block(export, "H1")[1] == "  composition: {H: 1, E: -1}"
    assert load_yaml(export).species("H1").charge == 1.0


def test_an_isotopologue_is_written_with_its_elements_and_the_gap_says_so():
    heavy = _species(1, "[H]", "D")
    heavy.species_entry.isotope_key = "[2H]"
    export = export_yaml([heavy], [])
    assert species_block(export, "H1")[1] == "  composition: {H: 1}"
    assert species_block(export, "H1")[-1] == '  note: "SMILES=[2H]  MULT=1 ref=D"'
    assert _gap_details(export) == [
        (
            "composition",
            "D-e",
            "isotope labels are not written: the composition names the elements, not their isotopes",
        )
    ]


def test_chlorine_is_spelled_as_cantera_spells_it():
    export = export_yaml([_species(1, "Cl", "HCl")], [])
    lines = mechanism(export).splitlines()
    assert "  elements: [H, Cl]" in lines
    assert "  composition: {H: 1, Cl: 1}" in lines
    assert load_yaml(export).species("H1Cl1").composition == {"H": 1.0, "Cl": 1.0}


def _with_transport(**fields):
    species = world()[:3]
    species[0].transports = [transport(sigma_angstrom=2.05, epsilon_over_k_k=145.0)]
    species[1].transports = [transport(polarizability_angstrom3=1.6, rotational_relaxation=3.8)]
    species[2].transports = [transport(dipole_debye=2.09, **fields)]
    return species


def test_transport_writes_only_the_fields_a_record_stores():
    export = export_yaml(_with_transport(), [], include_transport=True)
    assert species_block(export, "H1")[8:-1] == [
        "  transport:",
        "    model: gas",
        "    geometry: atom",
        "    well-depth: 145.0",
        "    diameter: 2.05",
        '    note: "linearity=atom_count"',
    ]
    assert species_block(export, "O2")[8:-1] == [
        "  transport:",
        "    model: gas",
        "    geometry: linear",
        "    well-depth: 107.4",
        "    diameter: 3.458",
        "    polarizability: 1.6",
        "    rotational-relaxation: 3.8",
        '    note: "linearity=atom_count"',
    ]
    assert species_block(export, "H1O2")[8:-1] == [
        "  transport:",
        "    model: gas",
        "    geometry: nonlinear",
        "    well-depth: 107.4",
        "    diameter: 3.458",
        "    dipole: 2.09",
        '    note: "linearity=assumed nonlinear from atom count"',
    ]
    assert "  transport: mixture-averaged" in mechanism(export).splitlines()
    assert export.transport == {
        "written": True,
        "phase_model": "mixture-averaged",
        "reason_code": None,
        "reason": None,
    }
    # The assumed linearity of the three-atom species is the same gap the CHEMKIN export reports.
    assert _gap_details(export) == [
        (
            "transport",
            "HO2-e",
            "linearity assumed nonlinear from atom count: neither a geometry of a calculation the transport cites "
            "nor a linked statmech record states it",
        )
    ]
    gas = load_yaml(export)
    assert gas.transport_model == "mixture-averaged"
    stored = gas.species("H1O2").transport
    assert (stored.geometry, stored.well_depth, stored.diameter, stored.dipole) == (
        "nonlinear",
        pytest.approx(107.4 * 1.380649e-23),
        pytest.approx(3.458e-10),
        pytest.approx(2.09 * 3.33564e-30, rel=1e-5),
    )
    assert gas.viscosity > 0.0


def test_the_phase_names_a_transport_model_only_when_every_species_has_transport():
    species = _with_transport()
    species[0].transports = []
    export = export_yaml(species, [], include_transport=True)
    lines = mechanism(export).splitlines()
    assert "  transport: mixture-averaged" not in lines
    assert lines.count("  transport:") == 2
    assert export.transport == {
        "written": True,
        "phase_model": None,
        "reason_code": "not_every_species_has_transport",
        "reason": (
            "transport entries were written for 2 of 3 species; the phase declares no transport model because "
            "Cantera needs transport data for every species of a phase"
        ),
    }
    assert load_yaml(export).transport_model == "none"


@pytest.mark.parametrize(
    ("include", "seed_transport", "expected"),
    [
        (
            False,
            True,
            {"written": False, "phase_model": None, "reason_code": "not_requested",
             "reason": "transport export was not requested"},
        ),
        (
            True,
            False,
            {"written": False, "phase_model": None, "reason_code": "no_exported_species_has_transport",
             "reason": "no transport entry was written because no exported species had transport data"},
        ),
    ],
)
def test_no_transport_is_stated_with_the_reason_codes_of_the_chemkin_export(include, seed_transport, expected):
    species = _with_transport() if seed_transport else world()[:3]
    export = export_yaml(species, [], include_transport=include)
    assert export.transport == expected
    assert "  transport:" not in mechanism(export).splitlines()


def test_the_transport_of_a_species_with_no_entry_is_a_gap_of_its_own():
    species = _with_transport()
    species[0].thermos = []
    export = export_yaml(species, [], include_transport=True)
    assert ("thermo_nasa", "H-e", "no thermo record") in _gap_details(export)
    assert _gap_details(export)[-1] == (
        "transport",
        "H-e",
        "no species entry to carry the transport record (see its composition or thermo gap)",
    )
    assert '- name: "H1"' not in mechanism(export).splitlines()
    silent = export_yaml(species, [], include_transport=False)
    assert [kind for kind, _, _ in _gap_details(silent)] == ["thermo_nasa"]


def test_a_transport_record_without_the_lennard_jones_pair_is_the_shared_gap():
    species = _with_transport()
    species[0].transports = [transport(sigma_angstrom=None)]
    yaml_export, chemkin_export = export_both(species, [], include_transport=True)
    expected = ("transport", "H-e", "selected transport lacks the LJ sigma/epsilon pair")
    assert expected in _gap_details(yaml_export)
    assert _gap_details(yaml_export) == _gap_details(chemkin_export)


# ---------------------------------------------------------------------------
# Cantera loads the file; TCKDB's evaluators and the CHEMKIN route agree with it
# ---------------------------------------------------------------------------


def test_cantera_loads_every_form_and_types_it_as_written():
    gas = load_yaml(export_yaml(world(), _forms()))
    assert gas.n_species == 5
    assert [(r.reaction_type, r.reversible, r.duplicate) for r in gas.reactions()] == [
        ("Arrhenius", True, False),
        ("three-body-Arrhenius", True, False),
        ("falloff-Troe", True, False),
        ("pressure-dependent-Arrhenius", True, False),
        ("Chebyshev", True, False),
        ("Arrhenius", True, True),
        ("Arrhenius", True, True),
        ("Arrhenius", False, False),
    ]
    assert gas.reaction(1).third_body.efficiencies == {"Ar1": 0.5, "N2": 2.0}
    assert gas.reaction(2).third_body.efficiencies == {"N2": 2.0}
    assert list(gas.reaction(2).rate.falloff_coeffs) == [0.6, 100.0, 1000.0, 5000.0]
    assert gas.reaction(0).input_data["note"] == "ref=R1-e kinetics=k"


def test_an_explicit_collider_on_both_sides_stays_an_elementary_reaction():
    """Cantera reads ``A + B + C => D + C`` with no type as a three-body reaction with collider C."""
    k = rate(a=1.0e15, a_units=ArrheniusAUnits.cm6_mol2_s)
    export = export_yaml(world(), [_reaction(["H-e", "O2-e", "N2-e"], ["HO2-e", "N2-e"], k, ref="R1")])
    assert reaction_block(export)[:2] == ['- equation: "H1 + O2 + N2 <=> H1O2 + N2"', "  type: elementary"]
    assert load_yaml(export).reaction(0).reaction_type == "Arrhenius"


def test_cantera_evaluates_each_form_as_tckdb_s_evaluators_do():
    gas = load_yaml(export_yaml(world(), _forms()))
    worst = 0.0
    for temperature in GRID_T:
        for pressure in GRID_P:
            gas.TPX = temperature, pressure, dict.fromkeys(gas.species_names, 1.0)
            kf = gas.forward_rate_constants
            plain = arrhenius_k(temperature, a=1.0e12, n=0.5, ea_kj_mol=10.0) * TO_KMOL_M_S[ArrheniusAUnits.cm3_mol_s]
            third = arrhenius_k(temperature, a=1.0e16, n=0.5, ea_kj_mol=10.0) * TO_KMOL_M_S[ArrheniusAUnits.cm6_mol2_s]
            plog = evaluate_plog(
                temperature,
                pressure / 1.0e5,
                entries=[PlogEntry(0.1, 1.0e10, 0.0, 5.0), PlogEntry(10.0, 1.0e11, 0.1, 6.0)],
            ).k * 1.0e-3
            cheb = evaluate_chebyshev(
                temperature,
                pressure / 1.0e5,
                coefficients=[[8.0, 0.5], [0.25, -0.125]],
                tmin_k=300.0,
                tmax_k=2500.0,
                pmin_bar=0.01,
                pmax_bar=100.0,
            ).k * 1.0e-3
            terms = [
                arrhenius_k(temperature, a=1.0e12, n=0.0, ea_kj_mol=0.0) * 1.0e-3,
                arrhenius_k(temperature, a=-2.0e11, n=0.0, ea_kj_mol=5.0) * 1.0e-3,
            ]
            pairs = [(kf[0], plain), (kf[1], third), (kf[3], plog), (kf[4], cheb), (kf[5], terms[0]),
                     (kf[6], terms[1]), (kf[7], plain)]
            # A falloff rate is compared through its two limits; TCKDB has no falloff evaluator.
            falloff_rate = gas.reaction(2).rate
            pairs.append((falloff_rate.high_rate(temperature), arrhenius_k(temperature, a=1.0e13, n=0.5, ea_kj_mol=10.0)))
            pairs.append(
                (falloff_rate.low_rate(temperature), arrhenius_k(temperature, a=1.0e16, n=-1.0, ea_kj_mol=2.0) * 1.0e-3)
            )
            for measured, expected in pairs:
                worst = max(worst, relative(measured, expected))
    # Largest measured: 7.4e-11: the two gas constants (8.314462618 here, CODATA to more digits in Cantera).
    assert worst < 1e-9


@pytest.mark.parametrize("energy_units", ["cal/mol", "kj/mol", "K"])
def test_the_native_file_and_the_chemkin_export_converted_by_ck2yaml_agree(energy_units):
    yaml_export, chemkin_export = export_both(world(), _forms(), energy_units=energy_units)
    worst = compare_routes(load_yaml(yaml_export), load_chemkin(chemkin_export))
    assert (worst["species"], worst["reactions"]) == (5, 8)
    assert worst["rate_type_mismatches"] == []
    assert worst["kf"] < ROUTE_RTOL
    assert worst["net"] < ROUTE_RTOL
    # One constant-Cp NASA-7 block printed by both: nine digits hold every coefficient exactly.
    assert (worst["cp_R"], worst["h_RT"], worst["s_R"]) == (0.0, 0.0, 0.0)


def test_validate_refuses_a_file_cantera_cannot_load():
    cantera()
    export = export_yaml(world()[:3], [_h_o2_ho2(rate())])
    validate_cantera_mechanism(export.files)
    broken = {CANTERA_FILE: mechanism(export).replace("type: elementary", "type: no-such-rate")}
    with pytest.raises(ValueError, match="failed Cantera validation"):
        validate_cantera_mechanism(broken)


# ---------------------------------------------------------------------------
# multi_plog: one reaction per term, each a DUPLICATE
# ---------------------------------------------------------------------------

#: Two terms on different pressure grids: 1 to 10 bar, and 0.1 to 100 bar.
_MULTI_PLOG_TERMS = (
    ((1.0, 1.2345678912345e10, 0.5, 5.0), (10.0, 1.0e12, 0.0, 6.0)),
    ((0.1, 3.0e11, 0.0, 2.0), (100.0, 1.0e10, 0.3, 4.0)),
)
#: Pa: below both grids, inside one, inside both (off every fitted pressure), and above both.
_MULTI_PLOG_PRESSURES = (5.0e3, 3.0e4, 3.0e5, 2.5e6, 5.0e7)


def _multi_plog(terms=_MULTI_PLOG_TERMS):
    return rate(
        model_kind=KineticsModelKind.multi_plog,
        a=None,
        n=None,
        ea_kj_mol=None,
        plog_entries=[
            plog_entry(i, *entry, term_index=t)
            for t, term in enumerate(terms, start=1)
            for i, entry in enumerate(term, start=1)
        ],
    )


def _multi_plog_expected(temperature, pressure_pa, terms=_MULTI_PLOG_TERMS):
    return evaluate_multi_plog(
        temperature, pressure_pa / 1.0e5, terms=[[PlogEntry(*entry) for entry in term] for term in terms]
    ).k * TO_KMOL_M_S[ArrheniusAUnits.cm3_mol_s]


def _plog_sides():
    return ["H-e", "N2-e"], ["N2-e", "H-e"]


def test_a_multi_plog_record_is_written_as_one_duplicate_plog_reaction_per_term_in_both_formats():
    """Kills: terms merged into one PLOG table, a term left out, or a term written without the DUPLICATE mark."""
    export, chemkin = export_both(world(), [_reaction(*_plog_sides(), _multi_plog(), ref="R1")])
    assert export.gaps == chemkin.gaps == []
    assert export.reaction_lines == chemkin.reaction_lines == export.planned_reaction_lines == 2
    text = "\n".join(reaction_block(export))
    assert text.count("type: pressure-dependent-Arrhenius") == text.count("duplicate: true") == 2
    assert "A: 12345678912.345" in text
    inp = chemkin.files["chem.inp"].splitlines()
    assert sum(ln.startswith("    PLOG /") for ln in inp) == 4
    assert sum(ln.strip() == "DUPLICATE" for ln in inp) == 2
    first = next(ln for ln in inp if ln.startswith("    PLOG /"))
    assert float(first.split()[3]) == 1.2345678912345e10
    assert load_yaml(export).n_reactions == load_chemkin(chemkin).n_reactions == 2


def test_cantera_evaluates_a_multi_plog_record_as_tckdb_s_sum_of_per_term_interpolations():
    """Kills: terms interpolated together; a pressure outside one term's grid not held at that term's own end."""
    export, chemkin = export_both(world(), [_reaction(*_plog_sides(), _multi_plog(), ref="R1")])
    for gas, tolerance in ((load_yaml(export), 1e-9), (load_chemkin(chemkin), ROUTE_RTOL)):
        for temperature in GRID_T:
            for pressure in _MULTI_PLOG_PRESSURES:
                gas.TPX = temperature, pressure, dict.fromkeys(gas.species_names, 1.0)
                measured = float(sum(gas.forward_rate_constants))
                assert relative(measured, _multi_plog_expected(temperature, pressure)) < tolerance
    # The sum of the interpolations is not the interpolation of the summed entries, so a flattened export differs here.
    flat = [PlogEntry(*entry) for term in _MULTI_PLOG_TERMS for entry in term]
    merged = evaluate_plog(1000.0, 3.0, entries=flat).k * 1.0e-3
    assert relative(merged, _multi_plog_expected(1000.0, 3.0e5)) > 1e-3


def test_a_multi_plog_record_beside_a_plain_plog_record_of_one_reaction_marks_all_three_reactions():
    """Kills: the duplicate partner of a multi_plog record unmarked, which Cantera refuses to load."""
    plain = _plog()
    records = [
        _reaction(*_plog_sides(), _multi_plog(), ref="R1"),
        _reaction(*_plog_sides(), plain, ref="R2"),
    ]
    export, chemkin = export_both(world(), records)
    assert export.reaction_lines == chemkin.reaction_lines == 3
    assert "\n".join(reaction_block(export)).count("duplicate: true") == 3
    assert load_yaml(export).n_reactions == load_chemkin(chemkin).n_reactions == 3


def test_a_multi_plog_term_that_is_not_positive_is_a_named_gap_naming_the_term_and_nothing_is_written():
    """Kills: a term Cantera refuses written, which makes the whole file unloadable."""
    terms = (_MULTI_PLOG_TERMS[0], ((0.1, 3.0e11, 0.0, 2.0), (100.0, -1.0e10, 0.3, 4.0)))
    good = _reaction(["H-e", "O2-e"], ["HO2-e"], rate(), ref="R1")
    export, chemkin = export_both(world(), [good, _reaction(*_plog_sides(), _multi_plog(terms), ref="R2")])
    (gap,) = _gap_details(export)
    assert gap == _gap_details(chemkin)[0] and gap[:2] == ("kinetics", "R2-e")
    assert "term 2" in gap[2] and "100.0 bar" in gap[2] and "not positive" in gap[2]
    assert export.reaction_lines == chemkin.reaction_lines == 1
    assert load_yaml(export).n_reactions == load_chemkin(chemkin).n_reactions == 1


def test_a_multi_plog_record_with_no_entries_is_a_named_gap():
    """Kills: a record with nothing to write counted as a written reaction."""
    export, chemkin = export_both(world(), [_reaction(*_plog_sides(), _multi_plog(()), ref="R1")])
    assert export.reaction_lines == chemkin.reaction_lines == 0
    assert [g[:2] for g in _gap_details(export)] == [g[:2] for g in _gap_details(chemkin)] == [("kinetics", "R1-e")]
