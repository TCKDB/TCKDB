"""The thermodynamic target an ARC species states, and the recorded payloads that state it."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from scripts.arc_ingestion.thermo_target import arc_thermo_target, structural_rotor_count

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "arc_runs"


def _declare():
    spec = importlib.util.spec_from_file_location("declare_thermo_target", FIXTURES / "declare_thermo_target.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "smiles,rotors_used,rotor_scans,branch,kind",
    [
        ("CCCC", 3, 3, "rotor scan used by the statmech", "equilibrium_ensemble"),
        ("C[CH]C", 0, 0, "rotors, none used by the statmech", "single_conformer"),
        ("CC", 0, 1, "rotors, none used by the statmech", "single_conformer"),
        ("C", 0, 0, "no rotor and no ring", "equilibrium_ensemble"),
        ("[OH]", 0, 0, "no rotor and no ring", "equilibrium_ensemble"),
        ("C#CC", 0, 0, "no rotor and no ring", "equilibrium_ensemble"),
        ("C1CC1", 0, 0, "ring and no rotor", "single_conformer"),
        ("CC1CC1", 0, 0, "rotors, none used by the statmech", "single_conformer"),
    ],
)
def test_each_branch_gives_its_target(smiles, rotors_used, rotor_scans, branch, kind):
    assert arc_thermo_target(smiles, rotors_used=rotors_used, rotor_scans=rotor_scans) == (branch, kind)


def test_an_unparsable_smiles_is_refused():
    with pytest.raises(ValueError, match="does not parse"):
        arc_thermo_target("not a smiles", rotors_used=0, rotor_scans=0)


def test_a_bond_to_a_linear_centre_is_not_a_rotor():
    from rdkit import Chem

    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles("C#CC"))) == 0
    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles("CC"))) == 1


def test_every_recorded_payload_states_the_target_the_rule_gives():
    declare = _declare()
    paths = declare.payload_paths()
    assert len(paths) == 18
    decided = 0
    for path in paths:
        decisions, undecided, changed = declare.apply(path, write=False)
        assert undecided == [], path.name
        assert not changed, f"{path.name} differs from the rule; run declare_thermo_target.py"
        decided += len(decisions)
        payload = json.loads(path.read_text(encoding="utf-8"))
        for species in payload["species"]:
            if species.get("thermo"):
                assert species["thermo"]["thermodynamic_target"]["kind"] in {"equilibrium_ensemble", "single_conformer"}
    assert decided >= 60


def test_a_single_conformer_target_names_a_conformer_of_its_species():
    declare = _declare()
    named = 0
    for path in declare.payload_paths():
        payload = json.loads(path.read_text(encoding="utf-8"))
        for species in payload["species"]:
            target = (species.get("thermo") or {}).get("thermodynamic_target") or {}
            if target.get("kind") == "single_conformer":
                assert target["conformer_key"] in {c["key"] for c in species["conformers"]}
                named += 1
            else:
                assert "conformer_key" not in target
    assert named == 6
