"""``MRCI+Q``, ``MRCI+Davidson``, ``MRCI(Q)`` and ``MRCI+Q(Davidson)`` are one level of theory; Pople and plain MRCI are not."""

from __future__ import annotations

import pytest
from sqlalchemy import literal, select
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

from app.chemistry.method_names import NAME_ALIASES, method_identity_key
from app.services.calculation_resolution import _level_of_theory_hash, resolve_level_of_theory_ref
from app.services.molpro_parameter_parser import canonical_declared_method
from app.services.scientific_read.lot_identity_filters import method_key_sql

DAVIDSON = ("MRCI+Q", "MRCI+Davidson", "MRCI(Q)", "MRCI+Q(Davidson)", "mrci+q", " Mrci(q)\t")
APART = ("MRCI", "MRCISD", "MRCI+P", "MRCI+Q(Pople)", "MRCI+Pople", "MRCI-F12", "MRCI-F12+Q", "MRCI-F12+Davidson")


def _hash(method: str, **fields) -> str:
    return _level_of_theory_hash(LevelOfTheoryRef(method=method, **fields))


@pytest.mark.parametrize("spelling", DAVIDSON)
def test_every_davidson_spelling_has_the_catalogue_key(spelling):
    assert method_identity_key(spelling) == "mrci+davidson"


@pytest.mark.parametrize("spelling", APART)
def test_pople_plain_mrci_and_f12_spellings_keep_their_own_keys(spelling):
    assert method_identity_key(spelling) == spelling.strip().lower()


def test_the_davidson_spellings_hash_alike_and_apart_from_the_others():
    assert len({_hash(s, basis="aug-cc-pVTZ") for s in DAVIDSON}) == 1
    assert len({_hash(s, basis="aug-cc-pVTZ") for s in (*DAVIDSON[:1], *APART)}) == len(APART) + 1
    assert _hash("MRCI(Q)", basis="aug-cc-pVTZ") != _hash("MRCI(Q)", basis="aug-cc-pVQZ")


def test_the_canonical_spelling_keeps_the_hash_it_always_had():
    assert _hash("MRCI+Davidson", basis="cc-pVTZ") == _hash("mrci+davidson", basis="cc-pvtz")
    assert _hash("MRCI+Q", basis="cc-pVTZ") == _hash("MRCI+Davidson", basis="cc-pVTZ")


@pytest.mark.parametrize("spelling", [*DAVIDSON, *APART])
def test_the_sql_key_agrees_with_python(db_session, spelling):
    assert db_session.scalar(select(method_key_sql(literal(spelling)))) == method_identity_key(spelling)


def test_the_upload_path_resolves_every_davidson_spelling_to_one_row(db_session):
    first = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method="MRCI(Q)", basis="aug-cc-pVTZ"))
    for spelling in DAVIDSON:
        again = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spelling, basis="aug-cc-pVTZ"))
        assert again.id == first.id, spelling
    assert first.method == "MRCI(Q)"  # the first spelling is the one stored and shown


def test_the_upload_path_keeps_pople_and_plain_mrci_apart_from_davidson(db_session):
    davidson = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method="MRCI+Q", basis="cc-pVTZ"))
    ids = {
        spelling: resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spelling, basis="cc-pVTZ")).id
        for spelling in ("MRCI", "MRCI+P", "MRCI+Q(Pople)", "MRCI-F12+Q")
    }
    assert davidson.id not in ids.values()
    assert len(set(ids.values())) == len(ids)


@pytest.mark.parametrize("spelling", DAVIDSON)
def test_the_molpro_reader_compares_every_spelling_as_the_davidson_energy(spelling):
    assert canonical_declared_method(spelling) == "mrci+q"


def test_the_table_lists_exactly_these_mrci_aliases():
    table = {a.alias: a.canonical for a in NAME_ALIASES if a.canonical == "mrci+davidson"}
    assert table == {"mrci+q": "mrci+davidson", "mrci(q)": "mrci+davidson", "mrci+q(davidson)": "mrci+davidson"}
