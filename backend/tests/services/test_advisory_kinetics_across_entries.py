"""The thermo-kinetics check on a rate and its reverse that sit on one entry or on two entries written opposite ways.

H2 <-> 2 H at 700 K and 1 bar, with thermo that makes Kp = 1: Kc is 0.0171818 kmol/m3 for the dissociation and
58.2012 m3/kmol for the association.
"""

from __future__ import annotations

from math import log

import pytest

from app.db.models.kinetics import Kinetics
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.services.consistency.kinetics import compare_kinetics
from tests.services.test_advisory_numerical import R, _details, _thermo

KC_DISSOCIATION = 0.0171818
KC_ASSOCIATION = 58.2012
K_DISSOCIATION_700 = 15.8944
K_ASSOCIATION_700 = 925.071


@pytest.fixture
def world():
    molecule = _thermo(1, cp_r=2, entropy_constant=0)
    atom = _thermo(2, cp_r=1, entropy_constant=0, smiles="[H]")

    def entry(key, written):
        row = ReactionEntry(id=key, public_ref=f"re_test_{key}", reaction_id=7)
        row.structure_participants = [
            ReactionEntryStructureParticipant(
                species_entry_id=thermo.species_entry_id, species_entry=thermo.species_entry, role=role, participant_index=index
            )
            for thermo, role, index in written
        ]
        return row

    dissociation = entry(1, ((molecule, "reactant", 1), (atom, "product", 1), (atom, "product", 2)))
    association = entry(2, ((atom, "reactant", 1), (atom, "reactant", 2), (molecule, "product", 1)))
    return dissociation, association, {1: molecule, 2: atom}


_KEYS = iter(range(1, 1000))


def _rate(entry, direction, *, dissociates, scale=1.0):
    """A rate of the dissociation (2 T^0.5 exp(-7 kJ/mol / RT) per s) or of the association it implies at Kp = 1."""
    key = next(_KEYS)
    a, n, units = (2.0, 0.5, "per_s") if dissociates else (2.0 * R / 100000.0, 1.5, "m3_mol_s")
    return Kinetics(
        id=key, public_ref=f"kin_test_{key}", reaction_entry_id=entry.id, reaction_entry=entry, direction=direction,
        model_kind="modified_arrhenius", a=a * scale, n=n, ea_kj_mol=7.0, a_units=units, is_third_body=False,
        tmin_k=200, tmax_k=3000, pressure_context="high_p_limit", degeneracy_convention="already_applied",
    )


def _row(target, other, thermo):
    (row,) = _details(compare_kinetics(target, other, thermo, temperature_grid=[700]), "temperature_k")
    return row


def _assert_dissociation(row, residual=0.0):
    assert row["reason"] is None
    assert row["equilibrium_kc"] == pytest.approx(KC_DISSOCIATION, rel=1e-5)
    assert row["k_forward"] == pytest.approx(K_DISSOCIATION_700, rel=1e-5)
    assert row["log_ratio_residual"] == pytest.approx(residual, abs=1e-9)


def _assert_association(row, residual=0.0, scale=1.0):
    assert row["reason"] is None
    assert row["equilibrium_kc"] == pytest.approx(KC_ASSOCIATION, rel=1e-5)
    assert row["k_forward"] == pytest.approx(K_ASSOCIATION_700 * scale, rel=1e-5)
    assert row["log_ratio_residual"] == pytest.approx(residual, abs=1e-9)


def test_a_rate_and_its_reverse_on_one_entry(world):
    dissociation, _, thermo = world
    down = _rate(dissociation, "forward", dissociates=True)
    up = _rate(dissociation, "reverse", dissociates=False)
    _assert_dissociation(_row(down, up, thermo))
    _assert_association(_row(up, down, thermo))


def test_a_rate_and_its_reverse_on_two_entries_written_opposite_ways(world):
    dissociation, association, thermo = world
    down = _rate(dissociation, "forward", dissociates=True)
    up = _rate(association, "forward", dissociates=False)
    _assert_dissociation(_row(down, up, thermo))
    _assert_association(_row(up, down, thermo))


def test_the_target_may_be_written_either_way(world):
    dissociation, association, thermo = world
    up = _rate(association, "forward", dissociates=False)
    _assert_dissociation(_row(_rate(dissociation, "forward", dissociates=True), up, thermo))
    _assert_dissociation(_row(_rate(association, "reverse", dissociates=True), up, thermo))


def test_both_rates_stored_as_the_reverse_of_their_entries(world):
    dissociation, association, thermo = world
    down = _rate(association, "reverse", dissociates=True)
    up = _rate(dissociation, "reverse", dissociates=False)
    _assert_dissociation(_row(down, up, thermo))
    _assert_association(_row(up, down, thermo))


def test_a_supplied_reverse_fifty_percent_too_fast_changes_sign_when_the_roles_swap(world):
    dissociation, association, thermo = world
    down = _rate(dissociation, "forward", dissociates=True)
    fast_up = _rate(association, "forward", dissociates=False, scale=1.5)
    _assert_dissociation(_row(down, fast_up, thermo), residual=-log(1.5))
    _assert_association(_row(fast_up, down, thermo), residual=log(1.5), scale=1.5)
    assert log(1.5) == pytest.approx(0.405465, abs=1e-6)


def test_two_rates_running_the_same_way_on_two_entries_are_refused(world):
    dissociation, association, thermo = world
    down = _rate(dissociation, "forward", dissociates=True)
    also_down = _rate(association, "reverse", dissociates=True)
    row = _row(down, also_down, thermo)
    assert row["reason"] == "not_opposite_directions"
    assert "equilibrium_kc" not in row
