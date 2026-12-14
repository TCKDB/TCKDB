"""``kinetics_plog.term_index`` stays out of a stored digest while it holds 0, so no stored review of a PLOG record goes stale."""

from __future__ import annotations

from app.db.models.common import KineticsModelKind
from app.services.consistency.core import snapshot
from app.services.reproducibility_rubric import _mapped_columns
from app.services.snapshot_defaults import is_unchanged_default
from tests.services.scientific_read._factories import (
    attach_kinetics_plog_entry,
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
)


def _plog(session, **entry):
    reactant, product = make_species(session), make_species(session)
    reaction = make_chem_reaction(session, reactants=[reactant], products=[product])
    reaction_entry = make_reaction_entry(
        session,
        reaction=reaction,
        reactant_entries=[make_species_entry(session, reactant)],
        product_entries=[make_species_entry(session, product)],
    )
    kinetics = make_kinetics(session, reaction_entry=reaction_entry, model_kind=KineticsModelKind.plog)
    return attach_kinetics_plog_entry(session, kinetics=kinetics, entry_index=1, pressure_bar=1.0, a=1.0e10, **entry)


def test_term_zero_is_an_unchanged_default_and_a_later_term_is_not():
    """Kills: the column missing from the registry, which restales every stored review of a PLOG record."""
    assert is_unchanged_default("kinetics_plog", "term_index", 0)
    assert not is_unchanged_default("kinetics_plog", "term_index", 1)


def test_the_consistency_snapshot_of_a_plain_plog_entry_has_no_term_key_and_a_term_entry_has_one(db_session):
    """Kills: a digest that changes for every existing PLOG record, or that cannot tell the terms apart."""
    plain = _plog(db_session)
    assert plain.term_index == 0 and "term_index" not in snapshot(plain)
    in_term = _plog(db_session, term_index=2)
    assert snapshot(in_term)["term_index"] == 2


def test_the_reproducibility_snapshot_of_a_plain_plog_entry_has_no_term_key(db_session):
    """Kills: the reproducibility digest of existing records changing with the column."""
    plain = _plog(db_session)
    assert "term_index" not in _mapped_columns(plain)
    assert _mapped_columns(_plog(db_session, term_index=3))["term_index"] == 3
