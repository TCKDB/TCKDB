"""``b7e4d1a9c3f6`` re-reads entry stereo against the stored drawing and its partial double bonds, then drops the frame."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.db._migration_chain import current_head, script_directory
from tests.db._resonance_seed import REVISION as IDENTITY_REVISION
from tests.db._resonance_seed import _alembic, _entry_with_stereo, _species, scratch_database
from tests.services._union_stereo_geometries import xyz_of

REVISION = "b7e4d1a9c3f6"
SMILES = "C[CH]C=CC"
TORSIONS = [(0, 1, 2, 3), (1, 2, 3, 4)]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _geometry(conn, calculation: int, xyz: str, role: str) -> None:
    geometry = conn.scalar(
        text("INSERT INTO geometry (natoms, geom_hash, xyz_text) VALUES (:n, :h, :x) RETURNING id"),
        {"n": int(xyz.splitlines()[0]), "h": hashlib.sha256(xyz.encode()).hexdigest(), "x": xyz},
    )
    conn.execute(
        text(
            "INSERT INTO calculation_output_geometry (calculation_id, geometry_id, output_order, role) "
            "VALUES (:c, :g, 1, CAST(:r AS calculation_geometry_role))"
        ),
        {"c": calculation, "g": geometry, "r": role},
    )


def _calculation(conn, entry: int, kind: str) -> int:
    return conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST(:k AS calc_type), :e) RETURNING id"),
        {"k": kind, "e": entry},
    )


def _seed_entry(conn, descriptor="E", mol="C/C=C/[CH]C"):
    species = _species(conn, SMILES, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
    return species, _entry_with_stereo(conn, species, mol, descriptor)


def _ref(conn, entry: int) -> str:
    return conn.scalar(text("SELECT public_ref FROM species_entry WHERE id = :i"), {"i": entry})


def test_revision_sits_on_the_identity_key_revision_and_is_the_head():
    assert script_directory().get_revision(REVISION).down_revision == IDENTITY_REVISION
    assert current_head() == REVISION


def test_plan_lists_changed_entries_and_ignores_scan_irc_and_path_geometries(scratch_db):
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn)
        final = _calculation(conn, entry, "opt")
        _geometry(conn, final, xyz_of(SMILES, [(TORSIONS[0], 180.0), (TORSIONS[1], 180.0)]), "final")
        for kind, role, angles in (
            ("scan", "scan_point", (0.0, 0.0)),
            ("irc", "irc_forward", (0.0, 180.0)),
            ("path_search", "path_search_point", (180.0, 0.0)),
        ):
            other = _calculation(conn, entry, kind)
            _geometry(conn, other, xyz_of(SMILES, list(zip(TORSIONS, angles, strict=True))), role)
        for kind, role, angles in (
            ("opt", "scan_point", (0.0, 0.0)),
            ("freq", "irc_forward", (0.0, 180.0)),
            ("opt", "path_search_point", (180.0, 0.0)),
        ):
            other = _calculation(conn, entry, kind)
            _geometry(conn, other, xyz_of(SMILES, list(zip(TORSIONS, angles, strict=True)), seed=11), role)
    with Session(engine) as session:
        plan = plan_union_stereo(session)
    assert plan.stops == []
    assert [(c.id, c.old_descriptor, c.descriptor) for c in plan.changes] == [(entry, "E", "E,E")]


def test_upgrade_stops_with_a_list_on_contradicting_conformers(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn, descriptor=None, mol=SMILES)
        for angles in ((180.0, 180.0), (180.0, 0.0)):
            calculation = _calculation(conn, entry, "opt")
            _geometry(conn, calculation, xyz_of(SMILES, list(zip(TORSIONS, angles, strict=True))), "final")
        ref = _ref(conn, entry)
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0 and ref in done.stderr
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM information_schema.columns WHERE column_name = 'stereo_frame_smiles'")) == 1


def test_upgrade_stops_on_entries_that_would_share_a_key(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        species, first = _seed_entry(conn, descriptor="E", mol="C/C=C/[CH]C")
        second = conn.scalar(
            text(
                "INSERT INTO species_entry (species_id, mol, stereo_descriptor, stereo_resolution, stereo_frame_smiles) "
                "VALUES (:sp, mol_from_smiles(CAST('C[CH]/C=C/C' AS cstring)), 'E', CAST('resolved' AS stereo_resolution), "
                "'C=C[CH]CC') RETURNING id"
            ),
            {"sp": species},
        )
        refs = [_ref(conn, first), _ref(conn, second)]
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0
    assert all(ref in done.stderr for ref in refs)


def test_upgrade_stops_on_entries_that_differ_only_by_a_frame(scratch_db):
    """No union element is involved: the species' resonance set adds none, yet dropping the frame merges the keys."""
    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        species = _species(conn, "CC=CC", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 1, identity_key=True)
        first = _entry_with_stereo(conn, species, "C/C=C/C", "E")
        second = conn.scalar(
            text(
                "INSERT INTO species_entry (species_id, mol, stereo_descriptor, stereo_resolution, stereo_frame_smiles) "
                "VALUES (:sp, mol_from_smiles(CAST('C/C=C/C' AS cstring)), 'E', CAST('resolved' AS stereo_resolution), "
                "'CC=CC') RETURNING id"
            ),
            {"sp": species},
        )
        refs = [_ref(conn, first), _ref(conn, second)]
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0
    assert all(ref in done.stderr for ref in refs)
    assert "UniqueViolation" not in done.stderr


def test_upgrade_rewrites_descriptors_and_drops_the_frame_column(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn)
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT stereo_descriptor FROM species_entry WHERE id = :i"), {"i": entry}) == "E,?"
        assert conn.scalar(text("SELECT count(*) FROM information_schema.columns WHERE column_name = 'stereo_frame_smiles'")) == 0
        key = conn.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_entry_species_id'"))
        assert "stereo_frame_smiles" not in key and "NULLS NOT DISTINCT" in key and "merged_into_species_entry_id IS NULL" in key


def test_downgrade_restores_the_column_and_the_key_and_refuses_partial_bond_tokens(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    _alembic("upgrade", REVISION, env)
    done = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        key = conn.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_entry_species_id'"))
        assert "stereo_frame_smiles" in key
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn, descriptor="E,E", mol="C/C=C/[CH]C")
        ref = _ref(conn, entry)
    refused = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert refused.returncode != 0 and ref in refused.stderr


def test_entry_geometries_reads_only_final_and_initial(scratch_db):
    from app.services.identity_merge import _entry_geometries

    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn)
        kept = xyz_of(SMILES, [(TORSIONS[0], 180.0), (TORSIONS[1], 180.0)])
        _geometry(conn, _calculation(conn, entry, "opt"), kept, "final")
        for seed, (kind, role) in enumerate((("scan", "scan_point"), ("irc", "irc_reverse"), ("path_search", "path_search_point")), 5):
            _geometry(conn, _calculation(conn, entry, kind), xyz_of(SMILES, [(TORSIONS[0], 0.0)], seed=seed), role)
        # the role alone excludes these: the calculation is an ordinary opt or freq
        for seed, (kind, role) in enumerate((("opt", "scan_point"), ("freq", "irc_forward"), ("opt", "path_search_point")), 9):
            _geometry(conn, _calculation(conn, entry, kind), xyz_of(SMILES, [(TORSIONS[0], 0.0)], seed=seed), role)
    with Session(engine) as session:
        assert [xyz for xyz, _isotopes in _entry_geometries(session, entry)] == [kept]


def test_plan_stops_on_a_species_whose_stereo_kind_would_change(scratch_db):
    """A drawing with no element of its own whose resonance set has one: achiral becomes ez_isomer."""
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
    _alembic("upgrade", IDENTITY_REVISION, env)
    with engine.begin() as conn:
        smiles = "C[CH]c1ccccc1C"
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        _entry_with_stereo(conn, species, smiles, None)
        ref = conn.scalar(text("SELECT public_ref FROM species WHERE id = :i"), {"i": species})
    with Session(engine) as session:
        plan = plan_union_stereo(session)
    assert any(ref in stop and "achiral to ez_isomer" in stop for stop in plan.stops), plan.stops
