"""A program is the same program however its name is spelled: ``Q-Chem``, ``QChem`` and the detector's ``qchem``."""

from __future__ import annotations

import pytest

from app.schemas.fragments.refs import SoftwareReleaseRef
from app.services.software_reconciliation import program_key, reconcile_software_provenance


@pytest.mark.parametrize("spelling", ["Q-Chem", "QChem", "qchem", " Q-CHEM ", "q_chem", "Q Chem", "q.chem"])
def test_every_spelling_of_qchem_is_one_program(spelling):
    assert program_key(spelling) == "qchem"


@pytest.mark.parametrize("name", ["Gaussian", "ORCA", "Molpro", "Psi4", "xtb", "NWChem"])
def test_the_other_programs_keep_their_lowercase_name(name):
    assert program_key(name) == name.lower()


@pytest.mark.parametrize("pair", [("g16", "gaussian"), ("orca5", "orca"), ("qchem", "orca")])
def test_programs_that_only_resemble_each_other_stay_apart(pair):
    assert program_key(pair[0]) != program_key(pair[1])


def test_a_declared_q_chem_and_a_parsed_qchem_do_not_mismatch_on_the_name():
    parsed = {"name": "qchem", "version": "4.4.0", "build": None, "release_date_raw": None}
    result = reconcile_software_provenance(declared=SoftwareReleaseRef(name="Q-Chem", version="4.4"), parsed=parsed)
    assert result.match_status == "matched" and "name" not in result.mismatches


def test_a_different_program_is_still_a_name_mismatch():
    parsed = {"name": "qchem", "version": "4.4.0", "build": None, "release_date_raw": None}
    result = reconcile_software_provenance(declared=SoftwareReleaseRef(name="ORCA", version="4.4"), parsed=parsed)
    assert "name" in result.mismatches


def test_a_declared_prefixed_version_and_a_parsed_bare_version_agree():
    parsed = {"name": "qchem", "version": "6.1", "build": None, "release_date_raw": None}
    declared = SoftwareReleaseRef(name="qchem", version="Q-Chem 6.1")
    result = reconcile_software_provenance(declared=declared, parsed=parsed)
    assert result.match_status == "matched"
