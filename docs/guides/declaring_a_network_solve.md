# Declaring what a network solve is

This page is for building a pressure-dependent network deposit. A solve can state what its outputs
are outputs *of* (`target`), the recipe it used (`protocol`) and the evidence it cites (`validation`); each fit can state which
**determination** it is a representation of. All are optional, attributed claims. TCKDB stores what you state,
never guesses, and anything not stated reads `null`, which means "not stated": not "valid everywhere" and not "independent".

Nothing here changes how networks are browsed or evaluated. The declarations let a later, opt-in selection establish
that two solves answer the same question before it compares them.

## Determinations and their fits

A determination is one channel's coefficient from one solve. A PLOG fit and a Chebyshev fit of the same solve output
are two representations of one determination, and they are not independent evidence for each other.

```json
{
  "channel_key": "association_path",
  "model_kind": "plog",
  "plog": {"entries": [ ... ]},
  "determination": {
    "key": "assoc",
    "representation_role": "complete",
    "observable": {"version": 1, "observable": "product_resolved_coefficient", "coefficient_basis": "kernel",
                   "reaction_order": 2, "degeneracy_applied": true}
  },
  "representation": {"version": 1, "key": "plog1", "fit_origin": "solver_output"}
}
```

- Send `determination` and `representation` together. Fits that state the same `key` share the determination and
  must state the same channel and observable. Each fit has its own `representation.key`.
- `reaction_order` must equal the number of species of the channel's source state, and the fit's own rate units
  (`rate_units`, and each PLOG entry's `a_units`) must be of that order: a unimolecular channel is `per_s`.
- A determination is addressed by `channel_key`; a fit named only by `source_state_key` and `sink_state_key` cannot
  declare one.
- A fit that states neither keeps the old rule: one entry per channel and model kind. Where a channel and model
  kind occur more than once, *every* entry of that group must declare its determination and representation key.
- `representation_role`: `complete` (a whole representation), `additive_component` (one term of a sum) or
  `overlapping_contribution` (contains part of what another fit contains, never summed).

## A table of rates and the error of its fits

A master-equation solve produces k at a grid of temperatures and pressures; a fit is made from that table. Deposit
the table as one more representation of the determination, beside the fits:

```json
{
  "channel_key": "association_path",
  "model_kind": "tabulated",
  "tabulated": {"points": [{"temperature_k": 300.0, "pressure_bar": 1.0, "rate_value": 1.2e12}, ...]},
  "rate_units": "cm3_mol_s",
  "determination": {"key": "assoc", ...},
  "representation": {"version": 1, "key": "table", "fit_origin": "solver_output"}
}
```

- A table alone is accepted. Its points are in K and bar, so `pressure_units` and `temperature_units` may be left out
  (or state `bar` and `kelvin`). It needs `rate_units`, of the order of the channel's source state, and it is not a
  `refit`.
- Refused (422): a temperature, pressure or rate that is not finite and above zero
  (`network_table_point_not_positive_finite`), a repeated temperature and pressure (`network_table_point_duplicate`),
  a point outside the `tmin_k`..`tmax_k` or `pmin_bar`..`pmax_bar` the table states itself
  (`network_table_point_outside_stated_range`), no `rate_units` (`network_table_rate_units_missing`), rate units of another order
  (`network_table_rate_units_contradict_order`), other axis units (`network_table_axis_units_not_bar_kelvin`) and
  `fit_origin: refit` (`network_table_origin_refit`). `context.field` names the point or field.
- When a determination holds a table and fits, TCKDB measures each Chebyshev and PLOG fit against the table at the
  table points inside the fit's `tmin_k`..`tmax_k` and `pmin_bar`..`pmax_bar` (a PLOG fit also only between its own
  pressures; a bound it does not state excludes nothing, except that a PLOG fit needs both `tmin_k` and `tmax_k`).
  Only `complete` representations are compared: an `additive_component` or `overlapping_contribution` fit, or
  such a table, is not the whole rate the other holds. A table and a fit are compared only inside a declared
  determination. It stores `max_log10_error` and `rms_log10_error` (of
  `log10(k_fit / k_table)`), `max_relative_error` (of `|k_fit / k_table - 1|`), the points used and the points
  outside the range, and reads them back as `fit_errors` on the fit, marked `computed_by_tckdb`. Rates are compared
  in common units.
- Fewer than 6 points inside the range, a fit that cannot be evaluated there, axes other than bar and kelvin, rate
  units that cannot be matched to the table's, a PLOG fit with no stated temperature range or a representation that
  is not `complete`: the upload is accepted with `network_fit_error_not_computed` and no
  error is stored.
- A fit error you state in `validation` (`representation_validation` with `max_log10_error`, `rms_log10_error` or
  `max_relative_error`) is kept as stated. If it differs by more than 0.05 (in log10 units; a relative error is compared as `log10(1 + e)`) from the computed
  error of every fit of its channels (over the entry's `domain`), the upload is accepted with `network_fit_error_disagrees_with_stated`.
  A stated error that names no channel is compared with every fit of the solve.

## The target

States are named by your local `key`; what is stored is each state's composition hash. A stated partition places
every state of the network exactly once (retained, eliminated, or in one lump). `bath_scope` must agree with the
solve's bath gas. `outputs` lists directed channels: `supplied` needs a determination of that channel, `unavailable`
says the solve does not give it (never zero), and `declared_zero` needs a `zero_basis`. `product_sets` name declared
complete sets of determinations; each is pinned when stored and several sets are separate competitors.

## What a declaration cannot contradict

The solve's own columns and rows stay authoritative, and a declaration that disagrees with one is refused, never
reconciled: `bath_scope` against the bath gas; a declared `validity` against the solve's temperature and pressure
range (it cannot exceed them); `protocol.barrier_basis` against the correction convention the stated state energies
and channel barriers carry (a classical electronic basis against one that includes zero-point energy, and the
converse; rows that state no convention contradict nothing); an output the catalog calls `unavailable` or
`declared_zero` against a fit that declares a determination of that channel. A validation entry's
`reference_solve_ref` must name a solve you may see; one that does not exist and one you may not see get the same
`unknown_network_solve_ref` (404).

## Refusals

`network_declaration_invalid` (`context.field` names the declaration) and `network_declaration_version_unsupported`
(only version `1`). A declaration that contradicts the network or a column of the solve is refused, never reconciled.

## Channel kinds

A channel's `kind` is derived from its two states, so you can leave it out: well to well is `isomerization`,
bimolecular or termolecular to well is `association`, well to bimolecular or termolecular is `dissociation`, and
bimolecular or termolecular to bimolecular or termolecular is `exchange`. If you send `kind` it must agree, or the
deposit is refused as `network_channel_kind_mismatch` (422). `mechanism` (`elementary` or `well_skipping`) is a
separate axis and does not change the kind.

## Surface key

Every state of a network has the same atoms and the same total charge. The server sums each state's participants
(stoichiometry counted, a free electron as charge only) and stores the result on the network as `surface_key`,
`<Hill formula>.q<charge>`: `H4N2.q0`, `CHO2.q-1`. You do not send it.

- The key counts an isotope as its element, so an isotopologue network shares the key of the unlabelled one.
- The states of one network must also hold the same count of each labelled isotope (D, T, 13C and the rest).
- Spin multiplicity and electronic state are not part of the key.
- Only state participants are counted: not a bath gas, not a species the network lists in another role.

A network whose states differ is refused as `network_state_surface_mismatch` (422). `context` names the state most
states agree with (`reference_state_key`) and at most nine states that differ from it (`state_keys`, with each
one's key in `surfaces`, its isotopic formula in `isotopic_surfaces` when a label is involved, and the number left
out in `not_listed_count`). A state that holds a pseudo species, or no atoms, is refused as
`network_state_surface_undetermined` (422).

A state of kind `well` is exactly one species with coefficient 1; anything else is refused as
`network_well_not_single_species` (422; `context` gives the state's key, `participant_count` and `molecule_count`).

Search networks on one surface with `surface_key`. The filter takes `<formula>.q<charge>` with the elements in any
order (`N2H4.q0` finds `H4N2.q0`) and echoes the key it searched; a value of another shape is a 422. Find networks by
the species of a well with `well_species_entry_ref`.
`well_species_entry_ref`.

## What a computed solve must state

A solve of kind `computed` (the default) is refused unless it states the three settings below. A `reported` solve,
whose k(T,P) were transcribed from a publication, is asked for none of them.

| Setting | Field | Refusal (422) |
|---|---|---|
| The program that solved the master equation, and its version | `solve.software_release` with `version` | `network_solve_software_missing` |
| The master-equation method | `solve.me_method` | `network_solve_method_missing` |
| The bath gas | `solve.bath_gas`, at least one component | `network_solve_bath_gas_missing` |

`solve.workflow_tool_release` does not stand in for `software_release`. The temperature and pressure range
(`tmin_k`, `tmax_k`, `pmin_bar`, `pmax_bar`) is required of every solve, and a computed solve gives an
energy-transfer model for each well and bath gas, or one `network_wide` entry.

`me_method` is one of:

| Token | Method |
|---|---|
| `modified_strong_collision` | modified strong collision |
| `reservoir_state` | reservoir state |
| `chemically_significant_eigenvalues` | chemically significant eigenvalues |
| `simulation_least_squares` | simulation least squares |
| `other` | any other method; `solve.note` then says which (`network_solve_method_note_missing` without it) |

Free text in `me_method` is refused as a validation error that lists the tokens. If `protocol.reduction_method` is
also stated it has to name the same method (`network_declaration_invalid`): the three shared tokens agree with
themselves, `other` agrees with `simulation_least_squares` and `other`, and `inverse_laplace` is compared with nothing.
The search filter `solve_method` takes the same tokens.

## Collision parameters, resolution and path treatments

Four settings of a computed solve are asked for. Each is optional, and a solve that leaves one out is stored with a
warning on the solve record; a `reported` solve is not asked.

- **Energy grid.** `grain_size_cm_inv` or `grain_count`. With neither: `network_solve_energy_grid_not_stated`. A
  missing `emax_kj_mol` is not reported.
- **Lennard-Jones parameters.** `solve.transport_sources[]` names, per species, the transport record the solve used:
  `{"species_key": "..."}` for the species' own `transport` block of this upload, or with `transport_ref` for a
  stored record. A well species or a bath gas without an entry: `network_solve_lennard_jones_not_linked`. No
  transport record is picked for you.
- **Resolution.** `solve.protocol.resolution` is `energy` or `energy_angular_momentum`. Not stated:
  `network_solve_resolution_not_stated`.
- **Path treatment.** `solve.channel_treatments[]` names a path by `channel_key`, `micro_reaction_key` and
  `transition_state_key` (null for a barrierless path) and gives its `treatment`: `rrkm`, `variational_tst`,
  `variational_tst_scan`, `vrc_tst`, `phase_space_theory`, `capture` or `inverse_laplace_transform`. The solve states
  the treatment only; what backs a barrierless rate (the MESS input and flux file of a VRC-TST rate, the scan, the model
  parameters) is deposited on the rate's own kinetics record. A barrierless path without an entry:
  `network_channel_barrierless_treatment_not_stated`. State the forward and the reverse channel of a path separately
  and with the same treatment.

An `inverse_laplace_transform` cites the rate it started from as `high_pressure_kinetics_ref`: a stored kinetics
record of the path's reaction whose `pressure_context` is `high_p_limit`. Deposit that rate first. The record may be
of either direction of the reaction, and the forward and the reverse channel of a path cite the same one.

A cited transport or kinetics record that is rejected or deprecated is refused. If a cited record is rejected or
deprecated after the solve was deposited, a curated read leaves the collision-parameter row out, and keeps the path
treatment with `high_pressure_kinetics_ref` null.

A solve's read lists every transport record it cites, including a reference-tier one (a library value with no
calculation behind it): the record is an input the solve was run with. Each row carries `tier`,
`scientific_origin`, `literature` and `note`, and `include_reference` does not change the list. The transport record's
own detail read and transport search still hide a reference-tier record without `include_reference=true`.

Refusals (422 unless noted):

| Code | When |
|---|---|
| `network_solve_transport_undeclared` | no `transport` block on the species and no `transport_ref` |
| `unknown_transport_ref` (404) | `transport_ref` names no transport record |
| `network_solve_transport_not_citable` | the transport record is rejected or deprecated |
| `network_solve_transport_species_mismatch` | the transport record belongs to another species entry |
| `network_solve_transport_no_lennard_jones` | the transport record holds no sigma and epsilon |
| `network_solve_transport_species_outside_solve` | the species is in no state of the network and is not a bath gas |
| `network_channel_treatment_path_undeclared` | the channel declares no such path |
| `network_channel_treatment_inconsistent` | two paths that are one reaction through one transition state differ |
| `network_channel_ilt_kinetics_required` | `inverse_laplace_transform` without `high_pressure_kinetics_ref` |
| `network_channel_high_pressure_kinetics_without_ilt` | another treatment with `high_pressure_kinetics_ref` |
| `unknown_kinetics_ref` (404) | `high_pressure_kinetics_ref` names no kinetics record |
| `network_channel_ilt_kinetics_not_citable` | the rate is rejected or deprecated |
| `network_channel_ilt_kinetics_reaction_mismatch` | the rate is of another reaction |
| `network_channel_ilt_kinetics_not_high_pressure_limit` | the rate's `pressure_context` is not `high_p_limit` |

Read them back with `GET /scientific/network-solves/{ref}?include=collision_parameters,channel_treatments`.
