## Conformers: A constrained optimisation is not a stationary point

- A conformer observation whose primary `opt` states `constraints` (a frozen bond, a point along a reaction path) defines no basin, joins none and represents none. It sits alone in a group of its own; no structure is filed into that group, and it earns no `conformer_basin_wide` warning. An `opt` without constraints is unchanged.
- The recompute (`reassign_conformer_groups`) applies the same rule, so a recompute after a deposit changes nothing. Groups that already hold a chained path point are corrected only when the owner-role reassignment next runs; no backfill is written.
- A frequency on such a conformer is not held to the species-minimum rule: no `n_imag_contradicts_minimum`, no `minimum_imaginary_modes_below_tau`, and `imaginary_mode_structural_flag` stays NULL. The imaginary count, magnitude and modes are stored as deposited. A frequency on an unconstrained optimisation is judged as before.
- `tckdb-schemas` 0.227.0, `tckdb-client` 0.292.0. No migration, no new column, no new environment variable, no change to the upload contract.
