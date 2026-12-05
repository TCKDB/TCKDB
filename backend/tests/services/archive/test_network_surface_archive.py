"""A network's ``surface_key`` is written to the archive and restored as it was."""

from __future__ import annotations

import io

from sqlalchemy import text

from app.services.archive import restore_archive, write_archive
from tests.services.archive.test_archive import _empty_archive_tables
from tests.services.scientific_read._factories import make_network

KEYS = {"with key": "H4N2.q0", "charged": "C2H5.q-1", "no key": None}
SELECT = "SELECT name, public_ref, surface_key FROM network ORDER BY name"


def test_surface_key_survives_an_archive_round_trip(db_session) -> None:
    for name, key in KEYS.items():
        make_network(db_session, name=name, surface_key=key)
    before = [tuple(row) for row in db_session.execute(text(SELECT))]
    assert [row[2] for row in before] == [KEYS[row[0]] for row in before]

    archive = io.BytesIO()
    write_archive(db_session, archive)
    _empty_archive_tables(db_session)
    assert db_session.scalar(text("SELECT count(*) FROM network")) == 0
    restore_archive(db_session, io.BytesIO(archive.getvalue()))
    db_session.expunge_all()

    assert [tuple(row) for row in db_session.execute(text(SELECT))] == before
    again = io.BytesIO()
    write_archive(db_session, again)
    assert again.getvalue() == archive.getvalue()
