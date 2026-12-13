"""The catalogue's standard names for a stored method and basis spelling (``catalogue_names``)."""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.services.scientific_read.catalogue_names import catalogue_names


@pytest.mark.parametrize(
    ("stored", "name"),
    [
        ("wb97xd", "ωB97X-D"),
        ("wB97X-D", "ωB97X-D"),
        ("wb97xd3", "ωB97X-D3"),
        ("MRCI+Davidson", "MRCI+Q"),
        ("dlpno-ccsd(t)-f12", "DLPNO-CCSD(T)-F12"),
        ("b3lyp-d3bj", None),  # a dispersion folded into the spelling: no single entry names the whole
        ("d3bj", None),  # a dispersion correction is not a method
        ("made-up-method", None),
    ],
)
def test_a_method_spelling_resolves_to_its_catalogue_short_name(db_session, stored, name):
    assert catalogue_names(db_session).method_name(stored) == name


@pytest.mark.parametrize(
    ("stored", "name"),
    [
        ("def2tzvp", "def2-TZVP"),
        ("def2-TZVP", "def2-TZVP"),
        ("cc-pvtz-f12", "cc-pVTZ-F12"),
        ("6-31g*", "6-31G(d)"),
        ("aug-cc-pvtz-f12", None),
        (None, None),
        ("", None),
    ],
)
def test_a_basis_spelling_resolves_to_its_catalogue_short_name(db_session, stored, name):
    assert catalogue_names(db_session).basis_name(stored) == name


def test_the_lookup_is_loaded_once_per_session(db_session):
    statements: list[str] = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    first = catalogue_names(db_session)
    event.listen(db_session.get_bind(), "before_cursor_execute", record)
    try:
        second = catalogue_names(db_session)
        assert second.method_name("wb97xd") == "ωB97X-D"
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", record)
    assert second is first
    assert statements == []
