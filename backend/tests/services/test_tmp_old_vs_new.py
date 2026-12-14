"""Temporary: the backend functions and the shared ones agree on every corpus row."""

import json

from rdkit import Chem
from tckdb_schemas.chemistry import species_identity as shared
from tckdb_schemas.chemistry import smiles_reading as shared_reading

from app.chemistry import identity_key as old_key
from app.chemistry import smiles_reading as old_reading
from app.chemistry import species as old_species
from tests.services import _species_identity_corpus as corpus

ROWS = sorted(json.loads(corpus.GOLDEN_PATH.read_text()))


def _run(fn, *args):
    try:
        return fn(*args)
    except ValueError as error:
        return ("raised", getattr(error, "code", None), type(error).__name__, str(error))


def test_old_and_new_agree_on_every_row() -> None:
    assert len(ROWS) >= 1600
    wrong = []
    for s in ROWS:
        old_d = _run(lambda: Chem.MolToSmiles(old_species.drawn_identity_mol_from_smiles(s)))
        new_d = _run(lambda: Chem.MolToSmiles(shared.drawn_identity_mol_from_smiles(s)))
        old_a = _run(old_reading.refuse_dative_acceptor_hydrogen_change, s)
        new_a = _run(shared_reading.refuse_dative_acceptor_hydrogen_change, s)
        old_k = old_key.identity_key_of_smiles(s)
        new_k = shared.identity_key_of_smiles(s)
        expected_new = None if old_k == "" or old_k.startswith("smiles:") else old_k
        # the refusal types differ by design (CodedValueError subclasses CodedValidationError); compare code and text
        norm = lambda r: r if not isinstance(r, tuple) else (r[0], r[1], r[3])
        if norm(old_d) != norm(new_d) or norm(old_a) != norm(new_a) or new_k != expected_new:
            wrong.append(s)
    print(f"compared {len(ROWS)} rows")
    assert wrong == []
