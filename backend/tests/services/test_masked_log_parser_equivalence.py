"""Every reader of a Gaussian output log gives the same result on the masked copy as on the original.

TCKDB stores only the masked log, so every later re-read (reanalysis, re-extraction, a parser upgrade) sees it.
The covered reads are held to the Gaussian row of ``OUTPUT_LOG_READ_BY_PROGRAM``: a new read must be added here.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from app.db.models.common import ArtifactKind
from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM
from app.services import calculation_parameter_extraction, hessian_parsing
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from app.services.charge_multiplicity_reconciliation import parse_charge_multiplicity_from_log
from app.services.composite_energy_reconciliation import reconcile_composite_energy
from app.services.ess_software_detection import detect_software_from_text
from app.services.gaussian_archive_hessian import read_gaussian_archive_hessian
from app.services.gaussian_composite_parser import parse_gaussian_composite_summary
from app.services.gaussian_parameter_parser import (
    parse_all_charge_multiplicity,
    parse_gaussian_log,
    parse_method_basis_jobs,
    parse_software_version,
)
from app.services.input_geometry_extraction import extract_input_geometry, parse_gaussian_log_input_geometry
from app.services.point_group_extraction import parse_full_point_group
from app.services.reported_settings_parser import parse_gaussian_reported
from app.services.software_banner_extraction import VERSION_PARSERS
from app.services.sp_energy_reconciliation import parse_sp_energy_from_log

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GAUSSIAN_BANNER = OUTPUT_LOG_SIGNATURES["gaussian"]


def _gaussian_fixtures() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*") if p.is_file() and GAUSSIAN_BANNER in p.read_bytes()[:4096])


GAUSSIAN = _gaussian_fixtures()
IDS = [str(p.relative_to(FIXTURES)) for p in GAUSSIAN]


def _outcome(call: Callable[[], Any]) -> tuple[str, str]:
    """The result of a read, or the exception it raised, as comparable text."""
    try:
        return "ok", repr(call())
    except Exception as exc:  # a read that fails on the original must fail the same way on the masked copy
        return "raised", f"{type(exc).__name__}: {exc}"


def _settings(text: str):
    return calculation_parameter_extraction._run_parser("gaussian", text)


def _composite(text: str):
    return reconcile_composite_energy(
        level_method=None, e0_hartree=None, electronic_energy_hartree=None, recipe_zpe_hartree=None, log_text=text
    )


#: One entry per read in the Gaussian row; each takes the decoded text.
READS: dict[str, Callable[[str], Any]] = {
    "settings": _settings,
    "single_point_energy": parse_sp_energy_from_log,
    "charge_multiplicity": parse_charge_multiplicity_from_log,
    "program_version": VERSION_PARSERS["gaussian"],
    "level_of_theory_check": lambda text: (parse_method_basis_jobs(text), _settings(text).get("qualifier_jobs")),
    "input_geometry": lambda text: extract_input_geometry(
        software="gaussian", artifact_kind=ArtifactKind.output_log, text=text
    ),
    "hessian": lambda text: hessian_parsing.parse_hessian_from_artifact(text, from_hess_file=False),
    "point_group": parse_full_point_group,
}

#: Readers that sit behind the reads above or beside them.
EXTRA: dict[str, Callable[[str], Any]] = {
    "software_detection": detect_software_from_text,
    "composite_summary": parse_gaussian_composite_summary,
    "composite_reconciliation": _composite,
    "software_version_direct": parse_software_version,
    "all_charge_multiplicity": parse_all_charge_multiplicity,
    "reported_settings": parse_gaussian_reported,
    "archive_hessian": read_gaussian_archive_hessian,
    "log_input_geometry": parse_gaussian_log_input_geometry,
}


def test_the_fixture_survey_is_not_vacuous() -> None:
    assert len(GAUSSIAN) >= 18
    changed = [p for p in GAUSSIAN if mask_for_storage(p.read_bytes())[1] is not None]
    assert len(changed) >= 15, "too few fixtures carry timing lines for the comparison to mean anything"


def test_every_read_returns_something_on_some_fixture() -> None:
    empty = {"None", "[]", "{}", "()"}
    for name, read in {**READS, **EXTRA}.items():
        results = [_outcome(partial(read, p.read_text(errors="replace"))) for p in GAUSSIAN]
        assert any(kind == "ok" and value not in empty for kind, value in results), name


def test_the_covered_reads_are_the_gaussian_row() -> None:
    assert set(READS) == set(OUTPUT_LOG_READ_BY_PROGRAM["gaussian"])


@pytest.mark.parametrize("path", GAUSSIAN, ids=IDS)
def test_every_read_agrees_on_original_and_masked_text(path: Path) -> None:
    original = path.read_bytes()
    masked = mask_for_storage(original)[0]
    o_text, m_text = original.decode("utf-8", "replace"), masked.decode("utf-8", "replace")

    for name, read in {**READS, **EXTRA}.items():
        assert _outcome(partial(read, o_text)) == _outcome(partial(read, m_text)), (name, str(path))


@pytest.mark.parametrize("path", GAUSSIAN, ids=IDS)
def test_the_filepath_parser_agrees(path: Path, tmp_path: Path) -> None:
    original = path.read_bytes()
    a, b = tmp_path / "original.log", tmp_path / "masked.log"
    a.write_bytes(original)
    b.write_bytes(mask_for_storage(original)[0])
    assert _outcome(lambda: parse_gaussian_log(a)) == _outcome(lambda: parse_gaussian_log(b))


def test_the_comparison_can_fail() -> None:
    """A read that depends on a masked value is told apart from one that does not."""
    original = (FIXTURES / "gaussian" / "opt_g09.log").read_text()
    masked = mask_for_storage(original.encode())[0].decode()
    assert original != masked

    def reads_the_job_cpu_time(text: str):
        return [line for line in text.splitlines() if line.lstrip().startswith("Job cpu time:")]

    assert _outcome(lambda: reads_the_job_cpu_time(original)) != _outcome(lambda: reads_the_job_cpu_time(masked))
