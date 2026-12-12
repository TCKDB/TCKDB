# Core scientific concepts

A short reference for the recurring nouns in the TCKDB schema and API.
The schema separates **identity** (what something is), **structure**
(its geometry), **calculation** (how a number was produced),
**scientific product** (the resulting quantity), and **provenance and
trust** (who/what/when, and review state).

For full field-level detail see [`backend/schema_spec.md`](https://github.com/TCKDB/TCKDB/blob/main/backend/schema_spec.md).
For the design rationale behind splitting identity from results, see
the design docs under `backend/docs/`.

---

## Identity vs entry

TCKDB consistently distinguishes a chemical "thing" from a specific
scientific form of that thing.

### `species` vs `species_entry`

- **`species`** is the graph-level molecular identity — the
  connectivity that defines "ethanol" or "the OH radical", keyed by
  `(canonical_smiles, charge, multiplicity)`. InChIKey is derived and
  stored for cross-notation search but is not part of the dedup key —
  standard InChI can't represent spin state and over-merges some
  tautomers. Two equally valid Gaussian and Orca
  optimizations of ethanol refer to the same `species`.
- **`species_entry`** is a resolved scientific form of a species: a
  particular stereochemistry, electronic state, isotopologue label, or
  stationary-point kind (minimum, transition state, conformer
  observation, etc.). A `species` may have many `species_entry` rows.

### `chem_reaction` vs `reaction_entry`

- **`chem_reaction`** is the bare identity: the unordered pair of the two
  sides, each a set of participant species with stoichiometric
  coefficients. A reaction and its reverse are one row. It states no
  direction, no reversibility and no family, and stores no atom mapping.
- **`reaction_entry`** is a scientific instance of that reaction —
  reactants and products, as its depositor wrote them, attached as
  specific `species_entry` rows (chirality, electronic state, …), with
  the reaction family it states, attached kinetics, transport, and
  review state.

Two consequences of the species key being the constitution:

- **A stereo isomerisation is a reaction between two entries of one species.**
  `Z-2-butene -> E-2-butene` has the same species on both sides, which the
  `chem_reaction` accepts. The `reaction_entry` must still change something: one
  whose reactant and product entries are the same is a null reaction and is
  refused (`reaction_entry_null_reaction`, 422) unless a transition state or a
  kinetics record is deposited for it. A degenerate exchange such as
  `H + H2 -> H2 + H` is real chemistry and is accepted with its saddle point or its
  rate; deposited bare it is refused, because nothing shows that anything happens.
- **A reaction and its reverse share one `chem_reaction`.** The identity hash
  keys the unordered pair of the two sides (each sorted), so `A -> B` and
  `B -> A` are one row, and `Z-2-butene -> E-2-butene` and `E -> Z` are one row.
  What tells the two ways round apart is the `reaction_entry`: its participants
  carry roles, so one entry holds A as reactant and B as product and the other
  the opposite. Kinetics and transition states attach to the entry, and a
  kinetics record states its direction (`forward` or `reverse`) relative to its
  entry. Whether a rate is reversible is stated on the kinetics record, not on
  the reaction.

### `transition_state` vs `transition_state_entry`

The same split applies to transition states: `transition_state`
captures the saddle-point identity for a reaction, and
`transition_state_entry` is a specific scientific instance with
geometry, frequencies, IRC linkage, and review state.

---

## Structure

### `geometry`

A coordinate set — element symbols and Cartesians (Angstrom),
optionally with charges/multiplicities and atom labels. Geometries are
referenced from `species_entry`, `transition_state_entry`, conformer
observations, and as inputs/outputs of calculations.

Geometries are addressed by **public handle** (a `geom_…` ref).
Coordinate payloads are fetched explicitly via
`/api/v1/scientific/geometries/{geometry_handle}`.

### `conformer_group` vs `conformer_observation`

- **`conformer_group`** clusters observations of the same conformer
  identity — typically keyed by topology and a canonical pose.
- **`conformer_observation`** is a single observed conformer: a
  geometry produced by a specific calculation, attached to a
  `species_entry`. Multiple observations of one conformer share a
  group; cross-method consistency lives at the group level, not in
  individual observations.

---

## Calculations

### `calculation`

The hub table for any computed result — `sp`, `opt`, `freq`, `scan`,
`irc`, `path_search`, `conf`, `composite`. It records what was run, by which
software at which level of theory, on which input geometry, with which
parameters. Specific result rows (`calc_sp_result`, `calc_opt_result`,
`calc_freq_result`, …) attach to the hub.

A `composite` calculation is one composite energy at a scheme-bound level of
theory. A program-run named method (CBS-QB3, G4, W1BD, ...) is accepted, with
its energy in `calc_composite_result`. A user-built scheme (a CCSD(T)/CBS
extrapolation, a focal-point sum) is sent inline on the level of theory, and an
`assembled` composite names the single points that fill its slots
(`calc_composite_input`, each mirrored by a `composite_input` dependency edge);
TCKDB recomputes the total from them to check yours and never stores its own. A read says how far a
composite energy has been checked (`composite_energy_verification`: recomputed from its inputs on every
read, or confirmed against an output log at upload, or neither) and writes a record's energy and
geometry levels as `notation`, e.g. `CCSD(T)-F12/cc-pVTZ-F12//wB97X-D/def2-TZVP`. A named composite
deposited as an `sp` or `opt` still stores, with a warning.

### Calculation dependencies

Calculations are linked into a small **DAG** so a downstream result
can point back at the upstream calculations it consumed. A frequency
calculation cites the optimization that produced its geometry; a
single-point cites the optimization whose geometry it ran on. An
`assembled` composite cites the single points that fill its slots
(`composite_input` edges).
Dependencies are opportunistic enrichment — they are not required for
a calculation to be valid, but they are what makes a result
**reproducible from inside the database**.

### Calculation parameters and artifacts

- **Parameters** record ESS execution settings (basis set keywords,
  solvent, SCF thresholds, integrator, …) under a controlled
  vocabulary. Parameters are observations from parsed jobs, not a
  general dictionary of every possible flag.
- **Artifacts** are raw output blobs (output files, logs) stored in
  S3-compatible object storage. They are reachable through the API by
  artifact handle, not by direct URL.

---

## Scientific products

### `statmech`

Per-species partition-function data — rotational constants, vibrational
frequencies, electronic state energies, hindered-rotor scans, symmetry.
Statmech rows are computed from `freq` and `scan` calculations and feed
thermo and kinetics generation.

### `thermo`

Temperature-dependent thermodynamic quantities: Cp(T), H(T), S(T), and
fitted NASA polynomials (NASA-7 and NASA-9) or a Wilhoit form; the
representation is tagged explicitly by ``thermo.model_kind``.
Each row carries provenance back to the underlying statmech (via the
``statmech_id`` FK, for computed thermo) or the literature it was
lifted from.

### `kinetics`

Rate-coefficient records — Arrhenius, modified Arrhenius, and
pressure-dependent models (Chebyshev, PLOG, …). Each model kind stores
its parameters with units expressed by enum (`ArrheniusAUnits`,
`ArrheniusEaUnits`) and applicability range (T, P). Provenance points
back at the reaction entry, level of theory, and any underlying
network or transition state.

### `transport`

Lennard-Jones and related transport parameters per species/species
entry.

### `network`

Pressure-dependent kinetic networks — sets of wells and transition
states feeding a master-equation calculation. Network kinetics
(typically Chebyshev/PLOG) link back to the network they were derived
from.

---

## Provenance and trust

### Public refs vs internal IDs

Every read-API response uses **public refs** as the addressable
handle for a record — `spc_…`, `spe_…`, `geom_…`,
`rxn_…`, `rxe_…`, `lot_…`, … Public refs are stable
across reseeds, safe to log, and the only form clients should depend
on. Integer primary keys (`id` columns) are an internal database
concern and are hidden from responses by default; they can only be
surfaced under an explicit `include=internal_ids` request on
deployments that permit it.

Every prefix, and whether it is content-derived or opaque, is listed in
[How a record is named](api_vocabulary.md#how-a-record-is-named).

### Levels of theory, software, workflow tools

- **`level_of_theory`** captures method + basis + dispersion + solvent
  + auxiliary settings under one stable ref (`lot_…`).
- **`software` / `software_release`** identifies a program and its
  exact release. On a **calculation** it is always the electronic
  structure program that ran the job (Gaussian 16 C.02, ORCA 6.1.0, …);
  naming a workflow tool there (Arkane, ARC, RMG) is refused with
  `calculation_software_is_workflow_tool`. On a thermo, statmech or
  kinetics record it is the *analysis* code that produced the numbers
  (the bundle's `analysis_software_release` — Arkane, MESS, MultiWell),
  which is why Arkane can appear in the `software` table without any
  calculation citing it. A NULL `version` means "the program was
  recorded, its version was not"; it is never filled in place. When an
  uploaded output log's banner names the same program with a version,
  the calculation is re-pointed at that versioned release at ingest
  (`backend/app/services/software_banner_extraction.py`), unless an
  execution-environment manifest fixes its release; stored logs are
  handled by `backend/app/services/software_release_version_fill.py`.
  Where no log can speak, the person who ran the calculations can: an
  owner's statement of the version is recorded verbatim in the append-only
  `software_version_attestation` table, with one
  `software_version_attestation_calculation` row per calculation it
  re-pointed (before and after release), by the same tool's
  `--attest-version` mode. The statement names whose deposits it covers
  (`covers_depositor`: the attester, or another account when an admin
  attests), and only that account's calculations are moved.
- **`workflow_tool` / `workflow_tool_release`** identifies the
  high-level pipeline that produced the records (ARC, a custom RMG
  pipeline, …). TCKDB itself is workflow-tool agnostic.
- The `/meta/software*` and `/meta/workflow-tool*` vocabularies list only
  programs and versions some **calculation** cites — observations, not
  the registry. Registry rows nothing cites at all can be listed and
  removed with `backend/scripts/ops/prune_orphan_provenance.py`.

### Literature

Records may cite one or more `literature` entries (with `author`
links) when their values were lifted from a paper. DOI/ISBN metadata
is fetched and cached.

### Submissions and reviews

- **`submission`** groups records uploaded together as one logical
  contribution. Uploads are submission-scoped and self-contained.
- **`record_review`** captures human moderation state per record —
  `not_reviewed`, `under_review`, `approved`, `rejected`, `deprecated`
  (the `RecordReviewStatus` enum). Read endpoints
  default to filtering by `min_review_status`, so anonymous readers
  see curated data unless they explicitly opt into raw drafts.

### Read profiles: `exploratory` vs `curated`

Every `/api/v1/scientific/*` read answers under an explicit profile,
echoed in the response's `request` block.

- **`exploratory`** (the default) — every visible candidate, with its
  review state. TCKDB makes **no recommendation**; you are reading the
  archive. `request.profile_recommendation` says `none`.
- **`curated`** — two rules. The *record floor*: a list, search,
  browse, select or export returns only records at or above `approved`. The *evidence rule*:
  a detail page, and the evidence a returned record links to (its source
  calculations, say), are shown with their review badge; only `rejected`
  and `deprecated` are withheld. A statmech, thermo, kinetics, transport
  or network solve record is refused approval unless the calculations,
  statmech and transition-state entry it rests on are approved at that
  moment (a network solve also needs the high-pressure kinetics its channel
  treatments cite, never its transport records), so a record
  approved from now on rests on approved evidence. A record resting on a
  source that can never be approved, such as a reference-only statmech or a
  reported network solve, stays unapproved. A record approved
  earlier, or whose source was reopened since, can still rest on
  unreviewed evidence, and `curated` shows you that rather than hiding it. A record
  whose required source is later rejected is below the curated floor, and so is every record resting on it through
  required edges (a deprecated source withdraws its direct dependents only): lists
  omit it, totals and summaries agree with the omission, and a curator sees one open `record_source_task` for
  it, which `stands` or `affected` resolves; its status does not change by itself. It reports
  `profile_recommendation: approved_floor_only`: the floor was applied to
  the records returned, and nothing further is claimed.

### `dataset_release` and `release_selection`

- **`dataset_release`** is a *citable* snapshot of curated values: a tag
  (`2026.07.0`), an immutable SHA-256-checksummed manifest, licenses, a
  citation string, and a DOI once one has actually been deposited.
- **`release_selection`** is one attributed, append-only decision inside
  a release: which candidate a named curator chose for a subject, under
  which policy version, and why. It points at the scientific record and
  never modifies it, so the underlying candidates stay equally
  retrievable. Changing a decision appends a superseding row rather than
  editing the original.
- **`curation_policy`** is the named, versioned rubric a selection cites.
  It is the persisted counterpart to the read-time `selection_policy`
  knob, which ranks candidates deterministically and persists nothing.

A release publishes its selections *and* the full candidate set and
review history behind them, so a reader can disagree with a TCKDB
recommendation without privileged access.
