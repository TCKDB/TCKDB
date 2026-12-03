"""Under the bundle's ``reaction`` scope, a transition state serves the entry written the other way round."""

from __future__ import annotations

from app.db.models.common import SpeciesEntryStateKind
from app.services.kinetics_ts_scope import transition_state_belongs_to_rate
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
)


def test_a_transition_state_of_the_mirror_written_entry_is_accepted_under_the_reaction_scope(db_session):
    h_species = make_species(db_session, smiles="[H]", multiplicity=2, inchi_key=next_inchi_key("TSH"))
    h2_species = make_species(db_session, smiles="[H][H]", multiplicity=1, inchi_key=next_inchi_key("TSI"))
    h = make_species_entry(db_session, h_species)
    h2 = make_species_entry(db_session, h2_species)
    other_h2 = make_species_entry(
        db_session, h2_species, electronic_state_kind=SpeciesEntryStateKind.excited, electronic_state_label="B"
    )
    assert other_h2.id != h2.id
    association = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[h_species, h_species], products=[h2_species]),
        reactant_entries=[h, h],
        product_entries=[h2],
    )
    dissociation = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[h2_species], products=[h_species, h_species]),
        reactant_entries=[h2],
        product_entries=[h, h],
    )
    other_structure = make_reaction_entry(
        db_session, reaction=association.reaction, reactant_entries=[other_h2], product_entries=[h, h]
    )
    assert dissociation.reaction_id == association.reaction_id == other_structure.reaction_id
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=association), multiplicity=1
    )
    db_session.flush()

    def belongs(entry, scope):
        return transition_state_belongs_to_rate(db_session, ts_entry.id, entry, scope)

    assert belongs(association, "entry") is True
    assert belongs(association, "reaction") is True
    assert belongs(dissociation, "reaction") is True
    assert belongs(dissociation, "entry") is False
    # The same reaction through another species entry is another structure: its transition state is not this one.
    assert belongs(other_structure, "reaction") is False
