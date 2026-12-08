"""``merge_mrci_levels`` over every spelling group, accepted science of every table, and the stops it reports.

Helpers are those of ``test_mrci_level_merge``: each level is stored under the hash its spelling had, or under the
group's hash when the spelling is its own key.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.chemistry.method_names import method_identity_key
from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from app.db.models.statmech import Statmech
from tests.scripts.test_merge_duplicate_levels_of_theory import _approve, _calc
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_frequency_scale_factor,
    make_kinetics,
    make_reaction_entry,
)
from tests.services.test_mrci_level_merge import REVISION, _entry, _key_hash, _legacy_hash, _lot, _run

make_kinetics = bare_factory(make_kinetics)

#: Spellings of one group; the first of each is its own key, so it holds the group's hash.
_GROUPS = {
    "mrci": ("MRCI", "MRCISD"),
    "mrci+davidson": ("MRCI+Davidson", "MRCISD+Q", "MRCISD(Q)", "MRCISD+Q(Davidson)", "MRCI + Q", "MRCI( Q )", "MRCI+Q"),
    "mrci-f12": ("MRCI-F12", "MRCI - F12"),
    "mrci-f12+davidson": ("MRCI-F12+Davidson", "MRCI-F12+Q", "MRCI-F12(Q)", "MRCI-F12+Q(Davidson)", "MRCI-F12 + Q"),
}


@pytest.mark.parametrize("key", sorted(_GROUPS))
def test_every_spelling_of_a_group_is_merged_into_the_level_that_holds_its_hash(db_session, key):
    holder, *others = [_lot(db_session, spelling, "cc-pvtz") for spelling in _GROUPS[key]]

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    pairs = set(db_session.execute(select(LevelOfTheoryMerge.merged_lot_id, LevelOfTheoryMerge.into_lot_id)).all())
    assert pairs == {(level.id, holder.id) for level in others}
    assert db_session.get(LevelOfTheory, holder.id).lot_hash == _key_hash(key, "cc-pvtz")


def test_a_plain_mrcisd_level_is_merged_into_the_plain_mrci_level_with_its_calculation(db_session):
    mrci = _lot(db_session, "MRCI", "cc-pvtz")
    mrcisd = _lot(db_session, "MRCISD", "cc-pvtz")
    calc = _calc(db_session, mrcisd)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert db_session.scalar(select(LevelOfTheoryMerge.into_lot_id).where(LevelOfTheoryMerge.merged_lot_id == mrcisd.id)) == mrci.id
    assert db_session.get(Calculation, calc.id).lot_id == mrci.id


def test_an_f12_davidson_level_is_not_merged_with_the_level_that_is_not_f12(db_session):
    plain = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    f12 = _lot(db_session, "MRCI-F12+Q", "cc-pvtz")

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge)) == 0
    assert db_session.get(LevelOfTheory, f12.id).lot_hash == _key_hash("MRCI-F12+Davidson", "cc-pvtz")
    assert db_session.get(LevelOfTheory, f12.id).lot_hash != db_session.get(LevelOfTheory, plain.id).lot_hash


@pytest.mark.parametrize(
    "fields",
    [{"dispersion": "d3bj"}, {"solvent": "water", "solvent_model": "smd"}],
    ids=["dispersion", "solvent"],
)
def test_levels_that_differ_in_dispersion_or_solvent_are_not_merged(db_session, fields):
    bare = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    other = _lot(db_session, "MRCI+Q", "cc-pvtz", **fields)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert report.merges == []
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge)) == 0
    assert db_session.get(LevelOfTheory, bare.id).lot_hash != db_session.get(LevelOfTheory, other.id).lot_hash
    assert db_session.get(LevelOfTheory, other.id).lot_hash == _key_hash("MRCI+Davidson", "cc-pvtz", **fields)


def test_a_spelling_with_whitespace_is_read_by_the_sql_filter_as_the_python_key_reads_it(db_session):
    spelled = _lot(db_session, " MRCI + Q ( Davidson ) ", "cc-pvtz")

    report = _run(db_session)

    assert report.examined == 1
    assert method_identity_key(spelled.method) == "mrci+davidson"


# ---------------------------------------------------------------------------
# Accepted science of every table that moves
# ---------------------------------------------------------------------------


def test_accepted_statmech_and_kinetics_move_under_a_declared_repair(db_session):
    holder = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    statmech = Statmech(species_entry_id=_entry(db_session).id, scientific_origin="computed")
    statmech.energy_level_of_theory_id = spelled.id
    db_session.add(statmech)
    db_session.flush()
    _approve(db_session, statmech, SubmissionRecordType.statmech)
    reactant, product = _entry(db_session), _entry(db_session)
    reaction = make_chem_reaction(db_session, reactants=[reactant.species], products=[product.species])
    kinetics = make_kinetics(
        db_session,
        reaction_entry=make_reaction_entry(
            db_session, reaction=reaction, reactant_entries=[reactant], product_entries=[product]
        ),
    )
    kinetics.energy_level_of_theory_id = spelled.id
    db_session.flush()
    _approve(db_session, kinetics, SubmissionRecordType.kinetics)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert sorted(report.repaired) == ["kinetics", "statmech"]
    repairs = db_session.execute(
        text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair ORDER BY target_table")
    ).all()
    assert repairs == [
        ("kinetics", ["energy_level_of_theory_id"], REVISION),
        ("statmech", ["energy_level_of_theory_id"], REVISION),
    ]
    assert db_session.get(Statmech, statmech.id).energy_level_of_theory_id == holder.id
    assert db_session.get(Kinetics, kinetics.id).energy_level_of_theory_id == holder.id


def test_a_failed_group_does_not_keep_its_repair_declaration_for_the_next_group(db_session):
    """Group one declares a repair and then stops; group two needs the repair declared again."""
    holder = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    stuck = _calc(db_session, spelled, approved=True)
    make_frequency_scale_factor(db_session, lot=holder, value=0.97)
    make_frequency_scale_factor(db_session, lot=spelled, value=0.97)
    second_holder = _lot(db_session, "MRCI+Davidson", "cc-pvqz")
    second = _lot(db_session, "MRCI+Q", "cc-pvqz")
    moved = _calc(db_session, second, approved=True)

    report = _run(db_session)
    db_session.expire_all()

    assert len(report.problems) == 1 and holder.public_ref in report.problems[0]
    assert db_session.get(Calculation, stuck.id).lot_id == spelled.id
    assert db_session.get(Calculation, moved.id).lot_id == second_holder.id
    assert report.repaired == ["calculation"]
    assert db_session.scalar(text("SELECT count(*) FROM accepted_science_repair")) == 1


def test_an_integrity_error_that_is_not_a_repeated_row_is_raised_not_reported_as_one(db_session):
    _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    _calc(db_session, spelled)
    db_session.execute(
        text(
            "CREATE FUNCTION tckdb_test_forced_fk_violation() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'forced' USING ERRCODE = '23503'; END $$"
        )
    )
    db_session.execute(
        text(
            "CREATE TRIGGER tckdb_test_forced_fk_violation BEFORE UPDATE OF lot_id ON calculation "
            "FOR EACH ROW EXECUTE FUNCTION tckdb_test_forced_fk_violation()"
        )
    )

    with pytest.raises(IntegrityError):
        _run(db_session)


# ---------------------------------------------------------------------------
# A hash held by a merged MRCI level
# ---------------------------------------------------------------------------


def test_a_hash_held_by_an_mrci_level_that_is_already_merged_says_so(db_session):
    live = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    other_live = _lot(db_session, "MRCI+Q", "cc-pvtz")
    holds_the_hash = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    db_session.add(LevelOfTheoryMerge(merged_lot_id=holds_the_hash.id, into_lot_id=other_live.id))
    db_session.flush()

    report = _run(db_session)

    assert len(report.problems) == 1
    stop = report.problems[0]
    assert holds_the_hash.public_ref in stop and other_live.public_ref in stop and live.public_ref in stop
    assert "already merged" in stop
    assert "not spelled as MRCI" not in stop
    assert db_session.get(LevelOfTheory, live.id).lot_hash == _legacy_hash("MRCI(Q)", "cc-pvtz")
