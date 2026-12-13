"""The typed-formula parser behind every ``formula=`` filter.

Pure: no database. Each accepted notation must come out as the Hill string the
archive stores; each refusal must carry a stable reason and position and never
repeat what was typed.
"""

from __future__ import annotations

import pytest
from rdkit import Chem
from rdkit.Chem import rdMolDescriptors
from tckdb_schemas.coded_error import CodedValidationError

from app.chemistry.formula_query import parse_formula_query

ACCEPTED = [
    # Already Hill.
    ("CH4", "CH4"),
    ("CH4O", "CH4O"),
    ("H4N2", "H4N2"),
    ("C2H5", "C2H5"),
    ("H2", "H2"),
    ("H2O", "H2O"),
    # Any element order.
    ("N2H4", "H4N2"),
    ("H4C", "CH4"),
    ("OH", "HO"),
    ("HO", "HO"),
    ("OC", "CO"),
    ("HCl", "HCl"),
    ("ClH", "HCl"),
    ("Ca(OH)2", "H2CaO2"),
    ("AlH3", "H3Al"),
    ("BrH", "HBr"),
    # Condensed groups are summed.
    ("CH3OH", "CH4O"),
    ("HOCH3", "CH4O"),
    ("CH3CH2OH", "C2H6O"),
    ("CH3COOH", "C2H4O2"),
    # Explicit 1s.
    ("C1H4", "CH4"),
    ("C1H4O1", "CH4O"),
    # Surrounding whitespace.
    (" CH4 ", "CH4"),
    ("\tH2O\n", "H2O"),
    # Parenthesised groups, multiplied.
    ("(CH3)2CO", "C3H6O"),
    ("((CH3)2C)2O", "C6H12O"),
    ("(CH3)1", "CH3"),
    ("Fe2(SO4)3", "Fe2O12S3"),
    # Element symbols are case-sensitive: Co is cobalt, CO is carbon monoxide.
    ("Co", "Co"),
    ("CO", "CO"),
    ("CoO", "CoO"),
    ("NaCl", "ClNa"),
    ("HF", "HF"),
    ("Hf", "Hf"),
    # Charge, written last, as it is stored.
    ("CH3+", "CH3+"),
    ("HO-", "HO-"),
    ("NH4+", "H4N+"),
    ("NH4+1", "H4N+"),
    ("SO4-2", "O4S-2"),
    ("Fe+3", "Fe+3"),
    ("(CH3)2NH2+", "C2H8N+"),
]


@pytest.mark.parametrize(("typed", "hill"), ACCEPTED)
def test_each_notation_parses_to_the_hill_formula(typed, hill):
    assert parse_formula_query(typed) == hill


@pytest.mark.parametrize(("typed", "hill"), ACCEPTED)
def test_parsing_is_idempotent(typed, hill):
    assert parse_formula_query(parse_formula_query(typed)) == hill


def test_cobalt_and_carbon_monoxide_are_different_formulas():
    assert parse_formula_query("Co") != parse_formula_query("CO")


def test_a_neutral_formula_does_not_match_the_cation():
    assert parse_formula_query("CH3") == "CH3"
    assert parse_formula_query("CH3+") == "CH3+"


# (typed, reason, position, symbol)
REFUSED = [
    ("", "empty", 0, None),
    ("   ", "empty", 0, None),
    ("ch4", "lowercase_symbol", 0, None),
    ("cH4", "lowercase_symbol", 0, None),
    ("Ch4", "lowercase_symbol", 1, None),
    ("CH4o", "lowercase_symbol", 3, None),
    ("Xx4", "unknown_element", 0, "Xx"),
    ("CH4X", "unknown_element", 3, "X"),
    ("Qz", "unknown_element", 0, "Qz"),
    ("D2O", "isotope_symbol", 0, None),
    ("CH3T", "isotope_symbol", 3, None),
    ("C H4", "unexpected_character", 1, None),
    ("CH3 OH", "unexpected_character", 3, None),
    ("C.O", "unexpected_character", 1, None),
    ("[CH4]", "unexpected_character", 0, None),
    ("CH4*", "unexpected_character", 3, None),
    ("2H2O", "unexpected_character", 0, None),
    ("Cé", "unexpected_character", 1, None),
    ("C(H4", "unbalanced_parenthesis", 1, None),
    ("(CH3", "unbalanced_parenthesis", 0, None),
    ("CH4)", "unbalanced_parenthesis", 3, None),
    ("()", "empty_group", 1, None),
    ("C()H4", "empty_group", 2, None),
    ("C0H4", "zero_count", 1, None),
    ("C01H4", "zero_count", 1, None),
    ("(CH3)0", "zero_count", 5, None),
    ("CH4+0", "invalid_charge", 3, None),
    ("CH4++", "invalid_charge", 3, None),
    ("CH4+-", "invalid_charge", 3, None),
    ("CH4+H", "invalid_charge", 3, None),
    ("CH4+01", "invalid_charge", 3, None),
    ("(CH3+)2", "invalid_charge", 4, None),
    ("+", "empty", 0, None),
]


@pytest.mark.parametrize(("typed", "reason", "position", "symbol"), REFUSED)
def test_each_refusal_names_a_reason_and_a_position(typed, reason, position, symbol):
    with pytest.raises(CodedValidationError) as caught:
        parse_formula_query(typed)

    error = caught.value
    assert error.code == "invalid_formula"
    assert error.context["reason"] == reason
    assert error.context["position"] == position
    if symbol is None:
        assert "symbol" not in error.context
    else:
        assert error.context["symbol"] == symbol


@pytest.mark.parametrize("sentinel", ["Zz9SENTINEL", "ch4_SENTINEL_q", "C(SENTINEL"])
def test_a_refusal_never_repeats_the_typed_text(sentinel):
    with pytest.raises(CodedValidationError) as caught:
        parse_formula_query(sentinel)

    error = caught.value
    assert "SENTINEL" not in str(error)
    assert "SENTINEL" not in error.detail
    assert "SENTINEL" not in repr(error.context)


def test_a_refusal_message_states_the_problem_and_an_example():
    with pytest.raises(CodedValidationError) as caught:
        parse_formula_query("ch4")

    assert "capital" in caught.value.detail
    assert "Co" in caught.value.detail


def test_deeply_nested_multipliers_do_not_recurse():
    typed = "(" * 120 + "C" + ")2" * 120
    assert parse_formula_query(typed) == "C" + str(2**120)


def test_a_symbol_is_always_a_real_element():
    for symbol in ("H", "He", "Li", "Og", "Cn", "Rg"):
        assert parse_formula_query(symbol) == symbol


SMILES = [
    "C",
    "CC",
    "CCO",
    "CC(C)=O",
    "O",
    "OO",
    "[OH]",
    "[CH3]",
    "[CH3+]",
    "[NH4+]",
    "[OH-]",
    "[O-]S(=O)(=O)[O-]",
    "NN",
    "N#N",
    "[C-]#[O+]",
    "[Co]",
    "[H][H]",
    "[H]",
    "ClCl",
    "Cl",
    "[Na+]",
    "[Cl-]",
    "FC(F)(F)F",
    "c1ccccc1",
    "C=C",
    "C#C",
    "CS(C)=O",
    "O=C=O",
    "[Fe+3]",
    "[Ca]([H])[H]",
    "[AlH3]",
    "[NaH]",
    "Br",
    "F",
    "B",
    "[Na]O",
    "B(F)(F)F",
    "C[Si](C)(C)C",
    "[Ar]",
    "C.O",
    "CC#N",
    "[C-]#N",
    "OS(=O)(=O)O",
    "C1CC1",
    "O=[N+][O-]",
    "[2H]O[2H]",
    "[Zn+2]",
]


@pytest.mark.parametrize("smiles", SMILES)
def test_the_stored_formula_round_trips_through_the_parser(smiles):
    """What the archive serves as ``formula`` is accepted back unchanged."""
    stored = rdMolDescriptors.CalcMolFormula(Chem.MolFromSmiles(smiles))
    assert parse_formula_query(stored) == stored
