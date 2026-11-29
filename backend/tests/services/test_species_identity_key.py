"""A species is its identity key (FixedH InChI of the bond-free skeleton), charge and multiplicity."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from rdkit import Chem
from sqlalchemy.exc import IntegrityError

from app.chemistry.identity_key import identity_key_of_smiles
from app.chemistry.species import drawn_identity_mol_from_smiles
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import find_species, resolve_species

SAME = [
    ("C=C(C)[O]", "[CH2]C(C)=O"),
    ("C[C](C)C=O", "CC(C)=C[O]"),
    ("C=[C]C=C", "[CH2]C=C=C"),
    ("[C]=O", "[C-]#[O+]"),
    ("O=O", "[O][O]"),
    ("C=C", "[CH2][CH2]"),
    ("CC(C)=[OH+]", "C[C+](C)O"),
    ("CC=[OH+]", "C[CH+]O"),
    ("C=C[O-]", "[CH2-]C=O"),
    ("[CH2]C(=O)O", "C=C([O])O"),
    ("CC=[NH2+]", "C[CH+]N"),
    ("[CH2]C=C", "C=C[CH2]"),
]

DIFFERENT = [
    ("CC(C)=O", "C=C(C)O"),
    ("O=c1cccc[nH]1", "Oc1ccccn1"),
    ("NC=O", "N=CO"),
    ("[CH]=CC=C", "C=[C]C=C"),
    ("CC(C)=[OH+]", "C=C(C)[OH2+]"),
    ("C[NH2+]CCN", "CNCC[NH3+]"),
    ("[NH3+]CC(=O)O", "NCC(=O)[OH2+]"),
    ("C[NH2+]CCO", "CNCC[OH2+]"),
    ("[NH3+]CC[NH3+]", "[NH2+]CC[NH2+]"),
    ("[NH4+]", "N"),
    ("[OH3+]", "O"),
]


def _payload(smiles: str, multiplicity: int = 1, charge: int | None = None) -> SpeciesEntryIdentityPayload:
    if charge is None:
        charge = Chem.GetFormalCharge(Chem.MolFromSmiles(smiles))
    return SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)


def _shuffled(smiles: str, rng: random.Random) -> str:
    mol = Chem.MolFromSmiles(smiles)
    order = list(range(mol.GetNumAtoms()))
    rng.shuffle(order)
    return Chem.MolToSmiles(Chem.RenumberAtoms(mol, order), canonical=False)


@pytest.mark.parametrize(("a", "b"), SAME)
def test_drawings_of_one_species_share_a_key_in_either_order_and_any_atom_order(a, b):
    rng = random.Random(11)
    assert identity_key_of_smiles(a) == identity_key_of_smiles(b)
    assert identity_key_of_smiles(b) == identity_key_of_smiles(a)
    for _ in range(20):
        assert identity_key_of_smiles(_shuffled(a, rng)) == identity_key_of_smiles(_shuffled(b, rng))


@pytest.mark.parametrize(("a", "b"), DIFFERENT)
def test_distinct_species_keep_distinct_keys(a, b):
    assert identity_key_of_smiles(a) != identity_key_of_smiles(b)


def test_moving_the_proton_to_another_atom_is_another_species():
    assert identity_key_of_smiles("[CH2+]CO") != identity_key_of_smiles("CC=[OH+]")


def test_key_ignores_isotopes_and_stereo():
    assert identity_key_of_smiles("C/C=C/C") == identity_key_of_smiles("CC=CC") == identity_key_of_smiles("[13CH3]C=CC")


def test_unparseable_query_has_no_key():
    assert identity_key_of_smiles("not a smiles") == ""


_FROZEN = json.loads((Path(__file__).parents[1] / "fixtures/identity/pre_resonance_keys.json").read_text())


_MERGED_GROUPS = [
    {"C#C[CH2]", "[CH]=C=C"},
    {"C=C(C)[O]", "[CH2]C(C)=O"},
    {"C=C1C=C[CH]C=C1", "C=C1[CH]C=CC=C1"},
    {"C=C[CH]C", "[CH2]C=CC"},
    {"C=C[C](C)C", "[CH2]C=C(C)C"},
    {"C=C[C]=CC", "[CH2]C=C=CC"},
    {"C=[N+]=[N-]", "[CH2-][N+]#N"},
    {"CC(=[NH2+])[O-]", "CC(N)=O"},
    {"CC(C)=C[O]", "C[C](C)C=O"},
    {"CC=C(C)[O]", "C[CH]C(C)=O"},
    {"N#[N+][O-]", "[N-]=[N+]=O"},
]


def test_frozen_corpus_merges_only_resonance_drawings():
    new_groups: dict[tuple, set[str]] = {}
    new_of_old: dict[tuple, set[str]] = {}
    for smiles, charge, multiplicity, species_smiles, _inchi in _FROZEN:
        key = identity_key_of_smiles(smiles)
        new_groups.setdefault((key, charge, multiplicity), set()).add(species_smiles)
        new_of_old.setdefault((species_smiles, charge, multiplicity), set()).add(key)
    assert [old for old, keys in new_of_old.items() if len(keys) > 1] == []
    merged = sorted((sorted(g) for g in new_groups.values() if len(g) > 1))
    assert merged == sorted(sorted(g) for g in _MERGED_GROUPS)
    tautomers = [("CC(C)=O", "C=C(C)O"), ("O=c1cccc[nH]1", "Oc1ccccn1"), ("NC=O", "N=CO")]
    for a, b in tautomers:
        assert identity_key_of_smiles(a) != identity_key_of_smiles(b)
    assert len(_FROZEN) > 1000


@pytest.mark.parametrize(("a", "b", "multiplicity"), [
    ("C=C(C)[O]", "[CH2]C(C)=O", 2),
    ("C=[C]C=C", "[CH2]C=C=C", 2),
    ("[C]=O", "[C-]#[O+]", 1),
    ("O=O", "[O][O]", 1),
    ("O=O", "[O][O]", 3),
    ("C=C", "[CH2][CH2]", 1),
    ("CC(C)=[OH+]", "C[C+](C)O", 1),
])
def test_either_upload_order_gives_one_species(db_session, a, b, multiplicity):
    first = resolve_species(db_session, _payload(a, multiplicity))
    second = resolve_species(db_session, _payload(b, multiplicity))
    assert first.id == second.id
    assert find_species(db_session, _payload(b, multiplicity)).id == first.id
    assert find_species(db_session, _payload(a, multiplicity)).id == first.id


def test_reverse_upload_order_gives_one_species(db_session):
    first = resolve_species(db_session, _payload("C=C", 1))
    assert resolve_species(db_session, _payload("[CH2][CH2]", 1)).id == first.id


def test_dioxygen_singlet_and_triplet_are_two_species(db_session):
    singlet = resolve_species(db_session, _payload("O=O", 1))
    triplet = resolve_species(db_session, _payload("[O][O]", 3))
    assert singlet.id != triplet.id


def test_n_c4h5_is_not_i_c4h5(db_session):
    assert resolve_species(db_session, _payload("[CH]=CC=C", 2)).id != resolve_species(db_session, _payload("C=[C]C=C", 2)).id


@pytest.mark.parametrize(
    ("smiles", "stored", "charge"),
    [
        ("C=C(C)[O]", "[CH2]C(C)=O", 0),
        ("[CH2]C(C)=O", "[CH2]C(C)=O", 0),
        ("CC(C)=C[O]", "C[C](C)C=O", 0),
        ("C[C](C)C=O", "C[C](C)C=O", 0),
        ("CC=C[O]", "CC=C[O]", 0),
        ("C[CH]C=O", "CC=C[O]", 0),
        ("C[C+](C)O", "CC(C)=[OH+]", 1),
        ("CC(C)=[OH+]", "CC(C)=[OH+]", 1),
    ],
)
def test_stored_display_form(db_session, smiles, stored, charge):
    from rdkit.Chem import inchi

    multiplicity = 1 if charge else 2
    species = resolve_species(db_session, _payload(smiles, multiplicity, charge))
    assert species.smiles == stored
    assert species.inchi_key == inchi.MolToInchiKey(Chem.MolFromSmiles(stored))
    assert species.identity_inchi_fixedh == identity_key_of_smiles(smiles)


def test_a_second_live_row_with_the_same_key_is_refused(db_session):
    from app.db.models.species import Species

    first = resolve_species(db_session, _payload("C=C", 1))
    db_session.flush()
    db_session.add(
        Species(
            kind=first.kind,
            smiles="[CH2][CH2]",
            inchi_key="A" * 27,
            identity_inchi_fixedh=first.identity_inchi_fixedh,
            charge=0,
            multiplicity=1,
            stereo_kind=first.stereo_kind,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_the_cap_does_not_change_the_key_and_adds_no_warning(monkeypatch):
    from app.services.upload_reconciliation import species_identity_warnings

    before = identity_key_of_smiles("C=C(C)[O]")
    monkeypatch.setattr("app.chemistry.resonance.MAX_FORMS", 1)
    assert identity_key_of_smiles("C=C(C)[O]") == before == identity_key_of_smiles("[CH2]C(C)=O")
    assert not [w for w in species_identity_warnings(_payload("C=C(C)[O]", 2)) if "enumerated" in w.code]


def test_capped_drawing_is_stored_as_submitted_and_found_by_the_other(db_session, monkeypatch):
    monkeypatch.setattr("app.chemistry.resonance.MAX_FORMS", 1)
    first = resolve_species(db_session, _payload("C=C(C)[O]", 2))
    assert first.smiles == "C=C(C)[O]"
    assert resolve_species(db_session, _payload("[CH2]C(C)=O", 2)).id == first.id


SIGMA = "species_entry_sigma_radical_state_unlabelled"


def _sigma(smiles, **extra):
    from app.services.upload_reconciliation import species_identity_warnings

    payload = SpeciesEntryIdentityPayload(smiles=smiles, charge=0, multiplicity=2, **extra)
    return [w for w in species_identity_warnings(payload) if w.code == SIGMA]


def test_sigma_radical_warning_fires_for_the_sigma_drawing_of_a_species_stored_in_another_form():
    from tckdb_schemas.deposit_warning_messages import render_message

    (warning,) = _sigma("C=[C]C=C")
    assert warning.message == render_message(SIGMA, warning.context)
    assert "ground-state" in warning.message
    assert "electronic_state_label" in warning.message


def test_sigma_radical_warning_is_quiet_without_a_difference_a_sigma_radical_or_with_a_label():
    assert _sigma("[CH2]C=C=C") == []
    assert _sigma("C=C[CH2]") == []
    assert _sigma("[CH]=C=C") == []
    assert _sigma("C=[C]C=C", electronic_state_kind="excited", electronic_state_label="A") == []


def test_i_c4h5_is_displayed_as_the_pi_form(db_session):
    assert resolve_species(db_session, _payload("C=[C]C=C", 2)).smiles == "[CH2]C=C=C"


@pytest.mark.parametrize(
    ("smiles", "charge", "multiplicity", "stored"),
    [
        ("C[CH+]N", 1, 1, "CC=[NH2+]"),
        ("CC=[NH2+]", 1, 1, "CC=[NH2+]"),
        ("C[CH+]S", 1, 1, "CC=[SH+]"),
        ("[CH2+]N=[N-]", 0, 1, "C=[N+]=[N-]"),
    ],
)
def test_donor_cations_and_neutral_sextets_are_displayed_octet_first(db_session, smiles, charge, multiplicity, stored):
    assert resolve_species(db_session, _payload(smiles, multiplicity, charge)).smiles == stored


@pytest.mark.parametrize("metal", ["Li", "Na", "Mg", "Al"])
def test_metal_cyanide_and_isocyanide_are_two_species(metal):
    assert identity_key_of_smiles(f"[{metal}]C#N") != identity_key_of_smiles(f"[{metal}][N+]#[C-]")


def test_sigma_radical_warning_is_registered():
    from app.scientific_checks.not_scientific import NOT_SCIENTIFIC

    assert SIGMA in NOT_SCIENTIFIC
    text = (Path(__file__).parents[3] / "schemas/python/tckdb-schemas/tckdb_schemas/contract/WARNING_CODES.md").read_text()
    assert SIGMA in text


def test_octet_first_ranking_stores_the_oxocarbenium_form():
    from app.chemistry.species import identity_mol_from_smiles

    assert Chem.MolToSmiles(identity_mol_from_smiles("C[C+](C)O")) == "CC(C)=[OH+]"
    assert Chem.MolToSmiles(identity_mol_from_smiles("C[CH+]O")) == "CC=[OH+]"


def test_drawn_mol_is_unchanged_by_key():
    mol = drawn_identity_mol_from_smiles("C=C(C)[O]")
    before = Chem.MolToSmiles(mol)
    identity_key_of_smiles("C=C(C)[O]")
    assert Chem.MolToSmiles(mol) == before


def test_a_structure_inchi_cannot_encode_is_keyed_on_its_display_form(db_session):
    from app.chemistry.species import display_identity

    for smiles in ("*C", "*C=C[O]", "*[CH]C=O"):
        assert identity_key_of_smiles(smiles) == "smiles:" + display_identity(smiles)[0], smiles
    species = resolve_species(db_session, _payload("*C", 1))
    assert species.identity_inchi_fixedh == identity_key_of_smiles("*C")


def test_two_drawings_of_a_structure_inchi_cannot_encode_resolve_to_one_species(db_session):
    from app.services.species_resolution import resolve_species_entry

    first = resolve_species(db_session, _payload("*C=C[O]", 2))
    second = resolve_species(db_session, _payload("*[CH]C=O", 2))
    assert second.id == first.id
    assert find_species(db_session, _payload("*[CH]C=O", 2)).id == first.id
    entry = resolve_species_entry(db_session, _payload("*[CH]C=O", 2))
    db_session.flush()
    assert entry.species_id == first.id
