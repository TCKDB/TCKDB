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
# VIBMAN_PRINT >= 4 prints mass-weighted matrices: the Cartesian block wins, and the projected one is never read
# ---------------------------------------------------------------------------

#: The labels ``VIBMAN_PRINT 4`` adds; the first is read when no Cartesian block is printed, the second never.
_MASS_WEIGHTED_LABELS = ("Mass-Weighted Hessian Matrix:", "Projected Mass-Weighted Hessian Matrix:")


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
    assert text.count("Mass-Weighted Hessian Matrix:") == 2
    assert q.parse_hessian(text) == q.parse_hessian(real)
    assert q.parse_hessian(text)[1][0] == 0.5730729


def test_a_cartesian_layout_under_the_mass_weighted_label_is_refused_not_read():
    # The header row and the row indices are not the 6.1 layout, so a block laid out like the Cartesian one is refused.
    text = _with_mass_weighted_blocks(_text("C2H6_freq_QChem.out")).replace(
        "Hessian of the SCF Energy", "Hessian of the Other Energy"
    )
    assert text.count("Mass-Weighted Hessian Matrix:") == 2
    assert q.parse_hessian(text) is None
    assert q.read_hessian(text).reason == "block_dimension_mismatch"
    assert q.log_prints_hessian_block(text)


# ---------------------------------------------------------------------------
# Q-Chem 6.1: the mass-weighted block of a VIBMAN_PRINT 4 frequency job
# ---------------------------------------------------------------------------

LOG61 = "CH2OH_freq_QChem61.out"
_MW = "Mass-Weighted Hessian Matrix:"
_PROJECTED = "Projected Mass-Weighted Hessian Matrix:"
_PROJECTED_NOTE = "Translations and Rotations Projected Out of Hessian"


def _unprojected_bounds(lines: list[str]) -> tuple[int, int]:
    start = next(i for i, line in enumerate(lines) if line.strip() == _MW)
    end = next(i for i, line in enumerate(lines) if _PROJECTED_NOTE in line)
    return start, end


def _without_unprojected_block(text: str) -> str:
    lines = text.splitlines(keepends=True)
    start, end = _unprojected_bounds(lines)
    return "".join(lines[:start] + lines[end:])


def _printed_frequencies(text: str) -> list[tuple[int, float]]:
    values = [float(v) for line in text.splitlines() if line.startswith(" Frequency:") for v in line.split()[1:]]
    return list(enumerate(values, start=1))


def _read61(text: str | None = None) -> q.QchemHessianRead:
    return q.read_hessian(_text(LOG61) if text is None else text)


def test_a_61_log_is_read_from_its_mass_weighted_block():
    result = _read61()
    assert (result.natoms, result.mass_weighted, result.reason) == (5, True, None)
    assert len(result.packed) == 15 * 16 // 2
    assert [a[0] for a in result.frame] == ["C", "O", "H", "H", "H"]
    assert q.parse_hessian(_text(LOG61)) == (5, result.packed)
    assert q.parse_hessian_reference_atoms(_text(LOG61)) == result.frame
    assert q.log_prints_hessian_block(_text(LOG61))


def test_a_61_log_is_dispatched_with_its_own_parser_stamp():
    parsed = parse_hessian_from_artifact(_text(LOG61), from_hess_file=False)
    assert parsed is not None and parsed.source is HessianSource.parsed_log
    assert (parsed.parser.name, parsed.parser.version) == ("qchem_mass_weighted_hessian", 1)
    cartesian = parse_hessian_from_artifact(_text("C2H6_freq_QChem.out"), from_hess_file=False)
    assert (cartesian.parser.name, cartesian.parser.version) == ("hessian", 1)


def test_unweighting_uses_the_jobs_printed_masses():
    _, packed = q.parse_hessian(_text(LOG61))
    # Carbon is 12.00000 and hydrogen 1.00783 in the job; M[0][0] is 0.051460 and M[9][6] (H-H) is 0.009198.
    assert packed[0] == pytest.approx(0.051460 * 12.0, rel=1e-12)
    assert packed[9 * 10 // 2 + 6] == pytest.approx(0.009198 * 1.00783, rel=1e-12)
    # A carbon-oxygen element carries the geometric mean of the two masses.
    assert packed[3 * 4 // 2 + 0] == pytest.approx(-0.027106 * (12.0 * 15.99491) ** 0.5, rel=1e-12)


def test_the_unweighted_61_matrix_is_symmetric_and_gives_the_printed_frequencies():
    import numpy as np

    from app.chemistry.normal_modes import unpack_lower_triangle
    from app.services.hessian_reanalysis import compare_spectrum

    result = _read61()
    matrix = unpack_lower_triangle(result.packed, result.natoms)
    assert np.allclose(matrix, matrix.T, atol=0.0)
    masses = [12.0, 15.99491, 1.00783, 1.00783, 1.00783]
    coordinates = np.array([[x, y, z] for _, x, y, z in result.frame])
    modes = _printed_frequencies(_text(LOG61))
    assert len(modes) == 9
    analysed = compare_spectrum(matrix, coordinates, masses, modes)
    assert analysed.analysed
    assert max(abs(m.deviation_cm1) for m in analysed.modes) < 0.2


def test_the_projected_block_is_never_read():
    text = _without_unprojected_block(_text(LOG61))
    assert text.count(_PROJECTED) == 1
    result = _read61(text)
    assert (result.packed, result.reason) == (None, "log_prints_no_hessian")
    assert q.parse_hessian(text) is None
    # The label is counted as a printed block only for the unprojected one.
    assert not q.log_prints_hessian_block(text)


def test_garbage_in_the_projected_block_changes_nothing():
    text = _text(LOG61)
    head, tail = text.split(_PROJECTED)
    garbage = re.sub(r"-?\d+\.\d{6}", "9.999999", tail)
    assert _read61(head + _PROJECTED + garbage) == _read61()


def _synthetic_cartesian_block(n: int = 15) -> str:
    rows: list[str] = []
    for first in range(0, n, 6):
        rows.append(" " + "".join(f"{c:12d}" for c in range(first + 1, min(first + 6, n) + 1)))
        for r in range(n):
            values = "".join(f"{0.1 * (r + 1) if r == c else 0.0:12.7f}" for c in range(first, min(first + 6, n)))
            rows.append(f"{r + 1:5d}{values}")
        rows.append("")
    return " Hessian of the SCF Energy\n" + "\n".join(rows) + "\n"


def _with_cartesian_block(text: str, *, label: str = "Hessian of the SCF Energy") -> str:
    lines = text.splitlines(keepends=True)
    start, _ = _unprojected_bounds(lines)
    block = _synthetic_cartesian_block().replace("Hessian of the SCF Energy", label)
    return "".join(lines[:start]) + block + "\n" + "".join(lines[start:])


def test_a_job_printing_both_blocks_uses_the_cartesian_one():
    text = _with_cartesian_block(_text(LOG61))
    result = _read61(text)
    assert (result.mass_weighted, result.reason) == (False, None)
    assert result.packed[0] == pytest.approx(0.1)
    assert result.packed[1 * 2 // 2 + 1] == pytest.approx(0.2)
    assert parse_hessian_from_artifact(text, from_hess_file=False).parser.name == "hessian"


def test_without_a_readable_cartesian_label_the_mass_weighted_block_is_read():
    text = _with_cartesian_block(_text(LOG61), label="Hessian of the Other Energy")
    result = _read61(text)
    assert (result.mass_weighted, result.reason) == (True, None)
    assert result.packed == _read61().packed


def test_an_unreadable_cartesian_block_is_not_replaced_by_the_mass_weighted_one():
    text = _with_cartesian_block(_text(LOG61)).replace("0.1000000", "0.10000**", 1)
    result = _read61(text)
    assert (result.packed, result.reason) == (None, "log_block_unreadable")


def _masses_removed(text: str) -> str:
    return re.sub(r"^ *Atom +\d+ Element +\w+ +Has Mass +[\d.]+\n", "", text, flags=re.M)


def _cut_unprojected_row(text: str) -> str:
    lines = text.splitlines(keepends=True)
    start, _ = _unprojected_bounds(lines)
    return "".join(lines[: start + 5] + lines[start + 6 :])


def _swap_elements(text: str) -> str:
    return text.replace("Element C  Has", "Element X  Has").replace("Element O  Has", "Element C  Has").replace(
        "Element X  Has", "Element O  Has"
    )


def _extra_atom(text: str) -> str:
    last = "   Atom    5 Element H  Has Mass    1.00783\n"
    return text.replace(last, last + last.replace("5", "6"))


def _second_mass_set(text: str) -> str:
    last = "   Atom    5 Element H  Has Mass    1.00783\n"
    return text.replace(last, last + "   Atom    3 Element H  Has Mass    2.01410\n")


def _first_asymmetric(text: str) -> str:
    lines = text.splitlines(keepends=True)
    start, _ = _unprojected_bounds(lines)
    # Row 1, column 2 is 0.001496 and so is row 2, column 1.
    lines[start + 3] = lines[start + 3].replace("0.001496", "0.011496", 1)
    return "".join(lines)


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (_masses_removed, "masses_missing"),
        (lambda t: t.replace("   Atom    4 Element H  Has Mass    1.00783\n", "").replace(
            "   Atom    5 Element H  Has Mass    1.00783\n", ""
        ).replace("   Atom    3 Element H  Has Mass    1.00783\n", ""), "masses_missing"),
        (_swap_elements, "mass_element_mismatch"),
        (_extra_atom, "mass_element_mismatch"),
        (_second_mass_set, "mass_element_mismatch"),
        (lambda t: t.replace("Has Mass    1.00783", "Has Mass    0.00000", 1), "mass_element_mismatch"),
        (_cut_unprojected_row, "block_dimension_mismatch"),
        (lambda t: t.replace("0.051460", "0.0514x0", 1), "log_block_unreadable"),
        (_first_asymmetric, "log_block_unreadable"),
    ],
    ids=[
        "no_masses",
        "truncated_masses",
        "swapped_elements",
        "extra_atom",
        "conflicting_mass_sets",
        "zero_mass",
        "short_block",
        "malformed_value",
        "asymmetric",
    ],
)
def test_a_mass_weighted_block_that_cannot_be_unweighted_is_refused_with_its_reason(edit, reason):
    text = edit(_text(LOG61))
    assert text != _text(LOG61)
    result = _read61(text)
    assert (result.packed, result.reason) == (None, reason)
    assert q.parse_hessian(text) is None
    assert parse_hessian_from_artifact(text, from_hess_file=False) is None


@pytest.mark.parametrize(("printed", "stored"), [("0.001497", True), ("0.001498", False)])
def test_a_mass_weighted_asymmetry_of_one_printed_unit_is_rounding(printed, stored):
    lines = _text(LOG61).splitlines(keepends=True)
    start, _ = _unprojected_bounds(lines)
    lines[start + 3] = lines[start + 3].replace("0.001496", printed, 1)
    assert (_read61("".join(lines)).packed is not None) is stored


def test_a_job_with_no_hessian_label_at_all_has_a_reason():
    text = _without_unprojected_block(_text(LOG61)).replace(_PROJECTED, "Something Else:")
    assert _read61(text).reason == "log_prints_no_hessian"
    assert not q.log_prints_hessian_block(text)


def test_a_log_with_no_frequency_job_has_no_reason_to_give():
    for name in ("N2H4_opt_QChem.out", "H2_opt.out", "CH4_sp.out"):
        assert q.read_hessian(_text(name)).reason is None


def test_a_44_log_without_its_block_has_the_no_hessian_reason():
    text = _text("C2H6_freq_QChem.out").replace("Hessian of the SCF Energy", "Hessian of the Other Energy")
    assert q.read_hessian(text).reason == "log_prints_no_hessian"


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
