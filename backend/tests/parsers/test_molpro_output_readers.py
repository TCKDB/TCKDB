"""What the Molpro readers take from a log: level of theory, starting geometry, stated charge, energies, core.

The fixtures ``uccsd_t_optg``, ``mrci_f12_nh2`` and ``ccsd_t_n2h4`` are real logs trimmed to the sections the
readers need (cuts are marked ``[trimmed for fixture]``) with the job header replaced.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import molpro_parameter_parser as molpro
from app.services.molpro_parameter_parser import (
    COMMAND_LEVELS,
    parse_level_of_theory,
    parse_reported_parameters,
    parse_sp_energy,
    parse_starting_geometry,
    parse_stated_charge_multiplicity,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "molpro"


def _read(name: str) -> str:
    path = FIXTURES / name
    return (path if path.is_file() else path / "input.out").read_text()


def _deck(*statements: str) -> str:
    body = "\n".join(f" {statement}" for statement in statements)
    return f" Variables initialized (1), CPU time= 0.00 sec\n{body}\n Commands initialized (1), CPU time= 0.00 sec\n"


# ---------------------------------------------------------------------------
# level of theory
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "methods", "basis"),
    [
        ("ch4_closed_shell", ["hf", *COMMAND_LEVELS["ccsd(t)-f12"]], "cc-pvtz-f12"),
        ("ch3_radical", ["hf", *COMMAND_LEVELS["uccsd(t)-f12"]], "cc-pvtz-f12"),
        ("mrci/n2h3_radical", ["rhf", "casscf", *COMMAND_LEVELS["mrci"]], "cc-pvtz"),
        ("mrci_f12_nh2", ["hf", "casscf", *COMMAND_LEVELS["mrci-f12"]], "aug-cc-pvtz-f12"),
        ("ccsd_t_n2h4", ["hf", "ccsd(t)"], "aug-cc-pvqz"),
        ("uccsd_t_optg", ["hf", "uccsd(t)"], "aug-cc-pvtz"),
    ],
)
def test_level_of_theory_is_read_from_the_echoed_deck(fixture, methods, basis) -> None:
    assert parse_level_of_theory(_read(fixture)) == {"methods": methods, "basis": basis}


def test_f12_command_stands_for_both_printed_conventions() -> None:
    assert COMMAND_LEVELS["ccsd(t)-f12"] == ("ccsd(t)-f12", "ccsd(t)-f12a", "ccsd(t)-f12b")
    assert COMMAND_LEVELS["uccsd(t)-f12"] == ("uccsd(t)-f12", "uccsd(t)-f12a", "uccsd(t)-f12b")
    log = _read("ch4_closed_shell")
    assert "!CCSD(T)-F12a total energy" in log and "!CCSD(T)-F12b total energy" in log


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "rs2c;"), id="command_outside_the_table"),
        pytest.param(_deck("basis=cc-pvtz", "rco=1.182 Ang", "{hf}", "ccsd(t);"), id="variable_assignment"),
        pytest.param(_deck("{hf}", "ccsd(t);"), id="no_basis"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "basis=cc-pvqz", "ccsd(t);"), id="two_bases"),
        pytest.param(_deck("basis={default=vtz", "h=vdz}", "{hf}", "ccsd(t);"), id="basis_block"),
        pytest.param(_deck("basis=vtz,h=vdz", "{hf}", "ccsd(t);"), id="per_element_basis"),
        pytest.param(_deck("basis=cc-pvtz", "memory,100,m"), id="no_method"),
        pytest.param(
            _deck("basis=cc-pvtz", "{hf}", "ccsd(t);") + " SETTING BASIS          =    CC-PVQZ\n",
            id="log_set_another_basis",
        ),
        pytest.param(_read("molpro_TS_freq.out"), id="deck_echoed_outside_the_markers"),
        pytest.param(" ***  PROGRAM SYSTEM MOLPRO  ***\n !CCSD(T) total energy  -1.0\n", id="no_deck_echo"),
    ],
)
def test_level_of_theory_is_not_determinable(text) -> None:
    assert parse_level_of_theory(text) is None


def test_partially_spin_adapted_commands_and_set_directives_are_in_the_tables() -> None:
    text = _deck("gthresh,energy=1.d-8", "basis=cc-pVTZ-F12", "set,charge=0", "set,spin=1", "{rhf}", "{rccsd(t)-f12}")
    assert parse_level_of_theory(text) == {"methods": ["rhf", *COMMAND_LEVELS["rccsd(t)-f12"]], "basis": "cc-pvtz-f12"}


def test_comment_and_title_do_not_reach_the_level() -> None:
    text = _deck("***,title with mrci and basis=sto-3g", "basis=cc-pvtz  ! was cc-pvqz", "{hf}", "ccsd(t);")
    assert parse_level_of_theory(text) == {"methods": ["hf", "ccsd(t)"], "basis": "cc-pvtz"}


# ---------------------------------------------------------------------------
# starting geometry
# ---------------------------------------------------------------------------


def test_starting_geometry_of_an_optimisation_is_the_echoed_deck_block() -> None:
    atoms, reason = parse_starting_geometry(_read("uccsd_t_optg"))
    assert reason is None
    assert atoms == [
        ("N", -1.38277000, 0.40793700, 0.39052800),
        ("N", -2.34834600, 0.59978700, -0.36233900),
        ("H", 0.34120000, -0.19564900, -0.27706100),
        ("H", -1.09722000, 1.24501300, 0.92502600),
        ("H", -2.69456300, 1.57243300, -0.31578900),
    ]


def test_starting_geometry_is_not_the_optimised_one() -> None:
    log = _read("uccsd_t_optg")
    atoms, _ = parse_starting_geometry(log)
    assert "N         -1.7762383597        0.3789440705        0.6034818416" in log
    assert atoms[0][1:] != pytest.approx((-1.7762383597, 0.3789440705, 0.6034818416), abs=1e-3)


def test_deck_echoed_before_the_markers_is_read_when_the_coordinate_table_confirms_it() -> None:
    atoms, reason = parse_starting_geometry(_read("molpro_TS_freq.out"))
    assert reason is None
    assert atoms[0] == ("O", -0.74884729, 0.00001991, -0.09444518)
    assert len(atoms) == 5


def test_a_block_without_a_unit_is_angstrom_when_the_coordinate_table_confirms_it() -> None:
    atoms, reason = parse_starting_geometry(_optg(" geometry={\n N      -1.38277000    0.40793700    0.39052800\n"))
    assert reason is None
    assert atoms[0] == ("N", -1.38277000, 0.40793700, 0.39052800)


def test_a_bohr_block_is_converted_when_the_coordinate_table_confirms_it() -> None:
    log = _read("uccsd_t_optg")
    start = log.index(" geometry={angstrom;")
    end = log.index("}", start)
    rows = [
        (1, "N", -2.613056593, 0.770889206, 0.737990964),
        (2, "N", -4.437730786, 1.133433163, -0.684721474),
        (3, "H", 0.644774554, -0.369723027, -0.523569410),
        (4, "H", -2.073445298, 2.352733592, 1.748045798),
        (5, "H", -5.091986096, 2.971467719, -0.596754723),
    ]
    block = " geometry={bohr;\n" + "\n".join(f" {el} {x:.9f} {y:.9f} {z:.9f}" for _, el, x, y, z in rows)
    atoms, reason = parse_starting_geometry(log[:start] + block + log[end:])
    assert reason is None
    assert atoms[0] == pytest.approx(("N", -1.38277000, 0.40793700, 0.39052800), abs=1e-6)


def _optg(geometry: str) -> str:
    return _read("uccsd_t_optg").replace(
        " geometry={angstrom;\n N      -1.38277000    0.40793700    0.39052800\n", geometry, 1
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param(
            _optg(" geometry={bohr;\n N      -1.38277000    0.40793700    0.39052800\n"),
            "first coordinate table",
            id="angstrom_numbers_called_bohr",
        ),
        pytest.param(
            _optg(" geometry={\n N      -2.61305659    0.77088921    0.73799096\n"),
            "first coordinate table",
            id="bohr_numbers_without_a_unit",
        ),
        pytest.param(
            _optg(" geometry={angstrom;\n N      -1.38277000    0.40793700    0.39952800\n"),
            "first coordinate table",
            id="table_disagrees",
        ),
        pytest.param(
            _optg(" geometry={angstrom;\n N\n N , 1 , rnn\n"), "not Cartesian", id="z_matrix"
        ),
        pytest.param(_read("uccsd_t_optg").replace("ATOMIC COORDINATES", "ATOMIC COORDS"), "no first coordinate table", id="no_table"),
        pytest.param(" ***  PROGRAM SYSTEM MOLPRO  ***\n", "exactly one geometry block", id="no_echo"),
    ],
)
def test_starting_geometry_is_declined(text, reason) -> None:
    atoms, why = parse_starting_geometry(text)
    assert atoms is None
    assert reason in why


# ---------------------------------------------------------------------------
# charge and multiplicity the programs state
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("ch3_radical", (0, 2)),
        ("mrci/nh2_radical", (0, 2)),
        ("mrci_f12_nh2", (0, 2)),
        ("ccsd_t_n2h4", (0, 1)),
        ("mrci/h_atom", (0, 2)),
    ],
)
def test_charge_is_nuclear_charge_minus_electrons(fixture, expected) -> None:
    assert parse_stated_charge_multiplicity(_read(fixture)) == expected


def test_a_cation_is_read_as_charged() -> None:
    log = _read("ccsd_t_n2h4").replace("NELEC=   18   SYM=1   MS2= 0", "NELEC=   17   SYM=1   MS2= 1")
    assert parse_stated_charge_multiplicity(log) == (1, 2)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda t: t + " NELEC=   17   SYM=1   MS2= 1   THRE=1.0D-08\n", id="two_electron_counts"),
        pytest.param(lambda t: t + " NUCLEAR CHARGE:                   19\n", id="two_nuclear_charges"),
        pytest.param(lambda t: t.replace("NUCLEAR CHARGE:", "NUCLEAR CHARGES"), id="no_nuclear_charge"),
        pytest.param(lambda t: t.replace("  N       7.00", "  N       5.00", 1), id="effective_core_charge"),
        pytest.param(lambda t: t.replace("ATOMIC COORDINATES", "ATOMIC COORDS"), id="no_atom_table"),
    ],
)
def test_charge_is_not_read_when_the_log_does_not_state_it_once(mutate) -> None:
    charge, _ = parse_stated_charge_multiplicity(mutate(_read("ccsd_t_n2h4")))
    assert charge is None


def test_two_spins_give_no_multiplicity() -> None:
    log = _read("ccsd_t_n2h4") + " NELEC=   18   SYM=1   MS2= 2   THRE=1.0D-08\n"
    assert parse_stated_charge_multiplicity(log) == (0, None)


# ---------------------------------------------------------------------------
# single-point energy
# ---------------------------------------------------------------------------


def test_plain_ccsd_t_energy_is_the_one_printed_line() -> None:
    assert parse_sp_energy(_read("ccsd_t_n2h4")) == pytest.approx(-111.740673932190, abs=1e-12)


def test_plain_ccsd_t_energy_is_not_read_from_an_optimisation() -> None:
    log = _read("uccsd_t_optg")
    assert "!RHF-UCCSD(T) energy                -110.975592685237" in log
    assert parse_sp_energy(log) is None


def test_plain_ccsd_t_energy_printed_twice_is_not_read() -> None:
    log = _read("ccsd_t_n2h4")
    assert parse_sp_energy(log + " !CCSD(T) total energy               -111.700000000000\n") is None


def test_open_shell_plain_ccsd_t_energy() -> None:
    log = _read("uccsd_t_optg").replace(" optg;\n", "\n", 1)
    assert parse_sp_energy(log) == pytest.approx(-110.975592685237, abs=1e-12)


def test_mrci_f12_log_prints_three_candidates_and_none_is_read() -> None:
    log = _read("mrci_f12_nh2")
    for line in (
        "!CI-F12 STATE 1.2 Energy             -55.808671728793",
        "Cluster corrected energies           -55.81675073 (Davidson, relaxed reference)",
        "Singles corrected total energy for state  1      -55.8092355295",
    ):
        assert line in log
    assert molpro.parse_molpro_log(text=log)["method_family"] == "mrci_f12"
    assert parse_sp_energy(log) is None


# ---------------------------------------------------------------------------
# frozen core, as the correlated program reports it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["ch4_closed_shell", "mrci/nh2_radical", "mrci_f12_nh2", "ccsd_t_n2h4", "uccsd_t_optg"])
def test_frozen_core_is_reported_when_every_core_orbital_is_frozen(fixture) -> None:
    (row,) = parse_reported_parameters(_read(fixture))
    assert (row["canonical_key"], row["canonical_value"], row["statement_kind"]) == ("core.frozen", "frozen_core", "reported")


def test_all_electron_is_reported_when_no_core_orbital_is_frozen() -> None:
    log = _read("ccsd_t_n2h4").replace("Number of core orbitals:           2", "Number of core orbitals:           0")
    (row,) = parse_reported_parameters(log)
    assert row["canonical_value"] == "all_electron"


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda t: t.replace("Number of core orbitals:           2", "Number of core orbitals:           1"), id="partial_core"),
        pytest.param(lambda t: t.replace("Number of core orbitals:", "Number of kernel orbitals:"), id="not_printed"),
        pytest.param(lambda t: t + " Number of core orbitals:           0 (   0 )\n", id="two_programs_disagree"),
    ],
)
def test_no_core_row_when_the_log_is_not_unanimous(mutate) -> None:
    assert parse_reported_parameters(mutate(_read("ccsd_t_n2h4"))) == []


def test_a_molecule_without_core_orbitals_reports_nothing() -> None:
    assert parse_reported_parameters(_read("mrci/h_atom")) == []
