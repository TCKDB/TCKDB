"""Which calculation a kinetics read reports as its transition state's optimisation, frequency, energy, IRC and path search.

The choice is by meaning (only a calculation of the rate's own transition state) and is the same on every read (not a
function of the order the database returns the citations in). A citation of a reactant's, a path point's or another
transition state's calculation is never reported in a transition-state slot.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models.common import CalculationDependencyRole, CalculationType, KineticsCalculationRole
from app.db.models.kinetics import KineticsSourceCalculation
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.services.scientific_read.kinetics import get_reaction_kinetics
from app.services.scientific_read.record_energy_levels import kinetics_energy_lot_ids
from tests.services.scientific_read._factories import (
    attach_dependency,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_lot,
    make_reaction_entry,
    make_software_release,
    make_species,
    make_species_entry,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
    unbacked,
)

make_kinetics = unbacked(make_kinetics)

R = KineticsCalculationRole


def _link(db_session, kinetics, calculation, role, **path):
    db_session.add(
        KineticsSourceCalculation(kinetics_id=kinetics.id, calculation_id=calculation.id, role=role, **path)
    )
    db_session.flush()


class _World:
    """A reaction entry with one rate, its transition state entry and a reactant's species entry."""

    def __init__(self, db_session):
        self.db = db_session
        rs = make_species(db_session, smiles="A", inchi_key=next_inchi_key("KA"))
        ps = make_species(db_session, smiles="B", inchi_key=next_inchi_key("KB"))
        chem = make_chem_reaction(db_session, reactants=[rs], products=[ps])
        self.reactant_entry = make_species_entry(db_session, rs)
        self.entry = make_reaction_entry(
            db_session,
            reaction=chem,
            reactant_entries=[self.reactant_entry],
            product_entries=[make_species_entry(db_session, ps)],
        )
        self.kinetics = make_kinetics(db_session, reaction_entry=self.entry)
        self.ts_entry = self.new_ts_entry()
        self.lots = {}

    def new_ts_entry(self):
        return make_transition_state_entry(
            self.db, transition_state=make_transition_state(self.db, reaction_entry=self.entry)
        )

    def lot(self, name):
        if name not in self.lots:
            self.lots[name] = make_lot(self.db, method=name, basis="def2tzvp")
        return self.lots[name]

    def release(self, version):
        return make_software_release(self.db, name="gaussian", version=version)

    def calc(self, type_, *, lot, ts_entry="own", release=None):
        """A calculation of the transition state (``ts_entry``), of ``None`` for the reactant; ``lot=None`` records no level."""
        owner = self.ts_entry if ts_entry == "own" else ts_entry
        kwargs = (
            {"transition_state_entry_id": owner.id}
            if owner is not None
            else {"species_entry_id": self.reactant_entry.id}
        )
        lot_id = None if lot is None else self.lot(lot).id
        release_id = None if release is None else self.release(release).id
        return make_calculation(self.db, type=type_, lot_id=lot_id, software_release_id=release_id, **kwargs)

    def link(self, calculation, role, **path):
        _link(self.db, self.kinetics, calculation, role, **path)

    def read(self):
        response = get_reaction_kinetics(self.db, reaction_entry_id=self.entry.id, request=KineticsReadRequest())
        return response.records[0]

    def browse_energy_lot(self):
        return kinetics_energy_lot_ids(self.db, [self.kinetics.id])[self.kinetics.id]


def _force_index_scans(db_session):
    connection = db_session.connection()
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    connection.exec_driver_sql("SET LOCAL enable_bitmapscan = off")


def _reset_planner(db_session):
    connection = db_session.connection()
    connection.exec_driver_sql("SET LOCAL enable_seqscan = on")
    connection.exec_driver_sql("SET LOCAL enable_bitmapscan = on")


# ---------------------------------------------------------------------------
# A calculation that is not the transition state's is never reported as its
# ---------------------------------------------------------------------------


def test_reactant_freq_cited_as_fit_source_is_not_the_ts_freq(db_session):
    w = _World(db_session)
    reactant_freq = w.calc(CalculationType.freq, lot="reactant_lot", ts_entry=None)
    ts_freq = w.calc(CalculationType.freq, lot="ts_lot")
    w.link(reactant_freq, R.fit_source)
    w.link(ts_freq, R.freq)

    record = w.read()

    assert record.provenance.ts_freq_calculation_id == ts_freq.id
    assert record.levels.frequency.level_of_theory_id == w.lot("ts_lot").id


def test_no_ts_freq_is_borrowed_from_a_reactant(db_session):
    w = _World(db_session)
    w.link(w.calc(CalculationType.freq, lot="reactant_lot", ts_entry=None), R.fit_source)

    record = w.read()

    assert record.provenance.ts_freq_calculation_id is None
    assert record.levels.frequency is None


def test_reactant_opt_cited_as_fit_source_is_not_the_ts_opt(db_session):
    w = _World(db_session)
    reactant_opt = w.calc(CalculationType.opt, lot="reactant_lot", ts_entry=None)
    ts_opt = w.calc(CalculationType.opt, lot="ts_opt_lot")
    ts_sp = w.calc(CalculationType.sp, lot="ts_sp_lot")
    attach_dependency(db_session, parent=ts_opt, child=ts_sp, role=CalculationDependencyRole.single_point_on)
    w.link(reactant_opt, R.fit_source)
    w.link(ts_sp, R.ts_energy)

    record = w.read()

    assert record.provenance.ts_opt_calculation_id is None
    assert record.provenance.geometry_validation is None
    assert record.levels.geometry.level_of_theory_id == w.lot("ts_opt_lot").id


def test_freq_of_another_transition_state_is_not_reported(db_session):
    w = _World(db_session)
    other_freq = w.calc(CalculationType.freq, lot="other_lot", ts_entry=w.new_ts_entry())
    w.link(other_freq, R.fit_source)
    w.link(w.calc(CalculationType.sp, lot="ts_sp_lot"), R.ts_energy)

    record = w.read()

    assert record.provenance.ts_freq_calculation_id is None
    assert record.levels.frequency is None


def test_reaction_path_point_freq_is_not_a_ts_freq(db_session):
    w = _World(db_session)
    point_freq = w.calc(CalculationType.freq, lot="point_lot", ts_entry=None)
    w.link(point_freq, R.reaction_path_point, path_ordinal=1, path_coordinate_angstrom=2.5)

    record = w.read()

    assert record.provenance.ts_freq_calculation_id is None
    assert record.levels.frequency is None


def test_ts_opt_is_the_rates_own_when_a_loose_role_cites_it(db_session):
    w = _World(db_session)
    reactant_opt = w.calc(CalculationType.opt, lot="reactant_lot", ts_entry=None)
    ts_opt = w.calc(CalculationType.opt, lot="ts_opt_lot")
    w.link(reactant_opt, R.fit_source)
    w.link(ts_opt, R.fit_source)
    w.link(w.calc(CalculationType.sp, lot="ts_sp_lot"), R.ts_energy)

    record = w.read()

    assert record.provenance.ts_opt_calculation_id == ts_opt.id


# ---------------------------------------------------------------------------
# The browse row names the level the read serves
# ---------------------------------------------------------------------------


def test_browse_energy_level_ignores_a_reactant_opt(db_session):
    w = _World(db_session)
    reactant_opt = w.calc(CalculationType.opt, lot="reactant_lot", ts_entry=None)
    ts_opt = w.calc(CalculationType.opt, lot="ts_opt_lot")
    ts_freq = w.calc(CalculationType.freq, lot="ts_freq_lot")
    attach_dependency(db_session, parent=ts_opt, child=ts_freq, role=CalculationDependencyRole.freq_on)
    w.link(reactant_opt, R.fit_source)
    w.link(ts_freq, R.freq)

    record = w.read()

    expected = w.lot("ts_opt_lot").id
    assert record.levels.energy.level_of_theory_id == expected
    assert w.browse_energy_lot() == expected


def test_browse_energy_level_ignores_a_path_point_freq(db_session):
    w = _World(db_session)
    point_opt = w.calc(CalculationType.opt, lot="point_lot", ts_entry=None)
    point_freq = w.calc(CalculationType.freq, lot="point_lot", ts_entry=None)
    attach_dependency(db_session, parent=point_opt, child=point_freq, role=CalculationDependencyRole.freq_on)
    w.link(point_freq, R.reaction_path_point, path_ordinal=1, path_coordinate_angstrom=2.5)

    record = w.read()

    assert record.levels.energy is None
    assert w.browse_energy_lot() is None


def test_ts_energies_at_different_levels_are_ambiguous_in_the_read_and_the_browse(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.sp, lot="older_lot", release="16")
    newer = w.calc(CalculationType.sp, lot="newer_lot", release="09")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    record = w.read()

    assert record.levels.energy is None
    assert record.levels.energy_source == "ambiguous"
    assert record.levels.energy_software_release is None
    assert record.provenance.ts_sp_calculation_id == newer.id
    assert w.browse_energy_lot() is None


def test_an_energy_of_another_transition_state_is_not_pooled(db_session):
    w = _World(db_session)
    other = w.calc(CalculationType.sp, lot="other_lot", ts_entry=w.new_ts_entry())
    own = w.calc(CalculationType.sp, lot="own_lot")
    w.link(other, R.ts_energy)
    w.link(own, R.ts_energy)

    record = w.read()

    assert record.levels.energy is not None
    assert record.levels.energy.level_of_theory_id == w.lot("own_lot").id
    assert record.levels.energy_source == "sp"
    assert record.provenance.ts_sp_calculation_id == own.id
    assert w.browse_energy_lot() == w.lot("own_lot").id


def test_ambiguity_is_for_the_energy_only(db_session):
    w = _World(db_session)
    opt = w.calc(CalculationType.opt, lot="opt_lot")
    freq = w.calc(CalculationType.freq, lot="freq_lot")
    attach_dependency(db_session, parent=opt, child=freq, role=CalculationDependencyRole.freq_on)
    w.link(freq, R.freq)
    w.link(w.calc(CalculationType.sp, lot="one_lot"), R.ts_energy)
    w.link(w.calc(CalculationType.sp, lot="two_lot"), R.ts_energy)

    record = w.read()

    assert record.levels.energy_source == "ambiguous"
    assert record.levels.geometry.level_of_theory_id == w.lot("opt_lot").id
    assert record.levels.geometry_source == "opt"
    assert record.levels.frequency.level_of_theory_id == w.lot("freq_lot").id
    assert record.levels.frequency_source == "freq"
    assert record.provenance.ts_freq_calculation_id == freq.id
    assert record.provenance.ts_opt_calculation_id is None


def test_ts_energies_at_one_level_report_that_level(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.sp, lot="shared_lot")
    newer = w.calc(CalculationType.sp, lot="shared_lot")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    record = w.read()

    assert record.levels.energy.level_of_theory_id == w.lot("shared_lot").id
    assert record.levels.energy_source == "sp"
    assert record.provenance.ts_sp_calculation_id == newer.id
    assert w.browse_energy_lot() == w.lot("shared_lot").id


def test_ts_energies_at_one_level_and_one_release_report_that_release(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.sp, lot="shared_lot", release="16")
    newer = w.calc(CalculationType.sp, lot="shared_lot", release="16")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    release = w.read().levels.energy_software_release

    assert release is not None
    assert release.software_release_id == w.release("16").id


def test_ts_energies_at_one_level_in_different_releases_report_no_release(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.sp, lot="shared_lot", release="16")
    newer = w.calc(CalculationType.sp, lot="shared_lot", release="09")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    levels = w.read().levels

    assert levels.energy.level_of_theory_id == w.lot("shared_lot").id
    assert levels.energy_software_release is None


def test_a_null_level_ts_energy_does_not_hide_the_level_of_another(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.sp, lot="older_lot")
    newer = w.calc(CalculationType.sp, lot=None)
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    record = w.read()

    assert record.levels.energy.level_of_theory_id == w.lot("older_lot").id
    assert record.levels.energy_source == "sp"
    assert record.provenance.ts_sp_calculation_id == newer.id
    assert w.browse_energy_lot() == w.lot("older_lot").id


def test_ts_composites_at_different_levels_are_ambiguous(db_session):
    w = _World(db_session)
    older = w.calc(CalculationType.composite, lot="older_lot")
    newer = w.calc(CalculationType.composite, lot="newer_lot")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)

    record = w.read()

    assert record.levels.energy is None
    assert record.levels.energy_source == "ambiguous"
    assert record.provenance.ts_sp_calculation_id == newer.id
    assert w.browse_energy_lot() is None


def test_a_ts_composite_outranks_a_ts_single_point_at_another_level(db_session):
    w = _World(db_session)
    composite = w.calc(CalculationType.composite, lot="composite_lot")
    sp = w.calc(CalculationType.sp, lot="sp_lot")
    w.link(composite, R.ts_energy)
    w.link(sp, R.ts_energy)

    record = w.read()

    assert record.levels.energy.level_of_theory_id == w.lot("composite_lot").id
    assert record.levels.energy_source == "composite"
    assert w.browse_energy_lot() == w.lot("composite_lot").id


# ---------------------------------------------------------------------------
# The choice does not depend on the order the rows come back in
# ---------------------------------------------------------------------------


def _build_freq_tie(w):
    """Two freqs of the transition state, the dedicated-role one the newer, linked first."""
    loose = w.calc(CalculationType.freq, lot="loose_lot")
    dedicated = w.calc(CalculationType.freq, lot="dedicated_lot")
    w.link(dedicated, R.freq)
    w.link(loose, R.fit_source)
    return dedicated, lambda rec: rec.provenance.ts_freq_calculation_id


def _build_freq_tie_dedicated_older(w):
    """As above with the dedicated-role freq the older: the role still decides."""
    dedicated = w.calc(CalculationType.freq, lot="dedicated_lot")
    loose = w.calc(CalculationType.freq, lot="loose_lot")
    w.link(loose, R.fit_source)
    w.link(dedicated, R.freq)
    return dedicated, lambda rec: rec.provenance.ts_freq_calculation_id


def _build_ts_energy_tie(w):
    older = w.calc(CalculationType.sp, lot="older_lot")
    newer = w.calc(CalculationType.sp, lot="newer_lot")
    w.link(newer, R.ts_energy)
    w.link(older, R.ts_energy)
    return newer, lambda rec: rec.provenance.ts_sp_calculation_id


def _build_path_search_tie(w):
    older = w.calc(CalculationType.path_search, lot="older_lot")
    newer = w.calc(CalculationType.path_search, lot="newer_lot")
    w.link(newer, R.fit_source)
    w.link(older, R.fit_source)
    return newer, lambda rec: rec.provenance.path_search.calculation_id


def _build_irc_tie(w):
    older = w.calc(CalculationType.irc, lot="older_lot")
    newer = w.calc(CalculationType.irc, lot="newer_lot")
    w.link(newer, R.irc)
    w.link(older, R.irc)
    return newer, lambda rec: rec.provenance.irc["calculation_id"]


def _build_dedicated_irc_beats_newer_loose(w):
    dedicated = w.calc(CalculationType.irc, lot="older_lot")
    loose = w.calc(CalculationType.irc, lot="newer_lot")
    w.link(loose, R.fit_source)
    w.link(dedicated, R.irc)
    return dedicated, lambda rec: rec.provenance.irc["calculation_id"]


@pytest.mark.parametrize(
    "build",
    [
        _build_freq_tie,
        _build_freq_tie_dedicated_older,
        _build_ts_energy_tie,
        _build_path_search_tie,
        _build_irc_tie,
        _build_dedicated_irc_beats_newer_loose,
    ],
)
def test_choice_does_not_depend_on_the_plan(db_session, build):
    w = _World(db_session)
    expected, reported = build(w)

    assert reported(w.read()) == expected.id
    _force_index_scans(db_session)
    try:
        assert reported(w.read()) == expected.id
    finally:
        _reset_planner(db_session)


def test_the_planner_switch_reorders_an_unordered_read_of_the_citations(db_session):
    """Guard: without an ORDER BY the two planner settings give the citations in different orders."""
    w = _World(db_session)
    lower = w.calc(CalculationType.freq, lot="lower_lot")
    higher = w.calc(CalculationType.freq, lot="higher_lot")
    # The higher calculation id is linked first, so heap order and primary-key order differ.
    w.link(higher, R.freq)
    w.link(lower, R.fit_source)
    assert lower.id < higher.id

    def unordered():
        return [
            sc.calculation_id
            for sc in db_session.scalars(
                select(KineticsSourceCalculation).where(KineticsSourceCalculation.kinetics_id.in_([w.kinetics.id]))
            )
        ]

    db_session.expire_all()
    _reset_planner(db_session)
    default_order = unordered()
    _force_index_scans(db_session)
    db_session.expire_all()
    try:
        forced_order = unordered()
    finally:
        _reset_planner(db_session)
    assert sorted(default_order) == sorted(forced_order) == sorted([higher.id, lower.id])
    assert default_order != forced_order
