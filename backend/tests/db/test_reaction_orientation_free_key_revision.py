"""``c4a8e1f7d2b6`` keys a reaction on its two unordered sides and merges the rows that then share a key.

Each test builds the rows the old key left behind on a disposable database at the previous head, upgrades, and reads
the result with SQL.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "c4a8e1f7d2b6"
PREVIOUS = "d2a6f8c4e1b9"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        engine, env = value
        _alembic("upgrade", PREVIOUS, env)
        yield value


def _old_hash(tag: str) -> str:
    """Any distinct value: the upgrade reads participants, never the stored hash."""
    return hashlib.sha256(tag.encode()).hexdigest()


def _key(payload: str) -> str:
    return hashlib.sha256(payload.encode()).hexdigest()


class World:
    """Rows of the previous schema, written with SQL."""

    def __init__(self, conn) -> None:
        self.conn = conn
        self.species: dict[str, int] = {}
        self.entries: dict[str, int] = {}
        self._count = 0
        for name, smiles, key, multiplicity in (
            ("ch4", "C", "VNWKTOKETHGBQD-UHFFFAOYSA-N", 1),
            ("oh", "[OH]", "TUJKJAMUKRIRHC-UHFFFAOYSA-N", 2),
            ("ch3", "[CH3]", "WCYWZMWISLQXQU-UHFFFAOYSA-N", 2),
            ("h2o", "O", "XLYOFNOQVPJJNP-UHFFFAOYSA-N", 1),
        ):
            self.species[name] = _species(conn, smiles, key, multiplicity, identity_key=True)
            self.entries[name] = _entry(conn, self.species[name], smiles)

    def reaction(
        self,
        reactants: list[str],
        products: list[str],
        *,
        reversible: bool = True,
        family: str | None = None,
        raw: str | None = None,
        created_at: str | None = None,
    ) -> tuple[int, int]:
        """A graph reaction with one entry written in the same orientation; ``(reaction id, entry id)``."""
        self._count += 1
        reaction = self.conn.scalar(
            text(
                "INSERT INTO chem_reaction (reversible, stoichiometry_hash, reaction_family_id, reaction_family_raw, "
                "reaction_family_source_note, created_at) VALUES "
                "(:rev, :h, (SELECT id FROM reaction_family WHERE name = :family), :raw, :note, "
                "COALESCE(CAST(:at AS timestamp), now())) RETURNING id"
            ),
            {
                "rev": reversible,
                "h": _old_hash(f"reaction-{self._count}"),
                "family": family,
                "raw": raw,
                "note": "depositor note" if raw else None,
                "at": created_at,
            },
        )
        entry = self.conn.scalar(text("INSERT INTO reaction_entry (reaction_id) VALUES (:r) RETURNING id"), {"r": reaction})
        for role, names in (("reactant", reactants), ("product", products)):
            for name in sorted(set(names)):
                self.conn.execute(
                    text(
                        "INSERT INTO reaction_participant (reaction_id, species_id, role, stoichiometry) "
                        "VALUES (:r, :s, CAST(:role AS reaction_role), :n)"
                    ),
                    {"r": reaction, "s": self.species[name], "role": role, "n": names.count(name)},
                )
            for index, name in enumerate(names, start=1):
                self.conn.execute(
                    text(
                        "INSERT INTO reaction_entry_structure_participant "
                        "(reaction_entry_id, species_entry_id, role, participant_index) "
                        "VALUES (:e, :se, CAST(:role AS reaction_role), :i)"
                    ),
                    {"e": entry, "se": self.entries[name], "role": role, "i": index},
                )
        return reaction, entry

    def kinetics(self, entry: int, direction: str | None = "forward", reversible: bool | None = None) -> int:
        return self.conn.scalar(
            text(
                "INSERT INTO kinetics (reaction_entry_id, scientific_origin, direction, reversible) VALUES "
                "(:e, CAST('computed' AS scientific_origin_kind), CAST(:d AS kinetics_direction), :rev) RETURNING id"
            ),
            {"e": entry, "d": direction, "rev": reversible},
        )

    def approve(self, kinetics: int) -> None:
        reviewer = self.conn.scalar(
            text("INSERT INTO app_user (username, role) VALUES ('orientation-reviewer', 'curator') RETURNING id")
        )
        self.conn.execute(
            text(
                "INSERT INTO record_review (record_type, record_id, status, reviewed_by, reviewed_at, first_approved_at) "
                "VALUES ('kinetics', :k, 'approved', :u, now(), now())"
            ),
            {"k": kinetics, "u": reviewer},
        )


def _read_by_current_review_code(engine) -> None:
    """Stand in for upgrading with the release before the evidence-gaps revision first.

    The step restamps kinetics evidence through the application of the revision's own time. The application now reads
    ``record_review.evidence_gaps`` and ``gaps_changed_at`` and the barrierless tables, which only later revisions add,
    so a populated database below this revision cannot go straight to head; it takes a release that predates them first.
    """
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE record_review ADD COLUMN evidence_gaps text[]"))
        conn.execute(text("ALTER TABLE record_review ADD COLUMN gaps_changed_at timestamp"))
        # The barrierless tables and path columns of ``153b3e08e506``, which the same application reads.
        conn.execute(
            text(
                "CREATE TABLE kinetics_barrierless_treatment (kinetics_id bigint, method text, "
                "sampling_level_of_theory_id bigint, correction_level_of_theory_id bigint, correction_none boolean, "
                "dynamical_correction_factor double precision, path_coordinate_atom_1 smallint, "
                "pst_potential_prefactor_au double precision, pst_potential_exponent smallint, capture_model text, "
                "capture_polarizability_angstrom3 double precision, capture_dipole_debye double precision, "
                "high_pressure_kinetics_id bigint)"
            )
        )
        conn.execute(text("CREATE TABLE kinetics_artifact (kinetics_id bigint, kind text)"))
        conn.execute(text("ALTER TABLE kinetics_source_calculation ADD COLUMN path_ordinal smallint"))


def _upgrade(env):
    done = _alembic("upgrade", REVISION, env, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return done


def _reactions(conn) -> dict[int, tuple[str, int | None]]:
    """``id -> (stored key, the reaction it was merged into)``."""
    return {
        row.id: (row.stoichiometry_hash, row.merged_into_chem_reaction_id)
        for row in conn.execute(text("SELECT id, stoichiometry_hash, merged_into_chem_reaction_id FROM chem_reaction"))
    }


def _entry_reaction(conn, entry: int) -> int:
    return conn.scalar(text("SELECT reaction_id FROM reaction_entry WHERE id = :e"), {"e": entry})


def _written(conn, entry: int) -> list[tuple[str, int, int]]:
    return [
        tuple(row)
        for row in conn.execute(
            text(
                "SELECT role::text, participant_index, species_entry_id FROM reaction_entry_structure_participant "
                "WHERE reaction_entry_id = :e ORDER BY (role = 'product'), participant_index"
            ),
            {"e": entry},
        )
    ]


def _sides(conn, reaction: int) -> list[tuple[int, int, int]]:
    return [
        tuple(row)
        for row in conn.execute(
            text("SELECT side, species_id, stoichiometry FROM reaction_participant WHERE reaction_id = :r ORDER BY 1, 2"),
            {"r": reaction},
        )
    ]


def test_the_revision_sits_on_the_previous_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_a_mirror_pair_becomes_one_reaction_and_each_entry_keeps_its_written_orientation(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        forward, forward_entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"])
        mirror, mirror_entry = world.reaction(["ch3", "h2o"], ["ch4", "oh"])
        untouched, untouched_entry = world.reaction(["ch4"], ["ch3"])
        rate = world.kinetics(forward_entry)
        mirror_rate = world.kinetics(mirror_entry, "reverse")
        transition_state = conn.scalar(
            text("INSERT INTO transition_state (reaction_entry_id) VALUES (:e) RETURNING id"), {"e": mirror_entry}
        )
        s, e = world.species, world.entries
        refs = dict(conn.execute(text("SELECT id, public_ref FROM chem_reaction")).all())

    _upgrade(env)

    lower, upper = sorted([[s["ch4"], s["oh"]], [s["ch3"], s["h2o"]]])
    key = _key(f'{{"sides":[[[{lower[0]},1],[{lower[1]},1]],[[{upper[0]},1],[{upper[1]},1]]],"v":2}}')
    with engine.connect() as conn:
        assert _reactions(conn) == {
            forward: (key, None),
            mirror: (key, forward),
            untouched: (_key(f'{{"sides":[[[{s["ch4"]},1]],[[{s["ch3"]},1]]],"v":2}}'), None),
        }
        assert dict(conn.execute(text("SELECT id, public_ref FROM chem_reaction")).all()) == refs
        assert [_entry_reaction(conn, entry) for entry in (forward_entry, mirror_entry, untouched_entry)] == [
            forward,
            forward,
            untouched,
        ]
        assert _written(conn, forward_entry) == [
            ("reactant", 1, e["ch4"]),
            ("reactant", 2, e["oh"]),
            ("product", 1, e["ch3"]),
            ("product", 2, e["h2o"]),
        ]
        assert _written(conn, mirror_entry) == [
            ("reactant", 1, e["ch3"]),
            ("reactant", 2, e["h2o"]),
            ("product", 1, e["ch4"]),
            ("product", 2, e["oh"]),
        ]
        # The survivor keeps the sides of its first deposit; the kept row keeps its own.
        assert _sides(conn, forward) == sorted(
            [(1, s["ch4"], 1), (1, s["oh"], 1), (2, s["ch3"], 1), (2, s["h2o"], 1)]
        )
        assert _sides(conn, mirror) == sorted(
            [(1, s["ch3"], 1), (1, s["h2o"], 1), (2, s["ch4"], 1), (2, s["oh"], 1)]
        )
        assert conn.execute(text("SELECT id, direction::text, reversible FROM kinetics ORDER BY id")).all() == [
            (rate, "forward", None),
            (mirror_rate, "reverse", None),
        ]
        # A transition state with no rate moves with its entry.
        assert conn.scalar(
            text(
                "SELECT e.reaction_id FROM transition_state t JOIN reaction_entry e ON e.id = t.reaction_entry_id "
                "WHERE t.id = :t"
            ),
            {"t": transition_state},
        ) == forward
        assert conn.scalar(text("SELECT count(*) FROM accepted_science_repair")) == 0


def test_a_twin_pair_merges_and_only_an_explicit_false_reaches_the_rate(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        reversible, reversible_entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"], reversible=True)
        one_way, one_way_entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"], reversible=False)
        rows = {
            "from_true": world.kinetics(reversible_entry),
            "from_false": world.kinetics(one_way_entry),
            "from_false_no_direction": world.kinetics(one_way_entry, None),
            "from_false_stated_true": world.kinetics(one_way_entry, "forward", True),
        }

    _upgrade(env)

    with engine.connect() as conn:
        stored = _reactions(conn)
        assert stored[reversible][1] is None and stored[one_way][1] == reversible
        assert stored[reversible][0] == stored[one_way][0]
        assert _entry_reaction(conn, one_way_entry) == reversible
        values = dict(conn.execute(text("SELECT id, reversible FROM kinetics")).all())
        assert {name: values[kinetics] for name, kinetics in rows.items()} == {
            "from_true": None,
            "from_false": False,
            "from_false_no_direction": False,
            "from_false_stated_true": True,
        }
        assert conn.scalar(
            text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'chem_reaction' AND column_name = 'reversible'")
        ) == 0


def test_a_group_of_four_forwards_to_the_oldest_in_one_hop(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        # Inserted newest first: the survivor is the oldest row, not the lowest id.
        newest, _ = world.reaction(["ch3", "h2o"], ["ch4", "oh"], reversible=False, created_at="2026-04-01")
        third, _ = world.reaction(["ch3", "h2o"], ["ch4", "oh"], reversible=True, created_at="2026-03-01")
        second, _ = world.reaction(["ch4", "oh"], ["ch3", "h2o"], reversible=False, created_at="2026-02-01")
        oldest, _ = world.reaction(["ch4", "oh"], ["ch3", "h2o"], reversible=True, created_at="2026-01-01")

    done = _upgrade(env)

    with engine.connect() as conn:
        stored = _reactions(conn)
        assert {reaction: merged for reaction, (_, merged) in stored.items()} == {
            oldest: None,
            second: oldest,
            third: oldest,
            newest: oldest,
        }
        assert len({key for key, _ in stored.values()}) == 1
        assert conn.scalars(text("SELECT DISTINCT reaction_id FROM reaction_entry")).all() == [oldest]
    assert "reactions_merged=3" in done.stdout


def test_a_degenerate_reaction_is_one_row_with_two_equal_sides(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        first, first_entry = world.reaction(["ch3", "ch4"], ["ch4", "ch3"], reversible=True)
        twin, twin_entry = world.reaction(["ch3", "ch4"], ["ch4", "ch3"], reversible=False)
        doubled, _ = world.reaction(["ch3", "ch3"], ["ch3", "ch3"])
        s = world.species

    _upgrade(env)

    low, high = sorted([s["ch3"], s["ch4"]])
    with engine.connect() as conn:
        assert _reactions(conn) == {
            first: (_key(f'{{"sides":[[[{low},1],[{high},1]],[[{low},1],[{high},1]]],"v":2}}'), None),
            twin: (_key(f'{{"sides":[[[{low},1],[{high},1]],[[{low},1],[{high},1]]],"v":2}}'), first),
            doubled: (_key(f'{{"sides":[[[{s["ch3"]},2]],[[{s["ch3"]},2]]],"v":2}}'), None),
        }
        assert _sides(conn, doubled) == [(1, s["ch3"], 2), (2, s["ch3"], 2)]
        assert [_entry_reaction(conn, entry) for entry in (first_entry, twin_entry)] == [first, first]


def test_an_approved_rate_is_marked_one_way_through_a_declared_repair_and_stays_approved(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        _, entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"], reversible=False)
        _, mirror_entry = world.reaction(["ch3", "h2o"], ["ch4", "oh"], reversible=True)
        approved = world.kinetics(entry)
        mirror_rate = world.kinetics(mirror_entry)
        world.approve(approved)
        conn.execute(
            text("INSERT INTO record_review (record_type, record_id) VALUES ('kinetics', :k)"), {"k": mirror_rate}
        )
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(text("UPDATE kinetics SET reversible = false WHERE id = :i"), {"i": approved})

    _read_by_current_review_code(engine)
    _upgrade(env)

    with engine.connect() as conn:
        assert conn.execute(text("SELECT id, reversible FROM kinetics ORDER BY id")).all() == [
            (approved, False),
            (mirror_rate, None),
        ]
        assert conn.execute(
            text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair")
        ).all() == [("kinetics", ["reversible"], REVISION)]
        assert conn.execute(
            text("SELECT record_id, changed_columns, before_json, after_json FROM accepted_science_repair_change")
        ).all() == [(approved, ["reversible"], {"reversible": None}, {"reversible": False})]
        # Both rates sit under the merged reaction, so both are derived again; neither status moves.
        assert conn.execute(
            text("SELECT record_id, status::text, evidence_basis::text FROM record_review ORDER BY record_id")
        ).all() == [(approved, "approved", "none"), (mirror_rate, "not_reviewed", "none")]
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(text("UPDATE kinetics SET reversible = true WHERE id = :i"), {"i": approved})


def _entry_families(conn) -> list[tuple]:
    return conn.execute(
        text(
            "SELECT e.id, e.reaction_id, f.name, e.reaction_family_raw, e.reaction_family_source_note "
            "FROM reaction_entry e LEFT JOIN reaction_family f ON f.id = e.reaction_family_id ORDER BY e.id"
        )
    ).all()


def test_a_mirror_pair_under_two_families_merges_and_each_entry_keeps_its_own(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        kept, addition = world.reaction(["ch4", "oh"], ["ch3", "h2o"], family="R_Addition_MultipleBond")
        merged, scission = world.reaction(["ch3", "h2o"], ["ch4", "oh"], family="H_Abstraction")

    done = _upgrade(env)

    with engine.connect() as conn:
        assert _reactions(conn)[merged][1] == kept
        assert _entry_families(conn) == [
            (addition, kept, "R_Addition_MultipleBond", None, None),
            (scission, kept, "H_Abstraction", None, None),
        ]
        columns = set(
            conn.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'chem_reaction'"))
        )
        assert not {"reaction_family_id", "reaction_family_raw", "reaction_family_source_note"} & columns
    assert "reaction_entries_given_family=2" in done.stdout


def test_a_group_of_four_keeps_four_families_and_an_entry_with_none_gets_none(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        first, bare = world.reaction(["ch4", "oh"], ["ch3", "h2o"], created_at="2026-01-01")
        _, seeded = world.reaction(["ch3", "h2o"], ["ch4", "oh"], family="H_Abstraction", created_at="2026-02-01")
        _, other = world.reaction(
            ["ch4", "oh"], ["ch3", "h2o"], reversible=False, family="Disproportionation", created_at="2026-03-01"
        )
        _, raw = world.reaction(["ch3", "h2o"], ["ch4", "oh"], raw="my own family", created_at="2026-04-01")
        # A reaction that merges with nothing keeps its family on its one entry too.
        alone, lone = world.reaction(["ch4"], ["ch4"], family="Intra_Disproportionation", created_at="2026-05-01")

    done = _upgrade(env)

    with engine.connect() as conn:
        assert _entry_families(conn) == [
            (bare, first, None, None, None),
            (seeded, first, "H_Abstraction", None, None),
            (other, first, "Disproportionation", None, None),
            (raw, first, None, "my own family", "depositor note"),
            (lone, alone, "Intra_Disproportionation", None, None),
        ]
    assert "reactions_merged=3" in done.stdout
    assert "reaction_entries_given_family=4" in done.stdout


def test_each_condition_the_step_may_not_decide_stops_the_upgrade_with_a_list(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        _, entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"])
        mirror, _ = world.reaction(["ch3", "h2o"], ["ch4", "oh"])
        net = world.kinetics(entry, "net")
        net_ref = conn.scalar(text("SELECT public_ref FROM kinetics WHERE id = :k"), {"k": net})
        mirror_ref = conn.scalar(text("SELECT public_ref FROM chem_reaction WHERE id = :r"), {"r": mirror})

    def stops(message: str, *refs: str) -> None:
        stopped = _alembic("upgrade", REVISION, env, check=False)
        assert stopped.returncode != 0
        assert message in stopped.stderr, stopped.stderr[-2000:]
        assert all(ref in stopped.stderr for ref in refs)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS

    stops("kinetics records of direction net", net_ref)
    with engine.begin() as conn:
        conn.execute(text("UPDATE kinetics SET direction = 'forward' WHERE id = :k"), {"k": net})
        # A reaction already merged into the row this step would merge away.
        earlier = conn.scalar(
            text(
                "INSERT INTO chem_reaction (reversible, stoichiometry_hash, merged_into_chem_reaction_id) "
                "VALUES (true, :h, :m) RETURNING id"
            ),
            {"h": _old_hash("earlier"), "m": mirror},
        )
    stops("a merge is one hop", mirror_ref)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM chem_reaction WHERE id = :i"), {"i": earlier})
        unkeyed = conn.execute(
            text("INSERT INTO chem_reaction (reversible) VALUES (true) RETURNING id, public_ref")
        ).one()
    stops("live reactions with no key or no participant", unkeyed.public_ref)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM chem_reaction WHERE id = :i"), {"i": unkeyed.id})
        kept = _species(conn, "[CH3]", "WCYWZMWISLQXQU-UHFFFAOYSA-M", 2, charge=-1, identity_key=True)
        conn.execute(
            text("UPDATE species SET merged_into_species_id = :s WHERE id = :l"),
            {"s": kept, "l": world.species["oh"]},
        )
    stops("a participant that is a merged-away species", mirror_ref)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE species DISABLE TRIGGER USER"))
        conn.execute(text("UPDATE species SET merged_into_species_id = NULL WHERE id = :l"), {"l": world.species["oh"]})
        conn.execute(text("ALTER TABLE species ENABLE TRIGGER USER"))

    _upgrade(env)


def test_a_net_determination_stops_the_upgrade_and_is_listed_by_its_ref(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        _, entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"])
        tool = conn.scalar(text("INSERT INTO workflow_tool (name) VALUES ('orientation-tool') RETURNING id"))
        release = conn.scalar(
            text("INSERT INTO workflow_tool_release (workflow_tool_id, version) VALUES (:t, '1') RETURNING id"), {"t": tool}
        )
        for key, direction in (("a", "net"), ("b", "forward"), ("c", "net")):
            conn.execute(
                text(
                    "INSERT INTO kinetics_determination (reaction_entry_id, direction, target_kind, "
                    "workflow_tool_release_id, determination_key, identity_hash, public_ref) VALUES "
                    "(:e, CAST(:d AS kinetics_direction), 'whole_reaction', :w, :k, :h, :ref)"
                ),
                {"e": entry, "d": direction, "w": release, "k": key, "h": _key(key), "ref": "kdet_" + key * 26},
            )

    stopped = _alembic("upgrade", REVISION, env, check=False)

    assert stopped.returncode != 0
    assert (
        "kinetics determinations of direction net, which is no longer a direction: "
        "kdet_aaaaaaaaaaaaaaaaaaaaaaaaaa, kdet_cccccccccccccccccccccccccc"
    ) in stopped.stderr, stopped.stderr[-2000:]
    assert "kdet_bbbbbbbbbbbbbbbbbbbbbbbbbb" not in stopped.stderr
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
        assert conn.scalar(text("SELECT count(*) FROM chem_reaction WHERE merged_into_chem_reaction_id IS NOT NULL")) == 0


def test_both_rows_of_a_pair_with_approved_kinetics_merge_and_both_rates_stay_approved(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        kept, kept_entry = world.reaction(["ch4", "oh"], ["ch3", "h2o"], created_at="2026-01-01")
        merged, merged_entry = world.reaction(["ch3", "h2o"], ["ch4", "oh"], created_at="2026-02-01")
        kept_rate = world.kinetics(kept_entry, "forward", True)
        merged_rate = world.kinetics(merged_entry, "reverse", True)
        reviewer = conn.scalar(
            text("INSERT INTO app_user (username, role) VALUES ('orientation-reviewer', 'curator') RETURNING id")
        )
        for rate in (kept_rate, merged_rate):
            conn.execute(
                text(
                    "INSERT INTO record_review (record_type, record_id, status, reviewed_by, reviewed_at, "
                    "first_approved_at) VALUES ('kinetics', :k, 'approved', :u, now(), now())"
                ),
                {"k": rate, "u": reviewer},
            )
        refs = dict(conn.execute(text("SELECT id, public_ref FROM chem_reaction")).all())
        written = {entry: _written(conn, entry) for entry in (kept_entry, merged_entry)}

    _read_by_current_review_code(engine)
    done = _upgrade(env)

    with engine.connect() as conn:
        stored = _reactions(conn)
        assert stored[kept][1] is None and stored[merged][1] == kept
        assert _entry_reaction(conn, kept_entry) == _entry_reaction(conn, merged_entry) == kept
        assert {entry: _written(conn, entry) for entry in written} == written
        assert conn.execute(
            text("SELECT id, reaction_entry_id, direction::text, reversible FROM kinetics ORDER BY id")
        ).all() == [(kept_rate, kept_entry, "forward", True), (merged_rate, merged_entry, "reverse", True)]
        assert conn.execute(text("SELECT record_id, status::text FROM record_review ORDER BY record_id")).all() == [
            (kept_rate, "approved"),
            (merged_rate, "approved"),
        ]
        # Neither rate's own columns change, so no repair is declared.
        assert conn.scalar(text("SELECT count(*) FROM accepted_science_repair")) == 0
        # The merged row keeps its ref and names the row that now stands for it.
        assert dict(conn.execute(text("SELECT id, public_ref FROM chem_reaction")).all()) == refs
        assert conn.execute(
            text(
                "SELECT s.public_ref FROM chem_reaction l JOIN chem_reaction s ON s.id = l.merged_into_chem_reaction_id "
                "WHERE l.public_ref = :ref"
            ),
            {"ref": refs[merged]},
        ).scalar_one() == refs[kept]
    assert f"merged(merged_ref, into_ref)=[('{refs[merged]}', '{refs[kept]}')]" in done.stdout


def test_running_the_merge_again_changes_nothing(scratch_db):
    from sqlalchemy.orm import Session

    from app.services.reaction_identity_migration import merge_reaction_identity

    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        world.reaction(["ch4", "oh"], ["ch3", "h2o"])
        world.reaction(["ch3", "h2o"], ["ch4", "oh"])
        world.reaction(["ch4"], ["ch4"])
    _upgrade(env)

    def snapshot(conn):
        return (
            conn.execute(
                text("SELECT id, stoichiometry_hash, merged_into_chem_reaction_id, public_ref FROM chem_reaction ORDER BY id")
            ).all(),
            conn.execute(text("SELECT id, reaction_id FROM reaction_entry ORDER BY id")).all(),
            conn.execute(text("SELECT reaction_id, species_id, side, stoichiometry FROM reaction_participant ORDER BY 1, 2, 3")).all(),
        )

    with engine.connect() as conn:
        before = snapshot(conn)
    with Session(engine) as session:
        report = merge_reaction_identity(session)
        session.commit()
    assert (report.reactions_examined, report.reactions_rekeyed, report.reactions_merged) == (2, 0, 0)
    assert (report.reaction_entries_moved, report.reaction_entries_given_family, report.merged_refs) == (0, 0, [])
    with engine.connect() as conn:
        assert snapshot(conn) == before


def test_stored_twin_warnings_are_kept_and_counted(scratch_db):
    """``deposit_warning`` is append-only, so the rows of the removed code stay; the report line counts them."""
    engine, env = scratch_db
    with engine.begin() as conn:
        world = World(conn)
        reaction, _ = world.reaction(["ch4", "oh"], ["ch3", "h2o"])
        for tag in ("one", "two"):
            conn.execute(
                text(
                    "INSERT INTO deposit_warning (record_type, record_id, code, field, message, content_hash, check_version) "
                    "VALUES ('reaction', :r, 'reaction_reversible_twin', 'reversible', 'twin', :h, 1)"
                ),
                {"r": reaction, "h": _key(tag)},
            )
        conn.execute(
            text(
                "INSERT INTO deposit_warning (record_type, record_id, code, field, message, content_hash, check_version) "
                "VALUES ('reaction', :r, 'another_code', 'x', 'other', :h, 1)"
            ),
            {"r": reaction, "h": _key("three")},
        )

    done = _upgrade(env)

    assert "reversible_twin_warnings_kept=2" in done.stdout
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM deposit_warning WHERE code = 'reaction_reversible_twin'")) == 2
        assert conn.scalar(text("SELECT count(*) FROM deposit_warning")) == 3
    with engine.connect() as conn, pytest.raises(Exception, match="append-only"):
        conn.execute(text("DELETE FROM deposit_warning WHERE code = 'reaction_reversible_twin'"))


def test_downgrade_is_refused_once_reactions_exist(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        World(conn).reaction(["ch4", "oh"], ["ch3", "h2o"])
    _upgrade(env)

    refused = _alembic("downgrade", PREVIOUS, env, check=False)

    assert refused.returncode != 0
    assert f"{REVISION} cannot be downgraded" in refused.stderr
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == REVISION


def _shape(conn) -> dict[str, object]:
    return {
        "participant_columns": conn.scalars(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'reaction_participant' "
                "ORDER BY column_name"
            )
        ).all(),
        "participant_key": conn.scalar(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'pk_reaction_participant'")
        ),
        "reaction_reversible": conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'chem_reaction' AND column_name = 'reversible'"
            )
        ),
        "directions": conn.scalars(
            text(
                "SELECT enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'kinetics_direction' ORDER BY e.enumsortorder"
            )
        ).all(),
        "live_key": conn.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_chem_reaction_stoichiometry_hash'")
        ),
    }


def test_an_empty_database_upgrades_downgrades_and_upgrades_again(scratch_db):
    engine, env = scratch_db
    with engine.connect() as conn:
        before = _shape(conn)
    assert before["participant_columns"] == ["reaction_id", "role", "species_id", "stoichiometry"]
    assert before["directions"] == ["forward", "reverse", "net"]

    _upgrade(env)

    with engine.connect() as conn:
        after = _shape(conn)
        assert conn.scalar(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_reaction_participant_side_1_or_2'")
        ) == "CHECK ((side = ANY (ARRAY[1, 2])))"
    assert after == {
        "participant_columns": ["reaction_id", "side", "species_id", "stoichiometry"],
        "participant_key": "PRIMARY KEY (reaction_id, species_id, side)",
        "reaction_reversible": 0,
        "directions": ["forward", "reverse"],
        "live_key": before["live_key"],
    }

    _alembic("downgrade", PREVIOUS, env)
    with engine.connect() as conn:
        assert _shape(conn) == before
    _upgrade(env)
    with engine.connect() as conn:
        assert _shape(conn) == after


def test_the_frozen_key_is_the_key_the_application_writes():
    import hashlib

    from app.services.reaction_identity_migration import reaction_key
    from app.services.reaction_resolution import reaction_stoichiometry_hash

    for a, b in (({1: 1, 2: 1}, {3: 1}), ({7: 2}, {9: 1}), ({4: 1}, {4: 1})):
        assert reaction_key(a, b) == reaction_stoichiometry_hash(a, b) == reaction_stoichiometry_hash(b, a)
    literal = hashlib.sha256(b'{"sides":[[[1,1],[2,1]],[[3,1]]],"v":2}').hexdigest()
    assert reaction_key({1: 1, 2: 1}, {3: 1}) == literal
