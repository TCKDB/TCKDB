## Reactions: Three reaction families defined by TCKDB

- `TCKDB_1,1_H2_elimination`, `TCKDB_1,2_H2_elimination` and `TCKDB_1,2_H_shift` (closed-shell) are derived from an entry's structures when no RMG family fits, and a depositor may declare them. Their definitions are in `backend/data/tckdb_reaction_families/`, in the form of the RMG family files; the RMG data is unchanged.
- New revision `d8f2b6c1a9e4` seeds the three `reaction_family` rows and adds `reaction_entry_family_derivation.tckdb_family_data_digest`. Its downgrade stops while an entry declares one of the families or a stored derivation lists one.
- `METHOD_VERSION` is 7, so every stored derivation is out of date after the upgrade. Run `backend/scripts/ops/derive_reaction_families.py --apply` afterwards; until then the `family` filter cannot consider entries that state no family.
- Additive API fields: `origin` (`rmg` or `tckdb`) on every listed family and on `family_filter` and the reaction-families vocabulary, `reaction_family_origin` on the reaction lookup summary, and `tckdb_family_data` beside `family_data`. `family_display.inconclusive_families` is also set beside a derived TCKDB family, naming the RMG families that are not ruled out.
- Frontend: the derived-family popover, the family filter options and the derived-families line say which families are TCKDB's.
- `tckdb-schemas` 0.232.0 and `tckdb-client` 0.303.0.
