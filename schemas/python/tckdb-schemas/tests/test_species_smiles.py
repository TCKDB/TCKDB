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
    ("[#0]C", "wildcard_atom", 1),
    ("[#0]", "wildcard_atom", 1),
    ("[#0:1]C", "wildcard_atom", 1),
    ("[#00]C", "wildcard_atom", 1),
    ("[CH65540]", "hydrogen_count_out_of_range", 3),
    ("[CH256]", "hydrogen_count_out_of_range", 3),
    ("[NH260+]", "hydrogen_count_out_of_range", 3),
    ("[C@TH1H65540]", "hydrogen_count_out_of_range", 7),
    ("[Si@OH1H65540]", "hydrogen_count_out_of_range", 8),
    ("[C@TH1H257](F)(Cl)Br", "hydrogen_count_out_of_range", 7),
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
    "[C@SP1](F)(Cl)(Br)I", "[O--]", "[Mg++]", "[C+118]", "[300C]", "[He]", "O=O", "[#6]C", "[#10]", "[CH4]", "[H2]", "[Hg+2]", "[CH99]", "[C@OH30](F)(Cl)(Br)(I)(O)N",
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


@pytest.mark.parametrize("smiles", ["N2_bath", "DOES_NOT_EXIST", "a,b;c"])
def test_label_text_is_refused_as_a_species_but_not_as_a_query(smiles: str) -> None:
    with pytest.raises(CodedValidationError):
        check_species_smiles(smiles)
    assert check_species_smiles(smiles, allow_label=True) == smiles


@pytest.mark.parametrize("smiles", ["CCéé", "C~C", "*C", "C O", "[C+300]", "[CH65540]", "[#0]C"])
def test_label_mode_still_refuses_what_rdkit_misreads(smiles: str) -> None:
    with pytest.raises(CodedValidationError):
        check_species_smiles(smiles, allow_label=True)


def test_atomic_number_zero_allowed_for_queries() -> None:
    assert check_species_smiles("[#0]C", allow_wildcard=True) == "[#0]C"


@pytest.mark.parametrize(
    "smiles",
    ["[" * 200_000, "[" + "\\[" * 100_000, "[" + "+" * 200_000 + "x]", "[C" + ":1" * 100_000 + "]"],
    ids=["unclosed", "nested-unclosed", "sign-run", "class-run"],
)
def test_bracket_scan_is_linear_in_the_input(smiles: str) -> None:
    import time

    started = time.perf_counter()
    try:
        check_species_smiles(smiles, allow_label=True)
    except CodedValidationError:
        pass
    assert time.perf_counter() - started < 2.0


@pytest.mark.parametrize(
    ("smiles", "position"), [("[C+119]", 2), ("[C-119:3]", 2), ("[C" + "+" * 119 + "]", 2), ("[C+-+119]", 4)]
)
def test_charge_is_read_from_the_end_of_the_bracket(smiles: str, position: int) -> None:
    with pytest.raises(CodedValidationError) as excinfo:
        check_species_smiles(smiles)
    assert excinfo.value.context == {"problem": "charge_out_of_range", "position": position}


@pytest.mark.parametrize("smiles", ["[C+118]", "[C:12]", "[NH4+:5]", "[O--]", "[Fe+3]", "[CH3-]"])
def test_written_charges_in_range_pass(smiles: str) -> None:
    assert check_species_smiles(smiles) == smiles


def _pseudo(label: str):
    from tckdb_schemas.fragments.identity import SpeciesEntryIdentityPayload

    return SpeciesEntryIdentityPayload(molecule_kind="pseudo", smiles=label, charge=0, multiplicity=2)


@pytest.mark.parametrize("label", ["LUMP", "CH2(S)", "N2_bath", "C2H5O2", "CO", "a,b;c"])
def test_a_pseudo_label_is_stored_as_sent(label: str) -> None:
    assert _pseudo(label).smiles == label


@pytest.mark.parametrize(
    ("label", "problem"),
    [("a b", "whitespace"), ("CHé", "outside_alphabet"), ("x~y", "outside_alphabet"), ("OH*", "wildcard_atom"), ("[#0]C", "wildcard_atom")],
)
def test_a_pseudo_label_is_refused_where_a_stored_label_could_not_be_found(label: str, problem: str) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as info:
        _pseudo(label)
    assert "species_smiles_invalid" in str(info.value)
    assert problem in str(info.value)
