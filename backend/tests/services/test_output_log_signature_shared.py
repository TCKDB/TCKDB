"""The output-log signature table lives in ``tckdb_schemas``; the backend reads that one table."""

from __future__ import annotations

from pathlib import Path

import pytest
import tckdb_schemas.output_log_signature as shared

from app.db.models.common import ArtifactKind
from app.services import artifact_storage
from app.services.artifact_storage import ArtifactValidationError, validate_artifact
from app.services.output_log_coverage import program_of

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PYSCF_DIR = FIXTURES / "pyscf"
TERACHEM_DIR = FIXTURES / "terachem"
TERACHEM_LOGS = [
    "ethane_minimize_output.out",
    "failed_freq_job.out",
    "formaldehyde_freq_output.out",
    "formaldehyde_sp_terachem_output.out",
]
BANNERED = [
    "success_closed_shell_opt.pyscf.log",
    "success_open_shell_freq.pyscf.log",
    "failed_opt_not_converged.pyscf.log",
    "failed_scf_not_converged.pyscf.log",
    "disp_d3bj.pyscf.log",
    "xc_suffix_d3bj.pyscf.log",
    "disp_d4.pyscf.log",
    "no_disp.pyscf.log",
]
ALL_FIXTURES = sorted(p for p in FIXTURES.rglob("*") if p.is_file())


def test_the_backend_holds_no_second_copy_of_the_table() -> None:
    assert artifact_storage.OUTPUT_LOG_SIGNATURES is shared.OUTPUT_LOG_SIGNATURES
    assert artifact_storage._SIGNATURE_WINDOW == shared.OUTPUT_LOG_SIGNATURE_WINDOW == 4096


@pytest.mark.parametrize("name", BANNERED)
def test_a_pyscf_log_with_its_banner_is_accepted_as_an_output_log(name) -> None:
    content = (PYSCF_DIR / name).read_bytes()
    assert shared.output_log_program(content) == "pyscf"
    assert program_of(content) == "pyscf"
    validate_artifact(content, ArtifactKind.output_log)


def test_a_traceback_with_no_banner_is_refused_as_an_output_log() -> None:
    content = (PYSCF_DIR / "failed_exception.pyscf.log").read_bytes()
    assert b"pyscf" in content
    assert shared.output_log_program(content) is None
    with pytest.raises(ArtifactValidationError) as info:
        validate_artifact(content, ArtifactKind.output_log)
    assert info.value.code == "output_log_signature_unrecognized"
    assert "pyscf" in info.value.context["supported"]
    assert info.value.context["window_bytes"] == 4096
    assert "Supported: " in info.value.detail and "pyscf" in info.value.detail


def test_the_traceback_is_accepted_as_ancillary_text() -> None:
    validate_artifact((PYSCF_DIR / "failed_exception.pyscf.log").read_bytes(), ArtifactKind.ancillary)


def test_no_fixture_matches_more_than_one_signature() -> None:
    crowded = {
        str(p.relative_to(FIXTURES)): sorted(n for n, s in shared.OUTPUT_LOG_SIGNATURES.items() if s in p.read_bytes()[:4096])
        for p in ALL_FIXTURES
    }
    assert {path: names for path, names in crowded.items() if len(names) > 1} == {}


def test_only_the_pyscf_fixtures_carry_the_pyscf_banner() -> None:
    signature = shared.OUTPUT_LOG_SIGNATURES["pyscf"]
    holders = {str(p.relative_to(FIXTURES)) for p in ALL_FIXTURES if signature in p.read_bytes()}
    assert holders == {f"pyscf/{name}" for name in BANNERED}


def test_no_pyscf_fixture_matches_another_programs_signature() -> None:
    others = {n: s for n, s in shared.OUTPUT_LOG_SIGNATURES.items() if n != "pyscf"}
    for path in PYSCF_DIR.glob("*.log"):
        assert [n for n, s in others.items() if s in path.read_bytes()] == [], path.name


def test_every_non_pyscf_fixture_keeps_the_program_it_had() -> None:
    without_new = {n: s for n, s in shared.OUTPUT_LOG_SIGNATURES.items() if n not in ("pyscf", "terachem")}
    others = [p for p in ALL_FIXTURES if p.parent not in (PYSCF_DIR, TERACHEM_DIR)]
    assert any(shared.output_log_program(p.read_bytes()) is not None for p in others)
    for path in others:
        head = path.read_bytes()[:4096]
        expected = next((n for n, s in without_new.items() if s in head), None)
        assert shared.output_log_program(path.read_bytes()) == expected, path


@pytest.mark.parametrize("name", TERACHEM_LOGS)
def test_a_terachem_log_with_its_banner_is_accepted_as_an_output_log(name) -> None:
    content = (TERACHEM_DIR / name).read_bytes()
    assert shared.output_log_program(content) == "terachem"
    assert program_of(content) == "terachem"
    validate_artifact(content, ArtifactKind.output_log)


def test_only_the_terachem_fixtures_carry_the_terachem_banner() -> None:
    signature = shared.OUTPUT_LOG_SIGNATURES["terachem"]
    holders = {str(p.relative_to(FIXTURES)) for p in ALL_FIXTURES if p.suffix != ".md" and signature in p.read_bytes()}
    assert holders == {f"terachem/{name}" for name in TERACHEM_LOGS}


def test_no_terachem_fixture_matches_another_programs_signature() -> None:
    others = {n: s for n, s in shared.OUTPUT_LOG_SIGNATURES.items() if n != "terachem"}
    for path in TERACHEM_DIR.glob("*.out"):
        assert [n for n, s in others.items() if s in path.read_bytes()] == [], path.name


def test_every_non_terachem_fixture_keeps_the_program_it_had() -> None:
    without_terachem = {n: s for n, s in shared.OUTPUT_LOG_SIGNATURES.items() if n != "terachem"}
    others = [p for p in ALL_FIXTURES if p.parent != TERACHEM_DIR]
    assert any(shared.output_log_program(p.read_bytes()) is not None for p in others)
    for path in others:
        head = path.read_bytes()[:4096]
        expected = next((n for n, s in without_terachem.items() if s in head), None)
        assert shared.output_log_program(path.read_bytes()) == expected, path
