"""``judge_output_log_ending`` on every fixture log, whole and cut.

Every file under ``tests/fixtures`` that opens with a program banner has an entry in one of the three tables below.
A new fixture without one fails :func:`test_every_fixture_with_a_banner_has_an_entry`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tckdb_schemas.output_log_ending import OutputLogVerdict, judge_output_log_ending
from tckdb_schemas.output_log_signature import output_log_program

from app.services.artifact_masking import mask_for_storage

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

#: Files with a program banner that are not output logs.
NOT_A_LOG = {
    "psi4/README.md": "documentation",
    "qchem/README.md": "documentation",
    "terachem/README.md": "documentation",
    "qcschema/water_b3lyp_def2tzvp_psi4/README.md": "documentation",
    "qcschema/water_b3lyp_def2tzvp_psi4/run_psi4_water_hessian.py": "a script",
    "qcschema/energy_v1/document.json": "a QCSchema document",
    "qcschema/energy_v1/payload.json": "an upload payload",
    "qcschema/energy_v2/document.json": "a QCSchema document",
    "qcschema/energy_v2/payload.json": "an upload payload",
    "qcschema/gradient_v1/document.json": "a QCSchema document",
    "qcschema/gradient_v1/payload.json": "an upload payload",
    "qcschema/gradient_v2/document.json": "a QCSchema document",
    "qcschema/gradient_v2/payload.json": "an upload payload",
}

_PDEP = [
    f"pdep/{root}/{species}/{name}.out"
    for root in ("hydrazine_data_root/data_MRCI", "hydrazine_mrci/Data")
    for species, name in (("N2H4", "freq"), ("N2H4", "scan"), ("TS1", "freq"))
]

#: Logs trimmed by hand that therefore lack the ending the program printed; they are judged cut off.
TRIMMED = {
    **dict.fromkeys(_PDEP, "a short extract of a Gaussian log with the frequency or scan block only"),
    "input_geometry/orca_opt_output_head.out": "the head of an ORCA log",
}

_GAUSSIAN = [
    "gaussian/freq_g09.log",
    "gaussian/opt_default_grid_g09.log",
    "gaussian/opt_g09.log",
    "gaussian/sp_ub3lyp_g16.log",
    "gaussian/water_default_g16.log",
    "gaussian/water_link1_g16.log",
    "gaussian_archive/ethanethiol_g16_both_blocks.log",
    "gaussian_archive/n_butane_g16_archive_only.log",
    "gaussian_composite/cbs_4m_methanol_g16.out",
    "gaussian_composite/cbs_qb3_so2oo_g03.log",
    "gaussian_composite/cbs_qb3_ts_c2h5no2_g16.out",
    "gaussian_composite/cbs_qb3_ts_intra_h_migration_g09.out",
    "gaussian_composite/g3_ethylene_g03.log",
    "gaussian_composite/g4_methanol_g16.out",
    "gaussian_composite/g4mp2_methanol_g16.out",
    "gaussian_composite/rocbs_qb3_methanol_g16.out",
]
_ORCA = [
    f"orca/{name}_orca.out"
    for name in (
        "irc neb_ci neb_ts_fire neb_ts opt_backward opt_constrained opt_forward opt opt_product opt_unconstrained "
        "scan_bond sp_dlpno_ccsdt sp_hf_default_grid ts_opt"
    ).split()
]
_QCHEM = [
    f"qchem/{name}"
    for name in (
        "C2H6_freq_QChem.out CH2OH_freq_QChem61.out CH4_sp.out H2_opt.out N2H4_opt_QChem.out "
        "NO3_freq_QChem_fails_on_cclib.out ch3oh_h_ts_freq_rpath.out co.out formyl_azide.out npropyl.out "
        "qchem_output.out ts004630.log"
    ).split()
]
_MOLPRO = [
    "molpro/molpro_TS_freq.out",
    *[
        f"molpro/{name}/input.out"
        for name in (
            "ccsd_t_n2h4 ch2co_ketene ch3_radical ch4_closed_shell hcco_radical mrci/h_atom mrci/hydrazine_closed "
            "mrci/n2h2c_closed mrci/n2h3_radical mrci/nh2_radical mrci/ts2 mrci_f12_nh2 thf_ring uccsd_t_optg"
        ).split()
    ],
    *[
        f"pdep/{root}/{species}/sp.out"
        for root in ("hydrazine_data_root/data_MRCI", "hydrazine_mrci/Data")
        for species in ("N2H4", "TS1")
    ],
]
_PYSCF = [
    f"pyscf/{name}.pyscf.log"
    for name in (
        "disp_d3bj disp_d4 failed_opt_not_converged failed_scf_not_converged no_disp success_closed_shell_opt "
        "success_open_shell_freq xc_suffix_d3bj"
    ).split()
]

#: path -> (program, verdict) for every other file with a banner.
EXPECTED: dict[str, tuple[str, str]] = {
    **dict.fromkeys(_GAUSSIAN, ("gaussian", "complete")),
    **dict.fromkeys(_ORCA, ("orca", "complete")),
    **dict.fromkeys(_QCHEM, ("qchem", "complete")),
    **dict.fromkeys(_MOLPRO, ("molpro", "complete")),
    **dict.fromkeys(_PYSCF, ("pyscf", "not_judged")),
    "molpro/c4h6o/input.out": ("molpro", "failed"),
    "terachem/ethane_minimize_output.out": ("terachem", "complete"),
    "terachem/failed_freq_job.out": ("terachem", "failed"),
    "terachem/formaldehyde_freq_output.out": ("terachem", "complete"),
    "terachem/formaldehyde_sp_terachem_output.out": ("terachem", "complete"),
    "xtb/opt_freq_gfn2_ethanol.out": ("xtb", "complete"),
    "xtb/g98_gfn2_ethanol.out": ("xtb", "not_judged"),
    # Only the ``psi4`` command prints an ending line: a run through the Python API, and an extract that stops
    # before the end, cannot be told apart from a cut log.
    **dict.fromkeys(
        [
            f"psi4/{name}"
            for name in (
                "io_error_truncated.out opt_freq_dft_ts_singlet.out opt_freq_singlet.out sp_mrcc_triplet.dat "
                "sp_nh2_doublet.dat sp_python_api_h2.out"
            ).split()
        ],
        ("psi4", "not_judged"),
    ),
}


def _read(path: str) -> bytes:
    return (FIXTURES / path).read_bytes()


def _files_with_a_banner() -> set[str]:
    return {
        path.relative_to(FIXTURES).as_posix()
        for path in FIXTURES.rglob("*")
        if path.is_file() and output_log_program(path.read_bytes()[:8192]) is not None
    }


def test_every_fixture_with_a_banner_has_an_entry():
    listed = set(EXPECTED) | set(TRIMMED) | set(NOT_A_LOG)
    assert _files_with_a_banner() == listed


@pytest.mark.parametrize("path", sorted(EXPECTED))
def test_fixture_verdict(path):
    program, verdict = EXPECTED[path]
    assert judge_output_log_ending(_read(path)) == (program, OutputLogVerdict(verdict))


@pytest.mark.parametrize("path", sorted(TRIMMED))
def test_hand_trimmed_fixture_is_cut_off(path):
    assert judge_output_log_ending(_read(path)).verdict == OutputLogVerdict.cut_off


_ENDINGS = {
    "gaussian": b"Normal termination of Gaussian",
    "orca": b"ORCA TERMINATED NORMALLY",
    "qchem": b"Thank you very much for using Q-Chem",
    "terachem": b"Job finished:",
    "xtb": b"* finished run on",
}
_COMPLETE = sorted(path for path, (_, verdict) in EXPECTED.items() if verdict == "complete")


def _ending_start(program: str, content: bytes) -> int:
    """Where the line holding the last ending of ``content`` starts."""
    if program == "molpro":
        found = content.find(b"Molpro calculation terminated")
        if found < 0:
            found = content.rindex(b"Variable memory released")
    else:
        found = content.rindex(_ENDINGS[program])
    return content.rfind(b"\n", 0, found) + 1


@pytest.mark.parametrize("path", _COMPLETE)
def test_cut_fixture_is_cut_off(path):
    program = EXPECTED[path][0]
    content = _read(path)
    end = _ending_start(program, content)
    cuts = {end, end - 5, end - 200, end + 6}
    cuts |= {int(len(content) * share) for share in (0.10, 0.50, 0.90)}
    # A cut before the program banner is not an output log at all, and is refused by the signature check.
    judged = sorted(c for c in cuts if 0 < c <= end + 6 and output_log_program(content[:c]) is not None)
    assert len(judged) >= 3 and end - 5 in judged, judged
    for cut in judged:
        assert judge_output_log_ending(content[:cut]) == (program, OutputLogVerdict.cut_off), cut


@pytest.mark.parametrize(
    "path,line",
    [
        ("gaussian/water_link1_g16.log", b"Normal termination"),
        ("gaussian_composite/g4_methanol_g16.out", b"Normal termination"),
        ("gaussian_composite/g3_ethylene_g03.log", b"Normal termination"),
        ("qchem/co.out", b"Thank you very much"),
        ("qchem/ts004630.log", b"Thank you very much"),
        ("qchem/npropyl.out", b"Thank you very much"),
    ],
)
def test_cut_inside_the_last_job_after_an_earlier_job_ended_is_cut_off(path, line):
    content = _read(path)
    positions = []
    at = content.find(line)
    while at >= 0:
        positions.append(at)
        at = content.find(line, at + 1)
    assert len(positions) >= 2, "the fixture has several jobs"
    previous_end = content.index(b"\n", positions[-2]) + 1
    last_start = _ending_start(EXPECTED[path][0], content)
    span = last_start - previous_end
    for cut in (previous_end + 100, previous_end + span // 2, last_start - 5):
        assert judge_output_log_ending(content[:cut]).verdict == OutputLogVerdict.cut_off, cut


def test_qchem_cut_right_after_its_first_of_two_jobs_is_cut_off():
    content = _read("qchem/co.out")
    end = content.index(b"Thank you very much")
    after = content.index(b"Running Job 2 of 2")
    for cut in (content.index(b"\n", end) + 1, after):
        assert judge_output_log_ending(content[:cut]).verdict == OutputLogVerdict.cut_off, cut


@pytest.mark.parametrize("path", _GAUSSIAN)
def test_masked_gaussian_copy_gets_the_same_verdict(path):
    content = _read(path)
    masked, applied = mask_for_storage(content)
    assert applied is not None
    assert judge_output_log_ending(masked) == judge_output_log_ending(content)
    half = content[: len(content) // 2]
    assert judge_output_log_ending(mask_for_storage(half)[0]) == judge_output_log_ending(half)


def test_masked_error_termination_is_still_a_failure():
    content = (
        b" Entering Gaussian System\n Error termination via Lnk1e in /g/l502.exe at Mon Jan  1 00:00:00 2024.\n"
    )
    masked, applied = mask_for_storage(content)
    assert applied is not None and masked != content
    assert judge_output_log_ending(masked).verdict == OutputLogVerdict.failed
