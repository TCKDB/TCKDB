"""``f2c8a5d3b7e1`` renames species to their resonance representative and merges what now collides.

Builds the rows the old rule left behind on a disposable database at the previous head, upgrades, and checks that
nothing is deleted, merged rows forward, results and reactions reach the survivor, and a clean database is untouched.
"""

from __future__ import annotations

import pytest
from rdkit import Chem
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import (
    FRAME_REVISION,
    PREVIOUS,
    REVISION,
    _alembic,
    _entry,
    _entry_with_stereo,
    _hash,
    _merge,
    _reaction,
    _seed,
    _species,
    scratch_database,
)


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _value(conn, sql: str, **params):
    return conn.scalar(text(sql), params)


def test_revision_sits_on_the_frame_revision():
    assert script_directory().get_revision(FRAME_REVISION).down_revision == PREVIOUS
    assert script_directory().get_revision(REVISION).down_revision == FRAME_REVISION


def test_measured_pairs_merge_and_reaction_reaches_survivor_results(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        ids = _seed(conn)
        refs = {k: _value(conn, "SELECT public_ref FROM species WHERE id = :i", i=ids[k]) for k in ("enoxy", "acetonyl")}
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]

    with engine.connect() as conn:
        assert _value(conn, "SELECT count(*) FROM species") == 6
        loser = conn.execute(
            text("SELECT merged_into_species_id, public_ref, smiles FROM species WHERE id = :i"), {"i": ids["enoxy"]}
        ).one()
        assert (loser.merged_into_species_id, loser.public_ref, loser.smiles) == (
            ids["acetonyl"], refs["enoxy"], "C=C(C)[O]",
        )
        survivor = conn.execute(
            text("SELECT smiles, merged_into_species_id FROM species WHERE id = :i"), {"i": ids["acetonyl"]}
        ).one()
        assert (survivor.smiles, survivor.merged_into_species_id) == ("[CH2]C(C)=O", None)

        # The second measured pair: the older row already is the representative, so it survives unchanged.
        live = conn.execute(
            text("SELECT id, smiles FROM species WHERE inchi_key = 'IVJRWJRXATUQHM-UHFFFAOYSA-N' AND merged_into_species_id IS NULL")
        ).all()
        assert [(r.id, r.smiles) for r in live] == [(ids["alkyl"], "C[C](C)C=O")]

        # The two entries are one under the surviving species; the oldest stays live and holds the calculation.
        live_entries = conn.execute(
            text("SELECT id FROM species_entry WHERE species_id = :s AND merged_into_species_entry_id IS NULL"),
            {"s": ids["acetonyl"]},
        ).scalars().all()
        assert live_entries == [ids["e_enoxy"]]
        assert _value(conn, "SELECT merged_into_species_entry_id FROM species_entry WHERE id = :i", i=ids["e_acetonyl"]) == ids["e_enoxy"]
        assert _value(conn, "SELECT species_entry_id FROM calculation WHERE id = :i", i=ids["calc"]) == ids["e_enoxy"]
        assert _value(conn, "SELECT species_id FROM species_entry WHERE id = :i", i=ids["e_enoxy"]) == ids["acetonyl"]

        # The reaction drawn with the enoxy product reaches the acetonyl results: both reactions are one now.
        live_reactions = conn.execute(
            text("SELECT id FROM chem_reaction WHERE merged_into_chem_reaction_id IS NULL")
        ).scalars().all()
        assert len(live_reactions) == 1
        survivor_reaction = live_reactions[0]
        products = conn.execute(
            text("SELECT species_id FROM reaction_participant WHERE reaction_id = :r AND role = 'product'"),
            {"r": survivor_reaction},
        ).scalars().all()
        assert products == [ids["acetonyl"]]
        assert _value(conn, "SELECT count(*) FROM reaction_entry WHERE reaction_id = :r", r=survivor_reaction) == 2
        merged = {ids["r_enoxy"], ids["r_acetonyl"]} - {survivor_reaction}
        assert _value(conn, "SELECT merged_into_chem_reaction_id FROM chem_reaction WHERE id = :i", i=merged.pop()) == survivor_reaction
        assert _value(
            conn, "SELECT stoichiometry_hash FROM chem_reaction WHERE id = :i", i=survivor_reaction
        ) == _hash({ids["propyne"]: 1, ids["oh"]: 1}, {ids["acetonyl"]: 1})

        # Kinetics and the TS stay on their reaction entry, which now sits under the surviving reaction; the conformer
        # group of the merged-away entry moves to the surviving entry.
        assert _value(conn, "SELECT reaction_id FROM reaction_entry WHERE id = :i", i=ids["re_enoxy"]) == survivor_reaction
        assert _value(conn, "SELECT reaction_entry_id FROM kinetics WHERE id = :i", i=ids["kinetics"]) == ids["re_enoxy"]
        assert _value(conn, "SELECT reaction_entry_id FROM transition_state WHERE id = :i", i=ids["ts"]) == ids["re_enoxy"]
        assert _value(conn, "SELECT species_entry_id FROM conformer_group WHERE id = :i", i=ids["group"]) == ids["e_enoxy"]


def test_structure_participants_of_a_merged_entry_reach_the_survivor(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        ids = _seed(conn)
        conn.execute(
            text(
                "INSERT INTO reaction_entry_structure_participant (reaction_entry_id, species_entry_id, role, "
                "participant_index) VALUES (:re, :e, CAST('product' AS reaction_role), 1)"
            ),
            {"re": ids["re_acetonyl"], "e": ids["e_acetonyl"]},
        )
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        assert _value(
            conn, "SELECT species_entry_id FROM reaction_entry_structure_participant WHERE reaction_entry_id = :r",
            r=ids["re_acetonyl"],
        ) == ids["e_enoxy"]


def test_entry_that_gains_a_stereo_element_is_read_again_and_a_reupload_finds_it(scratch_db):
    from sqlalchemy.orm import Session

    from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
    from app.services.species_resolution import resolve_species_entry

    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        sid = _species(conn, "CC(=O)[CH]C", "ZZZZZZZZZZZZZZ-UHFFFAOYSA-N", 2)
        eid = _entry(conn, sid, "CC(=O)[CH]C")
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT stereo_descriptor, stereo_resolution::text AS r FROM species_entry WHERE id = :i"), {"i": eid}
        ).one()
        assert (row.stereo_descriptor, row.r) == ("?", "unresolved")
        species = conn.execute(text("SELECT smiles, stereo_kind::text AS k FROM species WHERE id = :i"), {"i": sid}).one()
        assert (species.smiles, species.k) == ("CC=C(C)[O]", "ez_isomer")
    with Session(engine) as session:
        again = resolve_species_entry(
            session, SpeciesEntryIdentityPayload(smiles="CC(=O)[CH]C", charge=0, multiplicity=2)
        )
        assert again.id == eid
        assert session.scalar(text("SELECT count(*) FROM species_entry")) == 1


def test_stored_stereo_letter_on_a_bond_the_stored_form_makes_single_is_kept_on_its_own_drawing(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        sid = _species(conn, "CCC=C[CH]C", "YYYYYYYYYYYYYY-UHFFFAOYSA-N", 2)
        eid = _entry_with_stereo(conn, sid, "CC/C=C/[CH]C", "E")
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT stereo_descriptor, stereo_frame_smiles FROM species_entry WHERE id = :i"), {"i": eid}
        ).one()
        assert row.stereo_descriptor == "E"
        assert row.stereo_frame_smiles == Chem.MolToSmiles(Chem.MolFromSmiles("CCC=C[CH]C"), isomericSmiles=False)


def test_the_data_revision_leaves_the_submitted_drawing_untouched(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        sid = _species(conn, "C=C(C)[O]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        eid = _entry(conn, sid, "C=C(C)[O]")
        conn.execute(text("UPDATE species_entry SET unmapped_smiles = 'C=C(C)[O]' WHERE id = :i"), {"i": eid})
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        assert _value(conn, "SELECT unmapped_smiles FROM species_entry WHERE id = :i", i=eid) == "C=C(C)[O]"


def test_identity_key_is_backfilled_not_null_and_unique_over_live_rows(scratch_db):
    from app.chemistry.identity_key import identity_key_of_smiles

    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        _seed(conn)
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, smiles, identity_inchi_fixedh FROM species")).all()
        assert all(r.identity_inchi_fixedh == identity_key_of_smiles(r.smiles) for r in rows)
        assert conn.execute(
            text("SELECT is_nullable FROM information_schema.columns WHERE table_name='species' AND column_name='identity_inchi_fixedh'")
        ).scalar() == "NO"
        definition = conn.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_identity'")).scalar()
        assert "identity_inchi_fixedh_md5, charge, multiplicity" in definition
        assert "merged_into_species_id IS NULL" in definition
        frame = conn.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_species_entry_species_id'")).scalar()
        assert "stereo_frame_smiles" in frame and "NULLS NOT DISTINCT" in frame


def test_stereo_entries_of_unconnected_drawings_stay_apart_when_their_species_merge(scratch_db):
    # One key at multiplicity 1; each entry's E is read on its own drawing: C2=C3 closed-shell, C3=C4 diradical.
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        closed = _species(conn, "C=CC=CC", "PMJHHCWVYXUKFD-UHFFFAOYSA-N", 1)
        diradical = _species(conn, "[CH2]C=C[CH]C", "XXXXXXXXXXXXXX-UHFFFAOYSA-N", 1)
        e_closed = _entry_with_stereo(conn, closed, "C/C=C/C=C", "E")
        e_diradical = _entry_with_stereo(conn, diradical, "C[CH]/C=C/[CH2]", "E")
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        assert _value(conn, "SELECT merged_into_species_id FROM species WHERE id = :i", i=diradical) == closed
        rows = {
            r.id: r
            for r in conn.execute(
                text(
                    "SELECT id, species_id, stereo_descriptor, stereo_frame_smiles, merged_into_species_entry_id "
                    "FROM species_entry"
                )
            )
        }
        assert rows[e_closed].merged_into_species_entry_id is None
        assert rows[e_diradical].merged_into_species_entry_id is None
        assert rows[e_diradical].species_id == closed
        assert (rows[e_closed].stereo_descriptor, rows[e_closed].stereo_frame_smiles) == ("E", None)
        assert (rows[e_diradical].stereo_descriptor, rows[e_diradical].stereo_frame_smiles) == (
            "E", Chem.MolToSmiles(Chem.MolFromSmiles("C[CH]C=C[CH2]"), isomericSmiles=False),
        )


def test_merges_beyond_the_enumerator_by_key(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        acetone_a = _species(conn, "C[C+](C)O", "AAAAAAAAAAAAAA-UHFFFAOYSA-N", 1, charge=1)
        acetone_b = _species(conn, "CC(C)=[OH+]", "BBBBBBBBBBBBBB-UHFFFAOYSA-N", 1, charge=1)
        ethene = _species(conn, "C=C", "VGGSQFUCUMXWEO-UHFFFAOYSA-N", 1)
        ethylene = _species(conn, "[CH2][CH2]", "VGGSQFUCUMXWEO-UHFFFAOYSA-N", 1)
        triplet = _species(conn, "[CH2][CH2]", "VGGSQFUCUMXWEO-UHFFFAOYSA-N", 3)
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    with engine.connect() as conn:
        live = {
            r.id: r.smiles
            for r in conn.execute(text("SELECT id, smiles FROM species WHERE merged_into_species_id IS NULL"))
        }
        assert sum(1 for s in live.values() if s in ("CC(C)=[OH+]", "C[C+](C)O")) == 1
        assert len([i for i in live if i in (ethene, ethylene)]) == 1
        assert triplet in live
        assert live[acetone_b if acetone_b in live else acetone_a] == "CC(C)=[OH+]"


def test_a_reaction_drawn_with_the_enoxy_form_reaches_results_under_the_acetonyl_species(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        ids = _seed(conn)
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        key = _value(conn, "SELECT identity_inchi_fixedh FROM species WHERE id = :i", i=ids["acetonyl"])
        assert key == identity_key_of_smiles_for("C=C(C)[O]")
        survivor = conn.execute(
            text("SELECT id FROM species WHERE identity_inchi_fixedh = :k AND merged_into_species_id IS NULL"), {"k": key}
        ).scalars().all()
        assert survivor == [ids["acetonyl"]]
        assert _value(conn, "SELECT count(*) FROM calculation c JOIN species_entry e ON e.id = c.species_entry_id WHERE e.species_id = :s", s=survivor[0]) == 1


def identity_key_of_smiles_for(smiles: str) -> str:
    from app.chemistry.identity_key import identity_key_of_smiles

    return identity_key_of_smiles(smiles)


def test_downgrade_drops_the_key_column_on_an_empty_database(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    done = _alembic("downgrade", PREVIOUS, env, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    with engine.connect() as conn:
        assert not _value(
            conn, "SELECT count(*) FROM information_schema.columns WHERE table_name='species' AND column_name='identity_inchi_fixedh'"
        )


def test_non_colliding_non_representative_species_is_renamed(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        sid = _species(conn, "C=C(C)[O]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        assert _value(conn, "SELECT smiles FROM species WHERE id = :i", i=sid) == "[CH2]C(C)=O"
        assert _value(conn, "SELECT merged_into_species_id FROM species WHERE id = :i", i=sid) is None


def test_noop_on_database_without_collisions(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        a = _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        b = _species(conn, "CC=O", "IKHGUXGNUITLKF-UHFFFAOYSA-N", 1)
        _entry(conn, a, "[CH2]C(C)=O")
        _entry(conn, b, "CC=O")
        _reaction(conn, {b: 1}, {a: 1})
    dump = "SELECT (SELECT json_agg(to_jsonb(s) - 'identity_inchi_fixedh' - 'identity_inchi_fixedh_md5' ORDER BY id) FROM species s), (SELECT json_agg(e - 'mol' - 'stereo_frame_smiles' ORDER BY id) FROM (SELECT to_jsonb(x) AS e, id FROM species_entry x) q(e, id)), (SELECT json_agg(r ORDER BY id) FROM chem_reaction r)"
    with engine.connect() as conn:
        before = conn.execute(text(dump)).one()
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        after = conn.execute(text(dump)).one()
    assert before == after


def test_reaction_between_two_drawings_stops_the_migration(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        a = _species(conn, "C=C(C)[O]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        b = _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        _reaction(conn, {a: 1}, {b: 1})
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0
    assert "both sides" in done.stderr


def test_downgrade_refuses_on_a_populated_database(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2, identity_key=True)
    done = _alembic("downgrade", PREVIOUS, env, check=False)
    assert done.returncode != 0
    assert "pg_dump" in done.stderr
    with engine.connect() as conn:
        assert _value(conn, "SELECT version_num FROM alembic_version") == REVISION


def test_downgrade_is_a_noop_on_an_empty_database(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    done = _alembic("downgrade", PREVIOUS, env, check=False)
    assert done.returncode == 0, done.stderr[-2000:]



@pytest.mark.parametrize("merged_table", ["species", "species_entry"])
def test_rows_merged_before_this_revision_stop_it_before_any_change(scratch_db, merged_table):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        survivor = _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        loser = _species(conn, "C=C(C)[O]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        if merged_table == "species":
            stale = _species(conn, "O=C(C)[CH2]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
            _merge(conn, "species", stale, survivor)
        else:
            live = _entry(conn, loser, "C=C(C)[O]")
            _merge(conn, "species_entry", _entry(conn, loser, "C=C(C)[O]", isotope_key="stale"), live)
    dump = (
        "SELECT (SELECT json_agg(to_jsonb(s) ORDER BY id) FROM species s), "
        "(SELECT json_agg(to_jsonb(e) - 'mol' ORDER BY id) FROM species_entry e), "
        "(SELECT json_agg(to_jsonb(a)) FROM alembic_version a)"
    )
    with engine.connect() as conn:
        before = conn.execute(text(dump)).one()
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode != 0
    counts = {"species": (1, 0), "species_entry": (0, 1)}[merged_table]
    assert f"{counts[0]} merged species and {counts[1]} merged species_entry rows" in done.stderr
    assert "species_identity_preflight.py" in done.stderr
    with engine.connect() as conn:
        assert conn.execute(text(dump)).one() == before
        assert _value(conn, "SELECT version_num FROM alembic_version") == PREVIOUS
