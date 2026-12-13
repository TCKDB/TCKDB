"""The batch lookup of held identity records answers as the single-record lookup does."""

from __future__ import annotations

from app.db.models.common import SubmissionRecordType
from app.services.identity_dependents import identity_records_held_by
from tests._approval_sources_world import entry, reaction_world
from tests.services.scientific_read._factories import (
    make_applied_energy_correction,
    make_energy_correction_scheme,
    make_kinetics,
    make_thermo_scalar,
)

T = SubmissionRecordType


def test_batch_lookup_matches_the_single_record_lookup(db_session) -> None:
    from app.services.identity_dependents import identity_records_held_by_many

    species_entry = entry(db_session)
    thermo = make_thermo_scalar(db_session, species_entry=species_entry)
    reaction_entry, _ts, tse = reaction_world(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    correction = make_applied_energy_correction(
        db_session, target_transition_state_entry=tse, scheme=make_energy_correction_scheme(db_session)
    )
    keys = [
        (T.thermo, thermo.id),
        (T.kinetics, kinetics.id),
        (T.applied_energy_correction, correction.id),
        (T.species_entry, species_entry.id),
    ]

    batch = identity_records_held_by_many(db_session, keys)

    for key in keys:
        assert batch.get(key, set()) == identity_records_held_by(db_session, record_type=key[0], record_id=key[1])
    assert batch[(T.applied_energy_correction, correction.id)] == {(T.transition_state_entry, tse.id)}
    assert (T.species_entry, species_entry.id) in batch[(T.thermo, thermo.id)]
