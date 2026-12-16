"""The program detector names a PySCF log by its version line, and a word of a dumped script cannot take the log."""

from __future__ import annotations

import typing

import pytest

from tckdb_schemas.deposit_warning_messages import _closed_values
from tckdb_schemas.ess_software_detection import SoftwareName, detect_software_from_text

BANNER = (
    "System: uname_result(system='Linux', node='<host>', machine='x86_64')  Threads 2\n"
    "Python 3.11.15 | packaged by conda-forge | (main) [GCC 14.3.0]\n"
    "numpy 2.4.6  scipy 1.17.1  h5py 3.16.0\n"
    "Date: Tue Dec 15 16:39:43 2026\n"
    "PySCF version 2.13.1\n"
    "PySCF path  <pyscf_env>/lib/python3.11/site-packages/pyscf\n"
)


def test_pyscf_is_a_detected_program() -> None:
    assert "pyscf" in typing.get_args(SoftwareName)


def test_a_version_line_names_pyscf() -> None:
    assert detect_software_from_text(BANNER) == "pyscf"


@pytest.mark.parametrize("prefix", ["# run ORCA afterwards\n", "* xtb version 6.7.1 (edcfbbe)\n", "ORCA\n* xtb version 6.7.1\n"])
def test_a_word_of_a_dumped_script_does_not_take_the_log(prefix: str) -> None:
    assert detect_software_from_text(prefix + BANNER) == "pyscf"


@pytest.mark.parametrize(
    "line",
    ["  PySCF version 2.13.1\n", "pyscf version 2.13.1\n", "PySCF version dev\n", "see PySCF version 2.13.1\n"],
)
def test_a_line_that_is_not_the_banner_does_not_name_pyscf(line: str) -> None:
    assert detect_software_from_text("header\n" + line) is None


def test_a_traceback_names_no_program() -> None:
    assert detect_software_from_text("Traceback (most recent call last):\npyscf.lib.exceptions.BasisNotFoundError\n") is None


def test_the_warning_vocabularies_name_pyscf() -> None:
    assert "pyscf" in _closed_values("software", "multiplicity_mismatch")
    assert "pyscf" in _closed_values("observed_software", "software_release_mismatch_artifact")
