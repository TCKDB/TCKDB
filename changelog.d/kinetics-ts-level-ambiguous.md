## Kinetics: report an ambiguous transition-state energy level

- A kinetics record that cites several transition-state energies (`ts_energy`, single point or composite) now derives `levels.energy` from all of them that belong to the rate's own transition state entry, as statmech and thermo do: when they stand at different levels, `levels.energy` is null and `levels.energy_source` is `ambiguous`; when they agree, the shared level is reported. Only the energy is ever ambiguous; geometry and frequency are unchanged.
- The calculation the provenance names (`ts_sp_calculation_id`, `ts_freq_*`, `ts_opt_*`) is unchanged.
- The reaction browse row lists no energy level for a record whose transition-state energies disagree.
- A level that a shown calculation also supplies is kept when the newest of several same-level energies is withheld under the `curated` profile.
