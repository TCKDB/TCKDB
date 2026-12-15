"""The revision adds the barrierless tables with their per-method guards, widens the shared vocabulary, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "153b3e08e506"
PREVIOUS = "b9e2c5a7d314"

_TABLES = ["kinetics_artifact", "kinetics_barrierless_treatment"]
_NEW_TREATMENTS = ["vrc_tst", "variational_tst_scan", "capture"]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _labels(engine, type_name: str) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = :n ORDER BY e.enumsortorder"
                ),
                {"n": type_name},
            ).scalars()
        )


def _tables(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT tablename FROM pg_tables WHERE tablename = ANY(:names) ORDER BY tablename"),
                {"names": _TABLES},
            ).scalars()
        )


def _a_kinetics_record(conn) -> int:
    reaction = conn.scalar(text("INSERT INTO chem_reaction DEFAULT VALUES RETURNING id"))
    entry = conn.scalar(text("INSERT INTO reaction_entry (reaction_id) VALUES (:r) RETURNING id"), {"r": reaction})
    return conn.scalar(
        text(
            "INSERT INTO kinetics (reaction_entry_id, scientific_origin) "
            "VALUES (:e, CAST('computed' AS scientific_origin_kind)) RETURNING id"
        ),
        {"e": entry},
    )


def _a_calculation(conn) -> int:
    species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
    entry = _entry(conn, species, "CO")
    return conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST('freq' AS calc_type), :e) RETURNING id"),
        {"e": entry},
    )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_widens_the_vocabulary_and_downgrade_restores_it(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _tables(engine) == []
    assert _labels(engine, "network_channel_rate_treatment") == [
        "rrkm",
        "variational_tst",
        "phase_space_theory",
        "inverse_laplace_transform",
    ]
    assert "reaction_path_scan" not in _labels(engine, "kinetics_calc_role")

    _alembic("upgrade", REVISION, env)
    assert _tables(engine) == _TABLES
    assert _labels(engine, "network_channel_rate_treatment") == []
    assert set(_NEW_TREATMENTS) <= set(_labels(engine, "rate_treatment"))
    assert {"reaction_path_scan", "reaction_path_point"} <= set(_labels(engine, "kinetics_calc_role"))
    assert _labels(engine, "kinetics_artifact_kind") == [
        "mess_input",
        "vrc_flux",
        "vrc_sampling_template",
        "vrc_tst_input",
        "vrc_dividing_surfaces",
        "vrc_structure_input",
        "vrc_raw_flux",
        "mess_output",
    ]
    assert _labels(engine, "pst_tst_level") == ["ej", "e", "t", "j0"]
    assert _labels(engine, "pst_prefactor_source") == ["computed", "literature", "estimated"]
    assert _labels(engine, "capture_model") == ["langevin", "su_chesnavich", "average_dipole_orientation"]

    _alembic("downgrade", PREVIOUS, env)
    assert _tables(engine) == []
    assert not {"reaction_path_scan", "reaction_path_point"} & set(_labels(engine, "kinetics_calc_role"))
    assert _labels(engine, "pst_tst_level") == []
    assert _labels(engine, "rate_treatment") == []
    assert not set(_NEW_TREATMENTS) & set(_labels(engine, "network_channel_rate_treatment"))

    _alembic("upgrade", REVISION, env)
    assert _tables(engine) == _TABLES


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("dynamical_correction_factor", "0"),
        ("dynamical_correction_factor", "1.2"),
        ("pst_potential_exponent", "6"),
        ("capture_model", "'langevin'"),
        ("sampling_relative_error", "0"),
        ("pst_potential_prefactor_au", "-1"),
        ("fragment_symmetry_number_a", "6"),
        ("facets_sampled", "1"),
        ("path_coordinate_atom_1", "1"),
        ("master_equation_symmetry_factor", "0"),
    ],
    ids=[
        "factor-zero",
        "factor-above-one",
        "pst-field-on-vrc",
        "capture-field-on-vrc",
        "sampling-error-zero",
        "pst-prefactor-negative",
        "one-symmetry-number",
        "one-facet-count",
        "one-coordinate-atom",
        "symmetry-factor-zero",
    ],
)
def test_a_treatment_row_holds_only_the_fields_of_its_method(scratch_db, columns, values):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        transaction = conn.begin()
        kinetics = _a_kinetics_record(conn)
        stated = f"{columns}, kinetics_id, method"
        value_list = f"{values}, :k, CAST('vrc_tst' AS rate_treatment)"
        with pytest.raises(DBAPIError), conn.begin_nested():
            conn.execute(text(f"INSERT INTO kinetics_barrierless_treatment ({stated}) VALUES ({value_list})"), {"k": kinetics})
        transaction.rollback()


def test_a_saddle_point_method_is_not_a_barrierless_treatment(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        transaction = conn.begin()
        kinetics = _a_kinetics_record(conn)
        with pytest.raises(DBAPIError, match="method_is_barrierless"), conn.begin_nested():
            conn.execute(
                text(
                    "INSERT INTO kinetics_barrierless_treatment (kinetics_id, method) "
                    "VALUES (:k, CAST('rrkm' AS rate_treatment))"
                ),
                {"k": kinetics},
            )
        transaction.rollback()


def test_downgrade_is_refused_while_a_treatment_exists(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        kinetics = _a_kinetics_record(conn)
        conn.execute(
            text(
                "INSERT INTO kinetics_barrierless_treatment (kinetics_id, method) "
                "VALUES (:k, CAST('phase_space_theory' AS rate_treatment))"
            ),
            {"k": kinetics},
        )
    refused = _alembic("downgrade", PREVIOUS, env, check=False)
    assert refused.returncode != 0
    assert "barrierless treatment" in refused.stderr
    assert _tables(engine) == _TABLES


def test_a_path_point_link_states_its_ordinal_and_value_and_no_other_link_does(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        transaction = conn.begin()
        kinetics = _a_kinetics_record(conn)
        calculation = _a_calculation(conn)
        for role, ordinal in (("reaction_path_point", "NULL, NULL"), ("reactant_energy", "1, 1.5")):
            with pytest.raises(DBAPIError), conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO kinetics_source_calculation "
                        "(kinetics_id, calculation_id, role, path_ordinal, path_coordinate_angstrom) "
                        f"VALUES (:k, :c, CAST('{role}' AS kinetics_calc_role), {ordinal})"
                    ),
                    {"k": kinetics, "c": calculation},
                )
        transaction.rollback()


def test_downgrade_is_refused_while_a_path_point_link_exists(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        kinetics = _a_kinetics_record(conn)
        conn.execute(
            text(
                "INSERT INTO kinetics_source_calculation "
                "(kinetics_id, calculation_id, role, path_ordinal, path_coordinate_angstrom) "
                "VALUES (:k, :c, CAST('reaction_path_point' AS kinetics_calc_role), 1, 1.5)"
            ),
            {"k": kinetics, "c": _a_calculation(conn)},
        )
    refused = _alembic("downgrade", PREVIOUS, env, check=False)
    assert refused.returncode != 0
    assert "reaction_path_point" in refused.stderr
