"""The surface key of a network state, and that storing it leaves a network's assessment unchanged."""

from __future__ import annotations

import hashlib
import re

import pytest

from app.db.models.common import MoleculeKind, NetworkStateKind, SubmissionRecordType
from app.services.network_surface import (
    SURFACE_KEY_PATTERN,
    SurfaceUndetermined,
    normalize_surface_key,
    state_surface,
    state_surface_key,
)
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


@pytest.mark.parametrize("participants", [[], [ELECTRON]], ids=["no participants", "electron alone"])
def test_a_state_with_no_atoms_has_no_key(participants) -> None:
    with pytest.raises(SurfaceUndetermined):
        state_surface_key(participants)


@pytest.mark.parametrize(
    ("written", "key"),
    [
        ("H4N2.q0", "H4N2.q0"),
        ("N2H4.q0", "H4N2.q0"),
        ("C2H5O2.q0", "C2H5O2.q0"),
        ("O2C2H5.q0", "C2H5O2.q0"),
        ("HCH2.q0", "CH3.q0"),
        ("H1N1.q0", "HN.q0"),
        ("O2CH.q-1", "CHO2.q-1"),
        ("ClCH3.q12", "CH3Cl.q12"),
    ],
)
def test_a_written_key_is_put_in_the_form_the_generator_writes(written, key) -> None:
    assert normalize_surface_key(written) == key
    assert re.match(SURFACE_KEY_PATTERN, key)


@pytest.mark.parametrize(
    "written",
    ["", " ", "H4N2", "H4N2.q", "H4N2.q+0", "H4N2.q-0", "H4N2.q00", "H4N2.q0 ", " H4N2.q0", "H4N2 .q0", "%", "H%.q0",
     "h4n2.q0", "H4n2.q0", "H04N2.q0", "H0N2.q0", ".q0", "H4N2.q0.q0", "H4N2.Q0", "H4N2.q1.5"],
)
def test_a_string_that_is_not_a_key_is_refused(written) -> None:
    with pytest.raises(ValueError):
        normalize_surface_key(written)


@pytest.mark.parametrize("stored", [".q0", ".q-1", "H4N2.q-0", "H04N2.q0", "H4N2.q01", "H1N.q0", "H0N.q0", "h4n2.q0"])
def test_the_stored_pattern_refuses_what_the_generator_never_writes(stored) -> None:
    assert not re.match(SURFACE_KEY_PATTERN, stored)


def test_isotopes_share_the_key_and_separate_the_isotopic_surface() -> None:
    plain = state_surface([(MOLECULE, "NN", 0, 1, None)])
    labelled = state_surface([(MOLECULE, "NN", 0, 1, "[2H]N([2H])N")])
    fragments = state_surface([(MOLECULE, "[NH2]", 0, 2, "[2H]N")])
    assert plain.key == labelled.key == fragments.key == "H4N2.q0"
    assert plain.isotopic_key == "H4N2.q0"
    assert labelled.isotopic_key == fragments.isotopic_key == "H2[2H]2N2.q0"
    assert plain != labelled
    assert labelled == fragments
    carbon = state_surface([(MOLECULE, "CC", 0, 1, "[13CH3]C")])
    assert (carbon.key, carbon.isotopic_key) == ("C2H6.q0", "C[13C]H6.q0")
