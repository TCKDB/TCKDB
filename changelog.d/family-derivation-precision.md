## Reactions: Apply RMG forbidden groups and compare formal charges when deriving families

- The derived families of a reaction no longer include families RMG's own rules exclude. Each family's forbidden groups are applied to the reactants and to the products the family builds, with RMG's labelling rule (including how a product of `H_Abstraction` or `intra_H_migration` is labelled). Singlet oxygen from HO2 plus a radical is no longer a `Disproportionation`.
- Products are compared with the element and formal charge of each charged atom as well. Addition to carbon monoxide or monosulfide (`[C-]#[O+]`, `[C-]#[S+]`) is no longer listed under `R_Addition_MultipleBond`, because the product the template builds is charge-separated. A reaction whose two sides draw one species with different charge patterns (for example a charge-separated and a neutral NO2) is now not derived.
- The `Cdd` atom type (a carbon with two double bonds) is read, so `Intra_R_Add_Exocyclic` is checked against its forbidden group.
- `family_derivation.method_version` is `4`; derivations computed under version `3` are stale.
- The tests run the derivation on a sample of RMG's training reactions of every family with RMG-Py's own verdict for each.
- No schema or migration change.
