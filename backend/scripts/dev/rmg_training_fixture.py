"""Write the RMG training-reaction fixture used by ``tests/services/test_reaction_family_rmg_training.py``.

A developer tool, not part of the runtime package and never run in CI: it needs RMG-Py, which the test environment
does not have. It reads the training reactions of the RMG-database kinetics families, samples a bounded number per
family together with a list of pinned reactions, writes each species as SMILES, charge and multiplicity (what the server
receives), and records for every reaction which of the implemented families RMG-Py itself generates for it.

    git -C ~/code/RMG-database rev-parse HEAD     # the commit the families were copied from
    cd backend && PYTHONPATH=. conda run -n rmg_env python scripts/dev/rmg_training_fixture.py \\
        --database ~/code/RMG-database --rmg-py ~/code/RMG-Py \\
        --out tests/integration/fixtures/rmg_database_training/training_reactions.json

RMG-Py's verdict is taken one family at a time, on every resonance structure of both sides, in both directions, with
RMG's own resonance-aware product comparison. ``KineticsDatabase.generate_reactions_from_families`` is not used: it
merges identical reactions of different families and so hides genuine double fits.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PER_FAMILY = 30

#: Reactions always kept: the ones a derivation rule decides (a family RMG rules out, a charge-separated carbon
#: monoxide, a reaction RMG-Py generates under a second family), as (folder family, reaction label).
PINNED = (
    ("1,2_shiftC", "C7H5 <=> C7H5-2"),
    ("1,2_shiftC", "C7H5-2 <=> C7H5"),
    ("Br_Abstraction", "BrHO-2 + O <=> HO-2 + BrO"),
    ("Cl_Abstraction", "CH3Cl-2 + CH2-2 <=> CH2Cl + CH3"),
    ("Cl_Abstraction", "ClHO-2 + O <=> ClO-3 + HO"),
    ("Disproportionation", "HO2-3 + CH2N-2 <=> CH3N + O2-2"),
    ("Disproportionation", "HO2-3 + H2N <=> H3N + O2-2"),
    ("Disproportionation", "HO2-3 + H2NO-2 <=> H3NO + O2-2"),
    ("Disproportionation", "HO2-3 + H2NO-4 <=> H3NO-2 + O2-2"),
    ("Disproportionation", "HO2-3 + H3N2-2 <=> H4N2 + O2-2"),
    ("H_Abstraction", "CH4b + C2 <=> C2H-2 + CH3_p23"),
    ("H_Abstraction", "HNO2 + CH3_r3 <=> CH4b + NO2_p"),
    ("H_Abstraction", "HNO2 + H <=> H2_p + NO2_p"),
    ("H_Abstraction", "HNO2 + NH2_r3 <=> NH3_p23 + NO2_p"),
    ("H_Abstraction", "HNO2 + OH <=> H2O_p + NO2_p"),
    ("H_Abstraction", "HNO2 + O_rad <=> OH_p23 + NO2_p"),
    ("H_Abstraction", "N2H3_r12 + CH3_r3 <=> CH4p + H2NN(S)_p23"),
    ("H_Abstraction", "NH2_r3 + N2H3_r12 <=> NH3_p23 + H2NN(S)_p23"),
    ("H_Abstraction", "NH_r3 + N2H3_r12b <=> NH2_p23 + N2H2(T)_p1"),
    ("H_Abstraction", "OH + N2H3_r12 <=> H2O_p + H2NN(S)_p23"),
    ("Intra_R_Add_Endocyclic", "C10H11-11 <=> C10H11-12"),
    ("Intra_R_Add_Endocyclic", "C10H11-21 <=> C10H11-22"),
    ("Intra_R_Add_Endocyclic", "C10H11-25 <=> C10H11-26"),
    ("Intra_R_Add_Endocyclic", "C10H11-27 <=> C10H11-28"),
    ("Intra_R_Add_Endocyclic", "C10H11-29 <=> C10H11-30"),
    ("Intra_R_Add_Endocyclic", "C10H11-3 <=> C10H11-4"),
    ("Intra_R_Add_Endocyclic", "C10H11-31 <=> C10H11-32"),
    ("Intra_R_Add_Endocyclic", "C10H11-39 <=> C10H11-40"),
    ("Intra_R_Add_Endocyclic", "C10H11-41 <=> C10H11-42"),
    ("Intra_R_Add_Endocyclic", "C10H11-5 <=> C10H11-6"),
    ("Intra_R_Add_Exocyclic", "C10H11 <=> C10H11-2"),
    ("Intra_R_Add_Exocyclic", "C10H11-3 <=> C10H11-4"),
    ("Intra_ene_reaction", "C10H9 <=> C10H9-2"),
    ("Intra_ene_reaction", "C10H9-3 <=> C10H9-4"),
    ("Intra_ene_reaction", "C7H7-5 <=> C7H7-6"),
    ("Li_Addition_MultipleBond", "C2H4 + Li <=> C2H4Li"),
    ("Li_Addition_MultipleBond", "C3H4LiO3 <=> C3H4O3 + Li"),
    ("Li_Addition_MultipleBond", "CH2LiO <=> CH2O + Li"),
    ("Li_Addition_MultipleBond", "CH3LiN <=> CH3N + Li"),
    ("R_Addition_COm", "C2H3 + CO <=> C3H3O"),
    ("R_Addition_COm", "C2H3O <=> CO + CH3"),
    ("R_Addition_COm", "C2H5 + CO <=> C3H5O"),
    ("R_Addition_COm", "C3H5O <=> CO + C2H5"),
    ("R_Addition_COm", "C3H7 + CO <=> C4H7O"),
    ("R_Addition_COm", "C3H7-2 + CO <=> C4H7O-2"),
    ("R_Addition_COm", "C5H5O + CO <=> C6H5O2"),
    ("R_Addition_COm", "CH3 + CO <=> C2H3O"),
    ("R_Addition_COm", "CH3O + CO <=> C2H3O2"),
    ("R_Addition_COm", "CH3S + CO <=> C2H3OS"),
    ("R_Addition_COm", "H + CO <=> CHO"),
    ("R_Addition_CSm", "C2H5 + CS <=> C3H5S"),
    ("R_Addition_CSm", "CH3 + CS <=> C2H3S"),
    ("R_Addition_CSm", "H + CS <=> CHS"),
    ("R_Addition_MultipleBond_Disprop", "C3H4LiO3 + C2H5 <=> C3H5LiO3-2 + C2H4"),
    ("intra_H_migration", "CH3OS <=> CH3OS"),
    ("intra_substitutionS_isomerization", "C2H5S2-3 <=> C2H5S2-4"),
)


#: Reactants for each family whose training set is empty. RMG-Py applies the family to them and one of the reactions it
#: generates is kept, so these families are tested by a reaction too. A reactant is a SMILES, or an adjacency list
#: where a SMILES cannot state the electronic state.
CONSTRUCTED_REACTANTS: dict[str, tuple[str, ...]] = {
    "1,2_XY_interchange": ("CC(F)CCl",),
    "1,2_shiftS": ("CS[CH2]",),
    "Cyclic_Thioether_Formation": ("[CH2]CCSSC",),
    "Intra_RH_Add_Endocyclic": ("CCCCC=C",),
    "Intra_RH_Add_Exocyclic": ("CCCCC=C",),
    "Intra_R_Add_ExoTetCyclic": ("[CH2]CCOO",),
    "Intra_Retro_Diels_alder_bicyclic": ("C1=CC2CCC2CC1",),
    "Korcek_step1": ("CC(=O)CC(C)OO",),
    "Korcek_step1_cat": ("CC(=O)CC(C)OO", "CC(=O)O"),
    "Korcek_step2": ("CC1(O)CC(C)OO1",),
    "intra_substitutionCS_cyclization": ("[CH2]CCSC",),
    "lone_electron_pair_bond": ("N", "multiplicity 1\n1 O u0 p3 c0"),
}

#: A reaction arrow in a training label: ``<=>`` or ``=>``, or ``=`` set off by spaces.
_ARROW = re.compile(r"\s*<?=>\s*|\s+=\s+")

#: Families whose training reactions are written on a catalyst surface: a surface site has no SMILES.
SURFACE_PREFIX = "Surface_"


def _read_labels(reactions_py: Path) -> list[str]:
    return re.findall(r'label\s*=\s*"([^"]+)"', reactions_py.read_text())


def _even_sample(items: list, count: int) -> list:
    if len(items) <= count:
        return list(items)
    return [items[(i * len(items)) // count] for i in range(count)]


#: The atom-type features RMG-Py tests, in the order of ``AtomType.get_features``.
ATOM_FEATURES = (
    "single", "all_double", "r_double", "o_double", "s_double", "triple", "quadruple", "benzene", "lone_pairs", "charge",
)


def write_atom_types(out: Path, rmg_py: str) -> None:
    """RMG-Py's atom-type definitions, without the surface and electron types, as JSON."""
    from rmgpy.molecule.atomtype import ATOMTYPES

    types = {}
    for label, atom_type in ATOMTYPES.items():
        if label.startswith(("X", "Rx")) or label == "e":
            continue
        types[label] = {
            "generic": sorted(a.label for a in atom_type.generic),
            "specific": [a.label for a in atom_type.specific],
            "features": {ATOM_FEATURES[i]: list(value) for i, value in enumerate(atom_type.get_features())},
        }
    provenance = {"source": "RMG-Py rmgpy/molecule/atomtype.py", "rmg_py": rmg_py, "licence": "MIT (see LICENSE.txt)"}
    lines = ",\n".join(f" {json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in types.items())
    out.write_text('{"provenance": ' + json.dumps(provenance) + ',\n"types": {\n' + lines + "\n}}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--rmg-py", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--atom-types-out", type=Path, help="also write RMG-Py's atom-type definitions here")
    args = parser.parse_args()
    sys.path.insert(0, str(args.rmg_py))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    from rmgpy.data.kinetics.database import KineticsDatabase
    from rmgpy.molecule import Molecule
    from rmgpy.species import Species

    from app.chemistry.reaction_families.rmg_groups import derivable_family_names
    from tests.services._reaction_family_corpus import _species_from_adjacency_list

    implemented = derivable_family_names()

    root = args.database / "input" / "kinetics" / "families"
    commit = subprocess.run(
        ["git", "-C", str(args.database), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    rmg_py = subprocess.run(
        ["git", "-C", str(args.rmg_py), "describe", "--tags", "--always"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if args.atom_types_out:
        write_atom_types(args.atom_types_out, rmg_py)
    database = KineticsDatabase()
    database.load_families(str(root), families=list(implemented))

    species_table: list[dict] = []
    species_index: dict[tuple, int] = {}
    reactions: list[dict] = []
    skipped = {
        "unreadable_species": 0,
        "oracle_failed": 0,
        "multiplicity_or_charge_disagrees": 0,
        "label_without_one_arrow": 0,
    }
    training_families: list[str] = []
    surface_families: list[str] = []
    empty_families: list[str] = []
    pinned = set(PINNED)
    seen_pinned: set[tuple[str, str]] = set()

    for folder in sorted(root.iterdir()):
        dictionary, reactions_py = folder / "training" / "dictionary.txt", folder / "training" / "reactions.py"
        if not (dictionary.exists() and reactions_py.exists()):
            continue
        if folder.name.startswith(SURFACE_PREFIX):
            surface_families.append(folder.name)
            continue
        if not _read_labels(reactions_py):
            empty_families.append(folder.name)
            continue
        training_families.append(folder.name)
        texts: dict[str, str] = {}
        for block in dictionary.read_text().strip().split("\n\n"):
            name, _, body = block.strip().partition("\n")
            texts[name.strip()] = body
        readable: dict[str, tuple] = {}

        def read(name: str, folder=folder, texts=texts, readable=readable):
            if name in readable:
                return readable[name]
            try:
                corpus = _species_from_adjacency_list(name, texts[name])
                molecule = Molecule().from_adjacency_list(texts[name])
                molecule.clear_labeled_atoms()
                if molecule.multiplicity != corpus.multiplicity or molecule.get_net_charge() != corpus.charge:
                    skipped["multiplicity_or_charge_disagrees"] += 1
                    readable[name] = None
                else:
                    readable[name] = (corpus, molecule)
            except Exception:
                skipped["unreadable_species"] += 1
                readable[name] = None
            return readable[name]

        candidates: list[tuple[str, list[list[str]]]] = []
        labels = sorted(set(_read_labels(reactions_py)))
        for label in labels:
            parts = _ARROW.split(label)
            if len(parts) != 2:
                skipped["label_without_one_arrow"] += 1
                continue
            left, right = parts
            sides = [[n.strip() for n in side.split("+")] for side in (left, right)]
            if all(n in texts and read(n) is not None for side in sides for n in side):
                candidates.append((label, sides))
        keep = {label for label, _ in _even_sample(candidates, PER_FAMILY)}
        keep |= {label for label, _ in candidates if (folder.name, label) in pinned}
        seen_pinned |= {(folder.name, label) for label, _ in candidates if (folder.name, label) in pinned}
        for label, sides in candidates:
            if label not in keep:
                continue
            ids: list[list[int]] = []
            for side in sides:
                row = []
                for name in side:
                    corpus, _molecule = read(name)
                    key = (corpus.smiles, corpus.charge, corpus.multiplicity)
                    if key not in species_index:
                        species_index[key] = len(species_table)
                        species_table.append(
                            {
                                "name": name,
                                "smiles": corpus.smiles,
                                "charge": corpus.charge,
                                "multiplicity": corpus.multiplicity,
                            }
                        )
                    row.append(species_index[key])
                ids.append(row)
            identity = sorted(ids[0]) == sorted(ids[1])
            try:
                families = [] if identity else _rmg_families(database, implemented, read, sides, Species)
            except Exception:
                skipped["oracle_failed"] += 1
                continue
            # Free electrons the folder's family releases (negative: consumes); the label does not write them.
            electrons = database.families[folder.name].electrons if folder.name in implemented else 0
            reactions.append(
                {
                    "family": folder.name,
                    "label": label,
                    "reactants": ids[0],
                    "products": ids[1],
                    "identity": identity,
                    **({"electrons": electrons} if electrons else {}),
                    "rmg_families": families,
                }
            )

    constructed = _constructed(database, implemented, empty_families, _species_from_adjacency_list, Molecule, Species)

    kept_families = {r["family"] for r in reactions}
    unrepresented = sorted(set(training_families) - kept_families)
    missing = pinned - seen_pinned
    if missing:
        raise SystemExit(f"pinned reactions not found in the training data: {sorted(missing)}")
    provenance = {
        "source": "RMG-database, input/kinetics/families/<family>/training/{dictionary.txt,reactions.py}",
        "licence": "MIT (see LICENSE.txt)",
        "rmg_database_commit": commit,
        "rmg_database_release": "4.0.0",
        "rmg_py": rmg_py,
        "implemented_families": list(implemented),
        "sampling": f"per family with training data: up to {PER_FAMILY} reactions evenly spaced over the label-sorted "
        "reactions whose species both readers take, plus the pinned reactions",
        "rmg_families": "implemented families RMG-Py generates for the reaction one family at a time, on every "
        "resonance structure, in both directions, products compared with RMG's resonance-aware isomorphism",
        "electrons": "per reaction, the electrons attribute of the RMG-Py family object of its folder: free electrons "
        "released (negative: consumed) by the reaction as written, which neither its label nor its sides list; absent "
        "when zero",
        "training_families": training_families,
        "surface_families_excluded": surface_families,
        "surface_exclusion_reason": "training reactions of species adsorbed on a catalyst surface; a surface site has "
        "no SMILES, charge and multiplicity",
        "families_with_an_empty_training_set": empty_families,
        "families_without_reactions": unrepresented,
        "skipped": skipped,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as handle:
        handle.write('{"provenance": ' + json.dumps(provenance, indent=1) + ',\n"species": [\n')
        handle.write(",\n".join(json.dumps(s, separators=(",", ":")) for s in species_table))
        handle.write('\n],\n"reactions": [\n')
        handle.write(",\n".join(json.dumps(r, separators=(",", ":")) for r in reactions))
        handle.write('\n],\n"constructed": [\n')
        handle.write(",\n".join(json.dumps(r, separators=(",", ":")) for r in constructed))
        handle.write("\n]}\n")
    print(f"{len(reactions)} reactions, {len(species_table)} species, skipped {skipped}")
    print(f"{len(training_families)} training families, {len(surface_families)} surface, {len(empty_families)} empty")
    print(f"families without a reaction in the fixture: {unrepresented}")
    return 0


def _constructed(database, implemented: tuple[str, ...], empty_families, read_species, molecule_class, species_class):
    """One reaction RMG-Py generates for each family with no training reaction, with RMG-Py's verdict on it."""
    wanted = [name for name in empty_families if name in implemented]
    if unseeded := sorted(set(wanted) - set(CONSTRUCTED_REACTANTS)):
        raise SystemExit(f"families with no training reaction and no seed reactants: {unseeded}")
    built = []
    for name in wanted:
        reactants = []
        for text in CONSTRUCTED_REACTANTS[name]:
            molecule = molecule_class().from_adjacency_list(text) if "\n" in text else molecule_class(smiles=text)
            item = species_class(molecule=[molecule])
            item.generate_resonance_structures()
            reactants.append(item.molecule)
        generated = database.families[name].generate_reactions(reactants)
        if not generated:
            raise SystemExit(f"RMG-Py generates no {name} reaction for its seed reactants")
        entries: dict[str, tuple] = {}

        def entry(molecule, entries=entries) -> str:
            label = f"s{len(entries)}"
            adjacency = molecule.to_adjacency_list()
            plain = molecule.copy(deep=True)
            plain.clear_labeled_atoms()
            entries[label] = (read_species(label, adjacency), plain)
            return label

        def signature(reaction) -> tuple:
            return tuple(sorted(m.to_smiles() for m in reaction.products))

        reaction = min(generated, key=signature)
        sides = [[entry(m) for m in reaction.reactants], [entry(m) for m in reaction.products]]
        row = {"family": name}
        for key, side in (("reactants", sides[0]), ("products", sides[1])):
            row[key] = [
                {"smiles": c.smiles, "charge": c.charge, "multiplicity": c.multiplicity}
                for c, _ in (entries[n] for n in side)
            ]
        if database.families[name].electrons:
            row["electrons"] = database.families[name].electrons
        row["rmg_families"] = _rmg_families(database, implemented, entries.__getitem__, sides, species_class)
        built.append(row)
    return built


def _rmg_families(database, implemented: tuple[str, ...], read, sides: list[list[str]], species_class) -> list[str]:
    """The implemented families RMG-Py generates for the reaction, either way round."""

    def species(names: list[str]) -> list:
        built = []
        for name in names:
            _corpus, molecule = read(name)
            item = species_class(molecule=[molecule.copy(deep=True)])
            item.generate_resonance_structures()
            built.append(item)
        return built

    left, right = species(sides[0]), species(sides[1])
    found: list[str] = []
    for name in implemented:
        family = database.families[name]
        for source, target in ((left, right), (right, left)):
            if family.generate_reactions([s.molecule for s in source], products=target):
                found.append(name)
                break
    return found


if __name__ == "__main__":
    raise SystemExit(main())
