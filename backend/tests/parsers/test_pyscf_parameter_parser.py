"""The PySCF output-log reader, against the real logs in ``tests/fixtures/pyscf/``.

Only what those five files print is read: the version, charge and spin, the level of theory, the settings the SCF
blocks report, the starting geometry and, for a log that is one converged SCF run, its energy. Nothing else.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM, OUTPUT_LOG_READS
from app.services import pyscf_parameter_parser as p
from app.services.hessian_parsing import parse_hessian_from_artifact

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "pyscf"

CLOSED_SHELL_OPT = "success_closed_shell_opt.pyscf.log"
OPEN_SHELL_FREQ = "success_open_shell_freq.pyscf.log"
OPT_NOT_CONVERGED = "failed_opt_not_converged.pyscf.log"
SCF_NOT_CONVERGED = "failed_scf_not_converged.pyscf.log"
TRACEBACK = "failed_exception.pyscf.log"
BANNERED = [CLOSED_SHELL_OPT, OPEN_SHELL_FREQ, OPT_NOT_CONVERGED, SCF_NOT_CONVERGED]
DISP_D3BJ = "disp_d3bj.pyscf.log"
XC_SUFFIX_D3BJ = "xc_suffix_d3bj.pyscf.log"
DISP_D4 = "disp_d4.pyscf.log"
NO_DISP = "no_disp.pyscf.log"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text()


def _replace_line(text: str, old: str, new: str, *, count: int = 1) -> str:
    assert old in text, old
    return text.replace(old, new, count)


# ---------------------------------------------------------------------------
# Program version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", BANNERED)
def test_the_version_is_read_from_the_banner_line(name):
    assert p.parse_software_version(_text(name)) == {
        "name": "pyscf",
        "version": "2.13.1",
        "build": None,
        "release_date_raw": None,
    }


def test_a_traceback_without_a_banner_has_no_version():
    assert p.parse_software_version(_text(TRACEBACK)) is None


def test_a_development_release_is_not_read_as_a_release():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "PySCF version 2.13.1\n", "PySCF version 2.13.1.dev0\n")
    assert p.parse_software_version(text) is None


def test_a_version_the_banner_does_not_state_alone_on_its_line_is_not_read():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "PySCF version 2.13.1\n", "PySCF version 2.13.1 (patched)\n")
    assert p.parse_software_version(text) is None


# ---------------------------------------------------------------------------
# Charge and multiplicity: the printed spin is 2S, never the multiplicity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (CLOSED_SHELL_OPT, (0, 1)),
        (OPT_NOT_CONVERGED, (0, 1)),
        (SCF_NOT_CONVERGED, (0, 1)),
        (OPEN_SHELL_FREQ, (0, 2)),
    ],
)
def test_the_multiplicity_is_the_printed_spin_plus_one(name, expected):
    assert p.parse_charge_multiplicity(_text(name)) == expected


def test_a_printed_spin_of_two_is_a_triplet():
    text = _replace_line(
        _text(OPEN_SHELL_FREQ),
        "[INPUT] spin (= nelec alpha-beta = 2S) = 1",
        "[INPUT] spin (= nelec alpha-beta = 2S) = 2",
    )
    assert p.parse_charge_multiplicity(text) == (0, 3)


def test_a_negative_printed_spin_gives_the_multiplicity_of_its_magnitude():
    text = _replace_line(
        _text(OPEN_SHELL_FREQ),
        "[INPUT] spin (= nelec alpha-beta = 2S) = 1",
        "[INPUT] spin (= nelec alpha-beta = 2S) = -1",
    )
    assert p.parse_charge_multiplicity(text) == (0, 2)


def test_a_charge_is_read_with_its_sign():
    text = _replace_line(_text(CLOSED_SHELL_OPT), "[INPUT] charge = 0", "[INPUT] charge = -1")
    assert p.parse_charge_multiplicity(text) == (-1, 1)


def test_a_log_without_input_lines_states_no_charge_or_multiplicity():
    assert p.parse_charge_multiplicity(_text(TRACEBACK)) is None


def test_two_input_blocks_that_disagree_state_nothing():
    text = _text(OPEN_SHELL_FREQ)
    other = _replace_line(text, "[INPUT] charge = 0", "[INPUT] charge = 1")
    assert p.parse_charge_multiplicity(text + other) is None


# ---------------------------------------------------------------------------
# Level of theory
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "reference"),
    [
        (CLOSED_SHELL_OPT, ("restricted",)),
        (OPT_NOT_CONVERGED, ("restricted",)),
        (SCF_NOT_CONVERGED, ("restricted",)),
        (OPEN_SHELL_FREQ, ("unrestricted",)),
    ],
)
def test_the_functional_basis_and_reference_are_read(name, reference):
    assert p.parse_method_basis(_text(name)) == {
        "method": "b3lyp",
        "methods": ["b3lyp"],
        "basis": "sto-3g",
        "open_shell_variant": None,
        "reference_spin_treatments": reference,
    }


def test_a_scanner_block_is_a_restricted_reference_too():
    # The optimisation logs print RKS_Scanner blocks; the first block of each is a plain RKS.
    text = _text(CLOSED_SHELL_OPT)
    assert "method = RKS_Scanner" in text
    assert p.parse_method_basis(text)["reference_spin_treatments"] == ("restricted",)


def test_a_basis_given_per_element_is_not_read():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "basis = sto-3g", "basis = {'O': 'sto-3g', 'H': '6-31g'}")
    assert p.parse_method_basis(text) is None


def test_a_basis_that_is_not_one_token_is_not_read():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "basis = sto-3g", "basis = sto-3g extra")
    assert p.parse_method_basis(text) is None


def test_a_functional_that_is_not_one_token_is_not_read():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "XC functionals = b3lyp", "XC functionals = 0.2*HF + 0.8*b88,lyp")
    assert p.parse_method_basis(text) is None


def test_blocks_that_name_different_functionals_state_no_level():
    text = _text(CLOSED_SHELL_OPT)
    first, rest = text.split("XC functionals = b3lyp", 1)
    assert p.parse_method_basis(first + "XC functionals = pbe" + rest) is None


def test_an_unrecognised_method_gives_no_reference_spin_treatment():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "method = UKS", "method = ROKS")
    level = p.parse_method_basis(text)
    assert level is not None and level["reference_spin_treatments"] is None and level["method"] == "b3lyp"


def _level_with(basis: str | None = None, functional: str | None = None) -> dict | None:
    text = _text(OPEN_SHELL_FREQ)
    if basis is not None:
        text = _replace_line(text, "basis = sto-3g", f"basis = {basis}")
    if functional is not None:
        text = text.replace("XC functionals = b3lyp", f"XC functionals = {functional}")
    return p.parse_method_basis(text)


@pytest.mark.parametrize(
    ("printed", "catalogue"),
    [
        ("ccpvdz", "cc-pvdz"),
        ("CCPVTZ", "cc-pvtz"),
        ("augccpvdz", "aug-cc-pvdz"),
        ("daugccpvtz", "d-aug-cc-pvtz"),
        ("ccpcvqz", "cc-pcvqz"),
        ("def2svp", "def2-svp"),
        ("def2-tzvp", "def2-tzvp"),
        ("631g", "6-31g"),
        ("631g*", "6-31g*"),
        ("631+g**", "6-31+g**"),
        ("6311g*", "6-311g*"),
        ("6311++g(d,p)", "6-311++g(d,p)"),
        ("321g", "3-21g"),
        ("sto3g", "sto-3g"),
        ("6-31g*", "6-31g*"),
        ("631gs", "6-31g*"),
        ("631+gss", "6-31+g**"),
        ("6311++gss", "6-311++g**"),
    ],
)
def test_a_basis_pyscf_spelled_without_its_hyphens_is_read_in_the_catalogue_spelling(printed, catalogue):
    assert _level_with(basis=printed)["basis"] == catalogue


@pytest.mark.parametrize(("printed", "catalogue"), [("wb97x_d", "wb97x-d"), ("wb97m_v", "wb97m-v"), ("camb3lyp", "camb3lyp"), ("PBE0", "pbe0")])
def test_a_functional_with_libxc_underscores_is_read_with_hyphens(printed, catalogue):
    level = _level_with(functional=printed)
    assert level["method"] == catalogue and level["methods"] == [catalogue]


def test_a_basis_outside_the_known_spellings_is_read_and_the_functional_is_kept():
    level = _level_with(basis="mybasis")
    assert level["basis"] == "mybasis" and level["method"] == "b3lyp"


@pytest.mark.parametrize(
    ("printed", "key"),
    [
        ("lanl2dz", "lanl2dz"),
        ("LANL2DZ", "lanl2dz"),
        ("pcseg1", "pcseg1"),
        ("madef2svp", "madef2svp"),
        ("CCPVDZF12", "cc-pvdzf12"),
    ],
)
def test_an_uncatalogued_basis_is_read_under_its_identity_key(printed, key):
    level = _level_with(basis=printed)
    assert level["basis"] == key and level["method"] == "b3lyp"


def test_an_unknown_functional_with_an_uncatalogued_basis_still_states_the_basis():
    level = _level_with(basis="lanl2dz", functional="notafunctional")
    assert level["method"] is None and level["methods"] == [] and level["basis"] == "lanl2dz"


@pytest.mark.parametrize("printed", ["/tmp/my.nw", "my.dat", "basis:x"])
def test_a_path_or_repr_shaped_basis_is_not_read(printed):
    level = _level_with(basis=printed)
    assert level["basis"] is None and level["method"] == "b3lyp"


def test_a_functional_that_is_not_a_known_method_is_left_unread_and_the_basis_is_kept():
    level = _level_with(functional="notafunctional")
    assert level["method"] is None and level["methods"] == [] and level["basis"] == "sto-3g"


def test_a_path_shaped_basis_with_an_unknown_functional_states_no_level():
    assert _level_with(basis="/tmp/my.nw", functional="notafunctional") is None


def test_a_traceback_has_no_level():
    assert p.parse_method_basis(_text(TRACEBACK)) is None


# ---------------------------------------------------------------------------
# Dispersion correction
# ---------------------------------------------------------------------------

D3_LINES = "Calc dispersion correction with DFTD3.\nParameters: xc=b3lyp, version=d3bj, atm=False\n"


def _dispersion_rows(text: str) -> list[dict]:
    return [row for row in p.parse_reported_parameters(text) if row["raw_key"] == "dispersion"]


@pytest.mark.parametrize(
    ("name", "raw", "canonical"),
    [(DISP_D3BJ, "d3bj", "d3_bj"), (XC_SUFFIX_D3BJ, "d3bj", "d3_bj"), (DISP_D4, "d4", "d4")],
)
def test_the_dispersion_lines_are_read_in_the_vocabulary_the_other_programs_use(name, raw, canonical):
    assert p.parse_dispersion(_text(name)) == (raw, canonical)
    assert _dispersion_rows(_text(name)) == [
        _row("dispersion", raw, "dispersion.correction", canonical, "dispersion", "string")
    ]


def test_a_log_that_could_have_shown_a_dispersion_and_shows_none_states_none():
    assert p.parse_dispersion(_text(NO_DISP)) == ("none", "none")
    # No line says "none", so nothing is reported as a row.
    assert _dispersion_rows(_text(NO_DISP)) == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (CLOSED_SHELL_OPT, ("none", "none")),
        (OPEN_SHELL_FREQ, ("none", "none")),
        (OPT_NOT_CONVERGED, ("none", "none")),
        (SCF_NOT_CONVERGED, None),
        (TRACEBACK, None),
    ],
)
def test_the_earlier_fixtures_state_no_dispersion_only_where_an_energy_evaluation_completed(name, expected):
    assert p.parse_dispersion(_text(name)) == expected
    assert _dispersion_rows(_text(name)) == []


def test_the_echoed_script_is_not_read_as_a_dispersion_line():
    # The script comments of no_disp.pyscf.log name ``mf.disp = 'd3bj'`` and ``mf.disp = 'd4'``.
    text = _text(NO_DISP)
    assert "mf.disp = 'd3bj'" in text and "mf.disp = 'd4'" in text
    assert p.parse_dispersion(text) == ("none", "none")


def test_a_dispersion_suffix_in_the_functional_is_split_when_the_lines_confirm_it():
    assert p.parse_method_basis(_text(XC_SUFFIX_D3BJ))["method"] == "b3lyp"
    assert p.parse_method_basis(_text(XC_SUFFIX_D3BJ))["methods"] == ["b3lyp"]
    assert p.parse_method_basis(_text(DISP_D3BJ))["method"] == "b3lyp"


def test_a_suffix_the_lines_do_not_state_is_not_split():
    text = _replace_line(_text(NO_DISP), "XC functionals = b3lyp", "XC functionals = b3lyp-d3bj", count=-1)
    assert p.parse_method_basis(text)["method"] == "b3lyp-d3bj"


def test_a_suffix_that_names_another_dispersion_than_the_lines_is_not_split():
    text = _replace_line(_text(DISP_D4), "XC functionals = b3lyp", "XC functionals = b3lyp-d3bj", count=-1)
    assert p.parse_method_basis(text)["method"] == "b3lyp-d3bj"


def test_a_functional_refitted_with_its_dispersion_keeps_its_name():
    text = _replace_line(_text(XC_SUFFIX_D3BJ), "XC functionals = b3lyp-d3bj", "XC functionals = wb97x-d3bj", count=-1)
    assert p.parse_method_basis(text)["method"] != "wb97x"


def test_the_version_token_is_preferred_over_the_engine_word():
    text = _replace_line(_text(DISP_D3BJ), "version=d3bj", "version=d3zero", count=-1)
    assert p.parse_dispersion(text) == ("d3zero", "d3_zero")


def test_a_dftd3_line_without_a_version_is_not_guessed_as_becke_johnson():
    text = _replace_line(_text(DISP_D3BJ), "Parameters: xc=b3lyp, version=d3bj, atm=False\n", "", count=-1)
    assert p.parse_dispersion(text) == ("d3", None)
    (row,) = _dispersion_rows(text)
    assert row["canonical_key"] is None and row["canonical_value"] is None


def test_a_version_outside_the_closed_set_is_kept_raw_only():
    text = _replace_line(_text(DISP_D3BJ), "version=d3bj", "version=d3bjm", count=-1)
    assert p.parse_dispersion(text) == ("d3bjm", None)


def test_blocks_that_state_different_dispersions_state_none():
    text = _text(CLOSED_SHELL_OPT)
    first = text.index("init E=")
    text = text[:first] + D3_LINES + text[first:]
    assert p.parse_dispersion(text) is None


def test_a_log_below_the_level_that_prints_the_lines_does_not_state_no_dispersion():
    text = _replace_line(_text(NO_DISP), "[INPUT] verbose = 4", "[INPUT] verbose = 3")
    assert p.parse_dispersion(text) is None
    # A line the log does print is read whatever its verbosity line says.
    stated = _replace_line(_text(DISP_D3BJ), "[INPUT] verbose = 4", "[INPUT] verbose = 3")
    assert p.parse_dispersion(stated) == ("d3bj", "d3_bj")


def test_a_log_with_no_completed_energy_evaluation_does_not_state_no_dispersion():
    text = _replace_line(_text(NO_DISP), "converged SCF energy", "SCF energy")
    assert p.parse_dispersion(text) is None


def test_a_block_that_never_printed_an_info_line_does_not_state_no_dispersion():
    text = _replace_line(_text(NO_DISP), "init E= ", "init energy ")
    assert p.parse_dispersion(text) is None


# ---------------------------------------------------------------------------
# Settings the SCF reports
# ---------------------------------------------------------------------------


def _row(raw_key, raw_value, canonical_key, canonical_value, section, value_type, unit=None):
    return {
        "raw_key": raw_key,
        "raw_value": raw_value,
        "canonical_key": canonical_key,
        "canonical_value": canonical_value,
        "section": section,
        "value_type": value_type,
        "unit": unit,
        "statement_kind": "reported",
    }


def _expected_rows(max_cycles: str) -> list[dict]:
    return [
        _row("symmetry", "False", "symmetry.disabled", "true", "symmetry", "bool"),
        _row("initial guess", "minao", "guess.strategy", "minao", "general", "string"),
        _row("damping factor", "0", None, None, "scf", "int"),
        _row("level_shift factor", "0", None, None, "scf", "int"),
        _row("DIIS", "<class 'pyscf.scf.diis.CDIIS'>", None, None, "scf", "string"),
        _row("diis_start_cycle", "1", None, None, "scf", "int"),
        _row("diis_space", "8", None, None, "scf", "int"),
        _row("diis_damp", "0", None, None, "scf", "int"),
        _row("SCF conv_tol", "1e-09", "scf.tol_energy_eh", "1e-09", "scf", "float", "Eh"),
        _row("SCF conv_tol_grad", "None", None, None, "scf", "string"),
        _row("SCF max_cycles", max_cycles, "scf.max_cycles", max_cycles, "scf", "int"),
        _row("direct_scf", "True", None, None, "scf", "bool"),
        _row("direct_scf_tol", "1e-13", None, None, "scf", "float"),
        _row("grids dens level", "3", None, None, "grid", "int"),
        _row("symmetrized grids", "False", None, None, "grid", "bool"),
        _row("small_rho_cutoff", "0", None, None, "scf", "int"),
    ]


def _by_key(rows: list[dict]) -> dict[str, dict]:
    return {row["raw_key"]: row for row in rows}


@pytest.mark.parametrize(
    ("name", "max_cycles"),
    [(CLOSED_SHELL_OPT, "50"), (OPT_NOT_CONVERGED, "50"), (OPEN_SHELL_FREQ, "50"), (SCF_NOT_CONVERGED, "1")],
)
def test_the_reported_settings_are_exactly_these_rows(name, max_cycles):
    assert _by_key(p.parse_reported_parameters(_text(name))) == _by_key(_expected_rows(max_cycles))


def test_the_open_shell_log_reports_in_the_documented_order():
    rows = p.parse_reported_parameters(_text(OPEN_SHELL_FREQ))
    assert [row["raw_key"] for row in rows] == [row["raw_key"] for row in _expected_rows("50")]


def test_no_reported_row_carries_a_path_a_memory_figure_or_an_address():
    for name in BANNERED:
        for row in p.parse_reported_parameters(_text(name)):
            assert "0x" not in row["raw_value"] and "<tmp>" not in row["raw_value"], row
            assert row["raw_key"] not in {"chkfile to save SCF result", "max_memory", "pruning grids"}, row


def test_a_setting_the_scf_blocks_do_not_all_print_alike_is_not_reported():
    text = _text(CLOSED_SHELL_OPT)
    # Only the first of the SCF blocks gets another threshold.
    changed = _replace_line(text, "SCF conv_tol = 1e-09", "SCF conv_tol = 1e-07")
    rows = _by_key(p.parse_reported_parameters(changed))
    assert "SCF conv_tol" not in rows
    assert rows["SCF max_cycles"]["canonical_value"] == "50"


def test_a_log_without_an_scf_block_reports_nothing():
    assert p.parse_reported_parameters(_text(TRACEBACK)) == []


def test_symmetry_in_use_is_not_reported_as_disabled():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "[INPUT] symmetry False subgroup None", "[INPUT] symmetry True subgroup None")
    rows = _by_key(p.parse_reported_parameters(text))
    assert "symmetry" not in rows


# ---------------------------------------------------------------------------
# Single-point energy
# ---------------------------------------------------------------------------


def test_the_energy_of_a_log_that_is_one_converged_scf_run_is_read():
    assert p.parse_sp_energy(_text(OPEN_SHELL_FREQ)) == -74.6589066218241


@pytest.mark.parametrize("name", [CLOSED_SHELL_OPT, OPT_NOT_CONVERGED])
def test_an_optimisation_log_of_many_scf_runs_gives_no_energy(name):
    assert p.parse_sp_energy(_text(name)) is None


def test_an_scf_that_did_not_converge_gives_no_energy():
    assert p.parse_sp_energy(_text(SCF_NOT_CONVERGED)) is None


def test_the_not_converged_line_alone_refuses_a_converged_looking_energy():
    # The unconverged log's own energy line is ``SCF energy =``, so the refusal is built from real lines of two
    # fixtures: the converged line of the frequency log placed before the not-converged line of the other log.
    unconverged = _text(SCF_NOT_CONVERGED)
    converged_line = "converged SCF energy = -74.6589066218241  <S^2> = 0.75101195  2S+1 = 2.0010117\n"
    assert converged_line.split()[0] in _text(OPEN_SHELL_FREQ)
    spliced = _replace_line(unconverged, "SCF not converged.\n", converged_line + "SCF not converged.\n")
    assert p.parse_sp_energy(spliced) is None
    without_guard = spliced.replace("SCF not converged.\n", "")
    assert p.parse_sp_energy(without_guard) == -74.6589066218241


def test_only_the_converged_line_is_an_energy():
    text = _replace_line(
        _text(OPEN_SHELL_FREQ), "converged SCF energy = -74.6589066218241", "SCF energy = -74.6589066218241"
    )
    assert p.parse_sp_energy(text) is None


def test_a_double_hybrid_functional_gives_no_energy():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "XC functionals = b3lyp", "XC functionals = b2plyp")
    assert p.parse_sp_energy(text) is None


def test_a_log_that_prints_two_converged_energies_in_one_scf_block_gives_none():
    text = _text(OPEN_SHELL_FREQ)
    doubled = text.replace(
        "converged SCF energy = -74.6589066218241",
        "converged SCF energy = -74.6589066218241\nconverged SCF energy = -74.6",
        1,
    )
    assert p.parse_sp_energy(doubled) is None


def test_a_traceback_gives_no_energy():
    assert p.parse_sp_energy(_text(TRACEBACK)) is None


def test_the_energy_does_not_depend_on_the_declared_method():
    assert p.parse_sp_energy(_text(OPEN_SHELL_FREQ), "B3LYP") == -74.6589066218241


# ---------------------------------------------------------------------------
# Starting geometry
# ---------------------------------------------------------------------------

WATER = [("O", 0.0, 0.0, 0.13), ("H", 0.0, 0.77, -0.47), ("H", 0.0, -0.77, -0.47)]
OH = [("O", 0.0, 0.0, 0.0), ("H", 0.0, 0.0, 0.9738)]


@pytest.mark.parametrize(
    ("name", "atoms"),
    [(CLOSED_SHELL_OPT, WATER), (OPT_NOT_CONVERGED, WATER), (SCF_NOT_CONVERGED, WATER), (OPEN_SHELL_FREQ, OH)],
)
def test_the_starting_geometry_is_the_input_block_in_angstrom(name, atoms):
    assert p.parse_starting_geometry(_text(name)) == (atoms, None)


def test_a_traceback_has_no_geometry():
    atoms, reason = p.parse_starting_geometry(_text(TRACEBACK))
    assert atoms is None and reason


def test_an_input_block_whose_rows_do_not_match_the_atom_count_is_declined():
    text = _replace_line(_text(OPEN_SHELL_FREQ), "[INPUT] num. atoms = 2", "[INPUT] num. atoms = 3")
    atoms, reason = p.parse_starting_geometry(text)
    assert atoms is None and reason


def test_two_input_blocks_are_declined():
    text = _text(OPEN_SHELL_FREQ)
    atoms, reason = p.parse_starting_geometry(text + text)
    assert atoms is None and reason


def test_a_ghost_atom_row_is_declined():
    text = _replace_line(
        _text(OPEN_SHELL_FREQ), "[INPUT]  2 H      0.000000000000", "[INPUT]  2 GHOST-H 0.000000000000"
    )
    atoms, reason = p.parse_starting_geometry(text)
    assert atoms is None and reason


# ---------------------------------------------------------------------------
# The whole-log result and what is not read
# ---------------------------------------------------------------------------


def test_the_result_has_the_shape_the_other_programs_return():
    from app.services import qchem_parameter_parser as q

    parsed = p.parse_pyscf_log(text=_text(OPEN_SHELL_FREQ))
    assert set(parsed) == set(q.parse_qchem_log(text="Welcome to Q-Chem\n"))
    assert parsed["parameters"] == []
    assert parsed["software"]["version"] == "2.13.1"
    assert parsed["charge_multiplicity"] == {"charge": 0, "multiplicity": 2}
    assert parsed["method_basis"]["method"] == "b3lyp"
    assert parsed["method_basis_jobs"] == []
    assert parsed["parser"]["name"] == "pyscf_parameters"


def test_the_log_is_read_from_a_path_too():
    assert p.parse_pyscf_log(path=FIXTURES / OPEN_SHELL_FREQ)["software"]["version"] == "2.13.1"


def test_a_call_without_text_or_path_is_an_error():
    with pytest.raises(ValueError):
        p.parse_pyscf_log()


@pytest.mark.parametrize("name", [*BANNERED, TRACEBACK])
def test_no_hessian_is_read_from_any_pyscf_log(name):
    assert parse_hessian_from_artifact(_text(name), from_hess_file=False) is None


def test_the_coverage_row_reads_everything_but_the_hessian_and_the_point_group():
    assert OUTPUT_LOG_READ_BY_PROGRAM["pyscf"] == set(OUTPUT_LOG_READS) - {"hessian", "point_group"}
