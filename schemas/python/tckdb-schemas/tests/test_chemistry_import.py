"""``tckdb_schemas.chemistry`` is the one part of the package that needs RDKit, and only behind the ``chem`` extra."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

PACKAGE_DIR = pathlib.Path(__file__).resolve().parents[1]

# A ``None`` entry in ``sys.modules`` makes ``import rdkit`` raise ImportError, as if it were not installed.
_HIDE_RDKIT = "import sys\nsys.modules['rdkit'] = None\n"


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)


def test_the_base_package_imports_without_rdkit() -> None:
    result = _run(
        _HIDE_RDKIT
        + "import tckdb_schemas, tckdb_schemas.workflows.computed_species_upload\n"
        + "assert 'tckdb_schemas.chemistry' not in sys.modules\n"
        + "print('ok')\n"
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_the_chemistry_subpackage_without_rdkit_names_the_extra() -> None:
    result = _run(_HIDE_RDKIT + "import tckdb_schemas.chemistry\n")
    assert result.returncode != 0
    assert "ImportError" in result.stderr
    assert "tckdb-schemas[chem]" in result.stderr


def test_a_chemistry_module_without_rdkit_names_the_extra() -> None:
    result = _run(_HIDE_RDKIT + "from tckdb_schemas.chemistry.thermo_target import thermo_target_from_structure\n")
    assert result.returncode != 0
    assert "tckdb-schemas[chem]" in result.stderr


@pytest.mark.parametrize("module", ["species_identity", "smiles_reading", "isotopes"])
def test_the_identity_modules_without_rdkit_name_the_extra(module: str) -> None:
    result = _run(_HIDE_RDKIT + f"import tckdb_schemas.chemistry.{module}\n")
    assert result.returncode != 0
    assert "ImportError" in result.stderr
    assert "tckdb-schemas[chem]" in result.stderr


def test_the_chemistry_subpackage_imports_in_a_clean_interpreter() -> None:
    pytest.importorskip("rdkit")
    result = _run(
        "import tckdb_schemas.chemistry as chem\n"
        "names = ('RotorFacts', 'ThermoTarget', 'resonance_forms', 'structural_rotor_count',\n"
        "         'thermo_target_from_structure', 'structural_rotor_bonds', 'resonance_multiple_bonds',\n"
        "         'geometry_atom_map', 'delocalised_pivots', 'identity_key_of_smiles', 'skeleton_identity_key',\n"
        "         'drawn_identity_mol_from_smiles', 'strip_isotopes', 'mol_from_smiles',\n"
        "         'acceptor_hydrogen_loss', 'hydrogen_donor_charges', 'validate_isotope')\n"
        "missing = [n for n in names if not hasattr(chem, n)]\n"
        "assert not missing, missing\n"
        "print('ok')\n"
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_the_chem_extra_requires_rdkit_and_the_base_does_not() -> None:
    tomllib = pytest.importorskip("tomllib")  # Python 3.11 and later
    project = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text())["project"]
    assert not [d for d in project["dependencies"] if d.lower().startswith("rdkit")]
    assert [d for d in project["optional-dependencies"]["chem"] if d.lower().startswith("rdkit")]
