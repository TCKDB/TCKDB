"""The ML exports state the licence of each line, and carry the notice a line derived from ORCA needs.

A line's licence is the strictest of every record and calculation it cites. The header's notices come from a pass over
the seed, so they can name a notice that no line ends up citing (a line left out by a filter); the summary's are exact.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import delete, event, select, update

from app.db.models.calculation import Calculation, CalculationOptResult
from app.db.models.common import CalculationType, SubmissionRecordType
from app.services.data_license import DEFAULT_DATA_LICENSE, NC_LICENSE, ORCA_NOTICE_KEY, ORCA_NOTICE_TEXT
from app.services.scientific_read.ml_dataset import MLFilters, iter_ml_reactions_ndjson, iter_ml_species_ndjson
from tests.services._orca_world import release_of
from tests.services.scientific_read._factories import (
    attach_geometry_atoms,
    attach_input_geometry,
    attach_sp_result,
    attach_thermo_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_geometry,
    make_kinetics,
    make_lot,
    make_reaction_entry,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
)
from tests.services.scientific_read.test_ml_dataset import _approve, _reactant_with_energy, _species_with_structure

ORCA_BLOCK = {"identifier": NC_LICENSE, "notice_key": ORCA_NOTICE_KEY, "derived_from_programs": ["ORCA"]}
PLAIN_BLOCK = {"identifier": DEFAULT_DATA_LICENSE, "notice_key": None, "derived_from_programs": []}


def _run_in(session, species_entry, program: str) -> None:
    session.execute(
        update(Calculation)
        .where(Calculation.species_entry_id == species_entry.id)
        .values(software_release_id=release_of(session, program).id)
    )
    session.expire_all()


@pytest.mark.parametrize(("program", "block"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_ml_species_line_states_its_licence(db_session, program, block):
    entry, *_ = _species_with_structure(db_session)
    _run_in(db_session, entry, program)
    parsed = [json.loads(line) for line in iter_ml_species_ndjson(db_session, species_refs=[entry.public_ref])]
    (record,) = [p for p in parsed if p["record_type"] == "ml_species"]
    assert record["license"] == block
    notices = {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT} if program == "ORCA" else {}
    assert parsed[0]["license_notices"] == notices
    assert parsed[-1]["license_notices"] == notices
    assert parsed[-1]["license_counts"] == {block["identifier"]: 1}


def test_ml_species_licence_is_the_strictest_of_its_calculations(db_session):
    """One ORCA calculation among others at the geometry makes the line non-commercial."""
    entry, *_ = _species_with_structure(db_session)
    _run_in(db_session, entry, "Gaussian")
    first = db_session.scalars(
        select(Calculation).where(Calculation.species_entry_id == entry.id).order_by(Calculation.id)
    ).first()
    db_session.execute(
        update(Calculation).where(Calculation.id == first.id).values(software_release_id=release_of(db_session, "ORCA").id)
    )
    db_session.expire_all()
    (record,) = [
        json.loads(line)
        for line in iter_ml_species_ndjson(db_session, species_refs=[entry.public_ref])
        if '"ml_species"' in line
    ]
    assert record["license"] == ORCA_BLOCK


def _orca_opt_gaussian_rest(session, entry, opt_lot):
    """Every calculation of the entry in Gaussian except the optimisation that produced the geometry, which is ORCA."""
    _run_in(session, entry, "Gaussian")
    session.execute(
        update(Calculation)
        .where(Calculation.species_entry_id == entry.id, Calculation.type == CalculationType.opt)
        .values(software_release_id=release_of(session, "ORCA").id)
    )
    session.expire_all()


def test_a_line_filtered_to_another_programs_level_still_carries_the_orca_geometry_licence(db_session):
    """The coordinates are the ORCA optimisation's output; the filter drops that calculation's energy block."""
    entry, _, _, opt_lot, sp_lot = _species_with_structure(db_session)
    _orca_opt_gaussian_rest(db_session, entry, opt_lot)
    parsed = [
        json.loads(line)
        for line in iter_ml_species_ndjson(
            db_session, species_refs=[entry.public_ref], filters=MLFilters(lot_ref=sp_lot.public_ref)
        )
    ]
    (record,) = [p for p in parsed if p["record_type"] == "ml_species"]
    assert [e["level_of_theory"]["label"] for e in record["energies"]] == ["ccsd(t)/cc-pvtz"]
    assert record["license"] == ORCA_BLOCK
    assert parsed[-1]["license_counts"] == {NC_LICENSE: 1}


def test_an_orca_optimisation_with_no_stored_energy_still_licenses_the_geometry(db_session):
    entry, _, _, opt_lot, _ = _species_with_structure(db_session)
    _orca_opt_gaussian_rest(db_session, entry, opt_lot)
    opt_id = db_session.scalar(
        select(Calculation.id).where(Calculation.species_entry_id == entry.id, Calculation.type == CalculationType.opt)
    )
    db_session.execute(delete(CalculationOptResult).where(CalculationOptResult.calculation_id == opt_id))
    db_session.expire_all()
    (record,) = [
        json.loads(line)
        for line in iter_ml_species_ndjson(db_session, species_refs=[entry.public_ref])
        if '"ml_species"' in line
    ]
    assert all(e["calculation_type"] != "opt" for e in record["energies"])
    assert record["license"] == ORCA_BLOCK


def test_the_same_geometry_without_orca_reads_the_default_under_a_filter(db_session):
    entry, _, _, opt_lot, sp_lot = _species_with_structure(db_session)
    _run_in(db_session, entry, "Gaussian")
    (record,) = [
        json.loads(line)
        for line in iter_ml_species_ndjson(
            db_session, species_refs=[entry.public_ref], filters=MLFilters(lot_ref=sp_lot.public_ref)
        )
        if '"ml_species"' in line
    ]
    assert record["license"] == PLAIN_BLOCK


def _reaction(session, *, product_thermo_program: str | None = None):
    """C + O -> CO with a transition state calculation, kinetics and an enthalpy of formation on each species.

    ``product_thermo_program`` runs the product's thermo evidence in that program, attached before it is approved.
    """
    lot = make_lot(session, method="wb97xd", basis="def2tzvp")
    e_a = _reactant_with_energy(session, "C", -40.0, lot, h298=-74.6)
    e_b = _reactant_with_energy(session, "O", -75.0, lot, h298=-241.8)
    if product_thermo_program is None:
        e_c = _reactant_with_energy(session, "CO", -115.05, lot, h298=-201.0)
    else:
        e_c = _reactant_with_energy(session, "CO", -115.05, lot)
        thermo = make_thermo_scalar(session, species_entry=e_c, backed=False)
        thermo.h298_kj_mol = -201.0
        attach_thermo_source_calculation(
            session,
            thermo=thermo,
            calculation=make_calculation(
                session,
                type=CalculationType.sp,
                species_entry_id=e_c.id,
                software_release_id=release_of(session, product_thermo_program).id,
            ),
        )
        _approve(session, SubmissionRecordType.thermo, thermo.id)
    chem = make_chem_reaction(session, reactants=[e_a.species, e_b.species], products=[e_c.species])
    entry = make_reaction_entry(session, reaction=chem, reactant_entries=[e_a, e_b], product_entries=[e_c])
    _approve(session, SubmissionRecordType.reaction_entry, entry.id)
    tse = make_transition_state_entry(session, transition_state=make_transition_state(session, reaction_entry=entry))
    geometry = make_geometry(session, natoms=2)
    attach_geometry_atoms(session, geometry=geometry, symbols=["C", "O"], coords=[[0.0, 0.0, 0.0], [0.0, 0.0, 1.4]])
    ts_calc = make_calculation(session, type=CalculationType.sp, transition_state_entry_id=tse.id, lot_id=lot.id)
    attach_input_geometry(session, calculation=ts_calc, geometry=geometry)
    attach_sp_result(session, calculation=ts_calc, electronic_energy_hartree=-114.95)
    kinetics = make_kinetics(session, reaction_entry=entry)
    _approve(session, SubmissionRecordType.kinetics, kinetics.id)
    return entry, (e_a, e_b, e_c), ts_calc


def _reaction_line(session, entry):
    parsed = [json.loads(line) for line in iter_ml_reactions_ndjson(session, reaction_refs=[entry.public_ref])]
    (record,) = [p for p in parsed if p["record_type"] == "ml_reaction"]
    return parsed[0], record, parsed[-1]


def test_ml_reaction_line_without_orca_reads_the_default(db_session):
    entry, *_ = _reaction(db_session)
    header, record, summary = _reaction_line(db_session, entry)
    assert record["license"] == PLAIN_BLOCK
    assert header["license_notices"] == summary["license_notices"] == {}
    assert summary["license_counts"] == {DEFAULT_DATA_LICENSE: 1}


def test_an_orca_transition_state_calculation_makes_the_reaction_line_non_commercial(db_session):
    entry, _, ts_calc = _reaction(db_session)
    db_session.execute(
        update(Calculation).where(Calculation.id == ts_calc.id).values(software_release_id=release_of(db_session, "ORCA").id)
    )
    db_session.expire_all()
    header, record, summary = _reaction_line(db_session, entry)
    assert record["license"] == ORCA_BLOCK
    assert header["license_notices"] == summary["license_notices"] == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    assert summary["license_counts"] == {NC_LICENSE: 1}


def test_an_orca_reactant_calculation_makes_the_reaction_line_non_commercial(db_session):
    entry, (e_a, *_), _ = _reaction(db_session)
    _run_in(db_session, e_a, "ORCA")
    assert _reaction_line(db_session, entry)[1]["license"] == ORCA_BLOCK


def test_delta_h298_is_licensed_by_the_thermo_it_is_summed_from(db_session):
    """The enthalpy of reaction cites no thermo ref on the line, yet it is computed from one."""
    entry, *_ = _reaction(db_session, product_thermo_program="ORCA")
    _, record, _ = _reaction_line(db_session, entry)
    assert record["delta_h298_kj_mol"] is not None
    assert record["license"] == ORCA_BLOCK


def test_delta_h298_from_other_programs_leaves_the_line_at_the_default(db_session):
    entry, *_ = _reaction(db_session, product_thermo_program="Gaussian")
    _, record, _ = _reaction_line(db_session, entry)
    assert record["delta_h298_kj_mol"] is not None
    assert record["license"] == PLAIN_BLOCK


def test_the_lines_of_a_batch_are_licensed_by_one_statement(db_session):
    """One statement for the header's seed pass and one for the lines, however many lines there are."""
    entries = [_species_with_structure(db_session, smiles=smiles)[0] for smiles in ("O", "C", "N")]
    assert len({e.id for e in entries}) == 3
    seen: list[str] = []

    def count(conn, cursor, statement, params, *_):
        if "walk(root_key" in statement:
            seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", count)
    try:
        lines = list(iter_ml_species_ndjson(db_session, species_refs=[e.public_ref for e in entries]))
    finally:
        event.remove(bind, "before_cursor_execute", count)
    assert sum('"ml_species"' in line for line in lines) == 3
    assert len(seen) == 2
