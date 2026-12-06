"""A thermo row with an enthalpy and no enthalpy reference is stored; the database holds no rule about it."""

from uuid import uuid4

from sqlalchemy import text

from tests.services.scientific_read._factories import make_species, make_species_entry, next_inchi_key


def _entry(db_session, tag: str):
    return make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key(tag)))


def _insert(db_session, entry, *, h298: float | None = -74.5, reference: str | None = None) -> int:
    return db_session.scalar(
        text(
            "INSERT INTO thermo (public_ref, species_entry_id, scientific_origin, h298_kj_mol, enthalpy_reference_kind) "
            "VALUES (:ref, :entry, 'computed', :h, CAST(:r AS enthalpy_reference_kind)) RETURNING id"
        ),
        {"entry": entry.id, "ref": "th_" + uuid4().hex[:26], "h": h298, "r": reference},
    )


def _row(db_session, thermo_id: int) -> tuple:
    return tuple(
        db_session.execute(
            text("SELECT note, h298_kj_mol, enthalpy_reference_kind FROM thermo WHERE id = :id"), {"id": thermo_id}
        ).one()
    )


def test_the_guard_trigger_and_its_function_do_not_exist(db_session):
    assert db_session.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_guard_thermo_enthalpy_reference'")) == 0
    assert db_session.scalar(text("SELECT count(*) FROM pg_proc WHERE proname = 'tckdb_guard_thermo_enthalpy_reference'")) == 0


def test_insert_with_scalar_and_no_declaration_is_stored(db_session):
    thermo_id = _insert(db_session, _entry(db_session, "ENTHINS"))

    assert _row(db_session, thermo_id) == (None, -74.5, None)


def test_update_that_sets_scalar_without_declaration_is_stored(db_session):
    thermo_id = _insert(db_session, _entry(db_session, "ENTHUPDNODECL"), h298=None)

    db_session.execute(text("UPDATE thermo SET h298_kj_mol = 10 WHERE id = :id"), {"id": thermo_id})

    assert _row(db_session, thermo_id) == (None, 10.0, None)


def test_update_to_unrelated_column_on_an_undeclared_row_succeeds(db_session):
    thermo_id = _insert(db_session, _entry(db_session, "ENTHLEGACY"))

    db_session.execute(text("UPDATE thermo SET note = 'reviewed by curator' WHERE id = :id"), {"id": thermo_id})

    assert _row(db_session, thermo_id) == ("reviewed by curator", -74.5, None)


def test_update_adding_a_declaration_to_an_undeclared_row_succeeds(db_session):
    thermo_id = _insert(db_session, _entry(db_session, "ENTHDECL"))

    db_session.execute(
        text("UPDATE thermo SET enthalpy_reference_kind = 'formation_298k' WHERE id = :id"), {"id": thermo_id}
    )

    assert _row(db_session, thermo_id) == (None, -74.5, "formation_298k")
