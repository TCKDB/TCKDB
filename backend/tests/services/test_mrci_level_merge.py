"""``merge_mrci_levels`` on a world that holds the spellings of Davidson-corrected MRCI as separate levels.

Runs inside the pytest transaction. The seed is what the database holds when the spellings were not yet one method:
each spelling carries the hash it was stored with, except the rows that were already stored under the spelling the hash is
now taken over.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import func, select, text
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

from app.chemistry.method_names import method_identity_key
from app.db.models.calculation import Calculation
from app.db.models.common import CompositeSchemeKind, SubmissionRecordType
from app.db.models.composite_scheme import CompositeScheme
from app.db.models.energy_correction import EnergyCorrectionScheme
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.services.calculation_resolution import _level_of_theory_hash, resolve_level_of_theory_ref
from app.services.mrci_level_merge import SPELLINGS, merge_mrci_levels
from tests.scripts.test_merge_duplicate_levels_of_theory import _approve, _calc
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import (
    make_frequency_scale_factor,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    unique_smiles,
)

make_thermo_scalar = bare_factory(make_thermo_scalar)

REVISION = "b8d4f2a6c1e3"


def _legacy_hash(method: str, basis: str, **fields) -> str:
    """The hash a level was stored with while its method key was the spelling itself."""
    payload = {
        "method": method.strip().lower(),
        "basis": basis,
        "aux_basis": None,
        "cabs_basis": None,
        "dispersion": None,
        "solvent": None,
        "solvent_model": None,
        "spin_treatment": "unknown",
    }
    payload.update(fields)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _key_hash(method: str, basis: str, **fields) -> str:
    return _level_of_theory_hash(LevelOfTheoryRef(method=method, basis=basis, **fields))


def _lot(db_session, method: str, basis: str, **fields) -> LevelOfTheory:
    """A level stored under the hash its spelling had, which is the group's hash for a spelling that is its own key."""
    own_key = method_identity_key(method) == method.strip().lower()
    lot_hash = _key_hash(method, basis, **fields) if own_key else _legacy_hash(method, basis, **fields)
    row = LevelOfTheory(method=method, basis=basis, lot_hash=lot_hash, **fields)
    db_session.add(row)
    db_session.flush()
    return row


def _run(db_session, *, apply: bool = True):
    return merge_mrci_levels(db_session.connection(), revision=REVISION, apply=apply)


def _entry(db_session):
    return make_species_entry(db_session, make_species(db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("MRCI")))


def _state(db_session) -> dict:
    db_session.expire_all()
    return {
        "levels": sorted(db_session.execute(select(LevelOfTheory.id, LevelOfTheory.lot_hash)).all()),
        "calc": sorted(db_session.execute(select(Calculation.id, Calculation.lot_id)).all()),
        "merges": sorted(db_session.execute(select(LevelOfTheoryMerge.merged_lot_id, LevelOfTheoryMerge.into_lot_id)).all()),
        "repairs": db_session.scalar(text("SELECT count(*) FROM accepted_science_repair")),
    }


@pytest.fixture
def world(db_session):
    """Group one: the oldest and a later spelling hold legacy hashes, the middle one holds the group's hash."""
    w = {}
    w["q"] = _lot(db_session, "MRCI+Q", "cc-pvtz")  # oldest
    w["davidson"] = _lot(db_session, "MRCI+Davidson", "cc-pvtz")  # holds the group's hash
    w["paren"] = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    w["q_calc_approved"] = _calc(db_session, w["q"], approved=True)
    w["davidson_calc"] = _calc(db_session, w["davidson"])
    w["paren_calc"] = _calc(db_session, w["paren"])
    entry = _entry(db_session)
    w["thermo"] = make_thermo_scalar(db_session, species_entry=entry)
    w["thermo"].energy_level_of_theory_id = w["paren"].id
    db_session.flush()
    _approve(db_session, w["thermo"], SubmissionRecordType.thermo)
    w["statmech"] = Statmech(species_entry_id=_entry(db_session).id, scientific_origin="computed")
    w["statmech"].energy_level_of_theory_id = w["q"].id
    db_session.add(w["statmech"])
    w["fsf"] = make_frequency_scale_factor(db_session, lot=w["paren"])
    w["scheme"] = EnergyCorrectionScheme(kind="bac_petersson", name="mrci scheme", level_of_theory_id=w["q"].id)
    db_session.add(w["scheme"])
    # Group two: no level holds the group's hash.
    w["old_a"] = _lot(db_session, "MRCI(Q)", "cc-pvqz")
    w["old_b"] = _lot(db_session, "MRCI+Q(Davidson)", "cc-pvqz")
    w["old_b_calc"] = _calc(db_session, w["old_b"])
    # Group three: alone, under a legacy hash.
    w["alone"] = _lot(db_session, "MRCI(Q)", "cc-pv5z")
    # Not spelled as an MRCI method, or already as the hash is taken over.
    w["pople"] = _lot(db_session, "MRCI+P", "cc-pvtz")
    w["fixed"] = _lot(db_session, "MRCI+Davidson", "cc-pv6z")
    db_session.flush()
    return w


def test_the_dry_run_reports_the_merge_and_changes_nothing(db_session, world):
    before = _state(db_session)

    report = _run(db_session, apply=False)

    assert _state(db_session) == before
    assert report.problems == []
    assert report.examined == 7
    assert sorted(report.merges) == sorted(
        [
            f"{world['q'].public_ref} (method='MRCI+Q' basis='cc-pvtz') -> {world['davidson'].public_ref} "
            "(method='MRCI+Davidson' basis='cc-pvtz')",
            f"{world['paren'].public_ref} (method='MRCI(Q)' basis='cc-pvtz') -> {world['davidson'].public_ref} "
            "(method='MRCI+Davidson' basis='cc-pvtz')",
            f"{world['old_b'].public_ref} (method='MRCI+Q(Davidson)' basis='cc-pvqz') -> {world['old_a'].public_ref} "
            "(method='MRCI(Q)' basis='cc-pvqz')",
        ]
    )
    assert sorted(report.rehashed) == sorted(
        [
            f"{world['old_a'].public_ref} (method='MRCI(Q)' basis='cc-pvqz')",
            f"{world['alone'].public_ref} (method='MRCI(Q)' basis='cc-pv5z')",
        ]
    )
    assert sorted(report.repaired) == ["calculation", "thermo"]


def test_the_merge_keeps_the_level_that_holds_the_hash_and_moves_every_reference(db_session, world):
    report = _run(db_session)
    db_session.expire_all()
    holder = world["davidson"]

    assert report.problems == []
    assert {db_session.get(Calculation, world[name].id).lot_id for name in ("q_calc_approved", "davidson_calc", "paren_calc")} == {
        holder.id
    }
    assert db_session.get(Thermo, world["thermo"].id).energy_level_of_theory_id == holder.id
    assert db_session.get(Statmech, world["statmech"].id).energy_level_of_theory_id == holder.id
    assert db_session.get(EnergyCorrectionScheme, world["scheme"].id).level_of_theory_id == holder.id
    assert db_session.scalar(text("SELECT level_of_theory_id FROM frequency_scale_factor WHERE id = :i"), {"i": world["fsf"].id}) == holder.id
    assert report.moved == {
        "calculation.lot_id": 3,
        "thermo.energy_level_of_theory_id": 1,
        "statmech.energy_level_of_theory_id": 1,
        "energy_correction_scheme.level_of_theory_id": 1,
        "frequency_scale_factor.level_of_theory_id": 1,
    }


def test_a_merged_level_stays_as_a_row_that_is_recorded_as_merged(db_session, world):
    _run(db_session)
    db_session.expire_all()

    pairs = set(db_session.execute(select(LevelOfTheoryMerge.merged_lot_id, LevelOfTheoryMerge.into_lot_id)).all())

    assert pairs == {
        (world["q"].id, world["davidson"].id),
        (world["paren"].id, world["davidson"].id),
        (world["old_b"].id, world["old_a"].id),
    }
    assert db_session.get(LevelOfTheory, world["q"].id).public_ref == world["q"].public_ref
    assert db_session.get(LevelOfTheory, world["q"].id).lot_hash == _legacy_hash("MRCI+Q", "cc-pvtz")


def test_a_group_with_no_holder_keeps_its_oldest_level_and_gives_it_the_hash(db_session, world):
    _run(db_session)
    db_session.expire_all()

    assert db_session.get(LevelOfTheory, world["old_a"].id).lot_hash == _key_hash("MRCI(Q)", "cc-pvqz")
    assert db_session.get(Calculation, world["old_b_calc"].id).lot_id == world["old_a"].id


def test_a_level_alone_under_a_legacy_hash_takes_the_hash(db_session, world):
    _run(db_session)
    db_session.expire_all()

    assert db_session.get(LevelOfTheory, world["alone"].id).lot_hash == _key_hash("MRCI(Q)", "cc-pv5z")


def test_a_deposit_of_any_spelling_resolves_to_the_kept_level(db_session, world):
    _run(db_session)

    for spelling in sorted(s for s in SPELLINGS if method_identity_key(s) == "mrci+davidson"):
        for basis, kept in (("cc-pvtz", world["davidson"]), ("cc-pvqz", world["old_a"]), ("cc-pv5z", world["alone"])):
            assert resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method=spelling, basis=basis)).id == kept.id


def test_levels_that_are_not_an_mrci_spelling_or_already_hold_their_hash_are_left_alone(db_session, world):
    before = {name: (world[name].lot_hash, world[name].id) for name in ("pople", "fixed")}

    _run(db_session)
    db_session.expire_all()

    assert {name: (db_session.get(LevelOfTheory, world[name].id).lot_hash, world[name].id) for name in before} == before
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge).where(
        LevelOfTheoryMerge.merged_lot_id.in_([world[name].id for name in before])
    )) == 0


def test_accepted_rows_move_under_a_declared_repair(db_session, world):
    _run(db_session)

    repairs = db_session.execute(
        text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair ORDER BY target_table")
    ).all()
    assert repairs == [
        ("calculation", ["lot_id"], REVISION),
        ("thermo", ["energy_level_of_theory_id"], REVISION),
    ]
    changed = db_session.scalar(text("SELECT count(*) FROM accepted_science_repair_change"))
    assert changed == 2  # the approved calculation and the approved thermo, nothing else


def test_a_database_with_no_accepted_row_to_move_declares_no_repair(db_session):
    old = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    kept = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    _calc(db_session, old)

    report = _run(db_session)

    assert report.repaired == []
    assert db_session.scalar(text("SELECT count(*) FROM accepted_science_repair")) == 0
    assert report.merges == [f"{old.public_ref} (method='MRCI(Q)' basis='cc-pvtz') -> {kept.public_ref} (method='MRCI+Davidson' basis='cc-pvtz')"]


def test_a_second_run_finds_nothing_to_merge(db_session, world):
    _run(db_session)

    again = _run(db_session)

    assert (again.merges, again.rehashed, again.moved, again.problems) == ([], [], {}, [])


def test_an_empty_database_has_nothing_to_merge(db_session):
    report = _run(db_session)

    assert (report.examined, report.merges, report.rehashed, report.problems) == (0, [], [], [])


def test_rows_already_merged_into_a_level_are_re_aimed_at_the_holder(db_session):
    holder = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    earlier = LevelOfTheory(method="MRCI( Q )", basis="cc-pvtz", lot_hash=_legacy_hash("MRCI( Q )", "cc-pvtz"))
    db_session.add(earlier)
    db_session.flush()
    db_session.add(LevelOfTheoryMerge(merged_lot_id=earlier.id, into_lot_id=spelled.id))
    db_session.flush()

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    pairs = set(db_session.execute(select(LevelOfTheoryMerge.merged_lot_id, LevelOfTheoryMerge.into_lot_id)).all())
    assert pairs == {(spelled.id, holder.id), (earlier.id, holder.id)}


# ---------------------------------------------------------------------------
# Groups that are not merged
# ---------------------------------------------------------------------------


def test_a_scale_factor_the_holder_already_has_stops_the_group_and_changes_nothing_in_it(db_session):
    holder = _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    make_frequency_scale_factor(db_session, lot=holder, value=0.97)
    make_frequency_scale_factor(db_session, lot=spelled, value=0.97)
    stuck_calc = _calc(db_session, spelled)
    free = _lot(db_session, "MRCI+Q", "cc-pvqz")
    free_holder = _lot(db_session, "MRCI+Davidson", "cc-pvqz")
    _calc(db_session, free)

    report = _run(db_session)
    db_session.expire_all()

    assert len(report.problems) == 1
    assert spelled.public_ref in report.problems[0] and holder.public_ref in report.problems[0]
    assert "frequency_scale_factor.level_of_theory_id" in report.problems[0]
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge).where(LevelOfTheoryMerge.merged_lot_id == spelled.id)) == 0
    assert db_session.get(Calculation, stuck_calc.id).lot_id == spelled.id
    # The group with no problem is merged.
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge).where(LevelOfTheoryMerge.merged_lot_id == free.id)) == 1
    assert free_holder.public_ref in "".join(report.merges)


def test_a_composite_scheme_citing_a_merged_level_stops_the_group(db_session):
    _lot(db_session, "MRCI+Davidson", "cc-pvtz")
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    db_session.add(
        CompositeScheme(
            kind=CompositeSchemeKind.additive,
            name="scheme citing a spelling",
            definition_hash="0" * 64,
            geometry_level_of_theory_id=spelled.id,
        )
    )
    db_session.flush()

    report = _run(db_session)

    assert len(report.problems) == 1
    assert spelled.public_ref in report.problems[0] and "composite_scheme.geometry_level_of_theory_id" in report.problems[0]
    assert report.merges == []
    assert db_session.scalar(select(func.count()).select_from(LevelOfTheoryMerge)) == 0


def test_a_hash_held_by_a_level_that_is_not_spelled_as_mrci_stops_the_group(db_session):
    spelled = _lot(db_session, "MRCI(Q)", "cc-pvtz")
    squatter = LevelOfTheory(method="something else", basis="x", lot_hash=_key_hash("MRCI(Q)", "cc-pvtz"))
    db_session.add(squatter)
    db_session.flush()

    report = _run(db_session)

    assert len(report.problems) == 1
    assert spelled.public_ref in report.problems[0] and squatter.public_ref in report.problems[0]
    assert db_session.get(LevelOfTheory, spelled.id).lot_hash == _legacy_hash("MRCI(Q)", "cc-pvtz")


def test_the_report_names_rows_by_public_ref_and_never_by_id(db_session, world):
    report = _run(db_session, apply=False)

    text_of_report = " ".join([*report.merges, *report.rehashed, *report.problems])
    assert world["davidson"].public_ref in text_of_report
    assert "id=" not in text_of_report

