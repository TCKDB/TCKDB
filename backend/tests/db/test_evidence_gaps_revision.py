"""The revision adds ``record_review.evidence_gaps``, stamps it on every product row and changes no status.

Each world is built with SQL on a scratch database at the previous revision, then upgraded.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "c4e8a1d6b3f7"
PREVIOUS = "b8d4f2a6c1e3"

_CHECKS = ["ck_record_review_evidence_gaps_known", "ck_record_review_product_has_evidence_gaps"]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _thermo(conn, entry: int, *, target: str | None, reference: str | None = None, nasa: bool = False) -> int:
    thermo = conn.scalar(
        text(
            "INSERT INTO thermo (species_entry_id, scientific_origin, thermodynamic_target_kind, "
            "enthalpy_reference_kind) VALUES (:e, CAST('estimated' AS scientific_origin_kind), "
            "CAST(:t AS thermo_target_kind), CAST(:r AS enthalpy_reference_kind)) RETURNING id"
        ),
        {"e": entry, "t": target, "r": reference},
    )
    if nasa:
        conn.execute(
            text(
                "INSERT INTO thermo_nasa (thermo_id, t_low, t_mid, t_high, a1, a2, a3, a4, a5, a6, a7, "
                "b1, b2, b3, b4, b5, b6, b7) VALUES (:t, 200, 1000, 6000, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 0, 1)"
            ),
            {"t": thermo},
        )
    return thermo


def _review(conn, record_type: str, record_id: int, status: str = "not_reviewed", basis: str | None = None) -> int:
    return conn.scalar(
        text(
            "INSERT INTO record_review (record_type, record_id, status, evidence_basis) VALUES "
            "(CAST(:t AS submission_record_type), :i, CAST(:s AS record_review_status), "
            "CAST(:b AS evidence_basis_kind)) RETURNING id"
        ),
        {"t": record_type, "i": record_id, "s": status, "b": basis},
    )


def _gaps(engine, review: int):
    with engine.connect() as conn:
        return conn.scalar(text("SELECT evidence_gaps FROM record_review WHERE id = :r"), {"r": review})


def _world(engine) -> dict[str, int]:
    with engine.begin() as conn:
        species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
        entry = _entry(conn, species, "CO")
        clean = _thermo(conn, entry, target="equilibrium_ensemble")
        no_target = _thermo(conn, entry, target=None)
        no_reference = _thermo(conn, entry, target="equilibrium_ensemble", nasa=True)
        both = _thermo(conn, entry, target=None, nasa=True)
        stated = _thermo(conn, entry, target="equilibrium_ensemble", reference="formation_298k", nasa=True)
        statmech = conn.scalar(
            text(
                "INSERT INTO statmech (species_entry_id, scientific_origin) "
                "VALUES (:e, CAST('computed' AS scientific_origin_kind)) RETURNING id"
            ),
            {"e": entry},
        )
        return {
            "clean": _review(conn, "thermo", clean, basis="none"),
            "no_target": _review(conn, "thermo", no_target, basis="none"),
            "no_reference": _review(conn, "thermo", no_reference, basis="none"),
            "both": _review(conn, "thermo", both, basis="none"),
            "stated": _review(conn, "thermo", stated, basis="none"),
            "statmech": _review(conn, "statmech", statmech, basis="none"),
            "entry": _review(conn, "species_entry", entry),
        }


def test_the_revision_follows_the_previous_head() -> None:
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_every_product_row_is_stamped_from_its_own_columns_and_no_status_moves(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    world = _world(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE thermo DISABLE TRIGGER trg_guard_thermo_enthalpy_reference"))
        curator = conn.scalar(
            text("INSERT INTO app_user (username, role) VALUES ('curator', CAST('curator' AS app_user_role)) RETURNING id")
        )
        conn.execute(
            text(
                "UPDATE record_review SET status = CAST('approved' AS record_review_status), reviewed_by = :u, "
                "reviewed_at = TIMESTAMP '2026-01-02 03:04:05', "
                "evidence_basis = CAST('calculations_with_outputs' AS evidence_basis_kind) WHERE id = :r"
            ),
            {"r": world["no_target"], "u": curator},
        )

    _alembic("upgrade", REVISION, env)

    assert {name: _gaps(engine, review) for name, review in world.items()} == {
        "clean": [],
        "no_target": ["thermo_target_not_stated"],
        "no_reference": ["thermo_enthalpy_reference_not_stated"],
        "both": ["thermo_target_not_stated", "thermo_enthalpy_reference_not_stated"],
        "stated": [],
        "statmech": [],
        "entry": None,
    }
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT status::text FROM record_review WHERE id = :r"), {"r": world["no_target"]}) == (
            "approved"
        )
        assert conn.scalar(text("SELECT count(*) FROM record_review_event")) == 0


def test_the_checks_refuse_a_missing_list_on_a_product_row_a_list_on_another_and_an_unknown_code(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
        entry = _entry(conn, species, "CO")
        thermo = _thermo(conn, entry, target="equilibrium_ensemble")
        product = conn.scalar(
            text(
                "INSERT INTO record_review (record_type, record_id, status, evidence_basis, evidence_gaps) VALUES "
                "('thermo', :i, 'not_reviewed', 'none', '{}') RETURNING id"
            ),
            {"i": thermo},
        )
        other = _review(conn, "species_entry", entry)
    for review, value in ((product, "NULL"), (other, "'{}'"), (product, "ARRAY['made_up']")):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(f"UPDATE record_review SET evidence_gaps = {value} WHERE id = :r"), {"r": review})


def test_the_revision_goes_down_and_up_again(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    _alembic("downgrade", PREVIOUS, env)
    with engine.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'record_review' AND column_name = 'evidence_gaps'"
                )
            )
            == 0
        )
        assert conn.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE conname = ANY(:n)"), {"n": _CHECKS}
        ) == 0
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        assert conn.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE conname = ANY(:n)"), {"n": _CHECKS}
        ) == 2
