## Reactions: match family templates on resonance forms

- The reaction family derivation matches templates on the resonance forms of each reactant that RMG-Py reacts, not only
  on the stored drawing, on both the product-match and atom-map routes.
- Reactions whose recipe changes a benzene ring bond are decided instead of being listed `benzene_bond_change`.
- A search cut short by the new bounds on forms and work is listed `resonance_form_limit`, a new value of the
  inconclusive reason in the API.
- `method_version` is 8. Stored derivations read as stale until
  `backend/scripts/ops/derive_reaction_families.py --apply` has run.
