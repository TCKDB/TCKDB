"""The table of what is read from each program's output log agrees with the readers."""

from __future__ import annotations

import typing

import pytest
from tckdb_schemas.deposit_warning_messages import OUTPUT_LOG_NOT_READ, OUTPUT_LOG_PROGRAMS

from app.db.models.common import ArtifactKind
from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM, OUTPUT_LOG_READS
from app.services import (
    calculation_parameter_extraction,
    charge_multiplicity_reconciliation,
    gaussian_parameter_parser,
    hessian_parsing,
    molpro_parameter_parser,
    orca_parameter_parser,
    pyscf_parameter_parser,
    qchem_parameter_parser,
)
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from app.services.ess_software_detection import SoftwareName, detect_software_from_text
from app.services.input_geometry_extraction import extract_input_geometry
from app.services.point_group_extraction import parse_full_point_group
from app.services.software_banner_extraction import VERSION_PARSERS
from app.services.sp_energy_reconciliation import parse_sp_energy_from_log

DETECTED = typing.get_args(SoftwareName)
BANNER = {
    "gaussian": " Entering Gaussian System, Link 0=g16\n",
    "orca": "                 * O   R   C   A *\n",
    "molpro": " ***  PROGRAM SYSTEM MOLPRO  ***\n",
    "psi4": "    Psi4 started on: Monday\n",
    "qchem": "                  Welcome to Q-Chem\n Q-Chem 5.1.0 for Intel X86 EM64T Linux\n",
    "pyscf": "PySCF version 2.13.1\n",
    "xtb": "   * xtb version 6.7.1 (edcfbbe)\n",
}


def _programs_reading(token: str) -> set[str]:
    return {program for program, reads in OUTPUT_LOG_READ_BY_PROGRAM.items() if token in reads}


def test_every_accepted_program_has_a_row_and_a_display_name() -> None:
    assert set(OUTPUT_LOG_READ_BY_PROGRAM) == set(OUTPUT_LOG_SIGNATURES)
    assert set(OUTPUT_LOG_PROGRAMS) == set(OUTPUT_LOG_SIGNATURES)
    assert set(DETECTED) <= set(OUTPUT_LOG_READ_BY_PROGRAM)
    assert set(OUTPUT_LOG_NOT_READ) == set(OUTPUT_LOG_READS)
    assert all(reads <= set(OUTPUT_LOG_READS) for reads in OUTPUT_LOG_READ_BY_PROGRAM.values())


def test_a_program_added_to_the_accepted_list_without_a_row_is_caught(monkeypatch) -> None:
    monkeypatch.setitem(OUTPUT_LOG_SIGNATURES, "newprogram", b"NEW PROGRAM")
    with pytest.raises(AssertionError):
        test_every_accepted_program_has_a_row_and_a_display_name()


def test_banners_are_detected_as_their_program() -> None:
    assert set(BANNER) == set(DETECTED)
    assert {program: detect_software_from_text(text) for program, text in BANNER.items()} == {p: p for p in BANNER}


def test_a_program_no_reader_dispatches_on_reads_nothing() -> None:
    assert all(not reads for program, reads in OUTPUT_LOG_READ_BY_PROGRAM.items() if program not in DETECTED)


def test_settings_row_matches_the_parameter_parser_dispatch() -> None:
    wired = set()
    for program in DETECTED:
        try:
            calculation_parameter_extraction._run_parser(program, BANNER[program])
        except calculation_parameter_extraction.ParameterExtractionError as exc:
            if "No parameter parser is wired" in str(exc):
                continue
        wired.add(program)
    assert wired == _programs_reading("settings")


def test_single_point_energy_row_matches_the_energy_dispatch(monkeypatch) -> None:
    for module in (gaussian_parameter_parser, orca_parameter_parser, molpro_parameter_parser, qchem_parameter_parser, pyscf_parameter_parser):
        monkeypatch.setattr(module, "parse_sp_energy", lambda text, *declared: -1.0)
    wired = {program for program in DETECTED if parse_sp_energy_from_log(BANNER[program]) == -1.0}
    assert wired == _programs_reading("single_point_energy")


def test_charge_multiplicity_row_matches_the_dispatch(monkeypatch) -> None:
    for name in ("_parse_gaussian", "_parse_orca", "_parse_molpro", "_parse_psi4", "_parse_qchem", "_parse_pyscf"):
        monkeypatch.setattr(charge_multiplicity_reconciliation, name, lambda text: (0, 1))
    wired = {
        program
        for program in DETECTED
        if charge_multiplicity_reconciliation.parse_charge_multiplicity_from_log(BANNER[program]) is not None
    }
    assert wired == _programs_reading("charge_multiplicity")


def test_program_version_row_matches_the_banner_parsers() -> None:
    assert set(VERSION_PARSERS) == _programs_reading("program_version")


def test_input_geometry_row_matches_the_log_geometry_dispatch() -> None:
    wired = {
        program
        for program in DETECTED
        if "no output-log geometry parser wired"
        not in (
            extract_input_geometry(software=program, artifact_kind=ArtifactKind.output_log, text=BANNER[program]).reason
            or ""
        )
    }
    assert wired == _programs_reading("input_geometry")


def test_hessian_row_matches_the_hessian_dispatch(monkeypatch) -> None:
    for module in (gaussian_parameter_parser, molpro_parameter_parser):
        monkeypatch.setattr(module, "parse_hessian", lambda text: (1, [0.0] * 6))
    monkeypatch.setattr(
        qchem_parameter_parser,
        "read_hessian",
        lambda text: qchem_parameter_parser.QchemHessianRead(natoms=1, packed=[0.0] * 6, frame=[("H", 0.0, 0.0, 0.0)]),
    )
    monkeypatch.setattr(hessian_parsing, "parse_orca_hess_force_constants", lambda text: (1, [0.0] * 6))
    monkeypatch.setattr(hessian_parsing, "parse_orca_hess_reference_atoms", lambda text: None)
    wired = {
        program
        for program in DETECTED
        if hessian_parsing.parse_hessian_from_artifact(BANNER[program], from_hess_file=False) is not None
    }
    assert "orca" not in wired
    # The one Hessian file that is read is ORCA's, dispatched by artifact kind.
    if hessian_parsing.parse_hessian_from_artifact("hessian file", from_hess_file=True) is not None:
        wired.add("orca")
    assert wired == _programs_reading("hessian")


def test_level_of_theory_check_row_matches_the_checked_programs() -> None:
    checked = set(calculation_parameter_extraction.LEVEL_OF_THEORY_CHECKED_PROGRAMS)
    assert checked == _programs_reading("level_of_theory_check")


def test_point_group_row_matches_the_reader_dispatch() -> None:
    """A program reads the point group only where its log prints the full group; Molpro and ORCA print an Abelian or
    D2h-reduced group, which says nothing about the symmetry number."""
    printed = {
        "gaussian": " Full point group                 TD      NOp  24\n",
        "qchem": " Molecular Point Group                 Td    NOp = 24\n",
        "molpro": " Point group  C2v\n",
        "orca": "Point Group:  C2v, Symmetry Number:   1\n",
        "psi4": "    Full point group: C2v\n",
        "xtb": " Full point group TD\n",
    }
    wired = {
        program
        for program in DETECTED
        if parse_full_point_group(BANNER[program] + printed.get(program, "")) is not None
    }
    assert wired == _programs_reading("point_group") == {"gaussian", "qchem"}


def test_the_pyscf_row_reads_everything_but_the_hessian_and_the_point_group() -> None:
    assert OUTPUT_LOG_READ_BY_PROGRAM["pyscf"] == set(OUTPUT_LOG_READS) - {"hessian", "point_group"}
