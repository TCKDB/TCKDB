"""The record counts and energy levels on a molecule browse row and on a reaction browse row.

Each species entry reports how many thermo and statmech records it holds and the distinct derived energy levels of
those records; each reaction entry reports the same for its kinetics. The numbers answer "what would the entry's list
show", so they follow the read profile's floor, and the levels are the ones the product reads serve as
``levels.energy`` (the parity tests compare the two).

The expected counts are computed here with plain queries, independent of the code under test.
"""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace

from sqlalchemy import event, func, select

from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    KineticsCalculationRole,
    ProfileRecommendation,
    ReadProfile,
    RecordReviewStatus,
    StatmechCalculationRole,
    ThermoCalculationRole,
)
from app.db.models.common import SubmissionRecordType as R
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.species import SpeciesEntry
from app.db.models.statmech import Statmech, StatmechSourceCalculation
from app.db.models.thermo import Thermo
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.schemas.reads.scientific_reactions import ReactionsBrowseRequest
from app.schemas.reads.scientific_species import SpeciesBrowseRequest
from app.schemas.reads.scientific_thermo import ThermoReadRequest
from app.services.scientific_read.kinetics import get_reaction_kinetics
from app.services.scientific_read.profile import (
    EXPLORATORY,
    ResolvedReadProfile,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.reactions import _compute_availability as _compute_reaction_availability
from app.services.scientific_read.reactions import browse_reactions
from app.services.scientific_read.record_energy_levels import ENERGY_LEVELS_SHOWN
from app.services.scientific_read.species import _compute_availability, _listed_conformer_groups, browse_species
from app.services.scientific_read.species_statmech import get_species_statmech
from app.services.scientific_read.statmech import get_statmech
from app.services.scientific_read.thermo import get_species_thermo
from tests._approval_sources_world import stand
from tests.services.scientific_read._factories import (
    attach_dependency,
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_lot,
    make_reaction_entry,
    make_software_release,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
    set_review,
    unbacked,
)

make_thermo_scalar = unbacked(make_thermo_scalar)
make_statmech = unbacked(make_statmech)
make_kinetics = unbacked(make_kinetics)

APPROVED = RecordReviewStatus.approved
REJECTED = RecordReviewStatus.rejected
DEPRECATED = RecordReviewStatus.deprecated
UNDER_REVIEW = RecordReviewStatus.under_review
CURATED = ResolvedReadProfile(profile=ReadProfile.curated, recommendation=ProfileRecommendation.approved_floor_only)


def _under(profile, fn):
    token = set_current_read_profile(profile)
    try:
        return fn()
    finally:
        reset_current_read_profile(token)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _entry(db_session, prefix="BRC"):
    return make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key(prefix)))


def _lot(db_session, name: str):
    """A level whose stored spelling no catalogue entry renames, so the printed name is ``<name>/bs``."""
    return make_lot(db_session, method=name, basis="bs")


def _thermo(db_session, entry, *links, statmech=None):
    """A thermo on ``entry`` with its own source calculations: ``links`` is ``(calculation type, level, role)``."""
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id if statmech else None)
    for calc_type, lot, role in links:
        calc = make_calculation(db_session, type=calc_type, species_entry_id=entry.id, lot_id=lot.id)
        attach_thermo_source_calculation(db_session, thermo=thermo, calculation=calc, role=role)
    return thermo


def _statmech(db_session, entry, *links):
    """A statmech on ``entry``: ``links`` is ``(calculation type, level, role)``."""
    statmech = make_statmech(db_session, species_entry=entry)
    for calc_type, lot, role in links:
        calc = make_calculation(db_session, type=calc_type, species_entry_id=entry.id, lot_id=lot.id)
        attach_statmech_source_calculation(db_session, statmech=statmech, calculation=calc, role=role)
    return statmech


T = ThermoCalculationRole
S = StatmechCalculationRole
OPT, FREQ, SP, COMP = CalculationType.opt, CalculationType.freq, CalculationType.sp, CalculationType.composite


def _availability(db_session, entries, profile=EXPLORATORY):
    """The availability the browse builds for ``entries``, under ``profile``.

    Called on the entries directly: under ``curated`` the listing itself leaves out an entry whose records are all
    withheld, so a hidden entry would never reach the browse to be counted.
    """
    wanted = [e.id for e in entries]

    def run():
        groups = _listed_conformer_groups(db_session, wanted)
        return _compute_availability(db_session, list(db_session.scalars(select(SpeciesEntry).where(SpeciesEntry.id.in_(wanted)))), groups)

    found = _under(profile, run)
    assert set(found) == set(wanted)
    return found


def _refs(availability):
    return [lot.level_of_theory_ref for lot in availability.energy_levels]


# ---------------------------------------------------------------------------
# Counts
# ---------------------------------------------------------------------------


def test_counts_equal_plain_counts_and_the_flags_follow_them(db_session):
    """Kills: a count that disagrees with the rows; a has_* flag that no longer equals count > 0."""
    lot = _lot(db_session, "cnt1")
    both = _entry(db_session)
    _thermo(db_session, both, (SP, lot, T.sp))
    _thermo(db_session, both, (SP, lot, T.sp))
    _statmech(db_session, both, (OPT, lot, S.opt))
    thermo_only = _entry(db_session)
    _thermo(db_session, thermo_only, (SP, lot, T.sp))
    bare = _entry(db_session)
    entries = [both, thermo_only, bare]

    availability = _availability(db_session, entries)

    def plain(model, entry):
        return db_session.scalar(select(func.count(model.id)).where(model.species_entry_id == entry.id))

    for entry in entries:
        a = availability[entry.id]
        assert a.thermo_count == plain(Thermo, entry)
        assert a.statmech_count == plain(Statmech, entry)
        assert a.has_thermo == (a.thermo_count > 0)
        assert a.has_statmech == (a.statmech_count > 0)
    assert (availability[both.id].thermo_count, availability[both.id].statmech_count) == (2, 1)
    assert (availability[thermo_only.id].thermo_count, availability[thermo_only.id].statmech_count) == (1, 0)
    assert availability[bare.id].energy_levels == []
    assert availability[bare.id].energy_levels_more == 0


def test_a_curated_read_counts_only_what_it_shows(db_session):
    """Kills: counting withheld records under curated; a count that ignores the floor the flags follow."""
    lot = _lot(db_session, "cnt2")
    hidden = _entry(db_session)
    t_hidden = _thermo(db_session, hidden, (SP, lot, T.sp))
    set_review(db_session, record_type=R.thermo, record_id=t_hidden.id, status=UNDER_REVIEW)
    mixed = _entry(db_session)
    t_ok = _thermo(db_session, mixed, (SP, lot, T.sp))
    t_hid = _thermo(db_session, mixed, (SP, lot, T.sp))
    set_review(db_session, record_type=R.thermo, record_id=t_ok.id, status=APPROVED)
    set_review(db_session, record_type=R.thermo, record_id=t_hid.id, status=UNDER_REVIEW)
    sm_ok = _statmech(db_session, mixed, (OPT, lot, S.opt))
    set_review(db_session, record_type=R.statmech, record_id=sm_ok.id, status=APPROVED)
    # An entry whose records have no review row at all reads as not reviewed, hence hidden.
    bare = _entry(db_session)
    _thermo(db_session, bare, (SP, lot, T.sp))
    entries = [hidden, mixed, bare]

    exploratory = _availability(db_session, entries)
    curated = _availability(db_session, entries, CURATED)

    assert [exploratory[e.id].thermo_count for e in entries] == [1, 2, 1]
    assert [curated[e.id].thermo_count for e in entries] == [0, 1, 0]
    assert [curated[e.id].statmech_count for e in entries] == [0, 1, 0]
    assert [curated[e.id].has_thermo for e in entries] == [False, True, False]
    assert curated[hidden.id].energy_levels == []


# ---------------------------------------------------------------------------
# Energy levels
# ---------------------------------------------------------------------------


def test_levels_are_the_distinct_derived_energy_levels_of_thermo_and_statmech(db_session):
    """Thermo with an sp at A and an opt at B stands at A (the single point wins); statmech with only an opt at C stands at C.

    Kills: listing the geometry level; a record's level taken from the wrong role; the statmech left out.
    """
    a, b, c = _lot(db_session, "lvl-a"), _lot(db_session, "lvl-b"), _lot(db_session, "lvl-c")
    entry = _entry(db_session)
    _thermo(db_session, entry, (SP, a, T.sp), (OPT, b, T.opt))
    _statmech(db_session, entry, (OPT, c, S.opt))

    availability = _availability(db_session, [entry])[entry.id]

    assert _refs(availability) == [a.public_ref, c.public_ref]
    assert availability.energy_levels_more == 0
    assert availability.energy_levels[0].method == "lvl-a"
    assert availability.energy_levels[0].basis == "bs"


def test_the_same_level_on_two_records_is_listed_once(db_session):
    a = _lot(db_session, "once-a")
    entry = _entry(db_session)
    _thermo(db_session, entry, (SP, a, T.sp))
    _thermo(db_session, entry, (SP, a, T.sp))
    _statmech(db_session, entry, (SP, a, S.sp))

    availability = _availability(db_session, [entry])[entry.id]

    assert _refs(availability) == [a.public_ref]
    assert availability.energy_levels_more == 0


def test_more_than_three_levels_show_three_and_count_the_rest_in_name_order(db_session):
    """Five levels give three and ``more == 2``; the three are the first in name order, not the newest or the commonest.

    The levels are created in an order that is neither name order nor its reverse, and the last-named one is the
    commonest, so an order by recency, by id or by count would pick a different three.
    """
    lots = {name: _lot(db_session, f"cap-{name}") for name in ("c", "e", "a", "d", "b")}
    entry = _entry(db_session)
    for name in ("e", "e", "d", "c", "b", "a"):
        _thermo(db_session, entry, (SP, lots[name], T.sp))

    availability = _availability(db_session, [entry])[entry.id]

    assert ENERGY_LEVELS_SHOWN == 3
    assert _refs(availability) == [lots["a"].public_ref, lots["b"].public_ref, lots["c"].public_ref]
    assert availability.energy_levels_more == 2


def test_two_sps_at_different_levels_give_no_level(db_session):
    """Two linked single points that disagree leave the energy level undefined, as the thermo read does."""
    a, b = _lot(db_session, "amb-a"), _lot(db_session, "amb-b")
    entry = _entry(db_session)
    _thermo(db_session, entry, (SP, a, T.sp), (SP, b, T.sp))

    availability = _availability(db_session, [entry])[entry.id]

    assert availability.thermo_count == 1
    assert availability.energy_levels == []


def test_a_thermo_takes_a_level_only_from_a_statmech_it_is_linked_to(db_session):
    """An unlinked thermo has no level, and a sibling statmech's level is the statmech's own."""
    a = _lot(db_session, "link-a")
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry, (SP, a, S.sp))
    unlinked = _thermo(db_session, entry)
    linked = _thermo(db_session, entry, statmech=statmech)
    assert unlinked.statmech_id is None and linked.statmech_id == statmech.id

    only_unlinked = _entry(db_session)
    _thermo(db_session, only_unlinked)

    availability = _availability(db_session, [entry, only_unlinked])
    assert _refs(availability[entry.id]) == [a.public_ref]
    assert availability[only_unlinked.id].energy_levels == []


def test_a_rejected_energy_calculation_takes_its_level_away_under_curated(db_session):
    """A visible thermo whose energy single point is rejected states no energy level under curated.

    The record stays visible because a curator found it unaffected by the rejected source; the optimisation's level is
    not put in the single point's place. Kills: counting the withheld calculation's level; re-deriving from the
    optimisation that is left.
    """
    a, b = _lot(db_session, "wh-a"), _lot(db_session, "wh-b")
    entry = _entry(db_session)
    thermo = _thermo(db_session, entry, (SP, a, T.sp), (OPT, b, T.opt))
    set_review(db_session, record_type=R.thermo, record_id=thermo.id, status=APPROVED)
    sp_calc = db_session.scalar(
        select(Calculation).where(Calculation.species_entry_id == entry.id, Calculation.type == SP)
    )
    set_review(db_session, record_type=R.calculation, record_id=sp_calc.id, status=REJECTED)
    stand(db_session, R.thermo, thermo.id, R.calculation, sp_calc.id, REJECTED)

    exploratory = _availability(db_session, [entry])[entry.id]
    curated = _availability(db_session, [entry], CURATED)[entry.id]

    assert _refs(exploratory) == [a.public_ref]
    assert curated.thermo_count == 1
    assert curated.energy_levels == []


def test_a_thermo_resting_on_a_rejected_source_is_not_counted_under_curated(db_session):
    """Without a curator's finding, a rejected single point withdraws the thermo itself."""
    a = _lot(db_session, "wd-a")
    entry = _entry(db_session)
    thermo = _thermo(db_session, entry, (SP, a, T.sp))
    set_review(db_session, record_type=R.thermo, record_id=thermo.id, status=APPROVED)
    sp_calc = db_session.scalar(select(Calculation).where(Calculation.species_entry_id == entry.id))
    set_review(db_session, record_type=R.calculation, record_id=sp_calc.id, status=REJECTED)

    assert _availability(db_session, [entry])[entry.id].thermo_count == 1
    curated = _availability(db_session, [entry], CURATED)[entry.id]
    assert (curated.thermo_count, curated.energy_levels) == (0, [])


def test_a_withheld_statmech_gives_the_thermo_linked_to_it_no_level(db_session):
    """A statmech the evidence rule withholds contributes nothing to the thermo that links it."""
    a = _lot(db_session, "sw-a")
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry, (SP, a, S.sp))
    thermo = _thermo(db_session, entry, statmech=statmech)
    set_review(db_session, record_type=R.thermo, record_id=thermo.id, status=APPROVED)
    set_review(db_session, record_type=R.statmech, record_id=statmech.id, status=REJECTED)
    stand(db_session, R.thermo, thermo.id, R.statmech, statmech.id, REJECTED)

    exploratory = _availability(db_session, [entry])[entry.id]
    curated = _availability(db_session, [entry], CURATED)[entry.id]

    assert _refs(exploratory) == [a.public_ref]
    assert (curated.thermo_count, curated.statmech_count) == (1, 0)
    assert curated.energy_levels == []


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


def _statements_for_availability(db_session, entry_ids, profile) -> int:
    count = 0
    engine = db_session.connection().engine

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        nonlocal count
        count += 1

    try:
        availability = _availability(db_session, [SimpleNamespace(id=i) for i in entry_ids], profile)
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    assert all(a.thermo_count and a.statmech_count for a in availability.values())
    return count


def test_the_statements_do_not_grow_with_the_number_of_entries(db_session):
    """Kills: a lookup per entry, per record or per level, under either profile.

    Under ``curated`` the records are approved, so the evidence rule has calculations to look up; with no floor it
    issues no statement at all and a per-record lookup would go unseen.
    """
    levels = [_lot(db_session, f"cost-{i}") for i in range(4)]

    def build(n):
        ids = []
        for i in range(n):
            entry = _entry(db_session, "CST")
            first = _thermo(db_session, entry, (SP, levels[i % 4], T.sp), (OPT, levels[(i + 1) % 4], T.opt))
            statmech = _statmech(db_session, entry, (OPT, levels[(i + 2) % 4], S.opt), (SP, levels[(i + 3) % 4], S.sp))
            second = _thermo(db_session, entry, statmech=statmech)
            for row in (first, second):
                set_review(db_session, record_type=R.thermo, record_id=row.id, status=APPROVED)
            set_review(db_session, record_type=R.statmech, record_id=statmech.id, status=APPROVED)
            ids.append(entry.id)
        return ids

    one = build(1)
    many = build(19)
    for profile in (EXPLORATORY, CURATED):
        # Warm the per-session catalogue cache so both measurements start alike.
        _statements_for_availability(db_session, one, profile)
        assert _statements_for_availability(db_session, one + many, profile) == _statements_for_availability(
            db_session, one, profile
        )


# ---------------------------------------------------------------------------
# Parity with the product reads
# ---------------------------------------------------------------------------


def _energy_refs_of_thermo_and_statmech(db_session, entry, statmech_rows):
    thermo = get_species_thermo(db_session, species_entry_id=entry.id, request=ThermoReadRequest())
    refs = {r.levels.energy.level_of_theory_ref for r in thermo.records if r.levels.energy is not None}
    for statmech in statmech_rows:
        record = get_statmech(db_session, statmech_handle=statmech.public_ref).record
        if record is not None and record.levels.energy is not None:
            refs.add(record.levels.energy.level_of_theory_ref)
    return refs


def _parity_world(db_session, tag):
    """Two entries: one with a thermo's own links and a thermo inheriting its statmech's, one with a typed composite
    energy, the legacy shape (a single point linked under the composite role) and an optimisation-only statmech."""
    lots = {k: _lot(db_session, f"par-{tag}-{k}") for k in "abcdefg"}
    first, second = _entry(db_session), _entry(db_session)
    own = _thermo(db_session, first, (SP, lots["a"], T.sp), (OPT, lots["b"], T.opt))
    statmech = _statmech(db_session, first, (OPT, lots["c"], S.opt), (FREQ, lots["c"], S.freq), (SP, lots["d"], S.sp))
    inherits = _thermo(db_session, first, statmech=statmech)
    composite = _thermo(db_session, second, (COMP, lots["e"], T.composite))
    legacy = _thermo(db_session, second, (SP, lots["f"], T.composite))
    opt_only = _statmech(db_session, second, (OPT, lots["g"], S.opt), (SP, lots["g"], S.sp))
    for row in (own, inherits, composite, legacy):
        set_review(db_session, record_type=R.thermo, record_id=row.id, status=APPROVED)
    for row in (statmech, opt_only):
        set_review(db_session, record_type=R.statmech, record_id=row.id, status=APPROVED)
    return lots, (first, [statmech]), (second, [opt_only])


def _assert_parity(db_session, worlds, profile):
    """The row's levels are exactly the ones the entry's own thermo and statmech reads serve under ``profile``."""
    for entry, statmechs in worlds:
        expected = _under(profile, partial(_energy_refs_of_thermo_and_statmech, db_session, entry, statmechs))
        availability = _availability(db_session, [entry], profile)[entry.id]
        assert availability.energy_levels_more == 0
        assert set(_refs(availability)) == expected
    return expected


def test_the_levels_equal_what_the_thermo_and_statmech_reads_serve(db_session):
    """The browse row names the levels the entry's own pages name, under both profiles.

    Covers a thermo's own links, a thermo that inherits its statmech's, a typed composite energy and the legacy
    shape. The first entry reads ``{a, d}`` (the inheriting thermo stands at the statmech's single point), the second
    ``{e, f, g}``. Approving a record backs it with a single point at no level when it has none, so every statmech here
    states its own.
    """
    lots, first, second = _parity_world(db_session, "x")

    for profile in (EXPLORATORY, CURATED):
        _assert_parity(db_session, [first, second], profile)
    first_refs = _under(EXPLORATORY, lambda: _energy_refs_of_thermo_and_statmech(db_session, *first))
    second_refs = _under(EXPLORATORY, lambda: _energy_refs_of_thermo_and_statmech(db_session, *second))
    assert first_refs == {lots["a"].public_ref, lots["d"].public_ref}
    assert second_refs == {lots["e"].public_ref, lots["f"].public_ref, lots["g"].public_ref}


def test_the_levels_equal_the_reads_after_a_supplying_calculation_is_rejected(db_session):
    """Curated drops the level that rests on a rejected single point, in the reads and on the row alike."""
    lots, first, second = _parity_world(db_session, "y")
    statmech = first[1][0]
    sp_of_statmech = db_session.scalar(
        select(Calculation)
        .join(StatmechSourceCalculation, StatmechSourceCalculation.calculation_id == Calculation.id)
        .where(StatmechSourceCalculation.statmech_id == statmech.id, Calculation.type == SP)
    )
    set_review(db_session, record_type=R.calculation, record_id=sp_of_statmech.id, status=REJECTED)
    stand(db_session, R.statmech, statmech.id, R.calculation, sp_of_statmech.id, REJECTED)

    refs = _assert_parity(db_session, [first], CURATED)
    assert refs == {lots["a"].public_ref}
    _assert_parity(db_session, [second], CURATED)


def test_a_level_only_a_rejected_or_deprecated_record_supports_is_not_listed(db_session):
    """The levels follow the list the entry's pages open on, which leaves rejected and deprecated records out.

    The counts still name every record the profile's floor leaves visible; only the levels are narrower. Under
    ``exploratory`` the floor is none, so the rejected thermo and the deprecated statmech count but name no level.
    """
    lots = {k: _lot(db_session, f"hid-{k}") for k in "abcd"}
    entry = _entry(db_session)
    shown = _thermo(db_session, entry, (SP, lots["a"], T.sp))
    rejected = _thermo(db_session, entry, (SP, lots["b"], T.sp))
    kept = _statmech(db_session, entry, (OPT, lots["c"], S.opt), (SP, lots["c"], S.sp))
    deprecated = _statmech(db_session, entry, (OPT, lots["d"], S.opt), (SP, lots["d"], S.sp))
    set_review(db_session, record_type=R.thermo, record_id=shown.id, status=UNDER_REVIEW)
    set_review(db_session, record_type=R.thermo, record_id=rejected.id, status=REJECTED)
    set_review(db_session, record_type=R.statmech, record_id=kept.id, status=UNDER_REVIEW)
    set_review(db_session, record_type=R.statmech, record_id=deprecated.id, status=DEPRECATED)

    availability = _availability(db_session, [entry])[entry.id]
    assert (availability.thermo_count, availability.statmech_count) == (2, 2)
    assert set(_refs(availability)) == {lots["a"].public_ref, lots["c"].public_ref}
    assert availability.energy_levels_more == 0

    # The entry's own lists, which are what the row's levels must equal.
    def served():
        refs = {
            r.levels.energy.level_of_theory_ref
            for r in get_species_thermo(db_session, species_entry_id=entry.id, request=ThermoReadRequest()).records
            if r.levels.energy is not None
        }
        listed = get_species_statmech(db_session, species_entry_id=entry.id).records
        return refs | {r.levels.energy.level_of_theory_ref for r in listed if r.levels.energy is not None}

    assert _under(EXPLORATORY, served) == set(_refs(availability))


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


def _reaction_entry(db_session):
    reactant = make_species(db_session, smiles="A", inchi_key=next_inchi_key("BRKA"))
    product = make_species(db_session, smiles="B", inchi_key=next_inchi_key("BRKB"))
    chem = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    return make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )


def _link(db_session, *, kinetics, calculation, role):
    db_session.add(KineticsSourceCalculation(kinetics_id=kinetics.id, calculation_id=calculation.id, role=role))
    db_session.flush()


def _ts_kinetics(db_session, entry, *, opt_lot, freq_lot=None, sp_lot=None, sp_type=SP):
    """A kinetics on ``entry`` whose freq and sp (when given) hang off an opt through the dependency edges."""
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=entry)
    )

    def calc(calc_type, lot):
        return make_calculation(db_session, type=calc_type, transition_state_entry_id=ts_entry.id, lot_id=lot.id)

    opt = calc(OPT, opt_lot)
    calcs = {"opt": opt}
    if freq_lot is not None:
        freq = calc(FREQ, freq_lot)
        attach_dependency(db_session, parent=opt, child=freq, role=CalculationDependencyRole.freq_on)
        _link(db_session, kinetics=kinetics, calculation=freq, role=KineticsCalculationRole.freq)
        calcs["freq"] = freq
    if sp_lot is not None:
        sp = calc(sp_type, sp_lot)
        attach_dependency(db_session, parent=opt, child=sp, role=CalculationDependencyRole.single_point_on)
        _link(db_session, kinetics=kinetics, calculation=sp, role=KineticsCalculationRole.ts_energy)
        calcs["sp"] = sp
    return kinetics, calcs


def _reaction_availability(db_session, entries, profile=EXPLORATORY):
    wanted = [e.id for e in entries]
    found = _under(profile, lambda: _compute_reaction_availability(db_session, wanted))
    assert set(found) == set(wanted)
    return found


def test_a_reaction_entry_reports_its_kinetics_levels(db_session):
    """Kinetics energy: the ts_energy single point's level, else the optimisation reached through the dependency edge."""
    a, b, c, d = (_lot(db_session, f"rx-{k}") for k in "abcd")
    both = _reaction_entry(db_session)
    _ts_kinetics(db_session, both, opt_lot=b, freq_lot=b, sp_lot=a)
    _ts_kinetics(db_session, both, opt_lot=c, freq_lot=c)
    _ts_kinetics(db_session, both, opt_lot=d, freq_lot=d, sp_lot=a, sp_type=COMP)
    none = _reaction_entry(db_session)

    availability = _reaction_availability(db_session, [both, none])

    assert availability[both.id].kinetics_count == 3
    assert sorted(_refs(availability[both.id])) == sorted([a.public_ref, c.public_ref])
    assert availability[both.id].energy_levels_more == 0
    assert availability[none.id].kinetics_count == 0
    assert availability[none.id].energy_levels == []


def test_a_curated_reaction_read_leaves_withheld_kinetics_and_levels_out(db_session):
    a, b, c = (_lot(db_session, f"rc-{k}") for k in "abc")
    entry = _reaction_entry(db_session)
    shown, shown_calcs = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=a)
    hidden, _ = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=b)
    set_review(db_session, record_type=R.kinetics, record_id=shown.id, status=APPROVED)
    set_review(db_session, record_type=R.kinetics, record_id=hidden.id, status=UNDER_REVIEW)

    exploratory = _reaction_availability(db_session, [entry])[entry.id]
    curated = _reaction_availability(db_session, [entry], CURATED)[entry.id]
    assert exploratory.kinetics_count == 2
    assert sorted(_refs(exploratory)) == sorted([a.public_ref, b.public_ref])
    assert curated.kinetics_count == 1
    assert _refs(curated) == [a.public_ref]

    # A rejected single point withdraws its kinetics unless a curator found it unaffected; then the level goes with it.
    set_review(db_session, record_type=R.calculation, record_id=shown_calcs["sp"].id, status=REJECTED)
    assert _reaction_availability(db_session, [entry], CURATED)[entry.id].kinetics_count == 0
    stand(db_session, R.kinetics, shown.id, R.calculation, shown_calcs["sp"].id, REJECTED)
    curated = _reaction_availability(db_session, [entry], CURATED)[entry.id]
    assert curated.kinetics_count == 1
    assert curated.energy_levels == []


def test_the_reaction_levels_equal_what_the_kinetics_read_serves(db_session):
    """The row names the levels the kinetics read serves, under both profiles.

    The second record cites no single point, so its energy is the optimisation's, reached through the dependency edge.
    It is left under review: approving a record adds a single point at no level when it cites none, which would take
    the optimisation's place, so under ``curated`` the row and the read both leave the record out.
    """
    a, b, c = (_lot(db_session, f"rp-{k}") for k in "abc")
    entry = _reaction_entry(db_session)
    k1, _ = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=a)
    _ts_kinetics(db_session, entry, opt_lot=c, freq_lot=c)
    set_review(db_session, record_type=R.kinetics, record_id=k1.id, status=APPROVED)

    def served():
        response = get_reaction_kinetics(db_session, reaction_entry_id=entry.id, request=KineticsReadRequest())
        return {r.levels.energy.level_of_theory_ref for r in response.records if r.levels.energy is not None}

    for profile, levels in ((EXPLORATORY, {a, c}), (CURATED, {a})):
        expected = _under(profile, served)
        availability = _reaction_availability(db_session, [entry], profile)[entry.id]
        assert set(_refs(availability)) == expected == {lot.public_ref for lot in levels}
        assert availability.energy_levels_more == 0


def test_the_reaction_levels_leave_out_a_rejected_kinetics_level(db_session):
    a, b = (_lot(db_session, f"rh-{k}") for k in "ab")
    entry = _reaction_entry(db_session)
    kept, _ = _ts_kinetics(db_session, entry, opt_lot=a, freq_lot=a, sp_lot=a)
    rejected, _ = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=b)
    set_review(db_session, record_type=R.kinetics, record_id=kept.id, status=UNDER_REVIEW)
    set_review(db_session, record_type=R.kinetics, record_id=rejected.id, status=REJECTED)

    availability = _reaction_availability(db_session, [entry])[entry.id]

    assert availability.kinetics_count == 2
    assert _refs(availability) == [a.public_ref]


def _ts_energies(db_session, entry, *lots):
    """A kinetics on ``entry`` citing one ``ts_energy`` single point per level, lowest id first."""
    kinetics = make_kinetics(db_session, reaction_entry=entry)
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=entry)
    )
    calcs = [
        make_calculation(db_session, type=SP, transition_state_entry_id=ts_entry.id, lot_id=lot.id) for lot in lots
    ]
    for calc in calcs:
        _link(db_session, kinetics=kinetics, calculation=calc, role=KineticsCalculationRole.ts_energy)
    set_review(db_session, record_type=R.kinetics, record_id=kinetics.id, status=APPROVED)
    return kinetics, calcs


def _served_and_listed(db_session, entry, profile):
    """The record's ``(energy ref, energy source)`` the read serves and the level refs the browse row lists."""

    def served():
        (record,) = get_reaction_kinetics(db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()).records
        energy = record.levels.energy
        return (energy.level_of_theory_ref if energy else None), record.levels.energy_source

    read = _under(profile, served)
    return read, _refs(_reaction_availability(db_session, [entry], profile)[entry.id])


def test_an_ambiguous_ts_energy_names_no_browse_level_under_either_profile(db_session):
    a, b = (_lot(db_session, f"ra-{k}") for k in "ab")
    entry = _reaction_entry(db_session)
    _ts_energies(db_session, entry, a, b)

    for profile in (EXPLORATORY, CURATED):
        assert _served_and_listed(db_session, entry, profile) == ((None, "ambiguous"), [])


def test_an_ambiguous_ts_energy_stays_ambiguous_while_one_calculation_is_withheld(db_session):
    a, b = (_lot(db_session, f"rw-{k}") for k in "ab")
    entry = _reaction_entry(db_session)
    kinetics, (older, newer) = _ts_energies(db_session, entry, a, b)
    set_review(db_session, record_type=R.calculation, record_id=newer.id, status=REJECTED)
    stand(db_session, R.kinetics, kinetics.id, R.calculation, newer.id, REJECTED)

    assert _served_and_listed(db_session, entry, CURATED) == ((None, "ambiguous"), [])


def test_a_ts_energy_with_every_calculation_withheld_names_no_level(db_session):
    a, b = (_lot(db_session, f"rn-{k}") for k in "ab")
    entry = _reaction_entry(db_session)
    kinetics, calcs = _ts_energies(db_session, entry, a, b)
    for calc in calcs:
        set_review(db_session, record_type=R.calculation, record_id=calc.id, status=REJECTED)
        stand(db_session, R.kinetics, kinetics.id, R.calculation, calc.id, REJECTED)

    assert _served_and_listed(db_session, entry, CURATED) == ((None, None), [])


def test_a_ts_energy_level_stays_while_a_calculation_at_the_same_level_is_shown(db_session):
    """The level is a fact about every single point at it: withholding the newest leaves the older one supplying it."""
    a = _lot(db_session, "rs-a")
    entry = _reaction_entry(db_session)
    kinetics, (older, newer) = _ts_energies(db_session, entry, a, a)
    set_review(db_session, record_type=R.calculation, record_id=newer.id, status=REJECTED)
    stand(db_session, R.kinetics, kinetics.id, R.calculation, newer.id, REJECTED)

    assert _served_and_listed(db_session, entry, CURATED) == ((a.public_ref, "sp"), [a.public_ref])


def test_a_withheld_newest_ts_energy_leaves_the_release_of_the_shown_one(db_session):
    """Two single points at one level, the newest withheld: the release is the shown older one's, not the newest's."""
    a = _lot(db_session, "rr-a")
    entry = _reaction_entry(db_session)
    kinetics, (older, newer) = _ts_energies(db_session, entry, a, a)
    older.software_release_id = make_software_release(db_session, name="gaussian", version="16").id
    newer.software_release_id = make_software_release(db_session, name="gaussian", version="09").id
    db_session.flush()
    set_review(db_session, record_type=R.calculation, record_id=newer.id, status=REJECTED)
    stand(db_session, R.kinetics, kinetics.id, R.calculation, newer.id, REJECTED)

    def served():
        (record,) = get_reaction_kinetics(db_session, reaction_entry_id=entry.id, request=KineticsReadRequest()).records
        return record.levels.energy_software_release

    release = _under(CURATED, served)
    assert release is not None and release.version == "16"
    assert _under(EXPLORATORY, served) is None


def test_the_reaction_levels_equal_the_read_for_composite_and_single_point_only_records(db_session):
    """A composite energy and a record citing a single point with no frequency each stand at their own level."""
    a, b, d, e = (_lot(db_session, f"rq-{k}") for k in "abde")
    entry = _reaction_entry(db_session)
    k1, _ = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=a)
    k3, _ = _ts_kinetics(db_session, entry, opt_lot=b, freq_lot=b, sp_lot=d, sp_type=COMP)
    k4, _ = _ts_kinetics(db_session, entry, opt_lot=b, sp_lot=e)
    for kinetics in (k1, k3):
        set_review(db_session, record_type=R.kinetics, record_id=kinetics.id, status=APPROVED)
    set_review(db_session, record_type=R.kinetics, record_id=k4.id, status=UNDER_REVIEW)

    def served():
        response = get_reaction_kinetics(db_session, reaction_entry_id=entry.id, request=KineticsReadRequest())
        return {r.levels.energy.level_of_theory_ref for r in response.records if r.levels.energy is not None}

    for profile, levels in ((EXPLORATORY, {a, d, e}), (CURATED, {a, d})):
        expected = _under(profile, served)
        availability = _reaction_availability(db_session, [entry], profile)[entry.id]
        assert set(_refs(availability)) == expected == {lot.public_ref for lot in levels}
        assert availability.energy_levels_more == 0

def test_the_species_browse_row_carries_the_counts_and_levels(db_session):
    """Through the real browse: the entry's chip in the listing carries what the availability builder computed."""
    lot = _lot(db_session, "wire-a")
    entry = _entry(db_session)
    _thermo(db_session, entry, (SP, lot, T.sp))
    _statmech(db_session, entry, (OPT, lot, S.opt))

    response = browse_species(db_session, SpeciesBrowseRequest(include_without_data=True, limit=200))
    row = next(e for r in response.records for e in r.entries if e.species_entry_id == entry.id)

    assert (row.availability.thermo_count, row.availability.statmech_count) == (1, 1)
    assert _refs(row.availability) == [lot.public_ref]


def test_the_reaction_browse_row_carries_the_counts_and_levels(db_session):
    lot = _lot(db_session, "wire-b")
    entry = _reaction_entry(db_session)
    _ts_kinetics(db_session, entry, opt_lot=lot, freq_lot=lot, sp_lot=lot)

    response = browse_reactions(db_session, ReactionsBrowseRequest(limit=200))
    row = next(r for r in response.records if r.reaction_entry_id == entry.id)

    assert row.availability.kinetics_count == 1
    assert _refs(row.availability) == [lot.public_ref]
