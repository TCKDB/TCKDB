# Changelog

All notable changes to TCKDB are recorded here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Two things are versioned, and they are not the same

**The software** (`tckdb-backend`, `tckdb-client`, `tckdb-schemas`,
`tckdb-mcp`) is versioned per package and described in this file.
`tckdb-chemkin` and `tckdb-qcschema` were released from here up to 0.7.5 and
0.9.7; their later releases are in
[tckdb-adapters](https://github.com/TCKDB/tckdb-adapters), with their own
changelogs.

**A curated scientific dataset** is versioned independently as a *dataset
release* — a tag such as `2026.07.0`, an immutable SHA-256-checksummed
manifest, an attributed selection ledger, and its own citation string. Dataset
releases are not listed here; they are discoverable at
`GET /api/v1/scientific/releases` and each carries its own
`changelog_entry`. Cite the dataset release when you use TCKDB's numbers; cite
the software (see [`CITATION.cff`](CITATION.cff)) when you use the code.

Conflating the two is the mistake this split exists to prevent: upgrading the
backend must never change what a published dataset says, and re-curating a
dataset must never require a code release.

Changes newer than the sections below are one file each in
[`changelog.d/`](changelog.d/README.md), and are folded into this file at
release.

<!-- changelog.d fragments are folded in below this line -->

## Backend and schemas: a computed rate with no saddle point states what backs it (Unreleased)

- A kinetics fit in the computed-reaction bundle may carry `barrierless`: its `method` (`vrc_tst`, `variational_tst_scan`,
  `phase_space_theory`, `capture` or `inverse_laplace_transform`) and what that method needs. VRC-TST: the MESS input and the flux
  file (stored, not parsed; the flux file names its `mess_barrier_label`), the sampling level, the correction level (a level of
  theory or `none`) and the correction factor, `0 < f <= 1` (`1.0` is none applied). A scanned variational rate: its
  `path_coordinate` and at least two `reaction_path_point` calculations of the adduct, each with a `path_ordinal` and a
  `path_coordinate_angstrom`; a relaxed scan (`reaction_path_scan`) is an optional extra. Phase space theory: `potential_prefactor_au`
  and `potential_exponent` (above 2), with an optional `tst_level` and `prefactor_source`. Capture: the model parameters. An inverse
  Laplace transform: the high-pressure-limit rate it starts from, cited by public ref and itself backed.
- Optional stored files: `vrc_sampling_template`, `vrc_tst_input`, `vrc_dividing_surfaces`, `vrc_structure_input`, `vrc_raw_flux`
  and `mess_output`. Optional `sampling_relative_error`. A flux file without a master-equation input is not a rate. One rate is one barrier: its flux files name one `mess_barrier_label`.
- The symmetry factor given to the master-equation program is stated with its parts (`fragment_symmetry_numbers`,
  `identical_fragments`, `facets_sampled`, `facets_total`, `master_equation_symmetry_factor`). A value that is neither the product
  of the parts nor that product divided by the correction factor is accepted with `kinetics_barrierless_symmetry_factor_mismatch`.
  Identical fragments have equal symmetry numbers and no more facets are sampled than the surface has.
  The check is `tckdb_schemas.barrierless_symmetry.barrierless_symmetry_warnings`, shared with producers.
- A record that leaves out an item its method needs is accepted with a coded warning and an evidence gap. It stays reference
  tier and cannot be approved, selected or released until it is deposited complete. A complete record is calculation-backed
  without a transition state. Only contradictions are refused: a saddle point, tunneling or a non-computed origin beside a
  barrierless method, a method of a saddle-point path, a field of another method, a correction factor outside `(0, 1]`, a flux
  file without its label or another file with one or with two labels, a symmetry factor without its parts or contradicting them, a
  path coordinate outside the adduct's atoms, or a path point without its ordinal and value.
- The files are listed on the kinetics read as `barrierless.files` and served by digest at
  `/scientific/artifacts/{sha256}/download` to signed-in callers. The read gives `barrierless.potential_basis`
  (`sampled_surface`, `scanned_path`, `model_potential` or `inherited`), the path points and the coordinate.
- The rubric `computed_kinetics` is at 3: it adds `barrierless_method_requirements_met` and the warning
  `barrierless_rate_rests_on_sampled_potential` (phase space theory and capture; not applicable to an inverse Laplace transform), and the
  transition-state checks do not apply to a rate with no saddle point. The rubric pins are re-pinned: `computed_kinetics` for the
  version bump, the other eight without one (their verdicts are unchanged).
- Network solves share the treatment names (`vrc_tst`, `variational_tst_scan`, `capture` join `rrkm`, `variational_tst`,
  `phase_space_theory` and `inverse_laplace_transform`); the backend enum `NetworkChannelRateTreatment` is now `RateTreatment`. A solve does not cite the evidence
  of a barrierless path. A network path states `vrc_tst`, `variational_tst_scan` or `capture` only without a `transition_state_key`
  (`kinetics_barrierless_with_transition_state`).
- A capture rate of a reaction with no charged species is accepted with the warning
  `kinetics_barrierless_capture_without_charged_fragment`, and a phase-space-theory rate whose prefactor is `estimated` with
  `kinetics_barrierless_prefactor_estimated`; neither holds the record back. The rubric `computed_kinetics` adds the warning check
  `barrierless_rate_rests_on_estimated_potential`.
- The data licence of an inverse-Laplace-transform record follows the rate it cites, so a restricted program that only the cited
  rate's calculations ran in is carried onto it.
- Migration `153b3e08e506`: tables `kinetics_barrierless_treatment` and `kinetics_artifact`; path point columns on
  `kinetics_source_calculation`; the enum type `network_channel_rate_treatment` becomes `rate_treatment` with three values added;
  `reaction_path_scan` and `reaction_path_point` join `kinetics_calc_role`; the evidence gaps gain the barrierless values; the
  approval-sources trigger follows a rate's cited high-pressure-limit rate. No new environment variable.
- `tckdb-schemas` 0.219.0, `tckdb-client` 0.283.0 (window `>=0.219,<0.220`).

## Backend: stored, versioned selection orderings order thermo selection (Unreleased)

- A selection ordering is a named, versioned, append-only record: a list of rules from a closed vocabulary (`review_rank`,
  `method_group`, `deposited_at`), a digest of the rules and an author. It orders the eligible candidates and never changes,
  averages, corrects or hides a value; candidates that tie on every rule stay a tie. `GET /scientific/selection-orderings`
  and `GET /scientific/selection-orderings/{ordering_ref}` read them; there is no write route.
- `POST .../thermo/select` takes `ordering` (an `ord_` ref); omitted, the instance default `tckdb_default` version 1 applies
  (review rank, then method group of the energy level, then newest deposited). The new outcome `first_under_ordering` names
  the first candidate under it, with the rule that decided; the response lists `ordering`, each candidate's
  `ordering_values` and `ordering_tier`. `policy` still sets the display order.
- The outlier check and the ordering read one method grouping (`app/services/method_groups.py`): `cc_benchmark` (tolerance
  4 kJ/mol), `cc_standard` (8; canonical CCSD(T) at any basis, other DLPNO-CCSD(T), CCSDT, CCSDT(Q), QCISD(T), BD(T), FCI),
  `composite` (8; G3, G3X, G4, CBS-APNO), `multireference` (8), `correlated_wavefunction` (25) and `semiempirical` (25).
  CASSCF, MCSCF and RASSCF read as `semiempirical`; a correlated wavefunction method with a bond correction (BAC-MP2,
  BAC-MP4) as `dft_bac`. The groups are a coarse family order: `cc_benchmark` and `cc_standard` share the first tier of the
  default ordering, nothing inside a tier is compared (basis set, PNO threshold) and the next rule decides. The rubric
  `thermo_outlier_comparison` is at 2, so a stored outlier result of version 1 reads as stale.
- Thermo selection policy `h298_selection` is at 2 and the manifest format at 7: a manifest of an earlier format is not
  replayable. The manifest records the ordering with its rules.
- Archives carry both ordering tables. A restore keeps the target's seeded `tckdb_default` row, its `created_at` included (an append-only table cannot be
  cleared), refuses an archive whose seed differs, and restores the other versions and the default pointer.
- Migration `c7a4e9d2b6f1` (tables `selection_ordering` and `selection_ordering_default`, the seeded default). No new
  environment variable. `tckdb-schemas` 0.217.0 and `tckdb-client` 0.281.0. The CHEMKIN and Cantera export is unchanged.

## Backend: exports state a kinetics record's role, and the rate-vs-thermo check skips additive components (Unreleased)

- The thermo-kinetics consistency check (D3) skips a pair when either record is an additive component, one term of a summed
  rate, with the reason `additive_component_not_total_rate`. It does not rebuild the sum. The rubric `thermo_kinetics_consistency` is at 3, so a
  stored finding of the earlier version reads as stale.
- Every kinetics record in the NDJSON export now carries `representation_role`. Components are still listed.
- The ML reaction export writes every record that is not an additive component (role `complete` or undeclared):
  components are left out of `kinetics[]` and counted in `export_summary.counts.kinetics_additive_components_left_out`,
  and each written kinetics record carries `representation_role`.
- Formats: `tckdb.export` 7, `tckdb.ml` 6. No migration, no new environment variable, and no change to `tckdb-schemas` or
  `tckdb-client`.

## Backend: TeraChem output logs are accepted (Unreleased)

- A TeraChem output log (banner `TeraChem v`, within the first 4 KB) is accepted as `output_log` on every upload route, including inline in a computed-species bundle. Nothing is read from it, so a stored one earns `output_log_not_fully_read` with `program` `terachem`.
- `tckdb-schemas` 0.218.0 adds `terachem` to `OUTPUT_LOG_SIGNATURES` and `OUTPUT_LOG_PROGRAMS`; the refusal code, status and context keys are unchanged, and `context.supported` of `output_log_signature_unrecognized` gains `terachem`.
- `tckdb-client` 0.282.0 widens its `tckdb-schemas` window to `>=0.218,<0.219`; no client behaviour changed. No migration and no new environment variable.

## Backend: PySCF output logs are accepted (Unreleased)

- A PySCF output log (banner `PySCF version`, within the first 4 KB) is accepted as `output_log` on every upload route, including inline in a computed-species bundle. Nothing is read from it, so a stored one earns `output_log_not_fully_read` with `program` `pyscf`. A file that is only a Python traceback, with no PySCF banner, is still refused as `output_log` and can be sent as `ancillary` under a `.txt` name. A PySCF log that begins with a dumped input script longer than 4 KB is not recognised.
- `tckdb-schemas` 0.216.0 adds `output_log_signature` (`OUTPUT_LOG_SIGNATURES`, `OUTPUT_LOG_SIGNATURE_WINDOW`, `output_log_program`): the banner table and check the backend uses, for a producer to run before sending. `pyscf` is added to `CANONICAL_PROGRAM_NAMES` as `PySCF`; the refusal code, status and context keys are unchanged, and `context.supported` gains `pyscf`.
- `tckdb-client` 0.280.0 widens its `tckdb-schemas` window to `>=0.216,<0.217`; no client behaviour changed. No migration and no new environment variable.

## Schemas: producers compute the species identity key (Unreleased)

- `tckdb-schemas` 0.215.0 adds `identity_key_of_smiles`, `skeleton_identity_key`, `drawn_identity_mol_from_smiles`,
  `strip_isotopes`, `mol_from_smiles`, `refuse_dative_acceptor_hydrogen_change` and the isotope rules (in
  `tckdb_schemas.chemistry`, behind the `[chem]` extra): the species key and the SMILES reading the server applies
  before it. A producer imports them instead of copying them.
- The backend calls the same code, and `app.chemistry.identity_key`, `app.chemistry.smiles_reading`,
  `app.chemistry.isotopes` and `app.chemistry.species` keep their import paths. A golden file of 2194 SMILES pins the
  keys. No schema, code, message, key or outcome changed. No migration and no new environment variable.
- `tckdb-client` 0.279.0 widens its `tckdb-schemas` window to `>=0.215,<0.216`; no client behaviour changed.

## Backend: a statmech scan source is judged on the optimization it started from (Unreleased)

- For a species-owned statmech record, a `scan` source is judged on the optimization named by its own `scan_parent` edge, one hop, never a sibling the record does not link. `geometry_validation_present_for_source_calculations` reads that optimization's validation instead of `missing`, and `geometry_validation_not_failed_for_source_calculations` follows the same optimization.
- A scan on a composite parent is now left out, as a freq or sp source on a composite parent is: it no longer reads `missing`, and when it is the only source both checks read `not_applicable`. A scan with no `scan_parent` edge still reads `missing`, and a transition-state-owned record still judges each source on itself. Kinetics, thermo and transport are unchanged.
- The check wording in the rubric, `docs/guides/api_vocabulary.md` and the reader text now says so.
- The `computed_statmech` and `computed_ts_statmech` rubrics are re-pinned without a version bump (still version 2), as are `computed_kinetics`, `computed_thermo` and `computed_transport`, which share the changed code and decide nothing new.
- No migration, no wire change, no new environment variable, no `tckdb-schemas` or client change.

## Schemas and backend: spin treatment names the SCF reference (Unreleased)

- `SpinTreatment` is the SCF reference of a level of theory: `restricted` (RHF), `unrestricted` (UHF), `restricted_open` (ROHF).
  The coupled-cluster variant belongs to the method name, so Molpro `UCCSD(T)` and `RCCSD(T)` on an open shell are both `restricted_open`.
- A Molpro coupled-cluster deck whose SCF step is `hf`/`rhf`, or has no SCF card, runs on a restricted reference. When the declared
  `spin_treatment` is not that reference (`restricted` for a closed shell, `restricted_open` for an open shell), the upload now stores
  `level_of_theory_disagrees_with_artifact` with `component` `spin_treatment`; a declared `unrestricted` no longer counts as a `U` method prefix. No refusal, no new code,
  no migration, no new environment variable.
- `tckdb-schemas` 0.214.1; `tckdb-client` is unchanged (its window `>=0.214,<0.215` covers it).

## Schemas: producers list the sum warnings the server stores (Unreleased)

- `tckdb-schemas` 0.214.0 adds `kinetics_sum_warnings` and `KineticsSumWarning` (in `tckdb_schemas.fragments.kinetics_plog`):
  the sum warnings the server stores with a kinetics record, each as `field`, `code` and `context`, in the server's order.
  A producer calls it after `kinetics_sum_refusal` accepts the record.
- The backend stores its sum warnings from it. No schema, code, context, order or outcome changed. No migration and no new
  environment variable.
- `tckdb-client` 0.278.0 widens its `tckdb-schemas` window to `>=0.214,<0.215`; no client behaviour changed.

## Backend: curated trust reads leave out withheld calculations for thermo, statmech and transport (Unreleased)

- Under `profile=curated`, the `trust` fragment and `assessments.deterministic_trust` of a thermo, statmech or transport record no longer read a rejected or deprecated calculation: not as a source link, not as the optimisation a source ran on, and for statmech not as a torsion's scan calculation. An unreviewed or under-review calculation is still read. This is the rule kinetics and transition-state entries already follow.
- A curated trust label can be less severe than the exploratory one when the calculation behind a hard failure is withheld; the role's source-present check then shows missing instead.
- Reads under any other profile, and the verdicts stored with a record, are unchanged. The response shape is unchanged.
- `computed_thermo`, `computed_statmech`, `computed_ts_statmech` and `computed_transport` are re-pinned without a version bump and recorded in `unbumped_overrides`: curated read-time verdicts can change, stored and exploratory ones do not. No migration and no new environment variable.

## Backend: an energy profile that states no spin treatment is listed under the one that does (Unreleased)

- `GET /scientific/reaction-entries/{ref}/energy-profile` no longer returns two profiles of one transition-state entry and program when one states a spin treatment, the other states none, and every point agrees to within 1e-6 hartree. The profile that states spin is kept unchanged; the other is listed under its new `same_energies_from` field, which holds that profile's level, kinds of energy, program versions and each of its calculations with its energy and review status. `same_energies_from` is `[]` when nothing was listed.
- Two profiles that state different spin treatments, differ in any energy beyond the tolerance, come from different programs or belong to different transition-state entries stay separate. Kinetics citations and the other reads are unchanged. No migration, no new environment variable, and no change to `tckdb-schemas` or `tckdb-client`.

## Web UI: one energy profile when the optimisation energies repeat the single points (Unreleased)

- On a reaction entry the Profile choice no longer offers a profile that gives the same energies as another. Under that profile, a note names the calculations that give the same energies (for example the optimisations' final energies at the level with no spin treatment stated), each linking to its calculation.
- The reaction comparison page still shows a profile for a kinetics record declared at the level with no spin treatment, and labels the level it is drawn at.

## Backend: a rejected rotor is not a treated rotor (Unreleased)

- A torsion the producer rejected (`invalidated_reason` set) no longer makes
  `scan_source_present_if_torsions_present`, `torsion_definitions_present` and
  `torsion_symmetry_recorded` apply in `computed_statmech` and
  `computed_ts_statmech`. A rotor-aware `statmech_treatment` still does.
- `formation_0k_298k_consistency` ignores a rejected rotor when it decides
  whether a record is plain RRHO.
- A rejected rotor no longer hard-fails a statmech record because the scan it
  links failed: its `source_scan_calculation` is not checked, and it does not make
  scan calculations a required source role. A valid torsion, or a rotor-aware
  `statmech_treatment`, still does.
- Statmech selection ignores a rejected torsion when it decides whether a record
  bears rotors, so an RRHO record whose only torsions are rejected is no longer
  `rotor_replacement_unstated`. A rejected rotor that the recipe names is still
  `required_rotor_invalidated`. The statmech selection assessment semantics move
  from version 3 to 4, so a manifest recorded under version 3 is refused.
- `computed_statmech` and `computed_ts_statmech` stay at version 2 and are
  re-pinned without a bump, recorded in `unbumped_overrides`. The only outcome
  moves are from `missing` or `passed` to `not_applicable` on optional checks,
  and from `hard_failed` to graded for a record with a failed scan linked only by
  rejected torsions, for records with no rotor-aware treatment whose torsions are
  all rejected.
- No migration, no wire change, no new environment variable. `api_vocabulary`
  is regenerated.

## Schemas: producers build the sum groups and check a `multi_plog` total (Unreleased)

- `tckdb-schemas` 0.213.0 adds `kinetics_sum_groups`, `arrhenius_entries_sum_group`, `plog_sum_groups`,
  `plog_terms_sum_groups`, `ea_to_kj_mol` (in `tckdb_schemas.fragments.kinetics_arrhenius`) and the PLOG and
  `multi_plog` evaluator with `multi_plog_total_refusal` and `kinetics_sum_refusal` (new `tckdb_schemas.fragments.kinetics_plog`). A producer
  builds the same groups, field paths and refusals the server does, from the payload it is about to send.
- The backend calls `kinetics_sum_groups`, `judge_arrhenius_sums` and `multi_plog_total_refusal` in place of its own
  copies, and repeats the other checks of `kinetics_sum_refusal` in its validators in the same order. No schema, code,
  message, field path or outcome changed, and `app.chemistry.network_kinetics_eval` and `app.chemistry.units` keep their
  import paths. No migration and no new environment variable.
- `tckdb-client` 0.277.0 widens its `tckdb-schemas` window to `>=0.213,<0.214`; no client behaviour changed.

## Backend: a kinetics contribution bundle carries the whole rate (Unreleased)

- Exporting a `plog`, `multi_plog`, `chebyshev`, `multi_arrhenius`, `lindemann`, `troe` or `sri` record used to abort
  with a schema-validation error, and an Arrhenius-family record lost its third-body efficiencies without a message.
- The bundle now carries the rate's rows in the upload shape: falloff, third-body efficiencies, PLOG entries or
  `plog_terms`, sum-of-Arrhenius terms and the Chebyshev surface. A term's Ea is written as `reported_ea` in `kj_mol`.
  Re-importing the bundle gives the same k(T, P).

## Web UI: the Level of theory and Program filters list each value once (Unreleased)

- Level of theory lists one option per method and basis, with no step and no spin treatment: `ωB97X-D/def2-TZVP (5)`. Levels that differ only by spin treatment are one option; a level that differs by another qualifier (dispersion, CABS basis, core treatment, solvent, RI, PNO, relativistic) is its own option and names that qualifier. Ticking an option keeps every record that used the level at any step, and the count is the number of such records.
- Thermo, statmech and transport tables have two program filters, told apart by the role a program had: Electronic structure program (the programs that ran the geometry, frequency, energy and transport calculations: `Gaussian (3)`, `ORCA (2)`) and Statmech program (the program that built the record from them: `Arkane (6)`). Each lists one option per program name across versions and steps, and a count is the records that used the program in that role. Statmech program is not offered on a table where no record names such a program.
- Program version, under More filters, lists one option per program and version across both roles (`Gaussian 16`, `Q-Chem 6.1`, `Arkane 4`; `Gaussian (version not recorded)` for a release with no version), so two programs at one version stay apart. Once a program is ticked in either program filter, the list holds only that program's versions and any version already ticked.
- The address keeps one token per option: `thermo.level=<method>/<basis>` (with `|<qualifier>=<value>` for a qualifier that tells levels apart), `thermo.program=<name>`, `thermo.fitting=<name>` and `thermo.version=<name>+<version>`. A link in the earlier `<release ref>`, `<ref>.<step>` or `.role` form ticks the matching option in the filter for its role and is rewritten. Method columns, group headers and method details still show spin treatment, steps and each program with its version.

## Web UI: calculation links in a shape's table read "View" (Unreleased)

- In "Calculations of this shape" a row of one calculation has one `View` link; the numbered links are gone. Identical calculations share a row that opens with an `N identical calculations` toggle, as in the entry tables, and lists one `View` link per calculation in deposit order. A deposit date follows each link only where the calculations were deposited on different days.
- Each link's accessible name says what it opens (kind, level, program, tool, energy and place in the row), and no two links share a name. Which rows are open is not kept in the address; a filter keeps the open state of the rows it still shows.
- No backend, schema or contract change.
## Backend: `multi_plog` stores a sum of PLOG tables as one record (Unreleased)

- New `model_kind` `multi_plog`: the rate is the sum of its terms, each a complete PLOG table on its own pressure
  grid, evaluated by the CHEMKIN and Cantera rule for a `DUPLICATE` PLOG group (log-pressure interpolation inside a
  term, then the sum).
- Upload: `plog_terms`, a list of at least two terms, each a list of the `plog_entries` entry shape. Required for
  `multi_plog` and refused for any other kind; `plog_entries`, a scalar `a`, `is_third_body` and a `t0_k` other than 1
  are refused on it. Every per-entry rule applies inside a term: unit against the reaction order, the lone-entry sign
  rule, and the sum rule per pressure with the field `plog_terms[t]`. One unit of `A` is required across all terms
  (422 `kinetics_arrhenius_sum_units_differ`, field `plog_terms`), and a total that is not finite is refused with
  `kinetics_arrhenius_sum_not_positive` (reason `not_finite`, field `plog_terms`). Covered routes:
  `POST /uploads/kinetics`, its `/jobs` route, `/bundles/dry-run` and `/bundles/submit`. `/uploads/networks/pdep` and
  `/uploads/computed-reaction` do not take it.
- Reads: the kinetics record carries `plog_terms` (`term_index` from 1, each with `entries`) and a null
  `plog_entries`; the export JSON carries the same. `pressure_coverage` is the overlap of the terms' fitted pressures.
  The CHEMKIN export writes one `DUPLICATE` PLOG reaction per term and the Cantera export one
  `pressure-dependent-Arrhenius` entry per term with `duplicate: true`; both load in Cantera. A term whose PLOG rate
  is not positive at a checked temperature withholds the record, naming the term.
- `evaluate_multi_plog` in `app/chemistry/network_kinetics_eval.py` is the one evaluator. The kinetics outlier
  comparison reads a `multi_plog` record only at pressures every term was fitted at and reports
  `terms_share_no_pressure` when there is none. Kinetics selection treats it as pressure dependent over the overlap of
  its terms, with a manifest format of 8 (each candidate records `plog_term_spans_bar`).
- Migration `b9e2c5a7d314` on `e7a3c9b1d548`: adds the `multi_plog` value to `kinetics_model_kind`,
  `kinetics_plog.term_index` (`INTEGER NOT NULL DEFAULT 0`, checked `>= 0`; stored entries become term 0) and widens
  `uq_kinetics_plog_entry` to `(kinetics_id, term_index, entry_index)`. `downgrade` refuses while a `multi_plog`
  record or a `term_index` other than 0 exists. `term_index` 0 is left out of the stored review and assessment
  digests, so no stored review goes stale; all nine rubric pins are re-pinned (`computed_calculation`,
  `computed_kinetics`, `computed_statmech`, `computed_thermo`, `computed_transition_state`, `computed_transport`,
  `computed_ts_statmech`, `tckdb_reproducibility`, `tckdb_reproducibility_ts_statmech`) because the kinetics enum and
  the snapshot-default registry are in every rubric's fingerprint; no check or grade changed.
- No new environment variable. `tckdb-schemas` 0.212.0, `tckdb-client` 0.276.0. Producer contract, rejection-code
  client, API vocabulary, scientific check register and schema reference regenerated.

## Web UI: one table of the calculations of a shape, grouped by level of theory (Unreleased)

- "Calculations of this shape", on the species-entry page and on a conformer group's page, is one table in place of three. It is grouped by level of theory, program and workflow tool, in the order of each group's first calculation, and says what it lists above it. A group header names the level, the program, `run by <tool>` and how many calculations the group holds.
- Under a header there is one row per kind, kind of energy, value and review: Kind, Energy (hartree), Calculations, Review. Identical calculations share a row and each keeps its own numbered link; every calculation is listed once, with the number it had before. A frequency says `No energy`; a missing value says `Energy not recorded` or `Could not be read`. Two values of one kind in a group that would print alike at six decimals print the fewest more that tell them apart.
- The spread of energies is stated in the header of its group, between energies of one kind at one level, program and workflow tool, over the calculations shown. It is never averaged or picked.
- Filters: Kind, Level of theory, Program and Review status, with the same panels, counts, chips and Clear all as the entry tables. They are kept in the address as `shape.kind`, `shape.level`, `shape.program` and `shape.status`. A filter that no calculation of the selected shape matches says "No calculation matches these filters." and stays when another shape is chosen.
- On a phone the table scrolls inside its own box with the Kind column and the group's name kept in view.
- No backend, schema or contract change.

## Frontend: the shape table filters by program, then by version (Unreleased)

- The Electronic structure program filter on a shape's calculations lists each program once (`Q-Chem`). Program version, under More filters, lists each program and version (`Q-Chem 6.1`, `ORCA 6.1`), and keeps `shape.version=<name>+<version>` in the address; an older `shape.version=6.1` link is rewritten to every program at that version. A row still prints the program with its version.
- No backend, schema or contract change.

## Backend: a program has one canonical name (Unreleased)

- A program is stored under one name however it was spelled in a deposit: `qchem`, `QChem` and `q-chem` are `Q-Chem`, and the same holds for Gaussian, ORCA, Molpro, Psi4, xtb, Arkane, CFOUR, TeraChem, NWChem and TURBOMOLE. The version split is unchanged. The software's public ref follows the name, so a row stored under another spelling (`qchem`) needs its name and ref updated together; stored rows are not changed.
- Reads and exports keep their shapes. No migration and no new environment variable. `tckdb-schemas` 0.212.1, `tckdb-client` unchanged. Producer contract regenerated.

## Backend: an additive kinetics component is never a reaction's whole rate (Unreleased)

- A CHEMKIN or Cantera export no longer writes an additive component as a reaction's rate. A reaction with one complete record and components exports the complete record (it was refused as ambiguous); a reaction with only components is a `kinetics` gap with reason `additive_component_not_total_rate` and writes no line; components left out beside a written complete record are a `kinetics_additive_left_out` gap, and a reaction whose complete records are all reference tier keeps its `only_reference_tier` gap (a reference-tier component is neither counted in `reference_tier` nor offered to name); naming a component in `kinetics_refs` is 422 `export_ref_unmatched`. The rate plan also withholds any component that reaches it. The NDJSON export and the ML dataset still list every record. Ordering among complete records is unchanged.
- `POST /uploads/kinetics` and `POST /jobs/kinetics` refuse a determination stated by `key` whose `representation_role` is `additive_component` with 422 `kinetics_additive_component_needs_group` (context `field`, `representation_role`); a refused job queues nothing. A record citing a `determination_ref` joins its determination and is accepted. `/bundles/dry-run` and `/bundles/submit` still accept a group of components.
- No migration and no new environment variable. `tckdb-schemas` 0.211.2, `tckdb-client` 0.275.0. Producer contract, rejection-code client, API vocabulary and scientific check register regenerated.

## Backend: a Hessian in a rotated frame is stored rotated into the input geometry's frame (Unreleased)

- A Hessian whose recorded frame (ORCA `.hess` `$atoms`, a Gaussian archive block, a Q-Chem log) differs from the bound input geometry only by a rotation and translation was refused as `hessian_not_stored_geometry_mismatch` (`reason` `frame`), although the matrix is exact once rotated. Q-Chem reorients to its standard orientation by default, so most Q-Chem logs whose deck was not already in that orientation hit it.
- A frame that matches in the lab frame (within 0.01 Angstrom per component, as before) is stored as it is, with no warning. A frame that fails on coordinates alone, with the same elements in the same order, is centred and fitted by a proper rotation (Kabsch). It is accepted only when every atom lies within 0.001 Angstrom of the bound geometry (`_RIGID_ALIGNMENT_ATOL_ANGSTROM`, the largest per-atom distance), so a real geometry difference is never read as a rotation. A fit that needs a reflection is refused.
- The stored matrix is `(I_N kron R) H (I_N kron R)^T`, `R` carrying the file's frame onto the bound geometry. On the Q-Chem 6.1 mass-weighted path the matrix is rotated after it is un-weighted. Frequencies, the rigid-body check and the reanalysis run on the rotated matrix unchanged.
- A stored rotated Hessian carries the warning `hessian_frame_aligned_to_input_geometry` with `rotation_angle_deg`, `max_deviation_angstrom`, `rms_deviation_angstrom` and `tolerance_angstrom`. A translation alone is stored the same way, with an angle of 0, and its sentence says the frame differs only by a translation.
- A frame that still differs is refused as before, and the refusal context gains `aligned_max_deviation_angstrom` (the largest atom distance after the best rotation), `tolerance_angstrom` and `reflection` (true when a mirror image would fit). Its sentence states them; when the elements or atom order differ, the context holds only `tolerance_angstrom` and the sentence says "different atoms or atom order".
- No migration and no new environment variable. `tckdb-schemas` 0.211.1 (backend minimum raised). `tckdb-client` is unchanged. Producer contract regenerated.

## Backend: a sum of Arrhenius terms is judged as a sum (Unreleased)

- A `multi_arrhenius` set (a CHEMKIN `DUPLICATE` group) and the PLOG entries that share one `pressure_bar` are each evaluated as a sum, at both ends of the stated `tmin_k` to `tmax_k` and at about 200 points uniform in 1/T between them, with `A` taken to one unit, `Ea` in kJ/mol and `T0` 1 K. A point passes only if the sum is finite and above zero, with no tolerance. A failing point refuses the record with 422 `kinetics_arrhenius_sum_not_positive` (context `field`, `pressure_bar` for PLOG, `temperature_k`, `k`, `reason` `not_positive` or `not_finite`, `range`, `tmin_k`, `tmax_k`); an all-positive sum that overflows is refused too.
- A sum with no stated range (either bound missing) is judged on 300 to 3000 K and refused when it is not above zero at every point or not finite at any. When it is not above zero over only part of the window it is stored with the warning `kinetics_arrhenius_sum_not_positive_in_window` (the window and the intervals); no `tmin_k` or `tmax_k` is stored. A sum that falls below a thousandth of the sum of its positive terms at an evaluated point is stored with `kinetics_arrhenius_sum_near_cancellation`.
- Terms of one sum must share one unit of `A`; an omitted per-term `a_units` takes the record's (the fit's `rate_units` for a network PLOG fit). Differing units are refused with 422 `kinetics_arrhenius_sum_units_differ` (context `field`, `pressure_bar` for PLOG, `units`).
- Covered routes: `POST /uploads/kinetics`, `/uploads/networks/pdep`, their `/jobs` counterparts, and `/bundles/dry-run` and `/bundles/submit` for a bundle's kinetics records. `/uploads/computed-reaction` carries no sum form and is unchanged. A refusal queues no job and stores nothing. Chebyshev and falloff records are not judged.
- The kinetics outlier comparison and the PLOG evaluation read a sum with a negative term as a sum instead of dropping it. The CHEMKIN export writes the `A`, `n` and `Ea` of each `DUPLICATE` term and each PLOG entry digit for digit.
- `tckdb_schemas.fragments.kinetics_arrhenius.judge_arrhenius_sum` lets a producer check a sum before sending.
- No migration and no new environment variable. `tckdb-schemas` 0.211.0, `tckdb-client` 0.274.0. Producer contract, rejection-code client, API vocabulary and scientific check register regenerated.

## Backend: thermo, statmech and transport source geometry is judged on the optimization it ran on (Unreleased)

- The thermo, statmech and transport checks `geometry_validation_present_for_source_calculations` could not pass for a record whose strong sources are frequency or single-point calculations, because only an optimization carries a geometry validation. They now follow the kinetics rule: each strong source owned by a species rests on the optimization it names, the source itself when it is an opt, else the parent of its own `freq_on` or `single_point_on` edge, owned by the same species entry.
- Sources owned by a transition state, single-atom sources, composite sources and sources on a composite parent are left out; the check is `not_applicable` when none is left, and a source that reaches no optimization counts as `missing`. A failed or warned validation on the parent shows on `geometry_validation_not_failed_for_source_calculations` as a warning.
- A transition-state-owned statmech record still judges each source on itself. A statmech `scan` source reaches no optimization and reads `missing`, as before.
- Under a curated selection of thermo, a rejected or deprecated parent optimization is read as absent, as a withheld source calculation already is.
- `computed_thermo`, `computed_statmech` and `computed_transport` stay at version 2: the change moves checks between passed, missing and not applicable, and each pin is recorded with the reason. `computed_kinetics` and `computed_ts_statmech` are re-pinned with no outcome change.
- No migration, no new environment variable, no package change.

## Backend: kinetics source geometry is judged on the optimization it ran on, and `Q-Chem` is `qchem` (Unreleased)

- The kinetics check `geometry_validation_present_for_source_calculations` could not pass for any computed reaction: its sources are single-point and frequency calculations, and only an optimization carries a geometry validation. Each energy or frequency source owned by a species now rests on the optimization it names: the source itself when it is an opt, else the parent of its own `freq_on` or `single_point_on` edge, owned by the same species entry. It passes when every such source reaches a validated optimization, and is `missing` when one reaches an optimization with no validation or reaches none while another does.
- Sources owned by a transition state, single-atom sources, composite sources and sources on a composite parent cannot be validated and are left out. When none is left the check is `not_applicable`; a source that reaches no optimization counts as missing, so withholding a parent never raises the score. A failed or warned validation on the parent shows on `geometry_validation_not_failed_for_source_calculations` as a warning, as it did for an opt source.
- Under `profile=curated` and in a selection, a rejected, deprecated or unavailable parent optimization is read as absent, as a withheld source calculation already is.
- `computed_kinetics` stays at version 2: the change moves checks between passed, missing and not applicable, and its pin is recorded with the reason.
- `Q-Chem 6.1` declared with the name `qchem` (or `QChem`, `Q_Chem`, `q.chem`) is split into the version `6.1` with no `software_release_name_looks_wrong`; a program that is really different still warns. The backend and the schemas package share one `program_key`, which now also ignores dots.
- No migration and no new environment variable. `tckdb-schemas` 0.210.5. `tckdb-client` is unchanged. Producer contract regenerated.

## Backend: a Q-Chem 6.1 Hessian is read, and a frequency log with no readable Hessian says so (Unreleased)

- A Q-Chem frequency job that prints no Cartesian Hessian block but prints `Mass-Weighted Hessian Matrix:` (6.1 with `VIBMAN_PRINT 4`) now stores its Hessian: the block is un-weighted with the masses the same job prints, `H_ij = M_ij sqrt(m_i m_j)`, and kept in Eh/bohr^2 like any other. A job that prints a Cartesian block is read from that block. The `Projected` mass-weighted copy is never read. A block whose size is not three times the job's frame, a job with no masses or masses for other atoms, and an unsymmetric or malformed block are refused, and no mass is assumed. The frame and geometry checks are unchanged.
- The row is stamped `qchem_mass_weighted_hessian` (version 1) in `parser_name`, with `source` still `parsed_log`. The Hessian reanalysis judges it against its own print format, `qchem_mass_weighted_log` (six decimals of the mass-weighted block scaled by the masses, and the five-decimal printed masses).
- A frequency log that yields no Hessian now warns instead of being silent: `hessian_not_stored_unparseable` with `context.reason` `log_prints_no_hessian` for a Q-Chem job with no Hessian block, a Gaussian log whose route has `freq` and no force-constant or archive block, and a Molpro deck that runs `frequencies` without `print,hessian`. The mass-weighted block adds the reasons `block_dimension_mismatch`, `masses_missing` and `mass_element_mismatch`. An ORCA output log (the matrix is in the `.hess`), a log with no frequency job, and a log whose program is not recognised stay silent. `output_log_not_fully_read` no longer names `hessian` for a log that carries one of these warnings.
- No migration and no new environment variable. `tckdb-schemas` 0.210.4 (message text and the closed reason set); `tckdb-client` unchanged. Producer contract regenerated.

## Backend: multi-job Q-Chem logs bind by job type, and an unbound log says why (Unreleased)

- A Q-Chem log or deck of several jobs (`@@@`) binds the job whose `JOBTYPE` fits the calculation, at its level of theory, with no deck needed when one job fits. New in the table: an `irc` calculation binds `rpath`, a `scan` binds `pes_scan`, a `path_search` binds `fsm`. `JOBTYPE optimization`, `frequency` and `single_point` bind like `opt`, `freq` and `sp`, and a job with no `JOBTYPE` is a single point. Before, such a calculation matched every job at its level and bound none.
- Q-Chem job types per calculation type: `opt` binds `opt` or `ts`, `freq` binds `freq`, `sp` binds `sp`, `irc` binds `rpath`, `scan` binds `pes_scan`, `path_search` binds `fsm`; `conf` and `composite` have no Q-Chem job type and are told apart by level. A Gaussian log binds by route keyword (`opt`, `freq`, `irc`, none for a single point) and level, and reads the stored input deck only to break a tie between two jobs of one type and level. Two such jobs with no deck, or with a deck that does not tell them apart, are still never guessed between.
- The `output_log_job_not_bound` warning keeps its code. Its context gains `reason` and `calculation_type`, and its sentence names the cause. It advises depositing the input deck only for a Gaussian log with several jobs of the calculation's type and level; for Q-Chem and other programs it says to deposit a log that holds only that job.
- No migration and no new environment variable. `tckdb-schemas` 0.210.3 (no schema changed). Producer contract regenerated. `tckdb-client` unchanged.

## Backend: an idempotency key covers an artifact's raw file (Unreleased)

- The payload hash behind an `Idempotency-Key` counts each artifact (any object holding `content_base64`, including a ThermoML upload) as its raw file: `content_base64`, `content_encoding`, `sha256` and `bytes` become the raw file's SHA-256 and size. An identity file is decoded and hashed; a zstd file uses its declared `sha256` and `bytes`, which validation checks against the frame, and is not decompressed. Every other field, including `filename` and `kind`, counts as before.
- The same key sent once identity and once zstd, or at another zstd level, now replays the stored response instead of answering `idempotency_conflict`. A changed byte, filename or kind is still 409. An artifact whose content cannot be read this way (bad base64, a zstd file missing `sha256` or `bytes`, an identity file whose declared `sha256` or `bytes` disagree with it) hashes as sent and is refused as before: a zstd problem at validation on every route, an identity content problem in the synchronous route or, on a `/jobs` route, when the job runs.
- A request with no artifact hashes exactly as before. A keyed request carrying artifacts that was stored before this change answers 409 if retried with the same key within its 30 days.
- No migration and no new environment variable. `tckdb-schemas` 0.210.2, `tckdb-client` 0.273.0. Producer contract regenerated.

## Web UI: filter panels stay open (Unreleased)

- A facet panel in the entry tables stays open until it is closed: by its button, a new Done button, or Escape (the last two return focus to the button), or by opening another panel of the same table. A click elsewhere on the page, a scroll, or using the other table leaves it open, and each table keeps its own. The panel sits under the filter row and never covers the rows.
- The role choices and "any" are gone from Level of theory and Program. An option no record has under the other filters is not listed; one that is ticked stays and reads `(none with the other filters)`, and one unticked in an open panel stays listed, with focus kept, until the panel is opened again.
- A link written with `<facet>.role` is translated when the option exists and rewritten without the role; otherwise it is counted in "N filters from the link no longer apply". A `.role` key with no value is removed. Rewriting a link keeps the page's own `conformer` and `selection`. Two quick changes in a row build on each other.
- A link's values are checked once per page load, when a table first has its data. Filters set afterwards are never removed, however often the table is mounted again.
- A filter combination that leaves no record says "No record matches these filters." in the table, with the chips and one Clear all, inside the visible part of the table on a phone.
- No backend, schema or contract change.

## Backend: a lone Arrhenius expression needs a finite A above zero (Unreleased)

- A kinetics upload whose single expression has a pre-exponential factor `a` that is zero, negative, NaN or infinite is refused with 422 `kinetics_arrhenius_a_not_positive`. The single expressions are a one- or modified-Arrhenius rate (any `n`), a falloff `a` and `falloff.low_a`, and a PLOG pressure with one entry. The context names `field`, `a`, `expression` and `reason`.
- A term of a sum (several PLOG entries at one pressure, or a multi-Arrhenius set) may have either finite sign: the rule judges terms, never the summed rate. A non-finite `a` is refused on every term. A null `a` and a positive `a` are unchanged. On a PLOG or Chebyshev record the scalar `a` is a placeholder and only its finiteness is checked.
- Covered routes: `POST /uploads/kinetics`, `/uploads/computed-reaction`, `/uploads/networks/pdep`, their `/jobs` counterparts, and `/bundles/dry-run` and `/bundles/submit` for a bundle's kinetics records. A refusal queues no job and stores nothing.
- `tckdb_schemas.fragments.kinetics_arrhenius.arrhenius_a_refusal` lets a producer check a value before sending. `Kinetics.modified_arrhenius` in the client now also refuses NaN and infinity.
- No migration and no new environment variable. `tckdb-schemas` 0.210.0, `tckdb-client` 0.271.0. Producer contract, rejection-code client, API vocabulary and scientific check register regenerated.

## Web UI: ranges, grouping, identical records, columns and density in the entry tables (Unreleased)

- The thermo, statmech and transport tables under "Numbers for this entry", and the table of values on the molecule page, have a Group by control: level of theory, energy level, method (any basis), programs, workflow tool, review status, and on the molecule page version. A group has a header with its name, its record count and a button that hides its rows. Under a group of two or more records a "Range in this group" row gives each numeric column as `min to max` (one value when they agree, with how many records state none); its numbers use the data rows' face and line up with their decimal points. A version group is headed by the version's name as plain text, not a link. Groups follow the order their first record has in the archive's list, whatever the sort, and the page says so.
- Records with the same values, the same review status and the same method (every level, program and version, the fitting program and the workflow tool) are shown as one row, "6 identical records", naming its members; one click lists each of them under its own name and anchor. A link to one of them opens its row. "Collapse identical records" turns this off. Records of different versions, or that differ in anything above, stay apart. Counts of records are never counts of rows. An opened row marks its members by an indent.
- "More filters" holds a minimum and maximum for every numeric column, in the unit shown, and, for thermo, the temperature a record must cover (a point, or a whole span). A record that states no value is left out only while a bound is set, and the summary says so. Program version, phase and form of the model (thermo) and treatment and rigid-rotor kind (statmech) are filters under the same button. Transport has the toolbar too: status, level of theory, the program filters and workflow tool.
- A Columns menu hides and shows each column except Record and Method; the enthalpy of formation at 0 K starts hidden. Row height is comfortable or compact, kept in the browser for every table; compact rows are one line: the method button is cut short with an ellipsis and its title holds its whole line and the programs, a words column is cut short with its text in the cell's title, and a row standing for identical records names its members on a second line.
- Numbers, and the headers above them, are right-aligned in digits of one width, with decimal points in line down a column (a whole number leaves room for the point) and no digit added. A value a record does not state is a dash with the words "Not recorded" for a screen reader, explained once under the table, and only while a row with a dash is shown.
- Thermo has a unit choice: kJ/mol and J/mol·K, or kcal/mol and cal/mol·K (4.184 J per calorie). Values and spreads convert from the stored number, the headers and chips name the unit shown, and a row's details list the values as deposited.
- New address keys, each under the table's id (`thermo`, `statmech`, `transport`): `<id>.group`, `<id>.identical=show`, `<id>.cols` (`+column` or `-column`), `<id>.unit`, `<id>.t` (a temperature, or `300..1500`), and `<id>.<column>=min..max` (either bound may be left out; always in the stored unit). A choice that no longer applies is dropped and named in the summary. The molecule page keeps its choices in the page, not the address.
- The old "Group by level of theory" button is replaced by the Group by control.
- No migration, no environment variable and no backend change.

## Packaging: worked composite payloads move beside the producer contract (Unreleased)

- The worked composite payloads leave `PRODUCER_CONTRACT.md` for `WORKED_PAYLOADS.md` in the same directory (`python -m tckdb_schemas.contract --worked` prints its path), and the contract's excluded-routes table lists each reason once. The contract is 716 KB, down from 731 KB.
- No migration, no new environment variable. `tckdb-schemas` 0.209.1: no schema changed. Producer contract regenerated.

## Backend: account requests and invite links (Unreleased)

- `POST /api/v1/account-requests` is a public form: requested username, full name, email, optional ORCID iD and affiliation, a group (`group_ref`, or a proposed group name) and a message. It always answers 202 with `{"status": "received"}`, whether the request is new, a repeat, from an address or ORCID iD that already has an account, or caught by the honeypot field, so it cannot be used to look anyone up. A repeat of a pending address (any case) counts a submission and keeps the first one's fields. Refusals: 403 `account_requests_closed`, 404 `group_not_found`, 422, 429 (new `account_request` bucket) and 503 `account_request_queue_full`.
- The ORCID iD is stored as entered (normalised) and is not verified: nothing on the request or the account says the requester controls it. Two pending requests may carry the same one; the queue flags both.
- Maintainer routes, each needing a logged-in admin session (an API key is refused with 401): `GET /admin/account-requests` (pending by default) and `GET /admin/account-requests/{request_ref}`, the only reads that serve a requester's address, with flags for an address, ORCID iD or username that matches an account and for earlier requests; `POST .../approve` and `POST .../decline`; `POST` and `DELETE /admin/accounts/{username}/invite` to re-issue or revoke a link. A re-issue is refused for an account with a password or a live API key (409 `account_has_credential`) and for a maintainer or curator (409 `account_role_not_invitable`).
- Approval creates a `user` account with no password, puts it in its groups (the requested group, an accepted or merged proposal, plus any extra groups) and returns a one-time `tckinv_` token; only its SHA-256 is stored and it is not shown again. Any refusal (`username_taken`, `email_taken`, `orcid_taken`, `group_name_taken`, `account_request_group_required`, `account_request_group_action_invalid`, `account_request_not_pending`) leaves nothing behind. A link whose account already has a password is not issued (`account_has_credential`); there is no password-reset link.
- `POST /auth/invites/inspect` and `POST /auth/invites/redeem` take the token in the body (never a URL) and share the `login` rate-limit bucket. Redeeming sets the password, uses the link up and starts a session. Refusals: 404 `invite_invalid`, 410 `invite_expired` and `invite_already_used`.
- Declined requests lose their personal fields 90 days after the decision and approved ones 30 days after; pending requests are kept. The purge runs when the queue is read or the form is posted, and from `backend/scripts/purge_account_requests.py [--dry-run]`.
- `GET /meta` gains `account_registration` (`open`, `by_request` or `closed`). Hosted modes still refuse `AUTH_ALLOW_OPEN_REGISTRATION=true` at boot.
- A database failure on the form or a decision answers 503 `account_request_unavailable` or 500 `account_request_failed` with no value in the body or the log, and text fields refuse control characters with a 422. A full queue answers every submission with 503, a new address and a repeat alike. The ORCID iD input may be up to 64 characters, so a pasted profile URL is accepted.
- New environment variables: `ACCOUNT_REQUESTS_ENABLED` (default `true`), `ACCOUNT_INVITE_TTL_HOURS` (168), `ACCOUNT_REQUEST_MAX_PENDING` (200), `ACCOUNT_REQUEST_DECLINED_RETENTION_DAYS` (90), `ACCOUNT_REQUEST_APPROVED_RETENTION_DAYS` (30) and `RATE_LIMIT_ACCOUNT_REQUEST_PER_HOUR` (5).
- No migration and no model change. `tckdb-schemas` 0.210.1 (refusal codes only), `tckdb-client` 0.272.0 (new `RejectionCode` members; the new routes are not applicable to the client). Producer contract, rejection-code client, API vocabulary, parity matrix and OpenAPI snapshot regenerated.

## Web UI and backend: curators check records and approve a whole submission (Unreleased)

- Record review has an Order control (newest first, flagged first), kept in the address as `?order=`. Under flagged first the paging buttons read Previous and Next.
- Each queue record shows a Flagged label and, in words, its deposit warnings, scientific check results and named evidence gaps. A check result carries TCKDB's sentence, which holds the difference, the tolerance and the correction schemes of an outlier comparison. A collapsed group of records says how many of them are flagged.
- A record has a Mark checked action (`POST /record-reviews/{record_type}/{record_id}/check`). A curator who deposited the record is told in words that another curator or admin must check it. A History action lists the record's review events.
- Choosing a submission, also by `?submission=` in the address, shows its approval sample: the rule and counts, each required record with its reason and whether it is checked, a link to each, and a Mark checked action. Approve submission is unavailable while a required record is unchecked, and a `submission_review_incomplete` refusal names the unchecked records. After approval the stored sample is shown. The Submission filter lists pending, prechecked, flagged and approved submissions, including ones no machine review has run on. A submission that cannot be approved shows no check or approve controls and says why. The machine-review inspection page links to this view.
- `GET /record-reviews/{record_type}/{record_id}/events` (curator or admin) lists a record's review events oldest first: `event_kind`, `from_status`, `to_status`, `actor_user_id`, `note`, `created_at`. It answers 422 `record_type_not_reviewable` for an artifact and 404 `record_not_found` for a missing record, and an empty list for a record with no review row.
- Each record of `GET /submissions/{id}/approval-sample` carries `container_type` and `container_ref`, set together for a record read on another record's page (a thermo record's species entry) and null otherwise.
- No migration, no new environment variable, no package version change.

## Web UI: filter and sort the numbers on a species entry; each program named with the level it ran (Unreleased)

- The thermo and statmech tables under "Numbers for this entry" have a toolbar above them with Status, Level of theory, Program and Workflow tool filters. Ticking two values in one filter keeps records with either; filters in different facets all apply. Each option shows how many records have it under the other filters. A line under the toolbar says "Showing N of M records" with one removable chip per value and Clear all.
- Value columns and the Method column sort from their headers (ascending, descending, the archive's order). A sorted table says "Sorted by you: ... This is not a recommendation." with a link back to the archive's order. Records without a value sort last in both directions, and records keep their numbers and links when sorted or filtered.
- Filters and sort are kept in the address as `thermo.*` and `statmech.*` keys (`thermo.status`, `thermo.level`, `thermo.program`, `thermo.tool`, `thermo.sort`), with refs rather than labels. Defaults are not written, other parameters such as `conformer` are kept, Back undoes a change, and a value in a link that matches no record is dropped with a note.
- The Source column is now Method: line 1 is the energy level, then `// geometry level` only where it differs, then `(freq: ...)` only where the frequency level differs from the geometry level in method or basis; line 2 is the programs that ran the levels, then, after `│`, the fitting program and the workflow tool. The whole cell opens a details row with each role's level, qualifiers, program and calculation. Versions are shortened to the major unless two programs of one table differ inside it, and then print up to the first part that differs (`ORCA 6.0`, `ORCA 6.1`); the compare page names programs the same way across its columns. The cell's accessible name is its visible text with "Method of <record>:" in front.
- A program is named against a role only when the record ties it to that role; a role with no program on the record says so instead of borrowing one. This fixes ORCA, Arkane or ARC being printed after the geometry level on the species entry and compare pages. Per-role software sent on `levels` (`geometry_software_release` and the like) is used when present.
- The table header and record column stay in view inside the scroll box, which gets a height of its own above 12 records, and keyboard focus scrolls clear of them. A filter or sort change is spoken once, and a facet opened from the keyboard moves focus into its panel.
- New frontend dependency `@tanstack/react-table`, imported only inside `components/table`. No migration, no new environment variable, no backend change.

## Backend: level fragments carry catalogue names; levels carry the program of each role (Unreleased)

- Every level-of-theory fragment in a scientific read carries `method_name` and `basis_name`: the short name of the method and basis-set catalogue entry that the stored `method` / `basis` spelling names (`wb97xd` reads `ωB97X-D`, `def2tzvp` reads `def2-TZVP`), the same text the catalogue pages serve. Each is `null` when the catalogue has no entry for the spelling, including a method with a dispersion folded into its spelling. `method`, `basis`, `display`, `label` and `notation` are unchanged.
- The `levels` of a thermo, statmech and kinetics record carry `geometry_software_release`, `frequency_software_release` and `energy_software_release`, each a software release or `null`. The release is the one the calculations that supplied that level ran in (the same calculations the settings behind the level come from). It is `null` when the level is, when a supplier records no release, or when the suppliers ran in different releases, and is never taken from another role or another record.
- No migration. Read fields only, all optional. OpenAPI snapshot regenerated.

## Backend: formula search accepts any notation (Unreleased)

- A `formula` filter on `GET /scientific/species/search`, `/species/browse` (species and van der Waals complexes), `/thermo/search` and `/species-calculations/search` finds a molecule however its formula is written. Any element order, repeated elements and condensed groups (`CH3OH` is `CH4O`, `CH3CH2OH` is `C2H6O`), an explicit 1 (`C1H4`), surrounding whitespace and parenthesised groups with a multiplier (`(CH3)2CO` is `C3H6O`) are summed and matched against the stored formula. Before, only the stored spelling (`H4N2`, not `N2H4`) matched.
- Element symbols are case-sensitive: `Co` is cobalt and `CO` is carbon monoxide. An ion carries its charge last (`CH3+`, `SO4-2`); a formula without one is the neutral molecule.
- `request.filter.formula_searched` carries the stored formula that was searched for, next to `request.filter.formula` as typed.
- Text that is not a formula is refused with 422 `invalid_formula` instead of an empty 200: an unknown element symbol, a lower-case symbol, D or T, a stray character, an unbalanced parenthesis, a zero count or a malformed charge. `context` carries `reason` and `position`, and `symbol` for an unknown element; the message does not repeat the typed text. The filter is checked before any handle is looked up.
- Browse molecules shows `Searched for <formula>` under the Formula field when it differs from what was typed, and the archive's reason for a refusal under the field. The home search reads a parenthesised formula with a multiplier, such as `(CH3)2CO`, as a formula.
- No migration and no new environment variable. `tckdb-schemas` 0.208.1, `tckdb-client` 0.267.0. Producer contract, rejection-code client, API vocabulary and OpenAPI snapshot regenerated.

## Frontend: a link to a rejected or deprecated record opens it under a banner (Unreleased)

- A species entry page, a molecule page and a reaction page, and the compare pages of the last two, read their record through a search that leaves rejected and deprecated records out by default. When that search found nothing and its `hidden_by_default` counts said records were left out, the page showed "Entry not found", "Molecule not found" or "Reaction not found" for a record that exists and is linked from method and calculation pages.
- The page now reads once more with `include_rejected` and/or `include_deprecated` for exactly the statuses the first read counted, and opens the record. An entry carries a banner "This record was rejected" (or "deprecated"), the reader sentence for that status, the curator's note when the read carries one, and that the record is left out of default lists and searches. A molecule or reaction has no review status of its own, so its banner says every entry was rejected or deprecated.
- "Not found" is shown only when the reference is not there: that read is made once, with no include flag. A listed record makes no second read and shows no banner. One helper, `readWithHiddenFallback`, and one component, `HiddenRecordBanner`, serve all five pages.
- Calculation, conformer, transition state entry, reaction entry, network and geometry pages are unchanged: their detail-by-ref routes already return rejected and deprecated records. No API, schema or migration change.

## Frontend: a reaction entry is written with an arrow (Unreleased)

- A reaction entry reads reactants → products on every page and title that writes it: the entry heading, breadcrumb, tab title, browse rows, compare page, transition-state pages, search results and the home example. It is read aloud as "reacts to form". Before, the sides were joined by `=`.
- A rate record keeps its own sign: → when it runs one way, ⇌ when it is reversible.
- The search examples (the Try chip, the input placeholder, the help and error text) write the arrow as `->`. Every arrow accepted before is still accepted and means the same search.
- The home "See an example" link for a reaction ends at the products. The trailing link arrow stays on a molecule example.
- The API `equation` field is unchanged (its sides are still joined by `=`); the site rewrites that one separator when it shows the string.
- No migration and no new environment variable. Frontend only.

## Backend: a network's energy-transfer model states where it came from (Unreleased)

- An energy-transfer entry of `POST /uploads/networks/pdep` may set `scientific_origin` (`computed`, `experimental` or `estimated`) and `literature` (the fragment a transport block takes), beside `note`. Omitted, both are stored as not stated (NULL): the origin is not defaulted to `computed` and nothing is taken from the solve or from a transport record. Literature is resolved as for transport, and its warnings carry the field `solve.energy_transfer[i].literature.`.
- `network_solve_energy_transfer` gains `scientific_origin` and `literature_id`, both nullable; stored rows stay NULL. `GET /scientific/network-solves/{ref}?include=energy_transfer` returns `scientific_origin` and a `literature` summary on each row, and `GET /networks/{id}/solves/{solve_id}` returns `scientific_origin`, `literature_id` and `literature` on `energy_transfers[]` and the singular alias.
- `network_wide_energy_transfer_scope` is unchanged and is still emitted for a network-wide entry whether or not an origin is declared.
- The PDep ingester reads an optional `energy_transfer` entry (`scientific_origin`, `note`, `literature`) from the `--transport-sources` file. With one, the network-wide entry carries it and the fixed note is not written; without one the entry is as before. `energy_transfer` is reserved and cannot be a species label; an entry for a run with no `energyTransferModel` is an error.
- Migration `e7a3c9b1d548`: two nullable columns, one foreign key and one index; `downgrade` drops them. No new environment variable. The reproducibility rubrics `tckdb_reproducibility` and `tckdb_reproducibility_ts_statmech` are re-pinned without a version bump: no check reads the columns and a NULL is left out of the digest. `tckdb-schemas` 0.209.0. Producer contract, `NetworkPDepUploadRequest.schema.json`, `schema.dbml`, schema reference and OpenAPI snapshot regenerated; `tckdb-client` unchanged.

## Backend: the approval plan lists every record the approval would refuse to approve (Unreleased)

- A linked record that holds a rejected identity record (an applied energy correction on a rejected transition state entry, say), or that the requesting curator deposited, is no longer listed under `would_approve` in `GET /submissions/{ref}/approval-plan`. It is listed in `blocking_records` with `refusal_code` `identity_record_rejected` (and `identity_records`, the rejected identity records) or `record_self_approval`, and the plan's `refusal_code` is `submission_approval_blocked`. A linked record whose own status cannot move to `approved` is likewise no longer under `would_approve`.
- The plan and `PATCH /record-reviews/{record_type}/{record_id}` judge a move to `approved` with the same check, so what the PATCH refuses with 409 `identity_record_rejected` or 403 `record_self_approval` the plan lists as blocked.
- `POST /submissions/{ref}/approve` refuses those records as 409 `submission_approval_blocked`, listing every one in `context.blocking_records` before anything is written. It used to stop at the first with 409 `identity_record_rejected` or 403 `record_self_approval`. An approval of a submission the curator uploaded is still 403 `submission_self_approval`, and the plan the uploader reads has `refusal_code` `submission_self_approval`.
- The plan is judged for the requesting curator, so two curators can read different `blocking_records`.
- No migration and no new environment variable. `tckdb-client` 0.266.0 (types only). OpenAPI snapshot regenerated.

## Backend: contributor groups (Unreleased)

- New tables `contributor_group`, `contributor_group_membership`, `account_request` and `account_invite`, with four enums. A group is a maintainer-kept list entry with a public ref (`grp_`), a name unique ignoring case, and a status (`active`, `merged`, `retired`); a merged group forwards to its target. A membership has an end date and is never deleted. `account_request` and `account_invite` hold no data yet and no route reads them. Every foreign key in the four tables is deferrable.
- `GET /api/v1/groups` lists the active groups with `group_ref`, `name` and `description`, without a credential. `GET /api/v1/auth/me/groups` lists the signed-in account's live groups (session or API key).
- Admin routes, each needing a logged-in admin session (an API key is refused with 401): `GET` and `POST /admin/groups`, `PATCH /admin/groups/{group_ref}`, `POST /admin/groups/{group_ref}/merge` and `/retire`, `GET /admin/groups/{group_ref}/members`, `PUT` and `DELETE /admin/accounts/{username}/groups/{group_ref}`. A merge moves live members, pending requests and earlier merges to the target. An account's last group cannot be removed. `GET /admin/users` items carry `groups`, and `no_group=true` lists accounts in no group.
- New refusal codes: `group_not_found` and `user_not_found` (404); `group_name_taken`, `group_not_active`, `group_merge_into_self`, `group_has_members` and `last_group_membership` (409). No account is given a group by the migration, and approval rules do not read groups.
- The archive includes `contributor_group` and `contributor_group_membership` and leaves out `account_request` and `account_invite`. New revision `e4a7c1d9b358`; `downgrade` drops the four tables. No new environment variable. `tckdb-schemas` 0.208.1, `tckdb-client` 0.267.0. OpenAPI snapshot, producer contract, rejection-code client, API vocabulary and schema reference regenerated.

## Backend: artifacts may be uploaded as zstd frames (Unreleased)

- An artifact on `POST /uploads/computed-species`, `/uploads/computed-reaction`, `/uploads/networks/pdep`, their `/jobs` counterparts and `POST /calculations/{ref}/artifacts` may set `content_encoding` to `zstd`. `content_base64` then holds one zstd frame of the file and `sha256` and `bytes` are required and describe the raw file. The default, `identity`, is unchanged.
- The frame is decompressed once, while the request body is validated, so the checks that read a deck or log at validation time see the raw file. Everything after that (upload-time masking, signature and UTF-8 checks, SP-energy and Hessian-method reads, the software banner, evidence-basis rechecks, dedupe) is unchanged and sees the raw file; the stored object, row and download are those of an identity upload of the same file. A same file sent identity and then zstd stores one object.
- Limits are checked before decoding where they can be: a declared `bytes` over 64 MiB is `artifact_too_large`, and a request whose declared raw artifact sizes total over 200 MiB is `artifact_total_size_too_large`. Decompression is bounded by the declared `bytes`, takes exactly one frame, and then checks the raw length and digest. New 422 codes: `artifact_decompression_failed` (not exactly one complete frame), `artifact_decompressed_too_large` (the frame holds more than the declared `bytes`) and `artifact_zstd_declaration_missing`.
- A job route validates the frame when the job is submitted, so a bad frame is refused at once and queues nothing. The queued request keeps the frame as sent and decodes it again when the job runs.
- An idempotency key hashes the request as sent: the same key with the same zstd body replays, and the same key with the other encoding is `idempotency_conflict` (409).
- No migration and no new environment variable. `tckdb-schemas` 0.208.0 (needs `zstandard` and `pydantic>=2.7`), `tckdb-client` 0.265.0. Producer contract, rejection-code client and OpenAPI snapshot regenerated.

## Backend: a Gaussian log is masked when it is uploaded, and only the masked copy is stored (Unreleased)

- Every upload path that stores an artifact (`POST /calculations/{ref}/artifacts` and the inline artifacts of the bundle uploads) replaces the timing values of a Gaussian output log with `<masked>` before the file is stored: the `Leave Link` timestamp, `cpu:` and `elap:` values, `Job cpu time`, `Elapsed time`, `Time for triples` and the `Normal`/`Error termination` timestamp. Labels and line count are kept. Detection is by the `Entering Gaussian System` banner, whatever the artifact kind. Any other file is stored as sent.
- A declared `sha256` and `bytes` are checked against the file as sent, and every reader of the upload (settings, energy, charge and multiplicity, version, geometry, Hessian, composite summary) parses the file as sent. The stored object, the row's `sha256`, `bytes` and `uri`, the dedupe key and the integrity check are those of the masked bytes; the same file uploaded twice still stores one object.
- `calculation_artifact` gains `original_sha256` (the digest of the file as sent), `masking_rule` and `masking_rule_version`, all NULL when nothing was masked. The artifact upload response, `include=artifacts` on a calculation and the artifact search return them. The artifact search `sha256` filter and a tunneling application's artifact locator match either digest.
- `GET /scientific/artifacts/{sha256}/download` returns the stored bytes with no masking step. `X-TCKDB-Artifact-SHA256`, `X-TCKDB-Served-SHA256` and `ETag` are the digest of the body; the new `X-TCKDB-Original-SHA256` lists the digest of each file as sent that was masked into it (`none` when no row records one) and `X-TCKDB-Masking` is the recorded rule (`none` or `gaussian_timing; version=1`). Archive exports and releases hold the masked copy. The two headers cover every row that points at the object, whoever uploaded it.
- An upload job's stored request (`upload_job.payload`) holds each artifact's `content_base64` while the job can still run. When the job completes, or fails with no attempt left, the worker removes those bodies; the ops script does the same for jobs finished earlier. A database backup taken before then still holds the unmasked file, as do old objects the script leaves in the store until the orphan sweep removes them.
- `tckdb-client` 0.250.0 `download_artifact_with_digests` and `tckdb download artifact` check the body against the served digest, which now equals the stored one.
- One new revision, `c2e8a5d7f419`: the three columns, two check constraints, a partial index on `original_sha256`, and the accepted-science guard on `calculation_artifact` recreated to cover the new columns. `downgrade` stops while any row records an original. No new environment variable. `tckdb-schemas` 0.207.13 rewords the `artifact_integrity_failed` escape hatch; producer contract regenerated. The nine rubric pins move with no version bump, each recorded in `unbumped_overrides`, because the fingerprint covers the model and the model gained three columns.
- Logs stored before this change are masked by `backend/scripts/ops/mask_stored_gaussian_logs.py` (`--dry-run`, then `--apply`; see `backend/docs/deployment/migrations.md`). It writes the masked object, repoints every row of the old digest, records the old digest as `original_sha256` and leaves the old object in the store. A calculation that was ever approved is repointed under a declared `accepted_science_repair`, which marks its stored reviews and reproducibility assessments stale. An archive restored from before this change brings the unmasked logs back; run the script afterwards.

## PDep ingester: a data root outside the run directory (Unreleased)

- `build_network_pdep_payload(..., data_root=DIR)` and `python -m scripts.pdep_ingestion.cli --data-root DIR` find `Log()` files and species data files that are not under `<run_dir>/Data`. The run's own `Data` is searched first and the data root only for what is not there, with the same containment check, so the option adds files and never changes one that already resolves. Without it nothing changes.
- A data file taken from the data root is refused, with a follow-up naming both directories, when its `Log()` paths name a different data directory than `input.py` does for it; the files taken from the data root are listed in the gap report.
- A transition state's `irc.out` beside its frequency log in the data root is attached as it is under `Data`. No schema, migration or environment variable change.

## Backend: the database refuses an approval whose sources are not approved (Unreleased)

- An approval of a thermo, statmech, kinetics, transport or network solve record whose required sources are not all approved is now also refused by the database at commit, as `required_sources_not_approved` (409), for a writer that bypasses the service. Sources approved in the same transaction count, in either order; identity records such as a solve's cited transport never gate.
- Archive restore is exempt. Records that are already approved are not checked, and a write that leaves a record approved queues nothing.
- Migration `882e5f6646ca` adds a function and two deferred constraint triggers on `record_review`; it scans and changes no data.
- Approving a submission or a replacing record keeps a superseded record that an approved record rests on, directly or through other sources, instead of deprecating it, and lists it as kept: `superseded_records_kept` on the submission approval and plan, and now on the `PATCH /record-reviews/{record_type}/{record_id}` response, each by public ref.

## Backend: a release refuses a record resting on a withdrawn source, and its lines say what they rest on (Unreleased)

- Selecting a record, and publishing a release that holds one, is refused with 422 `selection_source_withdrawn` when a required source of the record is rejected or deprecated. The message names the record and each source by public ref and status. A rejected source withdraws through any number of required edges and a deprecated one its direct dependents, as the curated floor reads them; a record a curator resolved `stands` is not refused. Superseding a selection is checked the same way, and the message names the withdrawing record whatever its depth. The publish check is one statement for the whole selection, and the standing-approval check reads the review rows in one statement and the evidence once per product type. A source that was never approved or was reopened for review is a label only and does not refuse; a solve's cited transport never refuses. A published release is not checked again.
- Each line of `selected_records.ndjson` carries `review.rests_on` in the review badge's shape (`null` for a transition-state entry), built in one statement per product type under the curated profile. The dataset-release format is version 5; version 4 stays readable.
- No migration and no new environment variable. `tckdb-schemas` 0.207.11, `tckdb-client` 0.263.0. Producer contract, rejection-code client and API vocabulary regenerated.

## Backend: a timeout on a page resumed from a cursor is a timeout, not a bad cursor (Unreleased)

- A statement timeout or other database failure while reading a page from a `cursor` now answers as it does without one
  (503 `query_timeout` for a timeout). Only a cursor whose values do not fit the sort still answers 422 `invalid_cursor`.
  This covers the keyset reads and exact, substructure and similarity structure search.

## Backend: a rejected source withdraws the whole chain above it, and a curator can stop the chain (Unreleased)

- Under `profile=curated`, a rejected record withdraws every approved product record that rests on it through any number of required edges (a freq calculation, the statmech built on it, the thermo built on that statmech). A deprecated record withdraws its direct dependents only. An identity edge never carries a withdrawal.
- `POST /record-source-tasks/{task_ref}/resolve` requires `outcome`: `stands` exempts the record from withdrawal by that root, so nothing resting on it is withdrawn through it; `affected` keeps it withdrawn. A body without `outcome` is a 422. A task read returns `outcome`; `source_*` names the direct source the record rests on and `root_source_*` the withdrawn root it reaches.
- A rejection opens one task per approved record the chain withdraws, still in two statements however many there are or how deep the chain runs. A deprecation opens tasks for direct dependents.
- `review.rests_on` gains `withdrawn_roots` (`ref`, `kind`, `status`, `direct`), empty under profiles with a review floor; `sources_withdrawn` follows the chain.
- One new revision, `b7d3f1a9c5e2`: `record_source_task.outcome` (resolved rows read `affected`), `via_type` and `via_id` (each row names its own source), and the partial index the exemption lookup reads. Its downgrade drops them. No new environment variable. `tckdb-schemas` 0.207.9. OpenAPI golden regenerated.

## Q-Chem output logs are read in full (Unreleased)

- A Q-Chem output log, found by its `Welcome to Q-Chem` banner, can now yield every part `output_log_not_fully_read` lists; a part a file does not state unambiguously is declined and stays in the warning. `Q-Chem`, `QChem` and `qchem` are one program wherever a declared program is compared with a detected one.
- A log of several jobs is cut at each `Welcome to Q-Chem`. A calculation binds the one job with its type (`opt` fits `JOBTYPE opt` and `ts`) and its level of theory; jobs that cannot be told apart bind nothing and the log earns `output_log_job_not_bound`.
- Settings are read from the `$rem` echoed after `User input:`: the grid (`XC_GRID` 1 to 3 as `sg1` to `sg3`), `DFT_D D3_BJ`, `MAX_SCF_CYCLES`, `GEOM_OPT_MAX_CYCLES`, `SYMMETRY FALSE`, `SCF_GUESS` and `SCF_CONVERGENCE`; any other key is a raw row. `SCF_CONVERGENCE n` is `scf.tol_diis_error` under `DIIS` (the default) and `scf.tol_orbital_gradient` under `GDM`, `DIIS_GDM`, `DM`, `DIIS_DM` and `RCA`; under any other `SCF_ALGORITHM` it is a raw row. `JOBTYPE`, `METHOD`, `EXCHANGE`, `CORRELATION` and `BASIS` name the job and the level and are not settings. A declared `M08-SO` agrees with Q-Chem's `M08SO`.
- Reported rows: the `Using SG-n standard quadrature grid` line, `SCF converges when DIIS error is below` or `RMS gradient is below` and, for a frequency job, the Hessian method (`analytic`, or `finite_difference_gradient` for a finite-difference job). Upload validation reads the same method, so a Q-Chem frequency deposit is judged at the tolerance its log reports.
- Single-point energy: `Total energy in the final basis set` of the one `JOBTYPE sp` job, for Hartree-Fock and density functionals; a correlated method or a double hybrid is declined.
- Charge and multiplicity are the first line of each echoed `$molecule`; `read` states nothing. The starting geometry of an optimisation is its echoed Cartesian `$molecule` (angstrom), from a log or a `qchem.in` deck; a file with more than one optimisation job, a molecule read from an earlier job, a Z-matrix or `INPUT_BOHR` is not determined.
- The Hessian is the square block under `Hessian of the SCF Energy` or `Final Hessian.` of the last `JOBTYPE freq` job, in hartree/bohr^2, bound to the job's standard orientation (for a finite-difference job, the one before the first displacement). A matrix that is cut off, not symmetric to 1e-6, or not three times the frame's atom count is not stored and earns `hessian_not_stored_unparseable`. A Hessian printed to a `.fchk` (`GUI=2`) or read from a binary `HESS` file is not read.
- `tckdb-schemas` 0.207.9. Producer contract regenerated.

## Backend: Molpro logs store `gprint` and the printed SCF level shifts (Unreleased)

- A Molpro deck's `gprint,<options>;` line is stored as a raw row in the `output` section with no canonical key, the option list as written. It lists print options, not a verbosity tier.
- The `Level shifts:` line a Molpro log prints is stored as a reported `scf.level_shift` row in hartree: `closed=..,open=..`, plus the minimum gap as `gap_min=..` where the program prints it, values as printed. A log whose shift lines disagree gives no row.
- Molpro's own density fitting inside an F12 method changes no level of theory and stores no row.
- One new revision, `b5c9e3a7d1f6`: the `scf.level_shift` vocabulary row, a convergence aid that does not mark a result. Its downgrade deletes the rows under the key of calculations never approved, clears the canonical key and value of an approved calculation's rows under a declared repair (the raw statement stays), then deletes the vocabulary row. No new environment variable. Calculations already stored get the rows when their logs are read again.

## Backend: a withdrawn source takes its products below the curated floor and opens curator tasks (Unreleased)

- Under `profile=curated`, an approved thermo, statmech, kinetics, transport or network solve record with a rejected or deprecated required source is below the review floor: lists, searches and exports omit it, summaries and totals agree with the omission, and the four product selections drop it with the exclusion reason `required_source_withdrawn`. A detail read is still served, with `review.rests_on.sources_withdrawn` true. Exploratory reads are unchanged. Identities (species entry, conformer group, reaction entry, network, a solve's cited transport) never withdraw a record. One predicate, generated from the source edges, serves every read.
- A change of a record into `rejected` or `deprecated`, through the single, bulk and supersession paths, opens one `record_source_task` per approved record that requires it, in two statements however many there are. A record keeps one open task per source. No review status changes. An approved source clears the read flag and leaves the task open until a curator resolves it.
- `GET /record-source-tasks` (`state=open|resolved|all`), `GET /record-source-tasks/{task_ref}` and `POST /record-source-tasks/{task_ref}/resolve` (curator or admin) name every record by public ref.
- One new revision, `9a4e6c2b8d13`: the table `record_source_task`, its enum, and six indexes built concurrently on the columns that point at a source. Its downgrade drops them. No new environment variable. `tckdb-schemas` 0.207.8. OpenAPI golden and producer contract regenerated.

## Backend and frontend: a registry title shows its subscripts, not Crossref's indentation (Unreleased)

- A literature title is stored as the registry sent it and tidied when read. Every read that serialises a literature `title` (the literature record, the provenance summaries on product and solve reads, the method and basis catalogue, the entity read) returns it, when the registry supplied it (`title_source = resolved_metadata`), with its formatting whitespace removed and its inline markup cut to `sub`, `sup`, `i`, `b` and `sc`. Crossref's `N\n   <sub>2</sub>\n   H\n   <sub>3</sub>\n   potential` reads as `N<sub>2</sub>H<sub>3</sub> potential`; before, pages printed it raw ("N <sub>2</sub> H <sub>3</sub> potential"). A depositor-typed title is served exactly as stored. No stored row changes and the response schema is unchanged.
- Whether a pretty-printed gap keeps a space depends on the tag and the characters beside it: none before a subscript or superscript, none after one before an element symbol, capital or digit (but a capitalised word of three or more letters, such as "NH₂ Radical", keeps its space), a space around italic and bold, none before `-`, `)` and the like.
- Only known markup is stripped (`jats:`/`mml:` names and common HTML, JATS and MathML inline names). Any other `<...>`, such as "T<Tc and P>Pc", is text.
- Pages render the five tags as real elements (N₂H₃) and print any other markup as text; select options use the plain form (N2H3). Titles are still shown only when `title_source` is `resolved_metadata`.

## Backend: product reads count what a record rests on (Unreleased)

- The review badge of a thermo, statmech, kinetics, transport or network solve record on the scientific detail, list and search reads gains `rests_on`: `required` and `identities` counts of its sources by review status, `not_approved_required`, and `sources_withdrawn`. `withheld` counts rejected and deprecated sources together; under `profile=curated` it is the only count of them. No ref appears in it. The counts come from one statement per page. Other badges and routes carry `rests_on: null`. No schema change.

## Backend: a solve read no longer times out on tables the planner believes are empty (Unreleased)

- `GET /scientific/network-solves/{ref}` and `/search` under `profile=curated` could be cancelled by `statement_timeout` (503 `query_timeout`) when the planner held no statistics for `calculation` and `record_review`, as on a freshly written table. The state-energy sources, the single-slot state-energy source and a channel treatment's cited rate each joined their record to `record_review` inside the join condition, so the planner built the whole visible-record set before joining; the cost grew with the square of the table. They now read the rows by id and judge the evidence rule on those ids, so the cost follows the solve, not the table. With every table believed to hold one row and 2,000 extra calculations, the state-energy source read took over 3 s (cancelled) and now takes about 2 ms; the answers are unchanged.
- The same read issues a fixed two to four more statements per solve, independent of its number of states. No schema change, no migration and no new environment variable.
- Tests: statement-count ceilings for a solve detail and per search record, a read under zero-row statistics, and a test harness that rolls a failed read back to its own savepoint so one cancelled statement no longer turns the rest of a test's requests into 500s.

## PDep ingester: epsilon/k round-trips, IRC logs are attached; literature titles compare without markup (Unreleased)

- `scripts/pdep_ingestion` divided Arkane's Lennard-Jones epsilon (J/mol) by CODATA R (8.31446...) where Arkane multiplied by RMG-Py's R (8.314472, `rmgpy/constants.py`), so a library value of 80 K was stored as 80.00036 K. It now uses 8.314472; an epsilon deposited earlier by the ingester is off by 1.1e-6 relative.
- With `--artifacts`, `irc.out` and `irc_<tag>.out` / `.log` files beside a transition state's frequency log are attached to it as `irc` calculations with the log as an `output_log` artifact, under the containment guard the other logs use. The calculation carries the program, version, method and basis the log itself states, and no geometry link. A stated `R`, `U` or `RO` prefix on the method (`ub2plypd3`) is stored as `spin_treatment` with the bare method (`b2plypd3`, `unrestricted`); a bare method sends none. A log that does not state them, has an `irc` route without a method/basis, or has routes at different levels is left out and named in the gap report. A frequency log directly in the data root, or in a directory another transition state's frequency log shares, is not searched. No validation evidence is written: a log is not a verdict, so the upload still warns `transition_state_missing_irc_evidence` until a passing `irc` record is deposited.
- The `literature_title_mismatch` comparison drops JATS/HTML tags, entities, whitespace and case, and folds Unicode sub/superscripts, from both titles, so Crossref's `N<sub>2</sub>H<sub>3</sub>` no longer disagrees with a plain-text `N2H3`. A different title still warns. The stored title is unchanged (the resolved one).
- No migration and no new environment variable.

## Backend: reference-tier 404 text, applied-correction visibility and read fields that were always null (Unreleased)

- A detail read of a reference-tier record without `include_reference=true` still answers 404 `record_is_reference_tier`, now with text that says the record exists, is reference tier, and is read with `include_reference=true`. It said "<kind> not found". The status, the code and `context` (`record_type`, `include_with`) are unchanged. Every route that raises the code builds the text in one function.
- `GET /applied-energy-corrections` and `/{id}`: a correction on a transition-state entry is shown only with the entry and its transition state, under the same visibility as the entry's own reads. Under `profile=curated` a correction on a rejected or deprecated transition state answers 404 as an id that names nothing, and the list leaves it out (below the approved floor it is left out of the list but its detail is served, as for a conformer observation). Under the default profile the list hides it and `hidden_by_default` counts it under the status that hid it; the detail stays addressable. A correction on a species or reaction entry, and a correction's own rejected or deprecated status, behave as before. Before, a correction on a withheld transition state was served with its target blanked.
- `StatmechRead.freq_scale_factor` is the value of the scale factor row `frequency_scale_factor_id` names; it read null on every record. `EnergyCorrectionSchemeRead` no longer declares `version`, which no column stores (`data_revision` is the stored revision), and `software_id`, which is now `software_release_id` and is filled from the stored column. The create and update schemas for a scheme lose `version`; the update schema's `software_id` is `software_release_id`.
- No migration and no new environment variable. OpenAPI golden regenerated; the producer contract, rejection-code client and API vocabulary are unchanged.

## Backend: a reference-tier statmech no longer sets the tran.dat geometry index (Unreleased)

- A CHEMKIN or Cantera export takes a transport record's linearity from a statmech record that shares a source calculation with it. A reference-tier statmech passed that check, so its `is_linear` could decide the `tran.dat` geometry index and its ref was written in the line's comment, whatever the transport's own calculations said. Only a scientific statmech is a witness now, under every profile. Without one the index is written as assumed nonlinear, with the existing gap. A reference-tier statmech next to a scientific one no longer makes a conflict.

## Backend: species search names the records of a section by public ref (Unreleased)

- `GET /scientific/species/search` with `include=thermo`, `statmech`, `transport`, `conformers` or `all` returned `thermo_summary`, `statmech_summary`, `transport_summary` and `conformers_summary` as `{"ids": [<integer primary keys>]}`, which the internal-id filter did not strip. They are now `{"refs": [<public refs>]}`, ordered oldest first, under the same review floor and reference-tier rules. The response schema `SpeciesEntrySectionIds` is `SpeciesEntrySectionRefs`. A new sweep test calls every scientific read and fails if any key named `id`, `ids` or ending `_id` / `_ids` holds an integer without `include=internal_ids`.

## Backend: a solve read lists the collision records it cites, whatever their tier (Unreleased)

- `GET /scientific/network-solves/{ref}` and `/search` with `include=collision_parameters` list every transport record the solve cites, reference tier or not, and `available_sections.has_collision_parameters` is true when any is cited. They are inputs the solve was run with, so `include_reference` neither adds nor removes them. Each row gains `tier` (`reference` when its stored evidence basis is not a scientific one, else `scientific`) and the source the record states: `scientific_origin`, `literature` and `note`. Before, a cited record that was reference tier was left out and a solve citing only such records read as having none.
- The transport record's own detail read still answers 404 `record_is_reference_tier` without `include_reference=true`, and transport search, the transport lists, selections and exports still leave reference-tier records out. A cited record that is rejected or deprecated is withheld under `profile=curated`, as before. The solve's `request.reference_tier` count is unchanged: a cited input is not a hidden record.
- No migration and no new environment variable.

## Backend: submission approval is a recorded act with a dry run (Unreleased)

- `GET /submissions/{id}/approval-plan` (curator or admin) returns what approving the submission would do now, and writes nothing: `would_approve` in approval order (a source before the record resting on it), `already_approved`, `would_refuse` (each with `reason` and, for a source refusal, `required_sources`), `skipped_superseded_records`, `would_deprecate`, `skipped_in_use_records`, `superseded_records_kept`, `calculations_left_in_place`, `blocking_records` and `refusal_code`. Records are named by public ref only. `POST /submissions/{id}/approve` carries out that plan under its locks.
- The `curator_approved` audit event's `details_json` gains `scope` (`{kind: "submission", submission_ref}`), `approved_records` and `refused_records` (`record_type`, `record_ref`, `reason`); the existing keys stay, each only when not empty.
- `record_review_event.submission_audit_event_id` points at the `curator_approved` event, and is set on every `created` and `status_change` event a submission approval writes, deprecations included. It is NULL for single-record and bulk reviews, for rejections and for every earlier event.
- One new revision, `c3d9a5e1f7b4`: a nullable foreign key column, its index, and no backfill. No new environment variable. `tckdb-schemas` 0.207.7, `tckdb-client` 0.260.0.

## Backend: PDep ingester reads a run with a tagged data directory (Unreleased)

- `scripts/pdep_ingestion` re-roots `Log()` paths under a directory named `data_<tag>` or `Data-<tag>` onto the run's `Data/`, and gives an atom whose data file states its energy as a number the single-point log its `geometry` entry names, so `--artifacts` attaches the outputs of such a run.
- The spin multiplicity of a species or transition state is the one `output.py` states (what Arkane ran with), not the data file's, which a transition-state data file usually omits; a disagreeing data file, and a multiplicity stated in neither, are named in the coverage report.
- Energies Arkane wrote in J/mol are converted to hartree with Arkane's own hartree-to-J/mol factor (2625499.858 rather than 2625499.639), so a deposited single-point energy equals the one in its log to the digits the log prints and no longer draws `sp_energy_payload_log_mismatch`. No migration, no API change.

## Backend: statmech torsions and applied corrections read back (Unreleased)

- `GET /statmech` and `GET /species-entries/{id}/statmech` no longer answer 500 for a record with torsions (`StatmechTorsionRead` required a `created_at` the table does not have); `GET /applied-energy-corrections` no longer answers 500 for a transition-state target, a scale-factor correction with no source calculation or a role/source pairing the write path would refuse, and now returns `target_transition_state_entry_id` and accepts it as a filter. A stored torsion coordinate with a repeated atom, a thermo point at a non-positive temperature and an energy-transfer row with a non-positive `t_ref_k` read back too: the read schemas no longer enforce rules the tables do not. No migration.

## Backend: approving a product requires approved sources (Unreleased)

- A statmech, thermo, kinetics, transport or network solve record is refused a move to `approved` unless every source it rests on is approved at that moment. The sources are the calculations in the roles its evidence reads (thermo and statmech: every role except `imported`, and a statmech's torsion scan sources; kinetics: reactant energy, product energy, TS energy and frequency; transport: full transport; network solve: well and barrier energies and frequencies, and the sources of its state energies and channel barriers), the statmech it cites, and its transition-state entry. A network solve also requires the high-pressure-limit kinetics its channel treatments cite. A kinetics record fitted from a network solve is gated by that solve. Composite inputs and identity records (species entry, conformer group, reaction entry, network, and the transport records a solve cites, which can be library values that are never approvable) never gate. A record resting on a source that can never be approved (a reference-only statmech, a reported network solve) stays unapproved.
- `PATCH /record-reviews` answers 409 `required_sources_not_approved`, with `record_type`, `record_ref` and `required_sources` (each `record_type`, `record_ref`, `role`, `review_status`) in `context`. Only a change into `approved` is checked; a source reopened later does not change a record already approved, and nothing is migrated.
- Bulk and submission approval approve in dependency order, sources first. A record whose sources stay unapproved is refused on its own: `POST /submissions/{id}/approve` leaves it as it is and lists it in `skipped_records` with reason `required_sources_not_approved` and its `required_sources`, and approves the rest. When nothing the submission links can be approved it answers 409 `submission_has_no_approvable_record`.
- The `record_review` document format is version 2; a dataset release manifest states it under `versions.review_policy`.
- `backend/scripts/check_review_sources.py` counts the approved records that already have an unapproved source (read-only; `--json`, `--list`).
- No migration and no new environment variable. `tckdb-schemas` 0.207.7, `tckdb-client` 0.259.0.

## Backend: releases leave reference-tier records out (Unreleased)

- A release selection, a supersession and a publish refuse a reference-tier record (stored evidence basis not a scientific one) with 422 `release_selection_reference_tier`. The check runs before the approval check and at publish names the selection and the record.
- `candidate_records.ndjson` and `review_history.ndjson` leave reference-tier records out. The stated rule is now "every scientific candidate": a record any selection ever named stays in the ledger but is counted, not shipped, once it is reference tier.
- The manifest document gains `reference_tier: {not_shown, counted: "records", include_reference: "not_applicable"}`: how many reference-tier records the release leaves out: those owned by a subject it names, and those a superseded or withdrawn selection named that have since turned reference tier.
- `tckdb.dataset_release` is version 4. Versions 2 and 3 stay readable, so a published release still verifies.
- The publish-time rights gate covers the scientific candidates only; an unattested reference-tier record no longer blocks a publish.
- Migration adds `release_manifest.reference_tier_json` (nullable, no data change). New refusal code `release_selection_reference_tier`. No new environment variable.

## Backend: exports leave reference-tier records out (Unreleased)

- Every bulk export (`/scientific/export/ndjson`, `chemkin`, `cantera`, `ml/species.ndjson`, `ml/reactions.ndjson`) leaves reference-tier thermo, transport and kinetics records out, under both profiles, and counts them: `reference_tier: {not_shown, counted: "records", include_reference}` in the NDJSON header and `export_summary` (the same number), the ML `export_summary` and the CHEMKIN and Cantera `manifest.json`. A subject with only such records is a gap with `reason_code` `only_reference_tier`.
- A CHEMKIN or Cantera request that names a reference-tier ref in `thermo_refs`, `transport_refs` or `kinetics_refs` is refused with 422 `export_ref_reference_tier` unless it carries `?include_reference=true` (a query parameter; a body `include_reference` is refused). The named record is marked `tier=reference` on its comment line and `note`, and listed under `manifest.reference_records`. The review floor applies to it.
- ML reaction records sum `delta_h298` from the scientific thermo of a participant that also has a reference-tier one; it was declined as ambiguous.
- `POST /networks/{ref}/kinetics/export-selected`: `include_reported` is removed (refused as an unknown key) with the reported-solve annotation it gated, which no request could reach. The response gains `reference_tier`, and the export fails the request if the solve it resolves is reference tier.
- Formats: `tckdb.export` 6, `tckdb.ml` 5. New refusal code `export_ref_reference_tier`.
- No migration and no new environment variable.

## Backend: selections leave reference-tier records out (Unreleased)

- The thermo, kinetics, statmech and network selections (and their `/manifest` downloads) never consider a reference-tier record, one whose stored evidence basis is not calculations with output files. It is not a candidate, is not in `excluded_by_review` and is not counted in `funnel`. A network solve of kind `reported` is one, so it is never selected.
- The four responses carry `reference_tier: {not_shown, counted: "records", include_reference: "not_applicable"}`, and each manifest carries it under `population.reference_tier`. `not_shown` counts the reference-tier records the request's own filters and review options would have admitted, under both profiles. `include_reference` is accepted and echoed in `request`; it changes nothing in a selection.
- A selection response or manifest that names a reference-tier record as a candidate or the answer fails the request.
- Manifest formats: thermo 6, kinetics 7, statmech 6, network 5. A manifest of an earlier version is not replayable.
- `POST /networks/{ref}/kinetics/export-selected` can no longer export a `reported` solve, because a selection never holds one.
- The conformer, calculation and transition-state selections are unchanged.
- No migration and no new environment variable.

## Backend: name and structure search leave out reference-only entries (Unreleased)

- `GET /scientific/species/name-search` and `GET` / `POST /scientific/species/structure-search` leave out species entries that exist only for reference records, under both profiles. The rule is the one species search and browse use: the entry owns thermo, statmech or transport records, none of them scientific, and has no calculation of its own.
- The wall is part of each route's SQL, so `limit`, `truncated`, `pagination.total`, the review summary, ranking and cursors are those of the listed entries. Name search lists a species when it has a listed entry; a species with entries of both kinds is in both lists.
- `request.reference_tier` carries the count: `{not_shown, include_with, counted: "entries"}`, zero when nothing was left out. Name search counts the reference-only entries of every species its query matches, not only the page.
- With `include_reference=true`, name search adds `reference_entries` (each item with `tier: "reference"`) and `reference_truncated`. The list is not paged: it takes the same `limit`. Structure search adds `reference_entries` and `reference_pagination`, paged by `reference_offset`, `reference_limit` and `reference_cursor`, which POST now accepts in the query string. Without the switch none of these keys is present.
- An entry with no product records is unchanged: it stays listed and is not counted.
- No migration and no new environment variable.

## Backend: database connections run without JIT compilation (Unreleased)

- Every application database connection starts with PostgreSQL JIT off. The licence walk on product, calculation, geometry and conformer reads was JIT-compiled on every request, adding about three seconds to each read on a small server for a statement that runs in milliseconds.
- No migration and no new environment variable.

## Backend: licence on calculation, geometry and conformer reads; per-record map in mechanism packages (Unreleased)

- A product whose own software release is ORCA (thermo, statmech, kinetics, transport, network solve) reads `CC-BY-NC-4.0`, with or without a source calculation. The program a record, or any product its evidence reaches, ran in counts alongside its calculations.
- Calculation, geometry and conformer reads carry `license: {identifier, notice_key, derived_from_programs}` and their responses `license_notices`. A calculation is ORCA-derived when it ran in ORCA or an input of its composite did, a geometry when a calculation that output it, or wrote it as a scan, IRC or path-search point, did, a conformer group or observation when a calculation it holds did. A calculation's dependency edges are not followed. The field is `record.calculation.license` (calculation detail, `/calculations/search`, `/species-calculations/search`, scan, IRC and path-search reads), `license` beside `geometry_ref` (geometry detail), `record.conformer_group.license` and `record.conformer_observation.license` (conformer detail and `/conformers/search`), and `conformer_group.license` in each `conformer_groups` item of `/reaction-entries/{ref}/full?include=conformers`, whose response carries `license_notices`. One licence statement per page.
- The CHEMKIN and Cantera `manifest.json` gains `licenses: {record_ref: identifier}` for every thermo, transport and kinetics record in the package. The export format is `tckdb.export` version 5. The NDJSON header's `license_notices` names only the notices of the records the stream writes.
- `GET /api/v1/record-reviews/queue`: `chemistry.canonical_smiles` is the species' canonical SMILES for a species entry subject; null for every other subject type, transition states included.
- No migration and no new environment variable.

## Web UI: record licences, network energy wording, scrollable tables, review-queue SMILES (Unreleased)

- Each thermo, statmech, transport and kinetics record, each reported record, each reported network solve and fit, and each column on the molecule and reaction compare pages shows its licence: "CC BY 4.0" or "CC BY-NC 4.0 (non-commercial)", linked to the Creative Commons page. A record whose licence needs a notice also says "Contains ORCA data", linking to the notice. A licence identifier the page has no words for shows nothing. The network page states the licence of its solve.
- The notice text comes from the response's `license_notices` and is shown once per page, collapsed, under the page content, however many records point at it. A group of records with identical values lists each member's licence in its table. `license` and `license_notices` are read as optional on every scientific read, so the calculation, geometry and conformer pages pick them up when the API sends them.
- The sentence under "Energies" on the network page is built from the zero and correction the solve's energy rows declare, in the same words as the energy diagram's axis, and says the energies use more than one convention when they mix. "Carries an energy for N of M states" no longer says "relative electronic-only".
- A sideways-scrolling table is a labelled, keyboard-focusable region while it overflows. Every table scroller now goes through one shared component.
- The review queue names a species entry by its canonical SMILES, never its formula, and says "SMILES not available" when the API sends none. A transition-state subject is headed "Transition state". No migration and no new environment variable.

## Species browse leaves out entries with no data (Unreleased)

- `GET /api/v1/scientific/species/browse` no longer lists a species entry that holds no calculation, conformer group, thermo, statmech or transport record of any tier. Being named by a reaction or network is not data. A species whose entries are all of this kind drops out of the list; one with other entries lists only those. `include_without_data=true` lists them in `records`, in the normal order, with `availability` all false and `calculation_count` 0.
- `request.without_data` is on every browse response, under both profiles: `{"not_shown": N, "include_with": "include_without_data=true", "counted": "entries"}`. `N` counts the entries that pass every other filter and the review statuses the read shows, so it is what the switch adds, and it is the same with or without the switch. The switch is part of a cursor's signature: a cursor from one state is refused (422 `cursor_query_mismatch`) in the other.
- Lookup by identifier (`/species/search`) is unchanged and still returns these entries. An entry whose only data is a reference-tier record is counted by `request.reference_tier`, not here. `tckdb-client` 0.256.0 takes `include_without_data`. No migration and no new environment variable.

## Web UI: network energy levels below the network map (Unreleased)

- The network page draws an "Energy levels" diagram under the network map: each state is a bar at its deposited energy, and a channel's transition state is a short bar, at the source energy plus the forward barrier, only where a barrier is deposited. The map, the k(T,P) heat map and the tables are unchanged.
- Left to right position comes from which states the barriers connect and carries no meaning; the caption says so. A state with no deposited energy is named by its SMILES label in the caption and is not drawn. A state with an energy and no barrier sits in its own group. Neighbouring states are spaced further apart where that keeps one connector from crossing another or passing through a state, and where no spacing does, the caption says some connectors cross.
- The axis states the energy zero and correction the deposit declares, in words, and a solve whose state energies mix scales is not drawn. A barrier is left off, with the reason, when it is on another scale, when its forward and reverse sides disagree by more than 0.05 kJ/mol, or when its channel or an end state is missing.
- Bars link to the same states-table and channels-table rows as the map, can be focused with the keyboard, and the figure is named by its caption and described by the two tables. The diagram scrolls inside its own box on a narrow screen. It draws what the page already reads and makes no request.

## Web UI names molecules by SMILES and says when an entry holds no data (Unreleased)

- A molecule is named by its canonical SMILES in page titles, headings, breadcrumbs, browse rows, search results, reaction equations and schemes, record maps and the home example. The Hill formula appears only as a labelled "Formula" field on the molecule page; the browse "Formula" filter is unchanged. Long SMILES wrap instead of scrolling the page sideways.
- A species entry that holds no shapes, records or calculations shows one notice at the top, "No data has been deposited for this molecule.", with the reaction entries that name it linked, and the empty "No ... recorded" lines are left out. An entry that holds only reference records is not called empty.
- The species and van der Waals browse pages show "N entries with no data not shown" with a Show / Hide button. Show requests `include_without_data=true`, returns to the first page and keeps the switch in the page URL. Nothing shows when the count is 0.
- No migration and no new environment variable. Frontend only.

## Backend: per-record license, ORCA-derived data is CC-BY-NC-4.0 (Unreleased)

- A record is ORCA-derived when any calculation in the evidence it cites ran in ORCA, followed through cited statmech, transition states, and a network product's solve. It is worked out on read from stored software provenance and never stored.
- Every thermo, kinetics, statmech, transport, network solve and network kinetics record in a scientific read carries `license: {identifier, notice_key, derived_from_programs}`; the response carries `license_notices` (`{notice_key: text}`, or `null` when no record cites one). An ORCA-derived record reads `CC-BY-NC-4.0` with the ORCA notice; every other record reads `CC-BY-4.0`.
- A dataset release (manifest format 3) states the license on each record line, carries the notice once and counts records per license. A `CC-BY-4.0` rights attestation also covers `CC-BY-NC-4.0`. Releases cut under manifest format 2 still verify.
- The NDJSON export (format 4), ML export (format 4), CHEMKIN and Cantera files, and the network export-selected response state each record's license and carry the notice (a comment block in the text formats).
- `LICENSE-DATA` states that raw program output is outside the data license and describes ORCA-derived records. tckdb-schemas 0.207.4 documents the attestation rule.

## Web UI: reference records behind a Show toggle (Unreleased)

- Each product section (entry thermo, statmech and transport; reaction kinetics; network solves and fits) and the species and reaction browse pages show "N reference records not shown" (or "entries") with a Show / Hide button. Show loads the reference list with `include_reference=true` into a separate block, "Reported values (not TCKDB scientific record)" ("Reported-only entries" on browse), paged on its own `reference_offset` / `reference_limit`.
- Reference items carry a Reference tag, a fixed-label "Reported as" and the evidence basis, and never a review or trust badge. They are never listed, charted or numbered with the scientific records, and the compare pages never request them.
- The open state of a section is kept in the URL as `?reference=<section>`.
- No migration and no new environment variable. Frontend only.

## Reference-tier records are listed apart under include_reference (Unreleased)

- With `include_reference=true`, every scientific list of product records (entry and search lists of thermo, statmech, transport, kinetics, network solves and network kinetics, the analytics reads, and a paper's records) returns a second list, `reference_records`, with its own `reference_pagination`. It is never merged into `records`, never ranked with it, and pages by `reference_offset`, `reference_limit` and `reference_cursor` (a cursor belongs to its own list). The paging parameters are refused (422 `reference_paging_requires_include_reference`) without the switch. Each item is the route's record plus `tier`, `reported_as` (the record's stored origin label) and `evidence_basis` (the stored basis; `none` for a record with no review row). Reads of the stored basis are therefore no longer limited to submissions.
- A species or reaction entry that owns product records, none of them calculation-backed, and has no calculation or transition state of its own, leaves default browse and search, and so does a species left with no other entry. `request.reference_tier` counts these entries (`counted: entries`) and `reference_entries` lists them under the switch. A read that names an entry by ref is not walled.
- A lookup of thermo, kinetics, reaction-kinetics, statmech or transport states the reference count in its `reference_tier` and in the `*_none` detail, and returns `reference_results` apart under the switch. A legacy envelope list (`/thermo`, `/kinetics`, `/statmech`, `/transport`) adds `reference_tier`, `reference_items` and `reference_pagination`. A legacy list that is a bare array reports the count in `X-TCKDB-Reference-Not-Shown` and refuses the switch (422 `include_reference_needs_scientific_route`, with the scientific route in `context`).
- The network detail and search reads count the solves they leave out; the composed reaction and network reads accept the switch and carry the count only. A reference item carries no assessments, and its pointers to other reference records are shown; pointers from `records` to reference records stay withheld. `tckdb-schemas` 0.207.3 and `tckdb-client` 0.255.0. No migration and no new environment variable.

## Reads leave out records that are not calculation-backed, and say how many (Unreleased)

- Every scientific, lookup and legacy read accepts `include_reference` (default false). A thermo, kinetics, statmech, transport, network solve or network kinetics record whose stored evidence basis is not calculation-backed, or that has no review row, is left out of `records` in both profiles. The `request` echo carries `reference_tier` with `not_shown`, `include_with` and `counted`, zero included.
- A detail read of such a record by ref is 404 `record_is_reference_tier`; with `include_reference=true` it is served under `reference_record`. Pointers from a shown record to such a record are withheld under both profiles. A product record that reaches a response through a route that did not filter it is a 500, not a leak.
- The separate list of these records, selections, exports and releases are unchanged and not yet walled. A standalone `GET /transport/{id}` of such a record is a 404. A legacy detail read of an id that names no record stays `resource_not_found` under both profiles, and under `curated` a withheld record answers the same generic 404.
- A fit evaluated with `include_reference=true` that is reference tier is marked with the `X-TCKDB-Record-Tier: reference` header, since the evaluate body has no place for a tier field.
- New refusal code `record_is_reference_tier` (404). `tckdb-schemas` 0.207.2 and `tckdb-client` 0.254.0. No migration and no new environment variable. The pins of the `computed_kinetics` (v2) and `computed_transition_state` (v3) rubrics moved without a version bump: no check or grade changes.

## A rate-limited browser request can read its 429 (Unreleased)

- CORS now wraps the rate limiter: a 429 carries the CORS headers and exposes `Retry-After`, and a CORS preflight is answered without spending a rate-limit budget.
- The cost test for a record of many large distinct geometries counts operations instead of timing them.
- API messages, route descriptions and glossary terms say "immutable" instead of "frozen" for releases, manifests and approved-calculation artifacts. The codes `manifest_already_frozen`, `manifest_not_frozen` and `release_not_frozen` are unchanged.
- No migration and no new environment variable.

## A dative acceptor whose hydrogens change is refused, and the donor advice reads (Unreleased)

- New refusal code `species_smiles_dative_acceptor_hydrogens` (422): a SMILES whose dative bond has an unbracketed acceptor with a different hydrogen count than it has without the bond is refused in a deposited species, entry or transition-state SMILES. SMILES TCKDB stored are never re-checked. `N->B` reads as `H3N->BH2`, not ammonia borane. The message points at a charge-separated spelling (`[NH3+][BH3-]`) or, where the acceptor really has the count shown, a bracketed acceptor; `context` holds `acceptor_element`, `acceptor_hydrogens` and `acceptor_hydrogens_without_dative`. A dative `N->O` is unchanged: it is stored as the charge-separated N-oxide. A bracketed acceptor (`N->[BH2]`) is accepted; RDKit stores it as `B<-N`, which a depositor writing it is refused for, like `N->B`.
- `species_smiles_hydrogen_dative_donor` still refuses a hydrogen donating a dative bond; its message now advises leaving that contact out of the SMILES, since a hydrogen cannot be written with a second single bond.
- `tckdb-schemas` 0.207.1 and `tckdb-client` 0.253.0 (`RejectionCode.SPECIES_SMILES_DATIVE_ACCEPTOR_HYDROGENS`). No migration and no new environment variable.

## The backup unit dumps as the database administrator (Unreleased)

- `examples/deployment/systemd/tckdb-backup.service` loads `/opt/tckdb/.env.db-admin` and runs `pg_dump` as its `DB_ADMIN_USER`, as `tckdb_backup.sh` does, so the nightly dump does not depend on the runtime role's grants. The dump is unchanged in content.
- The backend test fixtures migrate with the running interpreter (`python -m alembic`) instead of `conda run -n tckdb_env`, so the suite runs in an environment of any name; a test fails if a subprocess names that environment.
- No migration and no new environment variable.

## Web UI: no sideways scroll at 320 px, valid lists and graph, plain review wording (Unreleased)

- Web UI: pages no longer scroll sideways in a 320 px window that has a scrollbar. The body no longer forces a 320 px minimum width.
- Web UI: the level-of-theory notes inside key/value lists are definition-list items, the produced and used-by links are 24 px tall, and the calculation dependency graph is a labelled group rather than an image, so its links are reachable by assistive technology. None of these change what the page shows.
- Web UI: the record review page reads `?status=` from its address (`all` or any review status) and keeps it up to date when the filter changes.
- Web UI: the record review page says approving makes a record immutable, instead of "freezes".
- No migration and no new environment variable.

## A thermo record's two formation enthalpies are compared (Unreleased)

- New advisory check `formation_0k_298k_consistency`: when a thermo record stores both `h298_kj_mol` and `enthalpy_formation_0k_kj_mol`, it compares them through the thermal enthalpy increment of the species and of its elements, and records the residual against a 1 kJ/mol tolerance.
- The species increment is a rigid-rotor harmonic-oscillator sum from the cited statmech record and the modes of its one frequency calculation, with no zero-point term. Element increments are the CODATA 1989 key values for the reference states, held in one table. The thermal sum follows the statmech's declared scale application when it states one.
- It runs on request (`--check formation-0k-298k`) and whenever a thermo deposit is stored. A record it cannot judge says why (no statmech, a statmech that is not plain rigid-rotor harmonic-oscillator, no frequency calculation, an element outside the table, an undeclared enthalpy reference, a non-gas phase) and has no residual.
- It never writes either enthalpy and never fills one from the other. New rubric `formation_0k_298k_consistency` at version 1; scientific check register entry 100. No migration and no wire change.

## A GET refuses a query key it does not declare (Unreleased)

- Every `GET` under `/api/v1` answers 422 `unknown_query_parameter`, naming the keys, when the query string holds a key the operation does not declare. Before, a misspelt or removed filter (`has_resutl=true`) was dropped and the unfiltered records came back with a 200. The check covers calculation search, artifact search, `GET /calculations` and the rest of the read surface; `/health`, `/readyz` and `/status` stay lenient.
- Keys that every operation declares stay accepted: `profile` and `release` on the scientific, lookup and legacy routers, `skip` and `limit` on paged lists, `include_rejected` and `include_deprecated` on the legacy lists. `collapse`, `selection_policy`, `check_inputs` and the renamed `temperature_min`, `temperature_max` and `direction` keep their own codes (`browse_parameter_removed`, `check_inputs_not_supported`, `parameter_renamed`).
- `POST /scientific/calculations/search` and `POST /scientific/artifacts/search` refuse an unknown body field (`extra_forbidden`), as the statmech search does. A query string on either POST still answers `post_search_fields_must_be_in_body`.
- The 422 of each such operation says so in the OpenAPI document. `tckdb-client` and `tckdb-mcp` send only declared keys (pinned by a test each); `search_calculations(**filters)` and `search_artifacts(**filters)` pass a misspelt filter through, and the backend now refuses it.
- No migration and no new environment variable. No package version changes.

## One artifact may be 64 MiB, and reproducibility routes take a public ref (Unreleased)

- The per-artifact cap is 64 MiB (was 50 MiB). An artifact is sent base64-encoded inside JSON, so one cap-sized artifact is 89,478,488 characters, which fits the 100 MB upload-route body limit with room for the JSON around it. `/uploads/thermoml` follows the same cap; the reproducibility rubric still verifies at most 50 MiB of output per record.
- `GET /curation/reproducibility-assessments/{record_type}/{record_handle}/latest` and `POST .../evaluate` take the record's public ref or its row id (`record_type=applied_energy_correction` has no ref and takes the row id). A wrong-kind ref is 422 `handle_type_mismatch`, an unknown one 404 `handle_not_found`. The response carries `record_ref` and, unless `ALLOW_PUBLIC_INTERNAL_IDS` is set, omits `id`, `record_id`, `assessor_user_id`, `source_submission_id` and every `*_id` key that holds a value inside the stored context and evidence (a null id stays, since the absence is the finding); `calculation_evidence` is keyed by each calculation's public ref. A merged-away species, species entry or reaction is assessed as its survivor, and `record_ref` names it.
- `tckdb-client` 0.252.0, `tckdb-schemas` 0.207.0. No migration and no new environment variable.

## Readers no longer assume a thermo record declares its enthalpy reference (Unreleased)

- The check of a rate and its reverse against thermo (D3) is skipped, with `enthalpy_reference_unrecorded` or `enthalpy_reference_mixed`, when the participants' thermo records do not all declare one shared `enthalpy_reference_kind`. A comparison is made only when they do. The check's rubric version is now 2, so a result stored under version 1 reads as stale. A participant with no NASA fit still reports `missing_nasa_thermo` first.
- `GET /scientific/analytics/thermo` returns `enthalpy_reference_kind` and `thermodynamic_target_kind` with `h298_kj_mol`, null when the record declares none. An `h298_min_kj_mol` or `h298_max_kj_mol` range matches only records that declare `formation_298k`; a record with no declared reference is left out of a range-filtered result and still listed without one.
- `GET /lookup/thermo` summaries that include `h298_kj_mol` also include `enthalpy_reference_kind` and `thermodynamic_target_kind`, null when the record declares none.
- No migration and no new environment variable. `tckdb-client` 0.251.0 (`ThermoAnalyticsRecord`); the `tckdb-schemas` window is unchanged.

## Uploaded artifacts are stored zstd-compressed (Unreleased)

- Each artifact an upload deposits is stored raw first, then compressed to zstd level 19 by the upload worker (the inline worker thread or the worker service); no request compresses. Small logs shrink about 3x and large ORCA logs 10x to 19x. The SHA-256 of the raw bytes stays the identity: `calculation_artifact.uri`, `sha256` and `bytes`, deduplication, the upload limits and every stored digest are unchanged. The compressed object is `aa/<sha256>.zst`; the raw object is deleted once every row of that digest points at the compressed one.
- Every reader (download, parameter and geometry extraction, version fill, the reproducibility rubric, archive export, the integrity sweep, the object-store copy tool) decompresses first, and the integrity check hashes the decompressed bytes. A reader that finds the object under the other encoding's key, because a conversion switched the row after it was read, reads that one. A compressed object that does not decompress, or decompresses to another digest or length, is an `artifact_integrity_failed` finding like a damaged raw one.
- `/status` and the storage headroom count stored (compressed) bytes in `ledger_bytes`; the new `ledger_raw_bytes` is the uncompressed size.
- New `backend/scripts/ops/compress_stored_artifacts.py` converts existing objects (dry run by default, `--apply`, `--limit`, `--sha256`, `--to-raw`; `--apply` on a database not named `tckdb_test*` needs `--i-know-this-is-deployed`); see `backend/docs/deployment/migrations.md`.
- Schema and migration: new revision `a3f7c1e9b5d2` adds `calculation_artifact.storage_encoding` (`identity` or `zstd`, default `identity`) and `stored_bytes`, and the table `artifact_compression_queue` (a failed attempt backs a digest off; a digest whose raw object is corrupt or missing is recorded once and leaves the queue); it narrows the accepted-science guard on `calculation_artifact` so the two storage columns can change on an accepted calculation. Its downgrade refuses while a row is stored compressed; run `compress_stored_artifacts.py --to-raw --apply --i-know-this-is-deployed` first. New dependency `zstandard`. No new environment variable. No `tckdb-schemas` or `tckdb-client` change.

## A network upload accepts a table of k(T,P) and TCKDB measures each fit against it (Unreleased)

- A pressure-dependent network upload accepts a tabulated representation: a `channel_kinetics` entry with `model_kind: tabulated`, a `tabulated.points` list of `temperature_k` (K), `pressure_bar` (bar) and `rate_value`, and `rate_units`. A table alone is accepted, with or without a determination. It is refused only when malformed or contradictory: a temperature, pressure or rate that is not finite and above zero (`network_table_point_not_positive_finite`), a repeated temperature and pressure (`network_table_point_duplicate`), a point outside the range the table states itself (`network_table_point_outside_stated_range`), no `rate_units` (`network_table_rate_units_missing`), rate units of another order than the channel's source state (`network_table_rate_units_contradict_order`), axis units other than bar and kelvin (`network_table_axis_units_not_bar_kelvin`) or `fit_origin: refit` (`network_table_origin_refit`).
- When a determination holds a table and fits, TCKDB measures each Chebyshev or PLOG fit against the table at the table points inside the fit's stated range (a PLOG fit also only between its own pressures, and only when it states `tmin_k` and `tmax_k`), and only when both the fit and the table are `complete` representations and stores the maximum and root mean square of `|log10(k_fit / k_table)|`, the maximum of `|k_fit / k_table - 1|`, the points used and the points outside the range. Rates are compared in common units. `GET /scientific/network-kinetics/{ref}` returns it as `fit_errors`, marked `computed_by_tckdb`.
- New warning `network_fit_error_not_computed` (entry 99 of the scientific check register) when a fit has fewer than 6 table points inside its range, cannot be evaluated there, states axes other than bar and kelvin, has rate units that cannot be matched to the table's, is a PLOG fit with no stated temperature range, or is not a `complete` representation (as the table must be). A table and a fit with no determination declared are not compared. Nothing is refused. New warning `network_fit_error_disagrees_with_stated` when a fit error stated in `solve.validation` (`representation_validation` with `max_log10_error`, `rms_log10_error` or `max_relative_error`) differs by more than 0.05 (in log10 units, a relative error as `log10(1 + e)`) from the computed error of every fit of its channels; the stated value is kept as stated.
- `POST /scientific/networks/{ref}/kinetics/evaluate` evaluates fits only; a table is data and is left out.
- Schema: new revision `f7b3d1a8c2e5` adds `network_kinetics_fit_error` with the accepted-science guard. No new environment variable. `tckdb-schemas` 0.205.0 and `tckdb-client` 0.249.0.

## A one-electron Hartree-Fock energy may state no RI approximation (Unreleased)

- A kinetics record's declared correlated energy level accepts a one-electron participant's Hartree-Fock energy that states no RI approximation (or `none`), no auxiliary basis or no CABS basis where the declared level states them: the energy was computed with exact integrals. One way only: an energy that states an RI approximation the declared level does not, or a different one, is still refused with `kinetics_energy_level_contradiction`. `/uploads/kinetics` prefers the exact-integral single point when an atom has both.
- New warning `one_electron_hf_ri_approximation` (entry 97 of the scientific check register) when the accepted energy states the same Coulomb-fitting approximation as the declared level (`rij`, `rijonx` or `rijcosx`); fitting Coulomb without a matching exchange fit leaves a spurious self-interaction for one electron. `rijk` fits both with one basis and is not warned. The warning is added on `/uploads/computed-reaction`, `/uploads/kinetics`, bundle import and the jobs.
- Schema and migration: none. No new environment variable. `tckdb-schemas` 0.204.0 and `tckdb-client` 0.248.0 (its window).

## Whole-submission approval needs the flagged records and a fixed sample checked (Unreleased)

- `POST /submissions/{id}/approve` is refused with `submission_review_incomplete` (409) while a required record is unchecked. A submission of fewer than 20 reviewable records (its distinct linked records other than artifacts) requires every record checked. From 20 records it requires every flagged record (the review queue's `flagged`) and a sample of the unflagged ones: `min(U, max(5, ceil(sqrt(U))))` of the `U` unflagged records, the first by sha256 of the submission ref, record type and record key. The same submission always requires the same sample. The refusal names the unchecked records by public ref and reason; it comes after `submission_approval_blocked` and `submission_has_no_approvable_record`.
- `POST /record-reviews/{record_type}/{record_id}/check` (curator or admin) appends a `checked` event to the record's review history. It changes no status, approves nothing and counts for that record alone. A curator who deposited the record is refused with `record_self_check` (403).
- `GET /submissions/{id}/approval-sample` (curator or admin) lists the required records with the reason (`full_review`, `flagged` or `sampled`) and whether each is checked; after an approval it returns the stored sample.
- An approval stores the rule, its counts, the seed (the submission ref) and each required record with who checked it and when, in the append-only tables `submission_approval_sample` and `submission_approval_sample_record`.
- Schema: new revision `e4a9c2d7b185` adds the review event kind `checked` and the two tables. The rubric pins of `computed_kinetics` and `computed_transition_state` are re-pinned without a version bump: the event kind enum is part of their fingerprint and no verdict changes. `tckdb-schemas` 0.203.0 and `tckdb-client` 0.247.0 (its window).

## A computed value is compared with the other stored values of its entry (Unreleased)

- Added: a deposit and an evidence recheck compare a computed formation enthalpy at 298.15 K with the median of the other calculation-backed values of its species entry, and a computed rate coefficient with the median of ln k of the other calculation-backed rates of its reaction entry. Only values with the same stated enthalpy reference and thermodynamic target are compared, and rates only at the same pressure, direction and reaction order. The enthalpy tolerance follows the method groups of the values compared (4, 8, 13, 20 or 25 kJ/mol); a rate is flagged beyond a factor of max(3, exp(8000 / RT)). The check stores every difference, the tolerance used and the groups, and only reports a finding; it never ranks, hides, selects or changes a value. The queue shows the result in `scientific_checks` with the difference and the correction scheme refs of each value, and the record is `flagged`. Entries 95 and 96 of the scientific check register; no migration and no change to the wire contract.

## A thermo record may omit its target or enthalpy reference (Unreleased)

- Breaking: a thermo record that states no `thermodynamic_target`, or carries enthalpy values with no `enthalpy_reference_kind`, is accepted on every upload route (`/uploads/thermo`, `/uploads/computed-species`, `/uploads/computed-reaction`, their jobs, and bundle dry run and submit). It is stored with the column empty and reports the warning `thermo_target_not_stated` or `thermo_enthalpy_reference_not_stated`; the record carries the gap of the same name, so approval is refused with `evidence_gaps_open` until the field is stated, and a mechanism export leaves it out. The refusal codes `thermo_target_required` and `enthalpy_declaration_absent` are removed. A contradictory declaration is still refused.
- Schema: revision `88017c6f1bfb` drops `trg_guard_thermo_enthalpy_reference` and its function; no data changes. `tckdb-schemas` 0.202.0 and `tckdb-client` 0.246.0 (its window).

## Rotor facts count only deposited scans (Unreleased)

- `RotorFacts.rotor_scans` counts the succeeded rotor scans the deposit carries for the species; failed or skipped scans do not count, and `delocalised_scans` counts within those. A producer's stated target then follows from what TCKDB holds. `tckdb-schemas` 0.200.0 and `tckdb-client` 0.244.0 (its window).

## A mechanism export holds only equilibrium-ensemble thermo with a stated enthalpy reference (Unreleased)

- `POST /export/chemkin` and `POST /export/cantera` leave out a thermo record whose target is `single_conformer` or not stated, or that states no enthalpy reference, before the one-record-per-species choice. A species with an ensemble record beside one of those is written from the ensemble record without `thermo_refs`; a request that names a left-out record is not refused as unmatched. Each left-out record is a `thermo` gap that adds `thermo_ref` and a `reason_code`: `thermo_single_conformer_not_exported`, `thermo_target_not_stated` or `thermo_enthalpy_reference_not_stated` (the target code first when a record lacks both). A species left with none is written as a species with no thermo record, with its `thermo_nasa` gap.
- A request whose species all lose their thermo this way is refused with `export_no_species_entry`. A species with an exportable record below the floor is counted under `species_with_thermo_below_floor`, and the refusal names `min_review_status`. The rest are counted under `species_with_thermo_not_exportable`. The files of a record that states the ensemble target and the formation reference are unchanged. The gap keys are additive; no schema, migration or package version changes.

## The review queue shows warnings and check results, flagged first (Unreleased)

- Each review queue record carries its current deposit warnings (code, field and TCKDB's sentence, never the depositor's text), the latest result of each single-record scientific check that applies to it, and `flagged`. `GET /record-reviews/queue?order=flagged_first` lists subjects with a flagged record first; a record is flagged by a current warning, a check finding or a named evidence gap. The default order is unchanged.
- The wide basin, isotope identity and Gibbs point identity checks run when a deposit is stored and when an evidence recheck runs. A check that fails is stored as `not_run` with a code and never fails the deposit; a run on unchanged inputs stores nothing.
- Schema: new `record_machine_review.check_outcome` and `check_code` columns (revision `d7a1c5e9b3f4`); the queue reads the stored outcome. `tckdb-schemas` 0.201.0 and `tckdb-client` 0.245.0 (its window).

## Approval refuses a record with a named evidence gap (Unreleased)

- A statmech, thermo, kinetics, transport or network solve record has a list of named gaps beside its evidence basis, derived from its stored columns and child rows. The first two are `thermo_target_not_stated` (no thermodynamic target) and `thermo_enthalpy_reference_not_stated` (enthalpy values and no enthalpy reference). A record with a gap is not approved: `PATCH /record-reviews` returns `evidence_gaps_open` (409), `POST /submissions/{id}/approve` leaves it as it is and lists it in `skipped_records` with reason `evidence_gaps_open`, and a release refuses it with `record_has_evidence_gaps` (422).
- Gaps are read on `RecordReviewRead`, the review queue records and the review badge as `evidence_gaps` (code, field, message); a submission's skipped, blocking, awaiting and linked records carry the codes.
- The evidence basis no longer counts a composite with an input slot missing as logged, an SP link with no stored energy as an energy source, or a conformer ensemble as covered when only one basin has an energy.
- `backend/scripts/ops/approval_gaps_preflight.py` counts, per record type, the approved records that now carry a gap or a lower basis. Read-only; no approval is revoked.
- Schema: new `record_review.evidence_gaps` column and two checks (revision `c4e8a1d6b3f7`). `tckdb-schemas` 0.199.0 and `tckdb-client` 0.243.0 (its window).

## The thermo target rule is importable by producers (Unreleased)

- The rule that decides a species' thermodynamic target from its structure moves from `backend/scripts/arc_ingestion/thermo_target.py` and `app.chemistry.resonance` into `tckdb_schemas.chemistry`, behind the extra `tckdb-schemas[chem]`, so the ARC adapter and the in-tree ARC builder both run the package's rule when ARC's output lacks rotor facts. The in-tree builder reports no delocalised scans, so for a radical such as allyl with unused scans it states the producer-facts answer, `single_conformer`, where an adapter that reports them gets the structure's `equilibrium_ensemble`. `structural_rotor_count`, `resonance_forms` and the canonical atom order they read have one copy there; the backend imports them. `thermo_target_from_structure(mol_or_smiles, *, rotor_facts=None)` states the four-branch rule and which source decided it (`producer_facts` or `structure`). `RotorFacts(rotors_used, rotor_scans, delocalised_scans=0)` carries the producer's counts; scans on a delocalised bond (the CH2 torsions of allyl) leave the second branch to the structure. No rotor count changes.
- One behaviour change: a torsion the statmech treats as `hindered_rotor_dos` now counts as a rotor the statmech used, so a species with one such torsion states `equilibrium_ensemble` where it stated `single_conformer`. `hindered_rotor`, `free_rotor` and `hindered_rotor_dos` count; `rigid_top` and a torsion with no treatment do not. No recorded payload carries `hindered_rotor_dos`, so no recorded target changes.
- The base package still imports without RDKit; `tckdb_schemas.chemistry` without it raises an ImportError naming the extra. `tckdb-backend` requires `tckdb-schemas>=0.198.0`.
- No schema or migration change. `tckdb-schemas` 0.198.0 and `tckdb-client` 0.242.0 (its window).

## A deferred conformer merge into a wide basin is warned when it completes (Unreleased)

- When a bridging conformer deposit's merge is owed because an approved record points at the younger basin, the deposit sees two narrow basins and carries no `conformer_basin_wide` warning. The owner-role reassignment that completes the merge now stores that warning for every optimised structure of that deposit that now sits in the group the merge completed, when that basin is not a clique (a structure of the same deposit in another group was warned when it was deposited, or the merge never touched it, and gets nothing), on the structure and on the submission that created it, with the code, message and context a merge made at deposit time gives. Its field is the bare `geometry` when the structure holds no warning from its deposit: a stored structure does not keep the payload key of the conformer it came from, so a path such as `conformers['d'].geometry` cannot be rebuilt. A structure of that deposit that already holds the warning from when it joined a wide basin keeps its payload path: the repair stores a row with the same field and the merged basin's structure count and spread, and retires the deposit's row (`superseded_by_recheck`), so every structure of the deposit in the group states the same numbers; a row that already states them is left alone. A structure of another deposit in the same group keeps its own numbers. A basin that is a clique, and a structure that defines no basin, earn none; running it again adds no second row.
- A test pins that `POST /uploads/computed-reaction` returns and stores `conformer_basin_wide` for a species whose conformers land in a wide basin.
- No schema or migration change. `tckdb-schemas` 0.197.0 (the producer contract note) and `tckdb-client` 0.241.0 (its window).

## The in-tree thermo target rule reads resonance forms (Unreleased)

- The rule in `backend/scripts/arc_ingestion/thermo_target.py` (the ARC builder, the SDF bundle script and the recorded-payload fill script) counts a single bond as a rotor unless an unpaired electron or a net ionic charge is delocalised across it, using `resonance_forms` (now `tckdb_schemas.chemistry.resonance_forms`). `C=C[CH]C=C` and `[CH2]C=CC=C` both give no rotor, a radical centre next to C=O or C=N (vinoxy `[CH2]C=O`) is not rotatable, and an allyl cation or an enolate is read the same way. A radical or an ion reads every resonance form with the fewest formal charges that leaves a zwitterion's own anion-cation pairs where one form puts them, so a remote radical or ion no longer removes a rotor from a conjugated zwitterion beside it (`CCCCC=CC=[O+][O-]` and `[CH2]CCCC=CC=[O+][O-]` both give 5; a quaternary ammonium on the same chain gives 7, not 6).
- An ylide or 1,3-dipole bond, a cation bonded to an anion in a form with the fewest charges, is not a rotor (the N-CH2 of the azomethine ylide `C=[N+](C)[CH2-]` gives 1, a pyridinium methylide 0, a carbonyl ylide `CC=[O+][CH-]C` 2, diazoacetone 2); the radical and ion branch applies it to a zwitterion's own pairs too, so a remote radical or ammonium leaves a ylide's count alone.
- Conjugation in a neutral closed-shell molecule never removes a rotor, drawn neutral (butadiene, an amide) or with charges (a Criegee intermediate, a nitro group). It is read from one form, the one written or the neutral form when it is written with charges and one exists, so formamide is one rotor as `NC=O` or `[NH2+]=C[O-]`. The one count that moves: methyl vinyl ketone oxide `C=CC(C)=[O+][O-]` was 1 (the vinyl-C bond was double in another charge-separated form) and is now 2; acetaldehyde oxide, nitromethane, nitrobenzene and every other recorded row keep their counts.
- A molecule too large to enumerate is read as written, with a narrower guard for a radical or an ion: a bond from a radical centre, an anion or a carbon cation to an atom of a double bond or an aromatic ring is not a rotor. There the answer can depend on the drawing (a capped radical with a formamide group counts one rotor more drawn neutral than drawn as a zwitterion).
- This is narrower than ARC, which scans a bond that is single in any form (both CH2 torsions of allyl); here a bond that is delocalised is not a rotor.

## Output logs of a network deposit are read (Unreleased)

- `POST /api/v1/uploads/networks/pdep` runs the readers of every other upload route over the output logs attached to its calculations: settings, single-point energy check, charge and multiplicity, program version, level-of-theory check, starting geometry and Hessian. Their warnings (`sp_energy_payload_log_mismatch`, `software_release_version_filled_from_artifact` and the rest) come back with the upload and are stored on the calculation.
- A calculation whose logs are stored but not read in full carries one `output_log_not_fully_read` warning on this route too, with the same code, message and context as elsewhere. The field is `calculations['<key>'].artifacts`.
- Arkane's own `output.py` and `arkane.log` cannot be attached to a calculation: `.py` is not an allowed filename for any artifact kind, and `arkane.log` as an output log is refused with 422 `output_log_signature_unrecognized`.
- A Hessian found in a network deposit's log is not stored: the route takes no input geometry for a calculation to bind it to. The warning is `hessian_not_stored_no_unique_input_geometry` with reason `route_takes_no_input_geometry`, and its message says so, where the other routes say how many input geometries the calculation has.
- Two calculations of a computed-species or computed-reaction upload that carry the same multi-job log each earn `output_log_job_not_bound`, where the first calculation alone did before. The second calculation's settings then read `not_stated`, not `assumed_default`, because its job was never bound either.
- On the computed-species, computed-reaction and network routes `output_log_job_not_bound` carries the calculation's own field, `calculations['<key>'].artifacts`, so the copies for different calculations can be told apart. The artifacts route keeps `artifacts`.
- On those routes every warning the settings reader adds (`reported_setting_differs_from_requested`, `input_deck_disagrees_with_output_log`, `parameter_disagrees_with_artifact`, `level_of_theory_disagrees_with_artifact` and the rest) is located under its calculation: `calculations['<key>'].artifacts`, `.parameters`, `.level_of_theory`, `.software_release`, where it said `artifacts`, `parameters`, `level_of_theory` or `software_release`. The artifacts route keeps the bare field.
- No schema or migration change. `tckdb-schemas` 0.196.0 (producer contract and the new reason token), `tckdb-client` 0.240.0 (window only).

## One level of theory for the spellings of an MRCI method (Unreleased)

- **Behaviour:** the spellings of one MRCI method are one level of theory (one `lot_hash`, one row per basis and other settings). Four methods: `mrci` (`MRCI`, `MRCISD`), `mrci+davidson` (`+Q`, `(Q)`, `+Q(Davidson)` or `+Davidson` after `MRCI` or `MRCISD`), `mrci-f12` and `mrci-f12+davidson` (the same four after `MRCI-F12`). Whitespace is not significant inside these names (`MRCI + Q`). The `method` is stored and shown as the first depositor wrote it. Pople spellings and any other name keep their own levels. The Molpro reader compares a declared method through the same key, so what it reads as one declared method and what the level hashes as one method is one list. The key groups spellings within the level-of-theory model; it does not say that ORCA's and Molpro's MRCI+Q are the same number (ORCA's is an uncontracted selected MRCI with a configurable Davidson variant, Molpro's is internally contracted), and the program stays on the calculation.
- **Schema and migration:** new revision `b8d4f2a6c1e3`, on `f1a7c3e9b5d4`, no schema change. It merges the levels already stored under more than one spelling of a method: the level that holds the group's hash is kept (the oldest when none does, and it takes the hash); the others stay as merged rows with their public refs, recorded in `level_of_theory_merge`; calculations, the energy level of thermo, statmech and kinetics records, energy correction schemes, frequency scale factors and composite scheme inputs move to the kept level. Accepted calculations, thermo, statmech and kinetics records move under a declared repair (one `accepted_science_repair` row per table). A level alone under another spelling takes the group's hash. A declared composite scheme that cites a merged or rehashed level is reunited with the scheme its re-derived hash names, by the pass the level-merge script uses. The upgrade stops, changing nothing and listing public refs, when a merged level is cited by a composite scheme's geometry or binding, when a moved scheme or scale factor would repeat one the kept level has, when the hash is held by another level, or when a scheme cannot be reunited. The downgrade raises once a level stored under any spelling other than the four method keys exists. No new environment variable.
- **Operators:** `backend/scripts/ops/mrci_level_merge_preflight.py` prints what the revision would merge and exits 2 on a stop; `backend/docs/deployment/migrations.md` describes it, including that the reproducibility assessment of a record whose level is merged or rehashed reads `stale` until it is evaluated again.
- `tckdb-schemas` 0.195.0 and `tckdb-client` 0.239.2.

## Rejected records no longer hold an identity record (Unreleased)

- **Behaviour:** when a submission is rejected (or a superseded submission is deprecated), an identity record it links (species entry, reaction entry, conformer group, ...) is kept only while something else uses it. A record that is not rejected holds the identity records it references, whichever submissions link it, including a rejected one; a rejected record holds nothing. Another submission's link holds the record unless that submission is rejected. Rejecting the second of two deposits that share a species entry now rejects the entry when the first deposit was rejected, instead of listing it in `skipped_records` for good.
- **Reopening:** `PATCH /record-reviews/{type}/{id}` moving a record to `under_review` or `approved`, from any status (`deprecated` included), is refused with 409 `identity_record_rejected` while an identity record it references is rejected; `deprecated` itself stays open. `context` carries `record_type`, `record_ref` and `identity_records` (each with `record_type` and `record_ref`); reopen those first, each on its own. Neither a reopening nor an approval reaches another record.
- **Schema and migration:** new revision `f1a7c3e9b5d4`, on `c9f3b7a1e5d2`: indexes `ix_thermo_species_entry_id`, `ix_statmech_species_entry_id`, `ix_transport_species_entry_id`, `ix_kinetics_reaction_entry_id` and `ix_reaction_entry_structure_participant_species_entry_id`, the columns the lookup filters. They are built with `CREATE INDEX CONCURRENTLY`, so the revision commits on its own and no write is blocked; a failed build is repaired by running the upgrade again. The downgrade drops them concurrently. No data change, no new environment variable. `tckdb_deploy.sh` also prints the live `alembic current` when a migration fails, since earlier revisions may already be applied.
- `tckdb-schemas` 0.194.0 and `tckdb-client` 0.239.1 carry the new refusal code.

## Release records state the seeded family, the depositor's text and the surface key (Unreleased)

- **Dataset release format 2.** In a release record, the reaction of a subject carries `reaction_family`, the seeded family the reaction entry resolved to (`null` when it names none), and `depositor_supplied`, `{reaction_family, reaction_family_source_note}`, the family text the depositor typed when that is not the seeded name (`null` otherwise). The raw depositor text is no longer written under `reaction_family`. The `subject` block of a network record carries `surface_key`.
- A release frozen under format 1 is refused by name, `unknown_manifest_schema`, wherever its manifest would have to be rendered: `verify_release` and any re-render; `GET /scientific/releases/{ref}/manifest` (409); the deposit builder (`release_not_verified`, and a problem under `verify --db`); and an archive restore, which names the release and the format and writes nothing. The routes that serve stored rows (detail, selections, artifact bytes) keep answering, and the stored bytes still hash to the digests recorded at publication. `live_divergence` reports the record artifacts as differing from the live corpus for a release with a reaction, transition-state or network subject; a release of thermo records alone keeps its record bytes. Cut the release again to publish format 2.
- `depositor_supplied` is left out only when the depositor's text equals the seeded name exactly; a difference of case or whitespace keeps it. The scientific reads call the seeded family `family`; the release record calls it `reaction_family`.
- No schema or migration change, no package version change.

## An entry between two entries of one species reads `same_species_different_entries` (Unreleased)

- Lookup and search no longer label an entry between two entries of one species (Z-but-2-ene to E-but-2-ene) `symmetric`. By species it reads `same_species_different_entries`; `symmetric` stays for sides that are the same species entries.
- `GET /api/v1/lookup/reaction`, `GET /api/v1/lookup/reaction-kinetics`, `GET` and `POST /api/v1/scientific/reactions/search` and `GET` and `POST /api/v1/scientific/kinetics/search` take `reactant_entry_refs` and `product_entry_refs` (species entry public refs). The search returns the entries that hold the named entries, filtered by `orientation` at entry level, and each reads `as_queried` or `opposite` by them; a named entry on both sides decides nothing, so the species are compared. A ref that names no entry gives an empty result.
- A ref whose species is not among the SMILES of its side, more refs than the side's SMILES hold (two entries of one species against one SMILES), or a ref on no side of the matched reaction, is refused: 422 `species_entry_ref_contradicts_query` with `context.reason` `species_not_among_the_side`, `more_refs_than_the_side_holds` or `not_on_the_reaction` (`tckdb-schemas` 0.193.0).
- Schema: none. `EntryOrientation` gains `same_species_different_entries`; clients that switch over `entry_orientation` or `orientation_vs_query` need the new value. `tckdb-client` 0.239.0.

## Approval needs calculations with output files (Unreleased)

- **Breaking for curators.** A statmech, thermo, kinetics, transport or network solve record can be approved only when it is backed by calculations with an output log for every required role. Any other is refused with 409 `reference_record_not_approvable`; it can still be rejected or deprecated. The record is checked again inside the approving request.
- `POST /submissions/{id}/approve` approves every linked record that can be approved, identity records included, closes the submission, and lists the product records it left out in `skipped_records` and on the `curator_approved` audit event. When nothing the submission links can be approved it answers 409 `submission_has_no_approvable_record` and writes nothing.
- The approve response carries `approved_record_count`, the number of records the call moved to `approved`. A submission whose approvable records were all approved already, such as one approved species entry and an unbacked thermo record, closes with 0.
- `GET /submissions/{id}`, `/mine` and `/for-review` carry `records_awaiting_approval_count`, the number of linked product records of an approved submission that are `not_reviewed` or `under_review`: those its approval left out and any reopened since. `GET /submissions/{id}` also lists them in `records_awaiting_approval` with their evidence basis and review status, and `GET /submissions/{id}/record-links` gives each link its `review_status` and `evidence_basis`. A record left out is approved on its own once it is backed.
- A refused approval keeps the evidence basis it derived, so a record whose stored basis was out of date leaves the queue of approvable records.
- A record of a superseded submission is deprecated only when a record of the same kind and subject in the superseding submission is approved, at the submission's approval or later on its own. While that record is left out as unbacked, the earlier record and the calculations it rests on keep their status, and its `skipped_records` entry names the approved records left in place in `superseded_record_refs`. When the replacement is approved later, the earlier record is deprecated with the calculations of its submission that its basis reads, unless another record that is not deprecated reads them.
- A record of a superseded submission that no record of the superseding submission replaces (no record of its type and subject) is deprecated by that submission's approval only when the approval skipped no product record. Otherwise it stays approved and is listed in `superseded_records_kept` on the approve response and on the `curator_approved` audit event; a curator deprecates it by hand once the replacement is complete.
- A calculation of a superseded submission whose review status does not allow `deprecated` (it is under review) is left as it is, on both paths: the approve response lists it in `calculations_left_in_place` and the `curator_approved` audit event carries the same list, and the review note of a record deprecated by a later approval names it.
- An approval locks the roots and the review rows of the record's supersession chain, of the records it replaces through submissions and of their calculations, before judging them, so two approvals on one chain cannot both stand. Every transaction that locks review rows (every status change, approvals, evidence basis rechecks, artifact uploads, merges, supersession, record deletion) takes the record roots and then the review rows in one order, by record type and id, and a submission approval locks the records it deprecates with the rest, so none of them deadlocks with another. A recheck finds the records it reads without locking them, locks them together, and finds them again; if more appeared in between, it starts over, and after three attempts the request answers 503 `database_unavailable` and writes nothing. The deposit's re-stamp of a review row that already exists takes the same locks first.
- A superseded record can be approved again while no record that supersedes it, by an edge or through a superseding submission, is approved (`superseded_record_not_approvable` otherwise). Approving a record deprecates the approved records it supersedes.
- A mechanism export that would hold no species because every thermo record is below the review floor says so: 422 `export_no_species_entry` names `min_review_status`, and `context` carries the floor and `species_with_thermo_below_floor`.
- The review queue leaves out records that cannot be approved, reports them as `reference_tier`, and lists them with `include_reference=true`.
- **Migration.** Revision `c9f3b7a1e5d2` stamps the evidence basis on every existing review row of those record types, returns each approved row that does not qualify to `not_reviewed` with a review event, and adds two CHECK constraints on `record_review`. Records without a review row are left alone. Run `python backend/scripts/check_evidence_basis.py --approval-preflight --list` before upgrading to see which rows will change, which withdrawn records superseded another, and which release selections name a withdrawn record. The downgrade drops the CHECKs and restores no approval. A published release selecting a record to be withdrawn stops the upgrade: withdraw the release, or attach the missing output files when the record's basis is `calculations` and its cited calculations are not approved (an approved calculation takes no new file). The stop message and the preflight list say, per record, how many of its cited calculations are approved.
- A record with no calculations, such as experimental or literature kinetics, a reported network solve or an imported CHEMKIN model, cannot be approved.
- An export or selection of such records states `min_review_status` below `approved`; at the approved floor it does not hold them.
- A change that would leave an approved record without calculations and output files for every required role is refused with 409 `approved_record_basis_lost` and writes nothing. Rejecting or deprecating a source calculation does not change a record's basis.

## The origin of PDep collision parameters is declared, not assumed (Unreleased)

- The pressure-dependent network ingestion script (`backend/scripts/pdep_ingestion`) takes `--transport-sources FILE`, a JSON object from species label to `scientific_origin`, optional `note` and optional `literature`. A species with a `collisionModel` and no entry gets no transport block and is not cited in `solve.transport_sources`; the coverage report names it. A label the run does not define is an error. Sigma and epsilon always come from the Arkane input.
- No schema, migration or package version change.

## Admins can delete a record that was never approved (Unreleased)

- **Behaviour:** `POST /api/v1/admin/record-deletions` deletes a record that was never approved by the same path as an approved one: the same owned rows, the same refusals (`record_deletion_cited`, `record_deletion_in_published_release`), the same audit row written first, one savepoint. The refusal `record_deletion_not_approved` is removed.
- **Behaviour:** `first_approved_at` of a deletion in `GET /admin/record-deletions` and `GET /admin/record-deletions/{public_ref}`, and of the `POST` response, is `null` for a record that was never approved.
- **Schema and migration:** new revision `f4b9d2e6a1c8`, ordered after `c4a8e1f7d2b6` and before `e8c4a2f6d1b7`: `record_deletion.first_approved_at` is nullable; the insert check requires it to equal the record's `record_review.first_approved_at`, value for value; a deferred constraint trigger refuses a commit while an audit row's record still exists. The accepted-science guards are unchanged. The downgrade stops, changing nothing, while an audit row has no approval date, and a recorded never-approved deletion keeps it from running. No new environment variable.
- **Operators:** `backend/scripts/ops/delete_scientific_record.py` deletes a record through the same service as the route (dry run by default, `--apply` to delete, `--i-know-this-is-deployed` on a database not named `tckdb_test*`), and prints the citing records on a refusal. A computed network solve that the `e8c4a2f6d1b7` preflight lists is removed with `alembic upgrade f4b9d2e6a1c8`, that script, then `alembic upgrade head`. `backend/docs/deployment/migrations.md` has the command sequence.
- `tckdb-schemas` 0.191.0, `tckdb-client` 0.237.0.

## Reaction reads agree on family and orientation (Unreleased)

- Breaking: `GET /lookup/reaction` returns `reaction_family` and `reaction_family_display` of a `reaction_entry` item only for one of TCKDB's families. Family text a depositor gave that is not one of them is under `depositor_supplied` (`reaction_family`, `reaction_family_source_note`), and no display name is derived from it.
- Reaction search and browse records, the reaction entry summary of `/scientific/reaction-entries/{ref}/full`, the reaction context of transition-state reads and the reaction of a kinetics search row carry the same `depositor_supplied`; `family` stays null for such an entry.
- Breaking: `GET /scientific/reactions/browse` with `orientation` `as_queried` or `opposite` and no side is refused with `orientation_requires_reaction_sides` (422, `context.orientation`). `orientation` defaults to `as_queried` only when a side is given, and the `request.filter.orientation` echo is null otherwise.
- `entry_orientation` is null on reaction search, reaction browse and kinetics search when the query names no side.
- A reaction participant of reaction search, reaction browse and kinetics search carries `species_ref`.
- A reaction participant of the review queue carries the entry facets (`species_entry_kind`, `electronic_state_kind`, `stereo_label`, `stereo_descriptor`, `stereo_resolution`, `isotope_key`, `electronic_state_label`, `term_symbol`).
- Web UI: "Rate of" is always written with `→`, consumed side first; "Reversible" alone says whether the record states it. The compare page groups rate records by direction as well as level and program, with records that state no direction in a group of their own, and draws one energy profile per level and program. Two rates that consume one species through different species entries say so where a difference is not formed.
- Web UI: a family a depositor stated that is not one of TCKDB's is shown as theirs on the reaction, reaction entry, transition-state, browse and search pages, never as "not recorded". Home reaction search rows show the version and family. The review queue shows a participant's Z or E label. The reaction page's side panel names the sides "Left side" and "Right side".
- `tckdb-schemas` 0.188.0, `tckdb-client` 0.233.0, `tckdb-mcp` 0.22.0.

## A reaction family name close to a listed one is refused (Unreleased)

- **Breaking for producers.** A `reaction_family` that is not in the list of reaction families (`GET /api/v1/scientific/meta/reaction-families`) but is close to a listed name is refused with `reaction_family_near_match` (422). The refusal is located at `reaction_family` (`loc` ends with it). `context.suggested_families` holds up to three listed names, best first; the name sent travels only under `context.depositor_supplied.reaction_family`. A name that matches a listed one after case, spaces, hyphens, underscores and full-width letters (NFKC) are ignored is listed.
- Closeness is the `difflib` ratio of the two names with those characters removed, at least 0.76. A name with no near match is depositor text and needs `reaction_family_source_note`.
- Suggestions put first a listed name whose words (abbreviations spelled out: `H` hydrogen, `R` radical, `Birad` biradical, `F`, `Br`, `Cl`, `Li` as the elements) include every word of the name sent, then order by ratio, then by name. `HO2 elimination` suggests `HO2_Elimination_from_PeroxyRadical` first; `radical recombination` suggests `R_Recombination` first. Which names are refused does not change.
- To state a family that is close to a listed one but is a different family, set `reaction_family_not_listed: true` beside `reaction_family_source_note`. The field is a strict boolean (`"yes"`, `"true"` and `1` are refused with 422 at `reaction_family_not_listed`). It is an upload-time statement; nothing stores it, and on a listed name it changes nothing.
- Every block that carries a family takes the field and the rule: `POST /uploads/reactions`, `/uploads/kinetics`, `/uploads/networks`, `/uploads/networks/pdep` (micro reactions), `/uploads/transition-states`, `/uploads/computed-reaction`, the matching `/jobs/...` routes (refused before queueing), and the kinetics records of `POST /bundles/dry-run` and `/bundles/submit`. A kinetics upload anchored to a stored reaction entry is refused the same way before it is anchored.
- A contribution bundle exported from stored depositor text carries `reaction_family_not_listed: true`.
- The list gains nine surface families that RMG-database lists: `Surface_Abstraction_Charge_Separation`, `Surface_Abstraction_Charge_Single`, `Surface_Abstraction_vdWBidentate_Beta`, `Surface_Dissociation_Charge_Separation`, `Surface_Dissociation_Charge_Single`, `Surface_Dissociation_vdWBidentate`, `Surface_Dissociation_vdWBidentate_Beta`, `Surface_Dissociation_vdW_to_vdWBidentate` and `Surface_Monodentate_to_vdWBidentate`. A producer that sent one of them as depositor text now sends the listed name.
- Migration `b6d1f3a8c2e5` inserts the nine `reaction_family` rows, leaving a row that exists as it is. Its downgrade deletes them and stops, changing nothing, while a reaction entry uses one. No new environment variable. `tckdb-schemas` 0.190.0 (new strict optional field, new refusal code, nine listed families), `tckdb-client` 0.236.0 (`ChemReaction.family_not_listed`; `RejectionCode.REACTION_FAMILY_NEAR_MATCH`). A producer that relays family names from RMG or ARC sets `reaction_family_not_listed: true` only for a name absent from the served list, never unconditionally.

## Thermodynamic target required on every thermo record (Unreleased)

- **Breaking for producers.** Every route that creates a thermo record refuses one that states no `thermodynamic_target`: `POST /uploads/thermo`, `POST /uploads/computed-species`, `POST /uploads/computed-reaction`, `POST /jobs/thermo`, `POST /jobs/computed-reaction`, `POST /bundles/dry-run` and `POST /bundles/submit`. The refusal is `thermo_target_required` (422; `context.field` is `thermodynamic_target`), for an omitted field and for `null`. Nothing is defaulted or inferred.
- State `equilibrium_ensemble` when the values describe the species' thermally equilibrated conformer ensemble, or `single_conformer` naming the conformer they describe (`conformer_key` in a species or reaction upload, `conformer_group_ref` on `POST /uploads/thermo`).
- The rule is checked three times: by the upload schemas, by the workflow rule every thermo route shares, and by `persist_thermo` before a row is written. Scientific check register entry 93.
- Stored records are unchanged: the column stays nullable, no row is rewritten, and a row with no target reads `thermodynamic_target: null`.
- Contribution bundle export leaves out, as a `record_omitted` omission naming the record, a thermo record with no target and a record whose target is `single_conformer` (its conformer group cannot travel in a bundle; the target is never replaced). A `single_conformer` record was exported without its target before.
- In-tree producers state a target: the CCCBDB importer and the demo seed `equilibrium_ensemble`; the ARC ingestion builder, the recorded ARC payloads and the SDF bundle script by the one rule in `backend/scripts/arc_ingestion/thermo_target.py` (a rotor the statmech uses gives `equilibrium_ensemble`; otherwise a rotatable bond or a ring gives `single_conformer`; a bond from a radical centre to a C=C or aromatic atom is not rotatable) (`backend/tests/fixtures/arc_runs/declare_thermo_target.py --check` verifies the fixtures). `examples/bundles/thermo-bundle.json` states `equilibrium_ensemble`.
- No migration. `tckdb-schemas` 0.187.0 (the field is required), `tckdb-client` 0.232.0 (`Thermo.scalar`, `Thermo.nasa` and `Thermo.points` take a required `thermodynamic_target`). Guide: `docs/guides/depositing_a_thermo_record.md`.

## Required settings and a method list for a computed network solve (Unreleased)

- Breaking: `solve.me_method` of `POST /uploads/networks/pdep` is one of `modified_strong_collision`, `reservoir_state`, `chemically_significant_eigenvalues`, `simulation_least_squares`, `other`. Free text is refused as a request validation error that lists the tokens. `other` needs a `solve.note` (`network_solve_method_note_missing`, 422, either kind of solve).
- Breaking: a `computed` solve is refused without a software release that has a version (`network_solve_software_missing`), a method (`network_solve_method_missing`) or a bath gas (`network_solve_bath_gas_missing`); all 422 with `context.field`. A workflow tool release does not stand in for the software release. A `reported` solve is asked for none of them. Temperature and pressure range and one energy-transfer model per well stay required of every solve.
- `solve.me_method` and `solve.protocol.reduction_method`, when both stated, must name the same method (`network_declaration_invalid`).
- Reads carry the token in `me_method`; the `solve_method` filter of the network-solve search takes a token and refuses other text with a 422. A literature record list labels a solve with the token.
- Migration `e8c4a2f6d1b7`: `network_solve.me_method` becomes the type `network_solve_method`. A stored value that is a token in any letter case, with spaces or hyphens for underscores, becomes that token; nothing else is mapped. The upgrade stops with a list of solve refs, and changes nothing, when a stored method is no such spelling, when a solve with method `other` has no note, or when a computed solve has no software release, no release version, no method or no bath gas. `backend/scripts/ops/network_solve_requirements_preflight.py` prints the same list without writing. The downgrade returns the column to text holding the tokens. A respelled solve that was ever approved is respelled under a declared repair (`accepted_science_repair`, one change row per solve), and the preflight lists these as `respelled_approved`. A respelled solve's reproducibility context and its rendered release record change, so a published release that contains one reports live divergence; the release's stored bytes and digests are unchanged. A solve stored with a token or with no method keeps both.
- The hydrazine ingestion script reads the Arkane version and RMG-Py commit from the run's `arkane.log`, deposits each `collisionModel` as a transport record the solve cites, and states the resolution when the input sets `activeJRotor`. A run whose log states no version is refused on upload.
- `tckdb-schemas` 0.186.0, `tckdb-client` 0.231.0, `tckdb-mcp` 0.21.0.

## One reaction for both orientations (Unreleased)

Breaking for uploads, searches and kinetics selection.

- A stored reaction is the unordered pair of its two sides: `A -> B` and `B -> A` are one reaction, with one public ref. The way a reaction is written stays on each reaction entry, the direction of a rate (`forward` or `reverse`, relative to its entry) on each kinetics record.
- A reaction no longer states whether it is reversible. `reversible` is refused (422) on the reaction of every upload route and is gone from every read. A kinetics record states it (`reversible`, optional, no default), and nothing compares it with anything. `kinetics_reversible_contradicts_reaction`, `reaction_reversible_required`, `unsupported_direction` (never returned) and the warning `reaction_reversible_twin` are removed.
- `net` is no longer a kinetics direction, and `net_of_entry` is no longer a `rate_orientation.basis`.
- Reaction search, reaction browse and kinetics search take `orientation` (`as_queried`, `opposite`, `any`) in place of `direction`; the old parameter is refused with `parameter_renamed`. Each record carries `entry_orientation` (`as_queried`, `opposite`, `symmetric`) in place of `matched_direction`. Search defaults to `any`, browse to `as_queried`.
- The reaction family is stated by the reaction entry, not by the reaction: a family names a direction, and an addition and its mirror scission are one reaction. Uploads send `reaction_family` where they did; it is written to the entry the upload creates, and two deposits of one reaction may state different families. `family` on reaction, kinetics and transition-state reads is the entry's. `family=` filters, the `reaction_family` export seed and the ML export match entries. `GET /reactions` and `GET /reactions/{id}` no longer return `reaction_family_id`, `reaction_family_raw` or `reaction_family_source_note`; `GET /reaction-entries/{id}` returns them, and the `reaction_family_id` and `reaction_family_raw` filters of `GET /reactions` match a reaction with an entry that states the family. `GET /scientific/meta/reaction-families` counts reaction entries. `reaction_family_conflict` (422) is now raised only when a kinetics upload anchored to an already-deposited reaction entry names a family other than the one that entry states.
- `GET /lookup/reaction`: the `reaction` item's summary no longer carries `reaction_family` and `reaction_family_display`; each `reaction_entry` item carries them. A participant of a `reaction_entry` item carries `role` (`reactant` or `product`) in place of `side`.
- `GET /lookup/kinetics` and `GET /lookup/reaction-kinetics`: each kinetics item carries `direction`, `reversible` and `rate_orientation`.
- `GET /lookup/reaction` and `GET /lookup/reaction-kinetics` return the entries of the one reaction written either way; each entry carries `orientation_vs_query`. The `reversible` query parameter of these routes and of `GET /reactions` is refused with `reaction_reversible_parameter_removed` (422).
- Kinetics selection (`POST /scientific/reaction-entries/{ref}/kinetics/select` and `/manifest`) takes `reactant_side`, the species-entry refs the rate must consume, one per molecule, in place of `direction`. It must be one whole side of the entry, else `reactant_side_not_a_side_of_entry` (422; `context.reaction_entry_ref`, `context.sides`). The response echoes `reactant_side` and `resolved_direction` (null when the entry's two sides are the same species entries, where a record of either direction answers). The manifest format is version 6.
- CHEMKIN export: the arrow is `=>` only when the record states `reversible: false`, else `<=>`; a record that states nothing is listed as a `kinetics_reversible` gap. The selected-model and ML export formats are version 3: a reaction record carries no `reversible`.
- A reaction entry's `equation` on every read is its two sides as written, joined by `=`. It states no direction; the arrow of a rate is on the kinetics record.
- The cross-entry kinetics consistency check pairs a forward and a reverse rate of one reaction whichever entries they are stored on, and names why a pair cannot be compared: `direction_not_recorded`, `different_reactions`, `not_opposite_directions`, `species_entries_differ`.
- `Species.as_reactant_in` and `Species.as_product_in` are removed.
- Migration `c4a8e1f7d2b6`: copies a reaction's `reversible = false` to each of its kinetics records that states none, then drops `chem_reaction.reversible`; replaces `reaction_participant.role` by `side` (1 or 2; the number has no meaning); gives every live reaction the key of its two sides and merges the live rows that share one (the oldest survives, the others forward to it and hand it their reaction entries; nothing is deleted and no public ref changes); removes `net` from `kinetics_direction`; adds `reaction_family_id`, `reaction_family_raw` and `reaction_family_source_note` to `reaction_entry`, copies to every entry the family of the reaction row it was deposited under (before the merge), and drops the three columns from `chem_reaction`. It stops before any change, listing public refs, on a `net` kinetics or determination row, a live reaction with no key or no participant, a participant that is a merged-away species, or a merge that would be a second hop. No family condition stops it. Stored `reaction_reversible_twin` warnings are kept (`deposit_warning` is append-only); the report line counts them. The downgrade refuses once a reaction exists.
- `backend/scripts/ops/species_identity_preflight.py` exits 3 with one sentence on a database that is past the revisions it reads.
- Web UI: a reaction entry's equation is written with `=` and carries no reversibility; the "Reversible" facts are gone from the reaction, reaction entry and transition-state pages. Each rate record shows what it consumes and produces ("Rate of", with `⇌` only when the record states `reversible: true`), how that relates to its entry, and "Reversible" as yes, no or not stated. The compare page writes each rate the same way and forms a difference only between rates that consume the same side. The reaction page lists the family per entry. Search and browse send `orientation` and note an entry written the other way round from the query.
- `tckdb-schemas` 0.185.0, `tckdb-client` 0.230.0, `tckdb-mcp` 0.20.0.

## CHEMKIN export corrections (Unreleased)

The CHEMKIN and the Cantera export apply one set of rules, so they write, withhold and list the same records. `docs/guides/exporting_a_mechanism.md` lists the rules and the few records one format cannot express.

- A third-body collider is written in `chem.inp` under the name its species has in the `SPECIES` block, once for each entry the species has in the file. No file of an export contains a database id.
- The `REACTIONS` line names the unit the activation energies are written in, for every accepted `energy_units` value: `cal/mol`, `kcal/mol`, `j/mol`, `kj/mol`, `k` and the CHEMKIN words `cal/mole`, `kcal/mole`, `joules/mole`, `kjoules/mole`, `kelvins`. Any other value is refused with 422 `export_energy_unit_unknown` by both routes.
- A species with no thermo the format can state is left out of `SPECIES`, `therm.dat` and `tran.dat`; a reaction that names it, as a participant or as a collider, is a `kinetics` gap and its transport a `transport` gap. An export with no species is refused with 422 `export_no_species_entry` by both routes. A free electron is not written, and its gap says so.
- Both formats withhold the same reactions, each with a `kinetics` gap: a Troe rate without alpha, T3 and T1, an SRI rate without a, b and c, collider efficiencies on a rate with no third body, a third-body PLOG or Chebyshev rate, a fall-off rate whose low-pressure A has no stored unit, a fall-off rate of two signs, a PLOG rate that is not positive at a stated pressure, and a missing or non-finite parameter.
- Chebyshev coefficients stored for a rate in units other than mol, cm, s are converted in both formats: `log10` of the unit factor is added to the first coefficient. A CHEMKIN Chebyshev block is written with every digit, and both files hold the stored fit to a relative 1e-12.
- Both manifests list a value written with no stored unit as a `kinetics_units_assumed` gap and an isotope-labelled species as a `composition` gap. `counts` of the two formats agree for one request.
- The charge of an ion is written to the CHEMKIN files as electrons: `E` in `ELEMENTS` and in the element fields of the NASA-7 card. A composition that does not fit the four element fields of a card (more than four elements, or a count of more than three digits) is written with the `&` continuation: a first line ending in `&` and a line listing every element.
- A CHEMKIN species name is limited to 18 characters. `naming_policy` `public_ref` is refused by the CHEMKIN route with 422 `export_chemkin_naming_policy_unsupported`, and an export with a longer species name with 422 `export_chemkin_species_name_too_long` (`context.species` lists the species entries). The Cantera route takes both.
- `tran.dat` is written only with a line for every species of the file. Otherwise no `tran.dat` is written and `transport_file.reason_code` is `not_every_species_has_transport`; the Cantera file keeps the transport entries it has. In both formats a species with no transport record, in a file where another species has one, is a `transport` gap.
- Gap texts shared by the two formats name no format (`... cannot be written to a mechanism file`, `a mechanism file requires gas phase`).

## Cantera YAML export (Unreleased)

- `POST /scientific/export/cantera` returns a zip of `mechanism.yaml` (a Cantera YAML input file) and `manifest.json`. It takes the request body of `POST /scientific/export/chemkin` and makes the same selection: the same named records, review floor, read profile, refusals (`export_selection_ambiguous`, `export_ref_unmatched`, `export_no_reaction_direction`) and count headers. `export_no_reaction_direction` is decided before either format drops a reaction of its own, so both formats refuse the same requests with it. Curator or admin only.
- The file holds one `ideal-gas` phase; NASA-7 and NASA-9 species thermo; Lennard-Jones gas transport; and `elementary`, `three-body`, `falloff` (Lindemann, Troe, SRI), `pressure-dependent-Arrhenius` and `Chebyshev` reactions, with `duplicate` on the terms of a sum and `=>` for a one-way rate. The `units` block is cm, s, mol and the requested activation-energy unit; pressures are in bar.
- Withheld from the Cantera file where the CHEMKIN files write it, each a gap in `manifest.json`: a species with no writable thermo and every reaction that names it; collider efficiencies on a rate with no third body; a third-body PLOG or Chebyshev rate; Chebyshev coefficients stated in units other than mol, cm, s; a Troe rate without alpha, T3 and T1 or an SRI rate without a, b and c; a fall-off rate whose low-pressure A has no stored unit (the high-pressure unit is not used for it); a fall-off rate whose high- and low-pressure A have opposite signs; a PLOG rate that is not positive at one of its pressures; a missing or non-finite parameter.
- Written with an assumption: an Arrhenius A or a Chebyshev fit with no stored unit is written as mol, cm, s values. Each is a gap of the new kind `kinetics_units_assumed`, counted in `counts.gaps_by_kind`, and the reaction's `note` in the file carries `units_assumed=mol,cm,s`. A missing activation energy is written as `Ea: 0.0`. Isotope labels are not written and are listed.
- Written by the Cantera file only: NASA-9 thermo, ion charges (as `E`), and colliders under their species names.
- New refusal `export_no_species_entry` (422; `context.species`, `context.species_entries`): the Cantera file would hold no species, which Cantera does not load. A file with species and no reaction is returned.
- The phase names the `mixture-averaged` transport model only when every species in the file has transport data; `manifest.json` reports it under `transport.phase_model`.
- The CHEMKIN export is unchanged. Both formats are written from one selection and gap pass.
- No migration. `tckdb-schemas` 0.184.1 (route list, refusal code), `tckdb-client` 0.229.0 (`export_cantera`, `RejectionCode.EXPORT_NO_SPECIES_ENTRY`). Guide: `docs/guides/exporting_a_mechanism.md`.

## Collision parameters, resolution and path treatments of a network solve (Unreleased)

- A solve can name the transport record behind the Lennard-Jones parameters of each species (`solve.transport_sources[]`, by the species' own `transport` block or by `transport_ref`). The link is stored in `network_solve_transport`, one row per species of the solve, and the database holds the transport record to that species entry. A record of another species, a record with no sigma and epsilon, and a species that is in no state and is not a bath gas are refused.
- A transport record or a kinetics record that is rejected or deprecated cannot be cited by a solve: `network_solve_transport_not_citable` and `network_channel_ilt_kinetics_not_citable` (422, `context.review_status`).
- `solve.protocol.resolution` states whether the master equation was resolved in `energy` or in `energy_angular_momentum`.
- A solve can state how the microcanonical rate of each channel path was obtained (`solve.channel_treatments[]`: `rrkm`, `variational_tst`, `phase_space_theory`, `inverse_laplace_transform`), stored in `network_solve_channel_treatment`. An inverse Laplace transform cites a stored kinetics record of the path's reaction whose pressure context is the high-pressure limit; a missing rate, a rate of another reaction and a rate with another pressure context are refused. Two paths that are one reaction through one transition state state the same treatment and cite the same rate; the rate may be of either direction of the reaction.
- A computed solve that leaves one of these out is accepted with a warning stored on the solve: `network_solve_energy_grid_not_stated` (neither grain size nor grain count), `network_solve_lennard_jones_not_linked`, `network_solve_resolution_not_stated`, `network_channel_barrierless_treatment_not_stated`. A reported solve gets none, and a missing maximum energy is not reported.
- Reads: `GET /scientific/network-solves/{ref}` takes `include=collision_parameters` (species entry ref, transport ref, sigma, epsilon and the transport record's review badge) and `include=channel_treatments` (channel key, reaction entry ref, transition-state entry ref or null, path kind, treatment, high-pressure kinetics ref). `available_sections` gains `has_collision_parameters` and `has_channel_treatments`. Under `profile=curated` a collision-parameter row whose transport record is withheld is left out, and a path treatment whose cited rate is withheld stays with `high_pressure_kinetics_ref` null.
- Both tables are frozen with an approved solve, ship in a dataset release under the solve (a treatment with its `channel_key`, `reaction_entry_ref` and `transition_state_entry_ref`), and are written to the archive. Deleting a transport or kinetics record that a solve cites is refused as cited.
- Migration `d2a6f8c4e1b9`: adds `network_solve_transport`, `network_solve_channel_treatment`, the type `network_channel_rate_treatment` and the unique constraint `uq_transport_scope_species` on `transport (id, species_entry_id)`. No stored row is changed. `tckdb-schemas` 0.184.0, `tckdb-client` 0.228.0, `tckdb-mcp` 0.19.0 (the solve tools accept `state_energies`, `channel_barriers`, `collision_parameters` and `channel_treatments`).

## Evidence basis kept current (Unreleased)

- The stored `record_review.evidence_basis` of a statmech, thermo, kinetics, transport or network-solve record is derived again, in the same transaction, when an output log is attached to a calculation the record rests on (`POST /calculations/{ref}/artifacts` and every deposit that stores artifacts) and when an admin record deletion goes through. Dependents are found from stored links: the record's own calculation links, a composite through its inputs, a thermo record through its statmech, a kinetics record through the solve of its network fit, a solve through its network. A derivation that fails fails the write.
- A stored value replaced by a different one appends a `record_review_event` of the new kind `basis_change`, with `from_basis` and `to_basis` in `details_json` and no status on either side. `basis_checked_at` moves on every derivation. A recheck never changes a review status, and an approved record is derived again like any other.
- A review row created by any path is stamped when it is created: by a deposit, by `ensure_record_review`, and by a status change on a record that had no review row. A first stamp writes no event.
- `backend/scripts/check_evidence_basis.py --stamp` stores the derived basis on every unstamped or stale review row, one committed batch at a time, writes a `basis_change` event for each changed value, and prints counts by record type and by `from->to`. Without `--stamp` the script writes nothing and its output is unchanged. Run it after an identity merge.
- Fixed: deleting an approved network through `POST /admin/record-deletions` failed with a database error (the citation lookup selected a column `network_state_participant` does not have). A network with a solve is now refused as cited, and one without is deleted with its states and channels.
- A dataset release's `review_history` lists `created` and `status_change` events only, as before.
- Migration `b3e7a1d5c9f2`: adds `basis_change` to `record_review_event_kind` and an index on each column by which a product record cites a calculation (the four `*_source_calculation.calculation_id`, the three network-solve energy and barrier source columns, `network_solve_source_calculation.calculation_id`) and on `network_kinetics.solve_id` and `network_solve.network_id`. No stored row is changed and no existing value is derived again. The downgrade drops the indexes and the enum value; it stops while a `basis_change` event exists, because the event table is append-only.
- No API response, selection, export or review rule reads the stored value.

## Rate orientation and kinetics-level reversibility (Unreleased)

- A kinetics record stores `reversible` (`true`: the reverse rate follows from the equilibrium constant; `false`: one-way; NULL: not stated). `POST /uploads/kinetics` and a bundle kinetics record take it as an optional field with no default. The reaction's `reversible` is unchanged on uploads and reads, and is not copied onto the record. A stated value that differs from the reaction's is refused with `kinetics_reversible_contradicts_reaction` (422; `context.kinetics_reversible`, `context.reaction_reversible`). For an irreversible rate, state `reversible: false` on the reaction; the kinetics-level field is optional and must agree.
- Reads: every response that carries a kinetics record carries `rate_orientation`: `consumes` and `produces` (species entry refs with stoichiometry, in the order the entry writes them), `basis` (`entry_as_written`, `entry_reversed`, `symmetric`, `net_of_entry`, `not_recorded`) and `reaction_entry_ref`. `consumes` and `produces` are null for `net_of_entry` and `not_recorded`. It is on `GET /kinetics`, `GET /reaction-entries/{id}/kinetics`, the scientific kinetics, search, analytics and selection reads, and each kinetics record of the native and ML exports, which also carry `reversible`.
- CHEMKIN export: a reaction line is written from the side the rate consumes, so a `reverse` record is written as the reverse line. A record with no direction, or a `net` one, is written as no line and listed as a `kinetics_direction` gap. The arrow is the record's `reversible` when stated, else the reaction's. `manifest.json` gains `counts.reaction_lines` (lines written) and `counts.gaps_by_kind`; the response headers `X-TCKDB-Reaction-Lines` and `X-TCKDB-Direction-Gaps` give the lines written and the direction gaps. An export that would write no reaction line, with at least one kinetics record that states neither `forward` nor `reverse`, is refused with `export_no_reaction_direction` (422; `context.reactions`, `context.without_direction`).
- Kinetics selection reads stoichiometry from the reaction entry's own participants.
- Migration `f6b2d8e4a1c7`: adds `kinetics.reversible`. No stored record is changed. `tckdb-schemas` 0.183.0, `tckdb-client` 0.227.0.

## Evidence basis stored on review rows (Unreleased)

- `record_review` gains two nullable columns, `evidence_basis` (new `evidence_basis_kind` type, weakest first: `none`, `partial_calculations`, `calculations`, `calculations_with_outputs`) and `basis_checked_at`. Rows that exist before the migration stay NULL.
- Every deposit route stores the basis of the statmech, thermo, kinetics, transport and network-solve records it creates. It is derived from stored rows: a calculation is counted for a role only when its type fits the role and it is owned by the subject it is counted for, and the top value needs an output log on every counted calculation (on every input of an assembled composite). A kinetics record needs the energy and the frequencies of one transition-state entry; a network solve needs an energy for every state of its network and a barrier for every path that names a transition state. A network fit has no review row and reads its solve's.
- `backend/scripts/check_evidence_basis.py` compares the stored basis of every product record with the derived one and reports records with no review row, records not yet stamped and stale stamps separately. It writes nothing.
- No API response, selection, export or review rule reads the new columns.

## Network surface key (Unreleased)

- A pressure-dependent network stores `surface_key`, `<Hill formula>.q<charge>` of its states (`H4N2.q0`, `CHO2.q-1`): the summed element counts and charge of any one state, with stoichiometry counted and a free electron as charge only. The server computes it from the stored species; no upload field takes it. It is not unique, and it is NULL for a network with no states. An isotope counts as its element, so an isotopologue network shares the key. Spin multiplicity and electronic state are not part of it, and only state participants are counted.
- Uploads, `POST /uploads/networks/pdep`:
  - `network_state_surface_mismatch` (422): the states do not all have the same key, or the same count of each labelled isotope. `context` holds `reference_state_key`, `state_keys` (the reference and at most nine states that differ), `surfaces`, `isotopic_surfaces` when a label is involved, and `not_listed_count`.
  - `network_state_surface_undetermined` (422): a state holds a pseudo species or no atoms.
  - `network_well_not_single_species` (422): a state of kind `well` is not exactly one species with coefficient 1. `context` holds `state_key`, `participant_count` and `molecule_count`.
- Reads: `surface_key` is on the network block of network records, on a solve record's network block, and on `GET /api/v1/networks`. `GET` and `POST /scientific/networks/search` and `GET /scientific/networks/browse` take `surface_key` and `well_species_entry_ref` (the species entry of a well, not a fragment of a bimolecular state and not a bath gas). The `surface_key` filter accepts the elements in any order, searches the Hill-ordered key and echoes it; a value that is not `<formula>.q<integer charge>` is a 422.
- Migration `e5a1c7d3b9f4`: adds the column, `ix_network_surface_key`, `ck_network_surface_key_format` and `ix_network_state_participant_species_entry_id`, and fills the key of every network that has states. It stops before any change, listing network public refs, when the states of a network disagree in key or labelled isotopes, a state holds a pseudo species or no atoms, a well is not one species with coefficient 1, or a stored SMILES cannot be read. `tckdb-schemas` 0.182.2, `tckdb-client` 0.225.0, `tckdb-mcp` 0.18.0.

## Rejecting a submission leaves records in use alone (Unreleased)

- `POST /submissions/{id}/reject` moves the submission's linked records to `rejected`, except an identity record (species, species entry, conformer group, reaction, reaction entry, transition state, transition state entry) that something outside the submission uses: another submission links it, a release selection names it as its subject, or a record the submission does not link refers to it (a thermo record of the entry, a reaction entry it takes part in, a kinetics record naming it as bath gas). Such a record keeps its review status and is listed in the response's new `skipped_records` (`record_type`, `record_ref`, `reason: in_use_by_other_records`) and in the `curator_rejected` event's `details_json.skipped_in_use_records`.
- When a record to reject is `approved` or `deprecated`, the rejection is refused with `submission_rejection_blocked` (409) and nothing is written; `context` holds `submission_ref` and `blocking_records` (`record_type`, `record_ref`, `review_status`, `target_status`).
- `POST /submissions/{id}/approve` is refused with `submission_approval_blocked` (409), with the same `context`, when a linked record cannot move to `approved` (it is `rejected`) or a record of the superseded submission cannot move to `deprecated` (it is `under_review`); `target_status` says which. Nothing is written.
- Approving a correction deprecates the superseded submission's records except an identity record in use as above; those are listed in the `curator_approved` event's `details_json.skipped_in_use_records`. `tckdb-schemas` 0.182.1, `tckdb-client` 0.224.0.

## Molpro output logs are read in full (Unreleased)

- A Molpro output log can now yield every part `output_log_not_fully_read` lists; a part a file does not state unambiguously is declined and stays in the warning.
- Level of theory: the method and basis of the echoed deck are compared with the declared level and a difference is returned as `level_of_theory_disagrees_with_artifact`, as for Gaussian and ORCA. The level is the last method command of the deck; `hf`, `rhf`, `casscf` and `mp2` steps before it do not agree with a declaration. The commands compared are `hf`, `rhf`, `casscf`, `mp2`, `ccsd(t)`, `uccsd(t)`, `rccsd(t)`, their `-f12` forms, `mrci` and `mrci-f12`; a `-f12` coupled-cluster command agrees with a declared F12, F12a or F12b method, and `mrci` and `mrci-f12` with the declared spellings below. Not compared, with `level_of_theory_check` left in the warning: a deck with any other command, a method command that carries an option, two different final methods, a variable assignment, more than one basis, a basis that is neither a full correlation-consistent name nor one of the short names below, or no deck between the log's markers.
- `uccsd(t)` and `rccsd(t)` are two methods: a declaration that states one (by the method name, or an `unrestricted` spin treatment) disagrees with a deck that ran the other; a declaration that states neither agrees with both.
- Declared spellings read for a Molpro calculation, ignoring case and spaces: `MRCI` or `MRCISD`, and `MRCI-F12`, each alone or with the Davidson correction written `+Q`, `+Davidson`, `(Q)` or `+Q(Davidson)`; `-F12a` and `-F12b` on a coupled-cluster method. Any other multireference spelling is not recognised: it disagrees with the deck and its energy is not read.
- Molpro's short basis names are read as the sets they stand for, in the deck and in the declared basis: `vdz`, `vtz`, `vqz`, `avdz`, `avtz`, `avqz`, `vdz-f12`, `vtz-f12`, `vqz-f12`.
- The starting geometry of a Molpro optimisation is read from the echoed `geometry={...}` Cartesian block (angstrom, or bohr when the block says so) when the log's first coordinate table repeats it atom for atom; otherwise `input_geometry` stays in the warning.
- Charge is read from the nuclear charge and the electron count the programs print, when every program and every `wf` card of the deck state the same count and no atom carries an effective core charge. A `charge=` the deck writes is not compared when the programs contradict it or when the deck's cards and the programs name more than one electron count. Multiplicity is the one spin the deck's cards and the SCF's `MS2` state; cards that disagree give none.
- Single-point energy: none is read, for any method, from a deck that optimises or runs frequencies (`optg`, `frequencies`, `freq`). A multireference CI energy is read by the declared method. MRCI is the `MRCI/<basis> energy=` line; MRCI-F12 the `MRCI-F12/<basis> energy=` line, which is the singles-corrected total; MRCI+Q and MRCI-F12+Q the `Cluster corrected energies ... (Davidson, relaxed reference)` line. A deposit declared MRCI was compared with the Davidson value before. A line printed more than once is not read. A CCSD(T)-F12 energy is F12a or F12b as the declared method names it, and by basis for a declared `-F12`. A plain `ccsd(t)` or `uccsd(t)` energy is read from a log that prints one such energy and whose deck holds only commands of the level table.
- The core the correlated programs report is stored as a reported `core.frozen` setting and compared with a declared `core_treatment`, when every correlated program of the log states the same treatment and the level was determinable: `frozen_core` when each froze every core orbital the integral program counts, `all_electron` when each one's own orbital or electron counts hold every electron.

## Calculation quality tag removed (Unreleased)

- `calculation.quality` (`raw` / `curated` / `rejected`) and the `calc_quality` type are dropped. A calculation's standing is its review status and the findings recorded about it. The migration refuses to run while any calculation holds a value other than `raw`, and reports how many hold each.
- Uploads: the calculation `quality` field is removed. Upload schemas forbid unknown fields, so a payload that still sends `quality` is refused with 422.
- Reads: `quality` and `calculation_quality` are removed from calculation, artifact, analytics, conformer, statmech, transport and transition-state responses, and the `quality`, `calculation_quality` and `include_rejected_quality` filters from the calculation, species-calculation and artifact searches. The calculation, species-calculation and artifact search routes and `GET /api/v1/calculations` do not refuse unknown parameters, so a client that still sends a removed filter gets unfiltered results. The review-status filters (`min_review_status`, `include_rejected`, `include_deprecated`) are unchanged.
- Selection: `permitted_quality` is removed from the structure-selection and relative-conformer-energy requests, the `rejected_calculation_quality` eligibility default from their answers, and the quality rank from the administrative key (version 3). Statmech selection treats a source calculation as usable by its review status alone (assessment version 3). The structure-selection and relative-conformer-energy manifests are format 6 and the statmech-selection manifest format 5; a manifest of an earlier format is refused on replay.
- Trust: the `calculation_rejected` hard-fail reason and the `quality_recorded` check are removed. The "source calculation has non-hard-failed evidence" checks of the thermo, statmech, transport and transition-state rubrics now reflect a broken artifact custody on a source calculation in any role: the thermo, statmech and transport checks are `missing` when any source has one, the transition-state check when every source has one. The record is hard-failed only for a required role, as before. The calculation rubric no longer has the check that passed only for an approved calculation, so its completeness counts move. `computed_calculation`, `computed_kinetics`, `computed_thermo`, `computed_statmech`, `computed_ts_statmech` and `computed_transport` are version 2 and `computed_transition_state` version 3; reviews stamped under an earlier version read stale. A stored reproducibility assessment that covers a calculation also reads stale, because the calculation snapshot lost a column.
- `tckdb-schemas` 0.182.0, `tckdb-client` 0.223.0, `tckdb-mcp` 0.17.0.

## Species identity checks (Unreleased)

- A species whose multiplicity has the parity of its electron count (an even count with an even multiplicity, an odd count with an odd one) is refused with `species_multiplicity_parity_mismatch` (422) on every route that resolves a species; a free electron and a pseudo-species are exempt.
- A SMILES with a dative bond donated by a hydrogen with charge 0 or above (`[2H]->O`, `C[H]->O`) is refused with `species_smiles_hydrogen_dative_donor` (422); a hydride (`[H-]->[Fe]`) may donate.
- A hydrogen isotopologue whose isotope-free form the fold check refuses (`[2H+]C`) is refused with `species_smiles_hydrogen_folded` and `context.isotope_blind` true, instead of being stored as its neutral parent. `tckdb-schemas` 0.181.1, `tckdb-client` 0.222.0.
- A transition state whose multiplicity has the parity of its electron count (its reactants' atomic numbers minus its charge) is refused with `transition_state_multiplicity_parity_mismatch` (422) on the computed-reaction, transition-state and network PDep uploads; a pseudo reactant exempts the reaction. `tckdb-schemas` 0.182.3, `tckdb-client` 0.226.0.
- **Tests:** a species built directly in the database no longer carries a multiplicity the electron count rules out. `make_species` derives a parity-valid multiplicity when none is given and raises on a wrong-parity one, and the two hand-built rows (the Gaussian parameter parser test, the network per-multiplicity aggregation test) use parity-valid values.

## An output log that is not read in full is said so (Unreleased)

- A calculation whose output logs are stored but not read in full now carries the warning `output_log_not_fully_read`, once per calculation, on `POST /calculations/{id}/artifacts`, `/uploads/computed-species`, `/uploads/computed-reaction`, `/uploads/networks/pdep` and the computed-reaction job route. The warning is returned with the upload and stored on the calculation, which shows it under `record_warnings`. Its context names the program and lists what was not read or not checked against the file: `settings`, `single_point_energy`, `charge_multiplicity`, `program_version`, `level_of_theory_check`, `input_geometry`, `hessian`. Only what applies to the calculation's type is listed: the single-point energy on a single point that has one, the starting geometry on an optimisation, the Hessian on a frequency job.
- What a program's log can yield: Gaussian and ORCA, everything (an ORCA Hessian comes from its `.hess` file); Molpro, everything but the level-of-theory check and the starting geometry; Psi4, the charge and multiplicity; xtb, the program version; Q-Chem, NWChem, TURBOMOLE and CFOUR, nothing. Each part is listed when it was not actually read for the calculation, whatever the program: a truncated log, a Molpro MRCI-F12 energy, a version or level of theory in a log of a program other than the declared one, a frequency job with no stored Hessian. The starting geometry is not listed for an optimisation that already has one of its own. A part a reader already gave its own warning about (a Hessian found and not stored, a multi-job log none of whose jobs could be bound) is not listed again.
- All of a calculation's output logs count together, in one request or several: a part is listed only when no log yielded it, and the warning names every program. A later attach replaces the calculation's current warning with a narrower one or retires it; a calculation has at most one current. Logs stored earlier by a route that reads none do not count as read: the new logs are then judged alone.
- No file is parsed differently, refused or changed, and an unrecognised file is still refused with `output_log_signature_unrecognized`. Scientific check register entry 85. `tckdb-schemas` 0.181.0, `tckdb-client` 0.221.0.

## A deposit into a wide conformer basin is told so (Unreleased)

- A converged optimised structure filed in a conformer basin whose optimised structures are linked in a chain but are not all within the torsion matching tolerance of each other (a wide basin) now carries the warning `conformer_basin_wide` on `/uploads/conformers`, `/uploads/computed-species`, `/uploads/computed-reaction` and `/uploads/networks/pdep`. The warning is returned with the upload and stored on the conformer observation, which shows it under `record_warnings`; its context holds the number of optimised structures and, when the basin has a torsion span, that span and the two tolerances in degrees (a rigid molecule has none). The basin is judged once every structure of the deposit is filed, so each optimised structure of the deposit in a wide basin is warned, in any order. A deposit that links two basins is warned when the two are merged during the upload and the merged basin is wide; when the merge is left to a declared repair, no warning is given for it. A single point, a scan point or an unconverged optimisation filed into a wide basin is not warned.
- Grouping, the stored basin shape, selection and ordering are unchanged: the basin is kept whole and no deposit is refused. Scientific check register entry 84. `tckdb-schemas` 0.180.0, `tckdb-client` 0.220.0.

## Failed machine-review text and guard refusals (Unreleased)

- A failed machine-review run's error text is returned only to administrators: `/submissions/{id}/audit-events` and `/submissions/{id}/ai-review-summary` give curators and the submitter `null` in its place.
- A write refused by a database immutability guard (accepted science, an append-only table) returns 409 `record_immutable` instead of 503 `database_unavailable`; connection failures stay 503. `tckdb-schemas` 0.178.2, `tckdb-client` 0.217.0.

## Species SMILES are checked before RDKit reads them (Unreleased)

- A molecule's SMILES is refused with `species_smiles_invalid` (422) on uploads and `/lookup/*` when it holds whitespace inside the string, a character outside the SMILES alphabet, a wildcard atom (`*` or `[#0]`), an isotope of more than three digits, a hydrogen count above 99 or a charge beyond 118. The species SMILES filters still accept a printable-ASCII label (it matches only a species stored under that label) and refuse non-ASCII, `~`, `*`, inner whitespace and out-of-range numbers. `context.problem` names which; the SMILES is not echoed. Whitespace at either end is still trimmed.
- A SMILES whose default RDKit reading drops a charge, a non-single bond or an atom written on a hydrogen (`C[H+]`, `[H]->O`) is refused with `species_smiles_hydrogen_folded` (422) on uploads, and on a species or transition-state `unmapped_smiles`; reads treat it as unparseable. `tckdb-schemas` 0.178.2, `tckdb-client` 0.217.0.
- A pseudo-species (`molecule_kind: pseudo`) is storable on every route that resolves a species: its `smiles` is a label stored as sent and never parsed (printable ASCII, no whitespace, `~`, `*` or `[#0]`, no bracketed number out of range), and a label equal to a stored molecule's SMILES at the same charge and multiplicity is refused with `species_kind_conflict`. The CHEMKIN export, thermo-selection subject and consistency checks read no formula or composition from a pseudo-species' label. `tckdb-schemas` 0.179.0, `tckdb-client` 0.218.0.
- The structure-search exact mode, species browse and transition-state `participant_smiles` answer `invalid_structure_query`. Substructure and similarity queries keep `*` and refuse the rest the same way.
- `tckdb-schemas` 0.178.0, `tckdb-client` 0.215.0.

## Species identity is an identity key (Unreleased)

- A species entry names stereo on its species' stored drawing (its closed-shell form for a singlet whose radicals pair) and on every bond that is a stereogenic double bond in some form of that drawing's connected resonance set but single in the drawing (a partial double bond). The descriptor lists the drawing's elements first, then the partial bonds by the canonical rank of the bond-free skeleton. The deposit is laid onto the stored drawing and read in the canonical atom order of the result, ties included, and the descriptor is the smallest token string over the skeleton automorphisms that map the resonance set onto itself, so below the caps atom order, root atom and the resonance form deposited leave it unchanged (the tied bonds of `C/C=C\C=C/C=C/C=C/C` read `E,Z,E,Z` from every root). A double bond only the other exocyclic bonds of a ring tell apart reads its CIP letter once they are marked from the geometry (`C[CH]c1ccc(C=C)cc1` is `Z,Z` or `E,E`), a bond only the two partial bonds at one end tell apart reads Z before E at those bonds (and `-` when they are equal), and a ring centre on a resonance mirror is no element, whichever form was deposited. A supplied label is checked on that frame, so `-` for such a bond is refused. A skeleton match is tied last on charges and radicals, and a geometry (which carries neither) states `?` where the placements they leave open read differently. An alkylidene ring of four or six atoms whose far ring atom is a centre (`CC=C1CCC(F)CC1`, `FC1[CH]C=C(C=CC)C=C1`) has one axial element, `Ra`/`Sa` read from geometry, and an allene or ring axis that exists only in another resonance form (`CC=[C]C=CC`) is an element too, read only where the cumulated middle atom is near-linear. An element one of those automorphisms turns over alone, fixing every element, is no element: `OC1[CH]C=CC=C1` has no stereocentre, and the species' `stereo_kind` follows its elements. The letter of a partial bond is its CIP letter on the best-ranked form where it is double; conformers of one entry that disagree on it are a contradiction. Resonance forms are found from every Kekule structure that lets a radical or charge into a ring, with a heteroatom donating only where it is not aromatic in that form, and a ring heteroatom only from the pi system (the O of furan or N of pyrrole; never a pyridine-type N, so `[CH2+]c1cccnc1` keeps its drawing), so below the cap the forms and the display drawing do not depend on which resonance form was deposited (`C[CH+]c1ccco1` is displayed `CC=C1C=CC=[O+]1` from every drawing); a deposit drawn with a cumulated ring heteroatom, such as `C=C1C=CC=[N+]=C1`, is its own set and keeps its drawing. An aromatic carbocation whose pi donor can reach it through a ring bond is displayed as its octet form (`[CH2+]c1ccc(OC)cc1` as `C=C1C=CC(=[O+]C)C=C1`); a cation on a heteroatom or ring position the donor cannot reach, such as `[CH2+]n1cccc1`, keeps its drawing. Species keys do not change. A resolved entry's `stereo_smiles` is the smallest SMILES of its configuration that reads back to its descriptor, whichever drawing was deposited, and is null when no SMILES can (a partial bond, a joint ring bond, an allene axis or an isotopic centre). A frame read past a cap says so in `species_entry_stereo_not_represented`: `symmetry` past the anchor match cap, `resonance_capped` past the resonance enumeration cap. A stereo mark of a SMILES that is not a resonance form of the stored drawing and sits on a bond that is no element is refused (`species_stereo_on_non_element_bond`). `species_entry.stereo_frame_smiles` is dropped with its part of `uq_species_entry_species_id`; revision `b7e4d1a9c3f6` re-reads every live entry from its stored marks and geometries, writes each changed descriptor and each changed derived `stereo_kind`, and stops with the public refs on a contradiction, a stated letter the re-read does not keep on its element, or a shared key; its summary counts the changed kinds. Its downgrade refuses while any live entry has a stereo descriptor or belongs to a species with a stereo kind, or a species kind follows the union frame; such a database goes back by restoring the dump taken before the upgrade. The species entry read serves `stereo_elements` and no longer ends a label with ` on <frame>`. An isomeric structure search matches any letter at a partial bond the query's drawing has as a single bond, so `C[CH]/C=C/C` finds the `E,E` and `E,Z` entries.
- Exact structure search (`/species/browse` and `/species/structure-search` with `mode=exact`, and the transition-state `participant_smiles` filter) matches a SMILES on the species identity key and the charge it draws, at every multiplicity. Resonance drawings find the same species; tautomers (formamide and formimidic acid) do not match each other. An InChI or InChIKey exact query still matches the standard InChIKey. `/species/structure-search` takes an optional `multiplicity` filter.
- `GET /species?smiles=`, `/scientific/species/search`, the thermo and species-calculation searches and the reaction search match a SMILES on the identity key and the charge it draws, so `[OH-]` no longer finds the hydroxyl radical. A `charge` that contradicts the SMILES is refused with 422 `species_smiles_charge_mismatch`.
- A species is its identity key, charge and multiplicity. The key, `species.identity_inchi_fixedh`, is the FixedH InChI of the structure's bond-free skeleton (atoms, single-bond connectivity, hydrogens on each atom; metals stay bonded), so resonance drawings share it: `C=C(C)[O]` and `[CH2]C(C)=O`, `C=[C]C=C` and `[CH2]C=C=C`, `CC(C)=[OH+]` and `C[C+](C)O`, `C=C` and `[CH2][CH2]`, `[C]=O` and `[C-]#[O+]`. Tautomers stay distinct.
- `species.smiles` is the display drawing (one resonance form, cations drawn with full octets first) and `species.inchi_key` the standard InChIKey of that drawing. `species_entry.unmapped_smiles` keeps the submitted drawing.
- Migration `f2c8a5d3b7e1` adds the key, merges species that share one with their entries and reactions (nothing is deleted; merged rows forward), and makes `uq_species_identity` unique over the key, charge and multiplicity. `backend/scripts/ops/species_identity_preflight.py` reports what it would do. It cannot be downgraded once species exist.
- `GET /lookup/species`, `/lookup/species-calculation`, `/lookup/reaction`, `GET /species?smiles=` and the SMILES filters of the scientific species and reaction searches match on the key, so a different drawing finds the same species and a different multiplicity is never an exact match.
- A new warning, `species_entry_sigma_radical_state_unlabelled`, says a sigma-shaped radical drawing was stored under its species without an electronic-state label.
- A double-bond mark on a bond the stored form draws as single survives: the entry keeps the drawing its stereo is written against (`species_entry.stereo_frame_smiles`, shown as `E on <frame>`); the migration reads the stereo of changed entries again and stops when a stored letter would be lost or moved.

## Energy profiles match levels of theory apart from spin treatment (Unreleased)

- **Behaviour:** `GET /api/v1/scientific/reaction-entries/{ref}/energy-profile` now builds a profile when its points agree on every level-of-theory identity field except spin treatment, with the rule the kinetics energy-level check uses. A closed-shell participant run restricted joins an unrestricted radical transition state; open-shell points must still share one spin treatment, and points still come from one program. A reaction whose reactants match but whose products have no energy now reports `no_product_energy_at_level`.
- **Read contract (additive):** each molecule point and the transition-state point carry their own `level_of_theory`; a profile gains `spin_treatments`. When the transition-state point is closed-shell there is one profile per open-shell spin reference, and references that pick the same points give one profile.
- **Site:** the energy-hill picker names the radicals' spin treatment when two profiles share a level and program.
- **Migration:** none. No new environment variable.

## Curators write lessons for the machine reviewer (Unreleased)

- **Behaviour:** `POST /api/v1/machine-review/lessons` (curator or admin; 201) stores a short note, at most 500 characters, on what the machine reviewer got wrong. It starts `proposed` and reaches no review until an admin verifies it. `GET /api/v1/admin/machine-review/lessons?status=` lists lessons, `PATCH /api/v1/admin/machine-review/lessons/{lesson_id}` edits one, and `POST .../verify` and `POST .../retire` change its status (admin only). A retired lesson is refused with 409 `machine_review_lesson_retired`; an unknown one is 404 `machine_review_lesson_not_found`, and a `scope.check_code` that is not a known warning or check code is 422 `machine_review_lesson_unknown_check_code`.
- **Behaviour:** `POST /api/v1/admin/machine-review/curator-tasks/{task_id}/resolve` takes an optional `lesson_text` (at most 500 characters), allowed only with `dismissed_machine_finding` (otherwise 400). It proposes a lesson in the dismissed finding's category when the task moves to that state.
- **Behaviour:** the local reviewer's `search_guidance` also returns verified lessons, as results of kind `lesson` under the key `lesson:<id>`, labelled as written by a curator and not as TCKDB guidance. It takes `kind: "lesson"` and an optional `category`. Lessons are read for each job, so a verify or retire applies from the next job. A proposed or retired lesson is never returned, and the model cannot write one.
- **Migration:** one revision adds `machine_review_lesson` with the `machine_review_category`, `machine_review_lesson_status` and `machine_review_lesson_signal` enum types; `downgrade()` drops them.
- **Configuration:** no new environment variable.

## Record map lists every reaction participant (Unreleased)

- The "Where this record sits" map on transition-state and reaction pages lists up to three molecule versions per side, so a bimolecular reaction shows both reactants and both products; a fourth or later is folded into the "N more" row as before.

## Local machine review and the review context pack (Unreleased)

- **Behaviour:** `AI_REVIEW_ASSISTANT_MODE=local` now makes one call to the OpenAI-compatible server at `LLM_PRECHECK_BASE_URL` (llama.cpp, Ollama, vLLM), asking for JSON that matches the format 2 schema. Reasoning stays on, capped per request by `thinking_budget_tokens`, and `max_tokens` is `LLM_PRECHECK_MAX_OUTPUT_TOKENS` plus twice the thinking budget. A leading `<think>` block in the answer is stripped. No key is needed; `LLM_PRECHECK_API_KEY_ENV`, when set, must name a non-empty variable.
- **Failure codes:** an unreachable server or a 5xx fails the job as `provider_unavailable` (no retries, 5 s connect timeout), a read timeout as `provider_timeout`, a 401 or 403 as `auth_failed`, and a reply that is truncated, refused, not JSON or off-contract as `invalid_output`. Anything else stays `internal_error`.
- **Review context:** the reviewer is now shown each linked record's stored numbers, the level of theory (full label), software and workflow tool it cites, the species or reaction it is about as TCKDB canonicalised it, TCKDB's own check findings (latest per check) and the deposit warnings as TCKDB words them. Depositor string, text and JSON columns, curation state and all ids are left out; a link to another offered record is shown as `record_type:record_ref`. Geometry RMSD keys carry `_angstrom`, NASA and falloff temperatures carry `_k`, and a property scalar is shown with its unit only when the unit is a short unit token; otherwise the value is left out too. The context is cut to `LLM_PRECHECK_MAX_INPUT_TOKENS` (estimated as characters / 4): lowest-priority records go first and the context says how many were left out.
- **Configuration:** new `LLM_PRECHECK_THINKING_BUDGET_TOKENS` (default 1024) and `LLM_PRECHECK_STRUCTURED_OUTPUT` (`json_schema` or `json_object`, default `json_schema`; local reviewer only). `LLM_PRECHECK_MAX_INPUT_TOKENS` now defaults to 16000 and is read. `LLM_PRECHECK_TIMEOUT_SECONDS` now defaults to 180.
- **Agent loop:** a local review is now a short loop instead of one call. The model can read the stored summary of any offered record with a read-only `get_record` tool (refused for anything outside `offered_record_refs`, and never more than the context shows), then gives its answer in one strict JSON call that has no tools. Every model call and tool call is a job event. New `LLM_PRECHECK_MAX_STEPS` (default 6, model calls including the final one), `LLM_PRECHECK_MAX_TOOL_CALLS` (default 10) and `LLM_PRECHECK_RUN_WALL_SECONDS` (default 900). A server that rejects `tools` gets one single-shot call instead, recorded as a `tools_unsupported` step. A review that runs out of time or context room fails the job as `budget_exhausted` and records no review.
- **Guidance search:** the local reviewer can call a read-only `search_guidance` tool over TCKDB's deposit-warning sentences, scientific check register entries and the thresholds they name (at most 5 results, each with a `source_key`). A review whose `retrieval_sources` names a key that this job's searches did not return fails as `invalid_output`. A server that takes no tools is sent the guidance for the submission's deposit-warning codes up front. No new environment variable. Migration: none.
- **Migration:** none.

## Machine-review output is format 2 (Unreleased)

- **Behaviour:** the reviewer's answer is `machine_review` format 2: `summary` is required (at most 280 characters), at most 10 findings (message at most 240, evidence keys at most 8 of 64, recommended action at most 200), and `retrieval_sources` (at most 10 keys of 64) replaces `used_rag`. A finding may cite only a `(record_type, record_ref)` pair the context offered, or neither; otherwise the review fails as `invalid_output`. Stored format 1 reviews are no longer read: they show as unparsed until re-run: `python scripts/ops/rerun_machine_reviews.py --requested-by ADMIN` prints the plan, and adding `--commit --i-know-this-is-deployed --process` queues and runs the jobs. The prompt is version 2.
- **API:** `GET /api/v1/submissions/{id}/ai-review-summary` returns `retrieval_source_count` in place of `used_rag`.
- **Migration:** none.

## Machine review is requested by curators and shown with progress (Unreleased)

- **API:** `POST /api/v1/admin/machine-review/run-for-submission/{submission_id}` is removed; request a review with `POST /api/v1/machine-review/jobs` and read its progress with `GET /api/v1/machine-review/jobs/{job_id}`.
- **API:** `GET /api/v1/admin/submissions/{id}/machine-review-inspection` is open to curators as well as admins. For a curator, the `summary` of a failed run is `null`; the job's `failure_code` says what went wrong.
- **API:** each item of `GET /api/v1/submissions/machine-review-overview` carries `machine_review.open_job` (`id`, `status`, `step_count`, `cancel_requested`, `created_at`, `started_at`), or `null` when no job is queued or running.
- **Behaviour:** the inspection page, the review queue and the admin page show the request button, the running job's steps, the advisory recommendation and the two machine-review switches.
- **Migration:** none.

## Machine-review jobs are requested through the API (Unreleased)

- **Behaviour:** `POST /api/v1/machine-review/jobs` queues a machine review of a submission (curator or admin; 202). A second request while one is queued or running is a 409 `machine_review_job_conflict` whose `context.open_job` holds the open job's state; `GET /api/v1/machine-review/jobs?submission_id=` lists it first.
- **Behaviour:** `GET /api/v1/machine-review/jobs/{job_id}?after_seq=` returns the job and its progress entries after that `seq`, `POST .../cancel` cancels a queued job or asks a running one to stop (409 `machine_review_job_not_cancellable` once it has ended; 403 `machine_review_job_not_owned` when a curator cancels another user's job; an admin may cancel any job). A queued job is cancelled with `machine_review_disabled` when it is claimed if its requester may no longer request it (a curator with the switch off, demoted or inactive), and `GET /api/v1/machine-review/providers` lists every reviewer backend with the caller's availability. The responses carry codes and timings only, never a transcript or a failure detail.
- **Behaviour:** `GET` and `PATCH /api/v1/admin/machine-review/settings` read and set `machine_review_enabled` and `curator_requests_enabled` (admin only). A request refused by the deployment mode, a switch, the caller's role or the provider key carries a coded refusal: 403 `machine_review_curator_requests_disabled` and `machine_review_not_allowed_for_user`; 409 `machine_review_mode_off`, `machine_review_disabled`, `machine_review_provider_not_configured` and `machine_review_remote_runner_unavailable`. `GET /providers` reports `ok` exactly when the caller's role, the switches, the deployment mode and the provider key allow a request (an open job on the submission is still a 409 conflict).
- **Behaviour:** with `TCKDB_INLINE_WORKER=true` and `AI_REVIEW_ASSISTANT_MODE` not `off`, the API starts the machine-review worker thread, and `GET /api/v1/status` reports it as `components.machine_review_worker`; a dead thread or stalled queue appears under `warnings` and never in `degraded`.

## Machine-review findings are readable through the API (Unreleased)

- **Behaviour:** `GET /api/v1/admin/submissions/{id}/machine-review-inspection` lists every review of each record (`all_record_reviews`, newest first, one `is_latest`) with the reviewer's findings (severity, category, message, evidence keys, recommended action, and the curator task raised for it), every stored run (`runs`, with the reviewer's summary, status, model, provider and counts, including runs whose payload could not be read), and the findings that mapped to no record (`unmapped_findings`, each with its reason). Each record also names its `container_type` / `container_ref`.
- **Behaviour:** curator tasks carry `finding`, `finding_match` and `finding_audit_event_ids`, recovered from the stored review events by exact fingerprint (`source_audit_event`, `submission_audit_events` or `not_found`). The list returns them only with `include=findings`; the single-task routes always do. Tasks also carry `assigned_to_username` and `resolved_by_username`.
- **Behaviour:** `GET /api/v1/admin/machine-review/curator-tasks` accepts `workflow_state` more than once and a new `state_group` (`open` or `terminal`); `total` is exact under the same filters.
- **Behaviour:** each record on `GET /api/v1/record-reviews/queue` carries `machine_findings`: latest status, highest severity, finding count, review time, and the open curator task count and ids.
- **Behaviour:** `GET /api/v1/record-reviews/queue` accepts `record_type` and `submission_id`; the subject and record totals follow the filter.
- **Behaviour:** new `GET /api/v1/submissions/machine-review-overview` (curator or admin) pages every submission with its run count, latest run, and open and total curator task counts; filters `statuses`, `reviewed`, `has_open_tasks`.
- **Schema:** no migration. tckdb-client 0.211.1 only updates its route ledger.

## A one-electron Hartree-Fock energy ignores PNO truncation and core treatment (Unreleased)

- **Behaviour:** the one-electron Hartree-Fock exemption no longer compares `pno_truncation` or `core_treatment`, so a Hartree-Fock energy with neither, or with any value of either, is accepted under a declared level that states them, reported as `one_electron_hf_substitution`. A different `ri_approximation` or `relativistic_hamiltonian` is still `kinetics_energy_level_contradiction`, as is a participant with more than one electron.
- **Schema and migration:** none. No new environment variable.

## Config files carry short comments (Unreleased)

- **Behaviour:** none. `docker-compose.yml`, both env templates, the Caddyfile and the shipped systemd units keep only the comments an operator needs at that line; no key, value, default or message changed. The deployment guide now notes `DB_MAX_CONNECTIONS`.
- **Schema and migration:** none. No new environment variable.

## Release 0.4.1 is the self-hosting default (Unreleased)

- **Behaviour:** the `selfhost` compose profile, the install guide and `tckdb_deploy.sh` examples default to the 0.4.1 images (`TCKDB_IMAGE_TAG`). 0.4.1 is the first release with a self-host bundle attached, and its ops scripts answer `--help` before any check.
- **Schema and migration:** none; 0.4.1 has no revision after 0.4.0's `c8e2a4f6b1d3`. No new environment variable.
- **Versions:** `tckdb-backend` 0.4.1.

## Self-hosting installs from a release bundle (Unreleased)

- **Behaviour:** `backend/scripts/ops/make_selfhost_bundle.sh <version>` writes `dist/tckdb-selfhost-<version>.tar.gz` and its `.sha256`: the compose file, both env templates, the Caddyfile, the self-host and operator scripts with their systemd units, `LICENSE`, a `README.md` and a `VERSION` file, under one `tckdb-selfhost-<version>/` directory at their repository paths. It refuses a version that differs from `docker-compose.yml`'s default image tag or `backend/pyproject.toml`, and the same tree gives the same bytes. The workflow `release-bundle.yml` attaches both files to the GitHub release of every `v*` tag, creating the release if absent, and fails rather than replace an asset already there with different bytes; a manual run builds a workflow artifact only.
- **Behaviour:** the self-host guide installs from the bundle (`curl -f`, `sha256sum -c`, `tar xzf`, then the same two commands); a git clone remains the developer route. On a server each release unpacks under `/opt` behind the symlink `/opt/tckdb`, which the example systemd units use. An upgrade unpacks the new bundle beside the old one, copies `.env.selfhosted` and `.env.db-admin` into it and moves the symlink.
- **Behaviour:** `tckdb_make_env.sh --force` keeps the compose project the old `.env.selfhosted` ran under: its `COMPOSE_PROJECT_NAME`, else the name Compose derives from the directory, and says so when that is not `tckdb`.
- **Behaviour:** `tckdb_backup.sh` finds the database the way `tckdb_deploy.sh` does: `TCKDB_DB_CONTAINER`, else the `db` service of `COMPOSE_PROJECT_NAME` (the environment's, else `TCKDB_ENV_FILE`'s), else `tckdbv2-db-1`, else `docker compose ps -q db`; the role and database come from `TCKDB_DB_USER` / `TCKDB_DB_NAME`, the env file, or the container's `POSTGRES_USER` / `POSTGRES_DB`, else `tckdb`. With only `TCKDB_BACKUP_DEST` set and `tckdbv2-db-1` present, it runs the same commands as before.
- **Behaviour:** `tckdb_deploy.sh` reads `COMPOSE_PROJECT_NAME` from `TCKDB_ENV_FILE` when the environment has none, and passes its env files to `docker compose ps`. An env file without the setting deploys as before. Examples name `tckdb_storage` and `/opt/tckdb`.
- **Schema and migration:** none.
- **Environment:** `.env.selfhosted.example` now sets Compose's own `COMPOSE_PROJECT_NAME=tckdb`. Compose starts every container, network and volume name with it, so new installs run as project `tckdb` (`tckdb_tckdb_pgdata`, `tckdb-db-1`) wherever they are unpacked, instead of a project named after the directory. Existing env files are unchanged. `tckdb_backup.sh` gains the optional `TCKDB_ENV_FILE`, `TCKDB_DB_CONTAINER`, `TCKDB_DB_USER` and `TCKDB_DB_NAME`, and reads `COMPOSE_PROJECT_NAME`.

## Operator scripts answer --help (Unreleased)

- **Behaviour:** `tckdb_deploy.sh`, `tckdb_backup.sh`, `tckdb_alert_check.sh` and `tckdb_ci_watchdog.sh` print their header comment and exit 0 when `--help` or `-h` appears anywhere in the arguments, before reading any environment variable or calling docker, curl or the network. Each header now lists its arguments, every environment variable it reads (required or default) and an example. Other arguments behave as before.
- **Schema and migration:** none. No new environment variable.

## Release 0.4.0 is the self-hosting default (Unreleased)

- **Behaviour:** the `selfhost` compose profile and `tckdb_deploy.sh` examples default to the 0.4.0 images (`TCKDB_IMAGE_TAG`). 0.4.0 adds admin deletion of approved records with an append-only audit.
- **Schema and migration:** none in this change; 0.4.0 includes revision `c8e2a4f6b1d3` (record deletion audit). No new environment variable.
- **Versions:** `tckdb-backend` 0.4.0.

## Admins can delete an approved record (Unreleased)

- **Behaviour:** `POST /api/v1/admin/record-deletions` (admin only, body `{record_type, public_ref, reason}`, 201) deletes one approved calculation, conformer observation, kinetics, network, network solve, statmech, thermo, transition-state entry or transport record, with every row it owns and its review and curation overlay rows. It is refused with 409 `record_deletion_not_approved` for a record never approved, `record_deletion_in_published_release` while a published release selects it, and `record_deletion_cited` while another record or a draft release selection cites it; `context.cited_by` lists each citer's type, public ref and column, naming the record a ref-less citer (an applied energy correction) belongs to. Nothing is cascaded. A record already deleted answers 410 `record_deleted`. Curators and depositors get 403, anonymous callers 401.
- **Behaviour:** history links are removed with the record and copied into its audit row: supersession edges in either direction, structure evidence findings about a calculation (with the adjudications settling them) and structure-determination sources pinning a calculation. A record whose successor was deleted carries a supersession notice naming the deleted ref, with `superseded_by_deleted_at`. Release selections of withdrawn releases stay as history and read `record_ref` as the deleted ref, with `record_deleted_at`. A structure determination that lost a pinned source still lists it, as `unavailable_reason` `source_deleted` with `deleted_calculation_ref` and `deleted_at`; one that states a quantity and lost every energy source is blocked in structure selection with `required_source_deleted`. A structure evidence finding whose adjudication was removed lists it under `removed_adjudications` and is in force again.
- **Behaviour:** a detail read of a deleted record, by public ref or integer id, answers 410 `record_deleted` with the deletion date; the admin's reason is only in `context.admin_supplied.reason`. `GET /api/v1/admin/record-deletions` lists the audit (paginated) and `GET /api/v1/admin/record-deletions/{public_ref}` returns one entry with its JSON copy. Release selection writers lock the selected record first, so a selection cannot land between a deletion's checks and its delete.
- **Schema and migration:** new revision `c8e2a4f6b1d3` on top of `e3b7c1a9d452`: append-only table `record_deletion` (who, when, reason, record and subject refs, JSON copy of every removed row). The accepted-science guards, `tckdb_guard_record_review`, the append-only rejecters of the overlay and history tables and `tckdb_structure_source_delete_guard` allow a DELETE (never an UPDATE) of a record's rows only when the transaction-local setting `tckdb.record_deletion` names it and its `record_deletion` row was written in the same transaction; a child row is freed only through the column that owns it. `tckdb.archive` carries `record_deletion` without its `xact_id`; a restore inserts it under the transaction-local setting `tckdb.record_deletion_restoring`, which skips the check that the named record exists and stores `xact_id` as NULL, which never permits a delete. The downgrade restores the previous function bodies and drops the table. No new environment variable.
- **Client:** `TCKDBClient.delete_record(record_type, public_ref, reason)`.
- **Versions:** `tckdb-schemas` 0.177.3, `tckdb-client` 0.211.0.

## Backend specs and root plans leave the repository (Unreleased)

- **Behaviour:** none. `backend/docs/specs/`, the root `plan.md` and `current_project_status.md` are no longer tracked; `.gitignore` lists their paths. They remain in git history. Code comments, API descriptions, published pages, `LICENSE-DATA` and `CITATION.cff` that cited them now state the fact they cited or drop the citation, including section pointers such as `(spec §3)` and "see the spec". The release runbook (`backend/docs/deployment/cutting_a_dataset_release.md`) gains a "Known operational boundaries" section carrying the two release limits that were recorded only in a spec.
- **Tests:** the guard that symbol names in the spec documents resolve is removed with the documents it checked. The release-metadata tests now read the licensing constraint and the operational boundaries from tracked files.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-schemas` 0.177.2, `tckdb-client` 0.210.2, `tckdb-mcp` 0.16.3.

## Maintainer documents leave the repository (Unreleased)

- **Behaviour:** none. Internal maintainer documents under `docs/` (decision records, plans, research, reviews, internal specs and validation write-ups) are no longer tracked; `.gitignore` and `mkdocs.yml` list their paths. They remain in git history. Published pages, code comments and API descriptions that cited them now state the fact they cited or drop the citation.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-schemas` 0.177.1, `tckdb-client` 0.210.1, `tckdb-mcp` 0.16.2.

## The catalogue lists the spellings in use that it has no entry for (Unreleased)

- **Behaviour:** `GET /scientific/methods` and `GET /scientific/basis-sets` gain `uncatalogued`: the identity keys that levels of theory with at least one shown calculation use and no catalogue entry names, in key order, each with the stored spellings and its level and calculation usage counts (the same visibility as the entries' usage, so a calculation a list read hides is not counted). A method key also states its kind (`method` or `dispersion_correction`), family and DFT rung, and the `kind` and `method_family` filters apply to it; a basis-set key has no role or family, so a `role` or `family` filter leaves the list empty.
- **Behaviour:** the `/methods` page lists them under each catalogue table as "In use, not in the catalogue", with their usage, and shows nothing when there are none.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-client` 0.210.0 (`CatalogueBrowseResponse.uncatalogued`, new type `UncataloguedKey`).

## GFN2, ωB97X-D3 and MRCI+Davidson have a method family (Unreleased)

- **Behaviour:** `method_family_classification` is at version 2. `gfn2` is `semiempirical`, `wb97xd3` is `dft` rung 4 and `mrci+davidson` is `multireference`, so a level of theory stored with one of those spellings, the method-family and DFT-rung filters over it, and the MRCI+Q catalogue card carry that family instead of `unclassified`. Every read names the classification version it used (`method_classification`). No other method name moves.
- **Schema and migration:** none. The family is derived at read time, so no catalogue row changes. No new environment variable.
- **Versions:** `tckdb-schemas` 0.177.0, `tckdb-client` 0.209.3 (its `tckdb-schemas` window is `>=0.158,<0.178`).

## The CHEMKIN and QCSchema adapters live in tckdb-adapters (Unreleased)

- **Behaviour:** `clients/python/adapters/chemkin` (`tckdb-chemkin`) and `clients/python/adapters/qcschema` (`tckdb-qcschema`) are removed; both packages, with their history, tests and fixtures, are in the tckdb-adapters repository. TCKDB no longer builds, tests or publishes them: they are gone from the version guard's `PACKAGES`, the publish workflow's choices, Python Client CI, the release-metadata tests and the non-ASCII check's targets.
- **Tests:** the CHEMKIN round trip (`tests/integration/test_chemkin_*`, `test_chemkin_serialize_stereo.py`) and the QCSchema interchange report import the packages installed from `backend/requirements-adapters.txt`, which pins both to one tckdb-adapters commit. Backend CI installs it with `pip install --no-deps -r`, so the tests run against this checkout's `tckdb-client` and `tckdb-schemas`; the tests use `require_module`, so they skip without it locally and fail on CI. `test_gate_coverage.py` checks that each backend workflow installs a requirements file a test cites.
- **Tests:** the interchange report imports the installed `tckdb_qcschema` with this checkout's `tckdb_client`. The water Hessian fixture directory holds the Psi4 environment lockfile the run used (`ENVIRONMENT.lock.txt`, the sha256 its `meta.json` records), and the report hashes that copy.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## Release 0.3.0 is the self-hosting default (Unreleased)

- **Behaviour:** the `selfhost` compose profile and `tckdb_deploy.sh` examples default to the 0.3.0 images (`TCKDB_IMAGE_TAG`). 0.3.0 carries the plain-HTTP lab-network login opt-in and the web UI's `X-Real-IP` handling, so `--access lan` and `--access https` work on the default tag; the env script warns only when `TCKDB_IMAGE_TAG` is set to 0.2.0.
- **Schema and migration:** none in this change; 0.3.0 includes revisions `a6fc04f5667e` (method and basis-set catalogue) and `e3b7c1a9d452` (path and IRC coordinate units). No new environment variable.
- **Versions:** `tckdb-backend` 0.3.0.

## Self-hosted TCKDB can be reached from a lab network or the internet (Unreleased)

- **Behaviour:** `tckdb_make_env.sh` asks who should reach TCKDB (`--access local|lan|https|cloudflare`, with `--lan-address`, `--domain` and `--acme-email`) and sets the web UI's bind address, the public URL, the deployment mode, the cookie settings, `TRUSTED_PROXY_HEADER` and `COMPOSE_PROFILES` together, then prints the start command. `make selfhost` starts the profiles the env file names. A new `caddy` compose profile serves `TCKDB_DOMAIN` over HTTPS on ports 80 and 443 with a Let's Encrypt certificate (`deploy/caddy/Caddyfile`). The database, object store and API ports stay on 127.0.0.1 in every option.
- **Frontend image:** nginx believes `X-Real-IP` only from the container's own networks (a proxy on the host or beside it) and replaces it with the client's address otherwise. Before, it passed any client-sent value on, so with `TRUSTED_PROXY_HEADER=X-Real-IP` and the web UI as the edge a client could choose its own rate-limit key.
- **Images:** lab-network and Caddy access need images newer than 0.2.0 (the plain-HTTP cookie opt-in and the `X-Real-IP` handling above); the script and the Self-host page say so. The compose default tag is unchanged.
- **New environment variables:** `TCKDB_WEB_BIND`, `TCKDB_DOMAIN`, `TCKDB_ACME_EMAIL`, `TCKDB_TLS`, `TCKDB_HTTP_PORT`, `TCKDB_HTTPS_PORT`; `COMPOSE_PROFILES` is now written to `.env.selfhosted`.
- **Schema and migration:** none.
- **Docs:** the Self-host page's "Make it reachable" section has a recipe per option; the production checklist, Lab server and Public server pages follow it.

## Path-search and IRC coordinates carry a unit (Unreleased)

- **Behaviour:** a path-search result states the unit of its points' `path_coordinate` (`path_coordinate_unit`) and an IRC result the unit of its points' `reaction_coordinate` (`reaction_coordinate_unit`), from `angstrom`, `bohr`, `amu_half_bohr`, `amu_half_angstrom`, `fraction` and `step`. Both are optional on upload and null on read when not recorded; existing rows are null. A `fraction` coordinate outside [0, 1] or a non-whole `step` coordinate is refused (422).
- **Behaviour:** `GET /scientific/calculations/{ref}/path-search` and `/irc`, `include=path_search` / `include=irc` on calculation reads, and `GET /calculations/{id}/path-search-result` / `irc-result` return the unit.
- **Behaviour:** TCKDB's ORCA log parser states `angstrom` for an NEB path summary with a `Dist.(Ang.)` column and no unit for the NEB-TS table, which has no distance column. ORCA's IRC summary has no coordinate column, so it states none.
- **Behaviour:** the site labels the path-search and IRC axes and the path facts with the unit when one is recorded ("distance along the path, Å", "3.76 Å along the path") and keeps the "as deposited" wording when none is.
- **Schema and migration:** new revision `e3b7c1a9d452` on top of `a6fc04f5667e`: enum `path_coordinate_unit` and nullable columns `calc_path_search_result.path_coordinate_unit` and `calc_irc_result.reaction_coordinate_unit`, no default and no backfill. No new environment variable.
- **Versions:** `tckdb-schemas` 0.176.0, `tckdb-client` 0.209.2.

## Python packages publish to PyPI from a release tag (Unreleased)

- **Behaviour:** `.github/workflows/publish-python.yml` publishes one distribution per tag `<dist-name>-v<version>` (`tckdb-schemas`, `tckdb-client`, `tckdb-chemkin`, `tckdb-qcschema`, `tckdb-mcp`). It refuses a tag whose version differs from the package's `pyproject.toml` or whose commit is not on `main`; builds the sdist and wheel; runs `twine check --strict`; installs the wheel into a clean environment with the first-party packages it requires, built from the same commit, and imports it; publishes to TestPyPI; and, for a pushed tag only, publishes to PyPI. Uploads use trusted publishing in the GitHub environments `testpypi` and `pypi`; no secret is stored. A manual run builds the chosen package and publishes to TestPyPI only.
- **Behaviour:** `backend/scripts/python_release.py` resolves a tag to its package with `check_package_version_bump.PACKAGES` and runs the install check; `backend/tests/scripts/test_publish_python_workflow.py`, run by the repo gate, pins the workflow's package list to `PACKAGES` and the shape of the publish jobs.
- **Behaviour:** Python Client CI gains a job that builds all five distributions and runs `twine check --strict` on them, and runs on changes under `integrations/mcp/`.
- **Docs:** the maintainer runbook is `backend/docs/deployment/publishing_python_packages.md` (trusted-publisher values, tag scheme, release order, TestPyPI dry run).
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## tckdb-client declares pydantic; client and schemas link the documentation site (Unreleased)

- **Packaging:** `tckdb-client` declares `pydantic>=2.6`, which its builders import directly; it used to arrive only through `tckdb-schemas`. The `Documentation` URL of both packages is https://tckdb.github.io/TCKDB/, and the schemas README links its changelog by its full address, so the link works on PyPI.
- **Schema and migration:** none. No new environment variable. No behaviour changed.
- **Versions:** `tckdb-client` 0.209.1, `tckdb-schemas` 0.175.3 (metadata and text only; the client's `tckdb-schemas` window `>=0.158,<0.176` is unchanged and contains 0.175.3).

## tckdb-mcp carries a licence file and working project links (Unreleased)

- **Packaging:** `tckdb-mcp` declares `license = "MIT"` with `license-files` and ships the MIT `LICENSE` in its wheel and sdist (it used the deprecated `license = { text = "MIT" }` table and shipped no licence text). Its `project.urls` point at `https://github.com/TCKDB/TCKDB` and `https://tckdb.github.io/TCKDB/`; they named `github.com/tckdb` and `github.com/tckdb/tckdb_v2`, which do not exist. Python 3.13 is listed in the classifiers, the sdist leaves out the tests, and the build needs setuptools 77 or later.
- **Docs:** the package README's links are absolute, so they work on its PyPI page, and it gives `pip install tckdb-mcp` alongside the editable install.
- **Schema and migration:** none. No new environment variable. No tool or behaviour changed.
- **Versions:** `tckdb-mcp` 0.16.1.

## tckdb-qcschema carries the metadata a PyPI release needs (Unreleased)

- **Behaviour:** `tckdb-qcschema` requires `tckdb-client>=0.208,<0.209` and `tckdb-schemas>=0.175,<0.176`; they were floors without a ceiling (`>=0.160.0`, `>=0.131.0`). It declares `numpy>=1.26` and `pydantic>=2.6`, which it imports directly and used to get only through `qcelemental`.
- **Packaging:** the distribution declares its README (its PyPI description) and carries the MIT `LICENSE` (`license = "MIT"` with `license-files`), authors, classifiers, project URLs and `py.typed`; the sdist leaves out the tests and fixture scripts. The build needs setuptools 77 or later. The README's install line is `pip install tckdb-qcschema`.
- **Tests:** `tests/test_package_version.py` fails when `__version__` and the pyproject version disagree.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-qcschema` 0.9.7.

## The API reads backend/.env, and the example units start where the docs install them (Unreleased)

- **Behaviour:** `Settings` reads `backend/.env` when it exists, resolved from the backend directory, not the working directory; a variable set in the environment wins, and keys that are not settings are ignored. `uvicorn main:app` (`make api`, the example `tckdb-api.service`) also loads the file into the process environment without overriding it, so `S3_*` and `TCKDB_INLINE_WORKER` come from it too. The API image contains no `.env` (`.dockerignore`) and its entry point is `app.api.app:create_app`, so containers are unchanged.
- **Behaviour:** `check_selfhosted_deployment.sh` checks secrets only when the env file's `DEPLOYMENT_MODE` is not `local` (unset is `local`), as the API's startup checks do, and says so in its output.
- **Ops:** `examples/deployment/systemd/tckdb-backup.service` creates `/var/backups/tckdb` as root before the dump (`ExecStartPre=+`); `tckdb-api.service` uses `Wants=docker.service` instead of `Requires=`, so it starts on a host without Docker.
- No schema or migration change. No new environment variable. No distributed package changed.

## The method and basis-set catalogue is readable (Unreleased)

- **Behaviour:** `GET /scientific/methods` and `GET /scientific/basis-sets` list the whole catalogue in key order, unpaged (filters: `kind` and `method_family`; `role` and `family`). `GET /scientific/methods/{handle}` and `GET /scientific/basis-sets/{handle}` return one entry and the levels of theory that use it. The handle is the `mcat_`/`bcat_` ref or any spelling that keys to the entry (`gfn2`, `def2tzvp`, `aug-cc-pVTZ/C`), and an unknown handle is a 404 `handle_not_found`. A card carries the entry's key and every key that names it, its short and full name, description, kind or role, family (a method's family and DFT rung are derived from the method-family classification), its references (DOI only when the registry resolved the citation), the stored spellings that key to it, and usage (levels of theory and calculations the read profile shows, derived at read time). Public refs only; nothing is ranked.
- **Behaviour:** `include=catalogue` on `GET /scientific/level-of-theories/{ref}`, `/search` and `/browse` adds a `catalogue` section with the method, dispersion, basis, aux-basis and CABS cards the level's spellings key to (`null` where a spelling keys to none). With the token, `available_sections.has_catalogue` says whether any does; without it the flag is `null` and the read costs no extra statement.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-client` 0.209.0 (`browse_methods`, `get_method`, `browse_basis_sets`, `get_basis_set`).

## A method and basis-set catalogue names what a level of theory's spellings are (Unreleased)

- **Behaviour:** new curated reference tables say what a stored method, dispersion or basis-set spelling names: `method_catalogue` (22 entries: 20 methods, 2 dispersion corrections) and `basis_set_catalogue` (15 entries), each with a short name, full name, one definitional sentence, and the articles that define it (45 `literature` rows, Crossref-resolved, `title_source = resolved_metadata`, with their authors in order). An existing citation of a seeded DOI is reused, also when its DOI carries a `doi:` prefix; one whose title was not registry-resolved takes the seed's Crossref fields and authors, and a registry-resolved one is left as it stands. `GET /literature` on a fresh database lists these 45 rows. Entries are keyed by the existing identity keys; `*_catalogue_key` lets several keys name one entry, so `gfn2` and `gfn2-xtb` both reach GFN2-xTB. `level_of_theory` and `lot_hash` are unchanged. No read route serves the catalogue yet.
- **Behaviour:** the seed lives in `backend/app/data/catalogue/` (`methods.yml`, `basis_sets.yml`, `literature.yml`). `backend/scripts/ops/load_method_catalogue.py` compares the database with the seed (dry run by default), `--apply` writes the differences, and `--check` exits 1 when they differ. A second `--apply` changes nothing.
- **Behaviour:** an archive restore treats the catalogue rows, their literature and its authors as migration seeds, like `reaction_family`.
- **Schema and migration:** new revision `a6fc04f5667e` on top of `a7c3e1f5b942`: six tables (`method_catalogue`, `method_catalogue_key`, `method_catalogue_literature`, `basis_set_catalogue`, `basis_set_catalogue_key`, `basis_set_catalogue_literature`) and three enums (`catalogue_method_kind`, `basis_set_role`, `catalogue_reference_role`). The upgrade fills them from the seed. The downgrade drops them and keeps the literature and author rows. New public-ref prefixes `mcat_` and `bcat_` (content-derived from the key). No new environment variable. No distributed package changed.

## Public reads and pages carry a literature DOI only when the registry resolved it (Unreleased)

- **Behaviour:** the `doi` of a literature citation embedded in a scientific record (`LiteratureSummary`) and of `GET /scientific/literature/{ref}` (`identifiers.doi`) is served only when the row's metadata was resolved from the DOI registry (`title_source = resolved_metadata`); it is `null` for a depositor-supplied or unrecorded origin. The network CHEMKIN export writes a DOI beside its literature ref under the same rule.
- **Behaviour:** the site prints a registry-resolved DOI after the citation as a `https://doi.org/<doi>` link. A depositor-typed DOI is still never printed.

## tckdb-chemkin installs and imports from its own wheel (Unreleased)

- **Behaviour:** `tckdb-chemkin` declares `rdkit>=2024.3`, so `pip install tckdb-chemkin` followed by `import tckdb_chemkin` works in a clean environment. Without it the import failed with `ModuleNotFoundError: rdkit`. An environment with conda's RDKit already satisfies the requirement.
- **Behaviour:** the `tckdb-client` requirement is the window `>=0.208,<0.209`; it was unbounded.
- **Packaging:** the distribution carries a README (its PyPI description), the MIT `LICENSE` (`license = "MIT"` with `license-files`), authors, classifiers, project URLs and `py.typed`, and the sdist leaves out the tests. The build needs setuptools 77 or later.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-chemkin` 0.7.5.

## tckdb_deploy.sh deploys onto any compose project (Unreleased)

- **Behaviour:** the pre-deploy backup runs `pg_dump` as `DB_ADMIN_USER` (from `TCKDB_MIGRATION_ENV_FILE`, else `TCKDB_ENV_FILE`, else the db container's `POSTGRES_USER`) on `DB_NAME` (from `TCKDB_ENV_FILE`, else the container's `POSTGRES_DB`), each defaulting to `tckdb` as before. A stack built from the templates, whose administrator is `tckdb_admin` and appears only in the operator file, no longer fails the backup with `role "tckdb" does not exist`.
- **Behaviour:** unless `TCKDB_DB_CONTAINER` / `TCKDB_DB_NETWORK` are set, the database container and network come from `COMPOSE_PROJECT_NAME`, else `tckdbv2-db-1` / `tckdbv2_default` when that container exists, else `docker compose ps -q db` and its project's `_default` network.
- **Behaviour:** `--check` prints one value per line; it printed both a value and its fallback (`inactive` and `n/a`) for the systemd unit, the container and its networks. Usage text names the tags CI publishes (`0.2.0`, `sha-<commit>`) and says that a `selfhost`-profile stack upgrades through compose instead.
- **Schema and migration:** none. No new environment variable (`COMPOSE_PROJECT_NAME` is Docker Compose's own). No distributed package changed.

## TCKDB self-hosts with one compose command from the published images (Unreleased)

- **Behaviour:** `docker compose --env-file .env.selfhosted --env-file .env.db-admin --profile selfhost up -d` (or `make selfhost`) runs the published `laxzal/tckdb-api` and `laxzal/tckdb-frontend` images: a one-shot `init` service provisions the database roles, migrates, checks the roles and creates the first administrator, then `tckdb-api` and `frontend` start on loopback ports. Without the profile, compose still starts only `db` and `seaweedfs`.
- **Behaviour:** `backend/scripts/ops/tckdb_make_env.sh` writes `.env.selfhosted` and `.env.db-admin` with every secret generated (mode 600), asks only for deployment mode, public URL, proxy header and administrator, takes the administrator password from `TCKDB_BOOTSTRAP_PASSWORD` when set, and refuses to overwrite without `--force`. `bootstrap_admin.py` reports a new user without a password as an error (exit 2) instead of a traceback.
- **Behaviour:** in `shared_private` and `hosted_public` the API refuses to start while `DB_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` or `PAGING_CURSOR_KEY` is empty or a `change-me` placeholder; `init` and `check_selfhosted_deployment.sh` refuse the operator secrets too.
- **Behaviour:** `shared_private` accepts `SESSION_COOKIE_SECURE=false` when `SESSION_COOKIE_ALLOW_PLAIN_HTTP=true`, for a lab network served over plain HTTP, where browsers drop a Secure cookie and login fails. `hosted_public` still refuses it.
- **Behaviour:** `.env.selfhosted.example` defaults to `DEPLOYMENT_MODE=shared_private` with `TRUSTED_PROXY_HEADER` unset, and lists the values to set first. The `worker` service runs the published image and gets the object store's address and keys. The object store's loopback ports follow `S3_PORT` / `S3_CONSOLE_PORT`.
- **Behaviour:** `check_selfhosted_deployment.sh` reads Alembic's revision from the `tckdb-api` container when one runs, fails unless it is exactly one revision at head, takes `-p` / `COMPOSE_PROJECT_NAME`, and reads `DB_NAME` / `DB_USER` from the env file.
- **Schema and migration:** none. New environment variables: `TCKDB_IMAGE_TAG`, `TCKDB_WEB_PORT`, `S3_PORT`, `S3_CONSOLE_PORT`, `SESSION_COOKIE_ALLOW_PLAIN_HTTP`, and `COMPOSE_ADMIN_ENV_FILE` for the check script. The existing `TCKDB_BOOTSTRAP_USERNAME` / `TCKDB_BOOTSTRAP_EMAIL` / `TCKDB_BOOTSTRAP_PASSWORD` now sit in `.env.db-admin`, where `init` reads them. No distributed package changed.

## Read filters match software, workflow-tool and scheme names in any case, and DOIs in any link form (Unreleased)

- **Behaviour:** a `software` or `workflow_tool` filter on the scientific searches, analytics, select endpoints and `/scientific/meta/*-versions`, and the `name` filter on `GET /software` and `software_name` on `GET /calculations`, now find the row stored as `Psi4` when asked for `PSI4` or ` psi4 `: names are compared by the key their public ref uses. They used to return nothing.
- **Behaviour:** the energy-correction-scheme `name` filter (scientific search and `GET /energy-correction-schemes`) compares trimmed and case-folded, and the `doi` filter on `GET /literature` finds the row stored under the bare DOI when given a `dx.doi.org` link.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## Energy-correction scheme names that differ only in case resolve to one scheme (Unreleased)

- **Behaviour:** an upload naming a correction scheme `cbs-qb3 aec` when `CBS-QB3 AEC` is stored with the same identity now reuses that scheme and its stored spelling. It used to fail with a 409 that aborted the whole upload. The scheme is looked up by its public ref, then by its identity columns; the insert runs in a savepoint, so losing a concurrent-insert race adopts the winner's row.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## A DOI written as a `dx.doi.org` link resolves to the citation stored under the bare DOI (Unreleased)

- **Behaviour:** an upload citing `https://dx.doi.org/10.1000/ABC` (or `HTTPS://DOI.ORG/10.1000/abc`) when `10.1000/abc` is already stored now reuses that literature row. It used to fail with a 409. Literature is looked up by the key its public ref uses, in the upload resolver and in the contribution-bundle dry run.
- **Behaviour:** a new DOI is stored and looked up at Crossref as the bare DOI whatever its spelling: the `doi:` prefix and the `http(s)://(dx.)doi.org/` prefixes are removed in any case. A `dx.doi.org` link or an upper-case prefix used to be stored with the prefix, and its Crossref lookup failed, so the typed title was kept; `Doi:10.1000/abc` was stored as `doi:10.1000/abc`, a second row beside the bare DOI's. Stored rows are not rewritten.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## The CHEMKIN adapter converts KELVINS and EVOLTS activation energies with exact constants (Unreleased)

- **Behaviour:** `tckdb-chemkin` converts an Ea given in `KELVINS` with R = 8.314462618 J mol⁻¹ K⁻¹ and one given in `EVOLTS` with 96.48533212331 kJ mol⁻¹ per eV, the values the CHEMKIN export uses. It used 8.31446 and 96.485, which moved such an Ea by 3 parts in 10⁷ and 3 parts in 10⁶ on a round trip.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-chemkin` 0.7.4.

## Software and workflow-tool names that differ only in case resolve to one row (Unreleased)

- **Behaviour:** an upload naming `PSI4` (or ` psi4 `) when `Psi4` is already stored now reuses that software row and its stored spelling. It used to fail with a server error. Software is looked up by its public ref, in the upload resolver and in the contribution-bundle dry run, which reports the stored name.
- **Behaviour:** the same holds for workflow tools: an upload naming `GeomeTRIC` when `geomeTRIC` is stored reuses that row instead of failing.
- **Behaviour:** an execution-environment manifest naming the software or workflow tool in another case is accepted instead of refused as not matching its stored content.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## The QCSchema interchange report passes when the database spells the method or basis differently (Unreleased)

- **Behaviour:** the report compares the exported `input_data.specification.model.basis` and `.method` to the fixture's by TCKDB's identity key, so a level of theory already stored under another spelling (`B3LYP`, `Def2TZVP`) and reused by the round trip no longer fails `loss_list_complete`; a different basis set or method still does. The two paths are listed under `loss_list.compared_by_identity_key`.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## CHEMKIN export writes rate parameters to nine significant figures (Unreleased)

- **Behaviour:** the CHEMKIN export (`POST /scientific/export/chemkin` and the network export) writes A, n, Ea, the falloff, Troe, SRI, PLOG and Chebyshev coefficients and the third-body efficiencies to nine significant figures (`1.45978000E+03`), the precision of the NASA cards, so Cantera's k(T) from the file matches the stored fit to the rounding of those digits.
- **Behaviour:** Ea is converted to cal/mol with the exact kJ-to-cal factor (1000 / 4.184) in both exports.
- **Behaviour:** reaction lines may be longer than 80 columns; Cantera reads them.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## The paper snapshot build and its generators leave this repository (Unreleased)

- **Behaviour:** `scripts/paper_snapshot/`, `backend/scripts/paper/` and `qcschema_interchange_report.paper_generator` are removed; they are maintained in DanaResearchGroup/TCKDB-Paper. The publication deposit commands are unchanged.
- **Schema and migration:** none. No new environment variable. No distributed package changed.

## The publication deposit command takes its generators from `--generators` (Unreleased)

- `build_publication_deposit.py build` requires `--generators module:attr` and `--generator-root`, and refuses without either; the deposit's `scripts/` holds the registry's package tree and `REPRODUCE.md` step 4 runs it from there with bytecode kept out of the deposit. The generator runner is now `backend/scripts/ops/generate_expected_outputs.py --generators module:attr`.

## Stable order for record links, a calculation's artifact links and release artifact lines (Unreleased)

- **Behaviour:** a submission's record links, the artifact links written for a calculation's artifacts, and the lines of a release's selected-record, candidate and review-history files follow integer ids, so two databases built by the same sequence of uploads hold the same rows in the same order. Release lines were ordered by public ref, which is random per database.
- **Behaviour:** a release frozen before this change can report live divergence (its re-rendered files differ in line order) until it is re-cut; `verify_release` is unaffected.
- **Schema and migration:** none.

## Outbound User-Agent names the project (Unreleased)

- **Behaviour:** requests to Crossref and CCCBDB send `TCKDB/<version> (+https://github.com/TCKDB/TCKDB)` (the CCCBDB form resolver wraps it as `Mozilla/5.0 (compatible; TCKDB/<version>; +https://github.com/TCKDB/TCKDB; mode=form-resolver)`); setting `TCKDB_CONTACT_EMAIL` adds `; mailto:<address>`, which the CCCBDB diagnostics report never records. Test fixtures and docs carry no personal paths or addresses.
- **Schema and migration:** none. New optional environment variable `TCKDB_CONTACT_EMAIL`.
- **Versions:** `tckdb-qcschema` 0.9.6 (the mapping report's `retained_only` list is now sorted, so output does not depend on hash order).

## Reaction-entry reads carry `deposit_position` (Unreleased)

- **Behaviour:** the reaction-entry summary in `GET /scientific/reactions/search`, `GET /scientific/reactions/browse` and `GET /scientific/reaction-entries/{id}/full` gains `deposit_position`, a 1-based integer: the entry's place among all entries of the same reaction, ordered by `(created_at, id)`. It is computed over every entry of the reaction, so it ignores the read filter, paging, the hidden-by-default rule and review status: a hidden entry leaves a gap, a later page reports the global number, and a review change never renumbers.
- **Kinetics read:** each record's `reaction` block in `GET /scientific/kinetics/search` carries the same `deposit_position` for its entry, so every record can name its version whatever page it is on. Each cited calculation in `GET /scientific/reaction-entries/{id}/energy-profile` (`cited_by_kinetics[].calculations[]`) gains `level_of_theory`, the structured level summary (including its qualifiers), beside `level_of_theory_ref`.
- **Schema and migration:** none. No new environment variable.
- **Versions:** no distributed package changed.

## Source prose describes behaviour for any producer (Unreleased)

- **Behaviour:** none. Comments, docstrings, OpenAPI field descriptions and the generated producer contract no longer explain TCKDB behaviour in terms of one workflow tool: a rule is stated for any producer, ARC is named only as one example among others or as a plain source citation, and code that parses real software tokens is unchanged. The species browse `workflow_tool` filter description now reads "e.g. 'ARC' or 'TorsionDrive'".
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-schemas` 0.175.2 and `tckdb-client` 0.208.2 (text only); `tckdb-qcschema` 0.9.5 (comments only).

## A test guards against decision narrative in source text (Unreleased)

- **Behaviour:** one user-facing message is reworded; no change to when it fires: the QCSchema adapter's unsupported-driver refusal now ends "other atomic drivers are not supported (a scan is imported as a TorsionDriveResult via tckdb_qcschema.scan.build_scan_bundle_payload)" instead of naming a work package. The new test, `backend/tests/invariants/test_no_decision_narrative.py`, lists the tracked files under `backend/app`, `backend/scripts`, `backend/tests`, `schemas/python`, `clients/python` and `frontend/src` with `git ls-files` and fails on design-record pointers, links into decision-record folders, manuscript-folder paths, an owner's name, owner-decision wording, issue, pull-request and review-finding ids, and phase, work-package and chunk labels, naming each hit as `path:line: [pattern] matched text`. The repo gate workflow runs it on every pull request. Wording fixes elsewhere remove the remaining hits (comments, docstrings and fixture notes).
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-qcschema` 0.9.4 and `tckdb-chemkin` 0.7.3 (text only apart from the one message).

## Package changelogs, docs and sources in `tckdb-schemas` and `tckdb-client` describe behaviour only (Unreleased)

- **Behaviour:** two refusal and error messages are reworded; no change to when they fire (the builder's dependency-role error and the QCSchema adapter's scan-coordinate refusal). Both package changelogs describe each change by its behaviour, without issue, pull-request or design-record references, and list each version once; the generated producer contract carries the same changelog. Comments, docstrings, docs, examples and test names in `schemas/python` and `clients/python` state the rule without history. The scan-coordinate refusal message in the QCSchema adapter no longer cites a design record.
- **Schema and migration:** none. No new environment variable.
- **Versions:** `tckdb-schemas` 0.175.1 (no wire change); `tckdb-client` 0.208.1 (one reworded message); `tckdb-qcschema` 0.9.3 and `tckdb-chemkin` 0.7.2 (comments and one reworded message).

## Curators name species, and an operator loads reviewed names (Unreleased)

- **Behaviour:** `POST /api/v1/curation/species-names` (curator or admin) gives a species a searchable name from `{species_ref, name, kind}`, and `POST /api/v1/curation/species-names/{name_ref}/retire` retires one, recording who created and who retired it (`created_by`, `retired_by`: username, full name, ORCID, affiliation). Both take public refs only. A name is 1 to 128 characters from the same set the name search accepts (`species_name_invalid`, 422); a live name with the same normalised form on the same species is refused (`species_name_duplicate`, 409). A retired name stays retired, and adding the same name again creates a new live row. Retiring twice returns the first retirement. An unknown or malformed ref is a plain 404; a name added through a merged species' ref lands on the surviving species. `backend/scripts/names/import_species_names.py` reads the PubChem review JSON or a reviewed CSV (InChIKey, or SMILES with charge and multiplicity; name; kind; record key; retrieval time) and shares one write core between them. It reports and writes nothing unless `--commit` is given, writes a row only when exactly one live species matches (reporting `identity_conflict`, `species_ambiguous`, `provenance_missing` and the like otherwise), resolves SMILES the way an upload does, and makes no network connection. A CSV load names its external source with `--source` and `--source-release`. `--propose-from-cccbdb` lists names held in stored CCCBDB observations as CSV and writes nothing.
- **Schema and migration:** revision `a7c3e1f5b942` adds `species_name.retired_by_user_id` (nullable, references `app_user`) and a check that a retirer is set only on a retired name; the column is null when the name is live or no retirer is recorded. No new environment variable.
- **Versions:** `tckdb-client` 0.208.0 (two rejection codes, two parity-ledger rows, schemas requirement widened); `tckdb-schemas` 0.175.0.

## Code comments, docstrings and test text describe behaviour only (Unreleased)

- **Behaviour:** none. Comments, docstrings, fixture notes and the rubric pin ledger in `backend/app`, `backend/tests` and `frontend/src` state current behaviour without issue, pull-request, design-record or phase references; frontend test accounts use a neutral name.
- **Schema and migration:** none. No new environment variable.
- **Versions:** no package version changes.

## Script help, test names and site text describe behaviour only (Unreleased)

- **Behaviour:** script `--help` and printed text, test names and assertion messages, and site wording state current behaviour without design-record, issue or date references. `backend/scripts/bulk_load_arc.py` takes its source directory from `--src` or the new `TCKDB_ARC_RUNS_DIR` environment variable and exits 2 naming both when neither is set. A review stamped with version 0 reads "(no version recorded)".
- **Schema and migration:** none. New environment variable: `TCKDB_ARC_RUNS_DIR`.
- **Versions:** `tckdb-client` 0.207.0 (help text and docstrings only); `tckdb-schemas` 0.174.5.

## API messages and summaries state rules without design-record references (Unreleased)

- **Behaviour:** refusal and warning messages, the code catalogue notes, OpenAPI descriptions, the glossary and the CCCBDB importer's help text and User-Agent state the rule in the present tense, without design-record, issue, phase or date references. The artifact download route's summary reads "Download Artifact" (it was "Download Approved Artifact"); any authenticated caller may download any stored artifact, and the operation id is unchanged. The `tckdb-schemas` README points to the package changelog (`schemas/python/tckdb-schemas/CHANGELOG.md`), which now also holds the entries for 0.23.0 to 0.34.0 that the README used to carry. No error code, field, route or condition changes.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-schemas` 0.174.4 (no client change).

## The migration chain is one revision (Unreleased)

- **Behaviour:** none. `alembic upgrade head` on an empty database builds the same schema and seed rows from a single revision, `d5b8e2f4a916`; `alembic downgrade base` removes them. Revision ids that no longer exist are removed from comments, docs and tests. The OpenAPI descriptions of the two ML export routes lose a sentence that cited a revision, and the contribution-bundle example carries `schema_version` `d5b8e2f4a916` (the field is a free-form string that nothing reads).
- **Schema and migration:** none; the schema and seed data are identical, and a database already at `d5b8e2f4a916` needs no action. No new environment variable. **Versions:** `tckdb-schemas` 0.174.3 (no client change).

## The scientific check register is slimmed (Unreleased)

- **Behaviour:** the scientific check register lists each check's code, rule, tier, enforcement and repair; justification text was removed. The `adr` and `tier_rationale` fields and the enforcement `note` text are gone from the register and its generated document, and the producer contract quotes the shorter text. Checks and entry numbers are unchanged.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-schemas` 0.174.1.

## Decision narrative removed from the API, workflows and chemistry modules (Unreleased)

- **Behaviour:** none. Comments and docstrings in `backend/app/api`, `workflows`, `chemistry`, `importers` and related modules now state behaviour only. Route descriptions in the OpenAPI document and `PRODUCER_CONTRACT.md` are reworded accordingly.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-schemas` 0.173.1 (no client change).

## A one-electron participant's Hartree-Fock energy under a correlated kinetics level (Unreleased)

- **Behaviour:** a kinetics record's declared energy level is now accepted when a linked reactant or product energy has the method `hf` (any case; `uhf`, `rhf`, `rohf` and `hartree-fock` are other methods and are not exempt) for a participant with exactly one electron (atomic numbers of the stored SMILES minus the stored charge; H, D, T and He+ count, H- does not) and every other identity field but spin equals the declared level's, where it was refused as `kinetics_energy_level_contradiction`. The accepted record carries the warning `one_electron_hf_substitution`, naming the calculations and, for an F12 declared level, that the CABS singles correction is absent from them. `/uploads/kinetics` and bundle import find such a calculation as the participant's energy at the declared level. The exemption needs at least one link at the declared method: when every link is such a Hartree-Fock energy the ordinary rule applies. The declared method must be a wavefunction or multireference method (a density functional, a composite recipe such as G4, or an unclassified method such as `ccsd(t)-f12/ri` gets no exemption). A declared composite scheme is never exempted. On `/uploads/kinetics`, the Hartree-Fock calculation of a one-electron species is used only when none of its calculations matches the declared level exactly. A two-electron participant, another basis, auxiliary basis or CABS basis, or another method at one electron is still a contradiction.
- **Schema and migration:** none. No new environment variable.

## Decision narrative removed from the tau modules (Unreleased)

- **Behaviour:** none. Comments and docstrings in the Hessian-method and stationary-point modules of `tckdb-schemas` now state behaviour only.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-schemas` 0.172.1 (within the client's existing `<0.173` window; no client change).

## Every box in "Where this record sits" opens something (Unreleased)

- **Behaviour:** on a molecule version page, "Calculations" opens the "Calculations of this shape" section (it says "N found, listed by shape"), and "Reactions with this molecule" opens the reactions list filtered to the molecule when there are several. Several networks have no list yet, so that box stays text and says "not listed yet". On the other record pages, a level of theory without a page and a "more molecule versions" box the entry cannot list say "no page yet" or "not listed yet" instead of looking clickable.
- **Schema and migration:** none. No new environment variable.

## Search molecules by name (Unreleased)

- **Behaviour:** the home search and the header search accept a name such as "water". Text that is not a formula, SMILES, InChI, InChIKey or TCKDB reference is searched by name. While typing (after 300 ms, 2 or more characters) the molecule box lists up to 8 prefix matches, each as name and formula with "from PubChem" on an imported name, followed by "Alphabetical, not a ranking"; the list follows the combobox pattern (arrow keys, Enter opens the highlighted molecule, Esc closes) and the count is announced. Enter without choosing an option runs an exact name search: one hit opens that molecule, several are listed, none says so. Text the name rules reject is never sent, a changed query cancels the request before it, results are kept for the session, and after a 429 no name request is sent until the retry time. The "Try" examples include "water".
- **Schema and migration:** none. No new environment variable.

## Dependency graph edges are continuous lines (Unreleased)

- **Behaviour:** in the calculation dependency graph, edge labels no longer cover any part of a line, so every edge reads as one line from parent to child with its arrowhead at the child, in both the wide and the narrow layout.
- **Schema and migration:** none. No new environment variable.

## Species names from PubChem (Unreleased)

- **Behaviour:** two operator scripts load common and systematic names. `backend/scripts/names/fetch_pubchem_names.py` reads a species list (a JSON file, or the public species browse with `--from-api`, GET only), asks PubChem PUG REST for each InChIKey (only the key is sent; 4 requests a second at most, 10 s timeout, a bounded retry on 503, responses over 1 MB refused) and writes a review file, rewritten every 25 InChIKeys: one row per species and name (PubChem Title as `common`, IUPACName as `systematic`) with kind, CID, PubChem URL and retrieval time, plus a `skipped` section. Only a PubChem compound with one covalent unit and the species' charge is a candidate. An InChIKey is skipped when PubChem has no match or several candidate CIDs, when several species share it, when the SMILES has several components, when the lookup fails, or when a name fails the name rules (length, characters, no letter or digit). `backend/scripts/names/import_species_names.py` loads a reviewed file inside the API container: it reports only unless `--commit` is given, requires the species ref to exist, not be merged, still have the row's InChIKey and share it with no other live species, and writes `offline_import` names pointing at one shared `external_source` row (`PubChem Compound` / `rolling`), with the CID in `external_record_key` and the fetch time in `retrieved_at`. A name the species already has (live or retired, curated or imported) is skipped, so a re-run writes nothing new. Name search never calls PubChem. The steps are in `docs/deployment/production_checklist.md`. The name-search response is unchanged; showing the CID or a PubChem link there is not done. The versioned-names scan ignores SVG path data in frontend string literals.
- **Schema and migration:** `species_name` gains nullable `external_record_key` (text) and `retrieved_at` (timestamp), with two CHECK constraints: an `offline_import` name has `external_source_id`, `external_record_key` and `retrieved_at`; a `curated` name has no record key or retrieval time (revision d5b8e2f4a916, [schema](backend/schema.dbml); upgrade and downgrade; the table is empty on every deployed database). No new environment variable.

## The "Where this record sits" map on every record page (Unreleased)

- **Behaviour:** calculation, conformer group, conformer observation, geometry, transition state, reaction, level-of-theory and network pages show the same "Where this record sits" map in the side column as the molecule, molecule version and reaction entry pages, with the same drawing for the mouse and the same list for keyboards, screen readers and phones. Each page names only what it already holds: a calculation shows its molecule version or transition state (and reaction version), conformer group and observation, geometries, related calculations and level of theory; a conformer group its molecule version, observations, calculations, geometries and the thermochemistry and rate records that use it; an observation its group, molecule version, calculations and geometries; a geometry its owner and the calculations that produced or took it as input; a transition state its reaction version, the molecule versions on either side and its calculations; a reaction two of its reaction entries (and how many more) with the molecule versions of the first; a level of theory the calculations run at it, its composite recipe, correction schemes and frequency scale factors; a pressure-dependent network its molecule versions, reaction versions and solves. Counts open the section of the page that lists them. The map makes no extra requests.
- **Schema and migration:** none. No new environment variable.

## Shorter text in shared pieces, home and molecule pages (Unreleased)

- **Behaviour:** the home page, molecule page and molecule version page carry fewer words: shorter ledes, order notes and card text; no section intros on the version lists, "Other versions" or "Calculations of this shape"; no "Where to go next" block; the relative-energy pickers appear only when a molecule version has more than one shape; a level repeated across a source line is printed once. Bonds, orders and rounding are worded in one short line each, and keep their not-a-ranking and "stored atoms and positions only" statements. The guide gains short entries for observations, reaction entries, how lists are ordered, geometry sharing, energy profiles, transition-state checks, level-of-theory identity, what a level carries, correction schemes, composite recipes, staged optimisations, how a molecule is drawn, relative energies and "not recorded". A section intro over 15 words is refused in tests. The home sections below the hero use the page width and side padding of the other pages. The cited-energies table on a transition state page fits at desktop width.
- **Schema and migration:** none. No new environment variable.

## Shared applied energy corrections are reused (Unreleased)

- **Behaviour:** an upload whose applied energy correction has the same target, source conformer and calculation, scheme or frequency scale factor, role and temperature as a stored one reuses that row and links it to the new submission, instead of failing the whole upload with a generic 409. The stored and incoming totals, converted to hartree, must agree within 1e-10, and the component rows must match: kind, key and multiplicity exactly, parameter value within 1e-10 and contribution within 1e-10 hartree; otherwise the upload is refused with `applied_energy_correction_value_conflict` (422), whose context names the record kind, role, target and scheme public refs, the stored and sent totals with their units, and which of value and components differ, and whose sentence says to name the source calculation when the value depends on the deposit. Two corrections with the same key inside one upload collapse to one row. A reused correction whose stored note differs from the incoming note returns `applied_energy_correction_note_not_stored`, and one that is rejected or deprecated returns `applied_energy_correction_reused_hidden`. A correction sent to the standalone transition-state route is now linked to the submission and gets a review row. A concurrent upload of the same key adopts the row the other inserted.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-schemas` 0.172.0, `tckdb-client` 0.204.0 (new `RejectionCode` member; schemas pin widened to below 0.173).

## One page width and one picture per page (Unreleased)

- **Behaviour:** every public record and list page (everything except the home hero and the sign-in, account, admin and review-queue pages) shares one width and one 14rem side column, so the main column no longer moves between pages or while a page loads, fails or is not found. The side column holds the contents list, then the page's own block: the "Where this record sits" map on molecule, molecule version and reaction entry pages, the filters on list pages (a "Filters" disclosure above the list on phones, showing how many are set and open when any is), and the guide's concept list. The map is drawn in the column for the mouse; its text list is the keyboard and screen-reader version, hidden beside the drawing and shown in its place while focused, and the only version on phones. A molecule with more than 8 versions says how many more are under Versions. The molecule version page shows one picture per shape card, each with an "Open in 3D" link to the conformer group page, and no separate 3D block; the reaction entry page shows no transition state picture and links to the entry page instead. Page titles use one size. Calculation and methods pages use the shared breadcrumb trail; list, methods index and network pages have none, since it only repeated the title. Copy buttons are 44 px high on phones and touch screens and compact on wide screens. `/reactions` no longer scrolls sideways at 320 px.
- **Schema and migration:** none. No new environment variable.

## Shorter text on the record pages (Unreleased)

- **Behaviour:** the conformer, observation, geometry, calculation, reaction, reaction entry, compare, transition state and methods pages carry shorter ledes and section intros, and the section kickers above headings are gone. Every caveat that changes what a number means stays: not-a-ranking statements, "not recorded" and "not stated", units, review chips, and the electronic-energy kind of an energy profile (the rest of the served definition is in a closed "How these energies are chosen"). A reaction's title source is named only when it has several entries. The compare page lists a single rate record once, and a conformer observation's own energies show level, program and review once, under "Found by".
- **Schema and migration:** none. No new environment variable.

## Species name search (Unreleased)

- **Behaviour:** `GET /api/v1/scientific/species/name-search?q=&match=exact|prefix&limit=` finds species by a curated name. `q` is normalised (Unicode NFKC, case-folded, whitespace collapsed, typographic apostrophes folded) and must be 2 to 64 characters of letters, digits, space and `- , ' ( ) [ ] + . :`; anything else, control characters included, is a 422 `species_name_query_invalid` that does not repeat the input. Exact compares the normalised name for equality, prefix is a code-point range; the text is only ever a bound parameter (no `LIKE`, no regular expression, no outbound lookup). `limit` is 1 to 20 (default 10) with no offset; `truncated` is true when more species match. Matches carry the species reference, formula, canonical SMILES, the matched name, its kind and source kind, in alphabetical order by normalised name then species reference, and the response says that order is not a ranking. The same name on two species returns both; a species merged into another is listed once as the survivor. Rejected and deprecated species are hidden by default, `profile=curated` keeps approved ones, and retired names are not searched. The read runs under `SET LOCAL statement_timeout` and a timeout is the catalogued `query_timeout`. The read has its own rate bucket, `name_search` (30 per minute per IP without a credential, 120 per minute per credential, and every request also counts against its IP). The in-process rate-limit store now drops expired windows (shared by every bucket), so its memory follows live callers. No names exist until curation and import land.
- **Schema and migration:** new table species_name (revision c3a9e5d17b24; [schema](backend/schema.dbml)), public ref prefix `snm`, and a trigger refusing a name on a merged-away species. New settings: `RATE_LIMIT_NAME_SEARCH_ANON_PER_MINUTE`, `RATE_LIMIT_NAME_SEARCH_AUTH_PER_MINUTE`, `RATE_LIMIT_NAME_SEARCH_IP_PER_MINUTE` (120; every name search is also charged to the caller's IP, so rotating credentials is capped at 120 per minute per IP and a logged-in caller keeps their own limit), `NAME_SEARCH_STATEMENT_TIMEOUT_MS` (2000). **Versions:** `tckdb-client` 0.203.0 (parity ledger entry and the new `RejectionCode` member).

## Compare a reaction's rate records (Unreleased)

- **Behaviour:** `/reactions/:ref/compare` lists every rate record of a reaction, one column per record, grouped by energy level of theory (the depositor's declared level when none is derived, marked as declared) and program with its version; records that state neither are their own group. Rows: origin, direction, model kind, pressure context and pressure, reaction-path degeneracy and whether the reported k includes it, A with its unit, n, Ea, fitted temperature range, tunnelling model, and k at 300, 500, 1000, 1500 and 2000 K where two or more records cover the temperature. k is computed from the record's own parameters (temperature-only model kinds), shown only inside that record's own fitted range, and says so in words where degeneracy is not included. Multi-term and pressure-dependent records say "Per term" or "Per pressure" instead of a value. A group of exactly two records closes with a difference column (second minus first, in Ea and n) only when direction, model kind, reference temperature, unit of A and pressure context match; otherwise the cell says why there is none. No difference is formed across groups. A banner says whether groups differ in methods, programs or both. Each group has its own energy profile, matched on level of theory, program and program version, never overlaid. A list view has one row per record with sort buttons; a column whose values carry different units is not sorted. The reaction page and reaction entry page link to it from two rate records.
- **Schema and migration:** none. No new environment variable.

## Transition state page with its energy hill (Unreleased)

- **Behaviour:** the transition state entry page is titled "Transition state of <equation>" with breadcrumbs, a review word and a lede, and shows the energy hill narrowed to this entry with its peak marked (or why there is none), the 3D picture, the imaginary frequency (magnitude with an i, stored sign on hover) with a glossary term and a link to its calculation, a checks table (one imaginary frequency, IRC, energy ordering, each recorded or not recorded with its outcome and linked to the calculations its own record names), and trust and IRC side by side with what each asks. The depositor's note appears only as a depositor note. The tab title is "<equation> · Transition state · TCKDB".
- **Schema and migration:** none. No new environment variable.

## Conformer and geometry pages (Unreleased)

- **Behaviour:** the conformer group, conformer observation and geometry pages lead with the picture (a ball-and-stick drawing with "Show in 3D") and one sentence about the shape worked out from the stored coordinates (two atoms and their distance, or atoms per element and the bonds drawn). Titles are human labels ("Conformer Group 1 of C2H6O", "Geometry of CH3 (final, from an optimisation)"), breadcrumbs run Molecules, the molecule, its version, the conformer. The word "basin" is gone from page text. The group page lists each observation in deposit order with every energy computed on its geometry, each giving its calculation, level of theory, program and review status; a spread is stated only between energies of one kind at one level and one program. A "Used by" section lists the thermochemistry and rate coefficients that name the conformer, and where it was merged. A depositor's label and note appear only in a labelled note from the depositor. Coordinates show 6 decimal places in ångström and bohr, with the stored ångström number as the hover value. Tables scroll inside their own labelled box.
- **Schema and migration:** none. No new environment variable.

## Reaction pages with the energy profile (Unreleased)

- **Behaviour:** the reaction entry page has breadcrumbs, a review word, a lede, a scheme row and an "Energy profile" section: reactants, transition state and products as bars in kJ/mol relative to the reactants, a profile picker when there are several (the first in response order is shown), a table of the same points linked to their calculations, unavailable reasons in words, and the energies rate records cite in a separate table. "Numbers for this entry" states its order and gives each record a source line. Each transition state has a picture with an on-request 3D view. The reaction page says "Reaction · all deposited versions".
- **Schema and migration:** none. No new environment variable.

## Deposited numbers to 6 significant figures (Unreleased)

- **Behaviour:** quantities deposited as stored numbers print at most 6 significant figures, trailing zeros trimmed and no padding (38.92638673392166 shows as 38.9264). A whole number that JavaScript holds safely is never rounded; a non-integer from a million up to 2^53 shows as a whole number; beyond 2^53 it shows 6 figures and an exponent.
- **Where:** the numbers tables and the molecule compare page (reference pressure and heat capacity at a temperature; the numbers table's temperature range is built as plain text); the thermo tab (record range, extrapolation distance, NASA-7 and NASA-9 temperatures, and every column of the evaluated-points table: T, Cp, H, S, G); the transport tab (polarizability, rotational relaxation); the network page's solve temperature range. The reaction page's network table, the kinetics range and the numbers table's temperature range print the rounded temperature as plain text.
- **Stored value:** a rounded number is a `<data>` element whose value and hover title are the stored number, on every page above except the plain-text ranges (numbers table, reaction page, kinetics). The numbers tables, compare page, transport tab and evaluated-points table add "Shown to 6 significant figures; hover a number for the stored value." only when a number there was rounded.
- **Compare page:** a setting row is marked as different by stored value (1.01325 against 1.0132500001) and numbers sort by it; a heat-capacity row keeps its exponent and is keyed by its raw temperature.
- **Schema and migration:** none. No new environment variable.

## Reaction energy profile read (Unreleased)

- **Behaviour:** `GET /api/v1/scientific/reaction-entries/{reaction_entry_ref}/energy-profile` returns electronic-energy profiles (reactants, transition state, products) of one reaction entry: one profile per transition-state entry, level of theory and program, each as hartree and as kJ/mol relative to the reactants. A molecule's energy is its lowest single-point energy at that level and program, or, only when it has no single point there, its lowest explicitly converged optimisation final energy (a `converged` unrecorded one only when none is converged); an optimisation recorded as not converged is not used, and one with no convergence record is used and marked `convergence_unrecorded`. Each point names its calculation, software release and review badge; each profile lists the `energy_types` and program `versions` it uses. Reactant and product sums count each participant once per occurrence. Points come only from the entry's own participants and transition-state entries, and programs are never mixed. Calculations with no recorded software release are not used. A transition-state entry with no complete profile is listed under `unavailable` with `no_reactant_energy_at_level`, `no_product_energy_at_level`, `points_from_different_programs`, `no_program_recorded` or `no_ts_energy`. `cited_by_kinetics` lists, per kinetics record, the reactant, product and transition-state energy calculations it cites with their energies and badges, apart from the profiles. Transition-state entries and kinetics records follow the list rules (`include_rejected`, `include_deprecated`, `min_review_status`, the curated floor), hidden ones counted in `request.hidden_by_default` and split by kind in `request.hidden_by_default_by_scope`; `min_review_status` also narrows the calculations a point may come from; the calculations behind a point are evidence, so rejected and deprecated ones are never used and the rest are badged. The ML export's barrier is unchanged.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-client` 0.201.0 (parity ledger entry only).

## Compare a molecule's values (Unreleased)

- **Behaviour:** `/species/:speciesRef/compare` puts every thermochemistry and statistical mechanics record of a molecule side by side, one column per record, grouped by version (the molecule's version order, the archive's order inside a version; at most 12 columns per version, the list keeps all), each headed by its levels of theory, programs, review status and a link. Rows give enthalpy of formation, entropy, temperature range, phase, reference pressure, heat capacity at temperatures where two or more records have a deposited point inside their own range (otherwise "Not recorded" or "Outside its range") and the statistical mechanics scalars, with uncertainties and units. A setting (treatment, point group, symmetry number and the like) that is not the same in every record of a version is marked in its row header; measured numbers are never marked, ordered or called best, and the legend says the mark is not a verdict. The same records are also listed one per row, grouped by version, in tables the reader can sort; the note then says the table is sorted by them and is not a recommendation. The molecule page links to it when either kind has two or more records; a version's numbers section also links when another version has that kind of record.
- **Schema and migration:** none. No new environment variable.

## Site polish: map labels, shapes note, search order, linked records (Unreleased)

- **Behaviour:** every line of a relationship map label wraps inside its box; a version's reference is drawn shortened (at least 13 characters, unique among the drawn nodes, ending in an ellipsis) and is whole in the link name, the node title and the "Connected records" list. The molecule page's "Its 3D shapes" section states its order once (the archive's order across pages and the card order within a page) and says "shape" where it said "conformer basin". The site search comes after the theme control and Sign in, both in Tab order and as drawn. A link to a thermochemistry, statistical mechanics or transport record on a later page opens that tab on the page holding the record, or says the record is not in the list. The theme control is one Tab stop and moves with the arrow keys.
- **Schema and migration:** none. No new environment variable.

## Home page with counts, browse cards and an example record (2026-11-11)

- **Behaviour:** the home page has a headline and one-line description, the exact-identifier search with "Try" links that run it, a "See an example" link, a strip of counts read from the archive (molecules, reaction entries, levels of theory; a count whose read fails is left out), three browse cards, a "How to read a value" box, and an example record. The example is the record named by the operator's `/site-config.json` (`{"homeExampleRef": "spe_..."}`, a molecule or reaction entry ref), read at run time; a molecule shows a compact numbers table. When the file is missing, malformed, or names a record the archive does not return under the current profile, a "Browse molecules" link is shown instead.
- **Operator file:** `site-config.json` is an optional file the operator mounts, not a build variable; `tckdb_frontend_deploy.sh` mounts it read-only from `TCKDB_FRONTEND_SITE_CONFIG`, else a gitignored `.site-config.json` in the checkout when present; edits need a redeploy or `docker restart`. The image never contains it, and the server answers 404 when it is absent.
- **Schema and migration:** none.

## Molecule page: versions and all values (Unreleased)

- **Behaviour:** the molecule page (`/species/:ref`) opens with breadcrumbs, a lede built from codes and a map of its versions. "Versions of this molecule" lists every version with what it holds and its review status. "All values for this molecule" lists every thermochemistry and statistical mechanics record across all versions, each naming its version, with its values, levels of theory, programs and review status, in the order the archive served the lists (stated on the page). Links and buttons on the numbers tables are at least 44px high on phones.
- **Schema and migration:** none. No new environment variable.

## Molecule page lists every number and every version (2026-11-10)

- **Behaviour:** the species entry page is titled "Molecule" and opens with breadcrumbs, a lede built from codes and the review status. A "Numbers for this entry" section lists every thermochemistry, statistical mechanics and transport record with all its single values, the levels of theory and programs behind them, and its review status, in the order the archive served each list (stated on the page). Thermochemistry rows say what they describe (all shapes together, one shape, not stated, or implied by the CHEMKIN format). A "Group by level of theory" toggle appears when the records span more than one level and keeps the order inside each group. "Other versions of this molecule" lists every version with its label, what it holds and its review status. A link from another page to a thermochemistry, statistical mechanics or transport record lands on that record's row in the numbers table.
- **Schema and migration:** none. No new environment variable.

## Conformer usage read (2026-11-10)

- **Behaviour:** `GET /api/v1/scientific/species-entries/{species_entry_ref}/conformer-usage` lists, for each conformer group of a species entry that something uses, the thermo records whose declared target is that group and the kinetics records whose interpretation assignments select it (reaction entry, role, subject, selection kind, ensemble policy). Thermo records declared as the equilibrium ensemble are listed once, apart from the groups. Records with no declared target are not listed. Lists are ordered by ref. Rejected and deprecated records are hidden by default and counted in `request.hidden_by_default`; `include_rejected`, `include_deprecated` and `min_review_status` work as on the thermo list, and the curated profile floor still applies. A group a merge emptied lists its own usage and names the group it was merged into. A ref to a merged-away entry is answered for its survivor, with the ref asked for kept in `request`.
- **Schema and migration:** none. No new environment variable. **Versions:** `tckdb-client` 0.200.0 (parity ledger entry only).

## Relative conformer energy POSTs count as public reads (2026-11-10)

- **Behaviour:** anonymous `POST .../species-entries/{ref}/conformers/relative-energies` and `.../relative-energies/compare` use the `anon_read` rate-limit bucket instead of `anon_other`; with a credential they use `auth_read` instead of `auth_write`. The `/manifest` downloads are unchanged. Other POSTs under `/scientific/` are unchanged, and the anonymous body-size cap still applies.
- **Schema and migration:** none. No new environment variable.

## Picture first on the geometry page (2026-11-10)

- **Behaviour:** the geometry page shows a ball-and-stick picture drawn from the stored coordinates, with a "Show in 3D" button that opens the interactive viewer; the viewer's rotate and zoom buttons are always visible. Only one interactive viewer is open per page, and if the browser cannot start WebGL the picture stays with one sentence saying so.
- **Schema and migration:** none. No new environment variable.

## Record page building blocks (2026-11-10)

- **Behaviour:** record page headers (species entry, transition state entry, calculation) show the record kind's glyph and the review status as a word beside a filled mark (approved) or an outline mark (every other status), with a "What review status means" explanation. Pages that never have a contents list (the Molecules and Reactions lists, the species overview, the frequency scale factor page) use the full width instead of leaving an empty left column; record pages keep their column. The "Also see" link on the list pages is blue and underlined like other links. Glossary popovers that are closed no longer widen the page on phones. A link to `/guide#order` lands on the ordering note instead of the top of the page.
- **Schema and migration:** none. No new environment variable.

## Site bar, numbered contents list and a guide page (2026-11-10)

- **Behaviour:** the site bar links Molecules, Reactions, Methods and Guide, with a search box (it runs the home page's exact-identifier search), the theme control and sign in. Van der Waals complexes and Transition states leave the bar; each list page has an "Also see" link to its paired listing (Molecules and Van der Waals complexes, Reactions and Transition states). The Species list is now titled Molecules. Below 680px the links move to a bottom tab bar, and the theme control and Guide sit under a "More" button (Enter opens, Esc closes and returns focus). The active link carries `aria-current="page"`. Record pages show a left "On this page" list with numbered entries (3.1 for subsections) and the current section marked; on phones it is a "Contents" disclosure above the page. A new `/guide` page explains the eight kinds of record in plain words and notes that a list's order is never a recommendation.
- **Schema and migration:** none. No new environment variable.

## Pages are titled and focus follows navigation; keyboard atom measuring; new colours and type (2026-11-10)

- **Behaviour:** each page sets its own browser-tab title ("CH3 · Species entry · TCKDB") and, after a link navigation, focus moves to the page's main heading. A filter, hash or species-entry tab change leaves focus where it is. The geometry viewer gains a "Measure with the keyboard" form (two to four atom selects) that adds to the same measurement list as clicking atoms, and it stays available when WebGL is not. Search announces "N matches" or "No exact match" in a polite live region. The focus ring is blue and the control borders darker, both measured at 3:1 or more on every surface. Colours, type (self-hosted Source Sans 3 and Source Code Pro) and shapes are refreshed: corner radius at most 6px, no soft shadows or pill shapes, labels in sentence case.
- **Schema and migration:** none. No new environment variable.
- **Also added:** `RecordGlyph`, `Term` (glossary button) and `Announcer` components, and `frontend/scripts/a11y/shoot.mjs`, which screenshots routes at true 1440, 390 and 320 widths and reports horizontal overflow.

## An over-limit body gets a coded 413; a 422 does not echo the body (2026-11-09)

- **Behaviour:** the frontend nginx answers a body over its cap (100 MiB on `/api/v1/uploads/`, `/api/v1/jobs/` and `/api/v1/calculations/<ref>/artifacts`, 10 MiB on other `/api/` routes) with `413 request_body_too_large` as JSON in the API's error envelope (`context.max_bytes` is the cap), instead of a bare HTML page. A request-validation 422 no longer carries the caller's value under each error's `input` or in its message. `tckdb-client` explains a 413 that carries no TCKDB code.
- **Schema and migration:** none. The nginx change needs a frontend image deploy.
- **Versions:** `tckdb-schemas` 0.170.0, `tckdb-client` 0.199.0.

## Deposit warnings are retired when later events make them untrue (2026-11-09)

- A warning whose condition stops holding is retired, not deleted: the append-only table `deposit_warning_retirement` records when and why, and the warning row stays.
- Retiring events: a file attached to a calculation (`converged_opt_no_usable_energy` needs the opt's energy and a file when no single point exists), a single point deposited for the same owner (that warning on the owner's opts), and a Hessian stored (the calculation's `hessian_not_stored_*` warnings).
- A converged opt with no energy that gets a file keeps a warning restated with the file counted; the replacement is stored first, then the old one is retired as `superseded_by_recheck`.
- Reads show current warnings only; curators and admins also see retired ones with `retired_at` and `retired_reason` (`tckdb-schemas` 0.169.0, client 0.198.0).
- `has_artifact` in the converged-opt warning now reports a file on an opt that has no energy; it was always false there.

## Every scientific refusal and warning code has a register entry, or a stated reason it has none (2026-11-09)

- **What changed:** the scientific check register grew from 52 to 80 entries. Twenty-eight new entries cover codes the API and the stored warnings already carried: the bath gas of a rate, network channel kind and state composition, declared energy levels and the one-to-one pairing of energies with optimisations, a calculation's own geometry statements, composite and single-point arithmetic, the subject a record's evidence and declarations belong to, curator identity attach, bond-additivity totals and scale factors, the enthalpy reference, the calculation dependency graph, and families of warnings against the uploaded evidence. Five further codes joined four existing entries where they are the same check. Every other catalogued code and rendered warning is now in `NOT_SCIENTIFIC` (`app/scientific_checks/not_scientific.py`) with a reason, and a test fails when a code is in neither the register nor that list. Twenty-two stored warnings now carry the register number of their entry (`record_warnings[].register_entry`), including those stored before this change, which are now numbered when read. Entry 18's text states the tolerance order since #864: reported log method, echoed input, recorded method or deck, assumed program default, 50 cm-1. Three refusals (`observation_identity_target_not_ground_state_minimum`, `observation_identity_hint_conflict`, `unsafe_lowest_energy_comparison`) are now coded errors; the two attach refusals no longer quote the observation's identity hint in their messages.
- **Unchanged:** no refusal, warning, tier or tolerance changed.
- **Schema and migration:** none. **Versions:** `tckdb-schemas` 0.168.0 (generated contract text only), `tckdb-client` 0.197.0 (schemas window only).

## A thermo target says whose claim it is; imported CHEMKIN thermo declares its target (2026-11-09)

- **What changed:**
  - A thermo record's `thermodynamic_target` gains `declared_by`: `depositor` (the default; existing targets read `depositor`) or `chemkin_format`, a statement by the depositing client that the CHEMKIN format defines the target. It is stored, returned in the thermo read's `thermodynamic_target`, carried by the bundle export, and shown as `target_declared_by` on each thermo selection candidate. The legacy thermo read returns `thermodynamic_target_declared_by` as `null` when no target is declared.
  - A `chemkin_format` target is refused unless it is `equilibrium_ensemble` (`thermo_declared_by_target_incoherent`) on a record with phase `gas` and a NASA-7 block (`thermo_declared_by_record_incoherent`).
  - `tckdb-chemkin` declares `equilibrium_ensemble` with `declared_by: chemkin_format` for gas-phase entries. The phase comes from the card's column-45 letter (`G`, `L`, `S`); `L` and `S` declare their phase and no target, and a blank or unknown letter declares neither (a blank used to read as `G`). It sends a new wire key an older server refuses, and needs a server at migration `e7a3c1d9f482` or later and `tckdb-schemas` 0.167.0 or later.
  - Thermo selection of the formic acid model's 123 species answers `sole_eligible_candidate` instead of `no_applicable_candidate`.
- **Schema and migration:** revision `e7a3c1d9f482` adds `thermo.thermodynamic_target_declared_by` (enum `thermo_declaration_source`, `NOT NULL DEFAULT 'depositor'`). **Versions:** `tckdb-schemas` 0.167.0, `tckdb-client` 0.196.0, `tckdb-chemkin` 0.7.0.

## A depositor cannot approve their own record, and the record-review route checks what it is given (2026-11-09)

- **What changed:** `PATCH /record-reviews/{record_type}/{record_id}` to `approved` compared the actor only with the review row's `created_by`, which is NULL when the curator's own request creates the row (a `species` or `reaction`, which no upload targets). The rule is now judged on every deposit signal: the review row's `created_by`, the record's own `created_by`, and the uploader of any submission linked to the record.
  - Owned records (thermo, kinetics, statmech, transport, calculation, reaction entry, transition state and entry, network and solve, applied energy correction, conformer observation, molecular property observation) are refused to their depositor, judged on the record's own `created_by` and the review row's; linked-submission uploaders count only when both are NULL.
  - Shared identities (`species`, `reaction`, `species_entry`, `conformer_group`) are refused only to their sole depositor, so who deposited first no longer decides. A `species` or `reaction` takes the signals of its entries.
  - The bulk submission approval returns a record that is already approved untouched (reviewer, time and history stay), and does not judge it again.
  - The review queue read carries `actor_may_approve` per row (false when the rule would refuse the reader; null on approved and rejected rows); the review page uses it to hide "approved" (it used to compare `created_by` with the signed-in user). Needs a frontend deploy.
  - The refusal is now `record_self_approval`, HTTP 403 with `record_type` and `record_ref` in `context` (was an uncoded 400 `domain_error`).
  - `POST /submissions/{id}/approve` by the submission's uploader now carries the code `submission_self_approval` (403, was an uncoded 400); the rule itself is unchanged.
  - `PATCH /record-reviews` on a record that does not exist is a 404 `record_not_found`, and on `record_type=artifact` a 422 `record_type_not_reviewable`; before, either created a review row.
- **Schema and migration:** none. **Versions:** `tckdb-schemas` 0.166.0, `tckdb-client` 0.195.0.

## An xtb output file is accepted as an `output_log`, and artifact refusals carry codes (2026-11-09)

- **What changed:**
  - An xtb output file (`xtb.out`, and xtb's `g98.out`) is accepted as an `output_log` and identified as xtb. The banner version is compared with the declared software release. No energy, frequency, Hessian, charge, multiplicity or geometry is read from it, and no warning is raised for that.
  - Every artifact validation refusal has a code and `context`: `output_log_signature_unrecognized`, `artifact_empty`, `artifact_too_large`, `artifact_sha256_mismatch`, `artifact_size_mismatch`, `artifact_not_utf8_text`, `artifact_invalid_base64`, `artifact_total_size_too_large`, `artifact_encoded_payload_too_large`, `artifact_total_encoded_payload_too_large` (all 422). A depositor's filename is in `context.depositor_supplied`, not the message.
- **Schema and migration:** none. **Versions:** `tckdb-schemas` 0.163.0, `tckdb-client` 0.192.0.

## Archives with enum or text primary keys restore (2026-11-09)

An archive containing a table whose primary key includes an enum or text column
(for example a species that is both reactant and product of one reaction) is
no longer refused on restore with "Primary keys are duplicated or unsorted".
Export now orders those keys by codepoint, which is the order restore checks.
Older archives written with the mismatched order are refused; there is no
legacy path. No schema or migration change.

## A build script for the demonstration snapshot (2026-11-09)

- **What changed:**
  - `scripts/paper_snapshot/` builds a snapshot on an empty local instance from a sources config: the E2 conformer study through the client builders, the formic acid RMG model through the CHEMKIN adapter, curator approval, the archive and the expected outputs.
  - `backend/scripts/paper/`: `hessian_reanalysis` is registered; new generators `conformer_basins`, `calculation_evidence`, `deposit_warnings`, `thermo_selection_outcomes` and `structure_selection_outcomes`; `mechanism_roundtrip_counts` and `mechanism_fixture_provenance` report on the formic acid model.
  - `tckdb-chemkin` keys a species record (thermo, transport) by SMILES, multiplicity and charge (when not zero), so singlet and triplet CH2 or O no longer share an idempotency key. Species that still share all three are keyed by their CHEMKIN label, with a warning in the import report.
- **Schema and migration:** none. **Versions:** `tckdb-chemkin` 0.6.1.

## A CHEMKIN model with charged species and flawed DUPLICATE flags round-trips (2026-11-09)

- **What changed:**
  - `tckdb-chemkin` reads an RMG `c+1` / `c-1` formal charge, an atom label (`*1`) and an isotope tag (`i13`, kept in the SMILES) in `species_dictionary.txt`. It used to skip an atom line it could not read without a word; any atom-like line that does not parse now raises, naming the species and the line.
  - A CHEMKIN export writes `MULT=<m>` on every species comment, right after `SMILES=` (therm, SPECIES block, tran and the network export). `tckdb-chemkin` reads it back, so a structure shared by two spin states (CH2 singlet and triplet) stays two species. A `MULT` that is not a whole number >= 1, or whose parity disagrees with the structure's electron count, is an error naming the species.
  - An export writes `tran.dat` only if at least one transport line was written; otherwise the manifest says so under `transport_file` (`written: false`, a `reason_code` of `not_requested`, `no_exported_species_has_transport` or `no_transport_line_written`, and the reason text).
  - The export marks `DUPLICATE` by the unordered pair of sides and the rate type, as Cantera 3.2's `checkDuplicates` requires, so a reaction stored in both directions is declared.
  - An isotopologue's `SMILES=` comment carries the entry's `isotope_key` (the isotope-labelled SMILES), so it re-imports as itself and not as the plain species; non-isotopic species are unchanged.
  - The importer's report warns, with line numbers, about a reaction repeated without `DUPLICATE` and about a `DUPLICATE` with no other `DUPLICATE` reaction among the same participants (Cantera 3.2's rule, including stoichiometric multiples such as `2A=2B` beside `A=B`; a marker that belongs to an undeclared repeat is one warning, not two). It never adds or removes a marker or drops a reaction.
- **Why:** the published formic acid model (Wu and Grinberg Dana 2026, 123 species, 3002 reactions) could not be imported, and its export could not be told apart species-wise from its spin variants or loaded by Cantera next to a near-empty `tran.dat`.
- **Schema and migration:** none. **Versions:** `tckdb-chemkin` 0.6.0.

## A kinetics energy level's spin treatment is judged per participant (2026-11-07)

- **What changed:** a kinetics record's declared `energy_level_of_theory` is compared with each linked reactant, product and TS energy: every identity field except spin must match (normalised as the level hash normalises them); a closed-shell link (multiplicity 1, restricted or restricted-open, or unrestricted with stored ⟨S²⟩ at or below 0.1) never constrains spin; the remaining links must share one open-shell reference (unrestricted or restricted-open; unknown spin is skipped), and a stated spin treatment must equal it. Refusals are `kinetics_energy_level_contradiction` with `reason: open_shell_reference_mixed` or `declared_spin_differs`. A level that names a user-declared composite scheme keeps the row comparison. `/uploads/kinetics` and bundle import apply the same rule: the lookup of source calculations for the declared level matches on the field rule, prefers the calculation on the declared level's own row (no spin declared) or at the declared spin, and treats a closed-shell calculation as eligible; the found calculations are then checked as above. An unrestricted singlet with no stored ⟨S²⟩ counts as open-shell, and the refusal says so (`context.s_squared_missing_for`, with a clause asking for `spin_diagnostic.s_squared`). On bundle import a spin violation is reported with the new reason `contradiction` of `energy_level_stored_without_source_calculations` (found, but contradictory), not `none`. A reaction that names one species twice (H + H) links its single point once per role; `/uploads/kinetics` used to fail with a unique violation on `pk_kinetics_source_calculation` (stoichiometry is on the reaction's participants, not on the links). A violation refuses on the standalone route and, on bundle import, stores the level without source calculations with the existing `energy_level_stored_without_source_calculations` warning.
- **Why:** spin treatment follows each species' multiplicity, so a reaction mixing radicals (unrestricted) and closed-shell molecules (restricted) had no declaration the old row-id comparison accepted, and every such deposit drew `missing_level_of_theory_provenance`.
- **Unchanged:** `spin_treatment` stays in level identity and in the hash; thermo and statmech level checks.
- **Schema and migration:** none. **Versions:** `tckdb-schemas` 0.161.0, `tckdb-client` 0.189.0.

## Two refusals gain codes (2026-11-09)

- **What changed:** a reaction deposited under a reaction family different from the one it is already recorded under is still refused (422), now with the code `reaction_family_conflict` instead of the generic `validation_error`; its message no longer quotes depositor text and names a family only when it is a seeded vocabulary name. All three conflict shapes are refused: seeded against seeded, raw against raw, and seeded against raw in either order (the mixed case used to be accepted). A computed-reaction bundle's family now applies to the bundle's own reaction only, not to kinetics fits of other reactions in it. A network solve whose bath-gas mole fractions do not sum to 1 within 1e-9 now returns `kinetics_bath_gas_mole_fraction_sum`, the code a kinetics rate's bath gas already used (one rule, one code, one tolerance).
- **Schema and migration:** none (`tckdb-schemas` 0.162.0, `tckdb-client` 0.190.0).

## A response the server cannot build is a logged 500, not a bare error or a 422 (2026-11-07)

- **What changed:** when the server fails its own response or read model it now returns a JSON 500 with the new code `server_response_invalid` and fixed text (no validation detail, object repr or id). Two cases lead there: a route whose returned object fails its `response_model` (it used to be a `text/plain` "Internal Server Error"), and a response or read model that fails while a route builds it from a database row (it used to be a 422 that blamed the caller and echoed an object repr).
- **The rule:** a failing response or read model is a 500; anything else keeps its 422. `ServerFaultRoute` (on every router) classifies a pydantic failure escaping an endpoint by the failing model's name: the models the routes return (walked through nested fields and generic envelopes), every class in `app/schemas/reads`, and every `*Read` class. A request or query model stays a 422 because FastAPI validates request bodies and queries before the route runs, and manual validation of caller data goes through `caller_input` (some request models are in the set as response echoes, so the name alone would not protect them). Lookup parameters, upload payloads and declarations keep their 422 and their bodies unchanged. `caller_input` pins a caller-input site to 422 even if its model shares a name with a response model. `/bundles/dry-run` classifies a raw failure the same way.
- **Logged:** the validation errors, without their input values, capped at 20 plus the total, with the method and route path.
- **Schema and migration:** none.

## A request with no valid credential may not make the API read a large body (2026-11-07)

- **What changed:** a `POST`/`PUT`/`PATCH` under `/api/` whose body is over `ANONYMOUS_MAX_BODY_BYTES` (default 1 MiB) is refused `413 anonymous_body_too_large` before the body is read, unless it carries a valid API key or session cookie. Before, FastAPI read and parsed the whole body (up to the proxy's 100 MiB) before the 401. The selected-network-export route keeps its own cap and code.
- **Schema and migration:** none.
- **Versions:** `tckdb-schemas` 0.159.0, `tckdb-client` 0.188.0.

## The frontend proxy passes uploads larger than 1 MiB to the API (2026-11-07)

The frontend image's nginx refused any request body over its 1 MiB default with a bare 413, before TCKDB saw it. `/api/` now takes up to 10 MiB, above the two caps the API enforces before parsing (5 MiB bundles, 9 MiB network export manifests), so a request over either gets TCKDB's own coded error. Upload and job routes (several carry ESS logs inline) and `/api/v1/calculations/<ref>/artifacts` take up to 100 MiB. The rest of `/api/` stays smaller because the API parses a body before it checks credentials.

## Scan-point reads no longer fail when a point carries a geometry (2026-11-05)

`GET /calculations/{id}/scan-points` and the `points` of `/scan-result` returned 422 whenever a scan point had a geometry, because the read model inherited the upload payload's inline `geometry` field. The read model now reports `geometry_id` only; the inline `geometry` field is gone from the response schema.

## A level of theory has typed method qualifiers instead of free-text keywords (2026-11-05)

- **What changed:** `keywords` is gone from a level of theory (the upload field, the stored column and the read shape). A payload that sends it is refused like any unknown field. Four typed fields replace what it was used for: `relativistic_hamiltonian`, `pno_truncation`, `ri_approximation`, and `window` as a third `core_treatment` value for a partial frozen core. Each is part of the level's identity only when stated.
- **Reconciliation:** the warning `level_of_theory_disagrees_with_artifact` now also compares these with the setting an uploaded deck or log states, and fires only when both sides state a value and differ.
- **Schema and migration:** revision `d5f2b8c1a704` drops `level_of_theory.keywords` and adds three enum columns and `core_treatment = window`. Every stored `lot_hash` changes, so the revision refuses to run (upgrade and downgrade) while `level_of_theory` has rows. A deployment is reseeded, not re-keyed.
- **Versions:** `tckdb-schemas` 0.158.0, `tckdb-client` 0.187.0 (window `>=0.158,<0.163`).
- Decision record: `docs/adr/0024-a-level-of-theory-has-typed-method-qualifiers-not-free-text-keywords.md`.

## The imaginary-mode tolerance follows the Hessian method an output log reports (2026-11-05)

- **Client: `tckdb-schemas` 0.156.0 to 0.157.0.** No migration, no new environment variable, no new warning code. `tckdb-client` is unchanged (its `tckdb-schemas>=0.155,<0.160` window contains 0.157).
- **What changed.** Tau is now taken, in order, from the Hessian method the inline output logs report (ORCA), the input those logs echo, the recorded `freq.hessian_method` or the deck, the program's assumed default, then `protocol_not_recorded`. A reported or echoed method gets the same tau as the same method recorded; the tau table is unchanged. Before this, an input echoed only in a log was ranked in storage but ignored when tau was decided.
- **What a log reports.** An ORCA `SCF HESSIAN` section is analytic; an `ORCA NUMERICAL FREQUENCIES` section with displaced-gradient lines is finite differences of gradients. It is read only from the final frequency job (no optimiser step after the last listing, so an optimiser's per-step Hessian listings, or a log cut off during an optimisation, report nothing), only when every listing agrees, never from a file with several jobs (`$new_job`), and not when the job used a numerical gradient (`NumGrad`). Gaussian logs report no method that holds across the logs measured, so Gaussian is unchanged.
- **The echo is a request like the deck.** A typed `freq.hessian_method` that contradicts the input a log echoes is refused with `hessian_method_contradicts_input_deck`, as for a deck; a contradiction with a REPORT only warns.
- **Several logs and echoes.** With several inline logs, or a file of several ORCA runs, the method they all agree on is used, and none when they differ. An echo that cannot be bound to one job (ORCA `$new_job`/`%compound`, a Gaussian log with more than one route) reads nothing.
- **Stored rows and reads.** The reported method is stored as a `freq.hessian_method` row with `statement_kind='reported'`, beside any requested row; nothing stored is relabelled. `tau_context.protocol_parameters` now lists a reported Hessian method (with a new `statement_kind` field on each entry), so a basis decided from a report shows the parameter it rests on (a report the stored basis does not agree with, or that two logs contradict, is not listed). ADR 0012 has a dated amendment.
- **Warnings.** A reported method that contradicts the request (the echoed input, the deck, or a typed parameter) earns `reported_setting_differs_from_requested`; a log attached after the deposit that reports or echoes a method other than the stored basis earns `hessian_method_disagrees_with_stored_tau_basis` (its context may now carry `reported_method`). Neither changes the stored tau, and no new refusal is added.

## Excited and spin states are told apart by their state label and term symbol (2026-11-04)

- **Client: `tckdb-schemas` 0.155.0 to 0.156.0** (the trim set for a state label and term symbol is now explicit and the same in Python and JavaScript) **and `tckdb-client` 0.185.0 to 0.186.0** (docstring only). No migration, no new environment variable.
- **What changed.** Every block that names a species entry (reaction and network participants, conformer, statmech, transport, geometry and calculation contexts) now also serves `electronic_state_label` and `term_symbol` in `EntryFacetFields`, and the species-entry and structure-search records serve them under the same names. A value is served only when it satisfies the write-time grammar (`tckdb_schemas.electronic_state`), in its canonical spelling (`2Pi` reads `²Π`); a row stored before the grammar that fails it reads `null`, never an error. The joined `species_entry_label` is unchanged.
- **Web app.** A valid label shows as its own chip (`state T1`), and a valid term symbol as another (`²Π`, `X ²Π`), next to the state-kind chip on the species-entry, species overview, reaction, reaction-entry and network pages. The species-entry page adds "State label" and "Term symbol" facts, the latter with a plain-words reading for screen readers. The frontend checks the same grammar again (`electronicStateGrammar.json`, a copy of the shipped `electronic_state_examples.json`, with a parity test that fails on drift); a value outside it stays hidden.

## The Python client and schemas are ready for PyPI, and the client README is one page (2026-11-04)

- **Client: `tckdb-client` 0.184.0 to 0.185.0, `tckdb-schemas` 0.154.0 to 0.155.0** (packaging and documentation only; no field, code or rule changed, every 0.154.0 payload validates unchanged). No migration, no new environment variable, no server change.
- **What changed.** Both packages carry the metadata PyPI needs (project URLs at `github.com/TCKDB/TCKDB`, the licence file, `setuptools>=77` for the SPDX licence expression) and build as an sdist and a wheel that pass `twine check`. Nothing has been uploaded. The client README went from 1,341 lines to a one-page introduction; the rest lives in `clients/python/docs/`. The root README and `builder_api_mvp.md` no longer say the builders are future work.

## A thermo or statmech record can show the settings behind its geometry, frequency and energy levels (2026-11-04)

- **Client: none** (`tckdb-schemas` and `tckdb-client` unchanged). No migration, no new environment variable. The calculation page and the thermo and statmech pages of the web app show the new data.
- **What changed.** `include=calculation_settings` on the thermo reads (species-entry thermo, `thermo/search`) and the statmech reads adds `calculation_settings`: one entry each for `geometry`, `frequency` and `energy`, naming the calculation the record itself links for that level (the one its `levels` come from) and that calculation's `effective_settings` (grid, SCF convergence, each with its state, value, source and `conflicting`). It is built by the same function as the calculation read; nothing is stored. A level with no linked calculation is listed with `absent_reason` (`not_linked`, `ambiguous`, `composite_recipe`) and no settings. A level whose calculations the review profile hides is left out of the list. The calculation shown for a level is the lowest-id calculation that supplied that level's level of theory and that the profile shows. The block is built for the returned page in a fixed number of statements. A thermo reaches its statmech's calculations only through its own `statmech_id`; no level is filled from a sibling record or an unlinked calculation.
- **Web app.** The calculation page labels each parsed parameter as requested or reported and where it came from, and summarises grid and SCF with the five states and a conflict marker; assumed values are marked as assumed. The thermo and statmech pages show a "Settings behind this value" block.

## A Gaussian --Link1-- log is read per job (2026-11-04)

- **Client: `tckdb-schemas` 0.153.0 to 0.154.0** (a route-reader fix, no field or code added or removed; `tckdb-client` unchanged). No migration, no new environment variable.
- **What changed.** A Gaussian log is split into jobs at `Entering Link 1` (a `--Link1--` file prints no second `Entering Gaussian System` banner). The job that is the calculation is found by job type and level of theory and, when several jobs share both, by the calculation's stored input deck (the job whose route states exactly the deck's settings); when no single job is, nothing is read from the log, neither its echoed request nor its reported values. Typed rows never break a tie, and a deck with more than one route cannot. Before, a multi-job Gaussian log reported nothing but still had its first job's echoed route read as the request of every calculation. Within one request the input decks are now read before the output logs, in the three places that read artifacts (artifacts are still saved in the listed order), so the order a producer lists them in does not change what a log binds to.
- **New Gaussian warning case.** `reported_setting_differs_from_requested` now also fires for Gaussian SCF: when the request is stricter than `tight` (`scf=verytight`) and the log reports a threshold no tighter than `tight`'s 1e-8, or when the input states `Conver=N` (read from the deck, and from the log's echo, where the echo wins) and the log does not report 10^-N. No threshold is invented for `SCF=VeryTight`; the rule is an ordering against the documented `Tight` default and `Conver=N` (G09 SCF keyword page), and only for Gaussian 09 and 16. Grid is never compared for Gaussian.
- **New warning `output_log_job_not_bound`.** When a log holds several jobs and no single job can be matched to the calculation, the log is not read and this warning is returned. While it stands and the log has produced no rows, the calculation's grid and SCF convergence read as `not_stated`, not as the program's assumed default (the log was not read, so "the log neither reports nor echoes it" would be false). Rows always win: once a refresh has read the log, its rows decide.
- **Fixed.** A short echoed route (dash rows narrower than 60 characters, which is common) was never closed and ran on into the log, so log text was read as requested settings. See `tckdb-schemas` 0.153.0 for the measured side effects.
- **Not changed.** IRadAn stays raw and unmapped, and is read only from the `IXCGrd= .. IRadAn=` line, never from the Harris initial-guess lines (they differ from it in 58 fixture logs).

## An assumed SCF convergence is shown where a program documents one (2026-11-04)

- **Client: `tckdb-schemas` 0.152.0 to 0.153.0** (no field added or removed; `tckdb-client` unchanged). No migration, no new environment variable.
- **What was wrong.** `effective_settings` showed `not_stated` for the SCF convergence of every calculation with no log, because the table held a default for the grid only and its docstring said no SCF default was documented. The group knowledge base documents some.
- **What changed.** Gaussian 09 and 16 show `tight` for every calculation type (G09 manual, "In Gaussian 09, SCF=Tight is the default"). ORCA 5 and 6 show `tight` for an `opt` calculation (manual, "TightSCF in the SCF part is set as default", geometry optimisation notes). It applies to an allowlist of SCF-based methods (DFT, HF, MPn, coupled cluster, QCISD, CIS/CISD, Gaussian composite methods) but not to molecular mechanics, semi-empirical, xTB, Hueckel, CASSCF/MRCI/NEVPT2 or an unrecognised method, and needs a declared method, program and version. The grid stays DFT-only.
- **Not listed.** ORCA single points, frequencies and other job types (the manual only says "between medium and strong"), Gaussian 03 (no source). They stay `not_stated`. Computed on read, never stored; upload-time tau untouched.

## The settings a program reports it used are stored beside the ones requested, and the log outranks the deck (2026-11-04)

- **Client: `tckdb-schemas` 0.151.0 to 0.152.0** (one new warning code, one sentence changed, no field added or removed; `tckdb-client` unchanged). One new Alembic revision, `c8e2a6d1f305`: `calculation_parameter.statement_kind` (nullable, new enum `parameter_statement_kind`: `requested` / `reported`), existing parser rows stamped `requested`, a check constraint that keeps `reported` to output-log rows, and eight vocabulary keys for the numbers a log prints (`grid.integration_accuracy`, `grid.angular_max`, `scf.tol_*`). No identity change; no new environment variable.
- **What changed.** An output log is read a second way: for the DFT grid and the SCF thresholds it prints as the ones the program used (ORCA 5/6, Gaussian 03/09/16). They are stored as `reported` rows beside the requested ones, under their own numeric keys; no `grid.quality` or `scf.convergence` value is ever made from a report, and Gaussian's grid is kept as the raw `IRadAn` code it prints. Only grid and SCF convergence are read this way; dispersion, solvation, RI and frozen core are a later change.
- **Reversed from the previous change.** Where a deck and the input a log echoes state the same setting, the log's row is kept and the deck's is not (upload order does not matter). `include=parameters` now also returns `effective_settings`: for the grid and the SCF convergence, the value used and where it comes from (`reported`, `requested` with the artifact, `assumed_default`, `assumed_default_no_output_log`, `not_stated`). An assumed default is the program's documented default for the declared program and version, computed on read and never stored.
- **Not changed.** Upload-time tau resolution; the read side of tau now ignores reported rows and selects in stored order.

## A closed-shell T1 and a spin contamination beyond their conventional criteria are reported (2026-11-04)

- **Client: `tckdb-schemas` 0.150.0 to 0.151.0 (three new warning codes, no field added or removed), `tckdb-client` 0.183.0 to 0.184.0.** No migration, no new environment variable.
- **What was wrong.** A coupled-cluster calculation with a large T1, or a calculation with a heavily contaminated or mislabelled <S^2>, was stored and shown with no remark. The diagnostics were deliberately never read.
- **What changed.** One warning, `t1_diagnostic_above_closed_shell_threshold`, on the calculation only: the entry's multiplicity is 1, the method is restricted coupled cluster with singles (an unrestricted `U` method is out of scope), and the stored T1 is strictly above 0.02 (Lee and Taylor 1989). The sentence says the value is above the rule of thumb and that T1 does not by itself establish multireference character. Nothing about the value, the review status, the evidence label or any selection changes, and a thermo or kinetics record citing the calculation gets no warning of its own.
- **Spin.** `spin_contamination_above_conventional_threshold` when the stored `s_squared` is strictly more than 0.1 from S(S+1), S from the entry's declared multiplicity (never from a printed value; `s_squared_annihilated` unused). 0.1 is a convention of the field, not a recommendation of any paper, and the sentence says so. `spin_expected_contradicts_multiplicity` when the ideal value the program printed differs from S(S+1) of the entry's multiplicity by more than 0.001. The two are separate warnings.
- **What did not.** Open-shell T1 and D1 are stored and shown but not thresholded (open-shell T1 is defined differently by each program, and no open-shell or D1 threshold has a verified primary source). 
- **Register.** New entry 52 (group "Wavefunction reliability diagnostics"); the cap test is raised 51 to 52 with its written argument. The documented position that T1/D1 are "deliberately not enforced" is replaced (and likewise for <S^2>) in `scientific_calculation_reads.md` and the model docstrings, which also now credit D1 to Janssen and Nielsen (1998).

## An output log is read for parameters, and what a depositor typed is checked against the deck and the log (2026-11-03)

- **Client: `tckdb-schemas` 0.148.0 to 0.149.0** (three new warning codes, no field added or removed; `tckdb-client` unchanged). One new Alembic revision, `a3d7f1c5b904`: `calculation_parameter.artifact_kind` (nullable, the existing `artifact_kind` enum), existing parser rows stamped `input`, and a check constraint that keeps it to parser rows. No identity change; no new environment variable. Stage 1 of the per-calculation-parameter work (part 2 of 2).
- **What changed.** An uploaded output log (`output_log`) is now read for the input it echoes, as an input deck always was. The two never erase each other: a re-read replaces only the rows of its own kind. Where a deck and a log state the same setting the deck's row is kept and the log's is not stored, whichever arrived first, so a reader never meets two rows for one setting.
- **New warnings.** `output_log_disagrees_with_earlier_output_log` (a second log never silently replaces the first), `parameter_disagrees_with_artifact` (a typed parameter against the same setting read from a deck or log of the same program; only settings that can change the result, only when both sides state a value, never across programs), `input_deck_disagrees_with_output_log`, and `level_of_theory_disagrees_with_artifact` (the method or basis read from a Gaussian or ORCA route or keyword line against the declared level of theory, through the same identity keys the level of theory is deduplicated by). None refuses or corrects anything. Messages are built from the code; the values on each side are under `depositor_supplied`.
- **Also.** A deck re-read with fewer settings restores the log rows it had shadowed (re-read from the stored logs); typed values are case- and alias-folded before comparison; the Gaussian route echo is rejoined correctly when the wrap falls on a space; the backfill script also reads output logs; a late output log is checked against the stored Hessian-method tolerance. **Not changed.** `freq.hessian_method` keeps its own check. `level_of_theory.keywords` and level-of-theory identity are untouched (Stage 2).

## Gaussian and ORCA decks are read for grid, SCF, dispersion, solvation, RI, frozen core and relativity (2026-11-03)

- **Client: `tckdb-client` and `tckdb-schemas` unchanged.** One new Alembic revision, `e5b1c8a3d702`, inserts nine rows into `calculation_parameter_vocab` and nothing else: no column, no level-of-theory identity change, no rewrite of a stored parameter row. No new environment variable. Stage 1 of the per-calculation-parameter work (part 1 of 2).
- **What was wrong.** `Int=UltraFine`, `Int=(Grid=UltraFine)`, `SCF=Tight` without parentheses, `Opt(TS)`, `EmpiricalDispersion=GD3BJ`, `SCRF=(SMD,Solvent=Water)`, `Stable=Opt`, `5D`, `MP2(Full)`, and on the ORCA side `RIJCOSX`, `NoRI`, `D3BJ`, `NoFrozenCore`, `CPCM(Water)`, `DKH2` were either dropped or stored as raw rows with no canonical key, and `grid.quality` never had a canonical value. A depositor could not be checked against their deck on any of them.
- **What changed.** Each spelling now lands on a canonical key with a value from a closed set (`app/services/parameter_closed_values.py`); a spelling the parser does not know stays a raw row with no key. A numeric `Grid=99590` is an unpruned grid and a named one (`UltraFine`) is pruned, so they are different values: the digits are the canonical value of a numeric grid and never equal a name. ORCA's bare `D3` is Becke-Johnson damping (`d3_bj`), Gaussian's `GD3` is zero damping (`d3_zero`). A key that is not stated has no row: the program default is never assumed. Keys added: `dispersion.correction`, `solvation.model`, `solvation.solvent`, `ri.approximation`, `core.frozen`, `relativistic.hamiltonian`, `basis.d_function_type`, `basis.f_function_type`, `scf.stability_analysis`.
- **Decided: no `basis.auxiliary` key.** `def2/J`, `def2/JK` and `/C` tokens stay raw rows (section `basis_aux`); `level_of_theory.aux_basis` is their home and a second one would let the two disagree.
- **Searches and tolerance.** Rows moved sections, so a raw `parameter_key=SCF` or `=Int` search no longer matches the rows it used to (`scf`/`integral` sections hold them now); search the canonical key. A Gaussian `Int=UltraFine` (and `Int=(Grid=UltraFine)`) now reaches the imaginary-mode tolerance as a tight grid on new deposits, which it did not before because no `grid.quality` canonical value was set.
- **Read API.** `include=parameters` (and the entity read) now carries `source` (`parser`, `upload` or `curated`) on each parameter row.

## Electronic-state labels and term symbols are checked against a strict grammar (2026-11-03)

- **`tckdb-schemas` 0.149.0, `tckdb-client` 0.183.0.** No migration (no DB CHECK: the schema package is the one place the grammar lives, and a SQL copy of a regex would be a second one to keep in step), no new environment variable, no backfill. Existing rows are dev data and are not rewritten.
- `species_entry.electronic_state_label` and `term_symbol` now refuse anything but a recognised spectroscopic shape, on every upload that carries a species entry, with `electronic_state_label_invalid` or `term_symbol_invalid` (422) naming the field and the accepted shapes. `term_symbol_raw` stays verbatim and unchecked.
- Every accepted spelling is stored in one canonical form (`2Pi`, `^2Pi`, `2Π` are `²Π`; `A~` is `Ã`), the typed spelling going to `term_symbol_raw`. A state label is a letter (with tilde and primes) or an ordinal; `E`/`e` are allowed.
- A bare `R`, `S`, `Z`, `M`, `P`, `Ra`, `Sa`, `?`, `-` or a word can no longer be a state label. The joined `species_entry_label` and a network `state_label` now introduce the state part with the word `state` (`excited state A`), so a stored label cannot read as "R enantiomer".

## Participants serve their computed identity facets (2026-11-03)

- **Client: `tckdb-client` and `tckdb-schemas` unchanged.** No migration, no new environment variable. Additive fields on read responses; the OpenAPI golden is regenerated.
- **What changed.** Every read block that names a species entry and used to serve only the joined `species_entry_label` now also serves the computed parts as separate fields, named as the species surface names them: `species_entry_kind`, `electronic_state_kind`, `stereo_label`, `stereo_descriptor`, `stereo_resolution`, `isotope_key`. Blocks: reaction participants (search and `/full`), network state participants and network species, and the species context of conformer, statmech, transport, geometry and calculation records. The typed `electronic_state_label` and `term_symbol` are deliberately not served on them.
- **Frontend.** Reaction and network pages render chips from these fields through `facetChips`, so a Z to E step reads "Z isomer" to "E isomer" again instead of "N=N to N=N". The joined label is still never printed.

## Literature records say where their title came from; the review queue is for curators (2026-11-03)

- **Client: `tckdb-client` and `tckdb-schemas` unchanged. Migration `b4d8e1a7c953`, no new environment variable.** Adds the nullable column `literature.title_source` (`resolved_metadata` | `depositor_supplied`). Existing rows stay `NULL`, meaning "not recorded"; there is no backfill because their titles cannot be classified honestly.
- **What changed.** The resolver sets `title_source` from what happened: `resolved_metadata` only when the DOI/ISBN lookup returned a title, else `depositor_supplied`. An existing row matched later by DOI/ISBN is adopted as it stands; its title and source are never rewritten. The literature reads (`/literature`, `/scientific/literature`) and the literature summary embedded in other reads carry `title_source`; the summary also carries `isbn`.
- **Website.** A literature title is shown only when `title_source` is `resolved_metadata`. Otherwise the page shows the ISBN, else the public ref, with "Title not verified". A DOI is never printed or linked there: it is depositor-typed text.
- **Review queue.** `GET /record-reviews/queue` and `GET /record-reviews` (the same rows, flat) now require the curator or admin role; a plain account gets 403. `GET /record-reviews/{record_type}/{record_id}` (one record's status) is unchanged.

## The website no longer prints text a depositor typed (2026-11-03)

- **Frontend only. API, `tckdb-client` and `tckdb-schemas` unchanged.** No migration, no schema change, no new environment variable. The API still returns these fields in their marked places.
- **What changed.** No public page prints a string a depositor typed: not as text, link text, a pill, a tooltip, an `aria-label`, SVG text, a `data-` attribute or an element id. Notes (transition state, conformer, scale factor, correction scheme), network name, description and channel keys, group-additivity scheme and group labels, torsion top descriptions and reasons, artifact filenames, parsed parameter keys and values, electronic state labels, unmapped SMILES and unrecognised point groups are gone; the ref, formula or a TCKDB noun stands in. A parameter value prints only if it is a number or boolean; a point group only if it is a Schoenflies symbol; a correction-parameter key only if every part is a real element symbol.
- **`species_entry_label` and network `state_label` are no longer printed.** The server joins the typed state label and term symbol into them, so they cannot be split on the client; pages that have the structured fields (`stereo_label`, `electronic_state_kind`, `isotope_key`) show those. Reaction equations and network states show SMILES and stoichiometry only, so two stereoisomers of one species read alike there.
- **Conformer groups** show as "Conformer Group N" (the server numbers them itself) or by ref. Downloads are named from the artifact kind and ref, with only a known extension taken from the recorded filename (the command-line client still uses the recorded stem).
- **Kept.** Curator review notes and supersession reasons (written by a signed-in curator), the owner's own API-key labels and name on the account page and the admin user list (both marked as typed), composite scheme names, the note of a catalogued named-method composite scheme, level-of-theory keywords, and the scientific method strings (software, level-of-theory method and basis, master-equation method, literature title).

## The centre between two allene axes is read as `-`, `r` or `s` (2026-11-02)

- **Client: `tckdb-client` and `tckdb-schemas` unchanged.** No migration, no schema change, no new environment variable, no vocabulary change (`r` and `s` were already tokens). Part 3 of #832 (part of, not closing). Existing data is dev data: an entry stored with `?` at such a centre is not rewritten, and a new deposit of the same molecule now computes a different key; the two are not reconciled.
- **What changed.** A centre with two constitutionally equal arms that each hold one allene axis (`CC=C=CC(C)C=C=CC`, also `CC=C=CC(C=C=CC)(C)O`) used to stay `?` with the reason `allene_dependent`, so four real stereoisomers had three descriptors. It is now an element with a token: `-` when the two axes have the same sense (`Ra,Ra`, `Sa,Sa`: an enantiomeric pair), `r` or `s` when they differ (`Ra,Sa`: two achiral forms). Four isomers, four descriptors, four distinct InChIs.
- **The rule.** An `Ra` (M) arm outranks an `Sa` (P) arm (IUPAC 2013 P-92.5, Rule 5), then ordinary CIP on the centre. Read from geometry, from the enumeration (realisability, `-` deduction, supplied labels) and from SMILES marks: with both allene axes marked (part 2) the centre's own `[C@H]` mark, which RDKit drops when the arms are equal, is read from the raw text and named with the same rule, and equal senses give `-` through the enumeration. All 48 handled mark spellings and 192 CDK respellings of them agree with Centres.
- **Witness.** Centres 1.2.1 (Hanson et al. 2018) agrees with the rule on 32 of 32 mark spellings (4 skeletons, 8 mark combinations each) and on 32 of 32 constructed 3D conformers; the results are committed in `backend/tests/fixtures/centres_allene_pseudo.json` (CI has no Java; `backend/scripts/dev/generate_centres_allene_fixture.py` regenerates it and records the jar's sha256).
- **A fully stated descriptor is now checked against the stereoisomers too.** `refine` used to return early when no `?` was left, so sources that each pass alone could combine into a configuration no isomer has and be stored as `resolved` (marks `CC=[C@]=CC(C)C=[C@@]=CC` with label `?,?,-`: unequal allene senses around a dash; and on main, `C[C@H](O)C(O)[C@@H](C)O` with `?,?,-`: `R,S` around a dash that needs `R,R`). Such a combination is now `species_stereo_contradiction`. Past the enumeration cap there is no isomer set to check against, and the tokens stand as before.
- **Still `?` with `allene_dependent`.** Arms joined by a ring or spiro, three or four equal arms, a tied pair beside another tied pair, arms with further stereo content, a double bond whose ends hold allene arms, an arm whose root atom is itself isotopic, and a ligand that ties the arms once isotopes are ignored (a CD3-ended or 13C-ended third arm beside two CH3-ended ones: the isotope is decided later than the rule the reader uses, so the reader would label it inverted; Centres labels these r or s and the labels are on file in the fixture).

## Cyclic allenes in rings of 6 to 8 are read from geometry (2026-11-02)

- **Client: no change. `tckdb-schemas` 0.148.0.** No migration, no backfill. Part of #832 (part 3 stays open).
- A cyclic allene in a ring of six, seven or eight atoms now gets `Ra` / `Sa` from a deposited geometry, by the rule rings of nine or more and open-chain allenes already used: the torsion between the two CIP-higher substituents must lie between 10 and 170 degrees. The window is unchanged, so a near-planar axis (the racemisation transition state) still reads `?`.
- Checked against GFN2-xTB optimised minima of 1,2-cyclohexadiene, -cycloheptadiene and -cyclooctadiene (both enantiomers each, plus a hydroxyl-substituted six- and seven-ring and a nine-ring control), a hand Newman projection for every one, and InChI's `/m` partition on the rings of 8 and 9. InChI writes no stereo layer for an allene in a ring of 6 or 7 whatever the twist, so those two are covered by the hand check and by the reader not depending on ring size; the tests record that gap as a fact.
- The reason `axial_small_ring` now means a cyclic allene in a ring of **five or fewer** atoms (it was eight or fewer); rings of 4 and 5 stay `?` and refuse `Ra`/`Sa` labels because no geometry was checked for them. It is still reported by `stereo_not_represented`, the CHEMKIN `STEREO_NOT_REPRESENTED=` marker and the species-entry warning, with the new ring size. Entries already stored with `?` for a ring of 6 to 8 are development data and are not rewritten: deposit a geometry or a `stereo_label` to settle one.
- A chirality mark in the SMILES of an allene in a ring of 6, 7 or 8 (for example `C1=[C@]=C(F)CCC1`, which reads `Ra`) is now read too; it was ignored while those rings were never settled. Marks on allenes in rings of five or fewer stay ignored.
- Frontend: the "cyclic allene" text for `axial_small_ring` now says a ring of 5 or fewer.

## Allene SMILES marks are read (2026-11-02)

- **Client: `tckdb-client` unchanged (0.182.0), `tckdb-schemas` 0.147.0.** No migration, no schema change, no new environment variable. No stored row is rewritten. Part of #832 (part 2 of 3).
- **What changes.** A chirality mark on the central atom of an allene (`NC(Br)=[C@]=C(O)C`) now sets the entry's axis token, `Ra` or `Sa`, where it used to leave `?`. The reader follows the OpenSMILES extended-tetrahedral rule on the text itself (implicit hydrogens right after their atom, ring-closure digits at the digit, the end written first first), permuted to (CIP-higher, lower) at each end; `@@` is `Ra` in that order.
- **Checked against an independent labeller.** 442 spellings of 17 molecules (both marks, CDK respellings under random atom orders, ring closures on an end atom, bracket-hydrogen ends, explicit and isotopic hydrogens) agree with the label CDK 2.13 and the Centres 1.2.1 CIP labeller give the same text (`M` is `Ra`, `P` is `Sa`). Centres labels nothing for two of the texts (a ring digit on the central atom; ten others like it are labelled directly), so those rows carry the label of CDK's canonical re-export and are marked so. CI has no Java, so the labels are committed (`backend/tests/fixtures/allene_marks_centres.json`) with the jar URLs, versions, sha256s and command; `backend/scripts/dev/generate_allene_marks_witness.py` regenerates them. The OpenSMILES specification's own example is checked by hand from its depiction.
- **Read-side structure search changes too.** The query's descriptor comes from the same reader (`descriptor_of_mol`), so an entry-level isomeric search for `CC=[C@]=CC` now looks for the entries whose descriptor is `Ra` (it used to look for `?`), and `CC=[C@@]=CC` for `Sa`.
- **Fixed on the way.** A standard-isotope label in the text (`[1H]`, `[12C]`) made the raw re-parse one atom longer than the identity molecule and crashed the text matching with a `KeyError`; the same latent crash existed for a cumulene mark on main (`[1H]C(F)=C=C=CC`). The raw parse now clears standard isotopes as the identity molecule does, and a text that cannot be matched reads nothing instead of raising.
- **Contradictions are now refused for allenes.** An allene mark that disagrees with a geometry or a supplied `stereo_label` is `species_stereo_contradiction`. Cumulene `/` `\\` marks are still ignored.
- **Warning.** `axial_marks` (under `species_entry_stereo_not_represented`) now means only a mark on an allene that could not be read; its sentence says so.
- **Not changed.** Small-ring allenes, the pseudo-asymmetric centre between two allenes (`allene_dependent`) and odd-cumulene marks stay `?`.

## Register coverage for deposit warnings; scan values are checked against their geometries (2026-11-01)

- **Client: `tckdb-client` unchanged (0.182.0), `tckdb-schemas` 0.146.0.** No migration, no schema change, no new environment variable. No stored row is rewritten.
- **New warning `scan_point_coordinate_disagrees_with_geometry`.** A scan point's `coordinate_value` is the internal coordinate itself, measured on that point's own geometry (ADR 0020). When the stored values of a scan coordinate disagree with the coordinate measured on the points' geometries, the scan is accepted as sent and one warning per coordinate series is returned, placed on the scan calculation. The check is the one the ADR 0020 report script already ran; it now runs after the flush on every route whose calculations can carry a scan (conformer, transition state, computed species, computed reaction, thermo, statmech, transport). The real ARC scan payloads under `tests/fixtures/arc_runs` still hold the superseded relative-sweep convention, are kept in it on purpose, and now earn this warning. Values merely rounded to few decimals are not a disagreement (unless they are an evenly spaced grid, gaps allowed: those are labels and are judged tightly; declare `step_size` for a grid whose step is finer than 5 units of its last decimal, otherwise it is judged as rounded values), and a constant offset under the tolerance ceiling (1 degree, 0.1 angstrom) is reported as `small_constant_offset`, which names no cause.
- **Register.** One new entry (51: a species entry states one stereo configuration, `species_stereo_contradiction`); five warning codes are now under existing entries (12: `term_symbol_mismatch`, `electronic_state_contradicts_method`; 22: `freq_list_incomplete_for_geometry`; 25: `network_state_energy_sources_partial`; 49: the new scan warning). Entries 1-50 keep their numbers. Entry 13 is evidence-only by decision, with its read path named. Every other warning stays in the code catalogue.
- **`WARNING_CODES.md`**, generated beside `REFUSAL_CODES.md` in `tckdb-schemas`: every warning code, with TCKDB's sentence and its register entry. `python -m tckdb_schemas.contract --warnings` prints its path.
- Two unreachable warning-code fallbacks in the deduction path were removed (no behaviour change).

## Atomic electronic-state warnings on every route that accepts an atom (2026-11-01)

An earlier note said the atomic-electronic warnings (`missing_atomic_electronic_levels`, `missing_atomic_spin_orbit_correction`, `atomic_electronic_degeneracy_contradicts_term`) came only from `/uploads/statmech`; they also come from the two bundle routes, and now from every other route that can carry a single atom (#836). No code, threshold or field is added or changed.

- **`POST /uploads/thermo`** (and its job, and the thermo records of `POST /bundles/submit`): the spin-orbit warning, judged on the record's own `applied_energy_corrections`. It is not judged when the thermo cites a calculation or statmech whose corrections the request cannot see: `existing_statmech_id`, a source calculation by `existing_calculation_id`, or a protocol supporting calculation by `calculation_ref`. A thermo with no enthalpy content (only `s298_j_mol_k`, or points with only `cp` or `s`) has no energy for a spin-orbit shift to be missing from, so it is not judged unless it lists corrections; enthalpy content is `h298_kj_mol`, `enthalpy_formation_0k_kj_mol`, a NASA polynomial, a Wilhoit `h0_kj_mol`, or a point with `h` or `g`. The computed-species and computed-reaction bundles apply the same rule to their `thermo` block. A thermo carries no levels, so none is said about them.
- **`POST /uploads/conformers`** (and its job): levels, degeneracy and spin-orbit, judged on the request's statmech (its own `scientific_origin`, the one stored on the statmech row) and corrections. The levels warning is stored on the statmech row, the spin-orbit warning on the conformer.
- **`POST /uploads/networks/pdep`** (and its job): levels and degeneracy for a species with a statmech block, on `species['<key>'].statmech.electronic_levels`. The route has no corrections field, so it cannot see whether spin-orbit energy was applied and does not say.
- The direct routes and the jobs return the same warnings, and each is stored on its own record.
- Closes the known limit in the entry below.

## A warning's message is TCKDB's sentence for its code, not the depositor's words (2026-10-31)

- **Client: `tckdb-client` 0.182.0, `tckdb-schemas` 0.145.0.** No migration, no schema change, no new environment variable. No stored row is rewritten.
- **What changed.** A deposit-time warning's `message` used to be written by each producer and quoted what the depositor typed: a transition-state label, a local payload key (`species['h']`), a conformer label, a file name, a software or level-of-theory name, a title. The upload response and the job result (`GET /jobs/{id}`) therefore said those words in TCKDB's voice. Every producer now builds its warning with `UploadWarning.from_code(field=..., code=..., context=...)`, and the `message` is `render_message(code, context)`: the same call a public read makes. The upload response, the job result, the stored row and the read carry one sentence.
- **Where the values went.** The sentence uses only numbers, counts, TCKDB tokens (enum values, a program name parsed from an uploaded log, an element symbol) and the like, all from `context`. A label that helps you find the problem sits under `context.depositor_supplied` (for example `{"transition_state_label": "TS0"}`), which is depositor-typed text and is marked as such. `field` is unchanged: it is the path into your own request.
- **Match on `code`, never on `message`.** The wording is TCKDB's and can change; the code and `context` are the contract.
- **Wording.** A message no longer repeats the depositor's text. Every remedy and scientific consequence the old message carried that needs none of the depositor's words is kept in the sentence (for example what to send instead of a named-composite single point, why tau was chosen and how to tighten it, the linearity threshold, the master-equation caveat on a reported solve). Where the old message named the depositor's own key, label, file or title, that text is now under `context.depositor_supplied`, and the program, method and values the sentence needs are tokens in `context`. A sentence also says which branch happened (tau recorded, assumed from the program default, or not recorded; a Hessian file that held no matrix versus a log whose block was unreadable; a banner split into version and revision versus name and version).
- **`context.depositor_supplied`** is a dict of named strings, lists of strings and lists of records of strings (for example `not_compared` is a list of `{state_key, reason}` records); an entry that holds nothing is dropped, and an entry of a wrong shape is logged and dropped (a warning never fails an upload). No other context key holds depositor-typed text: every other string is a value of a closed set its key names (an enum token, the assumption table's program and method family, a public ref, a parsed program key, a version number), and a test applies that rule to every warning any test builds. Public refs (`twin_ref`, `sibling_ref`, `release_ref`) are structured values a client can link; they are kept in `context` and out of the sentences.
- **Why tau is what it is** now names the program, method family and rule of an assumption (a documented default, ORCA's documented numerical frequencies for VV10 and double-hybrid functionals, ORCA before version 5 having no analytic meta-GGA Hessian, ORCA 5 and later having one), the grid and optimisation values of an analytic tau when they are among the tight ones tau knows (otherwise "not tight" or "not recorded"), and the stored basis in a late-deck warning. Also kept: the exact excited-state method of an electronic-state deduction, the family a kinetics upload named when it is canonical, per-quantity deltas of a composite log mismatch, and which record (statmech or thermo) a composite link warning is about.
- **Bundle submit** messages (`messages[]`) now carry the warning's `context`, so `depositor_supplied` reaches a bundle depositor too.
- **Public `field`.** Every bracket that is not a plain integer position is replaced by `[*]`, including unquoted keys (`transition_states[ts1]`) and keys containing a quote (`species['o'k']`). The pressure-dependent network warnings for a transition state now quote the key like every other path (`transition_states['ts1']`).
- **Placement.** A warning's calculation key is read back out of its `field` with the same tokeniser the public path uses (`field_keys`), not a regex over the quoted text, so a key containing a quote, a backslash or `']` lands on its own calculation and not on the submission.
- **Jobs.** A warning recorded on a job is rebuilt from its code and context when the job result is assembled (`UploadWarning.from_stored`), so its sentence is TCKDB's whatever was stored.
- **One owner for the sentences.** `tckdb_schemas.deposit_warning_messages` (moved from the backend; `app/services/deposit_warning_messages.py` re-exports it) because `tckdb_schemas` emits warnings itself. A sweep test deposits every upload kind with sentinel keys and labels and fails if any appears in a message or in an unmarked context value.
- **Stored rows** deposited earlier keep the text they were deposited with, as before; a public read already rendered them from the code.

## An unrecorded Hessian method is assumed from the program default when a deposit is judged (2026-10-31)

- **Client: `tckdb-client` 0.181.0, `tckdb-schemas` 0.144.0.** No migration, no schema change, no new environment variable. No stored row is rewritten.
- **What changed.** `tau` (ADR 0012) now resolves, in order, from a recorded `freq.hessian_method`, then the producing program's assumed default for the payload's own software and level-of-theory method (the 2026-09-04 table: Gaussian and ORCA, stored with an `assumed_*` basis), then 50 cm-1 `protocol_not_recorded`. This happens when the deposit is judged, so persistence stores exactly the tau and basis the deposit was judged at. The post-validation swap and the #834 re-resolution in `persist_calculation_result` are removed.
- **Behaviour change, minima.** A Gaussian DFT minimum with a -40 cm-1 mode and no recorded method was accepted (judged at 50). It is now refused as `n_imag_contradicts_minimum` (assumed tau 30). A mode below the assumed tau is still accepted, stored at the assumed tau.
- **Loosening, stated plainly.** Gaussian CCSD(T) and QCISD(T) are judged at 80 cm-1 (finite differences of energies), so minima with 50 <= |nu| < 80 that were refused are now accepted with the warning, and transition-state extra modes in that band are no longer flagged. A `freq.hessian_method` that is present but unrecognised keeps 50 cm-1; CIS is matched exactly (CISD and CID are finite-difference from gradients, 50).
- **Input decks are read before judging.** A producer may ship input decks as `input` artifacts and no `parameters`; the backend parsed `freq.hessian_method` from them only after validation. The detector now lives in `tckdb_schemas.hessian_method_detection` (single owner; the Gaussian and ORCA parsers import its route/input-block readers and keyword tables). Order: recorded parameter, inline deck, assumed default, 50. A recorded method that contradicts the deck is refused with the new `hessian_method_contradicts_input_deck` (422). Previously both rows were stored and nothing compared them. Standalone calculation/conformer/transition-state payloads carry no `artifacts` and a deck uploaded later through the artifact route is not seen at validation: those paths keep today's behaviour. The ops lister reports stored-state evidence, not a replay of validation: it resolves from the stored parameter rows (which include rows parsed from decks attached later through the artifact route) and the stored software release (banner reconciliation can re-point a version-less ORCA release after the freq result was stored), so it can list a record that a re-upload today would accept.
- **Deck reading details.** Gaussian: every spelling of `Freq`/`Frequency` and its options is read, `EnOnly` beats `Numer`, look-alike keywords and other keywords' options are not read. ORCA: `NumFreq` beats `AnFreq`, and a `#` comment ends at the next `#`. The backend parsers store the shared reading as one row. The classifier now recognises the double hybrids and meta-hybrids the tables name (DSD-*, revDSD, PWPB95, mPW2PLYP, B2GP-PLYP, pr2SCAN50, mPW1B95, BB1K...), so ORCA double hybrids reach the numerical row.
- **Stored rows keep the deck's text.** The Gaussian parser keeps every `Freq` option row exactly as written (case included); only the winning option's row carries `freq.hessian_method`, and a new spelling with no generic row (`Freq(Numer)`) gets one appended. The ORCA parser emits one `freq.hessian_method` row per deck whose `raw_key` is the winning directive as written (`NumFreq`, or `NumFreq NumGrad`), so no row's raw text contradicts its canonical value.
- **NumFreq with NumGrad.** An ORCA deck whose keyword lines carry both is a Hessian from energies (`finite_difference_energy`, 80, the canonical value for a Hessian built from energies); `NumFreq` alone stays gradient-based. The parser's stored row follows the same rule (ORCA 5.0.4 manual, 8.3.2 and 9.24.5). **Gaussian double hybrids** (B2PLYP and mPW2PLYP included) get no assumption: the sources available do not confirm analytic frequencies for them.
- **ORCA release gate.** Before ORCA 5, meta-GGA functionals are assumed `assumed_finite_difference_gradient` (50); ORCA 5 and later and plain GGA/hybrids stay analytic (30); with no usable version a meta-GGA gets no assumption. Double-hybrid and VV10/non-local functionals are assumed `assumed_finite_difference_gradient` (50) on any version, known or not: the manuals document numerical frequencies for them (page references in the PR). Sources are in the table note of `hessian_method_assumption.py`.
- **Register: 49 -> 50 entries.** `hessian_method_contradicts_input_deck` has its own blocking entry, #50, in a new group ("Vibrational frequency provenance") that sorts last, so every existing entry keeps its number: the numbers are stored on `deposit_warning.register_entry` and cited from docs. `tests/db/test_scientific_check_register.py` pins the main-era numbers.
- **A deck uploaded later warns.** When an input deck attached through the artifact route states a Hessian method of a different kind from the one the stored tolerance basis rests on (analytic, or numerical from gradients or energies), a `hessian_method_disagrees_with_stored_tau_basis` warning is stored on the calculation (the #837 deposit-warning rows, `written_by` the uploader) and shown under `record_warnings`. The stored tolerance is not changed. Agreement, a deck with no frequency directive and a `protocol_not_recorded` basis warn nothing. The message and context carry TCKDB's method tokens (`stored_method`, `deck_method`, with `stored_basis`), so a gradient-versus-energy disagreement reads as one; the check runs inside a savepoint (`isolated_best_effort`) like its sibling hooks, so it cannot fail the upload. Its public sentence is in `deposit_warning_messages.py` (warning codes are not in the error catalogue, which lists error bodies only); no register entry was added.
- **Behaviour change, transition states.** The extra-imaginary-mode flag was judged at 50 and stored at 30; it is now judged at the stored tau, so a -40 cm-1 extra mode on a Gaussian DFT saddle is flagged. Warn tier only: nothing about transition-state blocking changed.
- **One owner for the table.** `tckdb_schemas.hessian_method_assumption`; `app/services/hessian_method_inference.py` re-exports it.
- **Stored records.** `backend/scripts/ops/list_tau_redecided.py` lists (read-only, public refs only) stored minima that would now be refused and transition-state rows whose flag would flip, and counts the rest. Nothing is relabelled.
- Docs: ADR 0012 amendment 2026-10-31, the scientific check register (the tau fallback printed under entries 15, 17 and the reaction-coordinate softness check), the depositor guide.

## Deposit-time warnings are shown with the record when it is read (2026-10-29)

- **Client: `tckdb-client` 0.180.0, `tckdb-schemas` 0.143.0.** Migration `f7a2c9e4b183`: a new table, `deposit_warning` (no deployed table is touched, no backfill).
- Until now a deposit's `warn`-tier findings reached the depositor once, in the upload response, and survived only inside the upload job's result. A later reader of
  the stored record saw none of them. Each warning is now stored beside the record it concerns, in the same transaction as the deposit, and shown on the record's reads.
- **Storage.** One row per (submission, record, content hash), where the hash covers the code, payload position, message and context: only truly identical
  warnings dedupe, so two single points at one named method each keep theirs. Each row carries the code's register entry (`NULL` for the many codes the register does not
  list), the payload position, the message, the optional `context` (JSON-safe: a NaN or Infinity is null, in the stored row, on the read and in the upload response alike) and a `check_version`. One marker row (`code IS NULL`) per checked record
  says "this record was checked", so "nothing fired" and "never checked" differ.
- **Placement.** The workflows say which row they built from which payload object, and a warning lands on that exact record: a `kinetics[0]` path on that kinetics
  row, `species['h'].thermo` on that thermo row, a bundle-local calculation key on that calculation, a bundle-root provenance gap on every kinetics row the
  workflow wrote it to, a producer that iterates rows on the row it is about, and a `composite_delta` correction warning on the thermo of the species it was applied to (its field carries the full `species['k'].applied_energy_corrections[i]` path). There is no "primary record" fallback. A warning whose subject is a shared identity row
  (species entry, reaction, literature, a ref fragment) is never put on that row: it goes to this deposit's single result record for that species or reaction,
  or, with none, to the submission. Any other warning that cannot be placed is stored on the submission, logged, and that deposit writes no marker rows, so its records read
  `not_recorded` rather than a false "recorded, nothing fired".
- **Isolation.** The rows describe the deposit and get no vote on it: they are written inside a SAVEPOINT, and a failure rolls it back, is logged and leaves no rows and no
  markers. Each submission writes its own rows. The table refuses UPDATE, DELETE and TRUNCATE always (as `record_reproducibility_assessment` does), under an approved record
  too; INSERT stays open so a later artifact upload can add a warning.
- **Read.** `record_warnings` sits in the envelope of every detail read (calculation, transition-state entry and concept, statmech, transport, network, network solve, conformer
  observation) and of the per-parent kinetics and thermo reads, by default, a list with one entry per record the response names, each carrying its public ref. List and search responses do
  not carry it. `status` is `recorded` (items are exactly what fired, possibly none) or `not_recorded` (deposited before this change, or its deposit could not place every warning).
  `status` describes the deposit-time check only: `items` can still list a warning a later artifact upload added. Warnings never change a value,
  order a list or gate selection, and the curated profile shows them like any other evidence; a hidden ref inside a warning's `context` blanks that context and keeps the warning.
- **Upload responses** are unchanged except that each warning has an optional `context` (`charge_mismatch`, `multiplicity_mismatch`, `sp_energy_payload_log_mismatch`
  and `sp_energy_filled_from_log` fill it today).
- **Paths covered.** Every upload route, the upload job worker (the same rows on the same records as the direct route, pinned by a test), `/bundles/submit` thermo and kinetics, and
  `POST /calculations/{ref}/artifacts` (stored under the submission the calculation's deposit belongs to, or, when it has no live submission, on the calculation alone). Not covered: the admin
  provenance-correction route and the ThermoML file route.
- **Register.** The `upload_warning` channel now reads "returned alongside the accepted upload, and stored with the record it concerns, which shows it under `record_warnings` on that
  record's detail reads and on the per-parent kinetics and thermo reads". The register still has 49 entries.
- **Whose words.** The depositor's own text (a transition-state label, a local calculation key, a species key) is never presented as TCKDB's. A warning's public `message` is rendered
  at read time from its code and structured `context` (a fixed sentence per code, with the producers' numbers where they state them), never from the stored text; the public `field` replaces
  depositor keys with `[*]` and keeps positions. The stored `message` and `field` are unchanged (the rows are append-only, the record of what was said at deposit) and are shown as
  `depositor_message` / `depositor_field` only to the deposit's owner and to curators and admins (the `GET /jobs/{id}` rule); they are absent for everyone else. A depositor-typed value
  a producer puts in `context` sits under `context.depositor_supplied`. A test sweeps the producers and fails when a code has no sentence. Upload responses are unchanged.
- **Deposit-level warnings.** `deposit_warnings` sits beside `record_warnings` in the same envelopes: a list of `{submission_ref, items}` for the warnings no one record could take (an
  energy-correction scheme shared by a bundle, an unattributable warning), once per submission a named record belongs to, in stored order. Nothing is copied onto a record. `submission_ref` follows
  the existing auth-only rule (omitted for an anonymous reader). **Contract change:** a router dependency now resolves the optional caller on those reads, so a credential that is present and
  invalid (a revoked key, an expired session cookie) answers 401 there, as it already did on the calculation read; it used to read as anonymous. A client holding a stale
  session cookie should drop it on the first 401: `GET /auth/me` now answers 401 *and clears* a stale `tckdb_session` cookie, as logout does. Those reads are also sent `Cache-Control: private` and
  `Vary: Cookie, X-API-Key`, because the answer depends on the caller.
- **Who sees the stored text.** Each warning row records who wrote it (`written_by_user_id`: the submission's depositor for a deposit's rows, the uploader for an artifact's). `depositor_message` /
  `depositor_field` go to that user and to curators and admins only, so a curator's artifact warning is not shown to the depositor as theirs, and an artifact warning with no submission is the
  uploader's. Under the curated profile `deposit_warnings` is built from the records the response lists, so a withheld record's submission contributes nothing.
- Known limits: #835 (most codes are not in the register) and #836 (the atomic-electronic warnings are not emitted on every path).

## A minimum's imaginary modes are judged against tau (2026-10-29)

- **Client: `tckdb-client` unchanged (its validation does not mirror this rule), `tckdb-schemas` 0.142.0.** No migration: the frequency result already carries `imaginary_mode_tau_cm1`, its basis and `imaginary_mode_structural_flag`.
- A species entry declared a `minimum` used to be refused for any imaginary mode. Now each imaginary mode is compared with `tau`, resolved by `resolve_tau` from the calculation's recorded protocol exactly as for a transition state (15 / 30 / 50 / 80 cm-1; 50 cm-1 when the protocol is not recorded).
  All modes below `tau`: accepted with the new warning `minimum_imaginary_modes_below_tau`. Any mode at or above `tau`: refused as before (`n_imag_contradicts_minimum`), with the same doors (`vdw_complex`, or a transition-state payload).
  A count with no deposited magnitudes is still refused: a mode nobody measured is never assumed soft.
- Stored: the deciding `tau` and its basis on `calc_freq_result`, and `imaginary_mode_structural_flag = false` (judged and not flagged; `NULL` stays "never judged"). The stored tau is the one the deposit was judged at, not the assumed-default tau of the 2026-09-04 amendment.
- A minimum that designates a reaction coordinate is refused (`n_imag_contradicts_minimum`; it was refused before as well, for its imaginary mode). Every frequency calculation on a conformer upload is judged, each warning located at its own `calculations[i].freq_result`.
- Unchanged: the transition-state rules, the van der Waals complex warning path, and every stored row. Read-time imaginary-mode projections report beside the warning and never gate it.
- Scientific check register entries 15 and 17 and ADR 0012 / 0008 (amendment and note) are updated; the depositor guide gains "A soft imaginary mode on a minimum".

## Allene Ra/Sa and odd-cumulene E/Z in the stereo descriptor (2026-10-29)

- **Client: `tckdb-client` 0.179.0, `tckdb-schemas` 0.141.0.** Migration `e5b2c8d1f947` (a new revision: `species_entry` is deployed). Closes #827; known limits in #832.
- The descriptor gains two whole tokens, `Ra` and `Sa`, for an allene's axis (`Ra` = IUPAC `M`, `Sa` = `P`). An odd cumulene (a butatriene and longer) takes `E` / `Z`.
  Both are read from geometry: the torsion between the two CIP-higher substituents about the end-to-end axis. An allene must lie between 10 and 170 degrees
  (a flat axis is not read), an odd cumulene within 30 degrees of planar.
- Not read: SMILES marks on an allene (RDKit drops them on sanitising and no validated reader exists), `/` `\` marks on a cumulene (validated against InChI for
  butatrienes, but InChI writes no stereo layer for five cumulated double bonds, so the reader is not shipped), and cyclic allenes in rings of eight or fewer atoms.
- `species_entry_stereo_not_represented` now means only: the symmetry cap, a cyclic allene in a ring of eight or fewer, a centre or double bond that depends
  on an allene's sense (`CC=C=CC(C)C=C=CC` has four stereoisomers but three possible descriptors), a cumulated chain with a tied pair of stereo-bearing arms at one end (`cumulene_tied_end`, a never-settled `?` element), and an allene or cumulene deposited with only SMILES marks.
  A `?` that a geometry or a label could settle is `species_entry_stereo_unresolved`. The read field `stereo_not_represented` and the CHEMKIN marker follow.
- Migration `e5b2c8d1f947`: the descriptor check constraint accepts `Ra` / `Sa`; every live entry with a `?` allene or cumulene is re-read from its linked
  geometries and filled in place when they agree (printed as `entry ref: old -> new`, or `0 changed`). Entries whose geometries disagree, entries without a
  geometry and merged-away entries are listed and left. A fill that would collide with a live entry stops the migration with a list. `downgrade()` stops with a
  list if any entry holds `Ra` / `Sa`.

## Derive network channel kind from its states (2026-10-28)

- **Client: `tckdb-client` 0.178.0, `tckdb-schemas` 0.140.0.** Migration `a7c4e1f9b268` rebuilds the `network_channel_kind` enum.
- A channel's kind is a function of its two states: well to well is `isomerization`, bimolecular/termolecular to well `association`, well to bimolecular/termolecular
  `dissociation`, bimolecular/termolecular to bimolecular/termolecular `exchange`. Termolecular is treated like bimolecular, so every pair has a kind.
- The upload field `kind` is optional. Omitted, the server fills it in; supplied and agreeing, accepted; supplied and disagreeing, refused as
  `network_channel_kind_mismatch` (422), naming the channel key, the supplied kind and the derived kind.
- `stabilization` is removed from the enum (nothing used it). The migration recomputes every stored channel kind from its states (as a declared repair on the one column `kind`),
  stops with a list if a channel joins a state it cannot classify, and recreates the PostgreSQL enum.
- The PDep ingestion script uses the shared rule and raises on a pair it cannot map instead of defaulting to `isomerization`.
- Frontend: `dissociation` channels have their own connector style and legend entry.

## Stereo isomerisations, duplicate network states, stereo in exports and UI (2026-10-27)

- **Client: `tckdb-client` 0.177.0, `tckdb-schemas` 0.139.0.** Third part of DR-0038. No table or column changes and no migration.
- A cis-trans isomerisation (`Z-2-butene -> E-2-butene`) is a reaction between two entries of one species. The graph reaction (`chem_reaction`) already
  accepted equal species on both sides (reproduced on `main`; nothing to change there). A `reaction_entry` whose reactant and product **entries** are the same
  is now refused unless the deposit carries a transition state or a kinetics record: `reaction_entry_null_reaction` (422, blocking, no row ids; the message names
  the missing evidence). A degenerate exchange (`H + H2 -> H2 + H`) deposited with its transition state or its rate is accepted, on the transition-state,
  kinetics, computed-reaction and network routes; a bare one (reaction upload, network reaction list) is refused. An atom mapping counts as no evidence of its own:
  the only routes that take one already carry a transition state.
  A stereo isomerisation and its reverse (both irreversible) share one `chem_reaction` because both sides hold the same species (the hash keys the two sides
  separately, so in general `A -> B` and `B -> A` are two rows) and differ in their entries' roles.
- **Reaction participant rows are one per distinct entry per side.** `reactions/search`, `/browse`, `/full` and the review queue served one row per occurrence
  (`H + H -> H2`: two H rows) while each row also carried the species-level coefficient (2), so a consumer summing the rows read 4 H. Each distinct entry is now served
  once per side with `stoichiometry` = how many times it occurs there; two entries of one species on a side each keep their own count. Rows are ordered by the first position each entry was written at, and `participant_index`
  is that first position, on every surface (one shared rule, `reaction_participants.py`). The equation string is built by one shared function from the occurrence rows, as written (every
  occurrence, in participant order: `[H] + [H][H] + [H] -> ...`), so search, browse, `/full`'s `reaction_entry.equation` and the transition-state read give the same string for the same
  entry. Against `main` that string is unchanged on every surface (an intermediate form that grouped repeated entries on search never shipped). Consumers: the web app already collapses repeated rows (it now reads the right count), the Python client CLI prints `2 H`; nothing depended on the repeated rows.
- A computed-reaction bundle's kinetics fit whose entries are the bundle reaction's (same direction, any order) attaches to the canonical reaction entry instead of getting an
  entry of its own; a reverse-direction fit of a non-degenerate reaction still keeps its own entry (pinned by an existing test).
- Entry labels for incomplete stereo are flat: `? unresolved`, `E,? partial`.
- One state of a pressure-dependent network naming the same species entry twice (two species keys that resolve to one entry) was a raw `UniqueViolation` on
  `pk_network_state_participant` (HTTP 500); it is now `network_state_duplicate_participant` (422, a sibling of `..._duplicate_composition`: it is about one state's
  own participants, and its remedy is a `stoichiometry`).
- Reaction search flattens stereo marks per DR-0038, so a search for `C/C=C\C -> C/C=C/C` also returns entries whose sides are unresolved (`? -> E`). That is by design.
- Two states of one pressure-dependent network with the same composition (two species keys that resolve to one entry, or one state declared twice) were a
  raw `IntegrityError` on `uq_network_state_network_id`, an HTTP 500. They are now refused before any row is written as `network_state_duplicate_composition`
  (422), naming the two local state keys.
- CHEMKIN export prints each entry's stereo in the `! SMILES=` comment (chem.inp SPECIES, therm.dat, tran.dat, and the network export): the entry's isomeric
  SMILES where it has one, else the constitution SMILES, then `STEREO=<descriptor>`; `STEREO_RESOLUTION=partial|unresolved` marks an incomplete entry and
  `STEREO_NOT_REPRESENTED=axial|cumulene` an element no data can settle. The importer reads the first token after `SMILES=` and ignores the rest.
- Reads: species-entry records (species search, structure search) gain `stereo_not_represented` (`["axial"]`, `["cumulene"]` or empty). `species_entry_label`
  (reaction equations, entry links, network state labels, every read that names an entry) is now built from the descriptor and its resolution, so an unresolved
  entry reads `? unresolved` and a partial one `E,? partial` instead of no label; the review-queue subject chemistry gains `stereo_descriptor` and
  `stereo_resolution` beside `stereo_label`. Entries whose stereo is wholly unknown therefore change label text; no stored value changes.
  Symmetry-cap entries are not listed in `stereo_not_represented` (known gap).
- Frontend: the species-entry page and entry cards read stereo from the descriptor and its resolution. "Achiral" only for a NULL descriptor; partial and
  unresolved entries say so (their display `stereo_label` is NULL by design); an allene axis says "axial stereo not represented".

## Curated detail pages serve unreviewed records badged (2026-10-26)

- **No client type change.** Step 7 of ADR 0023, the last step. Under `profile=curated`, a detail read (every route that resolves one record by
  ref or id: the scientific `*_ref_or_id` routes, and the legacy entity detail routes) now serves any record that is not `rejected` or `deprecated`,
  with its review badge (`review_status_by_ref`). Before, it answered 404 for anything below `approved`. A `rejected` or `deprecated` record still
  answers the same 404 as a ref that names nothing, and the default (exploratory) behaviour is unchanged. Lists, searches, browses and selects keep
  the `approved` floor (a select request resolves the refs it names through `resolve_selection_handle`, which keeps it).
- What a served detail embeds follows the evidence rule: a `/reaction-entries/{id}/full` participant or entry, a supersession successor, a
  network solve's channel barriers, and the usage a level of theory, correction scheme or frequency scale factor lists are shown badged unless
  withheld. A search row of those reference records still counts the floor's population.
- A legacy detail read under `curated` states the record's review status in an `X-TCKDB-Review-Status` response header (the raw entity payloads
  have no badge field).
- A served detail counts what it lists: the counts and `has_*` flags of a transition state (and its entries), a conformer group and observation, a calculation (`has_dependencies`) and a transport record agree with the collections beside them, and the scientific network detail lists its unreviewed solves badged. `POST /networks/{ref}/kinetics/evaluate` is a population of fits and keeps the `approved` floor.
- `X-TCKDB-Review-Status` is set on single-record legacy responses only, and it and `X-TCKDB-Hidden-By-Default` are declared in OpenAPI and exposed to browsers (`Access-Control-Expose-Headers`).
- The ref guard's "subject below the floor" net (renamed `SubjectNotShown`) applies to the rows of `records` only; the `record` of a detail read
  is checked against the withheld set. No schema or migration change. ADR 0006's second seam is amended by ADR 0023.

## Curated reads check made-under inputs (2026-10-26)

- **`tckdb-client` 0.173.0.** Step 6 of ADR 0023. Under `profile=curated`, a route that asks for `check_inputs` (the thermo and kinetics entry-scoped
  lists with `include=assessments`, and the statmech and transport by-ref reads) now compares a stored assessment's inputs with today's, as an
  exploratory read does. Whether a stamp is current is a property of the record and its stored stamp, not of the reader: the stamp was computed from the
  full set of inputs without a read profile, and the recomputation reads no profile. `state`, `stale_reason` and `inputs_checked` are identical under both
  profiles. The answer is a state and a reason, never a ref.
- **Removed:** `made_under.inputs_unchecked_reason` (it only ever said `curated_profile`) is gone from the read model, the OpenAPI document, the client type and the
  frontend. Pre-release; no compatibility shim. The cost guard is unchanged: only the routes that bound their page compare inputs.
- No schema or migration impact. No rubric pin changed.

## The species key is the constitution; stereo lives on the entry (2026-10-26)

- **Backend, `tckdb-schemas` 0.138.0, `tckdb-client` 0.176.0.** A species is its stereo-blind canonical SMILES plus charge and multiplicity; which
  stereoisomer a deposit is lives on the species entry as a canonical stereo descriptor (`E`, `R,S`, `E,?`; `?` for an element nothing pinned down; one
  string per stereoisomer). Every geometry, the marks in the SMILES and a supplied label each fill the elements the earlier ones left unknown, and any
  element two of them state differently is refused (`species_stereo_contradiction`). `stereo_label` becomes display text; free text is refused. Allene axes
  and cis/trans across longer cumulenes are not represented yet: they are always `?`, with the warning `species_entry_stereo_not_represented`.
- **Migration `c7e2a9f4d138`** recomputes every species key, merges the species, reactions and entries that now collide, re-points their results to the
  survivor and KEEPS the merged-away rows (public ref and own history), marked `merged_into_*`, forwarding one hop. Approved rows change only through
  declared repairs; a collision it cannot express, differently labelled entries that would merge, or two standing release selections for one subject
  stop the migration. The downgrade cannot un-merge, and the upgrade refuses a database that went down through it.
- New refusal codes `species_stereo_contradiction` and `species_stereo_label_invalid`; new warning `species_entry_stereo_unresolved`.

## Conformer basins are connected components (2026-10-26)

Closes #812. A conformer basin no longer depends on the order its structures were uploaded in.

- **The defect.** A basin was matched against one stored reference, the first structure deposited into it. Three n-butane structures 18 degrees
  apart (0, 18, 36 against a 20 degree tolerance) made three different partitions from the six orders they can arrive in, and a recompute rebuilt
  the reference from the first member, so it reproduced the defect. Any calculation type could also create or extend a basin, so a scan point
  could bridge two minima, and trans and gauche ethylamine (one shared N-H position) shared a basin.
- **`torsion_basin` version 3.** A basin is a connected component of the species entry's *defining* observations (an `opt` or `composite`
  primary with a final geometry, not stated as unconverged), two linked when the unchanged `symmetry_existence` rule (20 / 30 degrees) says they share a
  basin, evaluated both ways round so the symmetry cap cannot make linkage order-dependent. A single point, scan point or partial optimisation is
  filed into a basin but never links two. A new defining structure matching groups in several basins joins the oldest and the younger groups are
  merged into it (the emptied row is kept, with `merged_into_conformer_group_id`, and both reviews reset to `not_reviewed`).
- **The two hydrogens of an `-NH2` or radical `-CH2` top are compared as a pair** under one assignment, so a planar top still matches its swapped
  form and a pyramidal one no longer matches a structure that shares only one N-H.
- **The representative is the medoid**, derived from the members (smallest summed best-mapping torsion distance, ties to the lowest observation
  id) and stored for reads; it is not what an upload is matched against and no energy enters anywhere. A basin whose members are not all within
  tolerance of each other (a chain) is a *wide basin*: stored (`basin_is_clique = false`, `basin_span_deg`), shown on the conformer-group read as
  `wide_basin` and `basin_span_deg`, never split automatically.
- **A merge that touches approved records is owed, not made.** The API role cannot declare a repair, so the bridging observation joins the oldest
  group and a `conformer_group_merge_pending` row records the merge; the owner-role reassignment completes it through `accepted_science_repair`
  (`reassign_conformer_groups` over `entries_with_pending_merges`).
- **Review fixes (same PR).** (1) A bridging upload now takes the pending path for any group that carries a statmech basin declaration or
  ensemble member, approved or not: the database refuses every edit of those, and the API role cannot declare a repair. (2) The recompute
  no longer lets one group row claim two basins. (3) A structure that defines nothing is filed again after every upload, by the function
  the recompute uses, so the recompute straight after an upload is a no-op; one that cannot be moved by the API role is recorded as owed.
  (4) "Defining" is decided on the output geometries actually attached (an optimisation with no `final` output defines nothing, live and
  stored alike). (5) `Repairs.declare` raises, by column name, when a declaration already in force in the transaction does not cover the
  columns reassignment writes; `REASSIGNMENT_REPAIR_COLUMNS` is exported so a migration that declares first can declare the union.
  (6) A new member updates the stored medoid, clique flag and span from k comparisons instead of k-squared (`basin_distance_sums_json`).
  (7) A write that cites the `cg_` ref of an emptied group (thermo target, statmech basin declaration or member, kinetics selection locator)
  is forwarded to the group that took its members. (8) The conformer-group read gains `merge_pending` (the target group's ref and the reason).
  (9) A wide basin is reported through the Phase D advisory mechanism: `--check wide-basin` on a `cg_` ref (rubric `wide_basin_consistency`,
  one append-only `record_machine_review` row, no effect on status or trust).
- **Second review round.** (1) An owed re-file no longer creates a conformer group: the decision to move is taken before any row is made, and a
  re-file owed is one open `conformer_group_merge_pending` row per observation (`kept_conformer_group_id` NULL, updated in place by later uploads,
  closed when no longer needed); the owner job creates the target basin's row when it completes it. The read keeps the two kinds of owed work apart
  (`merge_pending` has a target group; `refile_pending` has none). (2) A move is owed only when a write it makes would be refused or would give the next
  recompute real work (an approved observation; a thermo/statmech record resting on that very observation; the group's representative when the group has
  dependents), not whenever the group has a dependent. (3) A group a merge emptied is never matched by the fingerprint-less fallback, and the kinetics
  selection locator by kind skips it. (4) The thermo and statmech select endpoints forward a basin ref that names an emptied group and say so
  (`forwarded_from_conformer_group_ref`; `tckdb-client` 0.174.0). (5) The basin is decided on the geometry the recompute reads back, by one shared function
  (`primary_structure`): the first `final` output, else the first input.
- **Listing wide basins.** `GET`/`POST /scientific/conformers/search` take `wide_basin` (`true`: `basin_is_clique IS FALSE`; `false`: `IS TRUE`; a group with no
  optimised member matches neither) and `min_span_deg` (`basin_span_deg >= x`), backed by the partial index `ix_conformer_group_wide_basin`. They are filters:
  the order is the route's, unchanged, and a review floor applies to the listed groups. The flag is the stored fact about the group's optimised members, as
  for the representative; the `wide-basin` Phase D check stays on demand. `tckdb-client` `search_conformers(wide_basin=..., min_span_deg=...)`.
- **Third review round.** (1) `statmech/select` (and its manifest) resolves a basin ref through the visibility guard before forwarding, so under `profile=curated` an
  emptied group the floor hides is the same 404 as an unknown ref. (2) A re-file moves selections (and unapproved thermo targets) the way an inline merge does; it is owed
  only when a trigger would refuse: an approved observation, statmech records, an approved thermo, or a selection an accepted kinetics record cites. (3) Conformer search
  refuses an unknown key on GET (`unknown_query_parameter`) and in the POST body (`extra_forbidden`). (4) A forwarded select records
  `request.forwarded_from_conformer_group_ref` in its manifest, only when set; no manifest format bump (an optional key, absent otherwise, ignored by older readers; the
  statmech checksum covers it).
- **Schema (revision `b7e4c9a2d518`).** Nullable `conformer_group.representative_observation_id`, `merged_into_conformer_group_id`,
  `basin_is_clique`, `basin_span_deg`; nullable `conformer_observation.mapped_coords_json`; the table `conformer_group_merge_pending`; the version 3
  scheme row as the default; and a data step that recomputes every entry through the existing declared-repair machinery (dependents follow their own
  calculation's observation, `content_hash` recomputed, no group deleted). Idempotent. The downgrade makes version 2 the default again and drops what the
  revision added; it cannot un-merge. The conformer-group read gains `merged_into_conformer_group_ref`, `wide_basin` and `basin_span_deg` (OpenAPI
  golden regenerated).

## The client defaults the enthalpy reference declaration (2026-10-26)

- **`tckdb-client` 0.172.0.** The thermo builders (`Thermo.scalar`, `Thermo.nasa`, `Thermo.points`) set `enthalpy_reference_kind="formation_298k"` when the
  argument is omitted and the record carries enthalpy content, so most depositors never type it. An explicit value (including an explicit `None`) is kept,
  and a record with no enthalpy gets no default. The payload carries the field, so every stored record still holds an explicit claim.
- **The server is unchanged**: no server-side default, and a deposit that bypasses the builders must still state the declaration or is refused with
  `enthalpy_declaration_absent`. No schema or migration impact.

## Method family and DFT rung; thermo and kinetics take the full provenance filters (2026-10-26)

- **A method family and a DFT rung classify a level of theory's method.** `family` is one of `dft`, `wavefunction`, `composite`,
  `multireference`, `semiempirical`, `force_field`, `unclassified`; a density functional also has a rung 1 (LDA) to 5 (double hybrid).
  Level-of-theory reads carry `method_family`, `dft_rung` and `method_classification` (`method_family_classification`, version 1, held in
  the version registry). It is derived from the method name at read time, so there is no migration. **It is a classification, not an
  accuracy measure**: the ladder covers DFT only, and accuracy depends on the property. It is a filter fact: never a sort key, a
  tie-breaker, a select default or a "best" label (`docs/specs/browse_order.md`).
- **Corrections made before merge.** `b97` (Becke 1997) is a hybrid (rung 4) while the `b97-d*` family stays rung 2, so a row that ends in a dispersion
  suffix is looked up exactly before the suffix is stripped; `ci` is `unclassified` (Molpro's `CI` is MRCI); a leading `u`/`r`/`ro` is read through
  to a classified method; and more Gaussian, ORCA and Molpro spellings are listed.
- **New filters** `method_family` (one or a list), `dft_rung_min`, `dft_rung_max` (a bound implies `dft`) on the level-of-theory search
  and browse, the calculation search and species-calculation search, the species browse, the transition-state search and browse, thermo and kinetics (per-entry reads, searches and selects).
  They are matched on the same calculation as the other provenance fields, and a calculation the profile hides never matches.
- **Thermo and kinetics take `method`, `basis`, `software_version`, `workflow_tool`, `workflow_tool_version`** beside `level_of_theory_*`
  and `software`, and **one source calculation has to match all of them** (search, per-entry read and select). Until now level of theory
  and software were matched through any calculation each, independently, so a record could match level X from one calculation and
  software Q from another. Thermo and kinetics manifest formats move to version 5; a recorded decision in format 4 is refused on replay.
- **`scientific_origin`** (`computed`, `experimental`, `estimated`) filters thermo, kinetics and statmech search, the per-entry thermo and
  kinetics reads, and the thermo, kinetics and statmech selects.
- `tckdb-client` 0.171.0. OpenAPI golden regenerated. The `computed_transition_state` rubric pin is re-pinned without a version bump
  (recorded override: the shared provenance filter it reaches gained optional parameters that no existing call passes).

## Curated profile: trust and selection follow the evidence rule (2026-10-26, step 5 of 8)

Under `profile=curated`, what a returned record rests on is now read by the evidence rule in the trust checklists and in the selection
loaders: an unreviewed or under-review calculation, declared member or conformer observation is used and shown with its badge, and only a
`rejected` or `deprecated` one is withheld. The record floor still decides which records a list, search or select returns or compares.

- **Trust.** A kinetics record's and a transition-state entry's checklist reads the calculations the evidence rule leaves visible, so the
  badge, the saddle-point box and the scoped assessment behind them read the same population (they could differ for an unreviewed
  frequency result). Exploratory is unchanged.
- **Selection.** Structure select (the calculations a basin rests on, their lineage, validation evidence, and the conformer observation
  inside a group), statmech select (source calculations and declared members), network select (a validation entry's reference solve),
  relative energies (the observations inside a compared group) and the source-finding gate of thermo and kinetics select. A
  transition-state entry stays a record and still gates its own evidence; the caller's own `min_review_status` still holds unreviewed
  evidence out.
- **Exports.** No export population moved: the export and relative-energy routes list or compare records. The ML export's energy rows keep
  their calculations approved-only, now a named exception (owner decision Q7, `ml_dataset.ml_energy_row_floor`) with its own test. Dataset
  releases are unchanged.
- **Replay.** A replay judges a source calculation, a lineage parent, a declared member and a basin's observation by the evidence rule and
  the records themselves by the record floor, so a curated manifest with an unreviewed source replays and one with a rejected or
  deprecated input is refused. The structure and relative-energy manifests move to format 5: a basin determination records its
  conformer observation's and that observation's group's status apart (the group is a record, the observation is evidence), and
  a replay judges each by its own rule. Formats 4 and earlier are refused. The other manifests keep their formats.
- **Rubrics.** `computed_kinetics` and `computed_transition_state` are re-pinned without a version bump (recorded in the pins file):
  stored and exploratory verdicts are unchanged; curated read-time verdicts may change.

No migration; no schema change.

## Curated profile: filters match through linked evidence (2026-10-26, step 4 of 8)

Under `profile=curated`, a filter on linked records (method, basis, software, workflow tool, level of theory, `scientific_origin`,
the `has_*` evidence flags, `dependency_role`) now matches through any linked calculation or conformer observation that is not
`rejected` or `deprecated`, including not-reviewed and under-review ones. Rejected and deprecated evidence never takes part in a
match, and no total or hidden-by-default count moves because it exists. The statmech, transport, conformer and calculation searches
now do this too (they matched through every linked record before), through the shared `apply_calculation_provenance_filter`. Also
moved to the rule: the thermo and kinetics filters, the select routes' `filters`, species browse, transition-state search and browse,
and the network, solve and network-kinetics searches, and the energy-correction-scheme `used_by_calculation` filter. A filter ref that names
rejected or deprecated linked evidence (`parent_calculation_ref`, `child_calculation_ref`, `conformer_observation_ref`) matches nothing. The record population stays on the approved floor, and exploratory is
unchanged. Counts, flags and derived levels on a returned record follow in step 3. No migration; no manifest or rubric change.

## A kinetics record can state its bath gas (2026-10-25)

A PLOG or Chebyshev fit, or an apparent rate at a stated pressure, is a statement about a collider: a table fitted for Ar is not one for N2. A reaction-level
kinetics record can now say which bath gas it was obtained for, where the depositor states it. A network solve already could (`network_solve_bath_gas`).

- **Schema.** New table `kinetics_bath_gas` (revision `a4c8e1f7b392`): `(kinetics_id, species_entry_id, mole_fraction)`, primary key on the pair,
  `CHECK (mole_fraction > 0 AND mole_fraction <= 1)`. No backfill: an existing record has none, which reads as "not stated". The downgrade refuses while any row exists.
- **Upload.** `bath_gas` on `POST /uploads/kinetics` (and on a kinetics contribution bundle) is a list of `{species_entry, mole_fraction}`; on
  `POST /uploads/computed-reaction` a fit's `bath_gas` is a list of `{species_key, mole_fraction}`. Optional; empty means not stated and nothing is inferred.
- **Refusals (422).** `kinetics_bath_gas_at_high_pressure_limit` (a bath gas on a `high_p_limit` rate), `kinetics_bath_gas_mole_fraction_sum` (the fractions do not sum
  to 1 within 1e-9, the rule a network solve's bath gas already follows), `kinetics_bath_gas_duplicate_species` (one species named twice, including two spellings that
  resolve to one species entry).
- **Read.** Each kinetics record carries `bath_gas` (`species_entry_ref`, `mole_fraction`), null when none was stated; the kinetics export carries it too.
- **Accepted science.** Once a kinetics record is approved its bath gas can be neither added, edited nor removed.
- **No contradictions.** A stated bath gas is refused, under `kinetics_declaration_contradicts_record`, when the applicability declaration says `high_pressure_limit`,
  when a declared `specified_collider` is not exactly the bath gas at 1, when a declared `fixed_mixture` has other species or fractions, or when the fit's linked
  network solve states a different bath gas. Nothing is inferred from either statement; the selector still reads only the declaration.
- **Bundles.** A kinetics bundle exports the bath gas as species content and a re-import writes the same rows.

## Calculation dependencies are acyclic, enforced by the database (2026-10-25)

A new Alembic revision (`e2f2b3fb6725`) adds a row trigger on `calculation_dependency` that refuses an INSERT, or an UPDATE of either
endpoint, whose parent is already reachable from its child. No column changes. The refusal is a coded 409, `calculation_dependency_cycle`,
naming the two calculations by public reference. Diamonds stay legal; self-edges stay the `not_self` CHECK's. The upgrade stops, listing the
calculations by public reference, if the table already holds a cycle; it never edits an edge. Because a cycle can no longer be written, the readers' `dependency_cycle` outcome is removed (structure and statmech selection, and
the `cycle_detected` evidence key of the reproducibility rubric's `upstream_dependency_snapshot`); traversals keep a visited set. No verdict
can change. The three affected rubric pins were re-pinned without a version bump. A bundle whose `depends_on` forms a ring is refused at validation with a 422 naming the depositor's own keys. The lock the trigger takes is statement-level, so it is acquired before the accepted-science row locks (no deadlock); it is held to the end of the transaction. Async job errors are now a code and public sentence (or a generic one), never a raw exception string, and a deterministic refusal is not retried. The accepted-science immutability message names the record by public reference. `tckdb-client` 0.168.0 gains the rejection code.

## Curated profile: nested refs follow the evidence rule (2026-10-25, step 2 of 8)

Under `curated`, a nested ref is now withheld only when the record it names is `rejected` or `deprecated` ([ADR 0023](docs/adr/0023-curated-profile-floor-applies-to-records-linked-evidence-is-badged.md)).
A ref to a not-reviewed or under-review record is shown, with its badge where the model has one. This flips nested display in
responses, selection documents and the export streams in one go. The `ref_guard` is split into the evidence set
(`withheld_evidence_refs`, drives every nested withhold) and the record-floor set (`below_floor_refs`, used only to fail loud when
a response's subject is below the floor). The legacy entity reads follow the evidence set for pointer columns, embedded records and
id filters; the ML export's conformer refs do too, while its energy rows keep their calculations approved-only. Lists, counts,
levels, matching, the trust and selection loaders' own populations, made-under comparisons and detail-by-ref are unchanged and
arrive in later steps.

Badges. Under `curated` every scientific response envelope has `review_status_by_ref`, the review status of each gated ref it
still names (a withheld ref is not in it; null under the default profile; no extra statement). Export lines carry the same map.
The subject net now knows each response model's identity path (`SUBJECT_IDENTITY`, with a completeness test), so a service that
forgets its floor fails closed whatever the model. Until steps 3 to 5 a response can name an unreviewed calculation beside a
count or level that leaves it out.

Version effects. A curated selection document now names the not-reviewed and under-review evidence it used to replace with a
placeholder or leave out, so the thermo, kinetics, statmech, structure, network and relative-energy manifests move to **format 4**. Each
records its `read_profile` and, in it, `linked_evidence_withheld` (`["deprecated", "rejected"]` under `curated`, `[]` otherwise); a
format-3 manifest is refused on replay, not read as the new rule. The relative-energy manifests (and their comparison) move to format 4 too. The
`computed_transition_state` rubric is re-pinned without a version bump (ADR 0023). Stored and exploratory verdicts are unchanged; curated read-time
verdicts may change, because a curated read now supplies not-reviewed and under-review evidence to the grading. The grading code is untouched.

## Curated profile: counts, flags and levels follow the evidence rule (2026-10-25, step 3 of 8)

Under `curated`, the counts, flags and derived levels of a returned record now follow the evidence rule of [ADR 0023](docs/adr/0023-curated-profile-floor-applies-to-records-linked-evidence-is-badged.md):
a linked calculation that is `rejected` or `deprecated` is not counted, sets no flag and supplies no level; one that is merely
not reviewed or under review is counted and supplies its level, as the response already names it. Before this step a response
could name an unreviewed calculation and, beside it, a count, a flag or a level of theory that left it out, and a statmech, thermo
or conformer summary still counted a rejected one. Under `exploratory` nothing changes.

- **What moved.** Transition-state entry and concept summaries (calculation counts, per-type coverage, `has_*` flags, available
  sections, the validation descriptor, the saddle-point block, the per-type level and software maps); conformer group and
  observation counts and flags; network source-calculation counts, per-participant state-energy sources and `partial_sources`, and a
  validation entry's reference solve; statmech `evidence_summary`, `available_sections` and `levels`; thermo and kinetics `levels`,
  primary level of theory and evidence checklist; the analytics provenance flags; the CHEMKIN transport linearity witness; a
  reaction's `has_path_search`.
- **Levels and no borrowing.** A level is a fact about the calculation that supplied it. When every calculation that could
  supply it is withheld, the level and its source go together (`null` and `null`); the derivation still reads every link, so no other
  calculation (the optimisation for a single point, a sibling at another level) is put in its place. A level another shown calculation also
  supplies stays. The thermo `provenance.level_of_theory` is null with a withheld primary calculation. The kinetics helper is renamed
  `_without_levels_from_withheld_calculations`; a shared helper does the same for statmech and thermo
  (`withhold_levels_from_calculations`).
- **Statements.** No statement per record is added: the verdict is read beside the rows in the statement that already loads the
  statmech links and torsions; per page, thermo makes one lookup for matching (before paging), one for display and one for a
  linked statmech's verdict, kinetics two (links, and the optimisations reached by dependency), and the network and conformer
  counts none of their own.
- **Reviewed and fixed.** The thermo evidence checklist picks each role's target from every link and then drops a withheld one
  (it never fills the role from the linked statmech); a withheld linked statmech contributes no flag, level, primary calculation
  or declared energy level; the traced conformer comes from no withheld primary. The kinetics checklist counts only transition-state
  entries that clear the floor (entries are records), reads no validation row of a withheld target, and names the entry through a
  shown source only.
- **Unchanged here.** Transition-state entries, network solves and reaction kinetics stay records (floored). The trust and
  selection loaders, usage lists on reference rows (what uses a level of theory, a scale factor or a correction scheme),
  made-under comparisons and detail-by-ref arrive in later steps. Matching (step 4) already follows the same rule, so a filter such
  as `has_irc=true` agrees with the flag it filters on.
- **Version effects.** None. No rubric changed (`generate_rubric_pins.py --check` is clean without a re-pin), the selection
  manifests are unchanged (format 4 already records `linked_evidence_withheld`), and no API field is added or removed.

## Conformer basins: symmetric groups, hydroxyl and amine rotors, stated tolerances (2026-10-26)

In plain terms: two geometries of one molecule are now filed as the same conformer when some relabelling of the molecule that its own
structure allows makes every rotor match within a stated tolerance. Before, a nearly planar aryl group could land in two conformers
depending only on which side of 0 degrees the program printed, and rotamers that differ only in an O-H or N-H orientation (ethanol
trans and gauche, syn and anti acetic acid, a hydrogen-bonded and a free hydroxyl) were filed as one.

- **New scheme version.** `conformer_assignment_scheme` `torsion_basin` gains version 2 (a data row; no schema change) and becomes the
  default. Its parameters are stored on the row: heavy-atom and methyl rotors match within 20 degrees, one- and two-hydrogen tops (O-H,
  S-H, O-O-H, N-O-H, -NH2, a radical -CH2) within 30 degrees, and the symmetry search is capped at 4096 mappings. The cap can only split a
  basin, never merge two, and is recorded on the observation when it is hit.
- **What changed in matching.** Same basin means *there exists* a graph symmetry under which every rotor is within its own tolerance. The
  earlier tie-break by lexicographically smallest quantised bins (discontinuous at the 0/360 wrap) is gone; the stored bins are display only.
  One- and two-hydrogen tops are now rotors; the two hydrogens of -NH2 and a radical -CH2 are interchangeable; methyl hydrogens are folded as
  before. Version 1 is no longer implemented.
- **Existing data is reassigned on deploy.** Revision `d3f8a1c6e92b` recomputes every species entry's basins under the per-entry advisory lock
  live uploads take, and prints a count report. A merge lands on the older group; a split leaves the original row with the original
  representative. A thermo target moves to the group holding the observation its own calculations came from, else it stays with the old
  representative's group; conformer selections follow the representative. Every group whose membership changed has its review reset to
  `not_reviewed` with a review event.
- **Approved rows move through the declared-repair path** (`accepted_science_repair`): one declaration per table naming the exact columns
  (observation link, scheme and fingerprint; thermo target), every changed accepted row recorded old to new. The accepted-science triggers
  are not disabled.
- **Statmech basins move too (owner decision).** `statmech_model_declaration` and `statmech_model_member` still refuse every UPDATE, except
  `conformer_group_id` under a declared repair (revision `a5d9c3e7b1f2` changes the trigger function only; it never disables it). Any other
  column, an undeclared basin edit, a NULL basin and a group of another species entry are still refused. They follow the same rule as
  thermo targets. A declaration's `content_hash` (which covers its basin and each member's basin) is recomputed in the same repair, and
  may change only because a basin moved in that transaction.
- **Nothing is deleted.** A group a merge empties keeps its row, public ref and review history; its review is reset like any group whose
  membership changed. A conformer selection that would duplicate one on the target stays where it is; a moved selection is stamped
  with the new scheme. The rigid-molecule fallback (no rotors) now takes the minimum RMSD over the same symmetry mappings, so ethane,
  methylamine, hydrazine and an ethyl radical no longer depend on the order of atoms in a file.
- **Cap.** Above the symmetry cap the result can depend on atom order in a deposited file; `symmetry_cap_hit` on the observation says so.
- **Not changed:** the both-terminal ("ethane") rule, methyl folding, the rigid-molecule RMSD fallback, trust rubrics (the rubric pin check is
  unchanged).

## Ensemble members state the convention of their relative energy (2026-10-25)

- `statmech_model_member` gains `relative_energy_convention` (migration `f3a8c5d1e947`, existing `energy_correction_convention` enum).
  It is present if and only if `relative_energy_kj_mol` is, and `other` is not allowed on a member (no note column; the network
  energy tables pair `other` with a note, a member has none). An energy without a convention is refused at upload.
- No backfill, no default: the upgrade refuses to run if a stored member already carries an energy without a convention.
- `tckdb-schemas` 0.137.0, `tckdb-client` 0.170.0 (dependency floor only). No new refusal code.

## Curated profile: records are floored, linked evidence is badged (2026-10-25, step 1 of 8)

Owner decision, recorded as [ADR 0023](docs/adr/0023-curated-profile-floor-applies-to-records-linked-evidence-is-badged.md): under
`curated`, the `approved` floor applies to the records a list, search or select returns; a returned record's linked evidence is shown
with its review badge, and only `rejected` and `deprecated` evidence is withheld. This step is documentation and a helper only
(`evidence_withheld_under_profile`, `evidence_visible_statuses`, `linked_evidence_predicate`, `ids_withheld_as_evidence`). Nothing
calls the helper yet, so **no read changes behaviour**; later steps move each site over and name their own version effects.

## Every list can be walked by cursor (2026-10-25)

Every browse and list read takes `cursor` and returns `next_cursor` (null on the last page) and, on cursor pages, `watermark`. `offset` stays, for "page N of
M", and is now described as what it is: deterministic only for a static corpus. Between two offset pages an upload that sorts above the
reader repeats a record, and a record leaving the visible set (a deprecation) makes the reader skip one; neither shows in the response.
A cursor holds the sort key of the last record delivered and a snapshot bound, so uploads during a traversal cannot shift the reader. It does not freeze review state (see below).

- Covered: the species, reaction, thermo, kinetics, statmech, transport, calculation, conformer, transition-state, network, level-of-theory,
  frequency-scale-factor, energy-correction-scheme, artifact, literature-record, structure-search and analytics reads, the per-entry
  thermo/statmech/transport/observation reads, the calculation point series, the custody record and its history, and the release list and ledger.
  Each POST search twin takes `cursor` in its body and shares the cursor with its GET form.
- Not covered, with the reason: the two NDJSON exports (a stream with no envelope), and the authenticated operations lists (admin users and
  curator tasks, submissions for review and mine, a submission's audit events and record links).
- A cursor is bound to its endpoint, filters and read profile (422 `cursor_query_mismatch`), cannot be combined with a non-zero `offset`
  (`cursor_offset_conflict`), and is refused when altered, forged, sealed under another key or from another version (`invalid_cursor`,
  exact version equality). Every value in it is checked against the sort first, so a forged cursor is a 422, never a 500.
- The cursor is opaque: encrypted and authenticated under a new setting, `PAGING_CURSOR_KEY` (32+ characters; required in `shared_private`
  and `hosted_public`, where the API refuses to start without it; `local` uses a public development key). It holds no readable record id. Rotating it
  invalidates cursors in flight (422 `invalid_cursor`; clients restart); nothing stored depends on it. The seal is AES-256-GCM (random 12-byte nonce, the cursor
  version as associated data) keyed from it with HKDF-SHA256, from `cryptography`, which is now a declared backend dependency
  (`pyproject.toml`, `environment.yml`, `uv.lock`).
- Under `profile=curated` a cursor names no hidden record: its key is a record already delivered, and its snapshot bound is the highest id the
  profile shows. The snapshot bounds insertions and does not freeze review state: `review_rank` leads the key, so approving a record the reader
  has not reached **skips** it, moving a delivered record from approved to under review delivers it **again**, and `species/search` delivers a species
  again after an entry is deprecated. A record deprecated before it is reached drops out. `species/browse` and the usage-derived lists (levels of
  theory, scale factors, correction schemes) are bounded by their own id, not by child rows. See `docs/specs/browse_order.md`.
- `next_cursor` and `watermark` are now fields of every list response, as they were on the analytics ones; `pagination.mode` (`offset` or
  `cursor`) replaces the analytics `request.pagination_mode`. The analytics cursor now ends exactly: `next_cursor` is null on a full last page.
- The cursor version is 4: a version 3 (or older) cursor is refused. An empty cursor page still reports `pagination.mode: cursor` and the watermark.
- Every `iter_*` helper in `tckdb-client` follows the cursor; the paged MCP tools take `cursor`. `tckdb-client` 0.167.0, `tckdb-mcp` 0.14.0;
  `tckdb-schemas` unchanged. No migration.

## Website lists are paged, and orders and picks are stated (2026-10-25)

Frontend only; no API, schema or migration change.

- **Paging.** The species-entry page's conformer, thermo, statmech and transport lists, the transition-state page's sibling saddle points,
  the reaction chooser's entries and the methods index's levels of theory used to show one page and say little or nothing about the rest.
  Each now says "Showing X-Y of N", pages by offset, and passes on the server's own display-order echo (`request.sort`) and its
  hidden-by-default count (`request.hidden_by_default`). The single-point energy join reads every page.
- **Orders and picks.** The conformer card order, the transition-state calculation row order, the network state-energy order and a
  sibling's one-line summary are labelled as display orders or as read from one named calculation, never as a preference. A conformer
  the page selects by itself is said to be only the first listed. The network page names which solve its energies came from, and the
  reaction chooser always says its title is read from the first listed entry (taken from page one, so it does not change as you page).
- **Selection and labels.** Paging the conformer picker never changes the selected conformer; a link to a basin on a later page opens it by
  its own ref, and a default pick is marked `selection=default` so the note survives a reload. Conformer labels resolve for basins on pages
  not opened. The single-point energies are read only when that tab is open, and say when they hit their page cap.
- **Several-of-a-kind picks.** Several solves, networks or correction schemes are named or labelled instead of the first being shown as the one.

## Select takes filters, and its exclusions are named defaults (2026-10-24)

A select call is now: the caller's filters, then requested eligibility, then the policy (still no method ranking), then the result
(`docs/specs/browse_order.md`). Every select route is covered: thermo, kinetics, network, statmech, and the structure calculation,
conformer and transition-state evidence selections.

- **Filters.** `filters` uses the matching search's vocabulary and matching. An unknown filter is a 422. The answer echoes the normalised filters
  and how many candidates they removed, and a `funnel` of what each step removed.
- **Eligibility.** Rejected and deprecated review status, an evidence-rubric hard fail, a confirmed blocking finding and a rejected calculation
  quality are named defaults. `eligibility: {include_rejected, include_deprecated, include_hard_failed_evidence, include_confirmed_findings}`
  lifts them; the answer lists every one (`name`, `applied`, `source`, counts) and each candidate says which default it passed only by override.
  The `curated` profile's floor is not a default and cannot be lifted.
- **Entries.** A species or reaction entry no longer excludes a record by its own review status (statmech candidates, calculations, conformer
  basins, relative conformer energies). A transition-state entry still gates its evidence.
- **Versions.** Manifest formats move to 3 (thermo, kinetics, network, statmech, structure, relative conformer energies) because a recorded
  decision now carries its filters and eligibility settings and the funnel; thermo, kinetics and statmech assessment semantics move to 2 because
  the recorded `eligible` flag is the verdict under the request's own settings. `tckdb-client` 0.166.0, `tckdb-mcp` 0.13.0; `tckdb-schemas`
  is unchanged (no upload field or refusal code changed).

## The made-under line (2026-10-24)

An assessment now says which rubric judged it, at which version, and whether that is still the version in force.

- **Wire (additive).** `assessments.deterministic_trust` and `assessments.reproducibility` carry `made_under`: `rubric`, `assessed_version`, `current_rubric`,
  `current_version`, `state`, `stale_reason` (`rubric_version`, `prompt_version` or `inputs_changed`) and `inputs_checked`. `state` is `current`, `stale`,
  `unassessed` or `inputs_unchecked`; the top-level `reproducibility.state` takes the same values. Version 0 means "stamped before the 2026-10 versioning reset"
  and is never current. `unassessed` is not `stale`. The ROUTE decides whether a stored assessment's inputs are compared with today's (tens of statements per
  record): statmech and transport by-ref reads always do; the thermo and kinetics entry-scoped lists only on an explicit `check_inputs=true` with
  `include=assessments` and `limit` of at most 10 (422 `assessment_input_check_limit` / `check_inputs_needs_assessments`; echoed in `request.check_inputs`);
  every other route compares the rubric version only and says `inputs_unchecked`, never `current`. A curated read never compares inputs, even when asked (`inputs_unchecked_reason: curated_profile`), so a hidden calculation's edit cannot move a visible verdict. `check_inputs` on any other route is refused (422 `check_inputs_not_supported`). The admin curator-task reads carry `made_under` for the stored
  machine review the task came from, by the currency rule. `tckdb-client` 0.165.0 types it; `tckdb-schemas` 0.134.0 carries the two new refusal codes.
- **Website.** One shared line (`MadeUnderLine`) with a Stale badge and a plain explanation ("It has not been re-assessed under the current version"; nothing
  schedules a re-assessment). On the transition-state entry page (under the Trust fact), on each thermo record (the reproducibility assessment, requested with
  `include=assessments`) and in the Machine findings queue.

## The rubric-change guard (2026-10-24)

A rubric's version now has to move when its rules move. `backend/app/services/trust/rubric_pins.json` pins a fingerprint of each current rubric (the trust
rubrics that declare checks, and both reproducibility rubrics); `tests/scripts/test_rubric_pins.py` and `backend/scripts/generate_rubric_pins.py --check`
fail when a rubric's checks or grading change without a bump, or a bump is not re-pinned. The walk fails closed on what it cannot follow. Maintainer steps:
`backend/docs/specs/automated_trust_layer.md`, section 18. No wire or schema change.

## Lookup and the legacy entity lists obey the visibility rules (2026-10-24)

`/lookup/*` and the raw entity lists (`/thermo`, `/kinetics`, `/calculations`, ...) used to ignore every visibility rule the scientific reads
obey: no review filter, no read profile, id order. They now follow `docs/specs/browse_order.md`.

- **Visibility and profile.** Rejected and deprecated records are hidden unless `include_rejected` / `include_deprecated` is set. Every
  legacy and lookup read takes `?profile=`; `curated` withholds records below the `approved` floor from lists, totals, counts and detail
  routes (a hidden record answers as an unknown id), and drops mentions of hidden calculations from the records it does show. A curated
  reader could previously reach below-floor records through the legacy lists: that is closed.
- **Order.** Lookup lists use the display order (`order` echoes it). Legacy lists stay `id` ascending and now say so (`order`, described as
  an administrative listing order).
- **Selection modes.** `/lookup` `selection=lowest_energy|latest|earliest` labels what it did (`selected_by`); `lowest_energy` across more
  than one level of theory is refused (422 `lowest_energy_across_levels`) instead of warning; an exact tie returns every tied record;
  `/lookup/species-calculation` searches every entry instead of the first by id.
- **Disclosure.** Lists report what the default visibility hid (`hidden_by_default`: counts and how to include them), under the exploratory
  profile only; under `curated` nothing about records below the floor is counted or named.
- **Closed after review.** A path id is judged as the id FastAPI bound (`+5`, `5.0`, ` 5` were not gated). A visible record no longer
  names a hidden record of any gated kind (registry of pointer columns, not a name suffix); embedded records, children of a hidden parent
  and id-typed filters follow the same rule. Applied energy corrections and species/reaction entries obey the default visibility and the
  floor. `GET /species-entries/{id}/conformer-observations/lowest-sp` is removed (a silent pick that named hidden records).
  `/workflow-tools` and `/workflow-tool-releases` list by `id`, as their echo says.
- **Parent rule.** A child of a hidden parent (an observation in a hidden conformer group, an entry of a hidden transition state) is hidden
  by the detail gate, by pointers at it, by id filters naming it and by embedded copies, under the request's visibility (one registry,
  `PARENT_OF`). Lookups report hidden entries in `entries_hidden_by_default` everywhere; `hidden_by_default` is always about records.
- **Entries never withhold records.** The scientific thermo, kinetics and species-calculation searches no longer drop a record because its
  species or reaction entry is unreviewed or rejected (floor and default exclusions alike). `/lookup/species-calculation` and
  `/lookup/reaction-kinetics` mark records on entries they do not list (`entry_listed: false`, `species_entry_unlisted` /
  `reaction_entry_unlisted`). The hidden-by-default count includes children hidden through a rejected parent.
- Packages: `tckdb-schemas` 0.133.0 and `tckdb-client` 0.164.0 (a new refusal code; the removed route). No schema or migration change.

## Browse is a browse: no evidence keys, no silent pick (2026-10-23)

Browse, filter and select are three operations, and a browse read now does only the first (`docs/specs/browse_order.md`).

- **One order.** Every browse list orders by the record's own review rank, then deposition time (`created_at` descending), then id. Evidence is
  no longer a key: `has_kinetics`, `has_transition_state` (reactions), `has_entries` (species) and the calculation `quality_rank` are gone from the
  orders and the key catalogue; they stay filters. Thermo and kinetics search order by the record, not its parent entry. A non-default order the
  request asked for (`ranking=`, `mode=`) is labelled in `request.sort.requested_by`.
- **No read picks.** `collapse` and `selection_policy` are removed from every browse read, and from the exports; sending either is 422
  `browse_parameter_removed` naming the select endpoint. `effective_order` and `selection_policy_applied` are gone with them.
- **Exports never pick.** The native NDJSON and ML exports list every qualifying record (`tckdb.export` and `tckdb.ml` are format version 2; the ML
  species record carries `thermos`, a list). CHEMKIN takes `thermo_refs` / `transport_refs` / `kinetics_refs` and refuses with 422
  `export_selection_ambiguous` (every ambiguous species or reaction, with its candidate refs) or `export_ref_unmatched`.
- **Filters match any linked calculation.** `level_of_theory_*` and `software` on thermo and kinetics no longer read one role-prioritised "primary"
  calculation. This also fixes the kinetics `software` filter, which raised `AttributeError` on any reaction with a source calculation.
- **Honest names.** `temperature_min` / `temperature_max` on the thermo and kinetics reads filtered nothing; they are now
  `coverage_temperature_min_k` / `coverage_temperature_max_k` (the old names are 422 `parameter_renamed`).
- **Hidden calculations match no filter.** The thermo level-of-theory and software filters ignore a source calculation the read profile hides
  (curated), as the kinetics ones already did; a record whose only level-B link is an unreviewed calculation is not found by asking for level B.
- **The ML export picks nothing either.** The ML reactions record lists every transition-state entry with its energy and geometry per level
  (`transition_states`), one barrier per entry and per level at which the TS and every reactant have an energy (`barriers`, each inside one level;
  absolute energies at different levels are never compared), and names each entry with none (`barriers_unavailable`). The ML species record
  carries `frequency_results` and `hessians` as lists keyed by calculation and level. (`tckdb.ml` version 2.)
- **CHEMKIN** leaves transport out entirely when `include_transport` is false, and reports unmatched refs and ambiguous subjects in one 422.
- **`post_collapse_total` is removed** from every pagination block, and `collapse` / `selection_policy` are refused on every scientific operation
  (a router-level guard), not only where they once worked.
- **Every list endpoint's echo is tested** against the order it served, on rows whose review status, time and id disagree.
- Packages: `tckdb-schemas` 0.132.0 (four refusal codes), `tckdb-client` 0.162.0, `tckdb-mcp` 0.12.0. No schema or migration change.

## Method-preference rules removed; one browse order, named (2026-10-22)

TCKDB no longer ranks one method above another, anywhere. The manifest-backed rules (E1 G4 over G3, the XYG3 versus B3LYP barrier,
the network and structure candidates) and everything that applied them are deleted, and the first record in a list is documented as display
order, never as a preference.

- **Selection.** With no rules, a selection over eligible records is `sole_eligible_candidate` (one), `incomparable_alternatives` (several, in one
  front, in display order) or `no_applicable_candidate`. The outcomes `policy_preferred`, `policy_conflict` and (statmech) `unresolved_comparability`
  are gone, as are `policy.rules[]`, `relations`, `rule_matches`, `pair_checks`, `rules_applied` and statmech's `edges`, `conflicts`, `undecided` and
  `protocol`. The request policy `method_preferred` is retired; `default`, `most_reviewed` and `latest` remain and are administrative.
  The request options that only applied rules are removed: network `objective`, `reference_model_ref`, `reference_outputs`; structure `apply_rules`,
  `objective`, `reference_model`; statmech `comparison_objective`, `reference_model_ref`.
- **Manifests.** The thermo, kinetics, network, structure and statmech decision manifests are format version 2; replay refuses the old shape as an
  unknown format. The H298 golden was regenerated: every decision that carried an edge or a conflict is now `incomparable_alternatives` in one front.
- **Browse order.** `under_review` now ranks equal to `not_reviewed` (a curator opening a record is not a verdict). Review floors still tell the two
  apart. The SQL rank in structure search is generated from `REVIEW_RANK`. Analytics orders by review rank, deposition time (`created_at`), id
  (keyset cursor version 2). Every browse and list response echoes `request.sort` as a structured display order (keys, directions, meanings, and a
  statement that it is not a scientific preference). See `docs/specs/browse_order.md`.
- **Renamed and re-pinned.** The structure and statmech intent `protocol_preferred` is now `protocol_coverage` (it lists the
  protocols that cover the request; the old name is refused). The relative-energy manifests are format version 2 and
  record the structure administrative-key version. The transition-state badge rubric `computed_transition_state` is
  version 2 and pins that key version, so its stored machine reviews read stale. Species browse with a substructure or
  similarity query echoes `heavy_atom_count` first; thermo search echoes its real entry-level order; thermo and transport
  with `collapse=first` carry `request.effective_order`.
- **Schema and migration impact:** none.
- Packages: `tckdb-client` 0.161.0, `tckdb-mcp` 0.11.0.

## Stored and wire strings split into a name and an integer version; every TCKDB-owned version reset to 1 (versioning PR-4, 2026-10-20)

**The last of four versioning PRs, and the one clients see: a deliberate wire break, once.** Migration: `c7d4a9e2b6f1_split_versioned_names`
(both directions; it rewrites stored data, bypasses the accepted-science freeze inside its own transaction and **unpublishes every release**,
see below). New environment variable: none. `tckdb-schemas` 0.131.0, `tckdb-client` 0.160.0 (floor `tckdb-schemas>=0.131.0`), `tckdb-qcschema` 0.9.1; `tckdb-mcp` unchanged. OpenAPI snapshot, producer
contract and API vocabulary regenerated. Four rule-manifest SHA pins moved and need the owner's explicit approval (listed in the pull request).

In plain terms: anywhere TCKDB used to write one string with a version stuck on it (`computed_thermo_v2`, `tckdb.dataset_release.v2`,
`gaussian_v1`, `"computed_thermo@2"`) it now writes the name and the version as two fields (`computed_thermo` and `1`), and the numbers all start
again at 1 because the earlier numbering referred to versions nothing can read any more. Versions that belong to someone else (Gaussian 16,
NIST's ThermoML release, a producer's own parser) are left exactly as given.

- **Stored columns (migration).** `record_machine_review`: `prompt_name` + int `prompt_version`, `rubric_name` + int `rubric_version`, int
  `context_schema_version`, `model` `external_cp_comparison` (the `rubric_versions_json` dict is gone: a review holds exactly one rubric). The
  migration **aborts** if any review's `rubric_versions_json` is not exactly one key. `record_reproducibility_assessment.rubric_version` is an
  integer. `submission_audit_event.details_json["schema_version"] = "machine_review_v2"` becomes `["format"] = {"name": "machine_review", "version": 1}`.
  `release_manifest`: `manifest_format_*`, `recovery_archive_format_*`, `review_policy_*` pairs replace the three fused columns.
  `conformer_assignment_scheme.version` is an integer. Every integer version the revision adds has a CHECK constraint (`>= 1`; `>= 0` where the pre-reset 0 can be stored).
  `uq_external_source_record_identity` includes `parser_name` and `mapping_name`.
  `execution_environment_manifest`: `schema_name` + int `schema_version`, `canonical_json` rewritten and `content_digest` recomputed with a frozen copy
  of the canonicaliser. `calculation` / `calculation_parameter` / `calc_hessian`: `*_parser_name` beside the text version (`gaussian_v1` becomes
  `gaussian_parameters` / `1`, `orca_v1` and `orca_v2` stay two different parsers as `orca_parameters` `0` and `1`, a producer's own stamp is kept
  verbatim under the name `producer`). `external_source_record`: `mapping_name`, ThermoML stamps `thermoml_cp` / `thermoml_cp_mapping` at `1`
  (only rows that are ThermoML; any other row aborts the upgrade); `molecular_property_observation.external_source_parser_name`;
  `conformer_assignment_scheme` `torsion_basin` `v1` becomes `1` and its content-derived `public_ref` is recomputed.
- **Releases are unpublished (owner decision 3).** A release manifest's format tag sits inside its frozen checksum, so it cannot be relabelled.
  The migration deletes every `release_manifest` and `release_artifact` row and sets each **published** `dataset_release` back to `draft`
  (`published_at` cleared); a **withdrawn** release stays withdrawn with its `published_at`, `withdrawn_at` and `withdrawn_reason` intact. The DOI
  and every `release_selection` row are kept, so **a minted DOI points at an unpublished release until it is re-published**.
  Downgrade cannot restore the manifests and refuses to run while one exists.
- **The accepted-science freeze is bypassed, for this one revision only (owner decision 3).** The relabel touches provenance stamps on approved
  calculations. The migration disables every enabled user trigger on the tables it writes (recording its exact mode), rewrites, puts each one back in
  that mode (`ENABLE`, `ENABLE ALWAYS` or `ENABLE REPLICA`) and then raises (rolling everything back) if one it disabled is not back; a trigger that was
  already disabled is left as it was. No scientific value is read or written; no declared-repair machinery is used.
- **Everything stored as machine review or reproducibility assessment now reads stale, by design, and says why: old versions are stored as 0.** A
  rubric's latest old version on main becomes 1 (the same rubric; a frozen table in the migration, read from main) and every older version becomes 0;
  every prompt becomes 0 (the LLM prompt's wording changed while its version was reset to 1; a runner's old stamp had no version); a
  reproducibility rubric becomes 0. Version 0 is never current (`VersionRef` and every registry refuse it; the read side holds it in
  `StoredVersionRef`), so every pre-reset review reports `prompt_version_mismatch` and/or `rubric_versions_mismatch`. The context recipe version stays 1:
  no version is exempt from the reset. The downgrade restores a 0 exactly where one specific older version existed and refuses where several collapsed.
- **Split cleanly or abort.** Before writing, the migration inspects every stored shape and refuses (nothing committed) on a fused name it does not
  know, a look-alike parser stamp (`gaussian_v2`, `GAUSSIAN_V1`), a non-ThermoML source record, or a shape its downgrade could not restore exactly;
  afterwards it checks that no new `*_name` column still ends in a version segment. The downgrade restores the exact old strings or refuses.
- **Reset to 1.** All fourteen trust rubrics, the reproducibility rubric, the machine-review prompt, context schema and provider format, every
  selection engine's manifest format, policy, assessment-semantics and component versions, relative-energy, every rule (E1, XYG3, the network and
  structure candidates, the inactive council rules) and the four rule manifests, the document formats (dataset release, archive, export, ML export,
  deposit, review policy, execution environment, contribution bundle, replay sidecar) and TCKDB's own parsers. The four rule YAML files carry
  `name:` and `version: 1`, no `manifest_history`; their SHA-256 pins moved (every rule stays inactive; E1's approved status is unchanged).
- **Wire and API.** Trust `evidence.rubric` is the bare name with an integer `evidence.rubric_version`; `rubric_version` is an integer in the
  assessment summaries; the admin run-fake response carries `context_schema_version: int`, `prompt: {name, version}`, `rubric: {name, version}`;
  document headers are `format: {name, version}` objects (release, archive, export, ML export, deposit); release summaries carry `manifest_format`,
  `review_policy` and `recovery_archive` refs; selection manifests carry integer versions, `evidence_rubric` as `{name, version}`, `software` and
  `software_version` as two fields, and rule references as `{rule_id, rule_version}`; the producer-facing `parameters_parser_version` is
  `parameters_parser: {name, version}` and a Hessian's `parser_version` is `parser: {name, version}`; `bundle_version` is the integer 1.
- **More registries (dispatch by integer version, unknown refused).** Each engine's rules (`rules_registry`, with `rule_recorded_in` turning
  `UnknownVersion` into that engine's replay refusal), the dataset-release renderer, the machine-review audit-adapter payload formats, the
  document formats, TCKDB's own parsers, and each engine's assessment semantics.
- **Debt list: empty.** All 57 remaining rows are fixed, `MOVED_DEBT` and `RENAMES` and their script support are deleted, `COMPLETED_PRS` is
  {PR-2, PR-3, PR-4} and both ceilings are 0; only reasoned `ALLOWED` entries remain (botocore, the Gaussian IOp keyword, NIST's ThermoML
  release, a base64 payload, an arXiv id, an HPC module label, a database URL).
- **Strict wire versions.** A version written as a `Literal[1]` (`bundle_version`, the execution-environment `schema_version`) now refuses `true` and
  `1.0` (`ExactInt`). Every replay comparison of a recorded version or `{name, version}` block uses `same_value`, which does not let `True` pass for 1
  (thermo and kinetics `policy`, network `policy` and declaration versions, the statmech, structure and relative-energy `versions`).
- **Selection manifests carry `format: {name, version}`** in place of the bare `manifest_format_version` (and, for relative energy, the separate
  `manifest_format` name). The `assessment_semantics` block carries `name` and `version`, and its `source_findings` is a `{name, version}` pair
  (`structure_source_findings`) instead of a bare integer. The reader refuses a block with another engine's name, extra keys or a non-integer version.
- **Kept, and still bite:** stale marking, refusal of unknown versions, checksums, append-only results.

## Code names no longer carry a version; versions go through one registry (versioning PR-3, 2026-10-20)

**Renames plus registry dispatch; no stored value, no wire value and no version number changes.** Migration: none. New environment
variable: none. `tckdb-schemas` 0.129.0 (the contribution-bundle contract file and surface name); `tckdb-client` and `tckdb-mcp`
unchanged (neither used a renamed name). OpenAPI snapshot: the component `ContributionBundleV0` is now `ContributionBundle`, and
three route descriptions no longer cite `computed_transport_v1` / `computed_transition_state_v2`; nothing else moves.

In plain terms: a name in the code that had a version stuck on its end (`COMPUTED_THERMO_V2`, `ContributionBundleV0`) is now the stable
name (`COMPUTED_THERMO`, `ContributionBundle`), and the version lives in the object's own `version` field. Code that has to pick a
behaviour by version now asks a registry instead of a hand-written dictionary or constant.

- **Renamed (old to new):** the seven trust rubric constants (`COMPUTED_CALCULATION`, `COMPUTED_KINETICS`, `COMPUTED_THERMO`,
  `COMPUTED_STATMECH`, `COMPUTED_TS_STATMECH`, `COMPUTED_TRANSPORT`, `COMPUTED_TRANSITION_STATE`), the advisory rubrics
  (`EXTERNAL_CP_COMPARISON` and the six `*_CONSISTENCY`), `BOUNDS_V1` to `DEFAULT_BOUNDS`, `ContributionBundleV0` to `ContributionBundle`,
  `MachineReviewProvider{Finding,Result}V2` to `MachineReviewProvider{Finding,Result}`, `MACHINE_REVIEW_V2_SCHEMA_VERSION` to
  `MACHINE_REVIEW_SCHEMA_VERSION` (its value `"machine_review_v2"` is a stored string and moves in PR-4),
  `parse_machine_review_v2_payload`, `machine_review_v2_result_to_details_json` and `record_machine_review_v2_audit_event` lose `_v2`.
- **One rubric registry.** `RUBRIC_REGISTRY`, `OWNER_SCOPED_RUBRICS` and the machine-review `_ACTIVE_RUBRICS` tuple are replaced by
  `RUBRICS` (a `VersionRegistry` of every rubric, `startup_checked`), `RUBRIC_NAME_FOR_RECORD_TYPE` (record type to rubric name) and
  `OWNER_SCOPED_RUBRIC_NAMES`. `statmech_rubric_for` now returns the rubric *name*; callers resolve it with `RUBRICS.get(name)`. The
  evaluators and the admin trigger look their rubric up there, and the machine-review recipe is derived from `RUBRICS` so a new rubric
  cannot be left out of it.
- **Manifest formats go through registries.** Each selection engine (thermo, kinetics, statmech, structure, network) and the relative
  conformer energy manifests register their format in a `startup_checked` `MANIFEST_FORMATS` registry. The writer stamps the registry's
  current version; the reader looks up the version the manifest recorded. A missing, non-integer or unregistered version is refused with the same
  message as before (a manifest that records no version is never read as the current one). `SUPPORTED_MANIFEST_FORMATS` is gone.
  **Deliberately stricter:** the readers now match the recorded version as an exact integer, so a float (`2.0`) or a bool (`True`) is
  refused, where the old frozenset/`!=` readers accepted them because `2.0 == 2` and `True == 1`. Text, `null` and a missing key were
  already refused. No manifest this release writes is affected (they record a plain integer); only a hand-edited or foreign manifest.
- **Not converted, and why:** rule versions, policy versions and assessment-semantics versions are still text (`"1.0.0"`, `"2"`), and a
  registry version is an integer from 1, so they move to registries with the reset in PR-4. The dataset-release renderer and the
  machine-review audit adapter dispatch on a fused wire tag (`tckdb.dataset_release.v2`, `machine_review_v2`), which is also PR-4.
- Debt list: every PR-3 row is removed (111 rows); 57 rows remain, all PR-4. Two PR-4 rows whose f-string text named a renamed
  constant are declared in the new `MOVED_DEBT` tuple, which `check_versioned_debt_not_grown.py` accepts only for a row whose old text
  existed at the merge base, is gone from the head, has no higher count, and whose new text is the old text with only the whole-word
  identifiers of the declared `RENAMES` map replaced (each new name in that map must itself pass the version patterns, read from the merge
  base). An old row can be claimed by one move only. A move is printed once, while the base still has the old row; once it has landed it is inert.

## Legacy and replay-only versions deleted (versioning PR-2, 2026-10-20)

Pre-release, so only the current version of anything is read. Removed, with their fixtures and tests: the kinetics XYG3 0.2.0 replay rule and its manifest, the structure-rule 0.1.0 dual pin, pre-v2 assessment semantics, every previous selection-manifest format (thermo, kinetics, statmech and structure 1; network 2), the relative-energy v1/v2 projection, the dataset-release v1 renderer, the machine-review v1 (precheck) contract with `llm_precheck` providers and runner, the statmech owner transition report, and the dead parser stamps. Kept and tested: refusal of an unknown version, stale-assessment marking, checksums and append-only results.

- A manifest of a retired format, an assessment block that is missing or foreign, a rule version this release does not carry, or a machine-review payload without the current `schema_version` marker is now refused.
- `GET /submissions/{id}/ai-review-summary` reads the event's `status` (it read a `label` key no current event wrote, so `label` was always null).
- Thermo replay now refuses a rule resting on a different audited manifest digest, as kinetics, statmech and network already did.
- **Deploy note:** a release frozen under the retired `tckdb.dataset_release.v1` tag makes `verify_release` (and any re-render) raise `unknown_manifest_schema`. Releases frozen under the old tag stop verifying until PR-4's migration rewrites the stored tags; there is no compatibility path.
- Removed environment variable: `LLM_PRECHECK_PROVIDER` (setting `llm_precheck_provider`, type `LLMPrecheckProviderName`). Nothing read it after the precheck provider factory was deleted; `AI_REVIEW_ASSISTANT_MODE` selects the provider.
- `verify_release` now has a test that fails if the recorded `content_sha256` is not compared with the stored document.
- New refusal code `unknown_manifest_schema` (409), catalogued in `code_catalogue.py`. `tckdb-schemas` is 0.128.0 and `tckdb-client` is 0.158.0 (generated contract and `RejectionCode`).
- Schema impact: none. No migration. No new environment variable.

## One way to version things: `VersionRef`, `VersionRegistry`, and a guard (2026-10-19)

**New types and a guard test; no behaviour change.** Migration: none. New environment variable: none. OpenAPI snapshot: unchanged.
`tckdb-schemas` 0.126.0 (one new model); `tckdb-client` unchanged.

- A versioned thing TCKDB owns is a stable `name` plus a separate integer `version`, never a name with the version glued on.
  `VersionRef(name, version)` (tckdb-schemas) carries the pair and refuses a name that embeds a version. `VersionRegistry`
  (`app/versioning.py`) maps `(name, version)` to the implementation, with exactly one current version per name; a version-dependent
  function takes `version: int | None = None` and dispatches through it, and `UnknownVersion` is raised for a version that is not
  registered instead of falling back to the current one. `EvidenceRubric` gains `ref`; its unused `qualified_name` is removed.
- `backend/tests/test_no_versioned_names.py` fails on any new identifier, string constant, f-string or file name that embeds a version
  (`parse_machine_review_v2_payload`, `ContributionBundleV0`, `...RuleV0_2_0`, `tckdb.archive.v1`, `rules_0_1_0.yaml`). Everything that
  already violates the rule is listed, with the PR that removes it, in `backend/tests/versioned_names_debt.py`; that list can only shrink.
  The guard also scans f-string, `.format`, `%` and `+` builds, lowercase `foov2`, the YAML rule manifests, `integrations/mcp/src` and
  non-test `frontend/src`; chemistry (`cc-pV5Z`, `VV10`) is pinned as clean, and rule ids such as `K-XYG3-B3LYP-BARRIER` are valid names.
  `repo-gate.yml` runs `backend/scripts/check_versioned_debt_not_grown.py`, which compares the debt list with the merge base's copy so a
  count-for-count swap is refused. A startup check (`validate_version_registries`) fails the boot for a registry name with no current version.

## Curators can record structure-evidence findings (2026-10-19, #750)

**Additive route.** Migration: none (the table, its append-only trigger and its constraints already exist). New environment variable: none.
`tckdb-schemas` and `tckdb-mcp` unchanged. `tckdb-client` is 0.157.0: the two routes are registered in the parity ledger as curation workflow
(no typed method, as for the other curator routes) and `RejectionCode` gains twelve `structure_finding_*` members.

- `POST /api/v1/curation/structure-evidence-findings` (curator or admin) appends an authorized adjudication about a geometry, calculation or
  structure determination named by public ref. `GET` on the same path lists a subject's findings and whether each is still in force.
- Append-only: a correction is a later adjudication naming the earlier ruling on the same subject and stating the replacement verdict
  (`does_not_invalidate`, `unresolved` or `invalidates`). Corrections can themselves be corrected; nothing is edited or deleted.
- **Selection behaviour changes only for a corrected role invalidation or contradictory characterization.** Selections already read the newest ruling in
  force of each chain, and a finding no correction names reads exactly as before. What changes: a correction that continues a `role_invalidation` or a
  `contradictory_characterization` now keeps that claim's role and scope instead of reading as a whole-subject failure that bars every role.
  No stored manifest can contain such a chain, because no finding could be written through the API before this route existed, so the
  eligibility semantics are not re-versioned. The curator `GET` shows both the recorded `kind`/`role` and the `applied_kind`/`applied_role`
  that selections use.
- An in-force `invalidates` finding excludes the evidence from H298, kinetics and structure selection through the route, and a correction
  restores or reopens it. Before this, only tests that inserted rows directly could do either.
- Twelve new coded refusals, all prefixed `structure_finding_`; see the generated error-code docs.
- Spec: "Recording a structure-evidence finding" in `backend/docs/specs/automated_trust_layer.md`.

## Transition-state trust carries the scoped structure assessment (2026-10-19, #723)

**Additive field and a rubric bump.** Migration: none. New environment variable: none. `tckdb-schemas` and `tckdb-client` unchanged
(the client types `trust` as `JSONDict`). `computed_transition_state` is version 5; machine reviews stamped version 4 or 3 read as stale
and are re-planned, none is rewritten.

- `trust` on a transition-state entry (detail, search, the sibling `entries`, and `/reaction-entries/{id}/full`) gains
  `structure_assessment`: the structure assessment's own answer to one fixed, evidence-only question (`qualify_evidence`,
  `first_order_saddle`, `known_values`, no connectivity requirement), echoed as `task` so the same request to
  `POST /scientific/transition-state-entries/{ref}/evidence/select` returns the same answer. Other record types are unchanged.
- It runs on a single transition-state-entry detail read only. Every list surface carries the status `not_assessed_on_lists` and
  issues no statement for it. An entry with no declared saddle target reads `no_declared_target` and costs one statement.
- New zero-weight warning `declared_saddle_target_qualifies`: it fires when a declared target does not qualify or is contested. It
  means the declared target needs investigation, not that the transition state is disproved. Label, completeness, score and
  `is_certified` never read the assessment.
- The frequency-presence checks read the frequency result a declared target pins in role `curvature` (an entry that declares nothing
  keeps reading the newest attached result). Lists read the pins too, in one grouped statement per page or response, so the label and
  the passed/possible counts agree on the entry page, browse, search, the sibling `entries` and `/full`.
- `saddle_point` (the "N imaginary modes" block) follows the pin: it describes the pinned result and carries the new `basis` value
  `declared_curvature_witness`; with no declaration it is unchanged (`latest_direct_frequency`). When several declared targets each pin a frequency result, the checks pass if any pinned result passes the designation rule and the block shows that result; when none passes, both use the newest pin. Declarations of a rejected or deprecated entry pin nothing, on lists and on the entry page alike; under `profile=curated` a hidden frequency result is absent for the block and the checks, which then read the newest visible result.
- Under `profile=curated` the assessment runs under that profile: a target resting on a hidden calculation is unresolved and warns.
- The TS-entry page shows the assessment in plain words.

## The curated ref guard covers every route; the per-surface hiding is retired (2026-10-18)

**No wire change, apart from one statement fewer on the statmech reads that include `frequencies`.** Migration: none. New
environment variable: none. `tckdb-schemas` and `tckdb-client` unchanged; OpenAPI golden unchanged.

- The rollout allowlist (`_ENABLED_ROUTE_PREFIXES`) is deleted. The boundary hook applies to every scientific route that is not
  in `EXEMPT_ROUTE_PREFIXES` (releases, `/meta` vocabulary, artifact download bytes), so a route added later is guarded from the
  day it exists. The sweep is enforce-only: its baseline file, report mode and regenerate switch are gone.
- Retired the hand-written hiding the guard now covers: the statmech source-calculation/frequency/torsion filters (#765), the
  curvature-witness badge filter (#764; it also issued a review-badge statement under the exploratory profile), the statmech
  conformer-context SQL filter, the thermo provenance hiding (#767; slots are still picked from every link first) and the
  transition-state statmech summary hiding (#767; the batching stays). The count/flag floors (D5) and the selection
  population withholding stay: they are not ref rules.
- Tests of #764, #765 and #767 pass unmodified. Curated and exploratory responses of the sweep crawl are byte-identical to
  the previous head.

## Curated exports no longer name hidden records (2026-10-18)

**Narrowing under `profile=curated` only; the default (exploratory) output is byte-identical.** Migration: none. New environment variable:
none. `tckdb-schemas` and `tckdb-client` unchanged.

- The four export streams (`/export/ndjson`, `/export/ml/species.ndjson`, `/export/ml/reactions.ndjson`,
  `/export/chemkin`) bypassed the response boundary and could name records whose own route answers 404. They now reach the
  ref guard through a document seam: record dicts are buffered 200 at a time and withheld in untyped mode (one visibility
  statement per batch). A withheld ref is `null` in an export, a hidden ref in a list of strings is dropped, free text that
  names one is blanked. Exports have no placeholders.
- Where a hidden record supplied a *value* it is left out before anything is derived: a hidden calculation or statmech record
  is no longer a linearity witness (NDJSON `is_linear*`, CHEMKIN transport comments), a hidden calculation's energy,
  frequencies, Hessian, geometry and conformer links are not in the ML species records, and a hidden calculation or
  transition-state entry no longer sets or names the ML reaction barrier. A visible transition-state entry of a hidden
  transition state keeps its entry and has a `null` owner. Gap and skip counts follow the floor.
- The profile is captured before a generator is returned and passed down explicitly (the ML streams used to read it on first
  iteration, and the thermo/transport/kinetics selection read the context variable). The sweep's `KNOWN_UNGUARDED` and
  baseline entries for the four exports are gone.
- Release artifacts and `/releases/*` are untouched (they carry their own digest; the export streams carry none).

## Curated selection documents no longer name hidden records (2026-10-18)

**Under `profile=curated`, hidden evidence now reads as unavailable and the curated decision may differ from the exploratory one. Exploratory output is unchanged except the manifest format-version numbers.** Migration: none. New environment variable: none. `tckdb-schemas` and `tckdb-client` unchanged; OpenAPI golden unchanged.

Rule (hidden == unknown): selection evidence that points at a record the reader cannot open is treated exactly like a reference to nothing. A nested ref the engine only needs to compare (a determination's target, a candidate's own target group, a supersession pointer) becomes a placeholder `withheld:<n>` (sorted-ref numbering, one token per real ref per document, taken on the selection's own snapshot) before anything is assessed, decided or hashed; a curated manifest replays byte for byte.

- **Thermo (format 2):** curated, a hidden supporting calculation (protocol citation or source link) no longer counts: it is dropped from the protocol, from the recipe keys, from the source-finding check and from the trust evidence. A record that targets a hidden conformer group carries a token.
- **Kinetics (format 2):** curated, hidden supporting and energy calculations and a hidden network solve (with the fit link it gates) no longer count. A determination's target (transition-state entry, network, channel) carries a token.
- **Network (format 3):** unchanged behaviour: a validation entry's reference to a solve the reader cannot open is `reference_solve_ref: null` with `reference_withheld: true`, as for a reference to nothing, and the evidence reads as unavailable. Replay of a format-2 manifest still reads the flag.
- **Structure (format 2):** curated, validation evidence resting on a hidden calculation is no evidence row. A basin determination of a hidden conformer group carries a token.
- **Statmech (format 2):** curated, a hidden conformer group no longer anchors a legacy record and a member declared in one states no group. A declaration's own scope group and a supersession pointer carry tokens.
- **Relative energies (version 3):** a hidden group stays out of the compared world as before; the semantic version moved so the document may carry a token. Version 2 manifests, comparison manifests included, still replay.
- Free text that names a hidden record (in any spelling: percent-encoded, with invisible characters) is blanked whole to `""`, never to null: a torsion's `invalidated_reason` is read for its presence, so the invalidation stays and only the words naming the hidden record go. A depositor URL is blanked whole.
- Thermo and kinetics source findings no longer read structure determinations the profile hides: a live finding on a hidden determination that shares a visible source calculation does not block the visible record.
- The sweep crawls network select, statmech select and export-selected over a world with a hidden ref in every nested position; its baseline lost every selection entry.

## Curated reads of the network, literature, analytics and provenance routes no longer name hidden records (2026-10-18)

**Narrowing under `profile=curated` only; the default (exploratory) output is unchanged.** Migration: none. New environment variable:
none. `tckdb-schemas` unchanged, `tckdb-client` 0.156.0.

- The central ref guard is enabled for `/networks`, `/network-solves`, `/network-kinetics` (including both evaluate routes, which now call
  it), `/literature`, `/analytics`, `/level-of-theories`, `/frequency-scale-factors`, `/energy-correction-schemes` and
  `/composite-schemes`. The sweep ratchet lost every entry of these families.
- **OpenAPI field widening (D1):** `ScientificNetworkSolveRecord.network` and `ScientificNetworkKineticsRecord.network` are nullable (still
  required keys). A visible solve or fit of a hidden network stays visible with the owner withheld; a hidden owner never hides its child.
- **Batch evaluate** (`POST /networks/{ref}/kinetics/evaluate`) evaluates the fits of the solves the profile shows. It used to evaluate every
  fit through the handle gate, answer 404 naming a hidden fit, and count hidden fits against its grid cap.
- Counts, flags and filters follow the floor (D5): a network's solve, fit and source-calculation counts, kind flags, temperature/pressure
  envelope and per-channel `has_kinetics`; a solve's evidence, barriers and state-energy sources; a fit's source-calculation count; the
  network search filters; a level of theory's usage, `used_by`, software breakdown and listing (a level used only by hidden calculations is
  not listed); a scheme's and a scale factor's `used_by` and usage counts; a literature record's linked-record counts; and the analytics
  provenance flags and filters.
- **Exploratory is not byte-identical in one place:** a network's `solves` list now has a deterministic order (ascending row id); it
  had none. No other list of this change gained an `ORDER BY` that alters exploratory output (the batch evaluate's solve query is
  ordered too, but its fits were already served in row-id order).
- **Shapes upload cannot produce (D1).** A visible record stays visible and its links to hidden records are dropped, even then: an
  `elementary` channel whose only microreaction cites a hidden transition-state entry is served as `mechanism: "elementary",
  microreactions: []`. A validation entry's reference to a hidden solve is `null`; `reference_withheld` stays `false` on every read
  (it could only ever be `true` for a hidden solve). The analytics cursor's `watermark.max_id` is the largest id the profile shows.
- `tckdb-client` 0.156.0: `NetworkSolveRecord.network` and `NetworkKineticsRecord.network` are `JSONDict | None`.

## Curated reads of the transition-state and reaction routes no longer name hidden records (2026-10-18)

**Narrowing under `profile=curated` only; the default (exploratory) output is unchanged.** Migration: none. New environment variable:
none. `tckdb-schemas` unchanged, `tckdb-client` 0.155.0.

- The central ref guard is enabled for `/transition-states`, `/transition-state-entries`, `/reaction-entries` (the entry's kinetics and
  `/full`), `/reactions` and `/kinetics`. Calculation, transition-state-entry, network, statmech, conformer-group and kinetics blocks that
  name a record below the review floor are dropped from lists or set to `null`; a ref the guard cannot place fails the request (500)
  rather than leaking. The sweep ratchet lost its 40 entries for these routes.
- **OpenAPI field widening (D1):** `ScientificTransitionStateEntryRecord.transition_state` and `TransitionStateInFull.transition_state_ref`
  are nullable (still required keys). A visible entry whose transition state is hidden stays visible with the owner withheld; a hidden
  owner never hides its entry.
- A kinetics record's `determination` is `null` when its target entry or network channel is hidden, `tunneling_application` is `null` when
  it cites a hidden entry or calculation, and `provenance.irc` is `null` when its calculation is hidden.
- Counts and flags follow the floor (D5): a transition state's `entries_summary` and evidence coverage, an entry's `evidence_summary`,
  `available_sections` and `validation` tokens, and a reaction's `availability` (kinetics count, transition state, path search, atom map)
  count only what the profile shows. `/reactions` default order sorts on those flags, so a curated page can order the same records
  differently.
- The same floor now reaches what used to be existence oracles: the `levels_of_theory` maps and kinetics `levels` (a level that comes only
  from a hidden calculation is not shown), the evidence checklist, `trust` fragments and public assessments (evaluated over the
  calculations the profile shows), the transition-state search filters (`has_*`, `method`, `basis`, `software`) and the species browse
  method/basis filter, and `include_review=full` on `/full` (no review row of a hidden record, in a stable order).
- `tckdb-client` 0.155.0: `TransitionStateEntryRecord.transition_state` is `JSONDict | None`. The transition-state entry page tolerates a
  null owner.

## Structure rule manifest 0.2.0, with 0.1.0 kept for replay (2026-10-18)

**Audit record only; no rule is activated.** Migration: none. New environment variable: none. Package versions: unchanged. OpenAPI
golden: unchanged.

- Manifest 0.2.0 records owner decision O5 (2026-10-13): relative conformer energies are a named-reference operation, descriptive
  MADs are useful without a numeric reference uncertainty, and a superiority claim or a near-tie ranking needs stronger evidence.
  Both `S-ACONFL-*` rules gain the blocker `descriptive_mad_is_not_preference_evidence` listing E1 to E7, and their blocker
  `relative_energy_is_not_a_supported_quantity` is renamed `no_preference_stage_consumes_relative_conformer_energy` (a relative-energy
  read exists now; no preference stage consumes it). Their owner-decision evidence items are marked answered.
  `S-FIXED-MODEL-CONVERGENCE` gains `owner_declined_universal_form`. Every rule is version 0.2.0 and still `activation_approved: false`.
- Source correction: the open-access reprint of Santra and Martin (2022) is recorded (URL and SHA-256 as supplied; nothing was fetched).
  Table 4 prints the per-conformer best-estimate values, which 0.1.0 had said were located but not extracted. A footnote-marker
  slip on the ACONF20 column is recorded as an unresolved noted discrepancy.
- Dual pin, as for the kinetics XYG3 rule: manifest 0.1.0 is preserved byte for byte and `replay_rules()` loads its rules for replay
  only. A structure manifest recorded under 0.1.0 still replays and `replay_provenance` labels it `historical`; new decisions carry
  0.2.0. A version in neither registry is still refused, and `replay_provenance` (structure and kinetics) refuses it rather than labelling it historical. The live validator stays strict on rule id; only replay holds one rule at two versions, and a manifest naming two versions of a rule is refused.

## A descriptive comparison of two stored protocols (2026-10-18)

**New read routes.** Migration: none. New environment variable: none. Package versions: `tckdb-schemas` 0.125.0 (one new refusal
code in the shipped reference), `tckdb-client` 0.153.0 (the same code in `RejectionCode`; no method). OpenAPI golden regenerated
(two new paths, no existing path changed).

- `POST /api/v1/scientific/species-entries/{ref}/conformers/relative-energies/compare` and `/compare/manifest`: how far two stored
  protocols (`candidate`, `reference`: a level and an optional recipe) deviate from each other, candidate minus reference, in kJ/mol,
  against the one reference conformer the caller names. `pairing` (`same_geometry` or `same_basin`) is required. Mean signed,
  mean absolute and root-mean-square deviation, and the largest with its conformer; the reference conformer is not counted. A pair
  missing on either side or failing the pairing is listed with a coded reason and left out, never counted as zero; with no pair
  every figure is `null`; a complete answer with an excluded pair is `incomplete_pairing` with no figures.
- It is a description, not a verdict: `claims.superiority` and `claims.ranking` are `not_licensed`, and the seven prerequisites of a
  future superiority claim (E1 to E7) are always listed as missing. The comparison builds no selection-kernel edge and reads no rule.
- New code: `relative_conformer_energy_compare_identical_protocols` (the same level, with the same effective recipe narrowing, named twice; decided after the entry, levels and groups resolve).
- The manifest holds both runs' complete relative-energy manifests; `replay_comparison` recomputes both and the pairing.
- Docs: a section in `backend/docs/specs/relative_conformer_energy.md`, and `docs/guides/relative_conformer_energies.md`.
- The relative-energy members gain `value_geometry_ref` (additive: the one geometry the stored value was evaluated at). The relative-energy semantic
  version becomes `"2"`. Manifests downloaded from `/relative-energies/manifest` before this release (version `"1"`, no such field) **still replay**:
  the recorded answer is compared with the recomputed one projected onto the fields version 1 carried. The projection is keyed to the
  recorded version; a version-2 manifest missing the field is refused.

## Curated reads of the species-side routes no longer name hidden records (2026-10-17)

**Narrowing under `profile=curated` only; the default (exploratory) output is unchanged.** Migration: none. New environment variable:
none. `tckdb-schemas` unchanged, `tckdb-client` 0.152.0.

- The central ref guard is enabled for `/statmech`, `/thermo`, `/species-entries`, `/species`, `/transport`, `/conformer-groups`,
  `/conformer-observations`, `/conformers`, `/calculations`, `/species-calculations`, `/artifacts` and `/geometries`. A block that
  is about a hidden record (a source calculation, a dependency, a conformer context, an owner TS entry, a correction notice) is
  dropped whole; an optional ref is set to null; a ref the guard cannot place fails the request with a 500 rather than leaking it.
- **Wire change (OpenAPI):** `ScientificConformerObservationRecord.conformer_group` is nullable. Under `profile=curated`, a visible
  observation whose conformer group is not approved comes back with `conformer_group: null`; the observation itself stays visible.
  The default profile never returns null there.
- Free text under `profile=curated`: a note, label, file name or depositor URL (for example a review note saying "duplicate of
  calc_..." on a visible record, or `LiteratureIdentifiers.url`) that names a hidden record's ref is blanked as a whole field
  (`null`, or `""` where the field is required), never edited token by token. Text whose percent-encoding never settles is
  blanked too. The default profile is unchanged. Not covered here: pagination cursors (`next_cursor`), left to their own
  family's change.
- A URL field that names a hidden record's ref anywhere (every path segment, `;params`, query keys and values, the fragment;
  percent-decoded until stable, absolute or relative; for example an applied correction's `target_endpoint`) is
  withheld together with the `*_ref` and `*_id` beside it, and a hidden record's id is removed from the aligned
  `supporting_calculation_ids` list when its `supporting_calculations` row is dropped.
- Under `profile=curated`, `calculation.owner.kind` can be `transition_state_entry` with both owner blocks null (the owning entry is
  hidden). The default profile always carries exactly one owner.
- Owner contracts that said "exactly one" now state the curated exception: `GeometryIdentity` (`identity` is `null` when every
  owner is hidden, the same as a geometry with no owner; `ambiguous_owners` can list fewer owners than were found, never none) and statmech (`species` and `transition_state` both null
  when the subject TS entry is hidden). `tckdb-client` 0.152.0 (this text is comment-only).
- The conformer-observation page (`conformer_group` null) hides the basin breadcrumb and the "Conformer basin" row.
- Species-entry `availability` flags, `calculation_count` and the `*_summary.ids` lists count only what the curated floor shows
  under `profile=curated`, the same as the list endpoints. Unchanged under the default profile.
- **Not yet covered:** transition-state, reaction, kinetics, network, literature, analytics and level-of-theory routes, selection
  documents and exports (the sweep baseline still lists them).

## Relative conformer energies against a named reference conformer (2026-10-17)

**New read route; one route deprecated.** Migration: none. New environment variable: none. Package versions: `tckdb-schemas` 0.124.0
(three new refusal codes in the shipped reference), `tckdb-client` 0.151.0 (the same codes in `RejectionCode`). OpenAPI golden
regenerated (new paths; the structure-manifest description corrected).

- `POST /api/v1/scientific/species-entries/{ref}/conformers/relative-energies` and `/manifest`: each conformer group's energy
  minus a reference conformer group the caller names, in kJ/mol, at one named level, for the electronic energy or the zero-kelvin
  energy. The reference, energy kind, level and certificate are required and have no default; a negative difference stays negative;
  a conformer with no usable value is listed absent with a coded reason and `null` numbers, never zero; members are ordered by ref
  with no rank. Read in a REPEATABLE READ snapshot; the manifest replays.
- New codes: `relative_conformer_energy_unsupported` (enthalpy, Gibbs, no certificate), `relative_conformer_energy_population_too_large`
  (more than 500 visible groups) and `relative_conformer_energy_scope_owner_mismatch` (a group of another entry). Enthalpy and
  Gibbs energy are deferred until a deposit needs them.
- Under `curated`, a hidden group, observation, determination or calculation is not in the answer or the manifest.
- `GET /api/v1/species-entries/{id}/conformer-observations/lowest-sp` is **deprecated** (`deprecated: true` in OpenAPI), pointing to
  the new operation. It still works and is not removed.
- Docs: `backend/docs/specs/relative_conformer_energy.md`, `docs/guides/relative_conformer_energies.md`. The structure manifest's
  schema description no longer claims `tckdb_client` replays it (the client has no such function).

## A central guard for refs the curated profile hides, wired in but not yet enabled (2026-10-13)

**No behaviour change on the wire.** Migration: none. New environment variable: none. No package version changes; OpenAPI golden
unchanged.

- New `app/services/scientific_read/ref_guard.py`: finds every ref of a review-gated record type in a finished scientific response,
  resolves which the active profile hides in one statement, and removes them (delete a pointer block, null an optional ref, fail
  closed with a 500 for a required ref it cannot place). It is called from `apply_internal_ids_visibility`, but no route family is
  enabled yet, so it does nothing.
- One shared predicate, `status_hidden_under_profile`, now answers "hidden under the profile" for the handle gate, the guard and
  the statmech curvature-witness filter. Thermo, kinetics and molecular-property observations join the review-gated set.
- A sweep test calls every `/scientific/*` route under `curated` against a world with a hidden instance of every gated type. Its
  baseline file lists today's known leaks; the per-family follow-ups remove them.

## The XYG3 barrier rule's comparator record is corrected (2026-10-13)

**Data change to an inactive rule; nothing selects differently.** Migration: none. New environment variable: none. No package
version changes; no schema change.

- Manifest `xyg3_b3lyp_barrier_manifest.yaml` is 0.4.0 (new pin) and the rule `K-XYG3-B3LYP-BARRIER` is 0.3.0, because a rule resting on a different audited manifest
  is a new rule version. Rule 0.2.0 over the preserved manifest 0.3.0 (`xyg3_b3lyp_barrier_manifest_0_3_0.yaml`, unchanged
  bytes) stays loadable **for replay only**, so a kinetics decision manifest recorded before this release still replays;
  live selection uses 0.3.0. The rule stays **inactive** (`activation_approved: false`).
- The B3LYP row of Zhang 2009 Table 2 is the 2005 Truhlar B3LYP/MG3S row, not 6-311+G(3df,2p). The same-basis comparison
  (Zhang, Luo, Xu, J. Chem. Phys. 133, 104105 (2010)) gives a 76-barrier MAD of 1.02 for XYG3 against 4.54 kcal/mol for B3LYP at
  6-311+G(3df,2p) and QCISD/MG3 geometries, XYG3 closer on 69 of 76 barriers (B3LYP closer on 7). The Table III HAT12 typo
  (1.66 printed, 1.38 in the SI) is recorded. Four sources are SHA-256 pinned; no PDF is copied into the repository.
- The comparator blocker is resolved. Geometry provenance is not: TCKDB cannot record which geometry a stored barrier used.
  The owner chose to keep the rule inactive for now; whether to fix that with a schema change or accept it as a stated
  limitation is undecided. The 7 barriers where B3LYP is closer have no treatment yet, and owner sign-off has not been given.

## Curated reads no longer name more records the curated profile hides (2026-10-12)

**Narrowing under `profile=curated` only; completes the list left open by the previous entry.** Migration: none. New environment
variable: none. No package version changes; no schema change (OpenAPI golden unchanged).

- `GET /scientific/transition-state-entries/{ref}?include=statmech`: `statmech[].source_calculations` omits calculations below `approved`.
- `GET /scientific/species-entries/{ref}/thermo`: the provenance's statmech fallback (`freq_calculation_ref` / `sp_calculation_ref`, the
  primary calculation and the conformer traced through it) no longer names a hidden source calculation, whether it is the thermo's own
  source or comes from the linked statmech. Applies to the species thermo list and to thermo search (which reuses the same builder).
  The same read also leaves out the thermodynamic target's `conformer_group_ref`, `provenance.statmech_ref` and the traced
  `conformer_observation_ref` / `conformer_group_ref` when the record they name is below `approved`.
- Statmech `include=conformers` omits conformer groups below `approved`.
- Exploratory (the default) output is unchanged. Record-level facts (levels, evidence, availability flags such as `has_conformers`) are
  unchanged, as before.
- Provenance slots are picked from every link first and a hidden pick is then left unnamed: a hidden primary / freq / sp is never
  replaced by another calculation, and `provenance.level_of_theory` stays the true primary's, so no record-level fact varies by profile.
- The TS-entry and TS-concept `include=statmech` also omit statmech records below `approved`, in one batch per read.
- **Not yet covered.** Curated reads are not yet complete: other surfaces may still name records the curated profile hides (a follow-up
  lists them), and supersession notices can name a successor that has since become hidden (needs an owner decision). Do not assume a
  curated read hides every unapproved ref.

## A superseded record can no longer be approved again (2026-10-13)

**Narrowing: a review transition previously accepted is now refused.** Migration: none. New environment variable: none.
`tckdb-schemas` 0.123.0, `tckdb-client` 0.149.0.

- `POST /submissions/{id}/approve` is not refused: a submission member that a correction has already replaced is left deprecated
  (not re-approved) and the other members are approved. The skipped members are listed by public ref
  (`record_type`, `record_ref`, `superseded_by_ref`) under `skipped_superseded_records` in the `curator_approved` audit event's
  `details_json`. Refusing the whole submission would have left it pending forever, since the edge cannot be undone.
- `PATCH /record-reviews/{type}/{id}` answers 409
  `superseded_record_not_approvable` when the target is `approved` and the record has an outgoing supersession edge, that is,
  it has been replaced by a correction. Supersession is the correction path: the predecessor stays deprecated and its successor
  stands. Re-approving the predecessor made it curated-visible again with a notice naming a successor that might be hidden.
  `context` is `{record_type, record_ref, superseded_by_ref}`, public refs only (the two refs are omitted for a type that has none).
- Only the `approved` target is refused. `under_review`, `rejected` and `deprecated` on a superseded record behave as before, so a
  curator can still reopen or reject it; the record just cannot return to `approved`. An `approved -> approved` re-stamp of a legacy
  approved-and-superseded row is refused too. Approving the superseding record is unaffected, and the supersession call itself
  (which writes `deprecated`) is unchanged.
- Existing data is not touched. A superseded record left approved before this guard stays as it is until a curator deprecates it.

## Transition-state-owned statmech is graded by its own rubric, not hard-failed (2026-10-13)

**Trust correction; changes what readers see. Requires owner sign-off and a rollout step (below).** Migration: none (rubrics are
code; no `record_machine_review` row is touched). New environment variable: none. No package version changes: no response-schema
shape changes (OpenAPI golden moves only in one route description), so the package versions are not bumped.

- **Defect.** A statmech record owned by a transition-state entry was graded by the species rubric, whose first required check is
  "attached to a species entry". Every such record read `hard_failed` / `species_entry_missing` on `include=assessments` and
  `include=trust` (detail, search, species read), however complete it was.
- **Fix.** A new owner-scoped rubric, `computed_ts_statmech` v1, grades transition-state-owned statmech. It is `computed_statmech`
  v2 with one check swapped (`transition_state_entry_present` replaces `species_entry_present`); every other check is the same
  object. It adds no TS-specific check, certifies nothing, keeps an automated geometry fail advisory, and the statmech selection
  package still never imports the trust layer. A TS-owned record's `assessments.deterministic_trust.rubric` /
  `trust.evidence.rubric` become `computed_ts_statmech` / `computed_ts_statmech_v1` and its check map gains
  `transition_state_entry_present` and loses `species_entry_present`.
- **Species-owned records do not change**: rubric `computed_statmech` v2, check map, badge, completeness and the currency of their
  stored machine reviews are byte-identical (the shared version is deliberately not bumped). Pinned by a frozen-expectation test
  and by an equivalence test against the species rubric run directly.
- **Machine review.** A review is now stamped with the rubric that actually evaluated the record. The reviewer-family recipe for a
  TS-owned statmech is `{"computed_ts_statmech_v1": "1"}`. No stored review is rewritten or deleted. After deploy, the latest review
  of each TS-owned statmech reads **stale** (`context_hash_mismatch`, `rubric_versions_mismatch`); species-owned reviews stay
  current. There is no automatic or bulk re-review.
- **Operator report (new, read-only).** `backend/scripts/ops/statmech_trust_owner_report.py` prints, per owner kind, how many
  statmech records change badge and how, whether the species-owned records were routed to the other rubric (`species_entry_unchanged`, which checks routing only and
  must be `true`), and which stored reviews become stale. Also read the species rows of `machine_review_currency`: every one must
  be `current`, which is the check anchored to the code on `main`. It refuses to run without `--database-url` or `--use-configured-database` and runs in a
  `REPEATABLE READ`, `READ ONLY` transaction; there is no apply mode.
- **Rollout.** Restore the latest backup into a scratch database, run the report there with this code, read
  `species_entry_unchanged`, that all species review rows are `current`, and the `transition_state_entry` rows, then deploy. Leave TS-owned reviews stale. Details:
  `backend/docs/specs/automated_trust_layer.md` section 9.3.1.
- The reproducibility rubric has the same species-only assumption for TS-owned statmech; that is a separate decision and is not
  changed here (issue #760).
- Generated: `docs/guides/api_vocabulary.md` (the new check name), the OpenAPI golden (one route description no longer names
  `computed_statmech_v1`).

## Curated statmech reads no longer name calculations the curated profile hides (2026-10-12)

**Narrowing under `profile=curated` only.** Migration: none. New environment variable: none. No package version changes; no
schema change (OpenAPI golden unchanged).

- Under `?profile=curated`, `source_calculations` and `frequencies.source_freq_calculation_refs` omit linked calculations
  below `approved`, the ones `GET /scientific/calculations/{ref}` already answers 404 for. Before, they listed those refs with
  their roles, types and review status. Applies to statmech detail, statmech search and the species-entry statmech read.
- Under curated, a torsion's `source_scan_calculation_ref` (and `_id` under `internal_ids`) is null when that scan calculation is hidden.
- Exploratory (the default) output is unchanged.
- Deliberately not filtered: record-level facts (`levels`, `evidence_summary` counts, `available_sections` flags, trust), which
  describe the approved record's own provenance. Release, archive and export copy raw provenance tables and are unchanged.

## Releases can select and ship transition-state-owned statmech (2026-10-12)

**Release artifact content change; no API schema change.** Migration: none. New environment variable: none. No package
version changes (`tckdb-client`, `tckdb-schemas` and `tckdb-mcp` are unchanged; admin selection still takes a
`record_ref`).

- A statmech record owned by a transition-state entry can now be selected into a dataset release. Before, selecting one
  was refused `record_has_no_subject`; the code stays as an unreachable backstop.
- Release artifacts may now carry `subject_type: "transition_state_entry"` lines for statmech, with a subject identity
  that includes the reaction SMILES. The entry's other statmech records ship as candidates only; releasing a TS entry
  still embeds none of its statmech.
- Species-only releases render byte-identically, and published manifests are untouched.

## Statmech frequencies block lists curvature witnesses (2026-10-12)

**Additive response field.** Migration: none. New environment variable: none. No package version changes
(`tckdb-client`, `tckdb-schemas` and `tckdb-mcp` are unchanged; the client types `frequencies` as a plain dict).

- `GET /scientific/statmech/{ref}?include=frequencies` (and the species and search reads that expand it) gains
  `frequencies.curvature_witnesses`: one entry per (link role, calculation) pair whose calculation stores a frequency result
  or a Hessian, whatever the role or job type: `{calculation_ref, role, calculation_type, has_frequency_result, has_hessian}`.
  Before this, an optimisation or composite job carrying curvature was invisible to a reader.
- Unchanged, byte for byte: `source_freq_calculation_refs` / `_ids` (still `freq`-role links only),
  `available_sections.has_frequencies` and `evidence_summary.has_freq_calculation` (link-presence facts, not eligibility),
  and the `has_freq_calculation` search filter.
- A presence fact only. No eligibility or "selected" field, no witness ranked or picked, and a calculation the record does not
  link is never borrowed. Qualification stays with `POST /scientific/statmech/select`.
- Witnesses follow the read profile's calculation visibility: under `profile=curated` a linked calculation below `approved` is not listed.

## Statmech search refuses a key it does not declare; the statmech MCP tools reach every filter (2026-10-12)

**Narrowing: `/scientific/statmech/search` used to ignore an unrecognised key and now refuses it.** Migration: none. New environment
variable: none. `tckdb-mcp` 0.9.0. `tckdb-client` 0.148.0 (gains the `UNKNOWN_QUERY_PARAMETER` rejection code) and `tckdb-schemas` 0.122.0 (the refusal-code reference lists it); neither sent an undeclared key.

- POST: a body key the request model does not declare is a 422 `extra_forbidden`. GET: an unrecognised query key is a 422
  `unknown_query_parameter`. Before, both returned 200 and dropped the key, so a misspelled filter (`has_torsion`) silently
  broadened the result. A caller that was sending an ignored key must stop sending it. The OpenAPI golden records
  `additionalProperties: false` on the request.
- MCP: `tckdb_statmech_search` takes every filter the backend takes, as a discriminator on its own, an explicit `false`
  included, plus `transition_state_entry_ref` and `declared_conformer_group_ref`. Both statmech MCP tools accept
  `electronic_levels` and an explicitly named `trust` (`all` never expands to it). `include=assessments` is refused with its own
  message.

## Statmech search filters by transition-state entry and by declared basin (2026-10-12)

**Fresh behaviour change: a filter that used to be ignored is now applied.** Migration: none. New environment variable: none.
`tckdb-client` 0.147.0. `tckdb-schemas` and `tckdb-mcp` are unchanged.

- `transition_state_entry_ref` on `/scientific/statmech/search` (GET query or POST body) used to be silently dropped, so a caller
  already sending it got unfiltered results. It now returns only records owned by that transition-state entry. Alone it is a
  meaningful filter (it was a 422 `missing_filter`). A species-axis filter beside it ANDs into an empty page. A malformed or
  wrong-prefix ref is a 422; a well-formed unknown ref is an empty page, like every other filter on this endpoint.
- New `declared_conformer_group_ref` matches only records whose own model declaration is scoped to exactly that basin. It never
  matches an undeclared record, a record only by its owning entry, or an ensemble that merely contains the basin as a member.
- `conformer_group_ref` and `conformer_observation_ref` keep their meaning (every record of the owning species entry).
- Client: `search_statmech` takes both new arguments; `StatmechRecord.species` is now optional (it is `null` on a
  transition-state-owned record) and `transition_state`, `supersession` and `levels` are typed.

## A geometry and a conformer may not disagree (2026-10-12)

**Narrowing: payloads previously accepted are now refused.** Migration: none. New environment variable: none.
`tckdb-schemas` 0.121.0, `tckdb-client` 0.146.0. Closes #635 (items 1, 2 and 4 were already done in #756).

Four new 422 codes, on `/uploads/computed-reaction` and `/uploads/networks/pdep` unless noted:

- `calculation_geometry_conformer_mismatch`: a species calculation whose `conformer_key` and `geometry_key` belong to different
  conformers, and a conformer's own (primary) calculation that states a `conformer_key` or `geometry_key` other than its own
  conformer's. Both used to be accepted; the first anchored to `conformer_key`, the second stored the output on another
  conformer's geometry row or ignored the key.
- `transition_state_calculation_conformer_key`: a `conformer_key` on a transition state's calculation (it was silently dropped).
- `transition_state_calculation_species_geometry`: a transition-state calculation whose `geometry_key` names a species conformer's geometry.
- `calculation_input_geometry_mismatch` (also `/uploads/computed-species`, `/uploads/conformers`, `/uploads/transition-states`): a `freq` or `sp`
  whose explicit `input_geometries` omit the geometry it states (`geometry_key`, or its conformer's or saddle point's geometry). An `opt`
  is exempt. Only coordinate rounding and a rigid move or reordering of the same structure are forgiven: send the conformer's own xyz as
  the input geometry, not coordinates a program re-printed or symmetrised.

Consistent payloads, a lone key, and a `geometry_key` naming no conformer's geometry (still `geometry_key_unresolved`) are unchanged.

## Honest echo and supersession notice on the statmech reads (2026-10-12)

**Chunk 6.1 of the statmech programme.** Migration: none. New environment variable: none. No package version changes
(`tckdb-schemas`, `tckdb-client`, `tckdb-mcp` untouched; the client's `ScientificRequestEcho` is a `TypedDict(total=False)` that does not name the new keys, so no client change is needed).

- `GET /scientific/species-entries/{id}/statmech` now carries the `supersession` notice on every record, as detail and
  search already do. It was `null` for a superseded record.
- Both that read and `POST|GET /scientific/statmech/search` add `request.effective_order` (keys and directions that
  actually ordered the result), `request.selection_policy_applied` (`true` for `collapse=first`, `false` for
  `collapse=all`, `null` on search) and `request.review_visibility` (visible and excluded statuses and whether the
  read-profile floor applied), including on empty pages. `request.filter` still echoes what was requested.
- Additive only: `sort` is unchanged and the actual orders are unchanged. `include=trust` on the species read now
  batches its eager-loads like search.

## Statmech selection endpoint, client method and MCP tool (2026-10-11)

**Chunk 5 of the statmech selection programme: the public surface.** Migration: none. New environment variable: none.
`tckdb-schemas` 0.120.0 (contract route rows and one refusal code), `tckdb-client` 0.145.0, `tckdb-mcp` 0.8.0.

- `POST /api/v1/scientific/statmech/select` and `.../select/manifest`: one typed target union (a species entry or a
  transition-state entry), both on the read-only REPEATABLE READ snapshot session. A valid negative outcome is a 200; a bound
  exceeded is the coded 422 `statmech_selection_bound_exceeded`, never a prefix; an unknown or hidden ref is one 404, and a visible scope ref that belongs to another entry is the coded 422 `statmech_selection_scope_owner_mismatch`.
  Public refs only (`smd_`/`sm_` for candidates), no database id in a response or an error. The response surfaces each
  candidate's `advisory` and the decision `notices`. No computed value is returned, and this release ships no active rule.
- Disclosure: a ref the read profile hides (a target, basin, determination, ensemble declaration, reference model or candidate)
  answers exactly as a ref that names nothing (`handle_not_found` / `unknown_statmech_candidate_ref`, same body up to the ref the
  caller supplied); a ref the caller may see but that belongs to another entry is the coded 422
  `statmech_selection_scope_owner_mismatch` (`context.field` names the ref, the other owner is never named). The shared
  curated-floor 404 now echoes the supplied ref like an unknown ref's, on every route that uses it.
- `TCKDBClient.select_statmech_models` / `get_statmech_selection_manifest` and the MCP tool `tckdb_select_statmech_models`
  mirror the other selectors (refuse an id, a wrong-kind ref, a bound, a page, a sort or a rule before any request).
- Selected export and releases: the other selectors' decisions are not part of a release or an export (only network
  kinetics has an `export-selected`, and it serialises numbers; statmech returns none), so statmech decisions follow the
  thermo, kinetics and structure precedent: select plus manifest. Declared models already ship with their statmech record in
  releases (chunk 2). See `docs/guides/selecting_statmech_models.md`.

## Statmech decision and replay (2026-10-11)

**Chunk 4 of the statmech selection programme: decision and replay, no public surface yet.** Migration: none. New
environment variable: none. No wire, contract or client change (so no version bump).

- An internal decision stage over the qualification: `qualify` selects nothing; `protocol_preferred` compares only a decided
  population, through the shared graph kernel (rule supersession before opposition, conflicts, fronts) over whole models,
  and ships **zero** rules, so every comparison ends `incomparable_alternatives` (or `sole_eligible_candidate`) until an
  audited rule is activated. A pair a rule might rank but cannot (unknown prerequisite) is `unresolved_comparability`.
- A replayable manifest (no database ids) with three offline operations: reproduce the recorded ordering, reassess the
  captured inputs, or replay the whole decision; a self-inconsistent manifest or an unsupported version is refused.
- Replacing a statmech record now needs the same subject (a transition-state record was compared by its empty species
  column only) and, where both declare a model, the same declared scope.

## Export: transport linearity from a linked witness (2026-10-11)

**Changes the bulk-export output (NDJSON and CHEMKIN), no wire-version bump.** Migration: none. New environment variable: none.

- The geometry index of a CHEMKIN `tran.dat` line (and NDJSON `is_linear`) no longer comes from the lowest-id statmech record of the
  species. It comes from a record the selected transport links to: the geometry of a calculation it cites (an `opt`'s final output,
  or a `freq`/`sp` input), then a linked `opt`/`freq` statmech. The atom count is decisive for one and two atoms (0 and 1).
- NDJSON species rows gain `is_linear_source` (`{kind, ref}` or null) and `is_linear_conflict` (`{kind, refs}` or null).
  `is_linear` is null when the species has no selected transport.
- `tran.dat` lines gain a trailing `linearity=<kind>:<ref>` comment. Three or more atoms with no witness are written as nonlinear
  (2) with `linearity=assumed nonlinear from atom count`; disagreeing witnesses are written the same way and name the refs. Each
  assumed value, each disagreement and each witness the atom count overrode is an export gap of kind `transport`.
- A species whose SMILES cannot be parsed has its `tran.dat` line dropped, with a gap; it is never written as 0.

## Statmech qualification (2026-10-11)

**Chunk 3 of the statmech selection programme: bounded qualification, no public surface yet.** Migration: none. New
environment variable: none. `tckdb-client` 0.141.0 (three new rejection codes), `tckdb-schemas` 0.114.0.

- An internal service decides, per candidate model (a declared model or a legacy statmech record read as stored), whether it can
  answer a stated question about one species or transition state, with a closed reason registry and an outcome precedence
  (evidence conflict, unsupported model, missing data, unresolved, none applicable). Undecided alternatives stop the whole requested
  domain being certified. The read runs in one read-only repeatable-read snapshot and is bounded (500 candidates, 25,000 nested
  rows). Nothing is exposed over HTTP yet.

## Declared statistical models for statmech records (2026-10-11)

**Chunk 2 of the statmech selection programme: durable declarations.** Migration: `e6b3a9d1f742` (additive; chains from
`d3a8f6c1b952`). New environment variable: none.

- A statmech record can declare the model it supplies: scope (atom, basin, explicit equilibrium ensemble, or a transition-state
  determination), attribution, recipe, ensemble members and sources. New tables `statmech_model_declaration`,
  `statmech_model_member`, `statmech_model_source`, one declaration per record. Optional on every statmech upload path; a record
  deposited without one reads as it always did, nothing is inferred and nothing is backfilled.
- The declaring record's accepted-science freeze covers its declaration, members and sources. Owner rules (basin, determination,
  member, source calculation and geometry) are database facts. Archive and release carry the new tables.
- `tckdb-schemas` 0.113.0, `tckdb-client` 0.140.0 (new rejection codes).

## Transition-state badge: undesignated imaginary modes warning (rubric version 4) (2026-10-19)

Closes #729. Migration: none. New environment variable: none. API shape: unchanged (a new key in the existing
`trust.evidence.checks` map).

- **New warning `no_frequency_result_has_undesignated_imaginary_modes`.** Zero weight, built like
  `no_frequency_result_lacks_an_imaginary_mode`. It fires when any attached frequency result with a recorded count reports two or
  more imaginary modes and does not designate the reaction coordinate; a null count is unknown and neither rescues nor condemns. A
  warning means that attached result needs investigation, not that the transition state is disproved; it never changes the label,
  the completeness counts or `is_certified`. The required check `reaction_coordinate_designated_for_ts` is unchanged.
- **`computed_transition_state` is version 4.** Reviewer-family machine reviews stamped version 3 read as stale
  (`rubric_versions_mismatch`) and are re-planned; no stored review is rewritten.
- **Transition-state page.** Warnings are now listed in words under the Trust fact, each ending "needs investigation"; an
  unrecognised warning key shows as its raw token. The line "not a saddle point at this level" for a recorded zero-mode result is
  now "recorded at this level — needs investigation": a recorded count is evidence to investigate, never a disproof.

## Trust-contract correction, inspection-filter correction and the structure coverage inventory (2026-10-06)

**Chunk 6 of 6 of calculation, conformer and transition-state energy selection: legacy corrections.** This changes live answers
and is kept separate from the selection work so it can be judged on its own. Migration: none. New environment variable: none.

- **Trust contract version 2.** An automated geometry-validation `fail` no longer hard-fails a record; it is a warning on the
  geometry check. The transition state badge issues no frequency verdict (it cannot pin the declared target a saddle claim
  is about); a new warning `no_frequency_result_lacks_an_imaginary_mode` keeps a recorded zero-mode result visible, and the scoped
  judgement is the structure assessment's. `computed_calculation`, `computed_kinetics`, `computed_thermo`, `computed_statmech` and
  `computed_transport` are version 2; `computed_transition_state` is version 3. Reviewer-family machine reviews made under the
  previous versions read as stale (`rubric_versions_mismatch`, usually with `context_hash_mismatch` too) and are re-planned; no stored review is rewritten.
- **Selection consumers.** H298 and kinetics selection consume the evidence hard-fail, so a record whose only flaw was an
  automated geometry fail is now eligible there. Both also read live, supported structure findings about a record's own source
  calculations (scoped by subject and role; only an authorized same-subject adjudication settles one), so a confirmed
  invalidation excludes the record. Changed live answers include two records that both became eligible and now read
  `incomparable_alternatives` where the flagged one used to be excluded. The decision-procedure `policy` versions are unchanged;
  assessment semantics are versioned separately (`assessment_semantics`, version 2, in each manifest; older manifests are
  `pre_v2_assessment` and replay as historical).
- **Inspection filter.** On the species calculation search, `calculation_quality=rejected` now also requires
  `include_rejected_quality=true`, as on the generic calculation search; without it the page is empty.
- **Legacy TS browse projection.** `saddle_point` carries `basis: "latest_direct_frequency"`: it is the latest directly attached
  frequency result, not validated saddle evidence.
- **Read-only inventory.** `scripts/ops/structure_selection_coverage_inventory.py` counts which recipe, geometry, grouping,
  validation and coverage facts structure selection would find unstated. It names its database, runs READ ONLY and backfills nothing.

## Structure rule audit: the ACONFL example registered inactive (2026-10-05)

**Chunk 4 of 6 of calculation, conformer and transition-state energy selection: rule audit.** The structure rule registry now
carries three audited candidates, loaded only against the pinned SHA-256 of `structure_rule_candidates.yaml` and registered
**inactive**: two derived from the council's relative-conformer-energy example (Santra and Martin, J. Phys. Chem. A 126, 9375
(2022), open access) and the one proposed form with no source (controlled convergence on one fixed model). No rule is active, no
decision changes, and the contract is unchanged. Migration: none.

- **What the audit found.** The ACONF16 and ACONF20 reference is MP2-F12/CBS plus the LNO-CCSD(T)/vTight/AV{Q,5}Z correction, the
  protocol one rule prefers, so only the 12 ACONF12 conformers are an independent comparison; the article states no numeric
  reference uncertainty (the revision moved energies by up to +0.60/-0.67 kcal/mol; MAD 0.31 between old and new references);
  every figure is a set MAD, not a per-conformer error; core treatment, included corrections and the geometry level are not
  stated; and a relative conformer energy against a named reference conformer (all-trans for two sets, the hairpin for the third)
  has no intent in structure selection yet. Each blocker is named in the manifest with the paper, table or data that would be
  needed.
- **Provenance.** Sources are pinned by SHA-256 with a `used_for` line and page, table or figure anchors for every number. The
  published PDF could not be downloaded (bot challenge); the published text was read from Europe PMC's open-access full text, page
  anchors are those of arXiv v2, and the Supporting Information PDF was read for Table S1 only. The per-conformer spreadsheets in the
  Supporting Information were located, not extracted.
- **Not rules.** The thermochemistry-decomposition, GOAT-ensemble and TS mode/IRC examples are recorded as considered and
  deliberately not preference rules.
- Approval in the manifest alone applies no edge until the predicates are written (`RULES_WITH_IMPLEMENTED_PREDICATES`, empty);
  a model-fidelity rule needs a pinned reference model to be active.

## Structure decision and replay: cohorts, numerical order, protocol preference (2026-10-05)

**Chunk 3 of 6 of calculation, conformer and transition-state energy selection: decision and replay.** On top of the assessment, a
pure decision stage (`app.services.structure_selection.decide_structures`, entry point `select_entry_structures`) and a replayable
manifest with two-level replay. No route serves it (chunk 5), nothing is persisted, and no literature rule is active. Migration:
none. Contract: 679,085 bytes against the 700,000 ceiling (one new refusal code).

- **A cohort is the unit of numerical comparison.** Units are ordered by value only inside one cohort (same established actual recipe,
  quantity, energy convention, and scope family: an unconverged optimisation's intermediate value is its own cohort). Several cohorts
  each return a conditional minimum and the outcome is `incomparable_alternatives` (also when one established cohort cannot be
  ordered: a single cohort is never named the winner because another is unorderable): total energies of different protocols are not on
  one scale, so there is never an overall winner by absolute energy. Values compare exactly: ties keep every tied reference, there is
  no tolerance and no chain of "near".
- **Outcomes** (13). `no_candidates`, `energy_unavailable`, `unresolved_comparability`, `no_applicable_candidate`, `recorded_minimum`,
  `representative_minimum`, `qualified_evidence`, `validated_corpus_minimum`, `policy_preferred`, `sole_eligible_candidate`, `incomparable_alternatives`,
  `policy_conflict`, `evidence_conflict`. A complete claim (`all_requested_members`) needs every requested member eligible and in one
  cohort; the result always says its coverage is the caller's authorized population, not a search certificate.
- **Repeats and contradictions.** Determinations of one target are alternates, not independent confirmation. If their values differ
  exactly the cohort is not ordered unless the request names the administrative-representative policy (then the first repeat in the
  administrative order stands for its target and the outcome is `representative_minimum` with `representative_minimum_hartree`, never
  the minimum of all stored values). A target with a passing and a refuted determination is
  contested: nothing of it certifies.
- **Administrative key** (versioned, echoed): review rank, permitted-quality rank, creation time descending, ordinal descending;
  `latest` and `earliest` by time and ordinal. It sorts within a scientific front or among exact ties only. The shared kernel gains an
  optional adapter-supplied `admin_key` on `AdminNode`; thermo, kinetics and network adapters pass none and their goldens are
  unchanged.
- **Protocol preference** (`protocol_preferred`) states its objective (`physical_accuracy`, `expected_accuracy` or `model_fidelity`
  with a pinned reference model); candidates are whole protocols that cover every requested target (no mixed profile is invented);
  edges come only from audited rules through the shared graph kernel, a rule applies only under its own objective and reference
  model, and sole eligibility is `sole_eligible_candidate`, never superiority. The rule registry exists with none active; an active
  rule must name its objective and pin an audited manifest digest.
- **Manifest and replay.** The manifest carries the normalised request, read profile, every normalised unit and source calculation,
  each assessment and the decision, by public ref and non-reversible ordinal (no database id). `replay_structure_assessment`
  recomputes every assessment from the normalised inputs and refuses on any difference; `replay_structure_decision` then decides
  over the *recomputed* assessments. Unknown manifest, semantic or rule versions, a failed checksum, a profile or review status the
  request could not see, an unavailable or changed rule: all refused. **The digests are checksums, not signatures**: they detect
  edits and anyone who edits a manifest can recompute them, so replay reproduces reasoning from captured inputs and does not
  authenticate scientific truth or prove a forged population was complete. A manifest over 10 MiB is refused whole
  (`structure_selection_manifest_too_large`).
- `tckdb-schemas` 0.107.0 and `tckdb-client` 0.138.0 add the one refusal code.

## Structure assessment: which stored energies can answer a stated question (2026-10-05)

**Chunk 2 of 6 of calculation, conformer and transition-state energy selection: snapshot and assessment.** A service layer
(`app.services.structure_selection`) that decides, for each calculation, basin determination or saddle determination of one entry,
whether it can supply a requested energy and, where asked, a requested structural claim. It reads one read-only REPEATABLE READ
snapshot and returns assessments. Nothing is ordered, ranked or chosen yet (chunk 3), no route serves it (chunk 5), and nothing is
written. Migration: none.

- **Verdicts.** `applicable`, `incompatible`, `unresolved` or `unsupported`, with every finding, split into blocking, advisory and
  comparative-unknown. A missing energy is unavailable, never zero. A known failure blocks only the claim it invalidates (an
  unconverged optimisation keeps a labelled endpoint value but cannot support an optimised minimum).
- **The recipe is normalised, never assumed.** The level of theory and the depositor's `actual_protocol_declaration` combine into
  established / contradicted / unestablished facts. Equal nulls do not prove equivalence: a unit comparable with others needs every
  required fact established (`recipe.cohort_key`); an undeclared unit is still reported on its own. Software identity does not divide
  a cohort in normaliser version 1 (disclosed, not hidden).
- **Curvature belongs to a geometry.** A frequency result supports a minimum or saddle claim only on the geometry the determination
  evaluates, or on its optimisation's output, and only through the owner's persisted judgement (count, structural flag, designated
  reaction coordinate) re-evaluated by the shared stationary-point owner (ADR 0012). Imaginary modes are judged by magnitude, not counted: a minimum claim is
  supported by no imaginary mode or by every one below the stored tau (however many; the owner's count-based findings are
  advisories), contradicted only by a mode at or above tau, and unresolved when modes are counted but no magnitude is stored; a
  transition state's extra modes follow tau and their declared dispositions; nothing is borrowed
  from another geometry or observation, and a stored Hessian that was never evaluated does not certify (the matrix itself is never
  loaded). Every structure-consuming intent defaults to its grain's conventional characterization (a minimum, or a first-order
  saddle for transition-state use). A lower-level characterisation of a higher-level energy states its own surface.
- **Findings** are read at their own subject and role: a failed rerun on another geometry does not erase an older bundle, a live
  confirmed disproof blocks, only an authorized adjudication about the same subject settles a finding (a producer's assertion, another
  kind of finding, or an adjudication about a different subject never does; the database refuses a non-adjudication that names
  one), and an unknown kind or version is disclosed, never a universal failure.
- **Visibility and bounds.** Review floors apply at the grain that owns each record (a group's approval does not approve its observations).
  A record the read profile hides is dropped without trace, a hidden pinned calculation reads as one generic code, and hidden entries
  and members behave exactly like missing ones; that covers lineage, validation evidence, observation refs, counts and the depth
  refusal. The entry's own floor applies at the calculation grain too. A shared parent under two dependency paths is a diamond, not
  a cycle. Population (500), nested rows (5,000) and dependency depth (8) are counted over the
  whole authorized population and refuse with coded 422s rather than taking a prefix.
- `tckdb-schemas` 0.106.0 and `tckdb-client` 0.137.0 add five refusal codes. A deferred quantity (enthalpy, Gibbs energy, barrier, rate, ...) is a structured `structure_selection_unsupported` refusal. Producer contract: 679,047 bytes against the 700,000 ceiling.

## Actual protocols and structure determinations (2026-10-05)

**Chunk 1 of 6 of calculation, conformer and transition-state energy selection: contracts and metadata.** A calculation can
declare the recipe it actually ran, and a conformer or transition-state upload can declare structure determinations.
Declarations only: nothing is selected, ordered or read differently, and every claim is stored as made, never inferred and
never backfilled (a calculation deposited without one reads "not stated"). Migration `d3a8f6c1b952` (additive, no data step).

- **`actual_protocol_declaration`** on every calculation block (version 1): electronic state and root, spin and
  relativistic treatment, effective core potential, core correlation, auxiliary basis, dispersion, solvation, constraints,
  material numerical approximations and the corrections the number includes. Each single fact is `known`, `unknown` or
  `not_applicable`; a fact left out is not stated, never read as a default or as gas phase. Read back on the calculation
  detail as `provenance.actual_protocol_declaration`.
- **`structure_determinations`** on conformer and transition-state uploads and on the computed-species and
  computed-reaction bundles (each conformer, and the reaction bundle's transition state): a source-attributed claim about a
  geometry, conformer basin or saddle point that pins the upload's own calculations (by `key`, or an earlier `calc_` ref) to
  the roles energy, geometry optimization, curvature, correction, connectivity and alternative characterization.
  Immutable. **The key is an identifier**: the owner (a basin's observation too), the source and the key name one
  determination; stating it again with the same content resolves to the existing one (no Idempotency-Key needed), with
  different content it is refused (`structure_determination_mismatch`, reason `content`). A basin is per observation, so it
  cannot be restated across uploads. The pinned calculations must belong to the determination's own species entry or
  transition state entry and, for a basin, to its observation (composite foreign keys); they are fixed when the determination
  is created. Once the transition state entry or conformer observation is accepted, nothing can be added to, changed on or
  removed from its determinations (the shared accepted-science guards; TRUNCATE is refused). Transition-state calculations
  accept an optional `key` for this.
- **Findings table** (`structure_evidence_finding`, append-only) exists for confirmed identity, state or path
  incompatibility and adjudication; nothing writes it yet.
- Released transition-state entries ship their determinations and cite what they pin (with each calculation's declared
  actual protocol); the new tables are in the archive registry; the new calculation column is out of the review digests while
  NULL, so no stored review goes stale.
- `tckdb-schemas` 0.105.0 adds the models, enums and four refusal codes; `tckdb-client` 0.136.0 adds
  `Calculation(..., actual_protocol_declaration=...)`. See `docs/guides/declaring_structure_evidence.md`. Producer contract:
  676,025 bytes against the 700,000 ceiling.

## Network selected export (2026-10-04)

**Chunk 6 of 6 of pressure-dependent network selection: serialise a verified selection.** `POST
/api/v1/scientific/networks/{network_ref}/kinetics/export-selected` takes the decision manifest a caller saved from
`.../kinetics/select/manifest`, the node it chose and exactly one representation for every member of that node, and
returns the native serialisation (solve, determination and representation provenance, directed channel endpoints and
the stored numbers) or a forward-only CHEMKIN `chem.inp`. Read-only.

- **The manifest is checked against the server, not its digest.** The server requires it complete and for this network,
  replays it at both levels from its own captured inputs, then re-runs the selection from its request under one
  read-only REPEATABLE READ snapshot (opened before the ref is resolved) and requires the scientific content, rules,
  read profile and population to be identical. A change is `network_export_manifest_stale` and needs a fresh selection;
  an old decision is never silently updated.
- **The choice must be one the decision allows.** The selected node when the selection chose one; an unranked
  leading-front node only with `allow_administrative_choice` (false by default); nothing from a conflict or an empty
  selection, whatever the flag. Exactly one eligible representation per member: alternatives are never added alongside
  the choice and `DUPLICATE` is never written.
- **No derived reverse.** CHEMKIN is `=>` only and carries no thermodynamics, so no reverse or equilibrium assumption is
  made; the output records both. Forms with no CHEMKIN serialisation (a tabulated fit, a Chebyshev not stored as log10 k,
  a missing mapping domain, a species without a composition) and two chosen channels sharing one equation are a structured
  `network_export_unsupported_form` naming each; a native export keeps every form and reports equation collisions.
- **Reported rates are disclosed (ADR 0010).** A `reported` solve reaches CHEMKIN only with `include_reported`, annotated
  with its literature; native output carries `solve_kind` and `literature_ref`.
- **Numbers are pinned and the server's bounds are used.** Selection manifests are now format 2: each captured fit carries a
  digest of its stored numbers, so an in-place coefficient edit makes a saved manifest stale (a format-1 manifest is refused as
  invalid). A manifest naming other bounds is refused and the live selection always uses the server's. The response labels the
  caller's digest apart from the server-derived one, the request body is capped before parsing (413
  `network_export_body_too_large`), exports are logged, and `energy_units` is a closed set.
- `tckdb-client` 0.135.0 adds `export_selected_network_kinetics`, `tckdb-mcp` 0.6.0 adds
  `tckdb_export_selected_network_kinetics`, and `tckdb-schemas` 0.104.0 adds the five refusal codes and the contract route
  row. See `docs/guides/selecting_network_kinetics.md`.

## Network selection endpoints, client method and MCP tool (2026-10-04)

**Chunk 5 of 6 of pressure-dependent network selection: the public face.** `POST
/api/v1/scientific/networks/{network_ref}/kinetics/select` and `.../select/manifest` answer one stated gas-phase
rate-coefficient question about a network (state partition, boundaries, regime, bath, temperature and pressure
windows, coefficient basis, channel or bundle of outputs, comparison objective) from its stored pressure-dependent
solves, and say why. Read-only; the network browse and evaluation endpoints are unchanged.

- The path takes a public `net_` ref only (an integer id is refused); `channel_key` is a body field, never a path
  segment. The read runs in a read-only REPEATABLE READ snapshot opened before the ref is resolved, and the service
  insists on it. Bounds are the server's: over one the answer is the 422 `network_selection_population_too_large` or
  `network_selection_snapshot_too_large` (for example more than 200 required outputs), and nothing is assessed.
- `method_preferred` applies the registry, in which no rule is active, so it ranks nothing and says so; the other
  policies apply no rule. The route, not the engine, sets `apply_rules` from the policy.
- The manifest replays at two levels with no database and carries a digest that is re-sealed after any redaction. Under
  the `curated` profile solves below the floor are neither listed nor counted.
- `tckdb-client` 0.134.0 adds `select_network_kinetics` and `get_network_kinetics_selection_manifest`; `tckdb-mcp`
  0.5.0 adds `tckdb_select_network_kinetics`. `tckdb-schemas` 0.103.0 only lists the two new read-only routes in the producer contract. See
  `docs/guides/selecting_network_kinetics.md`.

## Network coverage inventory (2026-10-04)

**The read-only coverage inventory of the network-selection plan, as a script.**
`backend/scripts/ops/network_selection_coverage_inventory.py` prints, from a database the operator names
(`--database-url`, or on purpose `--use-configured-database`; with neither it prints usage and exits 2 without
connecting), inside one read-only REPEATABLE READ snapshot, how many stored solves, fits and determinations state or
leave unstated their target, grouping, domain and protocol, how many solves are bundle or full-network ready, and the
facts an assessment would find missing. Every known category is reported, with zero when nothing was found. It writes
nothing and infers nothing; an unreadable stored claim is counted as unreadable, a determination with no fit has its
own category, and the per-determination fit counts sum to the total. It is tested on synthetic data only and is not
run against any deployed database by this repository. The selection-aware export endpoint is not part of this change
(it needs the public selection endpoints).

## Network rule audit: the council examples, registered inactive (2026-10-04)

**Chunk 4 of 6 of pressure-dependent network selection.** Six candidate rules (the Amedro, Johnson/Green and
Jasper/Miller examples, the last split into a model-fidelity and a physical-accuracy rule, a same-model convergence
rule and a held-out representation rule) are registered **inactive** in
`app/chemistry/network_rules/network_rule_candidates.yaml`, loaded only against its pinned SHA-256, each with its
specific blockers and exactly which papers, tables and data would have to be supplied. The Amedro entry is anchored to
the open-access article and supplement, pinned by SHA-256. No paywalled paper was downloaded, and nothing was
activated: activation needs the owner's dated acceptance in that file and the rule's predicates, which do not exist
and are enabled rule by rule. The held-out rule is registered at the representation level, so it can never rank
solves. The API now builds the registry at startup, so a bad pin fails the deploy. See
`docs/guides/network_selection_rules.md`.

## Network preference engine and two-level replay (2026-10-04)

**Chunk 3 of 6 of pressure-dependent network selection: the engine that turns eligible candidates into an honest
outcome, and a manifest that replays at two levels.** No endpoint, SDK or MCP tool yet, and **no rule is active**: the
shipped registry is empty, so a decision states which candidates are eligible and why none is ranked.

- `app/services/network_selection/{rules,engine,manifest,selection}.py`, on the existing `selection_kernel`
  (unchanged; the H298 golden and the elementary-kinetics tests pass untouched). Rules are judged on every member of a
  candidate, only for a request that states their objective (physical accuracy, model fidelity or representation
  fidelity), and edges compose only under one objective key. Opposite advantages on different channels, unknown
  prerequisites, nodes answering different outputs and nodes with nothing to judge make no edge. Alternate fits get
  nested fronts that rank no solve and are never independent confirmation.
- `replay_network_assessment` recomputes every verdict from the captured inputs; `replay_network_decision` recomputes
  edges, conflicts, fronts and the selection from those recomputed verdicts, never from recorded eligibility flags;
  `replay_network` does both and compares the recorded outcome as well as the decision. A policy, assessment, bounds,
  declaration or rule version, status or audited manifest that the running code does not carry refuses the replay.
  Replay reproduces reasoning; it does not authenticate the inputs, and the manifest says so.

## Network selection snapshot and assessment (2026-10-04)

**Chunk 2 of 6 of pressure-dependent network selection: a bounded, consistent snapshot of one network's authorized population, and a deterministic applicability assessment of its determinations (one channel) or declared product sets (a requested bundle).** There is no ranking, rule, endpoint, SDK or MCP tool yet, and nothing is written.

- `app/services/network_selection/`: versioned engineering bounds (200 solves, 2,000 fits, 500 channel nodes, 500 bundle nodes, 1,000 states, 2,000 channels, 200 required outputs, 10,000 evidence entries, 100,000 numeric cells, 8 MiB snapshot) counted over the complete authorized population before any applicability filtering; over any bound the decision is refused (`network_selection_population_too_large`, `network_selection_snapshot_too_large`), never made on a prefix, and a refusal never counts or names what the read profile hides.
- The snapshot opens before the network ref is resolved. Review qualification is the solve's and is never relaxed.
- Assessment follows the plan's order and returns every reason: identity and direction, observable and basis, partition, boundary and regime, units and order, determination and representation roles, whole-request coverage as the intersection of solve scope, representation support and declared physical validity, bath, and integrity. Unknown is never a default; tabulated intervals, additive components and composition-dependent baths are unsupported; unknown protocol evidence is disclosed and does not exclude.

## Network solve declarations and fit determinations (2026-10-04)

**Chunk 1 of 6 of pressure-dependent network selection: a solve can state what its outputs are outputs of, and a
fit which determination it represents.** There is no selection, endpoint, SDK or MCP tool yet, and no rule.

- Additive revision `e5b9c2a7d4f1`: `network_kinetics_determination` (public ref prefix `nkdet`, immutable from
  creation, an ownership child of its solve), three nullable declaration columns on `network_solve` (`target`,
  `protocol`, `validation`) and three nullable grouping columns on `network_kinetics`. No backfill: every earlier
  row reads `NULL`, which means "not stated".
- `POST /uploads/networks/pdep` accepts the optional `solve.target`, `solve.protocol`, `solve.validation` and, per
  fit, `determination` and `representation`; alternate same-kind fits are allowed only when each declares its own
  keys. New codes `network_declaration_invalid` and `network_declaration_version_unsupported`.
- The solve and fit detail reads serve the declarations as stored (`null` is "not stated"; an unparseable stored
  claim reads `null` with `declarations_unreadable`). A release ships the determinations without their identity
  digest. A solve's reproducibility digest changes only when it has declarations.
- The contribution-bundle v0 format does not carry network solves, so there is no bundle path to extend.
- Impact analysis: `NetworkSolve` CRITICAL (274 dependents, additive nullable columns only; the index was 18
  commits behind), `NetworkKineticsIn` MEDIUM.

## TCKDB is the Theoretical Chemical Kinetics Database (2026-10-04)

- `CITATION.cff`, the API description, the documentation site description and the README now spell TCKDB out as
  the Theoretical Chemical Kinetics Database, the project's original name, which the web interface already used.
  Nothing else changes.

## The XYG3 barrier rule reads a record's declared level (2026-10-04)

- The rule `K-XYG3-B3LYP-BARRIER` (still inactive and unsigned; rule 0.2.0, manifest 0.2.0) takes its method evidence
  from `kinetics.energy_level_of_theory_id`, the record's own declaration. A declaration alone reads `declared`; one
  that a linked or supporting electronic-energy calculation agrees with reads `verified`; one a calculation contradicts
  matches neither side. Calculations without a declaration are not method evidence: they carry no role saying which
  side of the barrier they cover. Nothing is read from a sibling record or inferred from links.
- Excited-state species are no longer put in scope; a manifest passed to the rule is held to the sha256 pin; the
  manifest's `degenerate_identity_reaction` flag is now checked against the species (NHT08 and NHT10 corrected to
  `true`; no number changed).

## A kinetics record can declare its electronic level of theory (2026-10-04)

- `kinetics.energy_level_of_theory_id` (nullable, indexed; revision `a3e7c1d9b542`, no backfill: existing rows stay NULL).
  `/uploads/kinetics` stores the `energy_level_of_theory` it already accepted (it was only used to find source single
  points); a bundle's kinetics (`BundleKineticsIn`, tckdb-schemas 0.98.0) can state it too. A declared level that
  contradicts a linked energy calculation is refused (`kinetics_energy_level_contradiction`, the same tier as
  thermo's). A kinetics bundle import stores the declared level without requiring the exporter's calculations.
- The scientific kinetics read reports it as `levels.declared_energy`, separate from the derived level and never filled
  from a linked calculation. A kinetics bundle export carries it. tckdb-client 0.130.0 (regenerated rejection codes only).

## Kinetics applicability assessment and the shared selection kernel (2026-10-04)

**Change 2 of 4 of kinetics method-aware selection: a service that assesses which stored rates answer a
requested gas-phase rate coefficient, and the graph kernel it shares with the H298 selector.** There is no
endpoint, SDK or MCP tool yet (change 4), and no preference rule (change 3).

- tckdb-backend and tckdb-client 0.129.0 (the regenerated rejection codes only). New
  `app.services.selection_kernel`: conflicts, preference fronts, administrative order and outcomes over refs and
  attributed edges, extracted from the H298 engine. H298 decisions and manifests are byte-identical: a golden
  generated before the extraction pins fifteen scenarios under every administrative policy.
- New `app.services.kinetics_selection`: a loader (one consistent snapshot per reaction entry), an assessor and a
  grouping by determination. Each record is `applicable`, `incompatible`, `unsupported` or `unresolved` with
  reasons; an unstated fact is unknown and never a default, so a record that says less cannot beat one that says
  more. Alternate fits of one determination are one candidate. A visible population over 500 records is refused
  before anything is assessed (`kinetics_selection_population_too_large`, HTTP 422 once routed), never truncated,
  and rows the read profile hides are not counted, listed or named.
- Nothing is written, no migration, no new environment variable, and existing kinetics browsing keeps its order.

## A kinetics record can declare its determination, applicability and protocol (2026-10-04)

Change 1 of 4 of the kinetics applicability and method-aware selection plan: **persist the missing scientific
declarations on kinetics, with upload and read round trips.** Selection, assessment, the rule registry, the
`/kinetics/select` endpoint, the SDK selector and MCP are not in this change.

- tckdb-backend, tckdb-schemas 0.96.0 and tckdb-client 0.128.0. New table `kinetics_determination` (public ref
  `kdet`, immutable from creation, deduplicated on a content hash) and four nullable `kinetics` columns:
  `determination_id`, `representation_role`, `applicability_declaration`, `protocol_declaration`. Migration
  `c7a2e5d9b148`, additive, no backfill; every existing record reads `null` for all four and that means "not
  stated".
- Wire: `determination`, `applicability` and `protocol` on `/uploads/kinetics` and on each fit of
  `/uploads/computed-reaction` (and so in contribution bundles); a bundle fit also takes `direction` (`forward`
  or `net`). Vocabulary and rules are in `schema_spec.md`. An applicability claim that contradicts a stored column
  (direction, pressure context, model kind, third-body flag, order) is refused.
- Reads: `determination`, `applicability`, `protocol` on every kinetics record. Release serialisation embeds the
  determination; the archive carries the table; contribution-bundle export carries what is portable and reports
  the rest as `declaration_pruned`.
- Replacing an accepted kinetics record also checks that both records declare the same target when both declare
  one.
- Fixes #598. `reaction.reversible` is optional on `/uploads/kinetics` and in a network's reactions: omitted means
  not stated, and it is never guessed. The deposit takes the value of the one stored reaction with those
  participants (or of the reaction its transition state or determination anchors it to); when there is nothing to
  inherit, or both twins are stored, it is refused with `reaction_reversible_required` and the producer states it.
  A deposit that makes or hits a graph reaction whose twin (same participants, opposite `reversible`) is stored
  gets a `reaction_reversible_twin` warning on every route that creates reactions (reactions, kinetics, computed
  reactions, bundles, networks, pressure-dependent networks) and in the matching job results. Reaction identity is
  unchanged.
- A determination holds either complete representations or additive components (`kinetics_determination_mismatch`,
  `context.reason` `role`). A declared `reaction_order` is the order of the side its direction names (reactants
  forward, products reverse; a net rate is not checked). Numeric declaration fields are strict (`"2"` is refused).
  An export gives each determination a bundle-local `determination.group` handle (never stored, bundle imports
  only), so two determinations that read alike stay two after a re-import, with every key exactly as stated; the
  export CLI now prints the omissions of a kinetics export.
- Deploy: apply the migration first, then the backend, then clients. Environment variables: none.

## Hessian and scan-point geometries are now checked (2026-10-04)

- tckdb-backend and tckdb-schemas 0.94.0 (changelog and contract note only; no payload field, client
  change, new environment variable or new refusal code): a Hessian's geometry, every scan point's geometry
  and every IRC point's geometry (including the TS-marker point and `both`, which were stored unchecked) are
  now held to the subject their
  calculation is filed under, by the same two checks the input/output geometry links already ran
  (`calculation_geometry_composition_mismatch` and `calculation_geometry_isotope_mismatch`, #680). **A
  wrong-element or wrong-isotope Hessian, scan-point or IRC-point geometry that was previously accepted is now
  refused**, with `field` naming `hessian.geometry`, `scan_result.points[N].geometry` or `irc_result.points[N].geometry`. This matters most
  for the Hessian: `hessian_reanalysis` takes its atomic masses from that geometry, so a deuterated
  Hessian geometry under a protium species used to yield deuterium frequencies on reanalysis with no
  refusal. A Hessian recovered from an uploaded artifact is checked too; there a refusal never fails the
  upload, the Hessian is simply not stored (warning logged). Species stored before #66 with isotope labels
  on `species.smiles` and no `isotope_key` are now read through that SMILES, and so does the Hessian reanalysis protium check, as the consistency checks
  already did. Existing stored data is unaffected; only uploads are judged.

## Method-aware kinetics selection endpoint (2026-10-04)

- tckdb-backend, tckdb-client 0.131.0, tckdb-schemas 0.100.0 and tckdb-mcp 0.4.0: a read-only
  `POST /api/v1/scientific/reaction-entries/{reaction_entry_ref}/kinetics/select` assesses every visible kinetics
  record of a reaction entry against one stated gas-phase rate-coefficient question (direction, target, coefficient
  basis, temperature window, pressure, collider) and returns the outcome (`policy_preferred`,
  `incomparable_alternatives`, `sole_eligible_candidate`, `no_applicable_candidate`, or `policy_conflict`) with the
  assessments, determinations, preference relations, ordered fronts, rule versions and disclosures.
  `/kinetics/select/manifest` downloads the replayable decision manifest. The read runs in a read-only REPEATABLE READ
  snapshot opened before the route body (`get_snapshot_db`). More than 500 visible records is a 422
  (`kinetics_selection_population_too_large`). Records below the review floor are listed only when the read profile
  has no floor of its own. The client gains `select_reaction_kinetics` and the MCP server
  `tckdb_select_reaction_entry_kinetics`. The application now also builds the kinetics rule registry at startup, so a
  bad manifest pin fails the deploy. **Every rule in this release is inactive** (the XYG3 versus B3LYP barrier rule is
  audited and shipped inactive with its blockers recorded), so `method_preferred` ranks nothing yet. Browse order is
  unchanged. Fourth of four changes toward method-aware kinetics selection. No schema change, no new environment
  variable, no new refusal code. OpenAPI: the shared `KineticsDeterminationTargetKind` enum is now one component
  (previously `KineticsDeterminationTargetKind-Input`). A read-only coverage inventory
  (`backend/scripts/ops/kinetics_selection_coverage_inventory.py`; it and the H298 inventory now refuse to run
  unless told which database to read, `--database-url` or `--use-configured-database`) counts how many stored
  records qualify. See
  `docs/guides/selecting_kinetics.md`.

## Method-aware H298 selection endpoint (2026-10-03)

- tckdb-backend, tckdb-client 0.126.0, tckdb-schemas 0.90.0 and tckdb-mcp 0.3.0: a read-only
  `POST /api/v1/scientific/species-entries/{species_entry_ref}/thermo/select` assesses every visible thermo
  record of a species entry for the gas-phase formation enthalpy at 298.15 K and returns the outcome
  (`policy_preferred`, `incomparable_alternatives`, `sole_eligible_candidate`, `no_applicable_candidate`,
  or `policy_conflict`) with the assessments, preference relations, ordered fronts,
  rule versions and disclosures. `/thermo/select/manifest` downloads the replayable decision manifest. More than 500 visible records is a 422 (`thermo_selection_population_too_large`). Records below
  the review floor are listed only when the read profile has no floor of its own. The client gains
  `select_species_thermo` and the MCP server `tckdb_select_species_entry_thermo`. The application now builds
  the rule registry at startup, so a bad manifest pin fails the deploy. Browse order is unchanged. Third of
  three changes toward method-aware H298 selection. No schema change, no new environment variable; new
  refusal code `thermo_selection_condition_conflict`. See `docs/guides/selecting_thermo_for_h298.md`.

## H298 candidate assessment and the E1 preference rule (2026-10-03)

- tckdb-backend (service layer only; no route, wire package or client changes): a deterministic H298
  applicability assessor (finite scalar, exact 298.15 K point, NASA-7/NASA-9 evaluated by the existing
  engine; formation-from-elements reference, gas phase and declared target required), a versioned rule
  registry shipped with the app, rule E1 (standard G4 over standard G3, restricted to the 38-species
  audited manifest, curator-approved 1.0.0), and a preference engine that returns fronts, a
  `policy_conflict` for opposing rules or cycles, and a replayable decision manifest of public refs.
  Nothing is persisted and browse order is unchanged. Second of three changes toward method-aware
  H298 selection; the endpoint, SDK and MCP follow. `backend/scripts/ops/thermo_h298_coverage_inventory.py`
  reports, read-only, how many stored records can answer H298 and why the rest cannot. No schema
  change, no new environment variable.

## Thermo target and protocol declarations (2026-10-03)

- tckdb-schemas 0.85.0, tckdb-client 0.121.0 and tckdb-backend: a thermo record can state what its
  values describe (`thermodynamic_target`: `equilibrium_ensemble`, or `single_conformer` naming one
  conformer group of its own species entry) and how they were produced (`protocol`: a versioned
  declaration of the recipe, the formation-reference construction, the thermal approximation, any
  departures from the standard recipe and the supporting calculations). Both are optional attributed
  claims, stored as made; neither is ever inferred from a statmech link or a method name, and every
  existing record reads `null` for both. They travel through `/uploads/thermo`, the computed-species
  and computed-reaction bundles and contribution bundles, and thermo reads show them. First of three
  changes toward method-aware H298 selection; selection itself is not part of this one. Schema
  impact: revision `b3d8f1a6c924` adds three nullable columns and two CHECKs to `thermo` (additive,
  no backfill, `downgrade()` implemented); accepted thermo stays frozen, so an approved declaration is
  corrected only by supersession. Deploy the migration before the backend and clients. No new
  environment variable. See `backend/schema_spec.md` and
  `docs/guides/depositing_a_thermo_record.md`.

## Transition-state contract additions (2026-09-30)

- tckdb-schemas 0.64.0 and tckdb-backend: a transition state carries more of
  what a producer knows (#621). Validation evidence gains the kinds
  `energy_ordering` (the saddle point above both wells, with the compared
  energies, each from its own calculation) and `imaginary_mode` (count,
  frequency, displacement verdict); the computed-reaction bundle accepts a
  `statmech` block on its transition state; the standalone transition-state
  upload accepts scans, applied energy corrections and an atom map; and an IRC
  result may leave its direction and branch flags unstated, which read back as
  null and never as `false`. A TS entry read gains `include=statmech`, and its
  `validation` descriptor reports each evidence kind separately. Schema
  impact: revision `a7d3f1c95e28` adds `transition_state_validation_energy`,
  three nullable columns and relaxed constraints on
  `transition_state_validation_evidence`, and makes the IRC direction and flag
  columns nullable; it adds nothing to fill and refuses to downgrade over rows
  the old shape cannot hold. Only a passing `irc` record silences
  `transition_state_missing_irc_evidence`. No new environment variable. No client change.

## Kinetics: an Arrhenius reference temperature, and parity on the bundle (2026-09-30)

- tckdb-schemas 0.63.0, tckdb-backend, tckdb-client 0.102.0 (#620): a kinetics
  record carries `t0_k`, the reference temperature of `k = A (T/T0)^n exp(-Ea/RT)`
  (default 1 K, the plain `A T^n` form; `0 < t0_k <= 10000`; falloff, PLOG, Chebyshev and multi-Arrhenius records must stay at 1 K), on `POST /uploads/kinetics`, on the
  reaction bundle, and on every read of the row
  (`parameters.T0_k`, `t0_k` in the export, ML, lookup and analytics views).
  The CHEMKIN export writes `A / T0^n` so the mechanism file is the same rate,
  the thermo-kinetics consistency check does the same for Cantera, and the
  web Arrhenius chart and k(T) table evaluate with T0. The reaction bundle's
  kinetics block also takes `interpretation_assignments`, `tunneling_application`
  and `network_kinetics_ref`, validated and stored exactly as the standalone
  route does; every reference is to a record deposited earlier.
- Migration `f1c8a4d7b263` adds `kinetics.t0_k` (NOT NULL, default 1): existing
  rows read as 1 K, which is what they meant. It is metadata-only and touches no
  row, so approved records are unaffected. Stored consistency and reproducibility
  reviews stay current: a row at T0 = 1 K hashes as it did before the column.

## Writes are committed before the response is sent (2026-09-30)

- tckdb-backend: every write route now commits its session before the
  response goes out (`Depends(get_write_db, scope="function")`). Before, the
  commit ran after the `201` had been sent, so a read straight after an
  upload could return `404`, a commit-time failure was reported as a success,
  and `/auth/login` followed by `/auth/api-keys` could return `401`. A
  commit-time failure is now a coded error response and is still audited as a
  failed upload. The `fastapi` floor is raised to `>=0.121.0`, the first
  release with dependency scopes. No schema change; no client change: a
  client that polled to see its own write can stop.

## QCSchema torsion drives in and out (2026-09-29)

- tckdb-qcschema 0.6.0: `import` reads a QCSchema `TorsionDriveResult`
  (families v1 and v2, one or more dihedrals) together with the optimization
  it started from (`--parent-opt`) and posts both as one computed-species
  bundle: the optimization becomes the conformer's `opt` and the drive a
  `scan` calculation attached to it. Grid-point energies are stored exactly;
  each grid angle is checked against its own geometry before it is stored.
  `export` turns a stored relaxed dihedral scan back into a v2
  `TorsionDriveResult`, validated by qcelemental, and refuses bond, angle,
  improper and rigid scans and scans stored as a relative sweep rather than
  mislabel them. IRCs stay unsupported: qcelemental 0.51.2 has no model for
  them.
- Several drives from one optimization (one per rotor) are imported together
  (`import rotor1.json rotor2.json --parent-opt opt.json`): one `opt`, one
  `scan` per drive. A second rotor imported on its own later is refused with
  `scan_parent_already_imported` instead of storing the optimization twice.
- A torsion drive's mapping report names every field of the document once,
  as the other record kinds' do: each grid point's geometry and energy
  `transformed`, the per-point optimizations `retained_only`.
- `import --upload` and `export` with no `--base-url` and no
  `$TCKDB_BASE_URL` print one `ERROR [missing_base_url]` line, exit 1,
  instead of a traceback.

## Supersede names submissions by public ref (2026-09-29)

- Backend: `POST /api/v1/submissions/{submission_ref}/supersede` takes the
  old submission's `sub_...` ref in the path and `{"new_submission_ref":
  "sub_..."}` in the body; a row id is refused with 422 in either place
  (issue #571). Submission reads now carry `public_ref`, so the ref is
  obtainable. No caller sent the integer, so there is no deprecation window.
- The no-database-id guard walks every producer-facing write route, chosen
  by the producer contract's classification rather than a path-prefix list,
  and now checks path and query parameters as well as request bodies.
- tckdb-schemas 0.53.0: the producer contract describes the new shape.
- tckdb-client 0.95.1: parity table follows the renamed route.

## A QCSchema import names every field it does not store (2026-09-29)

- tckdb-qcschema 0.5.0: every field of an imported document is now in exactly
  one list of the mapping report (`transformed`, `retained_only`,
  `unsupported`, `rejected`), named by its path in the document's own family
  (`input_data.specification.model.method` for v2). Before, a Hessian
  document's `properties.return_energy`, `extras.qcvars` and nine other
  `properties.*` fields were dropped without being named (issue #573). A key
  the adapter does not know is listed `unsupported`; if a mapping branch
  leaves its own result unclassified, the import refuses with the new code
  `mapping_report_incomplete` and posts nothing.
- A Hessian document's energy is still not stored, and is now listed
  `retained_only`: a `freq` record has no energy field, and an `sp` beside it
  would be joined to it by a `single_point_on` edge, whose parent must be an
  `opt`.
- The exporter declares `fix_com` and `fix_orientation` on a Hessian export,
  because the matrix is expressed in the exported coordinates' axes.

## A web-site base URL is named, not a TypeError (2026-09-29)

- tckdb-client 0.95.0: a JSON endpoint answering 2xx with a body that is not
  JSON raises `TCKDBUnexpectedResponseError`, naming the URL requested and,
  for an HTML page, the `/api/v1` base URL to use instead (issue #568).
- tckdb-qcschema 0.4.1: `export` and `import --upload` print that, or any
  other client failure, as one `ERROR [...]` line with exit status 1 instead
  of a traceback. `import --upload` against a site root now stops at the
  duplicate pre-check instead of reading the page as "no duplicate" and
  posting the deposit to the web site.

## Enthalpy reference declaration (2026-09-23)

- tckdb-schemas 0.47.0 and tckdb-client 0.89.0: explicit enthalpy references,
  fit-only deposits, builder refusals, and grouped thermo reference reads.
- Database: nullable reference enum and an unvalidated scalar CHECK; no
  legacy data step. Workflows enforce whole-record content/declaration pairing.
- Producers: declared CHEMKIN formation convention, explicit ARC/SDF configuration,
  and CCCBDB sensible increments routed to molecular-property observations.
- tckdb-chemkin 0.4.0 declares the supported format's formation convention.
  ARC fit-only input leaves an absent H298 scalar null.

## Maturity and version policy

TCKDB is **pre-1.0**. Until 1.0:

- **Minor** version bumps may contain breaking changes to HTTP contracts,
  wire schemas, and database schema. Read the entry before upgrading.
- **Patch** bumps are additive or corrective only.
- The **database schema** advances by Alembic revision, never by editing an
  applied revision. The revision a deployment is at is reported by
  `GET /api/v1/readyz`, and is bound into every dataset-release manifest.
- **Append-only tables stay append-only.** `release_selection`,
  `release_manifest`, `release_artifact`, `record_review_event`,
  `record_reproducibility_assessment` and the accepted-science tables are
  guarded by database triggers, not only by application code. No release will
  relax that.
- **A published dataset release is never rewritten.** Superseding a curated
  selection appends a row; retracting a release sets its status to
  `withdrawn` and keeps the row and manifest readable, so an outstanding
  citation never dangles.

Per-package maturity classifiers:

| Package | Status | Notes |
|---|---|---|
| `tckdb-backend` | Alpha | HTTP read contracts stabilising; schema still advancing |
| `tckdb-client` | Beta | Typed methods track the published OpenAPI |
| `tckdb-schemas` | Alpha | Upload wire contracts; version bumped on every change — **enforced in CI since 2026-08-17; five earlier versions are not unique, listed under Unreleased** |
| `tckdb-mcp` | Alpha | Agent integration surface |
| `tckdb-chemkin` | Alpha | Mechanism-export adapter |
| `tckdb-qcschema` | Alpha | QCSchema import and export adapter |

The client is deliberately ahead of the backend: it is a thin, well-tested
wrapper over a contract that is itself still moving.

## Unreleased

### Molecule page: its 3D shapes

- Each conformer group is a card with a picture, plain-word counts, its energy relative to a reference shape at a level of theory the reader picks, and the thermo and rate records that name it.
- The selected shape drives the 3D stage, a table of its calculations (how each deposit was found and every single-point energy on it) and the evidence tabs. Empty evidence tabs say so in hidden text, and only the active tab points at its panel.
- Other versions of the molecule wrap long refs at 320 px.

### Tests pin sigma-vinyl radical E/Z perception from geometry (#820)

- No behaviour change. Tests pin that a bent sigma-vinyl radical (1-propenyl, 1-methyl-1-propenyl,
  1-fluoro-1-propenyl and a dienyl) reads `E` or `Z` from geometry, that a collinear H-C=C geometry gives no
  label, and that a pyramidal radical centre (`C[C](F)Cl`) and an allyl radical get no false stereo. E and Z
  1-propenyl upload to two species entries.

### Owner-scoped reproducibility rubric for transition-state statmech (#760)

- A transition-state-owned statmech was graded `insufficient` whatever its evidence, because the
  `scientific_context` check asked every statmech for a species entry. It is now graded under
  `tckdb_reproducibility_ts_statmech` v1: the shared rubric with that one question asking for a
  transition-state entry. It reaches at most `described`; no transition-state-specific check is added.
  Species-owned statmech keeps `tckdb_reproducibility` v1 byte for byte, and its stored assessments stay `current`.
- The read-time current/stale comparison now uses the rubric the fresh evaluation used. No migration, no
  schema or OpenAPI change. Stored transition-state-owned assessments read `stale` until a curator re-assesses;
  nothing is re-assessed automatically.
- New read-only operator report `backend/scripts/ops/reproducibility_ts_statmech_report.py` (`--list-stale` lists
  the stale records); runbook in `backend/docs/specs/reproducibility_assessments.md`.

### Observation reads, a deposit-time rights gate, and curator identity attach (Phase C-E5)

- New `GET /api/v1/scientific/species-entries/{id}/observations`
  (`?property_kind=`, `min_review_status`, `include_rejected`,
  `include_deprecated`, `include=internal_ids`, `offset`/`limit`): the first
  public read of `molecular_property_observation` -- until now no read route
  named that table at all. Returns typed value/unit, uncertainty (value,
  kind, coverage factor, level of confidence, assessor), temperature,
  pressure, state basis, method note, scientific origin, literature ref,
  external-source provenance (name/release/DOI/record key/content sha256/
  schema label/parser+mapping versions, unioned across the legacy flattened
  columns and the new `external_source_record` custody FK), and a review
  badge. No `collapse`/`selection_policy`/`trust` -- this record type is a
  raw observation, not a candidate product with review-rank selection.
- New Alembic revision `d2f4a7c1b8e6` (down from `0b4a3afabfd3`): gives
  `molecular_property_observation` a `public_ref` (`mpo_` prefix, opaque,
  backfilled server-side), so the new route never has to leak a row id.
- Rights gate, in the place the evidence actually ships unattested: a
  release's frozen artifacts (`selected_records.ndjson` /
  `candidate_records.ndjson`) never carry an observation row --
  `molecular_property_observation` is absent from `SELECTABLE_RECORD_TYPES`
  and `CANDIDATE_SOURCES`, so `publish_release`'s existing rights gate
  structurally cannot see one. It travels out instead inside
  `tckdb.deposit.v1`'s bundled `tckdb.archive.v1` evidence archive, which
  `write_deposit` wrote unconditionally. `write_deposit` now refuses
  (`observation_rights_basis_missing` / `observation_rights_basis_incompatible`,
  catalogued as operator-CLI-only) when an observation attached to one of
  the release's covered species entries has no rights basis compatible with
  the release's `data_license`. Scope is deliberately narrow: only
  observations about a species the release's own
  `release_record_universe` names as a subject; an observation about an
  unrelated species is bundled as archive bytes but asserts nothing about
  that release's license.
- New `POST /api/v1/admin/observations/{ref}/identity` (curator or admin):
  fills in an identity-unresolved observation's `species_entry_id`. Refuses
  a second attach (`observation_identity_already_set` -- correction is
  supersession, ADR 0003, not a repoint), a target that is not a
  ground-state, minimum-energy entry of its species
  (`observation_identity_target_not_ground_state_minimum` -- an observation
  carries no stereo/excited-state resolution of its own; the target does
  *not* have to be the unique such entry, since a curator choosing between
  two isomer-candidate entries is the disambiguation this tool exists for),
  and an observation with no linked submission
  (`observation_identity_attach_requires_submission`). Records the actor by
  username, an optional note, and the previous identity (always `null` --
  correction is supersession, never a repoint) as a `SubmissionAuditEvent`
  (`observation_identity_attached`) on the submission the observation was
  deposited under; never creates a species or species entry, and never
  mutates `raw_payload_json` (provenance, byte-identical across a later
  curation act).
- Every observation the ThermoML and CCCBDB bulk importers write is now
  linked to the `Submission` that deposited it (the CCCBDB importer opens
  a `source_kind=bulk_import` submission per run, standing on a
  `depositor_agreement` rights basis -- no CCCBDB terms/citation text
  exists in this repo to attest `source_terms` against, unlike ThermoML).
  Without this link, `observation_identity_attach` has nowhere to record
  the curation fact and refuses. Rows written by the CCCBDB importer
  before this change have no such link and refuse an attach until an
  operator backfills a submission for them.
- Each observation record returned by the species-entry read above now
  carries `identity_basis` (`external_identifier_match` /
  `curator_attached`), naming *how* the row got its identity -- derived
  from whether a `SubmissionAuditEvent` names it, not a stored column.
- New: an observation whose `identity_hint.inchikey` names a different
  connectivity (the InChIKey's first, hyphen-delimited block) than the
  attach target's species refuses with `observation_identity_hint_conflict`
  -- a stereochemistry-only difference is still accepted, since resolving
  that ambiguity is exactly what a curator attach is for.
- `tckdb-client` 0.86.0 -> 0.87.1: 0.87.0 adds the typed
  `get_species_observations()` method for the new species-entry
  observations read (the route entered the parity ledger as `raw_only`
  earlier in this feature, without a bump); the admin identity-attach route
  stays a curator-workflow `not_applicable`.
  0.87.1 regenerates `rejection_codes.py` for the new
  `observation_identity_hint_conflict` code.

### Observation uncertainty, state basis and source custody (Phase C-E1)

- New Alembic revision `0b4a3afabfd3` (down from `9b1c7e2d4a68`): gives
  `molecular_property_observation` a `heat_capacity_cp` property kind
  fixed to unit `J/mol/K`, `pressure_bar`, `state_basis`
  (`ideal_gas`/`real_gas`), and a typed uncertainty --
  `uncertainty_kind` (`standard`/`expanded`/`combined_standard`/
  `combined_expanded`, no "unspecified" member per DR-0007),
  `uncertainty_coverage_factor`, `uncertainty_level_of_confidence_pct`,
  `uncertainty_assessor` (`source_author`/`source_evaluator`) -- instead
  of a bare, meaningless `scalar_uncertainty` scalar.
- New tables `external_source` and `external_source_record`
  (`backend/app/db/models/external_source.py`): an immutable custody
  chain (source database/release, one snapshot's retrieval metadata,
  content digest, parser/mapping versions) that new importers attach to
  via `molecular_property_observation.external_source_record_id`.
  Existing CCCBDB rows are untouched and keep their flattened
  `external_source_*` columns; see
  `backend/docs/specs/cccbdb_importer.md` §7 Gap 4.
  `SubmissionRecordType` gains `molecular_property_observation`
  (reviewable, but not release-selectable and not supersession-eligible
  in this revision).
- No env vars. No route or importer changes -- schema only; the ThermoML
  importer, persistence service and review check land in later Phase C
  work packages (E2-E5).

### Digest-bound publication deposit (`tckdb.deposit.v1`)

- New `backend/scripts/ops/build_publication_deposit.py build|verify` and
  service `app/services/deposit/`: binds one published dataset release, the
  `tckdb.archive.v1` evidence archive written in the same session, the exact
  git commit and lockfiles, the manuscript-number generators and their
  expected outputs, `REPRODUCE.md` and `ACCOUNTS.md` into one `MANIFEST.json`
  of SHA-256 digests. Refuses (distinct exit codes) on a dirty tree, an
  untagged commit, an `unknown` package version, a database not at the
  Alembic script head, an unverifiable release, and any account or actor
  outside the `--author-account` allowlist; messages name usernames only.
- New `backend/scripts/paper/` generators (`corpus_counts`,
  `mechanism_roundtrip_counts`, `selected_thermo_by_species`,
  `candidate_lineage`, `transition_state_evidence`,
  `mechanism_fixture_provenance`) with a registry hook for
  `hessian_reanalysis`; `generate_expected_outputs.py --output-dir` renders
  each as canonical JSON and Markdown, deterministically.
- New `tckdb_archive.py verify <tar>`: offline member-hash check of an
  archive against its own manifest.
- Fixed: `tckdb_archive.py restore` refused every database produced by
  `alembic upgrade head` (`Target contains rows in table
  'accepted_science_repair'`), because data-repair revisions declare
  themselves unconditionally. Restore now tolerates rows in the two
  migration-written repair tables, which are excluded from the archive in
  both directions; every other excluded table must still be empty. Found by
  the first out-of-process restore test
  (`tests/integration/test_deposit_round_trip.py`).
- Runbook: `cutting_a_dataset_release.md` now says verification re-hashes
  frozen bytes and `live_divergence` is the separate non-blocking comparison,
  and gains "Build the publication deposit". No schema or migration change.

### Molecular thermo contract (Phase A)

- Coordinated versions: backend 0.2.0, `tckdb-schemas` 0.45.0,
  `tckdb-client` 0.84.0, and `tckdb-chemkin` 0.3.0. Backend and client
  require schemas >=0.45.0. Deploy these contracts together; older clients
  may still send valid content but cannot be assumed to preserve the new fields.
- Scientific reads/search, selected NDJSON and contribution bundles now retain
  phase, reference pressure, 0 K formation enthalpy and its uncertainty.
  Selected NDJSON also retains the 298 K scalar uncertainties. Explicit null
  state survives replay. Both computed bundle routes and typed thermo builders
  carry these fields.
- Creation validation is stricter: finite scientific values; a property in
  each point; complete NASA7 bounds/coefficient blocks; and NASA9 intervals
  that meet exactly in index order. A finite 0 K value, including zero,
  suffices as content. Historical reads and recovery archives remain permissive.
- CHEMKIN requires complete NASA7 at known gas phase and exactly 1.01325 bar
  (1 atm). **The computed-upload default of 1 bar is not eligible.** Ineligible
  selected records produce gaps; export does not substitute candidates, invent
  bounds/coefficients or convert pressure. The importer preserves the card phase
  and declares its supported 1 atm profile. Structured exports retain other states.
- Before rollout, run `backend/scripts/inventory_thermo_contract.py` against
  the intended database and review stable references/reasons. Drain queued and
  processing uploads using the old worker before switching versions. Never
  rewrite queued scientific payloads or historical rows to satisfy validation.
  Incompatible contribution replay reports `thermo_upload_incompatible`;
  use the recovery archive to retain historical incomplete evidence.
- No schema migration or backfill. Frozen release bytes are unchanged.
  See [rollout and verification](docs/research/tckdb-phase-a-verification.md)
  and the [publication evidence checklist](docs/research/tckdb-publication-evidence-checklist.md).

### Rights basis for every released record (Phase B1)

- **A dataset release can no longer ship a record nobody agreed to license.**
  Before this change the only rights field was the per-release
  `data_license` string, which says what terms the operator applies, not who
  consented; `LICENSE-DATA`'s "a default is not consent" was enforced as prose.
  Now every upload request and `BundleSubmissionMetadata` carry an optional
  `rights` fragment (`tckdb_schemas.rights.DepositRights`: `license`,
  `depositor_attests_right_to_license: true`, optional `source_terms`), recorded
  at deposit as a `depositor_agreement` attestation by the depositor. Curators
  record the other bases (`operator_own_data`, `historical_review`,
  `source_terms`) through `POST /api/v1/submissions/{id}/rights-attestations`;
  `GET` lists the append-only chain. Selecting or publishing a record whose
  deposits do not all carry a standing attestation naming exactly the release's
  `data_license` is refused (`rights_basis_missing`,
  `rights_basis_incompatible`); publishing also checks every unselected
  candidate the release ships (`candidate_rights_basis_*`) and refuses rather
  than filters. Every line of `selected_records.ndjson` and
  `candidate_records.ndjson` carries a `rights` object; the manifest document
  is now `tckdb.dataset_release.v2` with a `rights` block, and `v1` manifests
  keep reproducing their recorded digest.
- Schema: new append-only table `submission_rights_attestation` (database
  trigger refuses UPDATE/DELETE/TRUNCATE), new enum `rights_basis_kind`, and
  nullable `release_manifest.rights_summary_json` — Alembic revision
  `9b1c7e2d4a68`. **No backfill:** records deposited before this change are
  unreleasable until a curator attests a basis with an actor. Existing
  releases and their frozen bytes are unchanged.
- Versions: `tckdb-schemas` 0.46.0 (new `rights` module and fields).

### Added

- **A conformer basin now says how many optimisations back it, not how many
  optimisation jobs were run.** A two-stage geometry optimisation deposits two
  `opt` calculations — a coarse pre-optimisation and the refinement it feeds,
  joined by `calculation_dependency.dependency_role = 'optimized_from'`. Both
  belong to the basin; between them they are one optimisation.
  `evidence_summary.optimization_chain_count` on the conformer-group read
  counts optimisation **chains**, so a staged optimisation contributes `1`.

  Measured on the hosted instance: **156 anchored `opt` rows across 66
  conformer groups collapse to 136 chains**, with the 20 collapsed chains
  falling across 16 groups. Carbon dioxide, the landing page's showcase
  panel, has 3 `opt` rows and 2 optimisations.

  Only `optimized_from` collapses. `freq_on` (63 both-anchored pairs),
  `single_point_on` (65) and `scan_parent` (46) also join two calculations,
  but a frequency job on an optimised geometry is genuinely different evidence
  from the optimisation that produced the geometry, and folding those together
  would be a scientific error rather than a tidier number. The collapse also
  stops at the observation boundary and is correct for a chain of any length.

  **No previously published number changes.** `evidence_coverage.opt` counts
  observations, not calculations, so a basin whose observation carries a
  two-stage optimisation already read `1` for it; `calculation_count` and
  `geometry_count` deliberately stay row counts, because each is the length of
  a list `include=calculations` / `include=geometries` will hand back. The
  field is additive.

### Changed

- **A depositor can now download their own artifacts. Until now, nobody could.**
  `GET /api/v1/scientific/artifacts/{sha256}/download` served raw bytes only
  when a curator had marked the owning calculation `approved`. Measured on the
  hosted instance, **563 of 563 artifacts** belonged to calculations still
  `not_reviewed`, so the gate had never opened for anybody, including the
  person who uploaded the file. Approval publishes evidence to every
  authenticated caller; it was never a statement about who may see their own
  upload, and using it as one locked every depositor out of everything they
  had deposited.

  The gate is now **approved OR deposited by the caller**. Ownership is not a
  new rule: it is the predicate the upload route already authorizes attaching
  artifacts with — the `created_by` of a live submission that deposited the
  calculation, or `calculation.created_by` for deposits that predate
  submissions — extracted to `app.services.deposit_ownership` so the read path
  and the write path cannot drift into two answers.

  **The authentication gate is unchanged.** Ownership is a reason to serve an
  authenticated caller and never a reason to serve an anonymous one; every
  download path still requires a credential, and public access remains a
  separate, unbuilt scrub-on-download design. A caller who owns nothing still
  gets the same anti-probing 404 for an unapproved digest as for an unknown
  one — 404 and not 403, because a 403 would confirm the digest exists.
  Stored bytes are still verified against their SHA-256 and byte count on
  every path, the owner's included, and a verification failure is still
  recorded as a custody break (ADR 0014).

  [ADR 0004](docs/adr/0004-store-artifacts-verbatim-gate-raw-log-access.md)'s
  argument for gating raw logs at all — they carry scratch paths, usernames
  and scheduler ids, and scrubbing them at rest would break
  content-addressing — is untouched and restated; only its unargued choice of
  *review status* as the gate is amended. No schema or migration change.

- **A transition state now says how many of its entries have the evidence,
  not that one does.** `GET /api/v1/scientific/transition-states/{ref}`
  returned an `evidence_summary` carrying seven `has_*` booleans —
  `has_opt`, `has_freq`, `has_sp`, `has_irc`, `has_path_search`,
  `has_geometry_validation`, `has_scf_stability` — OR-ed across **every
  entry** under the transition state. `has_sp: true` therefore meant "at
  least one entry somewhere under this TS has a single point", which a
  reader takes as "this transition state has a single point". The flag was
  asymmetrically informative: `false` was strong (nothing anywhere has it)
  while `true` was nearly empty, so it was reliable only in the direction
  nobody reads it for.

  TS-concept scope now reports **`entry_count`** and an
  **`evidence_coverage`** block: per evidence kind, how many of those
  entries have at least one calculation of that kind. Coverage counts
  *entries*, never calculations — an entry with three `freq` jobs
  contributes `1` — so a value can never exceed `entry_count` and
  `sp: 1` against `entry_count: 3` shows an unevenly covered TS at a
  glance. `count > 0` reproduces the retired boolean exactly.

  A **full** count says coverage is complete, not that the entries are
  **comparable**: they may sit at different levels of theory, come from
  different codes, and describe different geometries. Coverage is not
  consistency; that still requires `include=calculations`.

  **TS-entry scope keeps its booleans** and is unchanged — one entry, one
  set of calculations, nothing for a `true` to hide behind. That covers
  `GET /scientific/transition-state-entries/{ref}`, the search surface
  (which returns entry-grain records and therefore needed no quantifier
  knob), and the `transition_states[*].evidence_summary` block embedded in
  `/reaction-entries/{id}/full`.

  **Breaking for callers reading `has_*` off the TS-concept detail
  endpoint. Migration: `has_x` becomes `evidence_coverage.x > 0`.** The
  defect is **latent today** — measured against the hosted instance, all
  34 transition states have exactly one entry, so the OR cannot currently
  differ from that entry's own value and nobody has been misled yet. It is
  a bug waiting for its trigger: the first second entry deposited under one
  transition state (a re-optimisation at another level, say) makes it
  silently wrong, with nothing in the response to mark the change. Fixing
  it while it is still latent is why the migration costs one expression
  rather than a data audit. No database schema or migration impact — this
  is a read projection, not a table. No client or MCP change: `tckdb-client`
  types this block as an opaque JSON object and the MCP search allowlist
  gains no field.

  Sibling of the conformer-group fix in the same release, which replaced
  the same OR-across-children booleans with `evidence_coverage` at group
  scope.

- **Reaction search now means containment, and a one-sided query finally
  works.** `GET|POST /api/v1/scientific/reactions/search` accepted
  `reactants` or `products` alone, and the validator said so explicitly —
  but the matcher compared *both* roles for multiset equality. A query
  naming only reactants therefore asked for "entries whose reactants are
  exactly {X} **and** whose products are exactly {}". No reaction has zero
  products, so a reactants-only search could not match anything, for any
  input, ever. It returned `200` with an empty result set rather than an
  error: measured against the hosted instance, `?reactants=NN` answered
  "no reactions" while the database held 24 hydrazine reactions.

  A **`match`** parameter now selects the comparison, and it defaults to
  **`contains`**: set containment per role. Every species the caller names
  must appear in that role; a side left empty constrains nothing. So
  `?reactants=NN` means "every reaction with NN among its reactants,
  products unconstrained" — the question a chemist was asking. `match` is
  accepted on `/scientific/reactions/search` and on
  `/scientific/kinetics/search`, which resolves reaction identity through
  the same service and had the same defect.

  Containment is deliberately **set**-based, not multiset. A reaction
  consuming two NN matches `reactants=NN`, and `reactants=NN&reactants=NN`
  matches a reaction consuming one. Stoichiometry is not a filter in this
  mode; a caller who wants counts to line up is asking for a specific
  equation, and that is what `match=exact` is for. The opposite reading is
  defensible enough that it is written into the enum's docstring and into
  the OpenAPI description rather than left to fall out of the code.

  **Breaking for existing callers who supply both sides.** They got exact
  multiset equality; under the new default they get containment, which
  returns a superset — a two-species query will now also match the larger
  reactions that contain those two. **Migration: send `match=exact`**,
  which reproduces the previous behaviour byte for byte on both endpoints
  and remains a first-class query (`reaction_ref` does not replace it —
  you do not always hold the ref). Callers who supply one side were
  getting an empty list and cannot regress. `direction` is unchanged and
  composes with `match` on both axes: under `direction=either`,
  containment is tested in both orientations and `matched_direction`
  reports which one matched under the same semantics the matcher used.

  Per the pre-1.0 policy above, a minor bump may break an HTTP contract.
  This one does, which is why it is written down here rather than shipped
  quietly. No database schema or migration impact: this is a query
  projection, not a table. **`tckdb-client` 0.53.0 → 0.54.0** (new `match`
  keyword on `search_reactions` and `search_kinetics`; omitted means the
  server default applies). **`tckdb-mcp` 0.1.1 → 0.2.0** (new `match`
  field on `tckdb_search_reactions` and `tckdb_search_kinetics`).

### Added

- **The scientific data has a license: CC BY 4.0.** The code was MIT and said
  so; nothing anywhere said what a reader may do with the *numbers*. Since
  `dataset_release.data_license` is a required, non-blank column, that
  unanswered question was the hard blocker on publishing anything — every
  release must name a license, and no release had ever been cut.

  `LICENSE-DATA` at the repository root is the notice: CC BY 4.0 (attribution
  required, reuse otherwise unrestricted, and the attribution is a citation of
  the dataset release), stated by reference to the canonical deed and legal
  code rather than by vendoring a copy that would drift. It says what it
  covers — deposited records, derived products, raw calculation artifacts
  published in a release — and what it does not: the source code (MIT, see
  `LICENSE`) and the third-party test fixtures carried in from RMG-Py and ARC,
  which are code-adjacent test inputs under their own licenses and are
  excluded by name.

  `CC-BY-4.0` and `MIT` are now the defaults in both release-creation paths
  (`create_release`, `POST /api/v1/releases`), so a curator cutting an
  ordinary release does not restate the project's licensing on every request.
  An explicitly supplied license still wins and is stored verbatim; an empty
  string is still refused. No schema change: the column and its
  `data_license_nonblank` constraint are unchanged.

  Recorded alongside it, because it stops being moot the moment a second
  person uploads: **an operator may license their own deposits and nobody
  else's.** The license must become part of the upload contract *before* a
  deployment accepts deposits from a second contributor — not retrofitted
  afterwards. That constraint is written into `LICENSE-DATA`,
  `backend/docs/specs/ingestion_submission_model.md`, and
  `backend/docs/specs/dataset_release_and_profiles.md` §7b. The mechanism is
  deliberately not built here.

- **Every token TCKDB puts on the wire now has a published definition.**
  `matched_direction: "reverse"`, `under_review` beside `not_reviewed`,
  `"ts_graph_or_smiles_present": "missing"`, `spc_` beside `spe_` — each is
  a real distinction the code takes seriously and none is guessable from
  the string, and nothing in the API or the documentation said what they
  meant. `docs/guides/api_vocabulary.md` is a glossary of 438 of them: the
  review statuses, the trust badges and check outcomes, the 143 trust check
  names, the identifier prefixes with their content-derived/opaque split,
  the reaction-search vocabulary, and every refusal code a caller can
  receive.

  It is **generated** from the sources that define those tokens — the
  read-schema enums, `public_refs.PREFIXES`, the trust rubrics, the code
  catalogue — by `backend/scripts/generate_api_vocabulary.py`, and
  `backend/tests/scripts/test_api_vocabulary.py` fails if the committed
  document drifts from a fresh render, if an entry names a token no source
  has, or if an enum every response carries has no entry. A hand-written
  glossary would be stale the first time somebody added a status, and a
  stale glossary answers confidently and wrongly.

  Inclusion is two halves: a reader must be able to meet the token (checked
  mechanically against the enums the read schemas and the trust fragment can
  serialise) and chemistry must not already decode it (declared per
  vocabulary). Chemistry-valued vocabulary is deliberately out. Reaction
  family display names are recorded as a **gap** rather than invented:
  `reaction_family` holds only `id`, `name` and `created_at`, so
  "Hydrogen Abstraction" for `H_Abstraction` is not a fact this database
  holds.

- **The base URL now answers a person.** `https://<host>/` served a bare
  `404 application/json` blob, and so did `/docs`, `/redoc` and
  `/openapi.json`, because hosted deployments set `EXPOSE_API_DOCS=false`
  and no route was registered at `/` at all. Anyone following the URL a
  paper prints — a referee, most importantly — got an error object with
  nothing in it to say a database was there. `/` now serves a
  self-contained HTML landing page: what TCKDB is, a worked example of a
  real check refusing to accept a frequency list it cannot justify, the
  four write-behaviour roles every table plays, how to cite the software
  versus a dataset release, and where the API starts. It loads no CDN, no
  web font and no script, so it renders on a locked-down network and with
  JavaScript disabled. Nothing else about the route table changed: `/` is
  registered last, matches one exact path, and is excluded from the
  OpenAPI document.
- **`EXPOSE_API_REFERENCE`**, a new setting, defaulting to `false`. With
  `EXPOSE_API_DOCS=false` it registers ReDoc at `/redoc` and the schema at
  `/openapi.json` and still leaves Swagger UI at `/docs` unregistered.
  `EXPOSE_API_DOCS` was all-or-nothing, and the startup guard refuses to
  boot a hosted deployment with it on — correctly, because it brings
  Swagger's live request console with it. That is not the same risk as
  publishing the contract, which a hosted instance wants to do. Note that
  FastAPI's ReDoc page loads its renderer from `cdn.jsdelivr.net` and its
  fonts from Google Fonts; the landing page does not.

### Fixed

- **A species found by searching for its formula was served without one.**
  `GET /api/v1/scientific/species/search?formula=CH3` matched the methyl
  radical and returned it with `"formula": null` — the field was declared on
  `SpeciesScientificRecord` and assigned by nothing. The database had already
  computed the formula in order to answer the query, through the functional
  index `ix_species_formula_lookup` over
  `mol_formula(mol_from_smiles(smiles))`, and then the read path discarded it.
  The landing page renders a **Formula** row for every species; it had always
  read "not recorded".

  The formula is now **the same SQL expression that answered the filter**,
  projected onto the page's species rows. Not a second implementation in
  Python: search and display cannot disagree about the formula of one row
  because there is one expression, used twice, in one function. No stored
  column and no migration — `species` still has no `formula`, and the value
  stays derived.

  What arrives is Hill notation as the RDKit cartridge spells it: `H2O`,
  `C6H6`, and `CH3` for the `[CH3]` radical — **radicals carry no marker** —
  with a trailing charge suffix for ions (`HO-`, `H4N+`, `Fe+2`). Isotopes are
  not distinguished, so heavy water reports as `H2O`. The landing page needed
  no change: it subscripts a formula only when the parsed element/count
  sequence round-trips to the original string, so the ionic forms print
  verbatim rather than being rendered wrongly.

  `formula` stays `str | None` and is now null in exactly one case: a species
  whose stored SMILES will not parse, where the cartridge yields SQL NULL
  rather than raising.

- **The species search served cis- and trans-diazene as the same record, and
  a reader picking one had even odds of citing the other molecule.** `GET
  /api/v1/scientific/species/search?smiles=N=N` returned two species entries
  whose *every served field* was byte-identical apart from an opaque
  `species_entry_ref`: same `species_entry_kind`, same
  `electronic_state_kind`, same availability counts, same review badge. The
  database knew exactly what they were — `stereo_label = Z` (cis-diazene) and
  `stereo_label = E` (trans-diazene), two molecules with different
  thermochemistry — and the read projection dropped the column. Nothing on
  the wire hinted that anything had been withheld, so a reader asking for
  diazene statmech chose a ref at random. That is a wrong scientific answer,
  not a missing feature, and it was live and anonymous.

  The two **species-discovery** surfaces — `/species/search` and
  `/species/structure-search` — now serve the entry's identity columns:
  **`stereo_label`, `electronic_state_label`, `term_symbol` and
  `isotope_key`** (`electronic_state_kind` was already served), plus
  **`species_entry_label`** — those five rendered as one short string
  (`"E"`, `"excited T1"`). Those five columns are exactly
  `uq_species_entry_species_id` minus the species itself, which is what makes
  the set a real discriminator rather than a hint: two entries of one species
  differ in at least one of them by construction, so they cannot both render
  as `null` and cannot render the same. Both records also gain
  **`stereo_kind`** from the parent species, which is what makes a *null*
  stereo label readable — `achiral` says there is nothing to label,
  `ez_isomer` says stereoisomers exist and this entry has not been labelled.

  **The same defect was on nine further blocks, and they are fixed too.**
  Discovery is where a reader picks a ref, but it is not where they read a
  number. A statmech search for the deployed `N=N` species returns *eight*
  records spanning both diazene entries, and every one of their `species`
  context blocks reported `canonical_smiles: "N=N"` and nothing else — so a
  reader could not tell which partition function belonged to which molecule
  even after picking correctly. Each of these blocks now carries
  `species_entry_label`:

  | Block | Surface |
  |---|---|
  | `StatmechSpeciesContext` | `/statmech/search`, statmech detail |
  | `ThermoSearchSpeciesContext` | `/thermo/search` |
  | `TransportSpeciesContext` | `/transport/search`, transport detail |
  | `ConformerSpeciesContext` | conformer search + detail |
  | `SpeciesCalculationsSpeciesContext` | `/species/calculations/search` |
  | `SpeciesEntryOwnerSummary` | calculation detail |
  | `NetworkSpeciesSummary` | `/networks/{ref}?include=species` |
  | `ReactionParticipantSummary` | `/reactions/search` |
  | `ReactionFullSpeciesParticipant` | `/reaction-entries/{ref}/full` |

  A test enumerates `app.schemas.reads` and fails on **any** response block
  that names a species (`canonical_smiles` or `smiles`) together with a
  `species_entry_ref` but carries no `species_entry_label`. The guard is
  written over the schema package rather than over a list of surfaces,
  because the defect was on eleven blocks at once — a checklist would have
  missed the twelfth.

  **One thing deliberately not changed: the reaction `equation` string.** It
  is still rendered from participant `smiles` alone, so `NN <=> N=N + [H][H]`
  does not say which diazene. Fixing it would change a served value that
  consumers parse, which this release is not doing; the participant blocks
  now carry what is needed to render the equation unambiguously, and
  changing the default rendering is its own decision.

  The derivation is **not new**. `species_entry_label` already existed for
  the pressure-dependent network surface, which hit this same defect on this
  same species (the hydrazine network's two diazene wells) and solved it
  there — for network *state* composition only, while the network's own
  `include=species` block still had it. It has moved to
  `app/services/scientific_read/species_identity.py` and every surface
  imports it, so a species reads the same way in a species search, a
  structure search, a statmech record and a network state label. Two
  functions producing species labels that can disagree is a failure this
  project has hit repeatedly (`points`, `literature`, `parameters`,
  `workflow_tool_release`, `R`, `CO`, `F`). A second test asserts the
  derivation reads every column of `uq_species_entry_species_id`, read off
  the ORM model rather than restated, so adding a sixth identity column
  cannot silently turn the label back into a hint.

  **Default projection, not an `include=` token.** A field whose absence
  makes two records indistinguishable belongs in the default, because a
  reader who does not know to ask is exactly the reader who gets the wrong
  molecule. Every value comes from a row the surface already loaded — the
  discovery surfaces hold the ORM entity, the context builders gained four
  columns on a `SELECT` they were already running — so this costs no
  additional query anywhere.

  **A null column renders as `null`, never `""`.** Measured against the
  hosted instance: 60 species entries, of which **9** carry a stereo label
  (`S`x4, `E`x3, `Z`x1, `R`x1) and **51** carry none;
  `electronic_state_label`, `term_symbol`, `isotope_key`,
  `isotopologue_label` and non-`ground` `electronic_state_kind` are at **0**.
  `stereo_kind` is non-nullable and populated on all 59 species. So the acute
  case is narrow — `N=N` is the only species with two entries — and the
  under-description was broader. The four zero-population columns are served
  anyway because they are identity components: the first entry that carries
  one must be distinguishable the day it lands, not the day someone notices.

  `isotopologue_label` is deliberately **not** served. It is deprecated, is
  no longer part of the entry's unique identity, and is never written by the
  application, so it cannot discriminate between two entries; serving it
  would advertise an identity component that is not one.

  Purely additive — no served field is removed, renamed, or changed in value.
  No database schema or migration impact: this is a read projection, not a
  table. `tckdb-client` **0.55.0 -> 0.56.0** declares `stereo_kind` on
  `SpeciesRecord` and the five identity fields plus `stereo_kind` on
  `SpeciesStructureRecord` (`SpeciesRecord.entries` was already an untyped
  JSON list, so nested entry fields flow through either way). No MCP change:
  `tckdb-mcp` passes the search response through without knowing its shape.

- **A linear molecule could deposit a frequency list with one vibration
  missing, and nothing said a word.** A harmonic analysis of `N` atoms has
  `3N - 6` vibrations if the molecule is bent and `3N - 5` if it is linear —
  linear molecules have one *more*, because a bend that would be two distinct
  motions in a bent molecule stays degenerate along a straight axis. TCKDB
  already flagged one direction of that one-mode gap (a bent geometry carrying
  the linear count). The other direction was open: a **linear** geometry
  carrying `3N - 6` modes is one vibration short, and every check accepted it.
  The wire-side completeness floor could not catch it either — `3N - 6` *is*
  that floor and it warns strictly below, so the deposit landed exactly on the
  accepted line.

  The consequence is the one that matters: a consumer recomputing a partition
  function from that record gets a *number*, not an error, and the number is
  wrong. Silently.

  Now reported as `freq_list_bent_mode_count_for_linear_geometry`, an
  `UploadWarning` on an accepted 201 — advisory, never blocking, because the
  linear/bent boundary is a tolerance rather than a definition (ADR 0008) and
  because a genuine partial or frozen-atom Hessian produces the same count
  honestly. The message names the cause that actually produces it: **a linear
  molecule's bending modes are doubly degenerate** — CO2's four vibrations are
  two stretches and one bend counted twice — so a parser that de-duplicates
  equal frequencies drops one component and lands exactly on `3N - 6`. The
  generic short-list warning argues from partial Hessians and frozen-atom
  regions, and would have sent a depositor looking in the wrong place; that is
  why this is a second code rather than an extension of it.

  The two codes are mutually exclusive by construction, not by convention: the
  counts differ by one and each is admitted only under the opposite geometry
  verdict. Reaches every upload shape — the conformer route, the
  computed-species and computed-reaction bundles, standalone transition
  states, the statmech/thermo/transport product uploads and the
  pressure-dependent network route — because all six walkers already funnelled
  through one judgement function.

- **Two pull requests could claim the same package version, and `git` would
  merge it silently.** Every change to a published package bumps its version.
  Two branches that start from the same base therefore bump to the *same next
  number*, and when the second merges, the version line on both sides is
  **byte-identical** — so `git` reports no conflict, the file does not appear
  in the merge diffstat, and one version number ends up describing two
  different packages. This was caught by hand on 2026-08-17, one line-diff
  before it shipped.

  A pull-request check now refuses it. It makes **two** comparisons against
  **two different refs**, because one ref cannot do both: *monotonicity*
  against the merge base (`git merge-base(base.sha, head.sha)` — not `main`'s
  tip, or a branch merely behind would be blamed for someone else's merge),
  and *novelty* against `origin/main` fetched at job runtime plus existing
  `<name>-v<version>` tags. The near-miss above passes the first check and is
  caught only by the second. Comparison uses a PEP 440 sort key, not string
  order, so `0.10.0` correctly exceeds `0.9.0`. Covers `tckdb-client`,
  `tckdb-schemas`, `tckdb-chemkin` and `tckdb-mcp`; a test fails if a new
  `pyproject.toml` appears in neither the covered nor the excluded list.

- **Five `tckdb-schemas` versions already carry more than one package, and
  this is the record of them.** Measured twice, by two independently written
  scripts that agreed, comparing *tree contents* per version rather than
  commit counts:

  | Version | Distinct states |
  |---|---|
  | `0.2.0` | 3 |
  | `0.8.0` | 2 |
  | `0.14.0` | 2 |
  | `0.30.0` | 2 |
  | `0.33.0` | 2 |

  `tckdb-mcp` `0.1.0` carries four states — it has never been bumped at all.
  **`tckdb-client` is clean** across its whole history.

  The difference is not cosmetic. Across the two `0.2.0` states, one lacks
  `HessianSource`, `TunnelingModel`, and the `lindemann` / `troe` / `sri` /
  `plog` / `chebyshev` entries entirely: **one state rejects payloads the
  other accepts.**

  **`0.8.0` is the one to know about.** The annotated tag
  `tckdb-schemas-v0.8.0` reads *"pinned for tckdb-adapters/tckdb_arc (Phase
  1)"*, and holds the **first** of its two states —
  `git merge-base --is-ancestor 7ad5cb99a tckdb-schemas-v0.8.0` returns false.
  Commit `7ad5cb99a` changed `tckdb_schemas/enums.py` and
  `tckdb_schemas/workflows/computed_reaction_upload.py` and left
  `version = "0.8.0"` untouched, so the two states **accept different upload
  fields**.

  **No consumer resolves a version number**, which is why nothing is being
  re-published to correct this. These packages were only ever installed from
  git, never from a package index, and ARC — the only known downstream —
  installs from a branch with no tag, SHA, or version constraint at all. So a
  duplicated version cannot mis-resolve for anybody today.

  **The `v0.8.0` tag is deliberately left where it is.** Moving or deleting a
  tag is its own hazard: anyone who has already fetched it holds the old
  target either way, and a moved tag makes two clones disagree about what a
  name means. It is recorded here instead, which is the honest fix for
  something that has already happened.

- **The `mypy` gate could not see the wire-contract package, and said
  "Success" anyway.** `tckdb-schemas` is a first-party package that lives in
  this repository and is installed *editable*. `mypy` does not read an
  editable install's import hook, so it could not find the package by name and
  reported `import-not-found` on all **38** of its imports from
  `backend/app/schemas` — which `ignore_missing_imports = true` then absorbed
  silently. The gate reported `Success: no issues found in 149 source files`
  while every type error *inside* the wire package, and every type error in
  backend code arising from how it uses the wire package, was invisible to it.

  Made resolvable and made a check target: `mypy_path` points at the package,
  the package is listed in `files`, and `ignore_missing_imports` is now
  **off**. All three are necessary and none substitutes for another.
  `follow_imports = "silent"` means a merely-*imported* module is analysed but
  its own errors are suppressed, so `mypy_path` alone would still have said
  nothing about a broken annotation inside the package; and
  `ignore_missing_imports` cannot distinguish "third-party package with no
  stubs" from "first-party package we failed to point mypy at", which is what
  made the original failure silent by construction. Measured at the time of
  the change: nothing in scope needed the setting — all 38 suppressed errors
  were `tckdb_schemas`. A stubless third-party dependency now needs a narrow
  per-module override, the way `rdkit` already has one.

  **12 findings** the gate had been missing, all in code that merged green.
  Eleven are fixed here; one is a documented suppression with its argument on
  the line. The one that was a live defect rather than an annotation
  infelicity: `EnergyTransferIn.model` on the pressure-dependent network
  upload is a **required** `str`, but its normalizer was
  `normalize_optional_text`, which collapses a blank string to `None`. A
  whitespace-only energy-transfer model name passes `min_length=1` and then
  left the field holding `None`. It is now `normalize_required_text`, which
  refuses the blank with a 422 — which is what `min_length=1` was already
  promising. The rest: two `float | None` comparisons in the NASA polynomial
  temperature-bound validator that were guarded by a `None`-count the checker
  could not read; two loop variables reused across loops over differently
  shaped payloads; and one dict annotated with the ORM `CalculationType` while
  holding the wire `CalculationType` — two distinct classes with identical
  members, whose every comparison worked only because both subclass `str`.

  Gate scope went from 149 to 183 source files. Proven by mutation, because a
  configuration change that silently still ignores the package looks identical
  to one that works: a deliberate `return 12345` from a `-> str` function
  inside the wire package, a deliberate misuse of a `tckdb_schemas` symbol
  from `backend/app`, and a deliberately unresolvable `mypy_path` each fail
  the gate now and each passed it green before.

- **A full artifact store is no longer reported as "retry later", and no
  longer reports itself as healthy.** Two halves of one defect.

  *The wrong answer.* `artifact_storage.py` special-cased exactly one
  condition — the store answering "no such key" — and every other error a
  botocore `ClientError` can carry collapsed into a single
  `503 artifact_storage_unavailable ... Retry later.` A **full** store landed
  in that residue, so a depositor uploading into a store with no disk left was
  told to do the one thing that cannot work: retrying a full disk fails until
  an *operator* frees space. Uploads into a store that has no room now answer
  **`507 artifact_storage_full`**, whose body says an operator must act.
  507 rather than a second code at 503 because the *status* then carries the
  advice: it is registered with exactly this meaning (RFC 4918), it is what
  MinIO itself answers, and it is absent from `tckdb-client`'s default retry
  set — so a pinned client and a non-Python caller both stop after one attempt
  without knowing the code exists. The `Replay` vocabulary is deliberately not
  extended: `never_succeeds` would be a false claim (an operator frees space
  and the identical request then succeeds) and any declaration at 507 is inert
  by `is_replay_futile`'s own rule.

  The error codes are **measured, not inferred**. MinIO
  `RELEASE.2025-09-07T16-13-09Z` was filled on a size-capped scratch volume
  and answered `XMinioStorageFull` at HTTP 507; with a hard bucket quota it
  answered `XMinioAdminBucketQuotaExceeded` at HTTP 400. `EntityTooLarge` is
  deliberately *not* treated as a capacity signal — it is a fact about one
  object, not about free space.

  *The silent health check.* `/status` probed artifact storage with a
  `head_bucket`, and a full store answers a `head_bucket` with **200**: every
  read succeeds, and — measured — even a 1-byte write succeeds on a store that
  refuses a 4 MiB one, because MinIO's threshold check is sized against the
  incoming object. So `/status` reported green while every artifact upload
  failed for want of space, and nobody was told, including whoever was on
  call. No read-only probe can detect this and no *cheap* write probe can
  either; the S3 API exposes no capacity query to ask instead. `/status` now
  reports what the real write path was told, as
  `artifact_storage.storage_full` with the observation timestamp, and degrades
  on it. Its limits are documented rather than papered over: `false` means "no
  refusal is outstanding", not "there is space", and onset still needs one
  upload attempt to fire. See
  [`docs/deployment/troubleshooting.md`](docs/deployment/troubleshooting.md).

- **That observation is now durable, and clears only on evidence of the right
  size.** It lived in a module global, so a restart forgot it and `/status`
  reported healthy until the next upload failed. It is now an append-only
  `artifact_storage_capacity_event` log, with no `is_full` column — "is the
  store full?" is computed head-of-log, because a stored flag would be a
  second source of truth able to disagree with the log it summarises (the
  shape ADR 0007 rejected for curated selections).

  The clearing rule is the point, and the obvious version of it is wrong.
  "Clear when a write succeeds" would have restored a green light while every
  real upload still failed, because the same store **refused 8 MiB and
  accepted 1 byte in the same second**. So a refusal records the *size* it was
  refused at, and is answered only by a later write of at least that size, a
  free-space reading of at least that size, or an operator. There is
  deliberately **no time-based expiry**: a timer guesses, a size-qualified
  success measures, and a stale "full" an operator can clear in one command is
  safer than a flag that goes quiet while the disk is still full.

  `/status` additionally consults **MinIO's admin API** for free space while a
  refusal is outstanding, so recovery is noticed on the next poll instead of
  on the next sufficiently large upload. It needs no new credentials (the
  compose file already gives the API MinIO's root user), writes nothing, and
  is skipped entirely on a healthy store. It is supplementary, never
  authoritative: any failure — a non-MinIO store, a 403, a timeout — is "no
  opinion" and changes nothing. It is also, measured, **blind to bucket
  quotas** (418 MiB reported free while a 2 MiB write was refused), so it may
  not clear a quota refusal.

  New admin endpoints `GET`/`POST /admin/artifact-storage/capacity[/clear]`
  let an operator read the state and clear it with a required reason, which is
  recorded. Clearing appends; it never edits or deletes the refusal.

  Also fixed on the way: `artifact_persistence._store_and_record`'s broad
  `except Exception` caught the already-typed `ArtifactStorageUnavailable` and
  raised a *fresh* one, discarding every discriminator set upstream — so the
  pre-existing `missing` flag was being erased on the upload path too; and
  `store_artifact` let a raw `ClientError` from `create_bucket` escape past
  every `except ArtifactStorageUnavailable` downstream.

  Behaviour of `artifact_storage_unavailable` (503) and
  `artifact_object_missing` (502) is unchanged. **`tckdb-client`
  0.51.0 → 0.52.0** (documentation and one test; no code change — 507 was
  already outside the default retry set). No schema or migration impact.

- **A client no longer retries a lost artifact forever.**
  `GET /scientific/artifacts/{sha256}/download` reports two different storage
  failures: `503 artifact_storage_unavailable` when the object store did not
  answer, and `502 artifact_object_missing` when it answered and the bytes a
  still-published record points at are gone. Only the first can clear by
  waiting. Both statuses are in `tckdb-client`'s default retry set and the
  code that says which is which was excluded from `RejectionCode` by
  construction (the enum is `4xx` only, because a `5xx` refuses nothing the
  caller did) — so the server was honest and no client could act on it, and a
  custody break was replayed on a backoff schedule for a condition guaranteed
  never to clear.

  The code catalogue now carries a second, **declared** classification
  (`Replay`) beside the derived `is_client_facing`, and the generator emits it
  as **`NON_RETRYABLE_CODES`** — a `frozenset[str]`, not enum members, since
  these are not refusals. `RetryPolicy` reads the response body's `code` at the
  point it decides to retry (the whole response is in scope there) and stops
  after one attempt on a match. It is a **deny list**: an unrecognised code is
  retried exactly as before, so a pinned client never abandons a transient
  failure a newer server introduced. No HTTP status, code spelling or response
  body changed; no `RejectionCode` member was added or removed.
  **`tckdb-client` 0.49.0 → 0.50.0.** No schema or migration impact.

### Added

- **Imaginary modes get a determination, not just a threshold.**
  `GET /api/v1/scientific/calculations/{ref}?include=imaginary_mode_projections`
  projects each imaginary mode onto rigid-body motion and onto a dihedral
  rotation about each rotatable bond, as ADR 0012 asked for. The eigenvectors
  are recovered from the Hessian already stored in `calc_hessian`, so **nothing
  new is stored**: no table, no column, no migration, and the block is
  recomputed per request. The depositor's declared `imaginary_disposition` is
  reported *beside* the computed determination with the raw overlaps and the
  thresholds applied; a disagreement is surfaced as `agreement: conflicts` and
  never silently resolved. Where no Hessian is stored the block reads
  `hessian_not_stored` -- not determinable, which is a different answer from
  "no residue found". Detail-only and opt-in by name, like `include=trust`.
  `available_sections.has_hessian` is new on every calculation record.
  `backend/scripts/ops/project_imaginary_modes.py` runs the same projections
  over a whole corpus; run over all 18 live records carrying an imaginary mode
  and a Hessian, every one determines as `internal_vibration` with
  `rigid_body_overlap` 0.0000, and none carries a declared disposition. ADR 0013
  held that this was uncomputable because TCKDB stores no displacement vectors;
  that claim is corrected in place.

- **Curated vs exploratory read profiles.** Every `/api/v1/scientific/*`
  endpoint accepts `?profile=exploratory|curated`. `exploratory` is the default
  and is explicitly labelled as carrying **no TCKDB recommendation**; `curated`
  raises the review floor to `approved` (applied both to searches and to
  detail-by-ref reads) and reports `approved_floor_only` — it does not claim a
  curator selected those records. The release-backed endorsement
  (`tckdb_curated_release`) is emitted only by `/scientific/releases/*`, where
  records really are resolved through an attributed selection. The resolved
  profile is echoed in every scientific response and in every dataset manifest.
- **Attributed, append-only release selections.** New `curation_policy`,
  `dataset_release` and `release_selection` tables record which candidate a
  named curator chose for a subject, under which policy version, with what
  rationale, for which release. Selections never mutate the record they point
  at; superseding appends a new row.
- **Immutable, citable dataset manifests.** New `release_manifest` and
  `release_artifact` tables freeze the manifest document, each shipped file's
  bytes, and a SHA-256 over both, bound to the Alembic revision, backend and
  wire-schema package versions, curation-policy version and review-policy
  version. Publication is the only write: later uploads, review progressing, a
  DOI being attached or a withdrawal cannot change what a citation resolves to.
  Whether the live database still agrees is reported separately and
  non-fatally as `live_divergence`. A release ships its selections *and* the
  full candidate set and review history behind them, each line carrying
  chemical identity (SMILES/InChIKey) and level-of-theory/software provenance
  so a deposited file is interpretable offline.
- Selections may only name records at or above the `approved` review floor,
  checked on append and re-checked at publication; a release that selects
  nothing cannot be published.
- Public read surface: `GET /api/v1/scientific/releases`, `/{handle}`,
  `/{handle}/manifest` (with live re-verification), `/{handle}/selections`,
  `/{handle}/artifacts/{path}`. Curator-gated writes under `/api/v1/releases`.
- `CITATION.cff`, `SECURITY.md`, and this changelog.

### Changed

- **A calculation's citation is a paper on every upload root, not a row id on
  five of them.** `CalculationPayload.literature_id` is replaced by an inline
  `literature` fragment, resolved to a `literature` row by the workflow layer.
  The field was the calculation block of `/uploads/conformers`,
  `/uploads/transition-states`, `/uploads/statmech`, `/uploads/thermo` and
  `/uploads/transport` (and their `/jobs/*` twins). A depositor has a DOI, not
  our primary key: supplying one required having already queried this database.
  Resolution moves to `resolve_and_persist_calculation_with_results`, the one
  seam every upload root reaches, instead of being repeated in three
  workflows.

  **`tckdb-schemas` 0.32.0 → 0.33.0.** Breaking: `literature_id` no longer
  validates on those roots. `SchemaBase` is `extra="forbid"`, so an old payload
  gets a 422 naming the field rather than a 201 with the citation silently
  dropped. **No stored value changes** — `calculation.literature_id` is
  unaffected and no migration is involved.

  The same field had already been removed from the reaction bundle, the
  network-PDep route and `CalculationIn`, each time by hand, each time on one
  root. The reason it kept surviving is that the no-FK-ids invariant was
  asserted by exactly one test over exactly one upload root. That walker now
  runs over **every** upload root, discovered from the live route table so a
  new route is covered the moment it is registered
  (`backend/tests/schemas/test_upload_roots_expose_no_fk_ids.py`). Generalising
  it surfaced four further FK-shaped fields on depositor-facing surfaces
  (`SCFStabilityPayload.source_calculation_id` / `source_artifact_id`,
  `CalculationScanPointCreate.geometry_id`,
  `ReactionParticipantUpload.species_entry_id`); each is read by the server
  today, so each is frozen in a documented inventory with its reason rather
  than removed unreviewed.

- **Three codes a client could import but never receive are no longer
  exported.** `app/api/code_catalogue.py` gains a `Reach` field, so an entry
  can now record that no request produces it — the middle case of a three-way
  distinction that previously had no spelling: catalogued and client-facing (a
  caller can provoke it), catalogued and not client-facing (a real guard no
  request can trip), not catalogued at all (not a code). Before this, a guard
  could only be recorded by telling clients they might receive it, or by
  deleting the entry and leaving the next reader to rediscover the literal.
  `Reach` governs the client enum and nothing else; promotion
  (`MESSAGE_PREFIX_CODES`) deliberately does not consult it.

  **`tckdb-client` 0.39.0 → 0.40.0**, and three `RejectionCode` members are
  removed: `TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH`,
  `APPLIED_ENERGY_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH` and
  `IDEMPOTENCY_IN_PROGRESS`. Removing a member is breaking for an importer
  even when the code was unreachable, hence the minor bump. **No code changes
  value**, and all three keep a catalogue entry stating why no request reaches
  them. The two ownership guards stay in the code: against a bug five lines up
  they are a cheap tripwire, and in a database where a mis-attached
  calculation is a scientific error rather than a crash that is worth keeping.
  `idempotency_in_progress` is a contingency, not a milestone —
  `docs/specs/upload-idempotency-key-spec.md` lists it under *Optional* ("Only
  implement `idempotency_in_progress` if needed by the chosen approach") and
  the approach chosen does not need it; `app/api/idempotency.py` used to say
  "for v0", which does not distinguish a deferral from a decision, and now
  says which one it is.

- **A refusal that was recorded as unreachable is reachable, and is now
  tested.** `statmech_torsion_scan_calculation_owner_mismatch` was classified
  alongside the two above on the rule "an ownership guard is reachable exactly
  when the field it guards accepts a foreign row id". That rule is
  incomplete: a guard is also reachable when its key resolves in a namespace
  wider than the target's owner. `_persist_statmech_block` is shared by the
  species bundle, where the calc-key map is one species entry's own, and the
  PDep bundle, where it spans every species and transition state — and the
  PDep schema narrows a *species* statmech's keys to that species's own
  calculations but does not do the same for a *transition state*'s. A TS
  torsion naming a species-owned rotor scan therefore reaches the guard.
  Measured on the wire at `POST /api/v1/uploads/networks/pdep`; the code
  stays exported and `tests/api/test_api_network_pdep_ownership.py` provokes
  it, and the sibling `statmech_source_calculation_owner_mismatch`, through
  the route.

- **Two refusals stopped naming the function they were raised in.** The
  `detail` of the group-additivity missing-thermo guard and of the two keyset
  argument guards used to begin `create_applied_group_additivity: ` and
  `keyset_predicate: ` — the enclosing function in the position a client reads
  as a code. #164 stopped either being *promoted* into the `code` field; this
  reworks the messages themselves, so what a caller reads says what went wrong.
  Both entries are gone from `app/api/code_catalogue.py`, because a message
  with no token in the code position is not a code by any spelling.
  **No `RejectionCode` member is removed and `tckdb-client` is unchanged at
  0.38.0**: an `accidental_prefix` entry was never client-facing, so neither
  string was ever generated into the enum — checked with
  `generate_client_rejection_codes.py --check`, which reports the committed
  file up to date. Neither code was ever emitted, either: the runtime observer
  recorded 101 distinct `(status, code)` pairs across all three gates and
  neither appears. Both guards are reachable only by a direct programmatic
  call — `persist_thermo_upload` passes a row it has just flushed, so
  `session.get` cannot return `None` from any HTTP path — and the catalogue
  said otherwise, which is corrected.
- **The origin guard can now tell a code from a function of the same name.**
  `test_every_origin_still_defines_its_code` matched the code anywhere a
  double quote preceded it, so `"keyset_predicate"` in `__all__` satisfied the
  entry for `keyset_predicate` — the guard was blindest exactly where that
  class of defect lives, and #164 reworded that message with the guard staying
  green. Matching is now by syntactic position, shared with the catalogue's
  closure scan so the two cannot drift. That scan also reads `*_code=`
  arguments at any call, not only at a `raise`, which brings the six
  `*_handle_conflict` codes into static view (five of them are emitted by no
  test) and revealed one uncatalogued code, `database_error` — a dead
  `fallback_code` in the operational-error handler, now listed and annotated.
- `backend/pyproject.toml` now declares the repository's actual MIT license
  instead of `TBD — see repository root`.

### Notes

- **No DOI is minted.** The release machinery, manifest and checksums are
  implemented; depositing a release and recording its DOI is a documented
  manual step (`backend/docs/deployment/cutting_a_dataset_release.md`) to be
  run when a paper tag is cut. A DOI is not retractable and the corpus is not
  yet publishable.

## Earlier work

Before this file existed, changes were tracked only in the git history and in
`docs/decisions/`. Notable recent milestones, newest first:

- Stage 2 — scientific integrity blockers closed (#66).
- Execution-environment manifests recorded as provenance, not graded (#62, #64).
- Durable leases and heartbeats for async upload jobs.
- PDep scientific-integrity hardening: explicit pathway identity and solve
  inputs.
- Atom-resolved isotope identity for geometries and species entries.
- Raw artifact downloads gated behind authentication (ADR 0004, #48).
- Single-point energy and Cartesian Hessian extraction from uploaded ESS
  artifacts (#49, #51, #52).
- Lossless `tckdb.archive.v1` operator archive and restore path.
- Reproducibility assessments as an append-only curation projection.
