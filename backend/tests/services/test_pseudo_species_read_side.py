"""A pseudo-species' label is never read as a structure on the read, export and advisory side.

``O`` is water and ``CO`` is methanol as SMILES; as a pseudo label they name neither, so no formula, composition or
atom count may be derived from them.
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy.orm import Session

from app.db.models.common import MoleculeKind
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.consistency.stoichiometry import (
    UNUSABLE_SPECIES_COMPOSITION,
    entry_facts,
    species_scope_reason,
)
from app.services.species_resolution import resolve_species_entry
from app.services.statmech_selection.loader import load_subject as load_statmech_subject
from app.services.thermo_selection.loader import load_subject, molecular_formula
from tests.services.scientific_read._factories import make_species, make_species_entry


@contextmanager
def _rolled_back_session(db_engine):
    with Session(db_engine) as session:
        trans = session.begin()
        try:
            yield session
        finally:
            trans.rollback()


def _entry(session, label, *, kind="pseudo", charge=0, multiplicity=3):
    entry = resolve_species_entry(
        session,
        SpeciesEntryIdentityPayload(molecule_kind=kind, smiles=label, charge=charge, multiplicity=multiplicity),
    )
    session.flush()
    return entry


@pytest.mark.parametrize("label", ["O", "CO"])
def test_a_pseudo_with_a_parsable_label_is_out_of_scope_for_the_advisory_checks(db_engine, label):
    with _rolled_back_session(db_engine) as session:
        entry = _entry(session, label)
        assert entry.species.kind == MoleculeKind.pseudo
        facts = entry_facts(entry)
        assert (facts.parsed, facts.composition, facts.has_dummy_atoms) == (False, None, False)
        assert species_scope_reason(entry) == UNUSABLE_SPECIES_COMPOSITION


def test_a_molecule_with_the_same_text_keeps_its_composition(db_engine):
    with _rolled_back_session(db_engine) as session:
        entry = _entry(session, "O", kind="molecule", multiplicity=1)
        assert entry_facts(entry).composition == {"O": 1, "H": 2}
        assert species_scope_reason(entry) is None


def test_the_thermo_selection_subject_has_no_formula_for_a_pseudo(db_engine):
    assert molecular_formula("CO", MoleculeKind.pseudo) is None
    assert molecular_formula("CO", MoleculeKind.molecule) == "CH4O"
    with _rolled_back_session(db_engine) as session:
        pseudo = _entry(session, "CO")
        molecule = _entry(session, "CO", kind="molecule", multiplicity=1)
        assert load_subject(session, pseudo.id)[1].molecular_formula is None
        assert load_subject(session, molecule.id)[1].molecular_formula == "CH4O"


def test_a_pseudo_label_is_not_an_atom_count_for_the_statmech_subject(db_engine):
    from app.services.statmech_selection.vocabulary import OwnerKind

    with _rolled_back_session(db_engine) as session:
        pseudo = _entry(session, "O")
        molecule = _entry(session, "O", kind="molecule", multiplicity=1)
        # ``O`` is one heavy atom but three atoms with its hydrogens; the pseudo's count is unknown, not one.
        assert load_statmech_subject(session, OwnerKind.species_entry, pseudo.id).is_atom is None
        assert load_statmech_subject(session, OwnerKind.species_entry, molecule.id).is_atom is False


def test_the_served_formula_of_a_pseudo_is_null_and_it_matches_no_formula_filter(client, db_session):
    pseudo = make_species(db_session, smiles="CO", kind=MoleculeKind.pseudo, multiplicity=3)
    make_species_entry(db_session, pseudo)

    by_formula = client.get("/api/v1/scientific/species/search?formula=CH4O")
    assert by_formula.status_code == 200, by_formula.text
    assert pseudo.public_ref not in {r["species_ref"] for r in by_formula.json()["records"]}

    by_key = client.get(f"/api/v1/scientific/species/search?inchi_key={pseudo.inchi_key}")
    assert by_key.status_code == 200, by_key.text
    served = [r for r in by_key.json()["records"] if r["species_ref"] == pseudo.public_ref]
    assert [r["formula"] for r in served] == [None], by_key.text


def test_a_pseudo_label_is_not_a_heavy_atom_count_in_browse(db_session):
    from app.schemas.reads.scientific_species import SpeciesBrowseRequest
    from app.services.scientific_read.species import browse_species

    pseudo = make_species(db_session, smiles="CO", kind=MoleculeKind.pseudo, multiplicity=3)
    methanol = make_species(db_session, smiles="CO", kind=MoleculeKind.molecule, multiplicity=1)

    for request in (SpeciesBrowseRequest(max_heavy_atoms=2), SpeciesBrowseRequest(min_heavy_atoms=2)):
        returned = {r.species_id for r in browse_species(db_session, request).records}
        assert methanol.id in returned
        assert pseudo.id not in returned
