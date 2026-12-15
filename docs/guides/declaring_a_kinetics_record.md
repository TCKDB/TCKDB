# Declaring what a kinetics record is

This page is for building a kinetics deposit. A rate record can state three things about
itself, all optional and all attributed claims: which **determination** it belongs to, what the
coefficient **is**, and how the rate was **produced**. TCKDB stores exactly what you state, never
guesses, and a record that states nothing reads `null` for all three. `null` means "not stated": not
"a standalone rate" and not "valid everywhere".

Nothing here changes how kinetics is browsed. The declarations exist so that a later,
opt-in selection can establish that two records answer the same kinetic question before it compares them.

## A determination, and the records that share it

A determination is one complete determination of a rate: a measurement set, or one computed rate. An
Arrhenius fit and a Chebyshev fit of the same data are two representations of one determination, and
they are not independent evidence for each other. Say so:

```json
{
  "direction": "forward",
  "workflow_tool_release": {"name": "Arkane", "version": "3.2"},
  "determination": {"key": "run-1", "target_kind": "whole_reaction", "representation_role": "complete"}
}
```

- The record must state its own `direction` (never inferred) and a source: `literature` or
  `workflow_tool_release`. A determination key is scoped to a source.
- `target_kind` is `whole_reaction`, or `resolved_channel` naming exactly one of a
  `transition_state_entry_ref` or a `network_ref` with `channel_key`. A channel must belong to the record's
  reaction.
- `representation_role` is `complete` for a fit of the whole determination, or `additive_component` for one
  term of a determination that is a sum of records. An additive component is not a total-rate candidate on
  its own, and a CHEMKIN or Cantera export never writes one as a reaction's rate. One determination holds one
  role: a record of the other role is refused. A standalone upload cannot start an additive determination: a
  component stated by `key` is refused with 422 `kinetics_additive_component_needs_group`. Deposit the terms
  together in a contribution bundle (`records.kinetics_uploads` sharing `determination.group`), or cite the
  `determination_ref` of one that already holds components.
- **Sharing.** Every upload creates its own reaction entry, and a determination belongs to one entry. To add a
  second representation, cite the first one's ref: `{"determination_ref": "kdet_...", "representation_role":
  "complete"}`. The record is stored under the determination's own reaction entry, so its reaction content must
  be exactly that entry's, and its direction and source must match. In one reaction bundle the fits share the
  bundle's entry, and in one contribution-bundle import uploads that state the same determination content share
  one.

## What the coefficient is

```json
{"applicability": {
  "version": 1, "phase": "gas", "observable": "rate_coefficient",
  "coefficient_basis": "elementary_coefficient", "reaction_order": 2,
  "pressure_dependence": "fixed_pressure",
  "collider_kind": "specified_collider", "colliders": [{"species": {"smiles": "N#N", "charge": 0, "multiplicity": 1}}],
  "claim_origin": "source_publication"
}}
```

Every statement is optional; an omitted one is unknown. `claim_origin` is required. The columns you already
send stay authoritative, and a declaration that contradicts one is refused: a fixed-pressure claim needs
`pressure_context: apparent_at_pressure` and `pressure_bar`; a PLOG, Chebyshev, falloff or network-linked record
cannot be declared pressure independent; the coefficient basis must agree with `is_third_body`; the order must
match the reaction. A mixture's mole fractions must sum to one (within 1e-9) and are never renormalised.

## The bath gas a rate was obtained for

A PLOG or Chebyshev fit, or an apparent rate at a stated pressure, belongs to a collider: a table fitted for Ar is
not one for N2. State it with `bath_gas`, the same shape as a network solve's bath gas:

```json
{"pressure_context": "pressure_dependent",
 "bath_gas": [
   {"species_entry": {"smiles": "[Ar]", "charge": 0, "multiplicity": 1}, "mole_fraction": 0.75},
   {"species_entry": {"smiles": "N#N", "charge": 0, "multiplicity": 1}, "mole_fraction": 0.25}
 ]}
```

On a computed-reaction bundle a component names a species of the bundle by key instead:
`{"species_key": "ar", "mole_fraction": 0.75}`.

It is optional, and an omitted bath gas is "not stated": nothing is inferred, from the third-body efficiencies of a
falloff, from a CHEMKIN file (which carries none for a PLOG or Chebyshev fit) or from the pressure. Three things are
refused, each with its own code: a bath gas on a `high_p_limit` rate, where there is no collider
(`kinetics_bath_gas_at_high_pressure_limit`); mole fractions that do not sum to one within 1e-9, as for a network
solve (`kinetics_bath_gas_mole_fraction_sum`); and one species named twice, including two spellings that resolve to
one species entry (`kinetics_bath_gas_duplicate_species`). It is read back as `bath_gas` on the record, and is frozen
with the record once it is approved.

The mole fractions must sum to 1 within 1e-9 and are never renormalised, so normalise before sending: rounded air
(N2 0.78, O2 0.21, Ar 0.0093) is refused.

`bath_gas` is a relational, queryable statement; the `colliders` of an applicability declaration (above) are part of the
declared claim about what the coefficient is of. Neither is ever inferred from the other, and the selector reads only
the declaration, so a stated bath gas must not contradict it. Under `kinetics_declaration_contradicts_record` the record
is refused when: the declaration says `high_pressure_limit` and a bath gas is stated; a `specified_collider` X is declared
and the bath gas is not exactly X at 1; a `fixed_mixture` is declared and the bath gas has other species or fractions
(beyond 1e-9). `composition_dependent` and `not_dependent` are not checked. Species are compared as species, after
resolution. A fit linked to a network solve that states a different bath gas is refused under the same code.

## How the rate was produced

```json
{"protocol": {
  "version": 1, "method_kind": "saddle_point_tst", "barrier_basis": "zpe_corrected",
  "zero_point_treatment": "harmonic_scaled", "rotor_treatment": "hindered_rotor",
  "conformer_treatment": "single_conformer", "departures": []
}}
```

`departures` has three states: omitted is not stated, `[]` says there are none, a list names the parts
changed. Only `[]` says "standard". `supporting_calculations` name calculations by key or ref, each with a
`purpose`, and must belong to a participant of the reaction or its transition state. A protocol is a claim; it
is not checked against the linked calculations.

The full vocabulary, the refusal codes and the lifecycle (declarations are frozen with an approved record,
and corrected only by a replacement) are in `backend/schema_spec.md`.

## A rate with no saddle point

A barrierless rate (no transition state) states how it was obtained in a `barrierless` block of the kinetics fit in
a computed-reaction bundle. The fragments and the adduct are linked as `reactant_energy` and `product_energy`, as for
any reaction. Do not send a transition state, a `ts_energy`, `freq` or `irc` link, tunneling or a transition-state
interpretation with it: that is refused (`kinetics_barrierless_with_transition_state`), as is a method on a rate that is
not `computed` (`kinetics_barrierless_not_computed`).

What each method needs to count as backed by calculations:

| `method` | What backs it |
| --- | --- |
| `vrc_tst` | the MESS input (`files[].kind = "mess_input"`) and the flux file (`"vrc_flux"`, the two-column N(E) file the MESS input names, as MESS read it), with `mess_barrier_label` naming the barrier it belongs to; `sampling_level_of_theory`; `correction_level` (a level of theory, or `"none"` when no correction potential was used); `dynamical_correction_factor` (greater than 0, at most 1; `1.0` means none applied). A flux file alone is not a rate: without the MESS input it is not backed. The sampled energies are not asked for. The files are stored as text and are not parsed. |
| `variational_tst_scan` | `path_coordinate` (`atom_indices`, the two atoms of the adduct the points are along, stated once; an atom the adduct does not have is refused) and at least two calculations of the path points, each a `reaction_path_point` source link of the adduct with its own `path_ordinal` and `path_coordinate_angstrom`. A relaxed scan along the bond may be linked as `reaction_path_scan`; it is an optional extra and does not back the rate. |
| `phase_space_theory` | `potential_prefactor_au` and `potential_exponent` (above 2) of `V(r) = -C / r**n`, in atomic units; optional `tst_level` (`ej`, `e`, `t`, `j0`) and `prefactor_source` (`computed`, `literature`, `estimated`). An `estimated` prefactor is accepted and does not block approval; it is flagged with `kinetics_barrierless_prefactor_estimated` and the record's evidence carries `barrierless_rate_rests_on_estimated_potential`. |
| `capture` | `capture_model` and `polarizability_angstrom3`; with `su_chesnavich` or `average_dipole_orientation` also `dipole_debye` |
| `inverse_laplace_transform` | `high_pressure_kinetics_ref`: the public ref of the high-pressure-limit rate of the same reaction it started from. That rate has to be backed itself, and has to be deposited first. |

Optional files, stored and never required: `vrc_sampling_template`, `vrc_tst_input`, `vrc_dividing_surfaces`,
`vrc_structure_input`, `vrc_raw_flux` and, for any method, `mess_output`. Only `vrc_flux` carries a `mess_barrier_label`, and the flux files of one rate name one label: one rate is one barrierless channel.
`sampling_relative_error` (greater than 0, one sigma as a fraction) states the Monte Carlo uncertainty of a VRC-TST rate.

### The symmetry factor

For `vrc_tst` and `phase_space_theory`, state the parts of the symmetry factor given to the master-equation program:
`fragment_symmetry_numbers` (the external rotational symmetry number of each fragment, 1 for an atom),
`identical_fragments`, for `vrc_tst` the facet counts `facets_sampled` and `facets_total` (both or neither), and
`master_equation_symmetry_factor`, the value the MESS input holds. The product is `sigma_A * sigma_B * s *
facets_sampled / facets_total` for `vrc_tst` and `sigma_A * sigma_B * s` for `phase_space_theory`, with `s` = 2 for identical
fragments. A stated value equal to the product, or to the product divided by the correction factor, within a relative 0.001,
is accepted as is; any other value is accepted with `kinetics_barrierless_symmetry_factor_mismatch`, and the record is not
held back (the facet term holds only for facets equivalent by symmetry, and samplers differ). Producers call the same check
before the POST: `tckdb_schemas.barrierless_symmetry.barrierless_symmetry_warnings`. A factor stated without its parts is
refused (`kinetics_barrierless_symmetry_incomplete`), and so are parts that contradict each other: more `facets_sampled` than
`facets_total`, or `identical_fragments` with different symmetry numbers (`kinetics_barrierless_symmetry_contradiction`).

```json
{
  "scientific_origin": "computed",
  "direction": "forward",
  "pressure_context": "high_p_limit",
  "barrierless": {
    "method": "vrc_tst",
    "sampling_level_of_theory": {"method": "caspt2", "basis": "cc-pvdz"},
    "correction_level": {"method": "dlpno-ccsd(t)", "basis": "cc-pvtz"},
    "dynamical_correction_factor": 0.85,
    "fragment_symmetry_numbers": [6, 1],
    "identical_fragments": false,
    "facets_sampled": 1,
    "facets_total": 2,
    "master_equation_symmetry_factor": 3.0,
    "files": [
      {"kind": "mess_input", "filename": "mess.inp", "content_base64": "..."},
      {"kind": "vrc_flux", "filename": "flux.dat", "mess_barrier_label": "B1", "content_base64": "..."}
    ]
  }
}
```

An item the method needs and the deposit leaves out is not refused. The rate is stored, a warning
(`kinetics_barrierless_*`) names what is missing, and the record stays reference tier: it is left out of a default read and
cannot be approved, selected or released. Records are not edited, so deposit the rate again with the missing item; the exception
is an inverse Laplace transform whose cited rate is not backed, which becomes backed when the cited rate does.
Phase space theory and capture rest on a model potential: they are backed and approvable, and the record's evidence
carries `barrierless_rate_rests_on_sampled_potential` as a visible label. The read gives `barrierless.potential_basis`
(`sampled_surface`, `scanned_path`, `model_potential` or `inherited`) and lists the stored files, which are downloaded by
digest at `/scientific/artifacts/{sha256}/download` by a signed-in caller.

## The reaction family

The reaction block (`reaction` of a kinetics, transition-state or network upload, and the top level of a
reaction, computed-reaction or pressure-dependent micro-reaction block) takes an optional `reaction_family`.
The list of families TCKDB holds is served at `GET /api/v1/scientific/meta/reaction-families`; they are RMG
family names such as `H_Abstraction`.

- A name on the list is the family. Case, spaces, hyphens and underscores do not matter: `H abstraction` is
  `H_Abstraction`.
- A name that is not on the list is kept as your own text and needs `reaction_family_source_note`.
- A name that is not on the list but is close to a listed one (`H_Abstracton`, `hydrogen abstraction`) is
  refused with `reaction_family_near_match` (422). `context.suggested_families` holds up to three listed
  names, best first, and `context.depositor_supplied.reaction_family` the name you sent. Send the listed name.
  If you mean a family the list does not hold, send the same name with `reaction_family_not_listed: true` and
  `reaction_family_source_note`. Only a name that is absent from the served list may be sent this way: a
  producer that relays family names from RMG or ARC checks each against the list and never sets the field
  unconditionally.
- `reaction_family_not_listed` is a boolean (`true` or `false`), needs `reaction_family`, is not stored, and
  changes nothing on a listed name. The refusal is located at `reaction_family`.
  Asynchronous (`/jobs/...`) routes refuse before the job is queued; `POST /bundles/dry-run` and
  `/bundles/submit` refuse the same way. A kinetics upload that reuses a stored reaction entry is refused
  before the entry is reused.

## In the SDK

`ChemReaction(family=..., family_source_note=..., family_not_listed=True)` sends the same fields.
`Kinetics.modified_arrhenius(..., direction="forward", determination=..., applicability=..., protocol=...,
protocol_calculations=[("geometry", opt_calculation)])` checks the same rules before any request. The bath gas is
`pressure_context=..., bath_gas=[(argon, 0.75), (nitrogen, 0.25)]`, `Species` builders that join the upload's species list. A bundle fit
states `forward` (or `net`); a reverse-direction fit swaps its reactant and product keys.
