"""The species identity key and the SMILES reading before it, pinned on a corpus of recorded outputs.

The golden file lives in ``tckdb-schemas`` so a producer's CI reads the same rows. Regenerate it with the command in
:mod:`tests.services._species_identity_corpus`.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.services import _species_identity_corpus as corpus

GOLDEN: dict[str, dict[str, Any]] = json.loads(corpus.GOLDEN_PATH.read_text())


def test_every_fixture_smiles_has_a_golden_row() -> None:
    assert sorted(corpus.fixture_smiles() - set(GOLDEN)) == []
    assert sorted(set(corpus.EDGE_SMILES) - set(GOLDEN)) == []
    assert sorted(corpus.test_module_smiles() - set(GOLDEN)) == []


def test_the_corpus_is_large_and_holds_every_class() -> None:
    assert len(GOLDEN) >= 1600
    rows = list(GOLDEN.values())
    assert any(r["key"].startswith("InChI=1/") for r in rows)
    assert any(r["key"].startswith("smiles:") for r in rows)
    refusals = {r["refusal"] for r in rows if r["refusal"]}
    assert {"species_smiles_invalid", "species_smiles_hydrogen_folded", "species_smiles_hydrogen_dative_donor"} <= refusals
    assert any(r.startswith("ValueError: species_entry.smiles:") for r in refusals)
    assert any(r["acceptor"] == "species_smiles_dative_acceptor_hydrogens" for r in rows)
    assert all(r["key"] == "" for r in rows if r["refusal"])


def test_the_backend_returns_the_golden_rows() -> None:
    wrong = {s: (corpus.record(s), row) for s, row in GOLDEN.items() if corpus.record(s) != row}
    assert wrong == {}


def test_the_drawn_molecule_carries_the_text_it_was_read_from() -> None:
    from app.chemistry.species import drawn_identity_mol_from_smiles
    from app.chemistry.stereo import SMILES_PROP

    for smiles, row in GOLDEN.items():
        if row["drawn"] is not None:
            assert drawn_identity_mol_from_smiles(smiles).GetProp(SMILES_PROP) == smiles


@pytest.mark.parametrize("smiles", ["C" * 1100])
def test_a_structure_inchi_cannot_encode_keeps_the_smiles_fallback(smiles: str) -> None:
    assert GOLDEN[smiles]["key"].startswith("smiles:")


def test_the_shared_functions_return_the_golden_rows() -> None:
    from rdkit import Chem
    from tckdb_schemas.chemistry import drawn_identity_mol_from_smiles, identity_key_of_smiles

    def refusal(error: ValueError) -> str:
        return corpus._refusal(error)

    wrong = {}
    for smiles, row in GOLDEN.items():
        expected = None if row["key"] == "" or row["key"].startswith("smiles:") else row["key"]
        try:
            drawn, failed = Chem.MolToSmiles(drawn_identity_mol_from_smiles(smiles)), None
        except ValueError as error:
            drawn, failed = None, refusal(error)
        # The recorded drawing is rewritten by the installed RDKit, whose canonical spelling can differ by version.
        recorded = None if row["drawn"] is None else Chem.MolToSmiles(Chem.MolFromSmiles(row["drawn"]))
        if (identity_key_of_smiles(smiles), drawn) != (expected, recorded) or (failed or None) != (
            row["refusal"] if drawn is None else None
        ):
            wrong[smiles] = (identity_key_of_smiles(smiles), drawn, failed)
    assert wrong == {}
