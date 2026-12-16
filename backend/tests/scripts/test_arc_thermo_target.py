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
    delocalised_scan_count,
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


#: Every way of writing each species gives the same rotor count: ``(name, count, [smiles as written, ...])``.
_ROTORS = [
    ("allyl", 0, ["[CH2]C=C", "C=C[CH2]"]),
    ("pentadienyl", 0, ["C=C[CH]C=C", "[CH2]C=CC=C", "C=CC=C[CH2]"]),
    ("crotyl, the methyl turns", 1, ["C=C[CH]C", "[CH2]C=CC", "C[CH]C=C", "C[CH]C=C"]),
    ("acetonyl, the methyl turns", 1, ["CC(=O)[CH2]", "[CH2]C(C)=O", "C=C(C)[O]"]),
    ("vinoxy", 0, ["[CH2]C=O", "C=C[O]", "O=C[CH2]"]),
    ("iminyl-methyl, C=N", 0, ["[CH2]C=N", "C=C[NH]"]),
    ("benzyl", 0, ["[CH2]c1ccccc1", "c1ccccc1[CH2]"]),
    ("para-vinylbenzyl, through the ring", 0, ["[CH2]c1ccc(C=C)cc1", "C=Cc1ccc([CH2])cc1"]),
    ("meta-vinylbenzyl, not through the ring", 1, ["[CH2]c1cccc(C=C)c1", "C=Cc1cccc([CH2])c1"]),
    ("phenoxy", 0, ["[O]c1ccccc1"]),
    ("propargyl", 0, ["[CH2]C#C", "C#C[CH2]"]),
    ("biphenyl, closed shell", 1, ["c1ccc(cc1)-c1ccccc1"]),
    ("butadiene, closed shell", 1, ["C=CC=C"]),
    ("propene", 1, ["CC=C"]),
    ("toluene", 1, ["Cc1ccccc1"]),
    ("ethane", 1, ["CC"]),
    ("ethyl", 1, ["C[CH2]"]),
    ("iso-propyl", 2, ["C[CH]C"]),
    ("n-propyl", 2, ["[CH2]CC"]),
    ("ethoxy", 1, ["CC[O]"]),
    ("ethylperoxy", 2, ["CCO[O]"]),
    ("acetyl, a sigma radical", 1, ["C[C]=O"]),
    ("phenyl, a sigma radical", 0, ["[c]1ccccc1"]),
    ("vinyl, a sigma radical", 0, ["C=[CH]"]),
    ("buta-1,3-dien-2-yl, a vinyl-type radical beside a pi bond", 0, ["C=[C]C=C", "[CH2]C=C=C"]),
    ("cyclopropane", 0, ["C1CC1"]),
    ("methylcyclopropane", 1, ["CC1CC1"]),
    ("cyclopentadienyl", 0, ["[CH]1C=CC=C1"]),
    ("formamide, a neutral molecule drawn with charges", 1, ["NC=O", "[NH2+]=C[O-]"]),
    ("allyl cation", 0, ["C=C[CH2+]"]),
    ("enolate", 0, ["C=C[O-]", "[CH2-]C=O"]),
    ("acetate, the methyl turns", 1, ["CC(=O)[O-]"]),
    ("methoxymethyl cation, the methyl turns", 1, ["CO[CH2+]", "C[O+]=C"]),
    ("nitromethyl radical", 0, ["[CH2][N+](=O)[O-]", "C=[N+]([O])[O-]"]),
    ("methane", 0, ["C"]),
    ("hydroxyl", 0, ["[OH]"]),
]


@pytest.mark.parametrize(
    "name,smiles,rotors",
    [(name, smiles, rotors) for name, rotors, written in _ROTORS for smiles in written],
)
def test_the_rotor_count_is_the_same_for_every_way_a_species_is_written(name, smiles, rotors):
    from rdkit import Chem

    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles(smiles))) == rotors, f"{name}: {smiles}"


@pytest.mark.parametrize(
    "name,smiles,rotors",
    [(name, smiles, rotors) for name, rotors, written in _ROTORS for smiles in written],
)
def test_the_rotor_bonds_are_as_many_as_the_rotor_count_and_leave_the_delocalised_bonds_out(name, smiles, rotors):
    from rdkit import Chem
    from tckdb_schemas.chemistry import resonance_multiple_bonds, structural_rotor_bonds

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    bonds = structural_rotor_bonds(mol)
    assert len(bonds) == rotors, f"{name}: {smiles}"
    assert bonds.isdisjoint(resonance_multiple_bonds(mol)), f"{name}: {smiles}"


@pytest.mark.parametrize("name,rotors,written", _ROTORS)
def test_every_resonance_form_of_a_species_gives_the_same_count(name, rotors, written):
    from rdkit import Chem

    from app.chemistry.resonance import resonance_forms

    forms, capped = resonance_forms(Chem.AddHs(Chem.MolFromSmiles(written[0])))
    assert not capped
    assert [structural_rotor_count(form) for form in forms] == [rotors] * len(forms), name


#: Neutral closed-shell molecules whose only drawings carry charges (no neutral form exists). Resonance never removes a
#: rotor from a neutral closed-shell molecule, so each is counted from the form as written.
_NEUTRAL_ZWITTERIONS = [
    ("methyl vinyl ketone oxide, vinyl and methyl both turn", 2, "C=CC(C)=[O+][O-]"),
    ("acetaldehyde oxide, the methyl turns", 1, "CC=[O+][O-]"),
    ("nitromethane", 1, "C[N+](=O)[O-]"),
    ("nitrobenzene, the ring-nitro bond turns", 1, "[O-][N+](=O)c1ccccc1"),
    ("trimethylamine oxide, the three methyls turn", 3, "C[N+](C)(C)[O-]"),
    ("glycine zwitterion", 2, "[NH3+]CC(=O)[O-]"),
    ("formamide drawn with charges", 1, "[NH2+]=C[O-]"),
    # An ylide or 1,3-dipole bond, a cation bonded to an anion, is not a rotor.
    ("azomethine ylide, the N-CH2- bond is not a rotor", 1, "C=[N+](C)[CH2-]"),
    ("ethyl azomethine ylide, the N-C- bond is not a rotor", 4, "CC[CH-][N+](C)=CC"),
    ("carbonyl ylide", 2, "CC=[O+][CH-]C"),
    ("pyridinium methylide", 0, "[CH2-][n+]1ccccc1"),
    ("diazoacetone", 2, "CC(=O)[CH-][N+]#N"),
    ("vinyl nitrone, the vinyl-C bond turns", 2, "C=CC=[N+]([O-])C"),
    ("dinitrogen tetroxide, two cations bonded are not an ylide bond", 1, "[O-][N+](=O)[N+](=O)[O-]"),
    ("vinylogous azomethine ylide, the N-C bonds", 2, "C=[N+](C)C=C[CH2-]"),
    ("ethyl vinylogous azomethine ylide", 4, "CC=[N+](C)C=C[CH-]C"),
    # A phosphorus or sulfur ylide loses its P-C or S-C bond, as it does drawn with P=C or S=C (a convention).
    ("phosphonium methylide, charged", 3, "C[P+](C)(C)[CH2-]"),
    ("phosphorane, drawn P=C", 3, "CP(C)(C)=C"),
    ("sulfonium methylide, charged", 2, "C[S+](C)[CH2-]"),
    ("sulfurane, drawn S=C", 2, "CS(C)=C"),
]


@pytest.mark.parametrize("name,rotors,smiles", _NEUTRAL_ZWITTERIONS)
def test_conjugation_in_a_neutral_closed_shell_molecule_never_removes_a_rotor(name, rotors, smiles):
    from rdkit import Chem

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert Chem.GetFormalCharge(mol) == 0 and sum(a.GetNumRadicalElectrons() for a in mol.GetAtoms()) == 0
    assert structural_rotor_count(mol) == rotors, name


#: A radical or an ion far from a zwitterion's conjugation does not change what the zwitterion's own charges do:
#: ``(name, smiles, rotors)``; the count is the one the molecule gives without the radical or the ion.
_REMOTE_CARRIERS = [
    ("Criegee intermediate, remote radical", "[CH2]CCCC=CC=[O+][O-]", 5),
    ("Criegee intermediate, remote ammonium", "C[N+](C)(C)CCC=CC=[O+][O-]", 7),
    ("vinyl nitrone, remote radical", "[CH2]CCC=CC=[N+]([O-])C", 5),
    ("vinyl nitrone, remote ammonium", "C[N+](C)(C)CC=CC=[N+]([O-])C", 7),
    ("vinyl Criegee radical drawn with a carbanion", "[CH2]C=C[CH-][O+]=O", 0),
    ("azomethine ylide, remote radical", "[CH2]CCC=CC=[N+](C)[CH-]C", 6),
    ("azomethine ylide, remote ammonium", "C[N+](C)(C)CC=CC=[N+](C)[CH-]C", 8),
]


@pytest.mark.parametrize("name,smiles,rotors", _REMOTE_CARRIERS)
def test_a_remote_radical_or_ion_does_not_remove_a_rotor_from_the_zwitterion_it_sits_beside(name, smiles, rotors):
    from rdkit import Chem

    assert structural_rotor_count(Chem.AddHs(Chem.MolFromSmiles(smiles))) == rotors, name


_MANY_RADICALS = "".join(["C=C[CH]C"] * 10)


def test_a_molecule_with_too_many_forms_to_enumerate_keeps_the_radical_beside_pi_guard():
    from rdkit import Chem

    from app.chemistry.resonance import resonance_forms

    mol = Chem.AddHs(Chem.MolFromSmiles(_MANY_RADICALS))
    assert resonance_forms(mol)[1], "the molecule must be too large to enumerate for this test to mean anything"
    # Ten allyl-type radicals: each bond from a radical centre to its C=C is delocalised; the bond from the radical
    # to the spacer and the spacer to the next C=C are rotors, the last spacer being a methyl.
    assert structural_rotor_count(mol) == 2 * 10 - 1
    assert arc_thermo_target(_MANY_RADICALS, rotors_used=0, rotor_scans=0) == (
        "rotors, none used by the statmech",
        "single_conformer",
    )


@pytest.mark.parametrize(
    ("name", "smiles", "rotors"),
    [
        # Six benzyl-type radicals in a row: the radical-to-ring bonds are delocalised; the five ring-to-CH2 bonds
        # and the six CH2-to-radical bonds are rotors.
        ("aromatic ring", "".join(["C[CH]c1ccccc1"] * 6), 11),
        # Ten acyl-methyl radicals: every bond beside a radical centre is delocalised but the last, to a methyl.
        ("C=O", "".join(["C(=O)[CH]"] * 10) + "C", 1),
        ("C=N", "".join(["C(=N)[CH]"] * 10) + "C", 1),
        ("C=S", "".join(["C(=S)[CH]"] * 10) + "C", 1),
    ],
)
def test_the_capped_fallback_leaves_out_a_radical_beside_an_aromatic_ring_a_carbonyl_or_an_imine(name, smiles, rotors):
    from rdkit import Chem

    from app.chemistry.resonance import resonance_forms

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert resonance_forms(mol)[1], f"{name}: the molecule must be too large to enumerate"
    assert structural_rotor_count(mol) == rotors, name


def test_the_capped_fallback_follows_the_same_split_between_ions_and_neutral_closed_shell_molecules():
    from rdkit import Chem

    from app.chemistry.resonance import resonance_forms

    # Ten allyl anions: a net charge, so the carbanion centre beside each C=C is delocalised and its bond is no rotor.
    ion = Chem.AddHs(Chem.MolFromSmiles("".join(["C(C=C[CH2-])C"] * 10)))
    # Ten allyl anions and ten ammonium groups: neutral and closed shell, so no bond is left out.
    neutral = Chem.AddHs(Chem.MolFromSmiles("".join(["C(C=C[CH2-])(C[NH3+])"] * 10)))
    # Ten allyl cations: the carbocation centre beside each C=C is delocalised, as the carbanion's is.
    cation = Chem.AddHs(Chem.MolFromSmiles("".join(["C(C=C[CH2+])C"] * 10)))
    assert resonance_forms(ion)[1] and resonance_forms(neutral)[1] and resonance_forms(cation)[1]
    assert structural_rotor_count(ion) == 29
    assert structural_rotor_count(cation) == 29
    # Ten allyl radicals and an azomethine ylide: the ylide's own carbanion beside N+ is not the radicals' to delocalise, and its N+-C- bond is no rotor.
    ylide = Chem.AddHs(Chem.MolFromSmiles("".join(["C=C[CH]C"] * 10) + "C=[N+](C)[CH-]C"))
    assert resonance_forms(ylide)[1]
    assert structural_rotor_count(ylide) == 22
    assert structural_rotor_count(neutral) == 49


def test_the_capped_fallback_can_depend_on_how_the_species_is_drawn():
    from rdkit import Chem

    from app.chemistry.resonance import resonance_forms

    spacer = "".join(["C=C[CH]C"] * 10)
    counts = {}
    for drawn, group in (("neutral", "NC=O"), ("zwitterion", "[NH+]=C[O-]")):
        mol = Chem.AddHs(Chem.MolFromSmiles(spacer + group))
        assert resonance_forms(mol)[1]
        counts[drawn] = structural_rotor_count(mol)
    assert counts == {"neutral": 21, "zwitterion": 20}


def test_the_table_writes_every_species_more_than_one_way_where_it_has_one():
    multiple = [name for name, _, written in _ROTORS if len(set(written)) > 1]
    assert len(multiple) >= 10


@pytest.mark.parametrize(
    "smiles,branch,kind",
    [
        ("[CH2]C=O", "no rotor and no ring", "equilibrium_ensemble"),
        ("C=C[O]", "no rotor and no ring", "equilibrium_ensemble"),
        ("CC(=O)[CH2]", "rotors, none used by the statmech", "single_conformer"),
        ("C=C[CH]C=C", "no rotor and no ring", "equilibrium_ensemble"),
        ("[CH2]C=CC=C", "no rotor and no ring", "equilibrium_ensemble"),
        ("[CH]1C=CC=C1", "ring and no rotor", "single_conformer"),
    ],
)
def test_a_species_written_as_any_resonance_form_gives_one_branch(smiles, branch, kind):
    assert arc_thermo_target(smiles, rotors_used=0, rotor_scans=0) == (branch, kind)


def test_every_recorded_payload_states_the_target_the_rule_gives():
    declare = _declare()
    paths = declare.payload_paths()
    assert len(paths) == 13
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
    assert decided == 50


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
    assert named == 3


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


def test_the_builder_states_no_target_for_rotors_with_no_readable_arkane_conformer(monkeypatch):
    assert "thermodynamic_target" not in _built(monkeypatch, "CCCC", arkane=False)["thermo"]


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
    assert compared == 50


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


def test_scans_with_no_readable_pivots_count_as_not_delocalised_so_an_allyl_radicals_unused_scans_decide():
    """A scan that records no pivots, or whose geometry the species does not match, is a localised scan."""
    from tckdb_schemas.chemistry import RotorFacts, thermo_target_from_structure

    scans = [{"key": "s_scan_1", "type": "scan"}, {"key": "s_scan_2", "type": "scan"}]
    species = _species("[CH2]C=C", calculations=scans, statmech={"torsions": []})
    assert species_thermo_target(species) == (
        "rotors, none used by the statmech",
        {"kind": "single_conformer", "conformer_key": "s_conf"},
    )
    reported = thermo_target_from_structure("[CH2]C=C", rotor_facts=RotorFacts(0, 2, delocalised_scans=2))
    assert reported.kind == "equilibrium_ensemble"


def _recorded(scenario: str, smiles: str) -> dict:
    """The species block with this SMILES in a recorded run's payload, torsions and all."""
    (path,) = sorted((FIXTURES / scenario / "tckdb_payloads" / "computed_reaction").glob("*.payload.json"))
    found = [s for s in json.loads(path.read_text(encoding="utf-8"))["species"] if s["species_entry"]["smiles"] == smiles]
    assert len(found) == 1, f"{scenario}: {len(found)} species with SMILES {smiles}"
    return found[0]


def _with_torsions_unused(species: dict, treatment: str = "harmonic") -> dict:
    """The recorded species with every torsion treated as ``treatment`` (a vibration by default), nothing else changed."""
    changed = json.loads(json.dumps(species))
    for torsion in changed["statmech"]["torsions"]:
        torsion["treatment_kind"] = treatment
    return changed


def test_an_allyl_radicals_recorded_scan_is_delocalised_so_its_unused_torsion_leaves_the_structure_to_decide():
    allyl = _with_torsions_unused(_recorded("rotor_scan_9", "[CH2]C=C"))
    assert [c["type"] for c in allyl["calculations"]].count("scan") == 1
    assert delocalised_scan_count(allyl) == 1
    assert species_thermo_target(allyl) == ("no rotor and no ring", {"kind": "equilibrium_ensemble"})


@pytest.mark.parametrize(
    "scenario,smiles,scans",
    [
        ("rotor_scan_3", "CC", 1),
        ("rotor_scan_9", "CCC", 2),
        ("rotor_scan_9", "C[CH]C", 2),
        ("rotor_scan_9", "C=CC", 1),
        ("rotor_scan_4", "CC(C)C", 3),
    ],
)
def test_a_localised_species_recorded_scans_are_not_delocalised_and_still_give_the_single_conformer(
    scenario, smiles, scans
):
    species = _with_torsions_unused(_recorded(scenario, smiles))
    assert [c["type"] for c in species["calculations"]].count("scan") == scans
    assert delocalised_scan_count(species) == 0
    assert species_thermo_target(species) == (
        "rotors, none used by the statmech",
        {"kind": "single_conformer", "conformer_key": species["conformers"][0]["key"]},
    )


def test_one_delocalised_scan_among_three_leaves_two_localised_scans_that_decide():
    """An alpha-carbonyl radical: the C-C(=O) bond is delocalised, the two methyl torsions are not."""
    species = _with_torsions_unused(_recorded("rotor_scan_5", "C[C](C)C=O"))
    assert delocalised_scan_count(species) == 1
    assert species_thermo_target(species)[1]["kind"] == "single_conformer"


def test_a_multi_dimensional_scan_is_delocalised_only_when_every_pivot_is():
    species = _recorded("rotor_scan_5", "C[C](C)C=O")
    scans = [c for c in species["calculations"] if c.get("type") == "scan"]
    delocalised = next(c for c in scans if _pivots_of(c) == [(2, 4)])
    localised = next(c for c in scans if c is not delocalised)
    delocalised_coordinate = delocalised["scan_result"]["coordinates"][0]
    localised_coordinate = localised["scan_result"]["coordinates"][0]
    mixed_coordinates = [delocalised_coordinate, localised_coordinate]
    both_coordinates = [delocalised_coordinate, delocalised_coordinate]
    mixed = {**species, "calculations": [{**delocalised, "scan_result": {"coordinates": mixed_coordinates}}]}
    both = {**species, "calculations": [{**delocalised, "scan_result": {"coordinates": both_coordinates}}]}
    assert delocalised_scan_count(mixed) == 0
    assert delocalised_scan_count(both) == 1


def _pivots_of(scan: dict) -> list[tuple[int, int]]:
    return [(k["atom2_index"], k["atom3_index"]) for k in scan["scan_result"]["coordinates"]]


@pytest.mark.parametrize(
    "scenario,smiles,pivots,expected",
    [
        ("rotor_scan_9", "[CH2]C=C", [(1, 2)], (True,)),
        ("rotor_scan_9", "[CH2]C=C", [(2, 3)], (True,)),
        ("rotor_scan_5", "C[C](C)C=O", [(1, 2), (2, 3), (2, 4)], (False, False, True)),
    ],
)
def test_the_recorded_geometries_say_which_scanned_bonds_are_delocalised(scenario, smiles, pivots, expected):
    from tckdb_schemas.chemistry import delocalised_pivots

    species = _recorded(scenario, smiles)
    (conformer,) = species["conformers"]
    assert delocalised_pivots(smiles, conformer["geometry"]["xyz_text"], pivots) == expected


def test_a_scan_naming_no_geometry_of_the_species_is_not_delocalised():
    allyl = _recorded("rotor_scan_9", "[CH2]C=C")
    assert delocalised_scan_count(allyl) == 1
    for change in ({"geometry_key": "elsewhere"}, {"geometry_key": None}):
        calculations = [{**c, **change} if c.get("type") == "scan" else c for c in allyl["calculations"]]
        assert delocalised_scan_count({**allyl, "calculations": calculations}) == 0


def test_arc_thermo_target_takes_the_delocalised_scans_of_the_run():
    assert arc_thermo_target("[CH2]C=C", rotors_used=0, rotor_scans=2, delocalised_scans=2) == (
        "no rotor and no ring",
        "equilibrium_ensemble",
    )
    assert arc_thermo_target("[CH2]C=C", rotors_used=0, rotor_scans=2) == (
        "rotors, none used by the statmech",
        "single_conformer",
    )


def test_a_torsion_treated_by_density_of_states_is_a_rotor_the_statmech_used():
    torsions = [{"torsion_index": i, "treatment_kind": "hindered_rotor_dos"} for i in (1, 2, 3)]
    species = _species("CCCC", statmech={"torsions": torsions})
    assert species_thermo_target(species) == ("rotor scan used by the statmech", {"kind": "equilibrium_ensemble"})


def test_a_rigid_top_or_a_torsion_with_no_treatment_is_not_a_rotor_the_statmech_used():
    for torsion in ({"torsion_index": 1, "treatment_kind": "rigid_top"}, {"torsion_index": 1}):
        species = _species("CC", statmech={"torsions": [torsion]})
        assert species_thermo_target(species)[1] == {"kind": "single_conformer", "conformer_key": "s_conf"}


def test_a_species_with_no_smiles_or_no_nameable_conformer_is_refused():
    with pytest.raises(ValueError, match="does not parse"):
        species_thermo_target(_species(""))
    with pytest.raises(Undecided, match="2 conformers"):
        species_thermo_target({**_species("CC"), "conformers": [{"key": "a"}, {"key": "b"}]})
    with pytest.raises(Undecided, match="0 conformers"):
        species_thermo_target({**_species("CC"), "conformers": []})


def test_the_backend_runs_the_package_rule_and_keeps_no_copy_of_it():
    """The server, the scripts and an adapter run one rule: the names here are the package's own objects."""
    from tckdb_schemas.chemistry import resonance as shared_resonance
    from tckdb_schemas.chemistry import rotors, thermo_target

    from app.chemistry import resonance as backend_resonance
    from scripts.arc_ingestion import thermo_target as script

    assert script.structural_rotor_count is rotors.structural_rotor_count
    assert script.ROTOR_TREATMENTS is thermo_target.ROTOR_TREATMENTS
    assert script.BRANCH_SCAN_USED is thermo_target.BRANCH_SCAN_USED
    assert script.BRANCH_ROTORS_UNUSED is thermo_target.BRANCH_ROTORS_UNUSED
    assert script.BRANCH_RIGID_ACYCLIC is thermo_target.BRANCH_RIGID_ACYCLIC
    assert script.BRANCH_RING is thermo_target.BRANCH_RING
    assert backend_resonance.resonance_forms is shared_resonance.resonance_forms
    assert backend_resonance.kekulized is shared_resonance.kekulized


def test_the_script_takes_its_target_from_the_package_rule():
    from tckdb_schemas.chemistry import RotorFacts, thermo_target_from_structure

    for smiles, used, scans in (("CCCC", 3, 3), ("CC", 0, 1), ("C", 0, 0), ("C1CC1", 0, 0), ("C=CC=C", 0, 0)):
        decided = thermo_target_from_structure(smiles, rotor_facts=RotorFacts(used, scans))
        assert arc_thermo_target(smiles, rotors_used=used, rotor_scans=scans) == (decided.branch, decided.kind)
