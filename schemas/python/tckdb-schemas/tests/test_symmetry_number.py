"""The external symmetry number a statmech states, against the one the full point group in an output log implies.

Each test names the mutation it kills.
"""

from __future__ import annotations

import pytest

from tckdb_schemas.symmetry_number import (
    W_STATMECH_EXTERNAL_SYMMETRY_DISAGREES_WITH_OUTPUT_LOG,
    ExternalSymmetryWarning,
    external_symmetry_warnings,
    normalise_point_group,
    rotational_symmetry_number,
)

#: One row per entry of the table: the canonical label and the rotational symmetry number it implies.
SIGMA_TABLE = [
    ("C1", 1),
    ("Ci", 1),
    ("Cs", 1),
    ("C2", 2),
    ("C3", 3),
    ("C6", 6),
    ("C2v", 2),
    ("C3v", 3),
    ("C5v", 5),
    ("C2h", 2),
    ("C3h", 3),
    ("D2", 4),
    ("D3", 6),
    ("D2d", 4),
    ("D3d", 6),
    ("D4d", 8),
    ("D2h", 4),
    ("D3h", 6),
    ("D6h", 12),
    ("S4", 2),
    ("S6", 3),
    ("S8", 4),
    ("T", 12),
    ("Td", 12),
    ("Th", 12),
    ("O", 24),
    ("Oh", 24),
    ("I", 60),
    ("Ih", 60),
    ("C*v", 1),
    ("D*h", 2),
]


@pytest.mark.parametrize(("label", "sigma"), SIGMA_TABLE)
def test_the_sigma_table_has_one_value_per_entry(label: str, sigma: int) -> None:
    assert rotational_symmetry_number(label) == sigma


@pytest.mark.parametrize(
    ("printed", "canonical"),
    [
        # Gaussian prints upper case, and an asterisk for the infinity.
        ("D3D", "D3d"),
        ("CS", "Cs"),
        ("CI", "Ci"),
        ("C1", "C1"),
        ("TD", "Td"),
        ("OH", "Oh"),
        ("IH", "Ih"),
        ("C*V", "C*v"),
        ("D*H", "D*h"),
        ("C2V", "C2v"),
        ("D6H", "D6h"),
        ("S4", "S4"),
        ("D10H", "D10h"),
        ("C12V", "C12v"),
        # Q-Chem prints mixed case.
        ("D3d", "D3d"),
        ("C*v", "C*v"),
        ("D*h", "D*h"),
        ("Td", "Td"),
        ("Cs", "Cs"),
        # The other spellings of the infinity.
        ("CINFV", "C*v"),
        ("Cinfv", "C*v"),
        ("C∞v", "C*v"),
        ("Dinfh", "D*h"),
        ("D∞h", "D*h"),
        # Whitespace around the label is not part of it.
        ("  D3D ", "D3d"),
    ],
)
def test_the_spellings_programs_print_normalise_to_one_label(printed: str, canonical: str) -> None:
    assert normalise_point_group(printed) == canonical


@pytest.mark.parametrize("printed", ["Kh", "KH", "S3", "S5", "C0", "D0", "", "X2", "C", "D2x", "Cnv", "garbage", "S2", "C*H", "D*V", "CINFH", "Dinfv", "C∞h"])
def test_a_label_that_is_not_a_finite_point_group_is_not_read(printed: str) -> None:
    assert normalise_point_group(printed) is None
    assert rotational_symmetry_number(printed) is None


def test_a_non_string_is_not_a_point_group() -> None:
    assert normalise_point_group(None) is None  # type: ignore[arg-type]
    assert rotational_symmetry_number(None) is None  # type: ignore[arg-type]


def test_the_number_is_read_from_the_spelling_the_program_printed() -> None:
    assert rotational_symmetry_number("D3D") == 6
    assert rotational_symmetry_number("TD") == 12
    assert rotational_symmetry_number("D*H") == 2


def _warn(**overrides):
    args = {
        "stated": 1,
        "point_group": "TD",
        "program": "gaussian",
        "calculation_ref": "calc_aaaaaaaaaaaaaaaaaaaaaaaaaa",
        "source_role": "freq",
    }
    args.update(overrides)
    return external_symmetry_warnings(**args)


def test_methane_stated_one_against_td_warns_with_both_values() -> None:
    """Kills: a builder that never warns, or that leaves out one of the numbers."""
    (warning,) = _warn()
    assert isinstance(warning, ExternalSymmetryWarning)
    assert warning.code == W_STATMECH_EXTERNAL_SYMMETRY_DISAGREES_WITH_OUTPUT_LOG
    assert warning.code == "statmech_external_symmetry_disagrees_with_output_log"
    assert warning.context == {
        "stated": 1,
        "point_group": "Td",
        "implied": 12,
        "program": "gaussian",
        "calculation_ref": "calc_aaaaaaaaaaaaaaaaaaaaaaaaaa",
        "source_role": "freq",
    }


def test_agreement_is_silent() -> None:
    """Kills: a comparison that warns when the numbers are equal (the reversed test)."""
    assert _warn(stated=12) == []
    assert _warn(stated=6, point_group="D3D") == []
    assert _warn(stated=2, point_group="D*H") == []


@pytest.mark.parametrize(("label", "sigma"), SIGMA_TABLE)
def test_every_table_entry_is_silent_when_the_stated_number_agrees_and_warns_when_it_does_not(
    label: str, sigma: int
) -> None:
    assert _warn(stated=sigma, point_group=label) == []
    (warning,) = _warn(stated=sigma + 1, point_group=label)
    assert warning.context["implied"] == sigma
    assert warning.context["point_group"] == label


def test_nothing_is_judged_that_cannot_be_judged() -> None:
    assert _warn(stated=None) == []
    assert _warn(stated=0) == []
    assert _warn(stated=-2) == []
    assert _warn(point_group="Kh") == []
    assert _warn(point_group="") == []
    assert _warn(point_group=None) == []


def test_a_single_atom_is_never_judged_by_its_printed_label() -> None:
    """Gaussian prints ``OH`` for an atom. Kills: an atom check that is missing."""
    assert _warn(point_group="OH", natoms=1) == []
    # The label alone is not the test: octahedral SF6 is Oh with a symmetry number of 24.
    (warning,) = _warn(point_group="OH", natoms=7)
    assert warning.context["implied"] == 24


def test_a_bool_is_not_a_symmetry_number() -> None:
    assert _warn(stated=True) == []
