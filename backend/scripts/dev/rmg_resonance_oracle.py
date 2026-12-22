"""Ask RMG-Py which resonance forms it reacts, to check ``app/chemistry/reaction_families/forms.py``.

A developer tool, never run in CI: it needs RMG-Py.

    conda run -n rmg_env python scripts/dev/rmg_resonance_oracle.py --rmg-py ~/code/RMG-Py forms 'c1ccccc1' ...
    conda run -n rmg_env python scripts/dev/rmg_resonance_oracle.py --rmg-py ~/code/RMG-Py \\
        --database ~/code/RMG-database reaction FAMILY[,FAMILY] 'REACTANT.REACTANT>>PRODUCT'

``forms`` prints, as JSON, the reactive forms of each SMILES as adjacency lists. ``reaction`` prints, for each family
and each way round, the reactant forms RMG-Py generates the reaction from and whether its forward or reverse template
did.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rmg-py", type=Path, required=True)
    parser.add_argument("--database", type=Path)
    parser.add_argument("mode", choices=["forms", "reaction"])
    parser.add_argument("arguments", nargs="+")
    args = parser.parse_args()
    sys.path.insert(0, str(args.rmg_py))
    from rmgpy.molecule import Molecule
    from rmgpy.species import Species

    def species(smiles: str):
        item = Species(molecule=[Molecule(smiles=smiles)])
        item.generate_resonance_structures()
        return item

    if args.mode == "forms":
        out = {s: [m.to_adjacency_list() for m in species(s).molecule if m.reactive] for s in args.arguments}
        print(json.dumps(out, indent=1))
        return 0

    from rmgpy.data.kinetics.database import KineticsDatabase

    names, reaction = args.arguments
    database = KineticsDatabase()
    database.load_families(str(args.database / "input" / "kinetics" / "families"), families=names.split(","))
    left, right = ([species(s) for s in side.split(".")] for side in reaction.split(">>"))
    for name in names.split(","):
        family = database.families[name]
        for way, source, target in (("as written", left, right), ("reversed", right, left)):
            found = family.generate_reactions([s.molecule for s in source], products=target)
            hits = sorted(
                {
                    ("forward" if r.is_forward else "reverse")
                    + ": "
                    + " + ".join(m.to_smiles() for m in (r.reactants if r.is_forward else r.products))
                    for r in found
                }
            )
            print(name, way, hits or "nothing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
