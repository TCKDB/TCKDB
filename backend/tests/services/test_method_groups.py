"""The one method grouping the outlier tolerance and a stored selection ordering both read."""

from __future__ import annotations

import pytest

from app.services import method_groups as g
from app.services.method_groups import LevelFacts, classify_level
from app.services.wavefunction_reliability_warnings import t1_above_closed_shell_threshold


@pytest.mark.parametrize(
    ("facts", "bond", "group"),
    [
        (LevelFacts("MRCI+Q", "cc-pVTZ"), False, g.MULTIREFERENCE),
        (LevelFacts("MRCI-F12+Q", "cc-pVTZ-F12"), False, g.MULTIREFERENCE),
        (LevelFacts("CASPT2", "cc-pVTZ"), False, g.MULTIREFERENCE),
        (LevelFacts("MS-CASPT2", "cc-pVTZ"), False, g.MULTIREFERENCE),
        (LevelFacts("NEVPT2", "def2-TZVP"), False, g.MULTIREFERENCE),
        (LevelFacts("GFN2-xTB"), False, g.SEMIEMPIRICAL),
        (LevelFacts("HF", "def2-SVP"), False, g.SEMIEMPIRICAL),
        (LevelFacts("PM7"), False, g.SEMIEMPIRICAL),
        (LevelFacts("MMFF94"), False, g.SEMIEMPIRICAL),
        (LevelFacts("MP2", "cc-pVTZ"), False, g.CORRELATED_WAVEFUNCTION),
        (LevelFacts("CCSD", "cc-pVTZ"), False, g.CORRELATED_WAVEFUNCTION),
        (LevelFacts("MP2", "cc-pVTZ"), True, g.DFT_BAC),
        (LevelFacts("QCISD(T)", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("BD(T)", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("FCI", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("CASSCF", "cc-pVTZ"), False, g.SEMIEMPIRICAL),
        (LevelFacts("MCSCF", "cc-pVTZ"), False, g.SEMIEMPIRICAL),
        (LevelFacts("RASSCF", "cc-pVTZ"), False, g.SEMIEMPIRICAL),
        (LevelFacts("DLPNO-CCSD", "def2-TZVP", "tight"), False, g.CORRELATED_WAVEFUNCTION),
        (LevelFacts("G4"), False, g.COMPOSITE),
        (LevelFacts("G3"), False, g.COMPOSITE),
        (LevelFacts("G3X"), False, g.COMPOSITE),
        (LevelFacts("CBS-APNO"), False, g.COMPOSITE),
        (LevelFacts("CCSD(T)", "aug-cc-pVQZ"), False, g.CC_STANDARD),
        (LevelFacts("CCSD(T)", "cc-pVDZ"), False, g.CC_STANDARD),
        (LevelFacts("UCCSD(T)", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("ROCCSD(T)", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("CCSDT", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("CBS-QB3"), False, g.COMPOSITE_UNVALIDATED),
        (LevelFacts("CCSD(T)-F12", "cc-pVTZ-F12"), False, g.CC_BENCHMARK),
        (LevelFacts("DLPNO-CCSD(T)", "def2-TZVP", "normal"), False, g.CC_STANDARD),
        (LevelFacts("CCSDT(Q)", "cc-pVTZ"), False, g.CC_STANDARD),
        (LevelFacts("CCSDT(Q)-F12", "cc-pVTZ-F12"), False, g.CC_BENCHMARK),
        (LevelFacts("B3LYP", "6-31G(d)"), False, g.DFT),
        (LevelFacts("B3LYP", "6-31G(d)"), True, g.DFT_BAC),
        (LevelFacts("some-new-method"), False, g.UNCLASSIFIED),
        (None, False, g.UNCLASSIFIED),
    ],
)
def test_classify_level(facts, bond, group):
    assert classify_level(facts, bond_correction=bond) == group


def test_every_group_the_classifier_returns_is_a_group_of_the_ordering_vocabulary():
    from tckdb_schemas.selection_ordering import MethodGroup

    assert {m.value for m in MethodGroup} == {
        g.CC_BENCHMARK, g.CC_STANDARD, g.MULTIREFERENCE, g.COMPOSITE, g.COMPOSITE_UNVALIDATED, g.DFT_BAC, g.DFT,
        g.CORRELATED_WAVEFUNCTION, g.SEMIEMPIRICAL, g.UNCLASSIFIED,
    }


@pytest.mark.parametrize(
    ("method", "multiplicity", "t1", "expected"),
    [
        ("CCSD(T)-F12", 1, 0.03, True),
        ("CCSD(T)-F12", 1, 0.0201, True),
        ("CCSD(T)-F12", 1, 0.02, False),
        ("CCSD(T)-F12", 1, 0.01, False),
        ("CCSD(T)-F12", 1, None, False),
        ("CCSD(T)-F12", 2, 0.05, False),
        ("UCCSD(T)", 1, 0.05, False),
        ("MRCI+Q", 1, 0.05, False),
        (None, 1, 0.05, False),
    ],
)
def test_the_closed_shell_t1_predicate(method, multiplicity, t1, expected):
    assert t1_above_closed_shell_threshold(method, multiplicity, t1) is expected
