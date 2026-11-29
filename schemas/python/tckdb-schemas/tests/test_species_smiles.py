"""``check_species_smiles``: a species SMILES RDKit would silently truncate or wrap is refused."""

from __future__ import annotations

import pytest

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.species_smiles import SPECIES_SMILES_INVALID, check_species_smiles

REFUSED = [
    ("CCéé", "outside_alphabet", 2),
    ("Cé", "outside_alphabet", 1),
    ("CC\x00", "outside_alphabet", 2),
    ("CC​", "outside_alphabet", 2),
    ("CC﻿", "outside_alphabet", 2),
    ("C−C", "outside_alphabet", 1),
    ("C~C", "outside_alphabet", 1),
    ("CC O", "whitespace", 2),
    ("CC\tO", "whitespace", 2),
    ("C\nC", "whitespace", 1),
    ("CC O", "whitespace", 2),
    ("*C", "wildcard_atom", 0),
    ("[*]C", "wildcard_atom", 1),
    ("[2*]C", "wildcard_atom", 2),
    ("[*:1]C", "wildcard_atom", 1),
    ("*", "wildcard_atom", 0),
    ("[70000C]", "isotope_out_of_range", 1),
    ("[65549C]", "isotope_out_of_range", 1),
    ("[1000C]", "isotope_out_of_range", 1),
    ("[C+300]", "charge_out_of_range", 2),
    ("[C+256]", "charge_out_of_range", 2),
    ("[C-129]", "charge_out_of_range", 2),
    ("[C+119]", "charge_out_of_range", 2),
]

ACCEPTED = [
    "[2H]C", "[13CH4]", "[235U]", "[NH4+]", "[O-][N+](=O)C", "[Fe+3]", "[U+92]", "[H+]", "[H]",
    "C[C@H](O)F", "[C@@H](F)(Cl)Br", "F/C=C/F", "C/C=C\\C", "[NH3]->[Cu]", "C<-[NH3]", "c1ccccc1",
    "c1cc[nH]c1", "C#C", "C$C", "C1CC%10CC1%10", "[CH3:1]C", "[Na+].[Cl-]", "[C@TH1H](F)(Cl)Br",
    "[C@SP1](F)(Cl)(Br)I", "[O--]", "[Mg++]", "[C+118]", "[300C]", "[He]", "O=O",
]


@pytest.mark.parametrize(("smiles", "problem", "position"), REFUSED)
def test_refused(smiles: str, problem: str, position: int) -> None:
    with pytest.raises(CodedValidationError) as info:
        check_species_smiles(smiles)
    assert info.value.code == SPECIES_SMILES_INVALID == "species_smiles_invalid"
    assert info.value.context == {"problem": problem, "position": position}
    assert smiles not in str(info.value)


@pytest.mark.parametrize("smiles", ACCEPTED)
def test_accepted(smiles: str) -> None:
    assert check_species_smiles(smiles) == smiles


@pytest.mark.parametrize("smiles", ["*C", "[*:1]C", "[2*]C"])
def test_wildcard_allowed_for_queries(smiles: str) -> None:
    assert check_species_smiles(smiles, allow_wildcard=True) == smiles


def test_whitespace_still_refused_for_queries() -> None:
    with pytest.raises(CodedValidationError):
        check_species_smiles("* C", allow_wildcard=True)
