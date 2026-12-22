## Reactions: derive the lithium cation families

- Reaction families are derived for the six `Cation_*` families of RMG's data set, whose reactions consume a free
  electron, such as CH4 + Li+ + e- <=> CH3 + LiH. Only the `Surface_*` families are not checked.
- A participant of species kind `electron` no longer makes the derivation `structures_missing`. A family is applied
  only where the free electrons of the two sides agree with its electron count, so no other family is derived for a
  reaction with an electron.
- The mapped reaction SMILES of a match leaves the electron out.
- A declared `Cation_*` family is now compared (`fits` or `not_derived`) where it read `not_checked`.
- The derivation method version is 9, so stored derivations are stale until
  `backend/scripts/ops/derive_reaction_families.py --apply` is run.
