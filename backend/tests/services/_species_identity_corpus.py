"""The SMILES corpus the species identity golden file covers, and the command that records it.

``fixture_smiles`` reads the frozen data files, so the coverage test holds without reading any test module.
``test_module_smiles`` reads the literals of the identity test modules and is for regenerating only.

Regenerate from ``backend/`` (the golden file records what the backend reader and key return)::

    PYTHONPATH=../schemas/python/tckdb-schemas python -m tests.services._species_identity_corpus
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parents[1]
FIXTURES = TESTS / "fixtures"
GOLDEN_PATH = (
    Path(__file__).resolve().parents[3] / "schemas" / "python" / "tckdb-schemas" / "tests" / "data"
    / "species_identity_golden.json"
)

_TEXT = re.compile(r"^[A-Za-z0-9\[\]()=#$:/\\.+\-@%*<>~]+$")
_WORD = re.compile(r"^[a-z]{4,}$")

#: Test modules whose string literals are scanned for SMILES when the golden file is regenerated.
TEST_MODULES = (
    "services/test_species_identity_key.py",
    "services/test_species_resonance_identity.py",
    "services/test_smiles_hydrogen_fold.py",
    "services/test_smiles_dative_acceptor.py",
    "api/test_api_species_smiles_refusals.py",
    "api/test_api_species_smiles_hydrogen_fold.py",
)

#: Text a producer's own parity table holds, and cases no fixture reaches.
EDGE_SMILES = (
    "C" * 1100,
    "C[H+]",
    "[H][H+]",
    "[H]->[Fe]",
    "[H-]->B",
    "N->B",
    "B<-N",
    "N<-B",
    "C->O",
    "N->[BH2]",
    "[NH3]->[BH2]",
    "CN->[BH2]",
    "N->[CH3]",
    "c1ccccn1->[BH2]",
    "[NH3]->[Cu]",
    "N->[Cu]",
    "O->[Fe]",
    "[Fe]<-O",
    "CN->O",
    "CN(->O)=O",
    "C[N+](=O)[O-]",
    "[NH3+][BH3-]",
    "[999C]",
    "[2H]O[2H]",
    "[13CH4]",
    "[1H]C([1H])([1H])[1H]",
    "[2H][H]",
    "[3H]C",
    "*C",
    "C~C",
    "Cé",
    "C C",
    "",
    "C(",
    "[CH3]",
    "[CH3+]",
    "[CH3-]",
    "[Li]C#N",
    "[Li]N#C",
    "[C-]#[O+]",
    "[C]=O",
    "O=c1cccc[nH]1",
    "Oc1ccccn1",
    "C=C[CH2]",
    "[CH2]C=C",
    "F[C@H](Cl)Br",
    "F[C@@H](Cl)Br",
    "C/C=C/C",
    "C/C=C\\C",
    "CC=[C@]=CC",
    "CC=[C@@]=CC",
    "[H]/N=N\\[H]",
    "N=N",
    "[Fe]",
    "[He]",
    "[Cl-]",
    "[OH-]",
    "[NH4+]",
    "[OH3+]",
    "C[NH3+]",
    "C[O-]",
    # The ChemKin adapter's parity tables.
    "B->N",
    "B<-NC",
    "B<-n1ccccc1",
    "C",
    "C#C[O]",
    "C(O)C",
    "C.C",
    "C1CC1",
    "C<-N",
    "C=C",
    "C=C(C)O",
    "C=C(C)[O]",
    "C=C1C=CC=C[CH]1",
    "C=CC",
    "C=CO",
    "C=C[CH2+]",
    "C=C[C]=C",
    "C=C[O-]",
    "C=C[O]",
    "C=NO",
    "C=[C]C=C",
    "C=[N+]=[N-]",
    "C=[OH+]",
    "CC\tO",
    "CC O",
    "CC(C)=C[O]",
    "CC(C)=O",
    "CC(C)=[OH+]",
    "CC=CC",
    "CC=O",
    "CC=[OH+]",
    "CCO",
    "CC\u00e9",
    "CN(=O)->O",
    "CN(C)(C)->O",
    "CN=O",
    "CON=O",
    "C[18OH]",
    "C[C+](C)O",
    "C[C](C)C=O",
    "C[N+](C)(C)C",
    "C[N+](C)(C)[O-]",
    "FC(Cl)Br",
    "N#N",
    "N#[N+][O-]",
    "N=CO",
    "NC=O",
    "O",
    "O=C1C=CC=C[CH]1",
    "O=C=O",
    "O=O",
    "O=[N+][O-]",
    "OCC",
    "[#0]",
    "[#6]",
    "[1000C]",
    "[100C]",
    "[13C]",
    "[13C]C",
    "[1C]",
    "[1H]C",
    "[200Hg]",
    "[2H]C",
    "[2H]C([2H])([2H])[2H]",
    "[2H][2H]",
    "[35Cl]",
    "[37ClH]",
    "[5C]",
    "[5C]C",
    "[Ar]",
    "[BH2]<-[NH2][CH3]",
    "[BH2]<-[NH3]",
    "[BH2]<-[n]1[cH][cH][cH][cH][cH]1",
    "[BH3-][NH3+]",
    "[C+200]",
    "[CH100]",
    "[CH2+]C=C",
    "[CH2+]CO",
    "[CH2+]O",
    "[CH2-]C=C",
    "[CH2-]C=O",
    "[CH2-][N+]#N",
    "[CH2]",
    "[CH2]C#C",
    "[CH2]C(C)=O",
    "[CH2]C=C=C",
    "[CH2]C=O",
    "[CH2][CH2]",
    "[CH2]c1ccccc1",
    "[CH3]<-[NH3]",
    "[CH]=C=C",
    "[CH]=C=O",
    "[CH]=CC=C",
    "[H]",
    "[H]C([H])([H])[H]",
    "[H][H]",
    "[H][N+]([H])([H])[H]",
    "[Li][N+]#[C-]",
    "[N-]=[N+]=O",
    "[NH]",
    "[Na+]",
    "[OH2]->[Fe]",
    "[OH]",
    "[O]N=O",
    "[O]O",
    "[O][O]",
    "[O]c1ccccc1",
    "c1ccccc1",
)


def fixture_smiles() -> set[str]:
    """Every SMILES the frozen identity data files hold."""

    found: set[str] = set()
    for path in sorted((FIXTURES / "identity").glob("*.json")):
        data = json.loads(path.read_text())
        if path.name == "pre_resonance_keys.json":
            found.update(row[0] for row in data)
        elif path.name.startswith("stereo_descriptors_"):
            for key in data:
                if key.startswith("corpus#") and ":" in key:
                    found.add(key.split(":", 1)[1])
        elif isinstance(data, list):
            for case in data:
                found.update(i["smiles"] for i in case.get("inputs", []))
    found.update(row[0] for row in json.loads((FIXTURES / "resonance_display_vs_main.json").read_text())["rows"])
    marks = json.loads((FIXTURES / "allene_marks_centres.json").read_text())
    found.update(case["smiles"] for case in marks["cases"])
    pseudo = json.loads((FIXTURES / "centres_allene_pseudo.json").read_text())
    found.update(case["smiles"] for case in pseudo["mark_cases"])
    found.update(case["smiles"] for case in pseudo["respellings"])
    return found


def test_module_smiles() -> set[str]:
    """The SMILES-shaped string literals of :data:`TEST_MODULES`."""

    found: set[str] = set()
    for relative in TEST_MODULES:
        tree = ast.parse((TESTS / relative).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
                if text and len(text) <= 160 and _TEXT.match(text) and not _WORD.match(text):
                    found.add(text)
    return found


def collect() -> list[str]:
    return sorted(fixture_smiles() | test_module_smiles() | set(EDGE_SMILES))


def _refusal(error: ValueError) -> str:
    code = getattr(error, "code", None)
    if code:
        return str(code)
    return f"ValueError: {error}" if type(error) is ValueError else type(error).__name__


def record(smiles: str) -> dict[str, Any]:
    """What the backend returns for *smiles*: its key, the drawn molecule, the refusal and the acceptor check."""

    from rdkit import Chem

    from app.chemistry.identity_key import identity_key_of_smiles
    from app.chemistry.smiles_reading import refuse_dative_acceptor_hydrogen_change
    from app.chemistry.species import drawn_identity_mol_from_smiles, strip_isotopes
    from app.chemistry.stereo import constitution_mol

    drawn: str | None = None
    refusal: str | None = None
    try:
        mol = drawn_identity_mol_from_smiles(smiles)
        drawn = Chem.MolToSmiles(mol)
        constitution_mol(strip_isotopes(mol))
    except ValueError as error:
        refusal = _refusal(error)
    acceptor: str | None = None
    try:
        refuse_dative_acceptor_hydrogen_change(smiles)
    except ValueError as error:
        acceptor = _refusal(error)
    return {"key": identity_key_of_smiles(smiles), "refusal": refusal, "drawn": drawn, "acceptor": acceptor}


def build() -> dict[str, dict[str, Any]]:
    return {smiles: record(smiles) for smiles in collect()}


def main() -> None:
    golden = build()
    GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_PATH.write_text(json.dumps(golden, indent=1, sort_keys=True, ensure_ascii=True) + "\n")
    print(f"{len(golden)} rows -> {GOLDEN_PATH}")


if __name__ == "__main__":
    main()
