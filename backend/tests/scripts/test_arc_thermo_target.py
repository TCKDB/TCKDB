"""The thermodynamic target an ARC species states, and the recorded payloads that state it."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from types import SimpleNamespace

import pytest

from scripts.arc_ingestion import builder
from scripts.arc_ingestion.arkane_conformer_parser import ArkaneConformer, ArkaneHinderedRotor
from scripts.arc_ingestion.species_yaml import NASAPolynomial, SpeciesThermo
from scripts.arc_ingestion.thermo_target import (
    Undecided,
    arc_thermo_target,
    species_thermo_target,
    structural_rotor_count,
)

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
        ("[CH2]C=C", 0, 0, "no rotor and no ring", "equilibrium_ensemble"),
        ("[CH2]c1ccccc1", 0, 0, "ring and no rotor", "single_conformer"),
        ("C=C[CH]C", 0, 0, "rotors, none used by the statmech", "single_conformer"),
        ("C=CC=C", 0, 0, "rotors, none used by the statmech", "single_conformer"),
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


@pytest.mark.parametrize(
    "name,smiles,rotors",
    [
        ("allyl", "[CH2]C=C", 0),
        ("benzyl", "[CH2]c1ccccc1", 0),
        ("pentadienyl", "C=C[CH]C=C", 0),
        ("1-buten-3-yl", "C=C[CH]C", 1),
        ("butadiene", "C=CC=C", 1),
        ("propargyl", "[CH2]C#C", 0),
        ("iso-propyl", "C[CH]C", 2),
        ("n-propyl", "[CH2]CC", 2),
        ("toluene", "Cc1ccccc1", 1),
        ("propene", "CC=C", 1),
        ("acetonyl", "[CH2]C(C)=O", 2),
    ],
)
def test_a_bond_from_a_radical_centre_to_a_c_c_double_bond_or_aromatic_atom_is_not_a_rotor(name, smiles, rotors):
    from rdkit import Chem

    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles(smiles))) == rotors, name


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
    assert named == 5


def _built(monkeypatch, smiles: str, *, rotors: int = 0, arkane: bool = True) -> dict:
    """The species payload the ARC builder emits for one species of a run."""
    monkeypatch.setattr(builder, "_make_opt_calculation", lambda *args: {})
    monkeypatch.setattr(builder, "_make_freq_scale_factor_ref", lambda *args: None)
    conformer = ArkaneConformer(
        label="X", e0_kj_mol=0.0, spin_multiplicity=1, optical_isomers=1, is_linear=False,
        external_symmetry=1, rigid_rotor_kind="asymmetric_top", statmech_treatment="rrho",
        hindered_rotors=[ArkaneHinderedRotor(symmetry_number=3, treatment="hindered_rotor")] * rotors,
    )

    def parse(path):
        if not arkane:
            raise OSError("unreadable")
        return conformer

    monkeypatch.setattr(builder, "parse_arkane_conformer_from_file", parse)
    thermo = SpeciesThermo(
        h298_kj_mol=0, s298_j_mol_k=10, tmin_k=200, tmax_k=3000,
        low_poly=NASAPolynomial(200, 1000, [1] * 7),
        high_poly=NASAPolynomial(1000, 3000, [1] * 7),
    )
    species = SimpleNamespace(
        smiles=smiles, charge=0, multiplicity=1, xyz_file=None,
        yaml_data=SimpleNamespace(smiles=smiles, thermo=thermo),
        freq_result=None, arkane_output_path="arkane/output.py",
    )
    run = SimpleNamespace(sp_is_same_as_opt=True, energy_correction_note=None, freq_scale_factor=None)
    return builder._build_species_payload("X", species, run, False, "formation_298k")


@pytest.mark.parametrize(
    "smiles,rotors,target",
    [
        ("CCCC", 3, {"kind": "equilibrium_ensemble"}),
        ("C", 0, {"kind": "equilibrium_ensemble"}),
        ("[CH2]C=C", 0, {"kind": "equilibrium_ensemble"}),
        ("C[CH]C", 0, {"kind": "single_conformer", "conformer_key": "X_conf"}),
        ("C1CC1", 0, {"kind": "single_conformer", "conformer_key": "X_conf"}),
    ],
)
def test_the_builder_emits_the_target_of_each_branch(monkeypatch, smiles, rotors, target):
    payload = _built(monkeypatch, smiles, rotors=rotors)
    assert payload["thermo"]["thermodynamic_target"] == target
    if "conformer_key" in target:
        assert target["conformer_key"] == payload["conformers"][0]["key"]


def test_the_builder_refuses_rotors_with_no_readable_arkane_conformer(monkeypatch):
    with pytest.raises(ValueError, match="thermo_target_required"):
        _built(monkeypatch, "CCCC", arkane=False)


def test_the_builder_states_a_rigid_species_with_no_arkane_conformer(monkeypatch):
    assert _built(monkeypatch, "C", arkane=False)["thermo"]["thermodynamic_target"] == {"kind": "equilibrium_ensemble"}


def test_the_builder_and_the_fill_script_apply_one_rule():
    declare = _declare()
    assert builder.species_thermo_target is declare.species_thermo_target is species_thermo_target


def test_the_builder_rule_gives_the_stated_target_of_every_recorded_species():
    declare = _declare()
    compared = 0
    for path in declare.payload_paths():
        payload = json.loads(path.read_text(encoding="utf-8"))
        for species in payload["species"]:
            if not species.get("thermo"):
                continue
            _, target = builder.species_thermo_target(species)
            assert target == species["thermo"]["thermodynamic_target"], f"{path.name} {species['key']}"
            assert target == declare.decide(species).target
            compared += 1
    assert compared >= 60


def _species(smiles: str, **blocks) -> dict:
    return {"key": "s", "species_entry": {"smiles": smiles}, "conformers": [{"key": "s_conf"}], **blocks}


def test_a_rotor_scan_the_statmech_does_not_use_gives_the_single_conformer():
    species = _species("C", calculations=[{"key": "s_scan", "type": "scan"}, {"key": "s_freq", "type": "freq"}])
    assert species_thermo_target(species) == (
        "rotors, none used by the statmech",
        {"kind": "single_conformer", "conformer_key": "s_conf"},
    )


def test_a_torsion_the_statmech_treats_as_a_rotor_gives_the_equilibrium_ensemble():
    for treatment in ("hindered_rotor", "free_rotor"):
        species = _species("CC", statmech={"torsions": [{"torsion_index": 1, "treatment_kind": treatment}]})
        assert species_thermo_target(species) == ("rotor scan used by the statmech", {"kind": "equilibrium_ensemble"})
    species = _species("CC", statmech={"torsions": [{"torsion_index": 1, "treatment_kind": "harmonic"}]})
    assert species_thermo_target(species)[1] == {"kind": "single_conformer", "conformer_key": "s_conf"}


def test_a_species_with_no_smiles_or_no_nameable_conformer_is_refused():
    with pytest.raises(ValueError, match="does not parse"):
        species_thermo_target(_species(""))
    with pytest.raises(Undecided, match="2 conformers"):
        species_thermo_target({**_species("CC"), "conformers": [{"key": "a"}, {"key": "b"}]})
    with pytest.raises(Undecided, match="0 conformers"):
        species_thermo_target({**_species("CC"), "conformers": []})
