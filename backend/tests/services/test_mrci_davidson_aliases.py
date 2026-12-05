"""The spellings of MRCI that name one quantity are one level of theory; Pople and other methods are not.

The key groups spellings inside the level-of-theory model. It does not say that two programs print the same number
for one spelling: the program that ran a calculation is on the calculation, not on the level.
"""

from __future__ import annotations

import pytest
from sqlalchemy import literal, select
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

from app.chemistry.method_names import NAME_ALIASES, method_identity_key
from app.services.calculation_resolution import _level_of_theory_hash, resolve_level_of_theory_ref
from app.services.molpro_parameter_parser import canonical_declared_method
from app.services.scientific_read.lot_identity_filters import method_key_sql

#: Canonical key -> the spellings that are that key, as a producer might write them.
GROUPS: dict[str, tuple[str, ...]] = {
    "mrci": ("MRCI", "mrci", " MRCI\t", "MRCISD", "mrcisd"),
    "mrci+davidson": (
        "MRCI+Q",
        "MRCI+Davidson",
        "MRCI(Q)",
        "MRCI+Q(Davidson)",
        "mrci+q",
        " Mrci(q)\t",
        "MRCISD+Q",
        "MRCISD+Davidson",
        "MRCISD(Q)",
        "MRCISD+Q(Davidson)",
        "MRCI + Q",
        "mrci +q",
        "MRCI( Q )",
        "MRCI + Q ( Davidson )",
        "MRCI+ Davidson",
    ),
    "mrci-f12": ("MRCI-F12", "mrci-f12", "MRCI - F12"),
    "mrci-f12+davidson": (
        "MRCI-F12+Q",
        "MRCI-F12+Davidson",
        "MRCI-F12(Q)",
        "MRCI-F12+Q(Davidson)",
        "mrci-f12+q",
        "MRCI-F12 + Q",
        "MRCI - F12 + Davidson",
    ),
}
#: Reader form (``canonical_declared_method``) of each group.
READER_FORM = {"mrci": "mrci", "mrci+davidson": "mrci+q", "mrci-f12": "mrci-f12", "mrci-f12+davidson": "mrci-f12+q"}
#: Names that keep their own key.
APART = ("MRCI+P", "MRCI+Q(Pople)", "MRCI+Pople", "MRCI-F12+P", "MRCISD-F12", "MRCI state average", "MRCIC")
EVERY_SPELLING = [(spelling, key) for key, spellings in GROUPS.items() for spelling in spellings]


def _hash(method: str, **fields) -> str:
    return _level_of_theory_hash(LevelOfTheoryRef(method=method, **fields))


@pytest.mark.parametrize(("spelling", "key"), EVERY_SPELLING)
def test_every_spelling_has_its_groups_key(spelling, key):
    assert method_identity_key(spelling) == key
    assert method_identity_key(key) == key  # idempotent


@pytest.mark.parametrize("spelling", APART)
def test_pople_and_other_names_keep_their_own_keys(spelling):
    assert method_identity_key(spelling) == spelling.strip().lower()


def test_whitespace_is_not_significant_only_in_a_name_that_is_an_mrci_name_without_it():
    assert method_identity_key("MRCI state average") == "mrci state average"
    assert method_identity_key("B3LYP + Q") == "b3lyp + q"
    assert method_identity_key("MR CI") == "mrci"


def test_the_spellings_of_a_group_hash_alike_and_the_groups_apart():
    hashes = {key: {_hash(s, basis="aug-cc-pVTZ") for s in spellings} for key, spellings in GROUPS.items()}
    assert all(len(group) == 1 for group in hashes.values())
    every = [next(iter(group)) for group in hashes.values()] + [_hash(s, basis="aug-cc-pVTZ") for s in APART]
    assert len(set(every)) == len(every)
    assert _hash("MRCI(Q)", basis="aug-cc-pVTZ") != _hash("MRCI(Q)", basis="aug-cc-pVQZ")


def test_the_canonical_spellings_keep_the_hash_they_had():
    assert _hash("MRCI+Davidson", basis="cc-pVTZ") == _hash("mrci+davidson", basis="cc-pvtz")
    assert _hash("MRCI+Q", basis="cc-pVTZ") == _hash("MRCI+Davidson", basis="cc-pVTZ")
    assert _hash("MRCISD", basis="cc-pVTZ") == _hash("MRCI", basis="cc-pVTZ")


@pytest.mark.parametrize("spelling", [s for s, _ in EVERY_SPELLING] + list(APART))
def test_the_sql_key_agrees_with_python(db_session, spelling):
    assert db_session.scalar(select(method_key_sql(literal(spelling)))) == method_identity_key(spelling)


def test_the_upload_path_resolves_every_spelling_of_a_group_to_one_row(db_session):
    for key, spellings in GROUPS.items():
        first = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spellings[1], basis="aug-cc-pVTZ"))
        for spelling in spellings:
            again = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spelling, basis="aug-cc-pVTZ"))
            assert again.id == first.id, (key, spelling)
        assert first.method == spellings[1]  # the first spelling is the one stored and shown


def test_the_upload_path_keeps_the_groups_and_pople_apart(db_session):
    ids = {
        spelling: resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spelling, basis="cc-pVTZ")).id
        for spelling in ("MRCI", "MRCI+Q", "MRCI-F12", "MRCI-F12+Q", *APART)
    }
    assert len(set(ids.values())) == len(ids)


@pytest.mark.parametrize(("spelling", "key"), EVERY_SPELLING)
def test_the_molpro_reader_compares_a_spelling_as_the_form_of_its_group(spelling, key):
    assert canonical_declared_method(spelling) == READER_FORM[key]


@pytest.mark.parametrize("spelling", APART)
def test_the_molpro_reader_leaves_the_other_names_as_their_key(spelling):
    assert canonical_declared_method(spelling) == method_identity_key(spelling)


def test_the_reader_and_the_key_cannot_list_different_spellings():
    """The reader reads the key; it has no spelling table of its own."""
    import inspect

    from app.services import molpro_parameter_parser

    source = inspect.getsource(molpro_parameter_parser.canonical_declared_method)
    assert "method_identity_key(" in source
    assert not hasattr(molpro_parameter_parser, "_MRCI_NAMES")
    assert not hasattr(molpro_parameter_parser, "DAVIDSON_SUFFIXES")


def test_the_table_lists_exactly_these_mrci_aliases():
    table = {a.alias: a.canonical for a in NAME_ALIASES if a.alias.startswith("mrci")}
    expected = {spelling.lower(): key for spelling, key in EVERY_SPELLING if spelling == spelling.strip() and " " not in spelling}
    # the table holds the whitespace-free lower-case spellings that are not their own key
    assert table == {spelling: key for spelling, key in expected.items() if spelling != key}
