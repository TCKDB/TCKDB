## Reactions: Apply RMG forbidden groups and compare formal charges when deriving families

- The derived families of a reaction no longer include families RMG's own rules exclude. Each family's forbidden groups are applied to the reactants and to the products the family builds, with RMG's labelling rule (including how a product of `H_Abstraction` or `intra_H_migration` is labelled). Singlet oxygen from HO2 plus a radical is no longer a `Disproportionation`.
- Products are compared with the element and formal charge of each charged atom as well, over the resonance forms of each side. Carbon monoxide and monosulfide are read as `[C-]#[O+]` and `[C-]#[S+]` whichever drawing is stored, so addition to them is no longer listed under `R_Addition_MultipleBond` and `CO_Disproportionation` is found for either drawing. A reaction whose two sides draw one species with charge patterns no resonance move links (for example a charge-separated and a neutral NO2, or a hydrogen added to the oxygen of nitrous oxide) is now not derived.
- A product that cannot be built is reported as not checked for that family, not ruled out.
- The `Cdd` atom type (a carbon with two double bonds) is read, so `Intra_R_Add_Exocyclic` is checked against its forbidden group.
- `family_derivation.method_version` is `4`; derivations computed under version `3` are stale.
- The tests run the derivation on a sample of RMG's training reactions of every family with RMG-Py's own verdict for each.
- No schema or migration change.
