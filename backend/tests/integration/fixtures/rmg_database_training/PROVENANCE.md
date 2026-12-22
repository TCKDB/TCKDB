# RMG-database training reactions (sample) with RMG-Py's verdict

A bounded sample of the training reactions of the RMG-database kinetics families, used by
`tests/services/test_reaction_family_rmg_training.py` to check the reaction-family derivation on reactions of every
family, the excluded ones included.

| File | Role |
|---|---|
| `training_reactions.json` | species (SMILES, charge, multiplicity), reactions and, per reaction, the free electrons its family releases or consumes and the implemented families RMG-Py generates for it |
| `atom_types.json` | RMG-Py's atom-type definitions (not the surface and electron types), used by `tests/services/test_reaction_family_atom_types.py` |
| `LICENSE.txt` | RMG-database's MIT notice |

**Source.** [RMG-database](https://github.com/ReactionMechanismGenerator/RMG-database), commit
`6391cc4f75341803605d9ad17417e14cf2db1f59` (release 4.0.0 plus later commits), the commit the family files under
`backend/data/rmg_kinetics_families/` were copied from. Each family's `input/kinetics/families/<family>/training/`
`dictionary.txt` and `reactions.py` give the species and the reactions.

**Licence.** MIT. The reactions and species are reduced to SMILES, charge, multiplicity and the reaction label; the
notice is in `LICENSE.txt`.

**Electrons.** `electrons` on each reaction is the attribute of that name on the RMG-Py family object of its folder:
the free electrons the reaction releases (negative: consumes). RMG writes none of them in the label or the sides; `-1`
means one electron is consumed with the reactants (the cation families). The field is absent when it is zero.

**Constructed reactions.** `constructed` in `training_reactions.json` holds, for each implemented family whose training
set is empty, one reaction RMG-Py generates from the seed reactants listed in the generator, with RMG-Py's verdict.

**Atom types.** From RMG-Py's `rmgpy/molecule/atomtype.py` (MIT), at the version in the file's `provenance`.

**Coverage.** Every family whose `training/reactions.py` holds reactions is represented (`provenance.training_families`),
including reactions written irreversibly (`=>`) or with a bare `=`. Excluded, and listed in the provenance block with
the reason: the surface families (`provenance.surface_families_excluded`), whose training reactions are of species
adsorbed on a catalyst surface, which a SMILES, charge and multiplicity cannot state; and the families whose training
folder holds no reactions (`provenance.families_with_an_empty_training_set`). The test compares the fixture's families
with that list.

**Sampling.** For each family with training data, up to 30 reactions evenly spaced over the label-sorted reactions
whose species can be read, plus the pinned reactions listed in the generator (the cases a derivation rule decides).
Species are written from the adjacency lists with RMG's own multiplicity rule (the `multiplicity` line, else the
unpaired electrons plus one) and checked against RMG-Py's multiplicity and net charge.

**`rmg_families`.** The implemented families that RMG-Py (`git describe`: the version in `provenance.rmg_py`)
generates for the reaction, one family at a time, on every resonance structure of both sides, in both directions,
comparing products with RMG's resonance-aware isomorphism. `identity` marks a reaction whose two sides hold the same
species; RMG never generates one, so none is checked against `rmg_families`.

**Regenerate.** `backend/scripts/dev/rmg_training_fixture.py` with `--atom-types-out`, run in an environment with
RMG-Py (not in CI).
