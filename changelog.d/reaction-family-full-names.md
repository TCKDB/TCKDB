## API: Full names for reaction families
- Reaction-family display names are now a curated table of sentence-case names, each checked against the family's recipe, replacing the token-by-token expansion of the identifier (for example "Radical addition to a multiple bond" instead of "Radical Addition Multiple Bond").
- The identifier stays beside the name: `value` next to `display_name` on the reaction-families listing, and `reaction_family` next to `reaction_family_display` on a reaction entry.
- The six families that were shown as their raw identifier (`R_Addition_COm`, `R_Addition_CSm`, `Intra_R_Add_ExoTetCyclic` and three surface carbonate families) now have names; the unresolved list is empty and an identifier outside the table is still returned unchanged.
- Names are ASCII: formulas use plain digits (`HO2`, `CO2`) and hyphens are ASCII.
