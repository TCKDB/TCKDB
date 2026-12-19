"""``b7e4d1a9c3f6`` re-reads entry stereo against the stored drawing and its partial double bonds, then drops the frame."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import REVISION as IDENTITY_REVISION
from tests.db._resonance_seed import _alembic, _entry_with_stereo, _species
from tests.services._union_stereo_geometries import xyz_of

REVISION = "b7e4d1a9c3f6"
SMILES = "C[CH]C=CC"
TORSIONS = [(0, 1, 2, 3), (1, 2, 3, 4)]


def _drop_database(admin, name: str) -> None:
    with admin.connect() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"), {"n": name})
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))


@pytest.fixture(scope="module")
def identity_template():
    """One database migrated to the identity-key revision, copied for each test.

    Every test starts from an empty database at that revision, and migrating
    one from nothing costs seconds each time; a copy is a file copy.
    """
    from conftest import _database_url, _db_env, scratch_database_name

    name = scratch_database_name("union_stereo_template")
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        _alembic("upgrade", IDENTITY_REVISION, _db_env(name))
        engine = create_engine(_database_url(name))
        try:
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT version_num FROM alembic_version")) == IDENTITY_REVISION
        finally:
            engine.dispose()
        yield name
    finally:
        _drop_database(admin, name)
        admin.dispose()


@pytest.fixture
def scratch_db(identity_template):
    """``(engine, env)`` of a fresh database already at the identity-key revision."""
    from conftest import _database_url, _db_env, scratch_database_name

    name = scratch_database_name("union_stereo")
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{identity_template}"'))
    engine = create_engine(_database_url(name), pool_pre_ping=True)
    try:
        yield engine, _db_env(name)
    finally:
        engine.dispose()
        _drop_database(admin, name)
        admin.dispose()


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


def test_revision_sits_on_the_identity_key_revision():
    assert script_directory().get_revision(REVISION).down_revision == IDENTITY_REVISION


def test_plan_lists_changed_entries_and_ignores_scan_irc_and_path_geometries(scratch_db):
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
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
    with engine.begin() as conn:
        species, first = _seed_entry(conn, descriptor="E", mol="C/C=C/[CH]C")
        second = conn.scalar(
            text(
                "INSERT INTO species_entry (species_id, mol, stereo_descriptor, stereo_resolution, stereo_frame_smiles) "
                "VALUES (:sp, mol_from_smiles(CAST('C[CH]/C=C/C' AS cstring)), 'E', CAST('resolved' AS stereo_resolution), "
                "'CC=C[CH]C') RETURNING id"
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
    with engine.begin() as conn:
        _species_id, entry = _seed_entry(conn)
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT stereo_descriptor FROM species_entry WHERE id = :i"), {"i": entry}) == "E,?"
        assert conn.scalar(text("SELECT count(*) FROM information_schema.columns WHERE column_name = 'stereo_frame_smiles'")) == 0
        key = conn.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_entry_species_id'"))
        assert "stereo_frame_smiles" not in key and "NULLS NOT DISTINCT" in key and "merged_into_species_entry_id IS NULL" in key


def test_downgrade_restores_the_column_and_the_key_on_a_database_without_stereo(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    done = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        key = conn.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_entry_species_id'"))
        assert "stereo_frame_smiles" in key


@pytest.mark.parametrize(
    ("smiles", "mol", "descriptor", "multiplicity"),
    [(SMILES, "C/C=C/[CH]C", "E,E", 2), ("CC=CC", "C/C=C/C", "E", 1)],
    ids=["partial_bond", "no_partial_bond"],
)
def test_downgrade_refuses_while_an_entry_carries_stereo(scratch_db, smiles, mol, descriptor, multiplicity):
    """Dropped frames and rewritten descriptors are not recorded, so no stored descriptor is known to read as before."""
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", multiplicity, identity_key=True)
        ref = _ref(conn, _entry_with_stereo(conn, species, mol, descriptor))
    refused = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert refused.returncode != 0 and ref in refused.stderr and "dump" in refused.stderr


def test_downgrade_refuses_while_a_species_kind_follows_the_union_frame(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        species = _species(conn, "C[CH]c1ccccc1C", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        conn.execute(text("UPDATE species SET stereo_kind = CAST('ez_isomer' AS stereo_kind) WHERE id = :i"), {"i": species})
        ref = conn.scalar(text("SELECT public_ref FROM species WHERE id = :i"), {"i": species})
    refused = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert refused.returncode != 0 and ref in refused.stderr and "dump" in refused.stderr


def test_entry_geometries_reads_only_final_and_initial(scratch_db):
    from app.services.identity_merge import _entry_geometries

    engine, env = scratch_db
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


def test_a_species_whose_derived_stereo_kind_changes_is_listed_and_rewritten(scratch_db):
    """A drawing with no element of its own whose resonance set has one: achiral becomes ez_isomer."""
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
    with engine.begin() as conn:
        smiles = "C[CH]c1ccccc1C"
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        _entry_with_stereo(conn, species, smiles, None)
        ref = conn.scalar(text("SELECT public_ref FROM species WHERE id = :i"), {"i": species})
    with Session(engine) as session:
        plan = plan_union_stereo(session)
    assert plan.stops == []
    assert [(k.public_ref, k.old_kind, k.kind) for k in plan.kind_changes] == [(ref, "achiral", "ez_isomer")]
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    assert "species_kinds_changed=1" in done.stdout
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT stereo_kind::text FROM species WHERE id = :i"), {"i": species}) == "ez_isomer"


def test_a_declared_stereo_kind_is_left_alone(scratch_db):
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
    with engine.begin() as conn:
        species = _species(conn, "C[CH]c1ccccc1C", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        conn.execute(text("UPDATE species SET stereo_kind = CAST('unspecified' AS stereo_kind) WHERE id = :i"), {"i": species})
    with Session(engine) as session:
        assert plan_union_stereo(session).kind_changes == []


RING_ENTRIES = [
    # (species drawing, stored drawing of the entry, descriptor on origin/main, descriptor now, kind on main, kind now)
    ("CC1[CH]C=CC1C", "C[C@@H]1[CH]C=C[C@@H]1C", "S,S", "R,R", "diastereomer", "diastereomer"),
    ("CC(O)C1[CH]C=CC=C1", "C[C@@H](O)C1[CH]C=CC=C1", "R,?", "R", "diastereomer", "enantiomer"),
]


@pytest.mark.parametrize(("smiles", "mol", "old", "new", "old_kind", "kind"), RING_ENTRIES, ids=[r[0] for r in RING_ENTRIES])
def test_upgrade_reads_again_an_entry_with_no_partial_bond(scratch_db, smiles, mol, old, new, old_kind, kind):
    """A ring centre a resonance symmetry turns over or exchanges changes its descriptor though no bond is partial."""
    engine, env = scratch_db
    with engine.begin() as conn:
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        conn.execute(text("UPDATE species SET stereo_kind = CAST(:k AS stereo_kind) WHERE id = :i"), {"k": old_kind, "i": species})
        entry = _entry_with_stereo(conn, species, mol, old)
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT stereo_descriptor FROM species_entry WHERE id = :i"), {"i": entry}) == new
        assert conn.scalar(text("SELECT stereo_kind::text FROM species WHERE id = :i"), {"i": species}) == kind


def test_upgrade_stops_on_a_letter_its_marks_and_geometries_cannot_give_again(scratch_db):
    """A label-only letter is not in the stored drawing: the re-read would lose it, so the step stops with the ref."""
    engine, env = scratch_db
    with engine.begin() as conn:
        species = _species(conn, "CC(O)CC", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 1, identity_key=True)
        ref = _ref(conn, _entry_with_stereo(conn, species, "CC(O)CC", "R"))
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0 and ref in done.stderr


@pytest.mark.parametrize(
    ("smiles", "mol", "descriptor"),
    [
        # The ring centre the resonance symmetry turns over is no element now: its letter would go.
        ("OC1[CH]C=CC=C1", "O[C@H]1[CH]C=CC=C1", "R"),
        # A label-only letter on a centre that stays: the '?' element goes, the letter would read '?'.
        ("CC(O)C1[CH]C=CC=C1", "CC(O)C1[CH]C=CC=C1", "R,?"),
    ],
    ids=["element_dropped", "label_only_letter"],
)
def test_upgrade_stops_on_a_letter_lost_element_by_element(scratch_db, smiles, mol, descriptor):
    from app.services.union_stereo_migration import plan_union_stereo

    engine, env = scratch_db
    with engine.begin() as conn:
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        ref = _ref(conn, _entry_with_stereo(conn, species, mol, descriptor))
    with Session(engine) as session:
        plan = plan_union_stereo(session)
    assert plan.changes == [] and len(plan.stops) == 1 and ref in plan.stops[0] and "'R'" in plan.stops[0]
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0 and ref in done.stderr


@pytest.mark.parametrize(
    ("smiles", "mol", "frame", "descriptor"),
    [
        ("CC=C[CH]C=CC", "C[CH]/C=C/C=C/C", "C[CH]C=CC=CC", "E,E"),
        ("CC=C[CH]C=CC=CC", "C/C=C\\[CH]/C=C/C=C/C", None, "Z,E,E"),
    ],
    ids=["heptadienyl", "nonatrienyl"],
)
def test_upgrade_keeps_letters_the_orbit_minimum_moves_to_a_symmetric_element(scratch_db, smiles, mol, frame, descriptor):
    """The re-read is the orbit minimum, so a kept letter may sit on the symmetry image of the element it was read on."""
    engine, env = scratch_db
    with engine.begin() as conn:
        species = _species(conn, smiles, "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        conn.execute(
            text(
                "INSERT INTO species_entry (species_id, mol, stereo_descriptor, stereo_resolution, stereo_frame_smiles) "
                "VALUES (:sp, mol_from_smiles(CAST(:m AS cstring)), :d, CAST('resolved' AS stereo_resolution), :f)"
            ),
            {"sp": species, "m": mol, "d": descriptor, "f": frame},
        )
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]


def test_downgrade_refuses_while_an_entry_of_a_stereo_species_has_no_descriptor(scratch_db):
    """A '?' the re-read cleared cannot be told apart from an entry that never had one."""
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        species = _species(conn, "OC1[CH]C=CC=C1", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2, identity_key=True)
        conn.execute(text("UPDATE species SET stereo_kind = CAST('enantiomer' AS stereo_kind) WHERE id = :i"), {"i": species})
        entry = conn.scalar(
            text("INSERT INTO species_entry (species_id, mol) VALUES (:sp, mol_from_smiles(CAST('OC1[CH]C=CC=C1' AS cstring))) RETURNING id"),
            {"sp": species},
        )
        ref = _ref(conn, entry)
    refused = _alembic("downgrade", IDENTITY_REVISION, env, check=False)
    assert refused.returncode != 0 and ref in refused.stderr and "dump" in refused.stderr
