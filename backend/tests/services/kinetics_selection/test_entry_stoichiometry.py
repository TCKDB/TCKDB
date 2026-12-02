"""Selection reads a rate's stoichiometry from its reaction entry's own participants, never from the graph reaction."""

from __future__ import annotations

from app.db.models.common import KineticsDirection, RecordReviewStatus
from app.services.kinetics_selection.loader import normalize_rows
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
)


def _normalised(session, entry, direction=KineticsDirection.forward):
    row = make_kinetics(session, reaction_entry=entry, direction=direction)
    return normalize_rows(session, entry, [row], {row.id: RecordReviewStatus.approved})[row.id]


def test_an_entry_written_the_other_way_round_gives_its_own_stoichiometry(db_session):
    """Graph reaction 2 CH3 -> C2H6; the entry is written C2H6 -> 2 CH3."""
    ch3 = make_species_entry(db_session, make_species(db_session, smiles="[CH3]", multiplicity=2, inchi_key=next_inchi_key("ESA")))
    c2h6 = make_species_entry(db_session, make_species(db_session, smiles="CC", multiplicity=1, inchi_key=next_inchi_key("ESB")))
    reaction = make_chem_reaction(db_session, reactants=[ch3.species, ch3.species], products=[c2h6.species])
    entry = make_reaction_entry(db_session, reaction=reaction, reactant_entries=[c2h6], product_entries=[ch3, ch3])

    candidate = _normalised(db_session, entry)

    assert candidate.reactant_stoichiometries == (1,)
    assert candidate.product_stoichiometries == (2,)


def test_two_entries_of_one_species_are_counted_once_each(db_session):
    """Graph reaction 2 X -> Y; the entry consumes two different entries of X."""
    species = make_species(db_session, smiles="CC=CC", multiplicity=1, inchi_key=next_inchi_key("ESC"))
    z_entry = make_species_entry(db_session, species, stereo_label="Z")
    e_entry = make_species_entry(db_session, species, stereo_label="E")
    assert z_entry.id != e_entry.id
    dimer = make_species_entry(db_session, make_species(db_session, smiles="CC1C(C)C(C)C1C", multiplicity=1, inchi_key=next_inchi_key("ESD")))
    reaction = make_chem_reaction(db_session, reactants=[species, species], products=[dimer.species])
    entry = make_reaction_entry(db_session, reaction=reaction, reactant_entries=[z_entry, e_entry], product_entries=[dimer])

    candidate = _normalised(db_session, entry)

    assert candidate.reactant_stoichiometries == (1, 1)
    assert candidate.product_stoichiometries == (1,)
