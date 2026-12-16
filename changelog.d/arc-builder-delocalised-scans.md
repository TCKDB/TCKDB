## ARC ingestion: the builder counts scans on delocalised bonds

- The in-tree ARC thermo-target rule (`backend/scripts/arc_ingestion/thermo_target.py`) maps each scan's pivot atoms onto
  the species' molecular graph and passes the scans that turn a delocalised bond as `delocalised_scans`, so an allyl-type
  radical whose scanned torsion the statmech does not use gets the same target as a producer that reads the mark from its
  own run. A scan with no readable pivots, no matching geometry or a geometry that does not match the species counts as
  localised, as before.
- `tckdb-schemas` 0.229.0 exports `structural_rotor_bonds`, `resonance_multiple_bonds`, `geometry_atom_map` and
  `delocalised_pivots` from `tckdb_schemas.chemistry`, so a producer does not reimplement the rotor rule. Rotor counts and
  the server's thermo-target rule and verdicts are unchanged.
- `tckdb-schemas` 0.229.0 (the backend floor moves with it) and `tckdb-client` 0.294.0, window `>=0.229,<0.230`.
