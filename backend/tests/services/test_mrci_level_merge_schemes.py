"""A composite scheme that cites an MRCI level must not fork when the level is merged or rehashed.

A scheme's ``definition_hash`` is taken over the ``lot_hash`` of each input level, merges followed. Rehashing a level
that a scheme cites, or merging it into another, makes the stored hash stale: the same recipe deposited again would
create a second scheme and a second declared level. The merge reunites such a scheme the way
``scripts/ops/merge_duplicate_levels_of_theory.py`` does, or stops when it cannot.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

from app.db.models.calculation import Calculation
from app.db.models.composite_scheme import CompositeScheme, LevelOfTheoryComposite
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from app.services.calculation_resolution import resolve_level_of_theory_ref
from app.services.composite_scheme_resolution import declared_scheme_lot_hash, stored_scheme_definition_hash
from tests.scripts.test_merge_duplicate_levels_of_theory import _calc
from tests.services.test_mrci_level_merge import _key_hash, _legacy_hash, _run

TZ = {"method": "MRCI(Q)", "basis": "cc-pVTZ"}
QZ = {"method": "MRCI(Q)", "basis": "cc-pVQZ"}
SCHEME = {
    "kind": "extrapolation",
    "terms": [
        {
            "key": "ref",
            "operation": "value",
            "energy_component": "reference",
            "inputs": [{"slot": "value", "level_of_theory": QZ}],
        },
        {
            "key": "corr",
            "operation": "extrapolation",
            "energy_component": "correlation",
            "formula": "inverse_power",
            "exponent": 3,
            "inputs": [
                {"slot": "cardinal", "cardinal_number": 3, "level_of_theory": TZ},
                {"slot": "cardinal", "cardinal_number": 4, "level_of_theory": QZ},
            ],
        },
    ],
}


CCSDT_SCHEME = {
    "kind": "extrapolation",
    "terms": [
        {
            "key": "ref",
            "operation": "value",
            "energy_component": "reference",
            "inputs": [{"slot": "value", "level_of_theory": {"method": "CCSD(T)", "basis": "cc-pVQZ"}}],
        },
        {
            "key": "corr",
            "operation": "extrapolation",
            "energy_component": "correlation",
            "formula": "inverse_power",
            "exponent": 3,
            "inputs": [
                {"slot": "cardinal", "cardinal_number": 3, "level_of_theory": {"method": "CCSD(T)", "basis": "cc-pVTZ"}},
                {"slot": "cardinal", "cardinal_number": 4, "level_of_theory": {"method": "CCSD(T)", "basis": "cc-pVQZ"}},
            ],
        },
    ],
}


def _deposit(session) -> LevelOfTheory:
    return resolve_level_of_theory_ref(session, LevelOfTheoryRef(composite_scheme=SCHEME))


def _scheme_over_legacy_levels(session):
    """A declared scheme whose input levels carry the hash their spelling had before the spellings were one method.

    Returns ``(declared level, scheme, {basis: input level})``.
    """
    declared = _deposit(session)
    scheme = session.get(LevelOfTheoryComposite, declared.id).scheme
    inputs = {
        level.basis: level
        for level in session.scalars(select(LevelOfTheory).where(LevelOfTheory.method == "MRCI(Q)"))
    }
    for level in inputs.values():
        level.lot_hash = _legacy_hash(level.method, level.basis)
        level.public_ref = "lot_legacy" + "".join(c for c in level.basis if c.isalnum()).lower()
    session.flush()
    scheme.definition_hash = stored_scheme_definition_hash(session, scheme)
    declared.lot_hash = declared_scheme_lot_hash(scheme.definition_hash)
    # A stored row's public ref came from the hash it had then; the re-derived scheme takes the one this hash names.
    scheme.public_ref = "csch_legacyscheme000000000000"
    declared.public_ref = "lot_legacydeclared0"
    session.flush()
    return declared, scheme, inputs


def _live_declared_levels(session) -> list[int]:
    return list(
        session.scalars(
            text(
                "SELECT c.level_of_theory_id FROM level_of_theory_composite c "
                "WHERE c.binding_source = 'declared' AND c.level_of_theory_id NOT IN "
                "(SELECT merged_lot_id FROM level_of_theory_merge) ORDER BY 1"
            )
        )
    )


def _scheme_count(session) -> int:
    return len(list(session.scalars(select(CompositeScheme.id))))


def _assert_one_current_scheme(session, old_declared, old_scheme):
    live = _live_declared_levels(session)
    assert len(live) == 1 and live[0] != old_declared.id
    assert session.scalar(
        select(LevelOfTheoryMerge.into_lot_id).where(LevelOfTheoryMerge.merged_lot_id == old_declared.id)
    ) == live[0]
    new_scheme = session.get(LevelOfTheoryComposite, live[0]).scheme
    assert new_scheme.id != old_scheme.id
    assert stored_scheme_definition_hash(session, new_scheme) == new_scheme.definition_hash.strip()
    assert session.get(CompositeScheme, old_scheme.id) is not None  # kept: a release may have frozen its ref
    return live


def test_a_scheme_input_level_that_is_rehashed_leaves_one_current_scheme(db_session):
    declared, scheme, inputs = _scheme_over_legacy_levels(db_session)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert sorted(report.rehashed) != []
    assert db_session.get(LevelOfTheory, inputs["cc-pVTZ"].id).lot_hash == _key_hash("MRCI(Q)", "cc-pVTZ")
    assert db_session.get(LevelOfTheory, inputs["cc-pVQZ"].id).lot_hash == _key_hash("MRCI(Q)", "cc-pVQZ")
    assert report.schemes_reunited == 1
    live = _assert_one_current_scheme(db_session, declared, scheme)
    schemes = _scheme_count(db_session)
    assert _deposit(db_session).id == live[0]
    assert _scheme_count(db_session) == schemes


def test_a_scheme_input_level_that_is_merged_into_another_leaves_one_current_scheme(db_session):
    declared, scheme, inputs = _scheme_over_legacy_levels(db_session)
    # The level a deposit of the new spelling finds: it holds the hash the legacy rows are merged into.
    holder = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(method="MRCI+Davidson", basis="cc-pVQZ"))
    assert holder.id != inputs["cc-pVQZ"].id

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert db_session.scalar(
        select(LevelOfTheoryMerge.into_lot_id).where(LevelOfTheoryMerge.merged_lot_id == inputs["cc-pVQZ"].id)
    ) == holder.id
    pointing = db_session.scalar(
        text("SELECT count(*) FROM composite_scheme_term_input WHERE level_of_theory_id = :i"),
        {"i": inputs["cc-pVQZ"].id},
    )
    assert pointing == 0, "no scheme input points at a merged level"
    assert report.moved["composite_scheme_term_input.level_of_theory_id"] == 2
    live = _assert_one_current_scheme(db_session, declared, scheme)
    schemes = _scheme_count(db_session)
    assert _deposit(db_session).id == live[0]
    assert _scheme_count(db_session) == schemes


def test_the_calculations_of_the_stale_declared_level_follow_it_into_the_current_one(db_session):
    declared, scheme, _ = _scheme_over_legacy_levels(db_session)
    calc = _calc(db_session, declared)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    live = _live_declared_levels(db_session)
    assert db_session.get(Calculation, calc.id).lot_id == live[0]


def test_a_scheme_that_cannot_be_reunited_stops_the_merge_and_changes_nothing(db_session):
    declared, scheme, inputs = _scheme_over_legacy_levels(db_session)
    _calc(db_session, declared, approved=True)
    before_hash = scheme.definition_hash

    report = _run(db_session)
    db_session.expire_all()

    assert len(report.problems) == 1
    assert declared.public_ref in report.problems[0]
    assert "composite scheme" in report.problems[0]
    assert report.schemes_reunited == 0
    assert _scheme_count(db_session) == 1
    assert db_session.get(CompositeScheme, scheme.id).definition_hash == before_hash
    assert _live_declared_levels(db_session) == [declared.id]


def test_a_scheme_with_no_level_that_changes_is_left_alone(db_session):
    _lot_free = _deposit(db_session)
    scheme = db_session.get(LevelOfTheoryComposite, _lot_free.id).scheme
    stored = scheme.definition_hash
    # The inputs already hold the group's hash: nothing is rehashed or merged.
    report = _run(db_session)

    assert (report.rehashed, report.merges, report.problems, report.schemes_reunited) == ([], [], [], 0)
    assert _live_declared_levels(db_session) == [_lot_free.id]
    assert db_session.get(CompositeScheme, scheme.id).definition_hash == stored


def test_a_stale_scheme_the_merge_did_not_cause_is_left_alone(db_session):
    """A scheme over levels the merge does not touch is not the merge's to repair, stale or not."""
    stale = resolve_level_of_theory_ref(db_session, LevelOfTheoryRef(composite_scheme=CCSDT_SCHEME))
    stale_scheme = db_session.get(LevelOfTheoryComposite, stale.id).scheme
    changed_elsewhere = db_session.scalars(
        select(LevelOfTheory).where(LevelOfTheory.method == "CCSD(T)", LevelOfTheory.basis == "cc-pVTZ")
    ).one()
    changed_elsewhere.lot_hash = _legacy_hash("CCSD(T)", "cc-pVTZ", spin_treatment="restricted")
    db_session.flush()
    stored = stale_scheme.definition_hash
    assert stored_scheme_definition_hash(db_session, stale_scheme) != stored.strip()
    declared, scheme, _ = _scheme_over_legacy_levels(db_session)

    report = _run(db_session)
    db_session.expire_all()

    assert report.problems == []
    assert report.schemes_reunited == 1
    assert db_session.get(CompositeScheme, stale_scheme.id).definition_hash == stored
    assert stale.id in _live_declared_levels(db_session)
    assert declared.id not in _live_declared_levels(db_session)
    assert db_session.scalar(
        select(LevelOfTheoryMerge.into_lot_id).where(LevelOfTheoryMerge.merged_lot_id == stale.id)
    ) is None


def test_a_second_run_reunites_nothing(db_session):
    _scheme_over_legacy_levels(db_session)
    _run(db_session)
    live = _live_declared_levels(db_session)
    schemes = _scheme_count(db_session)

    again = _run(db_session)

    assert (again.rehashed, again.merges, again.problems, again.schemes_reunited) == ([], [], [], 0)
    assert _live_declared_levels(db_session) == live
    assert _scheme_count(db_session) == schemes


@pytest.mark.parametrize("dry", [True, False], ids=["dry-run", "applied"])
def test_the_dry_run_reports_the_reunion_and_writes_nothing(db_session, dry):
    declared, scheme, _ = _scheme_over_legacy_levels(db_session)
    schemes = _scheme_count(db_session)

    report = _run(db_session, apply=not dry)
    db_session.expire_all()

    assert report.schemes_reunited == 1
    assert (_scheme_count(db_session) == schemes) is dry
