"""The full point group an output log prints, read only where a program prints the full group.

Each test names the mutation it kills. The fixtures are real program output (``tests/fixtures/*/README.md``).
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app.db.models.common import ArtifactKind
from app.schemas.fragments.artifact import ArtifactIn
from app.services.point_group_extraction import (
    noted_point_group,
    parse_full_point_group,
    try_note_point_group_from_output_upload,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

GAUSSIAN_BANNER = " Entering Gaussian System, Link 0=g16\n"
QCHEM_BANNER = "                  Welcome to Q-Chem\n Q-Chem 5.1.0 for Intel X86 EM64T Linux\n"
MOLPRO_BANNER = " ***  PROGRAM SYSTEM MOLPRO  ***\n"


def _fixture(*parts: str) -> str:
    return (FIXTURES.joinpath(*parts)).read_text(errors="replace")


def test_gaussian_reads_the_full_point_group_and_not_the_abelian_subgroup() -> None:
    """Kills: a reader that takes the ``Largest Abelian subgroup`` line (ethane is D3d, not C2h)."""
    text = (
        GAUSSIAN_BANNER
        + " Full point group                 D3D     NOp  12\n"
        + " Largest Abelian subgroup         C2H     NOp   4\n"
        + " Largest concise Abelian subgroup C2H     NOp   4\n"
    )
    assert parse_full_point_group(text) == ("gaussian", "D3d")


def test_gaussian_with_only_an_abelian_subgroup_line_reads_nothing() -> None:
    text = (
        GAUSSIAN_BANNER
        + " Largest Abelian subgroup         C2H     NOp   4\n"
        + " Largest concise Abelian subgroup C2H     NOp   4\n"
    )
    assert parse_full_point_group(text) is None


def test_qchem_with_only_an_abelian_subgroup_line_reads_nothing() -> None:
    text = QCHEM_BANNER + " Largest Abelian Subgroup              C2h   NOp =  4\n"
    assert parse_full_point_group(text) is None


def test_the_last_point_group_of_a_multi_geometry_log_is_the_one_read() -> None:
    text = (
        GAUSSIAN_BANNER
        + " Full point group                 C1      NOp   1\n"
        + " Full point group                 C2V     NOp   4\n"
        + " Full point group                 TD      NOp  24\n"
    )
    assert parse_full_point_group(text) == ("gaussian", "Td")


def test_the_group_the_frequencies_were_run_at_is_read_not_that_of_a_later_step() -> None:
    """Kills: ``matches[-1]`` over the whole file (a later step of a composite log is another geometry)."""
    text = (
        GAUSSIAN_BANNER
        + " Full point group                 C1      NOp   1\n"
        + " Harmonic frequencies (cm**-1), IR intensities (KM/Mole), Raman scattering\n"
        + " Rotational symmetry number  1.\n"
        + " Full point group                 C2      NOp   2\n"
    )
    assert parse_full_point_group(text) == ("gaussian", "C1")


def test_a_composite_log_reads_the_group_of_its_frequency_step() -> None:
    """The HF frequency step prints C1 and ``Rotational symmetry number 1.``; the last step prints C2."""
    assert parse_full_point_group(_fixture("gaussian_composite", "g3_ethylene_g03.log")) == ("gaussian", "C1")


def test_qchem_reads_the_group_printed_before_its_vibrational_analysis() -> None:
    text = (
        QCHEM_BANNER
        + " Molecular Point Group                 D3d    NOp = 12\n"
        + "                       VIBRATIONAL ANALYSIS\n"
        + " Molecular Point Group                 C1    NOp =  1\n"
    )
    assert parse_full_point_group(text) == ("qchem", "D3d")


@pytest.mark.parametrize(
    ("name", "group"),
    [("opt_default_grid_g09.log", "D*h"), ("water_link1_g16.log", "C2v"), ("opt_g09.log", "C1")],
)
def test_real_gaussian_logs(name: str, group: str) -> None:
    """The ``D*H`` log prints ``D2H`` as its largest Abelian subgroup: the full group is the one read."""
    assert "Largest Abelian subgroup         D2H" in _fixture("gaussian", "opt_default_grid_g09.log")
    assert parse_full_point_group(_fixture("gaussian", name)) == ("gaussian", group)


@pytest.mark.parametrize(
    ("name", "group"),
    [
        ("C2H6_freq_QChem.out", "D3d"),
        ("CH4_sp.out", "Td"),
        ("co.out", "C*v"),
        ("H2_opt.out", "D*h"),
        ("N2H4_opt_QChem.out", "C2"),
    ],
)
def test_real_qchem_logs(name: str, group: str) -> None:
    assert parse_full_point_group(_fixture("qchem", name)) == ("qchem", group)


def test_a_qchem_log_run_without_symmetry_prints_no_point_group_and_reads_nothing() -> None:
    """The log's own optimiser line ``Point Group: c1`` is not the molecular point group."""
    assert "Point Group: c1" in _fixture("qchem", "formyl_azide.out")
    assert parse_full_point_group(_fixture("qchem", "formyl_azide.out")) is None


@pytest.mark.parametrize(
    "path",
    [
        ("molpro", "ch3_radical", "input.out"),
        ("molpro", "molpro_TS_freq.out"),
        ("orca", "opt_orca.out"),
    ],
)
def test_a_program_that_prints_only_an_abelian_or_reduced_group_reads_nothing(path: tuple[str, ...]) -> None:
    """Kills: a Molpro branch that reads ``Point group`` (Abelian groups only), an ORCA branch that reads its
    thermochemistry line (the D2h-reduced group)."""
    assert parse_full_point_group(_fixture(*path)) is None


def test_molpro_point_group_line_is_never_read_even_when_it_looks_like_a_full_group() -> None:
    text = MOLPRO_BANNER + " Point group  C2v\n Point group  Td\n"
    assert parse_full_point_group(text) is None


def test_psi4_is_not_read() -> None:
    assert parse_full_point_group(_fixture("psi4", "opt_freq_dft_ts_singlet.out")) is None


def test_an_unknown_program_or_an_unrecognised_label_reads_nothing() -> None:
    assert parse_full_point_group(" Full point group                 C1      NOp   1\n") is None
    assert parse_full_point_group(GAUSSIAN_BANNER + " Full point group                 KH      NOp   1\n") is None


# ---------------------------------------------------------------------------
# the per-artifact hook
# ---------------------------------------------------------------------------


class _Session:
    def __init__(self) -> None:
        self.info: dict = {}


class _Calc:
    id = 17


def _artifact(text: str, *, kind: ArtifactKind = ArtifactKind.output_log) -> ArtifactIn:
    return ArtifactIn(
        kind=kind,
        filename="x.log" if kind == ArtifactKind.output_log else "x.gjf",
        content_base64=base64.b64encode(text.encode()).decode("ascii"),
    )


def test_the_hook_notes_the_group_on_the_session_and_marks_the_part_as_read() -> None:
    from app.services.output_log_coverage import _READ_KEY

    session = _Session()
    text = GAUSSIAN_BANNER + " Full point group                 TD      NOp  24\n"
    try_note_point_group_from_output_upload(session, _Calc(), _artifact(text))
    assert noted_point_group(session, 17) == ("gaussian", "Td")
    assert session.info[_READ_KEY][17] == {"point_group"}


def test_the_hook_ignores_an_input_deck_and_a_log_without_a_full_group() -> None:
    session = _Session()
    text = GAUSSIAN_BANNER + " Full point group                 TD      NOp  24\n"
    try_note_point_group_from_output_upload(session, _Calc(), _artifact(text, kind=ArtifactKind.input))
    try_note_point_group_from_output_upload(session, _Calc(), _artifact(MOLPRO_BANNER + " Point group  C2v\n"))
    assert noted_point_group(session, 17) is None


def test_logs_of_one_calculation_that_disagree_are_not_comparable() -> None:
    session = _Session()
    for group in ("TD", "C2V"):
        try_note_point_group_from_output_upload(
            session, _Calc(), _artifact(GAUSSIAN_BANNER + f" Full point group                 {group}      NOp   1\n")
        )
    assert noted_point_group(session, 17) is None


def test_the_hook_never_raises() -> None:
    session = _Session()
    bad = ArtifactIn.model_construct(kind=ArtifactKind.output_log, filename="x", content_base64="@@@not base64")
    try_note_point_group_from_output_upload(session, _Calc(), bad)
    assert noted_point_group(session, 17) is None
