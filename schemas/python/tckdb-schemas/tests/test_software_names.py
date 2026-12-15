"""A program has one canonical name, however a depositor or a parser spells it."""

from __future__ import annotations

import pytest

from tckdb_schemas.deposit_warning_messages import OUTPUT_LOG_PROGRAMS
from tckdb_schemas.fragments.execution_environment import (
    ScientificSoftwareReleaseIdentity,
)
from tckdb_schemas.software import normalize_software_name, program_key


@pytest.mark.parametrize("spelling", ["qchem", "QChem", "q-chem", "Q-Chem", "Q_CHEM", " q.chem ", "Q  Chem"])
def test_every_spelling_of_qchem_is_stored_as_q_chem(spelling):
    assert normalize_software_name(spelling) == "Q-Chem"


@pytest.mark.parametrize(
    ("spelling", "canonical"),
    [
        ("gaussian", "Gaussian"),
        ("GAUSSIAN", "Gaussian"),
        ("orca", "ORCA"),
        ("Orca", "ORCA"),
        ("molpro", "Molpro"),
        ("MOLPRO", "Molpro"),
        ("psi4", "Psi4"),
        ("pyscf", "PySCF"),
        ("PYSCF", "PySCF"),
        ("PSI4", "Psi4"),
        ("xtb", "xtb"),
        ("XTB", "xtb"),
        ("arkane", "Arkane"),
        ("ARKANE", "Arkane"),
        ("cfour", "CFOUR"),
        ("CFour", "CFOUR"),
        ("terachem", "TeraChem"),
        ("TeraChem", "TeraChem"),
        ("nwchem", "NWChem"),
        ("turbomole", "TURBOMOLE"),
        ("arc", "ARC"),
        ("rmg", "RMG"),
    ],
)
def test_each_program_has_one_canonical_spelling(spelling, canonical):
    assert normalize_software_name(spelling) == canonical


@pytest.mark.parametrize("name", ["MyCode", "g16", "RMG-Py", "Gaussian 16", "NWChem 7", "ORCA 6.0.0"])
def test_a_name_the_table_does_not_hold_is_returned_as_given(name):
    assert normalize_software_name(name) == name


def test_the_table_is_keyed_by_program_key_and_is_idempotent():
    from tckdb_schemas.software import CANONICAL_PROGRAM_NAMES

    for key, name in CANONICAL_PROGRAM_NAMES.items():
        assert program_key(key) == key
        assert program_key(name) == key
        assert normalize_software_name(name) == name


def test_the_output_log_display_names_are_the_canonical_names():
    for code, display in OUTPUT_LOG_PROGRAMS.items():
        assert normalize_software_name(code) == display


def test_an_execution_environment_identity_names_the_program_canonically():
    assert ScientificSoftwareReleaseIdentity(name="qchem").name == "Q-Chem"
