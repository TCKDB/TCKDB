"""A product record whose required source was withdrawn is not a selection candidate under ``curated``.

Each loader's population scan leaves it out of the population and out of every count, and lists it with the reason
``required_source_withdrawn``. Without a review floor the scan is what it was.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tckdb_schemas.kinetics_declarations import KineticsCoefficientBasis

from app.db.models.common import (
    KineticsDeterminationTargetKind,
    KineticsDirection,
    RecordReviewStatus,
    ThermoTargetKind,
)
from app.services.kinetics_selection import KineticsRequest, PressureKind, PressureRequest, TargetRequest
from app.services.kinetics_selection import loader as kinetics_loader
from app.services.network_selection import loader as network_loader
from app.services.scientific_read.profile import reset_current_read_profile
from app.services.statmech_selection import loader as statmech_loader
from app.services.thermo_selection import loader as thermo_loader
from app.services.thermo_selection.models import H298Request
from tests._approval_sources_world import (
    T,
    approve,
    approve_calculations,
    entry,
    extra_calculation,
    reaction_world,
)
from tests.services.network_selection._requests import channel_request
from tests.services.network_selection._world import add_solve, build_world, fit_spec
from tests.services.scientific_read._factories import make_kinetics, make_thermo_scalar, set_review
from tests.services.statmech_selection.test_service import build as build_statmech
from tests.services.structure_selection._support import curated

REASON = "required_source_withdrawn"
REJECTED = RecordReviewStatus.rejected


def _thermo(session):
    """``(scan, record id of the withdrawn one, record id of the sound one)``."""
    owner = entry(session)
    approve(session, T.species_entry, owner.id)
    approve(session, T.species, owner.species_id)
    withdrawn = make_thermo_scalar(session, species_entry=owner)
    (freq_id,) = approve_calculations(session, T.thermo, withdrawn.id, leave_roles=frozenset({"freq"}))
    approve(session, T.thermo, withdrawn.id)
    sound = make_thermo_scalar(session, species_entry=owner)
    approve_calculations(session, T.thermo, sound.id)
    approve(session, T.thermo, sound.id)
    set_review(session, record_type=T.calculation, record_id=freq_id, status=REJECTED)

    def scan():
        request = H298Request(target_kind=ThermoTargetKind.equilibrium_ensemble)
        found = thermo_loader.scan_population(session, species_entry_id=owner.id, request=request)
        return SimpleNamespace(
            population=set(found.population_ids),
            excluded=found.excluded,
            counted=found.considered,
            rows=found.total_rows,
            funnel_floor=found.removed_by_floor,
        )

    return scan, withdrawn.id, sound.id


_KINETICS = KineticsRequest(
    reactant_side=("spe_reactant",),
    direction=KineticsDirection.forward,
    target=TargetRequest(KineticsDeterminationTargetKind.whole_reaction),
    coefficient_basis=KineticsCoefficientBasis.elementary_coefficient,
    temperature_min_k=500.0,
    temperature_max_k=1500.0,
    pressure=PressureRequest(PressureKind.independent),
)


def _kinetics(session):
    reaction_entry, _ts, _tse = reaction_world(session)
    approve(session, T.reaction_entry, reaction_entry.id)
    withdrawn = make_kinetics(session, reaction_entry=reaction_entry)
    left = approve_calculations(session, T.kinetics, withdrawn.id, leave_roles=frozenset({"freq"}))
    approve(session, T.kinetics, withdrawn.id)
    sound = make_kinetics(session, reaction_entry=reaction_entry)
    approve_calculations(session, T.kinetics, sound.id)
    approve(session, T.kinetics, sound.id)
    for calculation_id in left:
        set_review(session, record_type=T.calculation, record_id=calculation_id, status=REJECTED)

    def scan():
        found = kinetics_loader.scan_population(session, reaction_entry_id=reaction_entry.id, request=_KINETICS)
        return SimpleNamespace(
            population=set(found.population_ids),
            excluded=found.excluded,
            counted=found.considered,
            rows=found.total_rows,
            funnel_floor=found.removed_by_floor,
        )

    return scan, withdrawn.id, sound.id


def _statmech(session):
    scene = build_statmech(session)
    owner = scene.world.entry
    approve(session, T.species_entry, owner.id)
    approve(session, T.species, owner.species_id)
    approve(session, T.statmech, scene.host.id)
    sound = build_statmech(session)
    approve(session, T.statmech, sound.host.id)
    set_review(session, record_type=T.calculation, record_id=scene.freq.id, status=REJECTED)
    sound_owner = sound.world.entry
    approve(session, T.species_entry, sound_owner.id)
    approve(session, T.species, sound_owner.species_id)

    def scan_of(which):
        def scan():
            found = statmech_loader.scan_population(
                session, request=which.request(), owner_id=which.world.entry.id
            )
            return SimpleNamespace(
                population=set(found.statmech_ids),
                excluded=found.excluded,
                counted=found.considered,
                rows=found.total,
                funnel_floor=found.removed_by_floor,
            )

        return scan

    return scan_of(scene), scene.host.id, None


def _network(session):
    world = build_world(session)
    withdrawn = add_solve(session, world, fits=[fit_spec("assoc", det="w")], review=RecordReviewStatus.not_reviewed)
    calculation = extra_calculation(
        session, T.network_solve, withdrawn.id, role="well_energy", owner={"species_entry_id": entry(session).id}
    )
    approve(session, T.network_solve, withdrawn.id)
    sound = add_solve(session, world, fits=[fit_spec("assoc", det="s")])
    set_review(session, record_type=T.calculation, record_id=calculation.id, status=REJECTED)

    def scan():
        found = network_loader.scan_population(session, request=channel_request(world))
        return SimpleNamespace(
            population=set(found.solve_ids),
            excluded=found.excluded,
            counted=found.considered,
            rows=found.total_rows,
            funnel_floor=found.removed_by_floor,
        )

    return scan, withdrawn.id, sound.id


KINDS = pytest.mark.parametrize("build", [_thermo, _kinetics, _statmech, _network], ids=["thermo", "kinetics", "statmech", "network"])


@KINDS
def test_curated_scan_excludes_a_withdrawn_record_with_the_reason(db_session, stamped_scientific, build):
    scan, withdrawn_id, sound_id = build(db_session)
    token = curated()
    try:
        found = scan()
    finally:
        reset_current_read_profile(token)

    assert withdrawn_id not in found.population
    assert (withdrawn_id, REASON) in [(i, reason) for i, _status, reason in found.excluded]
    if sound_id is not None:
        assert sound_id in found.population
        assert found.counted == 1 and found.rows == 1


@KINDS
def test_exploratory_scan_keeps_it(db_session, stamped_scientific, build):
    scan, withdrawn_id, sound_id = build(db_session)

    found = scan()

    assert withdrawn_id in found.population
    assert REASON not in {reason for _i, _s, reason in found.excluded}
