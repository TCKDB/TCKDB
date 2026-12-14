"""What the Molpro readers take from a log: level of theory, starting geometry, stated charge, energies, core.

The fixtures ``uccsd_t_optg``, ``mrci_f12_nh2`` and ``ccsd_t_n2h4`` are real logs trimmed to the sections the
readers need (cuts are marked ``[trimmed for fixture]``) with the job header replaced.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import molpro_parameter_parser as molpro
from app.services.molpro_parameter_parser import (
    parse_level_of_theory,
    parse_reported_parameters,
    parse_reported_settings,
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


F12 = ("ccsd(t)-f12", "ccsd(t)-f12a", "ccsd(t)-f12b")
UF12 = ("uccsd(t)-f12", "uccsd(t)-f12a", "uccsd(t)-f12b")
MRCI = ("mrci", "mrci+q")


def _level(text: str) -> tuple[list[str], str, str | None] | None:
    level = parse_level_of_theory(text)
    return None if level is None else (level["methods"], level["basis"], level["open_shell_variant"])


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("ch4_closed_shell", ([*F12], "cc-pvtz-f12", None)),
        ("ch3_radical", ([*UF12], "cc-pvtz-f12", "u")),
        ("mrci/n2h3_radical", ([*MRCI], "cc-pvtz", None)),
        ("mrci_f12_nh2", (["mrci-f12", "mrci-f12+q"], "aug-cc-pvtz-f12", None)),
        ("ccsd_t_n2h4", (["ccsd(t)"], "aug-cc-pvqz", None)),
        ("uccsd_t_optg", (["uccsd(t)"], "aug-cc-pvtz", "u")),
    ],
)
def test_level_of_theory_is_the_last_method_command_of_the_echoed_deck(fixture, expected) -> None:
    assert _level(_read(fixture)) == expected


@pytest.mark.parametrize(
    ("command", "methods", "variant"),
    [
        ("hf", ["hf"], None),
        ("rhf", ["rhf"], None),
        ("casscf", ["casscf"], None),
        ("mp2", ["mp2"], None),
        ("ccsd(t)", ["ccsd(t)"], None),
        ("uccsd(t)", ["uccsd(t)"], "u"),
        ("rccsd(t)", ["rccsd(t)"], "r"),
        ("ccsd(t)-f12", [*F12], None),
        ("ccsd(t)-f12a", ["ccsd(t)-f12a", "ccsd(t)-f12"], None),
        ("ccsd(t)-f12b", ["ccsd(t)-f12b", "ccsd(t)-f12"], None),
        ("uccsd(t)-f12", [*UF12], "u"),
        ("uccsd(t)-f12a", ["uccsd(t)-f12a", "uccsd(t)-f12"], "u"),
        ("uccsd(t)-f12b", ["uccsd(t)-f12b", "uccsd(t)-f12"], "u"),
        ("rccsd(t)-f12", ["rccsd(t)-f12", "rccsd(t)-f12a", "rccsd(t)-f12b"], "r"),
        ("mrci", [*MRCI], None),
        ("mrci-f12", ["mrci-f12", "mrci-f12+q"], None),
    ],
)
def test_every_command_of_the_table(command, methods, variant) -> None:
    assert _level(_deck("basis=cc-pvtz", f"{{{command}}}")) == (methods, "cc-pvtz", variant)


def test_command_table_has_no_other_row() -> None:
    assert sorted(molpro.COMMAND_LEVELS) == sorted([
        "hf", "rhf", "casscf", "mp2", "ccsd(t)", "uccsd(t)", "rccsd(t)", "ccsd(t)-f12", "ccsd(t)-f12a",
        "ccsd(t)-f12b", "uccsd(t)-f12", "uccsd(t)-f12a", "uccsd(t)-f12b", "rccsd(t)-f12", "mrci", "mrci-f12",
    ])


def test_f12_log_prints_both_conventions() -> None:
    log = _read("ch4_closed_shell")
    assert "!CCSD(T)-F12a total energy" in log and "!CCSD(T)-F12b total energy" in log


@pytest.mark.parametrize(
    ("statements", "methods"),
    [
        (("{hf}", "{mp2}", "{ccsd(t)}"), ["ccsd(t)"]),
        (("{hf}", "{casscf}", "{mrci}"), [*MRCI]),
        (("{hf}", "{casscf}"), ["casscf"]),
        (("{hf}", "{mp2}"), ["mp2"]),
        (("{rhf}",), ["rhf"]),
        (("{hf}", "{casscf}", "{mrci}", "{mrci}"), [*MRCI]),
    ],
)
def test_earlier_steps_are_not_the_level(statements, methods) -> None:
    assert _level(_deck("basis=cc-pvtz", *statements))[0] == methods


@pytest.mark.parametrize(
    ("alias", "canonical"),
    [
        ("vdz", "cc-pvdz"),
        ("vtz", "cc-pvtz"),
        ("vqz", "cc-pvqz"),
        ("avdz", "aug-cc-pvdz"),
        ("avtz", "aug-cc-pvtz"),
        ("avqz", "aug-cc-pvqz"),
        ("vdz-f12", "cc-pvdz-f12"),
        ("vtz-f12", "cc-pvtz-f12"),
        ("vqz-f12", "cc-pvqz-f12"),
        ("VTZ", "cc-pvtz"),
        ("cc-pVTZ", "cc-pvtz"),
        ("aug-cc-pVTZ-F12", "aug-cc-pvtz-f12"),
    ],
)
def test_basis_alias_is_read_as_the_set_it_stands_for(alias, canonical) -> None:
    assert _level(_deck(f"basis={alias}", "{hf}", "ccsd(t);"))[1] == canonical


def test_basis_alias_table_has_no_other_row() -> None:
    assert molpro.BASIS_ALIASES == {
        "vdz": "cc-pvdz", "vtz": "cc-pvtz", "vqz": "cc-pvqz",
        "avdz": "aug-cc-pvdz", "avtz": "aug-cc-pvtz", "avqz": "aug-cc-pvqz",
        "vdz-f12": "cc-pvdz-f12", "vtz-f12": "cc-pvtz-f12", "vqz-f12": "cc-pvqz-f12",
    }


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
        pytest.param(_deck("basis=av5z", "{hf}", "ccsd(t);"), id="alias_outside_the_table"),
        pytest.param(_deck("basis=awcvtz", "{hf}", "ccsd(t);"), id="core_valence_alias_outside_the_table"),
        pytest.param(_deck("basis=tzvpp", "{hf}", "ccsd(t);"), id="short_name_of_another_family"),
        pytest.param(_deck("basis=6-31g**", "{hf}", "ccsd(t);"), id="name_not_correlation_consistent"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t)-f12,scale_trip=1}"), id="command_with_option"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t)-f12,gem_beta=1.0}"), id="command_with_geminal_exponent"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t);core}"), id="core_card"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{casscf;closed,2;occ,7}", "{mrci}"), id="active_space_cards"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t)}", "{casscf}", "{mrci}"), id="two_final_methods"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t)}", "{mp2}"), id="earlier_final_method"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{uccsd(t)}", "{rccsd(t)}"), id="both_open_shell_variants"),
        pytest.param(_deck("basis=cc-pvtz", "{hf}", "{ccsd(t)}", "freq"), id="unconfirmed_abbreviation"),
    ],
)
def test_level_of_theory_is_not_determinable(text) -> None:
    assert parse_level_of_theory(text) is None


def _reference(text: str) -> tuple[str, ...] | None:
    level = parse_level_of_theory(text)
    return None if level is None else level["reference_spin_treatments"]


@pytest.mark.parametrize(
    ("steps", "reference"),
    [
        (("{hf}", "{uccsd(t)}"), ("restricted", "restricted_open")),
        (("{rhf}", "{rccsd(t)}"), ("restricted", "restricted_open")),
        (("{ccsd(t)-f12}",), ("restricted", "restricted_open")),
        (("{hf}", "{mp2}", "{ccsd(t)}"), ("restricted", "restricted_open")),
        (("{casscf}", "{rccsd(t)}"), None),
        (("{hf}", "{casscf}", "{mrci}"), None),
        (("{hf}",), None),
        (("{hf}", "{mp2}"), None),
    ],
)
def test_the_scf_reference_a_deck_allows_is_stated_only_for_coupled_cluster_on_a_hartree_fock_reference(
    steps, reference
) -> None:
    assert _reference(_deck("basis=cc-pvtz", *steps)) == reference


def test_set_directives_do_not_hide_the_level() -> None:
    text = _deck("gthresh,energy=1.d-8", "basis=cc-pVTZ-F12", "set,charge=0", "set,spin=1", "{rhf}", "{rccsd(t)-f12}")
    assert _level(text) == (["rccsd(t)-f12", "rccsd(t)-f12a", "rccsd(t)-f12b"], "cc-pvtz-f12", "r")


def test_comment_and_title_do_not_reach_the_level() -> None:
    text = _deck("***,title with mrci and basis=sto-3g", "basis=cc-pvtz  ! was cc-pvqz", "{hf}", "ccsd(t);")
    assert _level(text) == (["ccsd(t)"], "cc-pvtz", None)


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
            _optg(" geometry={angstrom;\n O      -1.38277000    0.40793700    0.39052800\n"),
            "first coordinate table",
            id="another_element_at_the_same_place",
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
    assert parse_stated_charge_multiplicity(log) == (1, None)
    assert parse_stated_charge_multiplicity(log.replace("wf,spin=0,charge=0", "wf,spin=1,charge=1")) == (1, 2)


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


def test_the_ci_electron_count_must_agree_with_the_scf() -> None:
    log = _read("mrci/nh2_radical")
    assert log.count(" Number of electrons:                  9\n") == 1
    changed = log.replace(" Number of electrons:                  9\n", " Number of electrons:                  8\n")
    assert parse_stated_charge_multiplicity(log)[0] == 0
    assert parse_stated_charge_multiplicity(changed)[0] is None


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        ("wf,10,1,0", (0, 1)),
        ("wf,9,1,1", (None, None)),
        ("wf,10,1,2", (0, None)),
        ("wf,nelec=9,sym=1,spin=0", (None, 1)),
        ("wf,spin=2", (0, None)),
    ],
)
def test_a_wf_card_of_a_later_step_must_agree_with_the_programs(card, expected) -> None:
    """A ten-electron singlet whose SCF prints ``NELEC= 10 ... MS2= 0`` and whose correlated step has its own card."""
    log = _read("ccsd_t_n2h4").replace("NUCLEAR CHARGE:                   18", "NUCLEAR CHARGE:                   10")
    log = log.replace("NELEC=   18   SYM=1   MS2= 0", "NELEC=   10   SYM=1   MS2= 0")
    log = log.replace("  N       7.00", "  B       5.00").replace(" N      ", " B      ")
    deck_tail = " wf,spin=0,charge=0;}\n\n ccsd(t);"
    assert log.count(deck_tail) == 1
    log = log.replace(deck_tail, f" wf,10,1,0}}\n\n {{uccsd(t);{card}}}")
    assert parse_stated_charge_multiplicity(log) == expected


def test_a_title_naming_a_wf_card_is_not_a_card() -> None:
    plain = _read("ccsd_t_n2h4")
    assert plain.count(" ***,N2H4\n") == 1
    titled = plain.replace(" ***,N2H4\n", " ***,N2H4 with wf,17,1,1\n")
    assert parse_stated_charge_multiplicity(titled) == (0, 1)
    assert molpro.parse_all_charge_multiplicity(titled) == molpro.parse_all_charge_multiplicity(plain)


# ---------------------------------------------------------------------------
# single-point energy
# ---------------------------------------------------------------------------


def test_plain_ccsd_t_energy_is_the_one_printed_line() -> None:
    assert parse_sp_energy(_read("ccsd_t_n2h4")) == pytest.approx(-111.740673932190, abs=1e-12)


def test_plain_ccsd_t_energy_is_not_read_from_an_optimisation() -> None:
    log = _read("uccsd_t_optg")
    assert "!RHF-UCCSD(T) energy                -110.975592685237" in log
    assert parse_sp_energy(log) is None


@pytest.mark.parametrize("directive", ["frequencies", "{frequencies}", "optg", "freq", "forces"])
def test_plain_ccsd_t_energy_is_not_read_when_a_later_directive_may_move_the_geometry(directive) -> None:
    log = _read("ccsd_t_n2h4")
    assert log.count(" ccsd(t);\n") == 1
    assert parse_sp_energy(log.replace(" ccsd(t);\n", f" ccsd(t);\n {directive}\n")) is None


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (None, -40.457885930635),
        ("CCSD(T)-F12", -40.457885930635),
        ("CCSD(T)-F12a", -40.457885930635),
        ("ccsd(t)-f12b", -40.454357142403),
        ("UCCSD(T)-F12b", -40.454357142403),
        ("MP2", -40.457885930635),
    ],
)
def test_f12_energy_is_the_convention_the_declared_method_names(declared, expected) -> None:
    log = _read("ch4_closed_shell")
    assert parse_sp_energy(log, declared_method=declared) == pytest.approx(expected, abs=1e-12)


def test_plain_ccsd_t_energy_printed_twice_is_not_read() -> None:
    log = _read("ccsd_t_n2h4")
    assert parse_sp_energy(log + " !CCSD(T) total energy               -111.700000000000\n") is None


def test_open_shell_plain_ccsd_t_energy() -> None:
    log = _read("uccsd_t_optg").replace(" optg;\n", "\n", 1)
    assert parse_sp_energy(log) == pytest.approx(-110.975592685237, abs=1e-12)


@pytest.mark.parametrize(
    ("fixture", "declared", "expected"),
    [
        ("mrci/nh2_radical", "MRCI", -55.786531070962),
        ("mrci/nh2_radical", "mrci+q", -55.79346542),
        ("mrci/nh2_radical", "MRCI+Davidson", -55.79346542),
        ("mrci/nh2_radical", "MRCI(Q)", -55.79346542),
        ("mrci/h_atom", "MRCI", -0.499809811302),
        ("mrci/h_atom", "MRCI+Q", -0.49980981),
        ("mrci_f12_nh2", "MRCI-F12", -55.809235529505),
        ("mrci_f12_nh2", "MRCI-F12+Q", -55.81675073),
    ],
)
def test_multireference_energy_is_the_line_the_declared_method_names(fixture, declared, expected) -> None:
    assert parse_sp_energy(_read(fixture), declared_method=declared) == pytest.approx(expected, abs=1e-12)


def test_the_lines_a_multireference_log_prints() -> None:
    mrci, f12 = _read("mrci/nh2_radical"), _read("mrci_f12_nh2")
    for line in (
        " !MRCI STATE 1.2 Energy               -55.786531070962\n",
        " Cluster corrected energies           -55.79354020 (Davidson, fixed reference)\n",
        " Cluster corrected energies           -55.79346542 (Davidson, relaxed reference)\n",
        " MRCI/cc-pVTZ energy=    -55.786531070962\n",
    ):
        assert mrci.count(line) == 1
    atom = _read("mrci/h_atom")
    assert "!MRCI STATE" not in atom and atom.count(" MRCI/cc-pVTZ energy=     -0.499809811302\n") == 1
    for line in (
        " !CI-F12 STATE 1.2 Energy             -55.808671728793\n",
        " Cluster corrected energies           -55.81675073 (Davidson, relaxed reference)\n",
        " Singles corrected total energy for state  1      -55.8092355295\n",
        " MRCI-F12/aug-cc-pVTZ-F12 energy=    -55.809235529505\n",
    ):
        assert f12.count(line) == 1


@pytest.mark.parametrize(
    ("fixture", "declared"),
    [
        ("mrci/nh2_radical", None),
        ("mrci/nh2_radical", "CCSD(T)"),
        ("mrci/nh2_radical", "MRCI-F12"),
        ("mrci/nh2_radical", "MRCI-F12+Q"),
        ("mrci_f12_nh2", None),
        ("mrci_f12_nh2", "MRCI"),
        ("mrci_f12_nh2", "MRCI+Q"),
    ],
)
def test_multireference_energy_is_not_read_without_a_declared_method_of_its_family(fixture, declared) -> None:
    assert parse_sp_energy(_read(fixture), declared_method=declared) is None


@pytest.mark.parametrize(
    ("fixture", "declared", "mutate"),
    [
        pytest.param(
            "mrci/nh2_radical", "MRCI+Q",
            lambda t: t + " Cluster corrected energies           -55.70000000 (Davidson, relaxed reference)\n",
            id="two_davidson_values",
        ),
        pytest.param(
            "mrci/nh2_radical", "MRCI+Q", lambda t: t.replace("(Davidson, relaxed reference)", "(Davidson)"),
            id="reference_not_named",
        ),
        pytest.param(
            "mrci/nh2_radical", "MRCI", lambda t: t + " !MRCI STATE 2.2 Energy               -55.500000000000\n",
            id="two_states",
        ),
        pytest.param(
            "mrci/nh2_radical", "MRCI", lambda t: t.replace("MRCI/cc-pVTZ energy=    -55.786531070962", "MRCI/cc-pVTZ energy=    -55.793465420000"),
            id="result_line_is_not_the_state_energy",
        ),
        pytest.param(
            "mrci/nh2_radical", "MRCI", lambda t: t.replace("MRCI/cc-pVTZ energy=", "MRCI energy:"), id="no_mrci_result_line",
        ),
        pytest.param(
            "mrci_f12_nh2", "MRCI-F12", lambda t: t.replace("Singles corrected total energy", "Singles total energy"),
            id="no_singles_corrected_total",
        ),
        pytest.param(
            "mrci_f12_nh2", "MRCI-F12", lambda t: t.replace("energy=    -55.809235529505", "energy=    -55.808671728793"),
            id="result_line_is_not_the_singles_corrected_total",
        ),
        pytest.param(
            "mrci_f12_nh2", "MRCI-F12", lambda t: t.replace("MRCI-F12/aug-cc-pVTZ-F12 energy=", "MRCI-F12 energy:"),
            id="no_result_line",
        ),
    ],
)
def test_multireference_energy_is_not_read_from_an_ambiguous_or_missing_line(fixture, declared, mutate) -> None:
    log = _read(fixture)
    assert parse_sp_energy(log, declared_method=declared) is not None
    assert mutate(log) != log
    assert parse_sp_energy(mutate(log), declared_method=declared) is None


# ---------------------------------------------------------------------------
# frozen core, as the correlated program reports it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["ch4_closed_shell", "mrci/nh2_radical", "mrci_f12_nh2", "ccsd_t_n2h4", "uccsd_t_optg"])
def test_frozen_core_is_reported_when_every_core_orbital_is_frozen(fixture) -> None:
    (row,) = parse_reported_parameters(_read(fixture))
    assert (row["canonical_key"], row["canonical_value"], row["statement_kind"]) == ("core.frozen", "frozen_core", "reported")


#: The orbital counts of the correlated program of ``ch4_closed_shell``, and the same block when no orbital is
#: frozen: no core line (the H2 logs show the line is left out at zero), every occupied orbital closed-shell.
_FROZEN_BLOCK = (
    " Number of core orbitals:           1 (   1   0   0   0 )\n"
    " Number of closed-shell orbitals:   4 (   1   1   1   1 )\n"
)
_ALL_ELECTRON_BLOCK = " Number of closed-shell orbitals:   5 (   2   1   1   1 )\n"
_SECOND_PROGRAM = "\n PROGRAM * CCSD (Closed-shell coupled cluster)     Authors: C. Hampel, H.-J. Werner, 1991\n\n"


def test_all_electron_is_reported_when_the_closed_shell_orbitals_hold_every_electron() -> None:
    log = _read("ch4_closed_shell")
    assert log.count(_FROZEN_BLOCK) == 1
    (row,) = parse_reported_parameters(log.replace(_FROZEN_BLOCK, _ALL_ELECTRON_BLOCK))
    assert (row["canonical_value"], row["statement_kind"]) == ("all_electron", "reported")


def test_all_electron_ci_block_is_one_whose_valence_space_holds_every_electron() -> None:
    log = _read("mrci/nh2_radical")
    old = (
        " Number of electrons in valence space:                      7\n",
        " Number of core orbitals:           1 (   1   0 )\n",
    )
    assert all(log.count(line) == 1 for line in old)
    no_core_line = log.replace(old[1], "")
    assert parse_reported_parameters(no_core_line) == []
    log = no_core_line.replace(old[0], " Number of electrons in valence space:                      9\n")
    (row,) = parse_reported_parameters(log)
    assert row["canonical_value"] == "all_electron"


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda t: t.replace("Number of core orbitals:           1 (", "Number of core orbitals:           2 ("), id="more_than_the_core"),
        pytest.param(lambda t: t.replace(_FROZEN_BLOCK, ""), id="block_states_no_orbital_count"),
        pytest.param(
            lambda t: t.replace(_FROZEN_BLOCK, " Number of closed-shell orbitals:   4 (   1   1   1   1 )\n"),
            id="block_without_core_line_does_not_hold_every_electron",
        ),
        pytest.param(lambda t: t + _SECOND_PROGRAM + _ALL_ELECTRON_BLOCK, id="frozen_step_then_all_electron_step"),
        pytest.param(lambda t: t + _SECOND_PROGRAM, id="second_step_states_nothing"),
        pytest.param(
            lambda t: t + "\n PROGRAM * RS2C (Multireference RS Perturbation Theory)\n" + _FROZEN_BLOCK,
            id="program_outside_the_table",
        ),
        pytest.param(lambda t: t.replace("PROGRAM * CCSD", "PROGRAM * SOMETHING"), id="no_correlated_program"),
    ],
)
def test_no_core_row_unless_every_correlated_program_states_the_same_core(mutate) -> None:
    log = _read("ch4_closed_shell")
    assert mutate(log) != log
    assert parse_reported_parameters(mutate(log)) == []


def test_partial_core_gives_no_row() -> None:
    log = _read("ccsd_t_n2h4")
    assert log.count("Number of core orbitals:           2") == 1
    assert parse_reported_parameters(log.replace("Number of core orbitals:           2", "Number of core orbitals:           1")) == []


def test_a_molecule_without_core_orbitals_reports_nothing() -> None:
    assert parse_reported_parameters(_read("mrci/h_atom")) == []


def test_h2_reports_nothing_though_every_electron_is_correlated() -> None:
    """The counts an H2 CCSD(T)-F12 log prints (trimmed to the lines the reader uses)."""
    log = (
        " NUCLEAR CHARGE:                    2\n"
        " NUMBER OF INNER CORE ORBITALS:     0   (    0Ag  +    0B3u )\n"
        " NUMBER OF OUTER CORE ORBITALS:     0   (    0Ag  +    0B3u )\n"
        " NELEC=    2   SYM=1   MS2= 0   THRE=1.0D-08   THRD=3.2D-06\n"
        " PROGRAM * CCSD (Closed-shell coupled cluster)     Authors: C. Hampel, H.-J. Werner, 1991\n"
        " Number of closed-shell orbitals:   1 (   1   0   0   0   0   0   0   0 )\n"
        " Number of external orbitals:      51 (  11   6   6   2  12   6   6   2 )\n"
    )
    assert parse_reported_parameters(log) == []
    with_a_core = (
        log.replace("OUTER CORE ORBITALS:     0", "OUTER CORE ORBITALS:     1")
        .replace("NELEC=    2", "NELEC=    4")
        .replace("closed-shell orbitals:   1 (   1", "closed-shell orbitals:   2 (   2")
    )
    assert [row["canonical_value"] for row in parse_reported_parameters(with_a_core)] == ["all_electron"]


# ---------------------------------------------------------------------------
# declared multireference spellings
# ---------------------------------------------------------------------------

_DAVIDSON_SPELLINGS = ["+Q", "+q", "+Davidson", "+davidson", "(Q)", "+Q(Davidson)", " + Q", " +Q (Davidson)"]


@pytest.mark.parametrize("suffix", _DAVIDSON_SPELLINGS)
@pytest.mark.parametrize(
    ("fixture", "base", "canonical", "energy"),
    [
        ("mrci/nh2_radical", "MRCI", "mrci+q", -55.79346542),
        ("mrci/nh2_radical", "MRCISD", "mrci+q", -55.79346542),
        ("mrci_f12_nh2", "MRCI-F12", "mrci-f12+q", -55.81675073),
        ("mrci_f12_nh2", "mrci-f12", "mrci-f12+q", -55.81675073),
    ],
)
def test_every_davidson_spelling_of_both_families(fixture, base, canonical, energy, suffix) -> None:
    assert molpro.canonical_declared_method(base + suffix) == canonical
    assert parse_sp_energy(_read(fixture), declared_method=base + suffix) == pytest.approx(energy, abs=1e-12)


@pytest.mark.parametrize(
    ("declared", "canonical"),
    [("MRCI", "mrci"), ("MRCISD", "mrci"), ("mrci-f12", "mrci-f12"), ("MRCI - F12", "mrci-f12")],
)
def test_uncorrected_spellings(declared, canonical) -> None:
    assert molpro.canonical_declared_method(declared) == canonical


@pytest.mark.parametrize(
    "declared",
    [
        "MRCI+Pople", "MRCI+QQ", "MRCIQ", "MRCI+Q+Q", "MRCI-F12+ACPF", "MRCI+Q(Pople)", "MRCI(Davidson)",
        "MRCISD-F12+Q", "MRCISDT+Q", "Q", "+Q", "CASSCF+Q",
    ],
)
def test_any_other_spelling_is_not_a_multireference_ci_method(declared) -> None:
    assert molpro.canonical_declared_method(declared) not in ("mrci", "mrci+q", "mrci-f12", "mrci-f12+q")
    assert parse_sp_energy(_read("mrci/nh2_radical"), declared_method=declared) is None
    assert parse_sp_energy(_read("mrci_f12_nh2"), declared_method=declared) is None


def test_a_method_of_another_family_keeps_its_own_key() -> None:
    assert molpro.canonical_declared_method("CCSD(T)-F12b") == "ccsd(t)-f12b"
    assert molpro.canonical_declared_method("B3LYP + Q") == "b3lyp + q"


def test_the_davidson_suffix_table_has_no_other_row() -> None:
    from tckdb_schemas.method_names import MRCI_DAVIDSON_SPELLINGS

    assert sorted(MRCI_DAVIDSON_SPELLINGS) == ["(q)", "+davidson", "+q", "+q(davidson)"]


# ---------------------------------------------------------------------------
# no single-point energy from a job that moves the geometry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("directive", ["optg", "{optg}", "frequencies", "{frequencies}", "freq"])
@pytest.mark.parametrize(
    ("fixture", "command", "declared"),
    [
        ("ch4_closed_shell", " ccsd(t)-f12;\n", None),
        ("ch4_closed_shell", " ccsd(t)-f12;\n", "CCSD(T)-F12b"),
        ("ch3_radical", " uccsd(t)-f12;\n", None),
        ("mrci/nh2_radical", " {mrci;\n", "MRCI"),
        ("mrci/nh2_radical", " {mrci;\n", "MRCI+Q"),
        ("mrci_f12_nh2", " {mrci-f12;\n", "MRCI-F12"),
        ("mrci_f12_nh2", " {mrci-f12;\n", "MRCI-F12+Q"),
    ],
)
def test_no_family_gives_a_single_point_energy_from_a_job_that_moves_the_geometry(
    fixture, command, declared, directive
) -> None:
    log = _read(fixture)
    assert log.count(command) == 1
    assert parse_sp_energy(log, declared_method=declared) is not None
    assert parse_sp_energy(log.replace(command, f" {directive};\n{command}"), declared_method=declared) is None


# ---------------------------------------------------------------------------
# declared method given in several compared forms
# ---------------------------------------------------------------------------


def test_f12_convention_is_read_from_any_compared_form_of_the_declared_method() -> None:
    log = _read("ch4_closed_shell")
    assert parse_sp_energy(log, declared_method={"ccsd(t)-f12b/ri", "ccsd(t)-f12b"}) == pytest.approx(-40.454357142403)
    assert parse_sp_energy(log, declared_method={"ccsd(t)-f12a/ri", "ccsd(t)-f12a"}) == pytest.approx(-40.457885930635)


# ---------------------------------------------------------------------------
# SCF level shift the log prints
# ---------------------------------------------------------------------------

_SHIFT_2022 = (
    "ch2co_ketene", "c4h6o", "ch3_radical", "ch4_closed_shell", "hcco_radical", "thf_ring",
    "mrci/h_atom", "mrci/hydrazine_closed", "mrci/n2h2c_closed", "mrci/n2h3_radical", "mrci/nh2_radical", "mrci/ts2",
)  # fmt: skip
_NO_SHIFT = ("ccsd_t_n2h4", "mrci_f12_nh2", "uccsd_t_optg")
_PDEP = FIXTURES.parent / "pdep" / "hydrazine_mrci" / "Data"


def _shift_rows(text: str) -> list[dict]:
    return [r for r in parse_reported_settings(text) if r["canonical_key"] == "scf.level_shift"]


@pytest.mark.parametrize("fixture", _SHIFT_2022)
def test_level_shift_is_reported_from_every_log_that_prints_it(fixture) -> None:
    (row,) = _shift_rows(_read(fixture))
    assert row["canonical_value"] == "closed=0.0,open=0.0,gap_min=0.3"
    assert row["raw_key"] == "Level shifts"
    assert (row["section"], row["value_type"], row["unit"], row["statement_kind"]) == (
        "scf", "string", "Eh", "reported",
    )  # fmt: skip


def test_level_shift_closed_and_open_are_read_in_place() -> None:
    (row,) = _shift_rows(_read("molpro_TS_freq.out"))
    assert row["canonical_value"] == "closed=-0.6,open=-0.3"


@pytest.mark.parametrize("fixture", _NO_SHIFT)
def test_no_level_shift_row_when_the_log_prints_none(fixture) -> None:
    assert _shift_rows(_read(fixture)) == []


@pytest.mark.parametrize("name", ["N2H4", "TS1"])
def test_no_level_shift_row_for_a_pdep_log_that_prints_none(name) -> None:
    assert _shift_rows((_PDEP / name / "sp.out").read_text()) == []


def test_level_shift_lines_that_disagree_give_no_row() -> None:
    log = _read("ch4_closed_shell")
    line = " Level shifts:    0.00 (CLOSED)    0.00 (OPEN)    0.30 (GAP_MIN)\n"
    assert line in log
    assert len(_shift_rows(log + line)) == 1
    assert _shift_rows(log + line.replace("0.00 (CLOSED)", "0.50 (CLOSED)")) == []


def test_reported_settings_are_core_and_level_shift() -> None:
    rows = parse_reported_settings(_read("ch4_closed_shell"))
    assert sorted(r["canonical_key"] for r in rows) == ["core.frozen", "scf.level_shift"]
    assert [r["canonical_key"] for r in parse_reported_parameters(_read("ch4_closed_shell"))] == ["core.frozen"]


# ---------------------------------------------------------------------------
# Density fitting inside the method names no level-of-theory qualifier
# ---------------------------------------------------------------------------

_F12 = ("ch4_closed_shell", "ch3_radical", "ch2co_ketene", "c4h6o", "hcco_radical", "thf_ring")


@pytest.mark.parametrize("fixture", _F12)
def test_molpro_density_fitting_is_not_a_level_or_run_parameter(fixture) -> None:
    text = _read(fixture)
    assert "DF-" in text
    mb = molpro.parse_method_basis(text)
    assert mb["aux_basis"] is None and mb["cabs_basis"] is None
    rows = molpro.parse_molpro_log(text=text)["parameters"] + parse_reported_settings(text)
    assert not [r for r in rows if r["canonical_key"] == "ri.approximation"]


# ---------------------------------------------------------------------------
# Level of theory is what it was for every real Molpro log
# ---------------------------------------------------------------------------

_CC = ["ccsd(t)-f12", "ccsd(t)-f12a", "ccsd(t)-f12b"]
_UCC = ["uccsd(t)-f12", "uccsd(t)-f12a", "uccsd(t)-f12b"]
_MRCI = ["mrci", "mrci+q"]


_RHF_ROHF = ("restricted", "restricted_open")


def _lot(methods, basis, open_shell=None, reference=None) -> dict:
    return {"methods": methods, "basis": basis, "open_shell_variant": open_shell, "reference_spin_treatments": reference}


def _mb(method, basis, *, refs=None) -> dict:
    return {"method": method, "basis": basis, "aux_basis": None, "cabs_basis": None, "reference_methods": refs}


_MRCI_REFS = ["rhf", "casscf"]

# ``parse_level_of_theory`` and ``parse_method_basis`` as returned for each log, whole.
_LEVEL_AND_PAIR = {
    "c4h6o/input.out": (_lot(_CC, "cc-pvtz-f12", reference=_RHF_ROHF), _mb("ccsd(t)-f12", "cc-pvtz-f12")),
    "ccsd_t_n2h4/input.out": (_lot(["ccsd(t)"], "aug-cc-pvqz", reference=_RHF_ROHF), _mb(None, "aug-cc-pvqz")),
    "ch2co_ketene/input.out": (_lot(_CC, "cc-pvtz-f12", reference=_RHF_ROHF), _mb("ccsd(t)-f12", "cc-pvtz-f12")),
    "ch3_radical/input.out": (_lot(_UCC, "cc-pvtz-f12", "u", _RHF_ROHF), _mb("uccsd(t)-f12", "cc-pvtz-f12")),
    "ch4_closed_shell/input.out": (_lot(_CC, "cc-pvtz-f12", reference=_RHF_ROHF), _mb("ccsd(t)-f12", "cc-pvtz-f12")),
    "hcco_radical/input.out": (_lot(_UCC, "cc-pvtz-f12", "u", _RHF_ROHF), _mb("uccsd(t)-f12", "cc-pvtz-f12")),
    "molpro_TS_freq.out": (None, _mb(None, "aug-cc-pvtz")),
    "mrci/h_atom/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci/hydrazine_closed/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci/n2h2c_closed/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci/n2h3_radical/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci/nh2_radical/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci/ts2/input.out": (_lot(_MRCI, "cc-pvtz"), _mb("mrci", "cc-pvtz", refs=_MRCI_REFS)),
    "mrci_f12_nh2/input.out": (
        _lot(["mrci-f12", "mrci-f12+q"], "aug-cc-pvtz-f12"),
        _mb("mrci-f12", "aug-cc-pvtz-f12", refs=["hf", "casscf"]),
    ),
    "thf_ring/input.out": (_lot(_CC, "cc-pvtz-f12", reference=_RHF_ROHF), _mb("ccsd(t)-f12", "cc-pvtz-f12")),
    "uccsd_t_optg/input.out": (_lot(["uccsd(t)"], "aug-cc-pvtz", "u", _RHF_ROHF), _mb(None, "aug-cc-pvtz")),
    "pdep/hydrazine_mrci/Data/N2H4/sp.out": (None, _mb("mrci", None)),
    "pdep/hydrazine_mrci/Data/TS1/sp.out": (None, _mb("mrci", None)),
}


def _log_of(key: str) -> str:
    path = FIXTURES / key
    if path.is_file():
        return path.read_text()
    if (path / "input.out").is_file():
        return (path / "input.out").read_text()
    return (FIXTURES.parent / key).read_text()


@pytest.mark.parametrize("key", sorted(_LEVEL_AND_PAIR))
def test_level_of_theory_and_method_basis_are_unchanged_for_every_molpro_fixture(key) -> None:
    text = _log_of(key)
    lot, pair = _LEVEL_AND_PAIR[key]
    assert parse_level_of_theory(text) == lot
    assert molpro.parse_method_basis(text) == pair
