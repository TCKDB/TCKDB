"""The surface key of a network state, and that storing it leaves a network's assessment unchanged."""

from __future__ import annotations

import hashlib
import re

import pytest

from app.db.models.common import MoleculeKind, NetworkStateKind, SubmissionRecordType
from app.services.network_surface import SURFACE_KEY_PATTERN, SurfaceUndetermined, state_surface_key
from app.services.reproducibility_rubric import evaluate_reproducibility
from tests.services.scientific_read._factories import (
    attach_network_state_participant,
    make_network,
    make_network_state,
    make_species,
    make_species_entry,
    next_inchi_key,
)

MOLECULE = MoleculeKind.molecule
ELECTRON = ("electron", "[e-]", -1, 1)


@pytest.mark.parametrize(
    ("participants", "key"),
    [
        pytest.param([(MOLECULE, "NN", 0, 1)], "H4N2.q0", id="single species"),
        pytest.param([("molecule", "C[CH2]", 0, 1), ("molecule", "[O][O]", 0, 1)], "C2H5O2.q0", id="bimolecular"),
        pytest.param([(MOLECULE, "[NH2]", 0, 2)], "H4N2.q0", id="stoichiometry 2"),
        pytest.param([(MOLECULE, "O=C[O-]", -1, 1)], "CHO2.q-1", id="anion"),
        pytest.param([(MOLECULE, "[NH4+]", 1, 2)], "H8N2.q2", id="cation with stoichiometry 2"),
        pytest.param([(MOLECULE, "O=C[O]", 0, 1), ELECTRON], "CHO2.q-1", id="electron"),
        pytest.param([ELECTRON], ".q-1", id="electron alone"),
        pytest.param([(MOLECULE, "[2H]N([2H])N", 0, 1)], "H4N2.q0", id="isotopologue"),
        pytest.param([(MOLECULE, "ClC", 0, 1)], "CH3Cl.q0", id="Hill order with carbon"),
        pytest.param([(MOLECULE, "Cl", 0, 1), (MOLECULE, "[H]", 0, 1)], "ClH2.q0", id="Hill order without carbon"),
    ],
)
def test_the_key_is_the_hill_formula_and_the_total_charge(participants, key) -> None:
    assert state_surface_key(participants) == key
    assert re.match(SURFACE_KEY_PATTERN, key)


def test_two_fragments_and_their_adduct_share_a_key() -> None:
    fragments = state_surface_key([(MOLECULE, "[NH2]", 0, 2)])
    assert fragments == state_surface_key([(MOLECULE, "NN", 0, 1)])
    assert fragments != state_surface_key([(MOLECULE, "[NH2]", 0, 1)])


def test_charge_separates_two_states_with_the_same_atoms() -> None:
    assert state_surface_key([(MOLECULE, "CCO[O]", 0, 1)]) == "C2H5O2.q0"
    assert state_surface_key([(MOLECULE, "CCO[O-]", -1, 1)]) == "C2H5O2.q-1"


def test_a_pseudo_species_has_no_key() -> None:
    with pytest.raises(SurfaceUndetermined):
        state_surface_key([(MOLECULE, "NN", 0, 1), (MoleculeKind.pseudo, "LUMP", 0, 1)])


def test_an_unreadable_smiles_is_a_value_error_not_an_undetermined_surface() -> None:
    with pytest.raises(ValueError) as excinfo:
        state_surface_key([(MOLECULE, "not a smiles", 0, 1)])
    assert not isinstance(excinfo.value, SurfaceUndetermined)


def test_storing_the_key_leaves_a_network_assessment_unchanged(db_session) -> None:
    network = make_network(db_session, name="hydrazine")
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("SA")))
    state = make_network_state(
        db_session, network=network, kind=NetworkStateKind.well, composition_hash=hashlib.sha256(b"a").hexdigest()
    )
    attach_network_state_participant(db_session, state=state, species_entry=entry)

    def context() -> dict:
        db_session.expire_all()
        return evaluate_reproducibility(
            db_session, record_type=SubmissionRecordType.network, record_id=network.id
        ).context_json

    before = context()
    network.surface_key = "H4N2.q0"
    db_session.flush()
    assert context() == before
    network.name = "renamed"
    db_session.flush()
    assert context() != before
