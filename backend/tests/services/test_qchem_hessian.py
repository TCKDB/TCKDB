"""The Cartesian Hessian a Q-Chem frequency job prints, and the frame it is printed in.

Real logs only (``tests/fixtures/qchem/README.md``); the truncated and edited copies say so.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.db.models.common import HessianSource
from app.services import qchem_parameter_parser as q
from app.services.hessian_parsing import parse_hessian_from_artifact

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "qchem"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


def test_the_analytic_hessian_of_a_44_log_is_read_verbatim():
    natoms, packed = q.parse_hessian(_text("C2H6_freq_QChem.out"))
    assert natoms == 8
    assert len(packed) == 24 * 25 // 2
    assert packed[0] == 0.5730729
    # Row 2, column 1 and the matching element above the diagonal are the same printed number.
    assert packed[1] == -0.0000004


def test_the_hessian_of_the_nitrate_radical_is_read():
    natoms, packed = q.parse_hessian(_text("NO3_freq_QChem_fails_on_cclib.out"))
    assert natoms == 4
    assert len(packed) == 12 * 13 // 2


def test_a_51_log_prints_the_same_block():
    natoms, packed = q.parse_hessian(_text("formyl_azide.out"))
    assert (natoms, len(packed)) == (6, 18 * 19 // 2)
    assert packed[0] == 0.0919025


def test_a_log_with_two_frequency_jobs_gives_the_last_one():
    natoms, packed = q.parse_hessian(_text("ts004630.log"))
    assert (natoms, len(packed)) == (16, 48 * 49 // 2)
    # The first frequency job's matrix starts 0.3735139; the last one's, which is read, starts 0.3807894.
    assert packed[0] == 0.3807894


def test_the_finite_difference_hessian_of_a_42_log_is_the_final_hessian_block():
    natoms, packed = q.parse_hessian(_text("co.out"))
    assert natoms == 2
    assert packed[0] == 0.0010214
    # The zz element: 1.3172185 hartree/bohr^2 is 2252.8 cm^-1 for CO, against the 2253.16 the log prints.
    assert packed[5] == 1.3172185


def test_the_larger_finite_difference_log_is_read_the_same_way():
    natoms, packed = q.parse_hessian(_text("npropyl.out"))
    assert (natoms, len(packed)) == (10, 30 * 31 // 2)


@pytest.mark.parametrize("name", ["N2H4_opt_QChem.out", "H2_opt.out", "CH4_sp.out"])
def test_a_log_with_no_frequency_job_has_no_hessian(name):
    assert q.parse_hessian(_text(name)) is None


def test_the_hessian_an_optimiser_reads_from_a_file_is_never_a_result():
    # ts004630's second job is a TS search that reads a Hessian from disk; it prints no block of its own, and the
    # frequency jobs on either side of it are the only ones read.
    text = _text("ts004630.log")
    ts_job = q.qchem_jobs(text)[1]
    assert "Cartesian Hessian read from HESS file" in ts_job
    assert q.parse_hessian(ts_job) is None


def test_a_hessian_block_in_a_job_that_is_not_a_frequency_job_is_not_read():
    text = _text("C2H6_freq_QChem.out").replace("JOBTYPE       freq", "JOBTYPE       opt")
    assert q.parse_hessian(text) is None
    assert q.parse_hessian_reference_atoms(text) is None


def test_a_later_optimisation_does_not_hide_the_frequency_job():
    assert q.parse_hessian(_text("C2H6_freq_QChem.out") + _text("H2_opt.out")) is not None


def test_a_frequency_job_that_prints_no_recognised_block_reads_no_matrix():
    text = _text("C2H6_freq_QChem.out").replace("Hessian of the SCF Energy", "Hessian of the Other Energy")
    assert q.parse_hessian(text) is None


# ---------------------------------------------------------------------------
# VIBMAN_PRINT >= 4 prints mass-weighted matrices, which are never the Cartesian Hessian
# ---------------------------------------------------------------------------

#: The manual's names for the two matrices ``VIBMAN_PRINT 4`` adds; no fixture prints them, so the blocks below are
#: synthetic: the real block's layout with other numbers under these labels.
_MASS_WEIGHTED_LABELS = ("Mass-Weighted Hessian Matrix", "Projected Mass-Weighted Hessian Matrix")


def _with_mass_weighted_blocks(text: str, *, real_label: str = "Hessian of the SCF Energy") -> str:
    """The C2H6 log with synthetic mass-weighted blocks inserted after its real Hessian block."""
    lines = text.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.strip() == real_label)
    end = next(i for i in range(start, len(lines)) if lines[i].startswith(" Gradient time"))
    block = lines[start + 1 : end]
    synthetic = []
    for label in _MASS_WEIGHTED_LABELS:
        synthetic.append(f" {label}\n")
        synthetic.extend(re.sub(r"-?\d+\.\d{7}", "1.2345678", line) for line in block)
    return "".join(lines[:end] + synthetic + lines[end:])


def test_a_mass_weighted_block_after_the_real_hessian_is_not_taken_for_it():
    real = _text("C2H6_freq_QChem.out")
    text = _with_mass_weighted_blocks(real)
    assert text.count("Mass-Weighted Hessian Matrix") == 2
    assert q.parse_hessian(text) == q.parse_hessian(real)
    assert q.parse_hessian(text)[1][0] == 0.5730729


def test_a_log_that_prints_only_mass_weighted_blocks_reads_no_hessian():
    text = _with_mass_weighted_blocks(_text("C2H6_freq_QChem.out")).replace(
        "Hessian of the SCF Energy", "Hessian of the Other Energy"
    )
    assert "Mass-Weighted Hessian Matrix" in text
    assert q.parse_hessian(text) is None
    assert not q.log_prints_hessian_block(text)


# ---------------------------------------------------------------------------
# The frame the matrix is printed in
# ---------------------------------------------------------------------------


def test_the_frame_is_the_standard_orientation_of_the_job():
    atoms = q.parse_hessian_reference_atoms(_text("C2H6_freq_QChem.out"))
    assert len(atoms) == 8
    assert atoms[0] == ("C", 0.0000000015, 0.0, 0.76277895)
    assert atoms[7] == ("H", -1.0181937923, 0.0, -1.161599308)


def test_the_frame_of_a_log_with_two_jobs_is_the_hessian_jobs_not_the_first_geometry_in_the_file():
    atoms = q.parse_hessian_reference_atoms(_text("qchem_output.out"))
    assert atoms[0] == ("N", 1.107319907, 0.0988271836, -0.1212154967)
    first = q.parse_starting_geometry(_text("qchem_output.out"))[0]
    assert atoms[0][1:] != first[0][1:]


def test_the_frame_of_a_finite_difference_job_is_the_undisplaced_orientation():
    # The orientations printed just before the matrix are displaced geometries (C at x = 0.001).
    atoms = q.parse_hessian_reference_atoms(_text("co.out"))
    assert atoms == [("C", 0.0, 0.0, -0.6422154002), ("O", 0.0, 0.0, 0.4816615502)]
    big = q.parse_hessian_reference_atoms(_text("npropyl.out"))
    assert len(big) == 10
    job = q.qchem_jobs(_text("npropyl.out"))[1]
    first_orientation = q.standard_orientations(job)[0]
    assert big == first_orientation
    assert len(q.standard_orientations(job)) > 10


def test_the_frame_check_passes_on_a_real_file():
    parsed = parse_hessian_from_artifact(_text("C2H6_freq_QChem.out"), from_hess_file=False)
    assert parsed is not None and parsed.source is HessianSource.parsed_log
    assert parsed.natoms == 8
    assert parsed.reference_coords_angstrom is not None
    assert len(parsed.reference_coords_angstrom) == parsed.natoms
    assert parsed.lower_triangle_hartree_bohr2[0] == 0.5730729


def test_a_matrix_the_frame_does_not_size_is_not_read():
    text = _text("C2H6_freq_QChem.out")
    # Drop one atom row from the orientation table: the matrix is 24 wide, the frame says 21.
    lines = text.splitlines(keepends=True)
    index = next(i for i, line in enumerate(lines) if line.strip().startswith("8      H"))
    del lines[index]
    assert q.parse_hessian("".join(lines)) is None


# ---------------------------------------------------------------------------
# Never a wrong matrix
# ---------------------------------------------------------------------------


def _truncated(name: str, keep_rows: int) -> str:
    lines = _text(name).splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.strip() == "Hessian of the SCF Energy")
    return "".join(lines[: start + 2 + keep_rows])


def test_a_block_cut_off_mid_matrix_gives_none():
    assert q.parse_hessian(_truncated("C2H6_freq_QChem.out", 10)) is None


def test_a_malformed_value_in_the_block_gives_none():
    text = _text("C2H6_freq_QChem.out")
    assert q.parse_hessian(text.replace("0.5730729", "0.57307**", 1)) is None


def test_an_asymmetric_matrix_gives_none():
    text = _text("C2H6_freq_QChem.out")
    # Row 1 column 4 is -0.0800393 and row 4 column 1 prints the same number; change only one of them.
    changed = text.replace(
        "   1   0.5730729  -0.0000004   0.0001096  -0.0800393",
        "   1   0.5730729  -0.0000004   0.0001096  -0.0900393",
        1,
    )
    assert changed != text
    assert q.parse_hessian(changed) is None


def test_the_log_with_a_block_that_would_not_read_is_dispatched_to_none_not_to_another_program():
    text = _truncated("C2H6_freq_QChem.out", 10)
    assert parse_hessian_from_artifact(text, from_hess_file=False) is None
