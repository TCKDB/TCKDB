"""``levels`` names the program that ran each role, from the calculations the record itself links.

``geometry_software_release``, ``frequency_software_release`` and ``energy_software_release`` are the software release
of the calculations that supplied that level. A program is never taken from another role or from a record the read does
not link, and is ``null`` when the level is, when no supplier records a program, or when the suppliers disagree.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    KineticsCalculationRole,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
)
from app.db.models.kinetics import KineticsSourceCalculation
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.services.scientific_read.kinetics import get_reaction_kinetics
from tests.api.test_api_composite_program_run import _composite, _deposit_conformer, _thermo_payload
from tests.services.scientific_read._backing import withhold_added_if_product
from tests.services.scientific_read._factories import (
    attach_dependency,
    attach_statmech_source_calculation,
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

make_statmech = unbacked(make_statmech)
make_thermo_scalar = unbacked(make_thermo_scalar)
make_kinetics = unbacked(make_kinetics)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

R = StatmechCalculationRole
ROLES = ("geometry", "frequency", "energy")


def _programs(levels: dict) -> dict:
    """``{role: "name version" | None}`` of a ``levels`` block, after checking the invariant that holds for every read.

    A role never has a program while its level is null: a program with no level would be a program borrowed from
    somewhere else.
    """
    out = {}
    for role in ROLES:
        program = levels[f"{role}_software_release"]
        assert program is None or levels[role] is not None, f"{role} has a program but no level: {levels}"
        out[role] = None if program is None else f"{program['software']} {program['version']}"
    return out


def _world(db_session):
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("PRG")))
    lots = SimpleNamespace(
        opt=make_lot(db_session, method="wb97xd", basis="def2tzvp"),
        sp=make_lot(db_session, method="dlpno-ccsd(t)-f12", basis="cc-pvtz-f12"),
    )
    gaussian = make_software_release(db_session, name="gaussian", version="16")
    orca = make_software_release(db_session, name="orca", version="6.0.0")
    return entry, lots, gaussian, orca


def _calc(db_session, entry, ctype, lot, release):
    return make_calculation(
        db_session,
        type=ctype,
        species_entry_id=entry.id,
        lot_id=lot.id,
        software_release_id=None if release is None else release.id,
    )


def _statmech(db_session, entry, links, *, approve=False):
    sm = make_statmech(db_session, species_entry=entry)
    for calc, role in links:
        attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc, role=role)
    if approve:
        set_review(db_session, record_type=SubmissionRecordType.statmech, record_id=sm.id, status=RecordReviewStatus.approved)
    return sm


def _composite_chain(db_session):
    """A statmech with a Gaussian 16 opt and freq and an ORCA 6 single point, as a composite deposit has."""
    entry, lots, gaussian, orca = _world(db_session)
    opt = _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    freq = _calc(db_session, entry, CalculationType.freq, lots.opt, gaussian)
    sp = _calc(db_session, entry, CalculationType.sp, lots.sp, orca)
    sm = _statmech(db_session, entry, [(opt, R.opt), (freq, R.freq), (sp, R.sp)])
    return entry, sm, SimpleNamespace(opt=opt, freq=freq, sp=sp, gaussian=gaussian, orca=orca)


def _statmech_levels(client, sm, profile="exploratory"):
    r = client.get(f"/api/v1/scientific/statmech/{sm.public_ref}", params={"profile": profile})
    assert r.status_code == 200, r.text
    return r.json()["record"]["levels"]


def _thermo_levels(client, entry, profile="exploratory"):
    r = client.get(f"/api/v1/scientific/species-entries/{entry.id}/thermo", params={"profile": profile})
    assert r.status_code == 200, r.text
    return [record["levels"] for record in r.json()["records"]]


def test_each_role_reads_the_program_that_ran_it(client, db_session):
    """Geometry and frequency in Gaussian 16, energy in ORCA 6: the statmech read and a thermo that inherits it agree.

    Kills: one program for all roles (the energy job's, or the first calculation's), and a thermo that does not carry
    the program of the roles it takes from its statmech.
    """
    entry, sm, calcs = _composite_chain(db_session)
    make_thermo_scalar(db_session, species_entry=entry, statmech_id=sm.id)

    expected = {"geometry": "gaussian 16", "frequency": "gaussian 16", "energy": "orca 6.0.0"}
    levels = _statmech_levels(client, sm)
    assert _programs(levels) == expected
    assert levels["geometry_software_release"]["software_release_ref"] == calcs.gaussian.public_ref
    assert levels["energy_software_release"]["software_release_ref"] == calcs.orca.public_ref

    (thermo,) = _thermo_levels(client, entry)
    assert _programs(thermo) == expected
    assert thermo["energy_software_release"]["software_release_ref"] == calcs.orca.public_ref


def test_a_thermo_reads_the_program_of_its_own_source_calculations(client, db_session):
    """A thermo that links its calculations itself, with no statmech. Kills: reading programs only through a statmech."""
    from app.db.models.common import ThermoCalculationRole
    from app.db.models.thermo import ThermoSourceCalculation

    entry, lots, gaussian, orca = _world(db_session)
    opt = _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    sp = _calc(db_session, entry, CalculationType.sp, lots.sp, orca)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    for calc, role in ((opt, ThermoCalculationRole.opt), (sp, ThermoCalculationRole.sp)):
        db_session.add(ThermoSourceCalculation(thermo_id=thermo.id, calculation_id=calc.id, role=role))
    db_session.flush()

    (levels,) = _thermo_levels(client, entry)
    assert _programs(levels) == {"geometry": "gaussian 16", "frequency": None, "energy": "orca 6.0.0"}


def test_a_role_with_no_linked_calculation_reads_null(client, db_session):
    """An sp-only statmech has only an energy program; a statmech with no links has none. Kills: filling a role from
    the energy job or from the entry's other calculations."""
    entry, lots, gaussian, orca = _world(db_session)
    # A Gaussian opt on the same entry that this record does not link: it must not become the geometry program.
    _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    sp = _calc(db_session, entry, CalculationType.sp, lots.sp, orca)
    sp_only = _statmech(db_session, entry, [(sp, R.sp)])
    unlinked = _statmech(db_session, entry, [])

    assert _programs(_statmech_levels(client, sp_only)) == {"geometry": None, "frequency": None, "energy": "orca 6.0.0"}
    assert _programs(_statmech_levels(client, unlinked)) == {"geometry": None, "frequency": None, "energy": None}


def test_a_calculation_without_a_recorded_program_reads_null_for_its_role(client, db_session):
    entry, lots, gaussian, _ = _world(db_session)
    opt = _calc(db_session, entry, CalculationType.opt, lots.opt, None)
    freq = _calc(db_session, entry, CalculationType.freq, lots.opt, gaussian)
    sm = _statmech(db_session, entry, [(opt, R.opt), (freq, R.freq)])
    assert _programs(_statmech_levels(client, sm)) == {"geometry": None, "frequency": "gaussian 16", "energy": None}


def test_suppliers_that_ran_in_different_programs_give_no_program_but_keep_the_level(client, db_session):
    """Two optimisations at one level, one in Gaussian and one in ORCA: no single program ran the geometry.

    Kills: picking the lowest-id calculation's program.
    """
    entry, lots, gaussian, orca = _world(db_session)
    first = _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    second = _calc(db_session, entry, CalculationType.opt, lots.opt, orca)
    sm = _statmech(db_session, entry, [(first, R.opt), (second, R.opt)])
    levels = _statmech_levels(client, sm)
    assert levels["geometry"]["method"] == "wb97xd"
    assert levels["geometry_software_release"] is None

    same = _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    agreeing = _statmech(db_session, entry, [(first, R.opt), (same, R.opt)])
    assert _programs(_statmech_levels(client, agreeing))["geometry"] == "gaussian 16"


@pytest.mark.usefixtures("evidence_rule_only")
def test_a_rejected_energy_job_gives_no_energy_program_under_curated_and_never_the_opts(client, db_session):
    """Curated withholds the rejected single point, so the energy level is null and so is its program.

    Kills: showing the program of a withheld job, and filling the energy program from the optimisation.
    """
    entry, lots, gaussian, orca = _world(db_session)
    opt = _calc(db_session, entry, CalculationType.opt, lots.opt, gaussian)
    freq = _calc(db_session, entry, CalculationType.freq, lots.opt, gaussian)
    sp = _calc(db_session, entry, CalculationType.sp, lots.sp, orca)
    set_review(db_session, record_type=SubmissionRecordType.calculation, record_id=sp.id, status=RecordReviewStatus.rejected)
    sm = _statmech(db_session, entry, [(opt, R.opt), (freq, R.freq), (sp, R.sp)])
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=sm.id)
    set_review(db_session, record_type=SubmissionRecordType.statmech, record_id=sm.id, status=RecordReviewStatus.approved)
    set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=RecordReviewStatus.approved)
    withhold_added_if_product(db_session, SubmissionRecordType.statmech, sm.id)
    withhold_added_if_product(db_session, SubmissionRecordType.thermo, thermo.id)

    exploratory = _statmech_levels(client, sm)
    assert _programs(exploratory)["energy"] == "orca 6.0.0"
    for levels in (_statmech_levels(client, sm, "curated"), *_thermo_levels(client, entry, "curated")):
        assert levels["energy"] is None and levels["energy_software_release"] is None
        assert _programs(levels)["geometry"] == "gaussian 16"


def test_a_composite_recipe_level_takes_the_program_of_the_composite_calculation(client):
    """The recipe's internal geometry and frequency levels came from the linked composite job, so its program is theirs."""
    resp = _deposit_conformer(client, primary=_composite())
    assert resp.status_code == 201, resp.text
    composite_id = resp.json()["primary_calculation"]["calculation_id"]
    thermo = client.post("/api/v1/uploads/thermo", json=_thermo_payload([(composite_id, "composite")]))
    assert thermo.status_code == 201, thermo.text
    entry_id = thermo.json()["species_entry_id"]

    (levels,) = [r["levels"] for r in client.get(f"/api/v1/scientific/species-entries/{entry_id}/thermo").json()["records"]]
    assert levels["geometry_source"] == "composite_recipe"
    assert _programs(levels) == {"geometry": "Gaussian 16", "frequency": "Gaussian 16", "energy": "Gaussian 16"}


def _kinetics_chain(db_session, *, declare_energy=False, with_chain=True):
    """A kinetics record citing a Gaussian TS freq (with a Gaussian ``freq_on`` parent opt) and an ORCA TS single point."""
    entry, lots, gaussian, orca = _world(db_session)
    reactant = make_species(db_session, smiles="A", inchi_key=next_inchi_key("KPA"))
    product = make_species(db_session, smiles="B", inchi_key=next_inchi_key("KPB"))
    reaction_entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant], products=[product]),
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    chain = SimpleNamespace(entry=reaction_entry, kinetics=kinetics, gaussian=gaussian, orca=orca)
    if declare_energy:
        kinetics.energy_level_of_theory_id = lots.sp.id
        db_session.flush()
    if not with_chain:
        return chain
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=reaction_entry)
    )

    def ts_calc(ctype, lot, release):
        return make_calculation(
            db_session,
            type=ctype,
            transition_state_entry_id=ts_entry.id,
            lot_id=lot.id,
            software_release_id=release.id,
        )

    opt = ts_calc(CalculationType.opt, lots.opt, gaussian)
    freq = ts_calc(CalculationType.freq, lots.opt, gaussian)
    sp = ts_calc(CalculationType.sp, lots.sp, orca)
    attach_dependency(db_session, parent=opt, child=freq, role=CalculationDependencyRole.freq_on)
    attach_dependency(db_session, parent=opt, child=sp, role=CalculationDependencyRole.single_point_on)
    for calc, role in ((freq, KineticsCalculationRole.freq), (sp, KineticsCalculationRole.ts_energy)):
        db_session.add(KineticsSourceCalculation(kinetics_id=kinetics.id, calculation_id=calc.id, role=role))
    db_session.flush()
    chain.opt, chain.freq, chain.sp = opt, freq, sp
    return chain


def _kinetics_levels(db_session, chain):
    response = get_reaction_kinetics(db_session, reaction_entry_id=chain.entry.id, request=KineticsReadRequest())
    return response.records[0].levels.model_dump(mode="json")


def test_a_kinetics_record_reads_the_program_of_its_ts_chain(db_session):
    chain = _kinetics_chain(db_session)
    levels = _kinetics_levels(db_session, chain)
    assert _programs(levels) == {"geometry": "gaussian 16", "frequency": "gaussian 16", "energy": "orca 6.0.0"}
    assert levels["energy_software_release"]["software_release_ref"] == chain.orca.public_ref


def test_a_kinetics_record_without_a_ts_chain_has_no_programs(db_session):
    levels = _kinetics_levels(db_session, _kinetics_chain(db_session, with_chain=False))
    assert _programs(levels) == {"geometry": None, "frequency": None, "energy": None}


def test_a_kinetics_energy_that_falls_back_to_the_opt_reads_the_opts_program(db_session):
    """With no single point cited the energy level is the opt's, so its program is the opt's (Gaussian)."""
    chain = _kinetics_chain(db_session)
    db_session.query(KineticsSourceCalculation).filter_by(calculation_id=chain.sp.id).delete()
    db_session.flush()
    levels = _kinetics_levels(db_session, chain)
    assert levels["energy_source"] == "opt"
    assert _programs(levels)["energy"] == "gaussian 16"


@pytest.mark.usefixtures("evidence_rule_only")
def test_a_kinetics_energy_withheld_under_curated_loses_its_program_with_its_level(client, db_session):
    chain = _kinetics_chain(db_session)
    set_review(db_session, record_type=SubmissionRecordType.calculation, record_id=chain.sp.id, status=RecordReviewStatus.rejected)
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=chain.kinetics.id, status=RecordReviewStatus.approved)
    withhold_added_if_product(db_session, SubmissionRecordType.kinetics, chain.kinetics.id)
    r = client.get(f"/api/v1/scientific/reaction-entries/{chain.entry.id}/kinetics", params={"profile": "curated"})
    assert r.status_code == 200, r.text
    (record,) = r.json()["records"]
    levels = record["levels"]
    assert levels["energy"] is None and levels["energy_software_release"] is None
    assert _programs(levels)["geometry"] == "gaussian 16"
