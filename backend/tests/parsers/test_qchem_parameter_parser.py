"""The Q-Chem output-log reader, against real Q-Chem logs.

Every expected value below was read off the fixture by hand (``tests/fixtures/qchem/README.md`` gives each file's
source). Nothing here is synthetic except the truncated and edited copies, which say so.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import parameter_reconciliation
from app.services import qchem_parameter_parser as q
from app.services.ess_software_detection import detect_software_from_text
from app.services.hessian_parsing import parse_hessian_from_artifact
from app.services.parameter_reconciliation import bind_qchem_job
from app.services.sp_energy_reconciliation import parse_sp_energy_from_log

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "qchem"
ALL_FILES = [
    "N2H4_opt_QChem.out",
    "C2H6_freq_QChem.out",
    "NO3_freq_QChem_fails_on_cclib.out",
    "qchem_output.out",
    "H2_opt.out",
    "co.out",
    "npropyl.out",
    "formyl_azide.out",
    "CH4_sp.out",
    "ts004630.log",
]


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


def _job(name: str, number: int) -> str:
    return q.qchem_jobs(_text(name))[number - 1]


def _rows(parsed: dict) -> dict[str, dict]:
    return {row["raw_key"].upper(): row for row in parsed["parameters"]}


# ---------------------------------------------------------------------------
# Program detection and version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ALL_FILES)
def test_every_real_log_is_detected_as_qchem(name):
    assert detect_software_from_text(_text(name)) == "qchem"


def test_the_input_deck_is_not_mistaken_for_a_log():
    assert detect_software_from_text(_text("qchem.in")) is None


@pytest.mark.parametrize(
    ("banner", "program"),
    [
        (" Entering Gaussian System, Link 0=g16\n", "gaussian"),
        ("                 * O   R   C   A *\n", "orca"),
        (" ***  PROGRAM SYSTEM MOLPRO  ***\n", "molpro"),
        ("    Psi4 started on: Monday\n", "psi4"),
        ("   * xtb version 6.7.1 (edcfbbe)\n", "xtb"),
    ],
)
def test_the_other_programs_banners_are_still_their_own(banner, program):
    assert detect_software_from_text(banner) == program


def test_a_passing_mention_of_q_chem_is_not_a_banner():
    assert detect_software_from_text("   normal termination of xtb, see also Q-Chem\n") is None


@pytest.mark.parametrize(
    ("name", "version"),
    [
        ("N2H4_opt_QChem.out", "4.4.0"),
        ("C2H6_freq_QChem.out", "4.4.0"),
        ("NO3_freq_QChem_fails_on_cclib.out", "4.4.0"),
        ("qchem_output.out", "4.4.0"),
        ("CH4_sp.out", "4.4.0"),
        ("co.out", "4.2.0"),
        ("npropyl.out", "4.2.0"),
        ("H2_opt.out", "5.1.0"),
        ("ts004630.log", "5.1.0"),
        # The wrapper script prints "You are running Q-Chem version: 5.0.2"; the program banner says 5.1.0.
        ("formyl_azide.out", "5.1.0"),
        ("CH2OH_freq_QChem61.out", "6.1.0"),
    ],
)
def test_the_version_is_the_program_banner_of_every_job(name, version):
    assert q.parse_software_version(_text(name)) == {
        "name": "qchem",
        "version": version,
        "build": None,
        "release_date_raw": None,
    }


def test_jobs_that_disagree_on_the_version_give_none():
    text = _text("co.out").replace("Q-Chem 4.2.0 for", "Q-Chem 5.1.0 for", 1)
    assert q.parse_software_version(text) is None


# ---------------------------------------------------------------------------
# Jobs and the echoed input
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "types"),
    [
        ("co.out", ["opt", "freq"]),
        ("npropyl.out", ["sp", "freq"]),
        ("formyl_azide.out", ["opt", "freq"]),
        ("qchem_output.out", ["ts", "freq"]),
        ("ts004630.log", ["freq", "ts", "freq"]),
        ("C2H6_freq_QChem.out", ["freq"]),
        ("H2_opt.out", ["opt"]),
    ],
)
def test_a_log_is_split_into_its_jobs_and_each_job_has_its_type(name, types):
    assert [q.job_type(job) for job in q.qchem_jobs(_text(name))] == types


def test_a_deck_is_split_at_its_separator():
    jobs = q.qchem_jobs(_text("qchem.in"))
    assert [q.job_type(job) for job in jobs] == ["ts", "freq"]


def test_the_echo_is_the_user_input_block_and_nothing_after_it():
    echo = q.input_echo(_job("co.out", 1))
    assert "$rem" in echo and "EXCHANGE M08SO" in echo
    assert not any("Z-matrix" in line for line in echo)


def test_a_rem_line_is_key_value_with_comment_or_key_equals_value():
    echo = ["$rem", "SCF_GUESS     read    Read the MOs from disk", "GUI=2", "!JOBTYPE sp", "iprint 10000000", "$end"]
    assert q.rem_settings(echo) == {"SCF_GUESS": "read", "GUI": "2", "IPRINT": "10000000"}


def test_the_post_optimisation_z_matrix_print_is_not_an_input():
    text = _text("co.out")
    assert "Z-matrix Print:\n$molecule" in text
    assert q.parse_all_charge_multiplicity(text) == [(0, 1)]


# ---------------------------------------------------------------------------
# Charge and multiplicity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("N2H4_opt_QChem.out", [(0, 1)]),
        ("C2H6_freq_QChem.out", [(0, 1)]),
        ("NO3_freq_QChem_fails_on_cclib.out", [(0, 2)]),
        ("CH4_sp.out", [(0, 1)]),
        ("H2_opt.out", [(0, 1)]),
        ("npropyl.out", [(0, 2)]),
        ("qchem_output.out", [(0, 1)]),
        ("ts004630.log", [(0, 1)]),
    ],
)
def test_charge_and_multiplicity_are_the_first_line_of_each_echoed_molecule(name, expected):
    # ``$molecule read`` in a later job states nothing, so it adds no entry.
    assert q.parse_all_charge_multiplicity(_text(name)) == expected


# ---------------------------------------------------------------------------
# Method and basis
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "jobs"),
    [
        ("N2H4_opt_QChem.out", [("wb97x-d3", "6-311+g(d,p)")]),
        ("NO3_freq_QChem_fails_on_cclib.out", [("wb97x-d3", "6-311+g(d,p)")]),
        ("H2_opt.out", [("b3lyp", "6-31g*")]),
        ("formyl_azide.out", [("B97-D3", "def2-mSVP")] * 2),
        ("qchem_output.out", [("wB97x-D3", "6-311++G(3df,3pd)")] * 2),
        # EXCHANGE with CORRELATION NONE names the functional; BASIS gen is passed through as written.
        ("co.out", [("M08SO", "gen")] * 2),
        ("npropyl.out", [("M08SO", "gen")] * 2),
    ],
)
def test_the_method_and_basis_of_each_job(name, jobs):
    found = q.parse_method_basis_jobs(_text(name))
    assert [(j["methods"][0], j["basis"]) for j in found] == jobs


def test_a_method_given_as_a_correlation_keyword_over_hf_exchange_is_that_method():
    assert q.method_of({"EXCHANGE": "HF", "CORRELATION": "MP2"}) == "MP2"
    assert q.method_of({"EXCHANGE": "B3LYP", "CORRELATION": "NONE"}) == "B3LYP"
    assert q.method_of({"METHOD": "wb97x-d3"}) == "wb97x-d3"


@pytest.mark.parametrize(
    "rem", [{"EXCHANGE": "B3LYP", "CORRELATION": "LYP"}, {"METHOD": "B3LYP", "CORRELATION": "MP2"}, {}]
)
def test_a_method_the_deck_does_not_settle_is_not_guessed(rem):
    assert q.method_of(rem) is None


# ---------------------------------------------------------------------------
# Settings from the echoed $rem
# ---------------------------------------------------------------------------


def test_n2h4_settings_map_xc_grid_three_to_sg3_and_leave_the_rest_raw():
    rows = _rows(q.parse_qchem_log(_text("N2H4_opt_QChem.out")))
    grid = rows["XC_GRID"]
    assert (grid["canonical_key"], grid["canonical_value"], grid["section"]) == ("grid.quality", "sg3", "grid")
    assert rows["GEOM_OPT_TOL_GRADIENT"]["canonical_key"] is None
    assert rows["GEOM_OPT_TOL_GRADIENT"]["raw_value"] == "15"
    assert rows["UNRESTRICTED"]["raw_value"] == "False"
    # What names the job, the level or the basis is not a setting.
    assert not {"JOBTYPE", "METHOD", "BASIS", "EXCHANGE", "CORRELATION"} & set(rows)


def test_formyl_azide_settings_cover_the_canonical_map():
    rows = _rows(q.parse_qchem_log(_job("formyl_azide.out", 1)))
    assert (rows["DFT_D"]["canonical_key"], rows["DFT_D"]["canonical_value"]) == ("dispersion.correction", "d3_bj")
    assert (rows["MAX_SCF_CYCLES"]["canonical_key"], rows["MAX_SCF_CYCLES"]["canonical_value"]) == (
        "scf.max_cycles",
        "150",
    )
    assert (rows["GEOM_OPT_MAX_CYCLES"]["canonical_key"], rows["GEOM_OPT_MAX_CYCLES"]["canonical_value"]) == (
        "opt.max_cycles",
        "300",
    )
    assert (rows["SYMMETRY"]["canonical_key"], rows["SYMMETRY"]["canonical_value"]) == ("symmetry.disabled", "true")
    assert (rows["SCF_CONVERGENCE"]["canonical_key"], rows["SCF_CONVERGENCE"]["canonical_value"]) == (
        "scf.tol_diis_error",
        "1e-08",
    )
    for raw in ("SCF_ALGORITHM", "SYM_IGNORE", "WAVEFUNCTION_ANALYSIS"):
        assert rows[raw]["canonical_key"] is None, raw


def _rem_with(job: str, algorithm: str | None, convergence: str = "8") -> dict[str, dict]:
    """``job`` with its ``SCF_ALGORITHM`` line set (or removed) and ``SCF_CONVERGENCE`` added, as an edited copy."""
    lines = [line for line in job.splitlines(keepends=True) if not line.startswith("SCF_ALGORITHM")]
    index = next(i for i, line in enumerate(lines) if line.startswith("$rem")) + 1
    added = ([f"SCF_ALGORITHM {algorithm}\n"] if algorithm else []) + [f"SCF_CONVERGENCE {convergence}\n"]
    return _rows(q.parse_qchem_log("".join(lines[:index] + added + lines[index:])))


def _scf_canonical(rows: dict[str, dict]) -> tuple[str | None, str | None]:
    return rows["SCF_CONVERGENCE"]["canonical_key"], rows["SCF_CONVERGENCE"]["canonical_value"]


def test_scf_convergence_under_diis_gdm_is_the_orbital_gradient():
    job = _job("npropyl.out", 1)
    assert "SCF_ALGORITHM DIIS_GDM" in job
    assert _scf_canonical(_rem_with(job, "DIIS_GDM")) == ("scf.tol_orbital_gradient", "1e-08")


@pytest.mark.parametrize("algorithm", ["GDM", "gdm", "DM", "DIIS_DM", "RCA"])
def test_scf_convergence_under_the_other_gradient_algorithms_is_the_orbital_gradient(algorithm):
    assert _scf_canonical(_rem_with(_job("npropyl.out", 1), algorithm))[0] == "scf.tol_orbital_gradient"


@pytest.mark.parametrize("algorithm", ["DIIS", None])
def test_scf_convergence_under_diis_or_the_default_algorithm_is_the_diis_error(algorithm):
    assert _scf_canonical(_rem_with(_job("npropyl.out", 1), algorithm)) == ("scf.tol_diis_error", "1e-08")


@pytest.mark.parametrize("algorithm", ["ROOTHAAN", "RCA_DIIS", "ADIIS_DIIS", "GDM_LS"])
def test_scf_convergence_under_an_algorithm_not_placed_stays_a_raw_row(algorithm):
    rows = _rem_with(_job("npropyl.out", 1), algorithm)
    assert _scf_canonical(rows) == (None, None)
    assert rows["SCF_CONVERGENCE"]["raw_value"] == "8"


def test_scf_convergence_reads_only_its_own_jobs_algorithm():
    # npropyl job 1 is DIIS_GDM; job 2 states no algorithm, so its convergence is the DIIS error.
    assert _scf_canonical(_rem_with(_job("npropyl.out", 2), None)) == ("scf.tol_diis_error", "1e-08")


def test_the_deck_and_the_log_name_the_same_key_for_a_gdm_job():
    job = _job("npropyl.out", 1)
    reported = {row["canonical_key"] for row in q.parse_reported_parameters(job) if row["raw_key"] == "RMS gradient"}
    assert reported == {_scf_canonical(_rem_with(job, "DIIS_GDM"))[0]}


def test_a_second_job_that_reads_its_guess_states_it():
    rows = _rows(q.parse_qchem_log(_job("qchem_output.out", 2)))
    assert (rows["SCF_GUESS"]["canonical_key"], rows["SCF_GUESS"]["canonical_value"]) == ("guess.strategy", "read")
    assert rows["SCF_GUESS"]["raw_value"] == "read"


def test_key_equals_value_and_the_twelve_digit_grid_are_read_without_a_canonical_grid():
    rows = _rows(q.parse_qchem_log(_job("co.out", 1)))
    assert rows["GUI"]["raw_value"] == "2"
    assert rows["XC_GRID"]["raw_value"] == "000075000434"
    assert rows["XC_GRID"]["canonical_key"] is None


def test_an_unrecognised_spelling_of_a_closed_set_key_is_a_raw_row():
    text = _text("formyl_azide.out").replace("D3_BJ", "D3_ZEROM")
    row = _rows(q.parse_qchem_log(q.qchem_jobs(text)[0]))["DFT_D"]
    assert (row["canonical_key"], row["canonical_value"]) == (None, None)


def test_a_log_without_an_echo_states_no_settings():
    text = _text("C2H6_freq_QChem.out")
    start = text.index("User input:")
    end = text.index("Standard Nuclear Orientation")
    parsed = q.parse_qchem_log(text[:start] + text[end:])
    assert parsed["parameters"] == []
    assert parsed["method_basis"] is None


def test_a_log_with_several_jobs_states_no_settings_of_its_own():
    parsed = q.parse_qchem_log(_text("co.out"))
    assert parsed["parameters"] == []
    assert [j["basis"] for j in parsed["method_basis_jobs"]] == ["gen", "gen"]


def test_the_parser_stamp_names_the_registered_parser():
    parsed = q.parse_qchem_log(_text("C2H6_freq_QChem.out"))
    assert parsed["parser"] == {"name": "qchem_parameters", "version": "1"}
    assert parsed["software"]["version"] == "4.4.0"
    assert parsed["charge_multiplicity"] == {"charge": 0, "multiplicity": 1}
    assert parsed["method_basis"]["method"] == "wb97x-d3"


# ---------------------------------------------------------------------------
# What the log reports as used
# ---------------------------------------------------------------------------


def _reported(name: str, number: int | None = None) -> dict[str, dict]:
    text = _text(name) if number is None else _job(name, number)
    return {row["raw_key"]: row for row in q.parse_reported_parameters(text)}


def test_the_grid_and_scf_threshold_a_log_prints_are_reported_rows():
    rows = _reported("N2H4_opt_QChem.out")
    grid = rows["quadrature grid"]
    assert (grid["canonical_key"], grid["canonical_value"], grid["statement_kind"]) == (
        "grid.quality",
        "sg3",
        "reported",
    )
    scf = rows["DIIS error"]
    assert (scf["canonical_key"], scf["canonical_value"], scf["raw_value"]) == (
        "scf.tol_diis_error",
        "1e-08",
        "1.0E-08",
    )


def test_a_default_grid_is_reported_where_the_deck_said_nothing():
    assert _reported("C2H6_freq_QChem.out")["quadrature grid"]["canonical_value"] == "sg1"
    assert _reported("formyl_azide.out", 1)["quadrature grid"]["canonical_value"] == "sg2"


def test_an_rms_gradient_threshold_is_the_orbital_gradient_row():
    # npropyl's single-point job converges on the RMS gradient; its frequency job on the DIIS error.
    first = _reported("npropyl.out", 1)
    assert "DIIS error" not in first
    gradient = first["RMS gradient"]
    assert (gradient["canonical_key"], gradient["canonical_value"], gradient["raw_value"]) == (
        "scf.tol_orbital_gradient",
        "1e-05",
        "1.0E-05",
    )
    assert _reported("npropyl.out", 2)["DIIS error"]["canonical_value"] == "1e-08"


def test_a_setting_the_jobs_of_a_file_do_not_all_print_is_not_reported():
    rows = _reported("npropyl.out")
    assert "DIIS error" not in rows and "RMS gradient" not in rows


def test_a_job_that_prints_two_different_statements_reports_neither():
    line = " SCF converges when DIIS error is below 1.0E-08\n"
    text = _text("C2H6_freq_QChem.out").replace(line, line + " SCF converges when RMS gradient is below 1.0E-05\n", 1)
    assert "DIIS error" not in {row["raw_key"] for row in q.parse_reported_parameters(text)}


def test_a_log_with_no_dft_grid_reports_no_grid():
    assert "quadrature grid" not in _reported("co.out", 1)


@pytest.mark.parametrize(
    ("name", "number", "method", "header"),
    [
        ("C2H6_freq_QChem.out", 1, "analytic", "Calculating analytic Hessian of the SCF energy"),
        ("co.out", 2, "finite_difference_gradient", "Starting finite difference calculation"),
    ],
)
def test_the_hessian_method_is_reported_only_where_the_log_says_which(name, number, method, header):
    row = _reported(name, number)["hessian_method"]
    assert (row["canonical_key"], row["canonical_value"], row["statement_kind"]) == (
        "freq.hessian_method",
        method,
        "reported",
    )
    assert header in row["raw_value"]


def test_an_optimisation_reports_no_hessian_method():
    assert "hessian_method" not in _reported("H2_opt.out")


# ---------------------------------------------------------------------------
# Single-point energy
# ---------------------------------------------------------------------------


def test_the_single_point_energy_is_the_total_energy_of_the_sp_job():
    assert q.parse_sp_energy(_text("CH4_sp.out")) == -40.5091377925
    assert parse_sp_energy_from_log(_text("CH4_sp.out")) == -40.5091377925


def test_the_single_point_energy_of_a_multi_job_log_is_the_sp_jobs_not_a_later_displaced_one():
    assert q.parse_sp_energy(_text("npropyl.out")) == -118.4141002914


@pytest.mark.parametrize(
    "name", ["C2H6_freq_QChem.out", "N2H4_opt_QChem.out", "co.out", "formyl_azide.out", "H2_opt.out"]
)
def test_a_log_with_no_sp_job_has_no_single_point_energy(name):
    assert q.parse_sp_energy(_text(name)) is None


def test_two_sp_jobs_are_not_told_apart():
    one = _text("CH4_sp.out")
    assert q.parse_sp_energy(one + one) is None


def test_a_correlated_single_point_is_declined():
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", "METHOD        mp2")
    assert q.parse_sp_energy(text) is None


@pytest.mark.parametrize("method", ["b2plyp", "DSD-PBEP86", "pbe0-dh", "B2GP-PLYP"])
def test_a_double_hybrid_single_point_is_declined_because_its_final_energy_lacks_the_pt2_term(method):
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", f"METHOD        {method}")
    assert q.parse_sp_energy(text) is None


@pytest.mark.parametrize("exchange", ["b2plyp", "DSD-PBEP86", "B2GP-PLYP"])
def test_a_double_hybrid_named_by_exchange_is_declined_too(exchange):
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", f"EXCHANGE      {exchange}")
    assert q.parse_sp_energy(text) is None


def test_a_hybrid_named_by_exchange_is_still_read():
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", "EXCHANGE      b3lyp")
    assert q.parse_sp_energy(text) == -40.5091377925


def test_a_hybrid_that_is_not_a_double_hybrid_is_still_read():
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", "METHOD        b3lyp")
    assert q.parse_sp_energy(text) == -40.5091377925


def test_a_hartree_fock_single_point_is_read():
    text = _text("CH4_sp.out").replace("METHOD        wb97x-d3", "METHOD        hf")
    assert q.parse_sp_energy(text) == -40.5091377925


# ---------------------------------------------------------------------------
# Starting geometry
# ---------------------------------------------------------------------------


def _first_atom(parsed):
    atoms, reason = parsed
    assert atoms is not None, reason
    return atoms[0], len(atoms)


def test_the_starting_geometry_of_an_optimisation_is_its_echoed_cartesian_block():
    assert _first_atom(q.parse_starting_geometry(_text("N2H4_opt_QChem.out"))) == (
        ("N", 0.70463401, -0.08446824, -0.03650418),
        6,
    )
    assert _first_atom(q.parse_starting_geometry(_text("H2_opt.out"))) == (("H", -4.12347, -0.08887, 0.0), 2)


def test_the_starting_geometry_is_the_input_frame_not_the_standard_orientation():
    # co.out's input lies along x; the program reorients it along z.
    atoms, _ = q.parse_starting_geometry(_text("co.out"))
    assert atoms == [("C", 1.05115, 0.07189, 0.03629), ("O", 2.17928, 0.07189, 0.03629)]


def test_a_ts_job_of_a_multi_job_log_and_of_its_deck_gives_the_same_guess():
    from_log = q.parse_starting_geometry(_text("qchem_output.out"))
    from_deck = q.parse_starting_geometry(_text("qchem.in"))
    assert from_log == from_deck
    assert _first_atom(from_log) == (("N", -0.69518720, 0.84670230, 0.0), 6)


def test_two_optimisation_jobs_are_not_told_apart_so_no_starting_geometry_is_given():
    # The extraction hook reads the whole text, so a later optimisation would be linked to the first job's input.
    text = _text("H2_opt.out") + _text("H2_opt.out")
    atoms, reason = q.parse_starting_geometry(text)
    assert atoms is None and "more than one" in reason
    deck = _text("qchem.in") + "\n@@@\n" + _text("qchem.in")
    assert q.parse_starting_geometry(deck)[0] is None


def test_an_optimisation_and_a_frequency_job_still_give_the_optimisation_its_geometry():
    assert q.parse_starting_geometry(_text("co.out"))[0] is not None


def test_a_geometry_read_from_an_earlier_job_is_not_determinable():
    atoms, reason = q.parse_starting_geometry(_text("ts004630.log"))
    assert atoms is None and "read" in reason


@pytest.mark.parametrize("name", ["C2H6_freq_QChem.out", "CH4_sp.out"])
def test_a_log_with_no_optimisation_has_no_starting_geometry(name):
    atoms, reason = q.parse_starting_geometry(_text(name))
    assert atoms is None and reason


def test_a_z_matrix_or_bohr_input_is_not_determinable():
    text = _text("H2_opt.out")
    zmat = text.replace("H         -3.70381        0.48134        0.00000", "H  1  0.74")
    assert q.parse_starting_geometry(zmat)[0] is None
    bohr = text.replace("UNRESTRICTED  False", "UNRESTRICTED  False\nINPUT_BOHR true")
    assert q.parse_starting_geometry(bohr)[0] is None


# ---------------------------------------------------------------------------
# Binding a log to its calculation
# ---------------------------------------------------------------------------


def _calc(calc_type: str, method: str, basis: str | None):
    return SimpleNamespace(type=SimpleNamespace(value=calc_type), lot=SimpleNamespace(method=method, basis=basis))


def test_an_opt_calculation_is_the_first_job_and_a_freq_calculation_the_second():
    text = _text("qchem_output.out")
    opt = bind_qchem_job(_calc("opt", "wB97X-D3", "6-311++G(3df,3pd)"), text)
    freq = bind_qchem_job(_calc("freq", "wB97X-D3", "6-311++G(3df,3pd)"), text)
    assert q.job_type(opt) == "ts" and q.job_type(freq) == "freq"
    assert q.parse_qchem_log(opt)["parameters"] and "SCF_GUESS" not in _rows(q.parse_qchem_log(opt))
    assert "SCF_GUESS" in _rows(q.parse_qchem_log(freq))


def test_a_single_job_log_is_its_own_job():
    text = _text("C2H6_freq_QChem.out")
    assert bind_qchem_job(_calc("freq", "wB97X-D3", "6-311+G(d,p)"), text) == text


def test_two_jobs_of_one_type_and_level_cannot_be_told_apart():
    assert bind_qchem_job(_calc("freq", "wB97X-D3", "def2-TZVP"), _text("ts004630.log")) is None


def test_an_opt_calculation_binds_the_ts_job_of_a_three_job_log():
    job = bind_qchem_job(_calc("opt", "wB97X-D3", "def2-TZVP"), _text("ts004630.log"))
    assert q.job_type(job) == "ts"


def test_a_job_at_another_level_is_not_the_calculations():
    assert bind_qchem_job(_calc("freq", "B3LYP", "6-31G*"), _text("qchem_output.out")) is None


def test_an_sp_calculation_binds_an_sp_job_and_a_general_basis_matches_any_declared_basis():
    assert q.job_type(bind_qchem_job(_calc("sp", "M08-SO", "cc-pVTZ"), _text("npropyl.out"))) == "sp"


def _deck(*jobtypes: str | None, method: str = "wb97x-d3", basis: str = "def2-tzvp") -> str:
    """A written deck of one job per entry; ``None`` leaves JOBTYPE out."""
    jobs = []
    for kind in jobtypes:
        kind_line = f"   JOBTYPE       {kind}\n" if kind else ""
        jobs.append(
            "$molecule\n0 1\nH 0 0 0\nH 0 0 0.74\n$end\n"
            f"$rem\n{kind_line}   METHOD        {method}\n   BASIS         {basis}\n$end\n"
        )
    return "\n@@@\n".join(jobs)


IRC_LOG = "ch3oh_h_ts_freq_rpath.out"
IRC_DECK = "ch3oh_h_ts_freq_rpath.in"


@pytest.mark.parametrize("name", [IRC_LOG, IRC_DECK])
def test_an_irc_calculation_binds_the_rpath_job_of_a_freq_rpath_text(name):
    job = bind_qchem_job(_calc("irc", "wB97X-D3", "def2-TZVP"), _text(name))
    assert job is not None and q.job_type(job) == "rpath"


@pytest.mark.parametrize("name", [IRC_LOG, IRC_DECK])
def test_a_freq_calculation_binds_the_freq_job_of_a_freq_rpath_text(name):
    job = bind_qchem_job(_calc("freq", "wB97X-D3", "def2-TZVP"), _text(name))
    assert job is not None and q.job_type(job) == "freq"


def test_the_rpath_job_of_the_log_is_read_for_its_own_settings():
    job = bind_qchem_job(_calc("irc", "wB97X-D3", "def2-TZVP"), _text(IRC_LOG))
    rows = _rows(q.parse_qchem_log(job))
    assert "RPATH_DIRECTION" in rows


@pytest.mark.parametrize(
    ("calc_type", "kinds", "bound"),
    [
        ("scan", ("opt", "pes_scan"), "pes_scan"),
        ("opt", ("opt", "pes_scan"), "opt"),
        ("path_search", ("fsm", "ts"), "fsm"),
        ("opt", ("fsm", "ts"), "ts"),
        ("irc", ("freq", "rpath"), "rpath"),
    ],
)
def test_a_calculation_binds_the_job_of_its_kind(calc_type, kinds, bound):
    job = bind_qchem_job(_calc(calc_type, "wB97X-D3", "def2-TZVP"), _deck(*kinds))
    assert job is not None and q.job_type(job) == bound


@pytest.mark.parametrize(
    ("kinds", "calc_type"),
    [(("optimization", "frequency"), "opt"), (("optimization", "frequency"), "freq"), (("single_point", "freq"), "sp")],
)
def test_a_jobtype_alias_binds_like_its_short_form(kinds, calc_type):
    assert bind_qchem_job(_calc(calc_type, "wB97X-D3", "def2-TZVP"), _deck(*kinds)) is not None


def test_a_job_without_a_jobtype_is_a_single_point():
    job = bind_qchem_job(_calc("sp", "wB97X-D3", "def2-TZVP"), _deck(None, "freq"))
    assert job is not None and q.job_type(job) is None


@pytest.mark.parametrize(
    ("name", "calc", "reason"),
    [
        ("ts004630.log", _calc("freq", "wB97X-D3", "def2-TZVP"), "several_jobs_of_type"),
        ("qchem_output.out", _calc("freq", "B3LYP", "6-31G*"), "level_mismatch"),
        ("qchem_output.out", _calc("irc", "wB97X-D3", "6-311++G(3df,3pd)"), "no_job_of_type"),
        ("qchem_output.out", SimpleNamespace(type=SimpleNamespace(value="freq"), lot=None), "no_level_declared"),
    ],
)
def test_a_job_that_is_not_bound_names_the_cause(name, calc, reason):
    binding = parameter_reconciliation.qchem_job_binding(calc, _text(name))
    assert binding.job is None and binding.reason == reason


def test_a_bound_job_carries_no_reason():
    binding = parameter_reconciliation.qchem_job_binding(_calc("irc", "wB97X-D3", "def2-TZVP"), _text(IRC_LOG))
    assert binding.job is not None and binding.reason is None


# ---------------------------------------------------------------------------
# Every reader on the log that stops cclib: none raises
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reader",
    [
        q.parse_qchem_log,
        q.parse_reported_parameters,
        q.parse_all_charge_multiplicity,
        q.parse_software_version,
        q.parse_sp_energy,
        q.parse_hessian,
        q.parse_hessian_reference_atoms,
        q.parse_starting_geometry,
        lambda text: parse_hessian_from_artifact(text, from_hess_file=False),
        parse_sp_energy_from_log,
    ],
)
@pytest.mark.parametrize("name", ["NO3_freq_QChem_fails_on_cclib.out", "CH2OH_freq_QChem61.out"])
def test_no_reader_raises_on_the_hard_logs(reader, name):
    reader(_text(name))


def test_the_no3_log_reads_what_it_prints():
    text = _text("NO3_freq_QChem_fails_on_cclib.out")
    assert q.parse_all_charge_multiplicity(text) == [(0, 2)]
    assert q.parse_software_version(text)["version"] == "4.4.0"
    assert q.parse_hessian(text)[0] == 4
