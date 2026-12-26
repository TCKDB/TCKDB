# Changelog

## 0.306.0

`GET /api/v1/auth/me/storage` is classified as raw-only: it returns the signed-in account's artifact bytes (`raw_bytes`, `stored_bytes`), reachable with `get_json()`. No typed client method was added. Depends on `tckdb-schemas>=0.233,<0.234`, unchanged. No migration and no new environment variable.

## 0.305.0

`rejection_codes` adds `current_password_incorrect`, answered by the new session-only route `POST /api/v1/auth/password`. No client method was added. Depends on `tckdb-schemas>=0.233,<0.234`, unchanged. No migration and no new environment variable.

## 0.304.0

Depends on `tckdb-schemas>=0.233,<0.234`, which adds `judge_output_log_ending` and the warning codes `output_log_cut_off` and `output_log_ends_in_failure`. No client code changed. No new environment variable.

## 0.303.0

A reaction family in `family_display`, `family_derivation` and `family_filter` carries `origin`, `rmg` or `tckdb`, and `family_derivation` adds `tckdb_family_data` beside `family_data`. A deposit may declare one of the three `TCKDB_` families. Depends on `tckdb-schemas>=0.232,<0.233`. No new environment variable.

## 0.302.0

`ReactionRecord` lists the new fields `family_display_name`, `family_display` and `family_match` of a reaction record. `family_display` says which family to show for an entry: the depositor's, the families the server derived when the depositor stated none (all of them when several fit), or none with the reason. `family_match` says whether a row matched a `family` filter through its declared family or a derived one. The reaction search and browse response also carries `family_filter`, which counts the entries a family filter matched and the ones it could not consider. Depends on `tckdb-schemas>=0.231,<0.232`, unchanged. No migration and no new environment variable.

## 0.301.0

`ReactionRecord` lists the new `family_derivation` field of a reaction search record: the families the server derives for the entry from its structures, each with its route and direction, and the check of the declared family. Depends on `tckdb-schemas>=0.231,<0.232`, unchanged. No migration and no new environment variable.

## 0.300.0

`search_artifacts` no longer takes `has_sha256` or `has_bytes`. Every stored artifact has a digest and a byte count, so `=true` selected every row and `=false` none. Passing either now raises `TypeError`, and the server refuses both with 422. Depends on `tckdb-schemas>=0.231,<0.232`, unchanged. No migration and no new environment variable.

## 0.299.0

`search_conformers` takes `include_constrained`. A conformer group made only of constrained optimisations (such as the points along a reaction path) is left out of the search and counted in `constrained_groups_omitted`; `include_constrained=True` lists those groups too. It is sent only when given. Depends on `tckdb-schemas>=0.231,<0.232`, unchanged. No migration and no new environment variable.

## 0.298.0

No client behaviour changed. The coverage ledger lists the new administrator-only route `GET /api/v1/admin/machine-review/jobs/{job_id}` as not applicable to the client. Depends on `tckdb-schemas>=0.231,<0.232`, unchanged. No migration and no new environment variable.

## 0.297.0

No client behaviour changed. Depends on `tckdb-schemas>=0.231,<0.232`, under which a frequency on a conformer whose primary optimisation states `constraints` is no longer refused as contradicting a minimum. No migration and no new environment variable.

## 0.296.0

No client behaviour changed. Depends on `tckdb-schemas>=0.230,<0.231`, which adds `tckdb_schemas.symmetry_number`: the rule that compares the external symmetry number a statmech states with the full point group an output log prints, and the warning code `statmech_external_symmetry_disagrees_with_output_log`. No migration and no new environment variable.

## 0.295.0

`export_chemkin` and `export_cantera` take `ordering`, the `ord_...` ref of a stored selection ordering. It orders the thermo of a species that has several candidates and none named in `thermo_refs`; it is sent only when given; omitted, the server picks nothing on its own, as before. Depends on `tckdb-schemas>=0.229,<0.230`, unchanged. No migration and no new environment variable.

## 0.294.0

No client behaviour changed. Depends on `tckdb-schemas>=0.229,<0.230`, which adds `structural_rotor_bonds`, `resonance_multiple_bonds`, `geometry_atom_map` and `delocalised_pivots` to `tckdb_schemas.chemistry`, so a producer can count the scans that turn a delocalised bond. No migration and no new environment variable.

## 0.290.0

No client behaviour changed. Depends on `tckdb-schemas>=0.226,<0.227`, whose producer contract prints repeated table text once; no schema changed. No migration and no new environment variable.

## 0.287.0

No client behaviour changed. Depends on `tckdb-schemas>=0.223,<0.224`, which recognises PySCF output logs. No migration and no new environment variable.

## 0.285.0

No client behaviour changed. Depends on `tckdb-schemas>=0.221,<0.222`, which adds `tckdb_schemas.method_keys`, the keys a method name is compared under. No migration and no new environment variable.

## 0.284.0

A calculation builder can state that its program wrote no output log: `Calculation(output_log_absence="not_produced")` is sent as `output_log_absence` on a conformer, transition-state, computed-species and computed-reaction calculation. The builder refuses (`TCKDBBuilderValidationError`) a calculation that states it and also attaches an `output_log` artifact, since the server would refuse the attachment with `calculation_output_log_contradiction`. Depends on `tckdb-schemas>=0.220,<0.221`, which adds the field, the `OutputLogAbsence` enum and that refusal. The client's rejection-code enum gains `calculation_output_log_contradiction`. No migration and no new environment variable.

## 0.283.0

Depends on `tckdb-schemas>=0.219,<0.220`, which adds the `barrierless` block of a computed-reaction kinetics fit (a rate with no saddle point, its method and the files and parameters that back it) and the `reaction_path_point` and `reaction_path_scan` kinetics source roles. The client's rejection-code enum gains the new refusal codes. No migration and no new environment variable.

## 0.282.0

No client behaviour changed. Depends on `tckdb-schemas>=0.218,<0.219`, whose `output_log_program` recognises TeraChem output logs. No migration and no new environment variable.

## 0.281.0

`select_species_thermo` and `get_species_thermo_selection_manifest` take `ordering`, the `ord_...` ref of a stored selection ordering (omitted: the instance default applies). New `list_selection_orderings` and `get_selection_ordering`. `ThermoSelectionOutcomeToken` gains `first_under_ordering`; `ThermoSelectionResponse` gains `ordering`; `ThermoSelectionCandidate` gains `ordering_values` and `ordering_tier`; new `SelectionOrderingCard`, `SelectionOrderingBrowseResponse` and `SelectionOrderingDetailResponse`. Depends on `tckdb-schemas>=0.217,<0.218`. No migration and no new environment variable.

## 0.280.0

Depends on `tckdb-schemas>=0.216,<0.217`, which adds the `barrierless` block of a computed-reaction kinetics fit (a rate with no saddle point, its method and the files and parameters that back it) and the `reaction_path_scan` and `reaction_path_point` kinetics source roles, and the shared symmetry check `tckdb_schemas.barrierless_symmetry`. The client's rejection-code enum gains the new refusal codes. No migration and no new environment variable.

No client behaviour changed. Depends on `tckdb-schemas>=0.216,<0.217`, which carries `output_log_program` for a producer to check an output log before sending it. No migration and no new environment variable.

## 0.279.0

No client behaviour changed. Depends on `tckdb-schemas>=0.215,<0.216`, which carries `identity_key_of_smiles` and the SMILES reading for a producer to compute a species key. No migration and no new environment variable.

## 0.278.0

No client behaviour changed. Depends on `tckdb-schemas>=0.214,<0.215`, which carries `kinetics_sum_warnings` for a producer to list the sum warnings the server will store. No migration and no new environment variable.

## 0.277.0

No client behaviour changed. Depends on `tckdb-schemas>=0.213,<0.214`, which carries `kinetics_sum_groups`, `ea_to_kj_mol`, `multi_plog_total_refusal` and `kinetics_sum_refusal` for a producer to check a rate first. No migration and no new environment variable.

## 0.276.0

`KineticsDetailRecord` gains `plog_terms`: the terms of a `multi_plog` record (a sum of PLOG tables, each with its own
pressure grid), `term_index` from 1 with `entries`; `plog_entries` is null for it. The client has no PLOG builder, so
a `multi_plog` payload is sent as a plain dict. Depends on `tckdb-schemas>=0.212,<0.213`. No migration and no new
environment variable.

## 0.275.0

`RejectionCode` gains `KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP`. The server now refuses a standalone kinetics upload (and its job) that states an additive component by key; no client behaviour changed. Depends on `tckdb-schemas>=0.211,<0.212`. No migration and no new environment variable.

## 0.274.0

`RejectionCode` gains `KINETICS_ARRHENIUS_SUM_NOT_POSITIVE` and `KINETICS_ARRHENIUS_SUM_UNITS_DIFFER`. The server now refuses a sum of Arrhenius terms (a DUPLICATE set, or the PLOG entries at one pressure) that is not finite and above zero over its range, or whose terms are in different units; no client behaviour changed. Depends on `tckdb-schemas>=0.211,<0.212`, which carries `judge_arrhenius_sum` for a producer to check a sum first. No migration and no new environment variable.

## 0.273.0

No client behaviour changed. The server now hashes an attached file as its raw content, so the same idempotency key sent once identity and once zstd (or at another `zstd_level`) is one request and replays; this corrects the 0.265.0 note below. A changed byte, filename or kind under one key is still 409.

## 0.272.0

`RejectionCode` gains `ACCOUNT_HAS_CREDENTIAL`, `ACCOUNT_INACTIVE`, `ACCOUNT_REQUESTS_CLOSED`, `ACCOUNT_REQUEST_GROUP_ACTION_INVALID`, `ACCOUNT_REQUEST_GROUP_REQUIRED`, `ACCOUNT_REQUEST_NOT_FOUND`, `ACCOUNT_REQUEST_NOT_PENDING`, `ACCOUNT_REQUEST_QUEUE_FULL`, `ACCOUNT_ROLE_NOT_INVITABLE`, `INVITE_ALREADY_USED`, `INVITE_EXPIRED`, `INVITE_INVALID`, `INVITE_NOT_FOUND` and `ORCID_TAKEN`. The parity ledger lists the account-request form, the invite routes and the maintainer's account-request routes as not applicable. No client behaviour changed.

## 0.271.0

`RejectionCode` gains `KINETICS_ARRHENIUS_A_NOT_POSITIVE`.

- `Kinetics.modified_arrhenius` refuses `A` that is zero, negative, NaN or infinite with `kinetics_arrhenius_a_not_positive` (it refused only `A <= 0` before). A positive `A` builds as before.
- Depends on `tckdb-schemas>=0.210,<0.211`.

## 0.270.0

No client behaviour changed: the `tckdb-schemas` window moves to `>=0.209,<0.210`. An energy-transfer entry may carry `scientific_origin` and `literature`; the client sends the entries it is given as they are.

## 0.269.0

No client behaviour changed. The parity ledger lists `GET /api/v1/record-reviews/{record_type}/{record_id}/events` with the other curator review routes.

## 0.268.0

`RejectionCode` gains `GROUP_HAS_MEMBERS`, `GROUP_MERGE_INTO_SELF`, `GROUP_NAME_TAKEN`, `GROUP_NOT_ACTIVE`, `GROUP_NOT_FOUND`, `LAST_GROUP_MEMBERSHIP` and `USER_NOT_FOUND`. The parity ledger lists `GET /api/v1/groups` and `GET /api/v1/auth/me/groups` as raw only and the admin group and account-membership routes as admin only. No client behaviour changed.

## 0.267.0

`RejectionCode` gains `INVALID_FORMULA`. No client behaviour changed.

## 0.266.0

Types only: no client behaviour changed.

- `BlockingRecord` gains `refusal_code` (`identity_record_rejected` or `record_self_approval`) and `identity_records`; `ApprovalRefusalCode` gains `submission_self_approval`. A record the approval refuses for its identity records or its depositor is listed in `blocking_records` and not in `would_approve`.

## 0.265.0

Opt-in zstd for attached files. Needs a server that takes `content_encoding` on an artifact: an older server answers 422 `extra_forbidden` to a zstd upload, and an identity upload is unchanged.

- `Calculation.add_artifact(..., content_encoding="zstd", zstd_level=3)` and `TCKDBClient.upload_artifact(..., content_encoding="zstd", zstd_level=3)` send one zstd frame of the file with the raw file's `sha256` and `bytes`. `zstd_level` is 1 to 19; anything else raises `TCKDBBuilderValidationError` (`ValueError` on the client method). `identity` is the default.
- `PlannedArtifactUpload` carries `content_encoding` and `zstd_level`; `upload_artifacts(..., content_encoding=None, zstd_level=None)` overrides them for the whole plan.
- A file is compressed once, whether it is planned inline or sent in the second phase. The inline budget (`INLINE_TOTAL_BUDGET_BYTES`) counts the frame, and a new `MAX_TOTAL_UPLOAD_BYTES` (200 MiB) counts the raw files of one request; `upload_artifacts(batch_by_calculation=True)` starts a new request at either limit.
- The same idempotency key sent once identity and once zstd is two different requests: the server answers 409.
- Depends on `zstandard>=0.23` and `tckdb-schemas>=0.208,<0.209`.

## 0.264.0

`RejectionCode` gains `SELECTION_SOURCE_WITHDRAWN`. No client behaviour changed.

## 0.263.0

Needs a server where `resolve` takes `outcome`: an older server answers 422 to it.

- New curator methods, each requiring an API key and gated on the curator or admin role by the server:
  - `approval_plan(submission_id)` reads what approving a submission would do (`GET /submissions/{submission_id}/approval-plan`).
  - `list_record_source_tasks(state=None, offset=None, limit=None)`, `get_record_source_task(task_ref)` and `resolve_record_source_task(task_ref, outcome, note=None)` cover `/record-source-tasks`. `outcome` is `stands` or `affected` and has no default; any other value raises `ValueError` before a request is sent. The task list is offset-paged and takes no `cursor`.
- A rejected source withdraws the records that rest on it through the chain of required sources; a deprecated one withdraws only its direct dependents. Resolving a task with `stands` stops the withdrawal at that record: no record above it is withdrawn by that source through it, while the source keeps the status it had when the task was resolved. A curated detail sends `withdrawn_roots` empty even when `sources_withdrawn` is true.
- New types: `RestsOn`, `RestsOnCounts`, `WithdrawnRoot` (`ref`, `kind`, `status`, `direct`) and `RecordReviewBadge` (`rests_on`, with `withdrawn_roots`), and in `tckdb_client.curation_types` `RecordSourceTask` (with `root_source_type`, `root_source_ref` and `outcome`), `RecordSourceTaskPage` and `SubmissionApprovalPlan`. The existing `review` fields keep their type.
- The parity ledger lists the four routes as typed.

## 0.262.0

The parity ledger lists `GET /api/v1/record-source-tasks`, `GET /api/v1/record-source-tasks/{task_ref}` and `POST /api/v1/record-source-tasks/{task_ref}/resolve` as curator routes with no client method. No client behaviour changed.

## 0.261.0

Needs a server with the reference-tier wall.

- Every typed method over a route that takes `include_reference` takes `include_reference: bool | None = None`, sent only when set. The routes are those the OpenAPI golden declares it on: 86 methods.
- The 17 methods over a route with a reference list also take `reference_offset`, `reference_limit` and `reference_cursor`, each sent only when set, so the list can be read past its first page.
- Breaking: `iter_*` no longer take `include_reference`; a call that passes it raises `TypeError`. The 14 iterators over a route with a reference list take `reference=True` to iterate `reference_records` or `reference_entries` by `reference_pagination.next_cursor` (new `iter_reference_records` in `tckdb_client.pagination`). The other 9 refuse both.
- Typed results gain `request.reference_tier` (`ReferenceTierEcho`), and where the server sends them `reference_records` or, on a species or reaction list, `reference_entries`, with `reference_pagination` (`ScientificProductSearchResponse`, `ScientificEntrySearchResponse`). `ScientificSearchResponse` is now the envelope with no reference key. A selection or the network export result gains `reference_tier` (`SelectionReferenceTier`). New shapes: `ScientificEntrySearchResponse`, `ProductAnalyticsResponse`, `ScientificReferenceDetailResponse`, `NetworkSolveDetailResponse`, `ReferencePagination`.
- A 404 `record_is_reference_tier` raises `TCKDBReferenceTierError` (a `TCKDBHTTPError`) with `record_type` and `include_with`. Its message points to `reference_record` on a `/scientific/` read and to the `X-TCKDB-Record-Tier` header on a legacy by-id read or `evaluate`.
- Breaking: `export_selected_network_kinetics` no longer takes `include_reported`, and `NetworkSelectedKineticsExportRequest` no longer has it; the server refuses it as an unknown key.
- The parity ledger maps every query parameter of every typed operation to a client argument, or declares it unexposed with a reason (`query_parameter_map`, `diff_query_parameters`).

## 0.260.0

The parity ledger lists `GET /api/v1/submissions/{submission_id}/approval-plan` as a curator route with no client method. No client behaviour changed.

## 0.259.0 - 2026-12-10

`RejectionCode` gains `REQUIRED_SOURCES_NOT_APPROVED`. No client behaviour changed.

## 0.258.0

`RejectionCode` gains `RELEASE_SELECTION_REFERENCE_TIER`. No client behaviour changed.

## 0.257.0

`RejectionCode` gains `EXPORT_REF_REFERENCE_TIER`. No client behaviour changed.

## 0.256.0

`browse_species` and `iter_species_browse` take `include_without_data`. The browse response gains `request.without_data`, the count of entries with no data that the listing leaves out.

## 0.255.0

`RejectionCode` gains `REFERENCE_PAGING_REQUIRES_INCLUDE_REFERENCE` and `INCLUDE_REFERENCE_NEEDS_SCIENTIFIC_ROUTE`. No client behaviour changed.

## 0.254.0

`RejectionCode` gains `RECORD_IS_REFERENCE_TIER`. No client behaviour changed.

## 0.253.0

`RejectionCode` gains `SPECIES_SMILES_DATIVE_ACCEPTOR_HYDROGENS`. No client behaviour changed.

## 0.252.0

The `tckdb-schemas` window moves to `>=0.204,<0.208`. `MAX_ARTIFACT_BYTES` is 64 MiB, the server cap; a file over it is refused when the payload is built. The reproducibility assessment parity entries use `{record_handle}`.

## 0.251.0 - 2026-12-07

`ThermoAnalyticsRecord` gains `enthalpy_reference_kind` and `thermodynamic_target_kind`, null for a record that declares none. An `h298` range in `search_thermo_analytics` matches only records that declare `formation_298k`. The `tckdb-schemas` window is unchanged.

## 0.250.0 - 2026-12-07

The `tckdb-schemas` window moves to `>=0.204,<0.207`. `TCKDBClient.download_artifact_with_digests` returns the body with the digests the server states (`DownloadedArtifact`); `download_artifact` still returns the bytes. A Gaussian output log is served with its timing values masked, so `tckdb download artifact` checks a masked body against the served digest and any other body against the digest asked for.
## 0.249.0 - 2026-12-07

The `tckdb-schemas` window moves to `>=0.204,<0.206`. The generated refusal codes gain `network_table_point_not_positive_finite`, `network_table_point_outside_stated_range`, `network_table_point_duplicate`, `network_table_rate_units_missing`, `network_table_rate_units_contradict_order`, `network_table_axis_units_not_bar_kelvin` and `network_table_origin_refit`.

## 0.248.0 - 2026-12-07

The `tckdb-schemas` window moves to `>=0.203,<0.205`. No client behaviour changed.

## 0.247.0 - 2026-12-06

The `tckdb-schemas` window moves to `>=0.203,<0.204`. The generated refusal codes gain `submission_review_incomplete` and `record_self_check`.

## 0.246.0 - 2026-12-06

The `tckdb-schemas` window moves to `>=0.202,<0.203`. Breaking: the generated refusal codes lose `thermo_target_required` and `enthalpy_declaration_absent`. `Thermo` accepts `thermodynamic_target=None` (a required keyword) and an explicit `enthalpy_reference_kind=None`; the server accepts the record with a warning.

## 0.245.0 - 2026-12-06

The `tckdb-schemas` window moves to `<0.202`. No client behaviour changed.

## 0.244.0 - 2026-12-06

The `tckdb-schemas` window moves to `<0.201`.

## 0.243.0 - 2026-12-05

The `tckdb-schemas` window moves to `<0.200`. The generated refusal codes gain `evidence_gaps_open` and `record_has_evidence_gaps`.

## 0.242.0 - 2026-12-05

The `tckdb-schemas` window moves to `<0.199`. No client behaviour changed.

## 0.241.0 - 2026-12-05

The `tckdb-schemas` window moves to `<0.198`. No client behaviour changed.

## 0.240.0 - 2026-12-05

The `tckdb-schemas` window moves to `<0.197`. No client change.

## 0.239.2 - 2026-12-05

The `tckdb-schemas` window moves to `<0.196`.

## 0.239.1 - 2026-12-05

The `tckdb-schemas` window moves to `<0.195`. `rejection_codes` gains `identity_record_rejected`.

## 0.239.0 - 2026-12-04

The `tckdb-schemas` window moves to `<0.194`. `rejection_codes` gains `species_entry_ref_contradicts_query`.

- `search_reactions` and `search_kinetics` take `reactant_entry_refs` and `product_entry_refs`: species entries (`spe_...`) named as the reactants and products. The matched entries are the ones that hold them, and `entry_orientation` is `"as_queried"` or `"opposite"` by them. A ref that names no entry gives no records. A ref whose species is not among the SMILES of its side, or that is on no side of the matched reaction, is refused (422 `species_entry_ref_contradicts_query`).
- `entry_orientation` has a fourth value, `"same_species_different_entries"`: the entry's two sides are different entries of one species (Z-but-2-ene to E-but-2-ene), which a query that names species cannot orient. `"symmetric"` is for sides that are the same species entries.

## 0.238.0 - 2026-12-04

The `tckdb-schemas` window moves to `<0.193`. `rejection_codes` gains `reference_record_not_approvable`, `submission_has_no_approvable_record` and `approved_record_basis_lost`.

## 0.237.0 - 2026-12-03

Needs a server with revision `f4b9d2e6a1c8`.

- `delete_record` deletes a record that was never approved as well as an approved one. The audit entry it returns has `first_approved_at` `None` for the former.
- `RejectionCode` loses `RECORD_DELETION_NOT_APPROVED`. The `tckdb-schemas` window moves to `<0.192`.

## 0.236.0 - 2026-12-03

`ChemReaction` takes `family_not_listed` (default `False`); when true the computed-reaction payload carries `reaction_family_not_listed: true`, which accepts a `family` that is close to a listed family as depositor text (with `family_source_note`). `RejectionCode` gains `REACTION_FAMILY_NEAR_MATCH` (422; `context.suggested_families` lists up to three listed names). The `tckdb-schemas` window moves to `<0.191`.

## 0.234.0 - 2026-12-03

`RejectionCode` gains `EXPORT_ENERGY_UNIT_UNKNOWN`, `EXPORT_CHEMKIN_NAMING_POLICY_UNSUPPORTED` and `EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG`. `export_chemkin` and `export_cantera` refuse an `energy_units` value the server does not write (422; `context.accepted` lists the accepted values). `export_chemkin` refuses `naming_policy="public_ref"` and an export with a species name of more than 18 characters (422; `context.species` lists the species entries); `export_cantera` takes both. No client behaviour changed.

## 0.233.0 - 2026-12-03

Needs a server with the same reads. The `tckdb-schemas` window moves to `<0.189`.

- A reaction record, a reaction entry summary, a transition state's reaction context and a kinetics search row's reaction carry `depositor_supplied`: `None`, or `reaction_family` (the family text a depositor gave that is not one of TCKDB's families) with `reaction_family_source_note`. `family` stays the TCKDB family or `None`.
- `entry_orientation` of a reaction record is `None` when the query names no side.
- `browse_reactions`: `orientation` defaults to `as_queried` only when a side is given. `as_queried` or `opposite` with no side is refused (`RejectionCode.ORIENTATION_REQUIRES_REACTION_SIDES`).
- A reaction participant carries `species_ref`.

## 0.232.0 - 2026-12-03

**Breaking.** `Thermo.scalar`, `Thermo.nasa`, `Thermo.points` and the `Thermo` dataclass take a required keyword `thermodynamic_target` (`"equilibrium_ensemble"` or `"single_conformer"`); there is no default. A `Thermo` built without one raises `TCKDBBuilderValidationError` (`thermo_target_required`), and the server refuses a thermo block without a target with the same code. `"single_conformer"` names the conformer the species upload is built from. `RejectionCode` gains `THERMO_TARGET_REQUIRED`. The `tckdb-schemas` window moves to `>=0.186,<0.187` (0.186.0: the target is required on every thermo block). The builder examples, notebooks and docs state a target.

## 0.231.0 - 2026-12-03

The `tckdb-schemas` window moves to `<0.187` (0.186.0: `solve.me_method` of a pressure-dependent network upload is an enum, and a `computed` solve must state its software release with a version, its method and a bath gas). `search_network_solves(solve_method=...)` takes one of `modified_strong_collision`, `reservoir_state`, `chemically_significant_eigenvalues`, `simulation_least_squares`, `other`; the server refuses any other text with a 422. `RejectionCode` gains `NETWORK_SOLVE_SOFTWARE_MISSING`, `NETWORK_SOLVE_METHOD_MISSING`, `NETWORK_SOLVE_BATH_GAS_MISSING` and `NETWORK_SOLVE_METHOD_NOTE_MISSING`.

## 0.230.0 - 2026-12-03

Breaking. Needs a server with the orientation-free reaction key; the `tckdb-schemas` window is `>=0.185,<0.186`.

- `ChemReaction` takes no `reversible`, and a computed-reaction payload no longer carries it. `Kinetics` and `Kinetics.create` take `reversible` (`True`, `False` or omitted) and send it only when stated.
- `Kinetics.direction` is `"forward"` or omitted; `"net"` is refused.
- `search_reactions`, `browse_reactions` and `search_kinetics` take `orientation` (`"as_queried"`, `"opposite"`, `"any"`) in place of `direction`. A reaction record carries `entry_orientation` (`"as_queried"`, `"opposite"`, `"symmetric"`) in place of `matched_direction`, and no `reversible`.
- `select_reaction_kinetics` and `get_reaction_kinetics_selection_manifest` take `reactant_side` (the species-entry refs the rate must consume, one per molecule) in place of `direction`. The response's `request` echoes `reactant_side` and `resolved_direction`.
- Kinetics record types carry `reversible` and `rate_orientation`.
- `tckdb get` writes a reaction entry's two sides joined by `=`.
- `RejectionCode` gains `REACTION_REVERSIBLE_PARAMETER_REMOVED` and `REACTANT_SIDE_NOT_A_SIDE_OF_ENTRY` and loses `KINETICS_REVERSIBLE_CONTRADICTS_REACTION`, `REACTION_REVERSIBLE_REQUIRED` and `UNSUPPORTED_DIRECTION`.

## 0.229.0 - 2026-12-03

`export_cantera` posts to `/scientific/export/cantera` and returns the bytes of a zip holding `mechanism.yaml` (a Cantera YAML input file) and `manifest.json`. It takes the arguments of `export_chemkin`; `energy_units` names the activation-energy unit of the file. `RejectionCode` gains `EXPORT_NO_SPECIES_ENTRY`.

## 0.228.0 - 2026-12-03

The `tckdb-schemas` window moves to `<0.185` (0.184.0: `solve.transport_sources`, `solve.channel_treatments` and `solve.protocol.resolution` of a pressure-dependent network upload). `RejectionCode` gains `NETWORK_SOLVE_TRANSPORT_UNDECLARED`, `NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH`, `NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES`, `NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE`, `NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED`, `NETWORK_CHANNEL_TREATMENT_INCONSISTENT`, `NETWORK_CHANNEL_ILT_KINETICS_REQUIRED`, `NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT`, `NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH`, `NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT`, `NETWORK_SOLVE_TRANSPORT_NOT_CITABLE`, `NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE`, `UNKNOWN_TRANSPORT_REF` and `UNKNOWN_KINETICS_REF`.

## 0.227.0 - 2026-12-02

The `tckdb-schemas` window moves to `<0.184` (0.183.0: the optional `reversible` field of a kinetics upload). `RejectionCode` gains `KINETICS_REVERSIBLE_CONTRADICTS_REACTION` and `EXPORT_NO_REACTION_DIRECTION`.

## 0.226.0 - 2026-12-02

`RejectionCode` gains `TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH`. The computed-reaction examples give their transition states a multiplicity the electron count allows: CH3 + H -> CH4 is a singlet (`builder_computed_reaction_demo.py`, its notebook and `docs/builders.md`) and CH4 + phenyl a doublet (`docs/builder_api_mvp.md`).

## 0.225.0 - 2026-12-02

`search_networks` and `browse_networks` take `surface_key` (`<formula>.q<charge>` of a network's states, for example `H4N2.q0`; the server puts the elements in Hill order and refuses any other shape with a 422) and `well_species_entry_ref` (the species entry of a well of the network; `species_entry_ref` still matches any role, bath gas included). A network record's `network` block and a solve record's `network` block carry `surface_key`. `RejectionCode` gains `NETWORK_STATE_SURFACE_MISMATCH`, `NETWORK_STATE_SURFACE_UNDETERMINED` and `NETWORK_WELL_NOT_SINGLE_SPECIES`.

## 0.224.0 - 2026-12-02

`RejectionCode` gains `SUBMISSION_REJECTION_BLOCKED` and `SUBMISSION_APPROVAL_BLOCKED`. No client behaviour changed.

## 0.223.0 - 2026-12-02

The calculation quality tag is gone from the server, so the parameters that named it are removed: `permitted_quality` on the structure-selection and relative-conformer-energy methods, `calculation_quality` and `include_rejected_quality` on the species-calculation search, and `quality` on the artifact search. `CalculationAnalyticsRecord` has no `quality` and the structure-selection request echo no `permitted_quality`. The calculation, species-calculation and artifact search routes do not refuse unknown parameters, so a request that still sends a removed filter by hand gets unfiltered results. Filter by review status instead (`min_review_status`, `include_rejected`). The `tckdb-schemas` window moves to `<0.183`.

## 0.222.0 - 2026-12-02

`RejectionCode` gains `SPECIES_MULTIPLICITY_PARITY_MISMATCH` and `SPECIES_SMILES_HYDROGEN_DATIVE_DONOR`. No client behaviour changed.

## 0.221.0 - 2026-12-02

The `tckdb-schemas` window moves to `<0.182` (0.181.0: the warning `output_log_not_fully_read`). No client behaviour changed.

## 0.220.0 - 2026-12-02

The `tckdb-schemas` window moves to `<0.181` (0.180.0: the warning `conformer_basin_wide`). No client behaviour changed.

## 0.219.0 - 2026-12-02

The `tckdb-schemas` window moves to `<0.180` (0.179.0: a pseudo-species is storable). No client behaviour changed.

## 0.218.0 - 2026-12-02

`RejectionCode` gains `SPECIES_SMILES_HYDROGEN_FOLDED`. No client behaviour changed.

## 0.217.0 - 2026-12-01

`RejectionCode` gains `RECORD_IMMUTABLE`. No client behaviour changed.

## 0.216.0 - 2026-11-30

`RejectionCode` gains `SPECIES_STEREO_ON_NON_ELEMENT_BOND`. No client behaviour changed.

## 0.215.0 - 2026-11-29

`RejectionCode` gains `SPECIES_SMILES_INVALID`. The client's species payloads refuse the SMILES the server refuses, through `tckdb-schemas` 0.178.0, and the `tckdb-schemas` requirement is widened to `>=0.158,<0.179`.

## 0.214.0 - 2026-11-25

`RejectionCode` gains `MACHINE_REVIEW_LESSON_NOT_FOUND`, `MACHINE_REVIEW_LESSON_RETIRED` and `MACHINE_REVIEW_LESSON_UNKNOWN_CHECK_CODE`. The route ledger triages `POST /api/v1/machine-review/lessons` as curation workflow and the four lesson routes under `/api/v1/admin/machine-review/lessons` as admin only. No client behaviour changed.

## 0.213.0 - 2026-11-24

The route ledger drops `POST /api/v1/admin/machine-review/run-for-submission/{submission_id}`, which the server no longer serves; a machine review is requested with `POST /api/v1/machine-review/jobs`. No client behaviour changed.

## 0.212.0 - 2026-11-24

`RejectionCode` gains the machine-review job codes: `MACHINE_REVIEW_JOB_CONFLICT`, `MACHINE_REVIEW_JOB_NOT_CANCELLABLE`, `MACHINE_REVIEW_JOB_NOT_FOUND`, `MACHINE_REVIEW_JOB_NOT_OWNED`, `MACHINE_REVIEW_MODE_OFF`, `MACHINE_REVIEW_DISABLED`, `MACHINE_REVIEW_CURATOR_REQUESTS_DISABLED`, `MACHINE_REVIEW_NOT_ALLOWED_FOR_USER`, `MACHINE_REVIEW_PROVIDER_NOT_CONFIGURED` and `MACHINE_REVIEW_REMOTE_RUNNER_UNAVAILABLE`. The route ledger triages the five new curator routes under `/api/v1/machine-review` as curation workflow and the two admin switch routes under `/api/v1/admin/machine-review/settings` as admin only. No client behaviour changed.

## 0.211.1 - 2026-11-22

No client behaviour changed. The route ledger triages the new curator route `GET /api/v1/submissions/machine-review-overview` as curation workflow.

## 0.211.0 - 2026-11-22

New `TCKDBClient.delete_record(record_type, public_ref, reason)` deletes one approved record (admin only) through `POST /api/v1/admin/record-deletions` and returns the audit entry the server wrote. `RejectionCode` gains the admin record-deletion codes: `RECORD_DELETED` (410, a read of a ref an admin deleted), `RECORD_DELETION_CITED`, `RECORD_DELETION_IN_PUBLISHED_RELEASE`, `RECORD_DELETION_NOT_APPROVED` and `RECORD_DELETION_TYPE_NOT_SUPPORTED`.

## 0.210.2 - 2026-11-21

No client behaviour changed. Two docstrings no longer cite a maintainer document that is not in the repository, and a builder docstring and `docs/builder_api_stability.md` name `docs/builder_api_mvp.md` where they said "the spec".

## 0.210.1 - 2026-11-21

No client behaviour changed. A source comment no longer cites a maintainer document that is not in the repository.

## 0.210.0 - 2026-11-21

`CatalogueBrowseResponse` gains `uncatalogued`, a list of the new `UncataloguedKey`: the identity keys that shown levels of theory use and no catalogue entry names, each with the stored spellings, usage and, for a method key, its kind, family and DFT rung. `browse_methods()` and `browse_basis_sets()` return it; their signatures are unchanged.

## 0.209.3 - 2026-11-21

The `tckdb-schemas` requirement is widened to `>=0.158,<0.178`, which admits the schemas release whose method-family classification is at version 2. No client behaviour changed.

## 0.209.2 - 2026-11-21

The `tckdb-schemas` requirement is widened to `>=0.158,<0.177`, which admits the schemas release whose path-search and IRC results carry a coordinate unit. Such a result is sent as a payload dict, so `path_coordinate_unit` and `reaction_coordinate_unit` pass through unchanged. No client behaviour changed.

## 0.209.1 - 2026-11-21

No client behaviour changed. `tckdb-client` declares `pydantic>=2.6`, which it imports directly and used to get only through `tckdb-schemas`. The `Documentation` project URL points at https://tckdb.github.io/TCKDB/.

## 0.209.0 - 2026-11-21

New typed reads of the method and basis-set catalogue: `browse_methods()` and `get_method()` (`GET /scientific/methods`, `/scientific/methods/{handle}`), `browse_basis_sets()` and `get_basis_set()` (`GET /scientific/basis-sets`, `/scientific/basis-sets/{handle}`). A handle is a catalogue ref or any spelling that keys to an entry; a name containing `/` is reached by its ref. New types `CatalogueCard`, `MethodCatalogueRecord`, `BasisSetCatalogueRecord` and their response aliases.

## 0.208.2 - 2026-11-14

No client behaviour changed. Docstrings and comments in the client and the QCSchema adapter explain behaviour in terms of what any producer sends, naming a workflow tool only as one example.

## 0.208.1 - 2026-11-14

No client behaviour changed. The changelog describes each change by its behaviour, without issue, pull-request or design-record references, and lists each version once. Comments, docstrings, docs and test names state the rule without history; two messages are reworded without a change to when they fire: the builder's dependency-role error says `supported shapes are freq->opt, sp->opt, opt-><any>` (it carried a phase label), and the QCSchema adapter's scan-coordinate refusal states what is wrong with the series without citing a design record or a migration.

## 0.208.0 - 2026-11-14

`RejectionCode` gains `SPECIES_NAME_DUPLICATE` and `SPECIES_NAME_INVALID`. The parity ledger lists `POST /api/v1/curation/species-names` and `POST /api/v1/curation/species-names/{name_ref}/retire` as curator workflow routes (reachable with `post_json()`). The `tckdb-schemas` requirement is widened to `>=0.158,<0.176`.

## 0.207.0 - 2026-11-14

No client behaviour changed. The `--base-url` help text and the dataset-release parity note describe current behaviour without issue or design-record references.

## 0.206.0 - 2026-11-11

The `tckdb-schemas` requirement is widened to `>=0.158,<0.175`. No client code changed.

## 0.205.0 - 2026-11-11

The `tckdb-schemas` requirement is widened to `>=0.158,<0.174`. No client code changed.

## 0.204.1 - 2026-11-11

No client behaviour changed. Docstrings and comments in the client and the chemkin and qcschema adapters describe current behaviour only.

## 0.204.0 - 2026-11-11

`RejectionCode` gains `APPLIED_ENERGY_CORRECTION_VALUE_CONFLICT`. The `tckdb-schemas` requirement is widened to `>=0.158,<0.173`.

## 0.203.0 - 2026-11-11

The `tckdb-schemas` requirement is widened to `>=0.158,<0.172`. No client code changed.

## 0.202.0 - 2026-11-11

`RejectionCode` gains `SPECIES_NAME_QUERY_INVALID`. The parity ledger lists `GET /api/v1/scientific/species/name-search` as raw-only (reachable with `get_json()`).

## 0.201.0 - 2026-11-11

No client code changed. The parity ledger lists `GET /api/v1/scientific/reaction-entries/{reaction_entry_ref}/energy-profile` as raw-only (reachable with `get_json()`).

## 0.200.0 - 2026-11-10

No client code changed. The parity ledger lists `GET /api/v1/scientific/species-entries/{species_entry_ref}/conformer-usage` as raw-only (reachable with `get_json()`).

## 0.199.0 - 2026-11-09

A 413 with no TCKDB code (an HTML page from a proxy or edge, or an empty body) raises `TCKDBHTTPError` with a message that the body was too large for the server or a proxy, that the refusal did not state its limit, that behind Cloudflare Free/Pro it is 100,000,000 bytes (about 71.5 MiB of files after base64), and to send files separately (`upload_artifacts`) or split the deposit. A coded 413 keeps its code and message. `RejectionCode.REQUEST_BODY_TOO_LARGE` is added. The `tckdb-schemas` window is `>=0.158,<0.171`.

## 0.198.0 - 2026-11-09

No client code changed. The `tckdb-schemas` window moves to `>=0.158,<0.170` to contain 0.169.

## 0.197.0 - 2026-11-09

The `tckdb-schemas` window is `>=0.158,<0.169`. No client behaviour changes.

## 0.196.0 - 2026-11-09

`RejectionCode.THERMO_DECLARED_BY_TARGET_INCOHERENT` and `RejectionCode.THERMO_DECLARED_BY_RECORD_INCOHERENT` (422) join the refusal codes. Needs `tckdb-schemas` 0.167.0.

## 0.195.0 - 2026-11-09

`RejectionCode.RECORD_SELF_APPROVAL` (403), `SUBMISSION_SELF_APPROVAL` (403), `RECORD_NOT_FOUND` (404) and `RECORD_TYPE_NOT_REVIEWABLE` (422) join the refusal codes: the record-review and submission-approval routes refuse a depositor approving what they deposited, a record that does not exist, and an artifact. No other client code changed. The `tckdb-schemas` window moves to `>=0.158,<0.167`.

## 0.194.0 - 2026-11-09

The `tckdb-schemas` window is `>=0.158,<0.166`, for the schemas release that changes the assumed Hessian method (see its changelog). No client API changes.

## 0.193.0 - 2026-11-09

No client code changed. `HessianSource.parsed_log_archive` joins the enum and four reasons join `hessian_not_stored_unparseable` (see `tckdb-schemas` 0.164.0). The `tckdb-schemas` window now includes 0.164.

## 0.192.0 - 2026-11-09

Ten `RejectionCode` members join the refusal codes for artifact uploads: `OUTPUT_LOG_SIGNATURE_UNRECOGNIZED`, `ARTIFACT_EMPTY`, `ARTIFACT_TOO_LARGE`, `ARTIFACT_SHA256_MISMATCH`, `ARTIFACT_SIZE_MISMATCH`, `ARTIFACT_NOT_UTF8_TEXT`, `ARTIFACT_INVALID_BASE64`, `ARTIFACT_TOTAL_SIZE_TOO_LARGE`, `ARTIFACT_ENCODED_PAYLOAD_TOO_LARGE` and `ARTIFACT_TOTAL_ENCODED_PAYLOAD_TOO_LARGE` (see `tckdb-schemas` 0.163.0). The `tckdb-schemas` window moves to `>=0.158,<0.164`.

## 0.191.0 - 2026-11-09

- `ComputedSpeciesUpload.to_payload()` and `ComputedReactionUpload.to_payload()` now embed each attached artifact file inline (`content_base64` in the calculation's `artifacts`) instead of leaving it for a second request. The server therefore sees the files when it checks the deposit, and no longer stores warnings such as `converged_opt_no_usable_energy` that the second request made stale.
  - The attached files must exist when `to_payload()` runs. A file the server refuses, or a storage outage, now refuses the whole deposit. Before any request, a missing, zero-byte or over-50-MiB file, a kind/extension the schema disallows, or a declared `sha256`/`bytes` that does not match raises `TCKDBBuilderValidationError` naming the file. The recognised-program check for `output_log` stays with the server.
  - Inline files total at most 64 MiB per upload; `output_log` and `input` files are admitted first. Files past the budget stay out of the payload and are returned by `artifact_plan(result)`.
  - `inline_artifacts=False` on either upload class restores the previous behaviour (every file in the second request, nothing checked at build time).
  - `artifact_plan(result, payload=None)` lists only files that did not go inline. With `payload` (the dict that was posted) it skips files present in it, matched on calculation, kind, filename and content; without it the choice is recomputed from the files on disk. `artifact_plan_preview()` still lists every file.
  - `artifact_upload_requires_second_phase` is reported only for files that will not go inline.
  - `upload_artifacts(batch_by_calculation=True)` returns one result per request, not per calculation, and splits a calculation's files across requests of at most 64 MiB. The first request keeps the key `...:artifact-batch`; later ones end in `-2`, `-3`.
  - A retry of a deposit under an existing idempotency key sends a different body than before 0.191.0 (or after a file changed), so the server answers 409 `idempotency_conflict`; use a new key.
- `LevelOfTheory.spin_treatment` (`restricted`, `unrestricted`, `restricted_open`, `unknown`) is sent as the `spin_treatment` wire field when set, never inferred. Another spelling raises `TCKDBBuilderValidationError`.

## 0.190.0 - 2026-11-09

`RejectionCode.REACTION_FAMILY_CONFLICT` (422) joins the refusal codes: a reaction deposited under a family other than the one it is already recorded under is refused with it (before, an uncoded `validation_error`). A network solve's bath-gas sum refusal now carries `RejectionCode.KINETICS_BATH_GAS_MOLE_FRACTION_SUM`, the code a kinetics rate's bath gas already used. No other client code changed.

## 0.189.0 - 2026-11-07

No client code changed. The server now judges a kinetics `energy_level_of_theory`'s spin treatment per participant (closed-shell links are exempt, open-shell links must share one reference), so a reaction mixing restricted closed-shell and unrestricted open-shell species can declare its method and basis (see `tckdb-schemas` 0.161.0). The `tckdb-schemas` window already contains 0.161.

## 0.188.0 - 2026-11-07

`RejectionCode.ANONYMOUS_BODY_TOO_LARGE` (413) joins the refusal codes: the server refuses a request with no valid credential whose body is over its anonymous allowance, before reading it. The client always sends its credential, so it meets this only when the key is missing, unknown or revoked. No other client code changed.

## 0.187.0 - 2026-11-05

The `LevelOfTheory` builder drops `keywords` (the server no longer has such a field; see `tckdb-schemas` 0.158.0) and gains `core_treatment`, `relativistic_hamiltonian`, `pno_truncation` and `ri_approximation`, each sent only when set. The `tckdb-schemas` window moves to `>=0.158,<0.163`: an older schemas would still accept `keywords`, which the server now refuses.

## 0.186.0 - 2026-11-05

The structure-search record's `electronic_state_label` and `term_symbol` are `None` when the stored value does not satisfy the write-time grammar (a row stored before `tckdb-schemas` 0.151.0's check), and are served in their canonical spelling otherwise. Docstring only; no client code changed.

## 0.185.0 - 2026-11-04

Packaging and documentation only; no client code and no wire behaviour changed. The README is now a one-page introduction (what it is, install, read, upload with the builders, adapters), and the rest moved into `docs/` (`configuration.md`, `reads.md`, `uploads_and_idempotency.md`, `errors.md`, `builders.md`, `development.md`). `docs/builder_api_mvp.md` no longer says the builders are unimplemented. Project URLs now point at `github.com/TCKDB/TCKDB`, the licence file ships in the distributions, and the build needs `setuptools>=77` (SPDX licence expression). The `tckdb-schemas` requirement is now a rolling window, `>=0.155,<0.160` (it was `>=0.145.0` with no ceiling); see `docs/development.md`.

## 0.184.0 - 2026-11-04

A deposit can now return the warnings `t1_diagnostic_above_closed_shell_threshold`, `spin_contamination_above_conventional_threshold` and `spin_expected_contradicts_multiplicity`; see `tckdb-schemas` 0.151.0. The client reads warnings by code and message, so no client code changed.

## 0.183.0 - 2026-11-03

Two refusal codes join `RejectionCode`: `ELECTRONIC_STATE_LABEL_INVALID` and `TERM_SYMBOL_INVALID` (both 422). The server now refuses an `electronic_state_label` or `term_symbol` that is not a recognised spectroscopic shape; see `tckdb-schemas` 0.149.0 for the accepted shapes. No client code changed.

## 0.182.0 - 2026-10-31

A warning's `message` is TCKDB's sentence for its `code`.

- Requires `tckdb-schemas>=0.145.0`. No client code changed; the pin moves so `UploadWarning` validated locally is the one the server builds.
- The `message` of each dict in an upload result's `warnings` no longer quotes text you typed (a label, a local key, a file name). A label that helps you find the problem is under `context.depositor_supplied`. `field` is unchanged. Match on `code`, never on `message`.
- Bundle submit and dry-run `messages[]` entries now carry a `context` key (`null` when none), the warning's context. The client returns response bodies as they come, so nothing else changes.

## 0.181.0 - 2026-10-31

An unrecorded Hessian method is assumed from the program's default when a deposit is judged.

- Requires `tckdb-schemas>=0.144.0`. No client code changed; the pin moves so a client validating locally judges `tau` the way the server does.
- `RejectionCode.HESSIAN_METHOD_CONTRADICTS_INPUT_DECK` (`hessian_method_contradicts_input_deck`, 422): the recorded `freq.hessian_method` and the attached input deck state different methods (analytic, `finite_difference_gradient` or `finite_difference_energy`).
- ORCA `NumFreq` with `NumGrad` is read as `finite_difference_energy`; Gaussian double-hybrid functionals get no assumption.
- Input decks attached inline are read before the deposit is judged, so a deck stating `NumFreq` or `Freq=Numer` is judged at its recorded tolerance. ORCA meta-GGA functionals before ORCA 5 are assumed numerical.
- A Gaussian minimum (HF, DFT, MP2, CIS, CASSCF) or ORCA minimum (HF, DFT) with an imaginary mode of 30 cm-1 or more and no recorded `freq.hessian_method` is refused as `n_imag_contradicts_minimum` (it was accepted below 50). Gaussian CCSD(T) and QCISD(T) are judged at 80, so a minimum between 50 and 80 cm-1 that was refused is now accepted with a warning. See the `tckdb-schemas` 0.144.0 entry.

## 0.180.0 - 2026-10-29

Deposit-time warnings are shown with the record when it is read.

- Requires `tckdb-schemas>=0.143.0`.
- Every `UploadWarning` dict in an upload result's `warnings` carries a `context` key (`null` when the check stated no values).
- Detail reads of a calculation, a transition-state entry (and its concept), a statmech, a transport record, a network solve and a conformer observation, and the
  per-parent kinetics and thermo reads, carry `record_warnings`: `[{"record_ref": ..., "status": "recorded" | "not_recorded", "items": [...]}]`. `not_recorded` means the
  record was deposited before warnings were stored, or its deposit could not place every warning on a record; neither is the same as no warnings. The network detail read carries it too. The client returns response bodies as they come, so nothing else changes.

## 0.179.0 - 2026-10-29

Allene `Ra`/`Sa` and odd-cumulene `E`/`Z` in the entry stereo descriptor.

- Requires `tckdb-schemas>=0.141.0`.
- Reads: `stereo_not_represented` on species-entry and structure-search records now lists `axial_small_ring` (a cyclic allene in a ring of eight or fewer) and
  `allene_dependent` (a centre or double bond that depends on an allene's sense) and `cumulene_tied_end` (a cumulated chain with a tied pair of stereo-bearing arms at one end). It no longer lists `axial` or `cumulene`: an open-chain allene or cumulene with
  a `?` is simply not settled yet.
- `stereo_descriptor` and `stereo_label` can hold `Ra` / `Sa`. `stereo_smiles` is `null` for any entry with an allene or cumulene element.
- A CHEMKIN export prints `STEREO_NOT_REPRESENTED=axial_small_ring|allene_dependent|cumulene_tied_end` in place of `axial|cumulene`.

## 0.178.0 - 2026-10-28

A network channel's kind is derived from its states.

- Requires `tckdb-schemas>=0.140.0`.
- One refusal code is published: `network_channel_kind_mismatch` (422).

## 0.177.0 - 2026-10-27

Stereo isomerisations, duplicate network states, stereo in exports.

- Requires `tckdb-schemas>=0.139.0`.
- Three refusal codes are published: `reaction_entry_null_reaction`, `network_state_duplicate_composition` and `network_state_duplicate_participant` (all 422).
- Reads: species-entry and structure-search records gain `stereo_not_represented` (`axial` / `cumulene`): the elements behind a `?` that no data can settle yet.
- Reaction participant rows (`reactants` / `products` on search, browse and `get_reaction_full`) are one per distinct entry per side, with `stoichiometry` the number of
  times that entry occurs (`H + H -> H2` lists the one H entry once, with 2). Summing `stoichiometry` over a side now gives the right count.
- `species_entry_label` is built from the descriptor and resolution (`? unresolved`, `E,? partial`); the review-queue subject chemistry carries
  `stereo_descriptor` and `stereo_resolution`.
- A CHEMKIN export now prints each entry's stereo (`STEREO=E`, `STEREO_RESOLUTION=partial`, ...) after the `SMILES=` token in its comments; a reader taking
  the first token after `SMILES=` is unaffected.

## 0.176.0 - 2026-10-27

A species entry's stereo is a descriptor; the species is the constitution.

- Requires `tckdb-schemas>=0.138.0`: `stereo_label` accepts descriptor tokens only (`R S r s E Z e z - ?`, one per stereo element). Free text such as `"trans"`
  is refused before the request is sent.
- Reads: the species-entry types gain `stereo_descriptor`, `stereo_resolution` and `stereo_smiles`; `stereo_label` is now the display text of the descriptor
  (null while nothing is resolved). Exact structure search takes `isomeric`.
- Two refusal codes are published (`species_stereo_contradiction`, `species_stereo_label_invalid`). Allenes and longer cumulenes are accepted with a `?`
  axis and the upload warning `species_entry_stereo_not_represented` (a different code from `species_entry_stereo_unresolved`: no further data would settle it).

## 0.175.0 - 2026-10-27

The README and docstrings describe the `curated` profile as it works.

- Documentation only; no behaviour change. `profile="curated"` applies the `approved` floor to the records a list, search, browse, select or export returns, and
  shows the evidence behind a returned record with its review badge. Only `rejected` and `deprecated` records are withheld. The typed-dict notes
  that said "not approved" now say "rejected or deprecated".

## 0.174.0 - 2026-10-27

Thermo and statmech selections say when the basin they were asked about was forwarded.

- `ThermoSelectionResponse` and `StatmechSelectionResponse` carry `forwarded_from_conformer_group_ref`: the conformer-group ref that was asked for when
  that group had been merged into another (the decision is made on the group that took its members, which is the one `request` echoes), otherwise `None`.
  Additive; nothing is removed.
- `search_conformers` takes `wide_basin` and `min_span_deg`: list every conformer group that is a wide basin (optimised members linked end to end but not
  all within tolerance of each other) in one query. They are filters, not a ranking; the order is unchanged.

## 0.173.0 - 2026-10-26

`MadeUnder` no longer carries `inputs_unchecked_reason`.

- **Behaviour change.** A curated read that asks for `check_inputs` now compares a stored assessment's inputs exactly as an exploratory one does,
  so `state` is `current` or `stale` (`stale_reason` `inputs_changed`) with `inputs_checked` true, the same under both profiles. The `curated_profile`
  reason had no other use, so the field and its `Literal` are removed from the `MadeUnder` typed dict. A reader that tested for it should drop the test.

## 0.172.0 - 2026-10-26

The thermo builders default the enthalpy declaration.

- **Behaviour change.** `Thermo.scalar`, `Thermo.nasa` and `Thermo.points` set `enthalpy_reference_kind="formation_298k"` when the argument is
  omitted and the record carries enthalpy content (an `h298_kj_mol`, a NASA fit, or points with `h_kj_mol` or `g_kj_mol`, as judged by
  `tckdb_schemas.enthalpy_reference`). That is formation enthalpy at 298.15 K plus the species' own increment from 298.15 K. The built payload carries the field.
- Only an omitted argument triggers the default. An explicit value is kept; an explicit `None` stays `None` (the builder refuses with
  `enthalpy_declaration_absent`, as before). A record with no enthalpy content gets no default. The server is unchanged and still refuses a deposit
  that carries enthalpies without the declaration.
- The `enthalpy_reference_kind` parameter of the three factories now tells "not passed" apart from an explicit `None` (its type hint widens accordingly); the bare `Thermo(...)` constructor is unchanged.

## 0.171.0 - 2026-10-26

Thermo and kinetics take the full provenance filter set, and a level of theory carries a method family and DFT rung.

- `get_species_thermo` and `get_reaction_kinetics` take `method`, `basis`, `software_version`, `workflow_tool`,
  `workflow_tool_version`, `method_family`, `dft_rung_min`, `dft_rung_max` and `scientific_origin` (`computed`, `experimental` or `estimated`, matched on the
  record itself); `search_thermo` and `search_kinetics` take the same. `search_statmech` takes `scientific_origin` too. `search_transition_states`, `search_levels_of_theory` and `browse_levels_of_theory` take
  `method_family`, `dft_rung_min` and `dft_rung_max`.
- **A behaviour change.** On thermo and kinetics, `level_of_theory_ref` / `level_of_theory_id`, `software` and the new provenance fields used to be matched
  independently: a record with a calculation at level X in software P and another at level Y in software Q matched level X with software Q. Now ONE source
  calculation has to match every supplied provenance field, as on every other route. A calculation the read profile hides never matches (under `curated`).
- `method_family` is one family or a list: `dft`, `wavefunction`, `composite`, `multireference`, `semiempirical`, `force_field`, `unclassified`.
  `dft_rung_min` / `dft_rung_max` bound the DFT rung, 1 (LDA) to 5 (double hybrid), and imply `method_family=dft`. These classify the method; they are not
  a measure of accuracy (the ladder covers DFT only), and nothing in TCKDB orders, ranks or selects by them.
- **Breaking, pre-release.** `search_reactions`, `search_thermo` and `search_kinetics` name their HTTP-verb argument `method_http` (as the other search
  methods do), not `method`. `search_thermo` and `search_kinetics` take `method` as the method-name filter. `search_species_calculations` takes
  `method_family`, `dft_rung_min` and `dft_rung_max`; `search_calculations` passes them through its `**filters`.
- A level-of-theory record gains `method_family`, `dft_rung` (`null` unless `dft`) and `method_classification` (`{name, version}` of the classification
  that produced them: `method_family_classification`, version 1).
- `SelectionFilters` gains `scientific_origin`, `method_family`, `dft_rung_min` and `dft_rung_max`. Thermo and kinetics select take the provenance fields
  too, with the one-calculation rule. Their manifest format moves to version 5; a manifest in format 4 is refused on replay.

## 0.170.0 - 2026-10-25

- Requires `tckdb-schemas>=0.137.0`: a statmech declaration's ensemble member states the convention of its relative energy
  (`relative_energy_convention`), required with `relative_energy_kj_mol`. The client carries declarations as the wire models, so
  nothing else changes.

## 0.169.0 - 2026-10-25

A kinetics record can state the bath gas it was obtained for.

- `Kinetics.modified_arrhenius` takes `pressure_context`, `pressure_bar` and `bath_gas`, a list of `(Species, mole_fraction)` pairs. The species join the upload's
  species list and are sent by bundle key. Nothing is inferred or defaulted; the builder refuses, with the server's codes, a bath gas at `high_p_limit`
  (`kinetics_bath_gas_at_high_pressure_limit`), fractions that do not sum to 1 (`kinetics_bath_gas_mole_fraction_sum`) and one species twice
  (`kinetics_bath_gas_duplicate_species`).
- The three codes join `RejectionCode`. A kinetics record read back carries `bath_gas` (`KineticsDetailRecord`), null when none was stated.
- Requires `tckdb-schemas>=0.136.0`.

## 0.168.0 - 2026-10-25

A calculation dependency that would close a cycle is refused with a coded 409.

- New rejection code `calculation_dependency_cycle` (`RejectionCode.CALCULATION_DEPENDENCY_CYCLE`). `context` carries
  `parent_calculation` and `child_calculation`, both public references. Nothing else about the client changes.

## 0.167.0 - 2026-10-25

Every list read can be walked by cursor, and every `iter_*` helper does.

- Each `search_*` / `browse_*` / `get_*` list method takes `cursor`, and the response carries `next_cursor` (`None` on the last page) and
  `watermark`. `pagination.mode` says whether a page was served by `offset` or by `cursor`.
- All `iter_*` helpers follow `next_cursor` (they used to count offsets, except the four analytics ones). A traversal over a corpus that is
  being written to no longer repeats or skips a record. Passing a non-zero `offset` to an `iter_*` helper still walks by offset, from there.
- `offset` is random access and is deterministic only for a static corpus; use it for "page N of M". The cursor pins a traversal to the
  records that existed when it began; it does not freeze review state. A cursor is bound to its endpoint, filters and read profile
  (`cursor_query_mismatch`), and cannot be combined with a non-zero `offset` (`cursor_offset_conflict`).
- The analytics request echo no longer carries `pagination_mode`; it is `pagination.mode`.

## 0.166.0 - 2026-10-24

A select call takes the caller's filters, and today's exclusions are named defaults the request can lift.

- `select_species_thermo`, `select_reaction_kinetics`, `select_network_kinetics`, `select_species_calculations`, `select_conformer_basins`,
  `select_transition_state_evidence` and their `get_*_selection_manifest` twins take `filters` and `eligibility`. `select_statmech_models`
  and `get_statmech_selection_manifest` send them as part of `request`. Each is sent only when given; the client invents neither.
- `filters` uses the matching search's vocabulary: thermo and kinetics `model_kind`, `level_of_theory_ref`, `software`; network and statmech
  `model_kind` plus `method`, `basis`, `software`, `software_version`, `workflow_tool`, `workflow_tool_version`; structure the six provenance
  fields. A filter the search does not offer is a 422, never ignored. A filter excludes on a fact and ranks nothing.
- `eligibility` lifts named defaults: `include_rejected`, `include_deprecated` (every route), `include_hard_failed_evidence` (thermo,
  kinetics), `include_confirmed_findings` (thermo, kinetics, statmech, structure). A rejected calculation quality is lifted by listing `rejected`
  in `permitted_quality`. The read profile's review floor is not a default: `curated` cannot be overridden.
- Every answer gains `filters` (the normalised filters and how many candidates they removed), `eligibility` (each default: `name`, `applied`,
  `source` of `default`, `request` or `read_profile`, `excluded`, `admitted_by_override`) and `funnel` (`considered`, `removed_by_filters`,
  `removed_by_eligibility`, `remaining`). Each candidate or unit gains `blocked_by` and `passed_only_by_override`. The network answer gains `solves`.
- `funnel` adds up: `removed_by_filters + removed_by_floor + removed_by_eligibility + remaining` is `considered`, each candidate counted once (the
  per-default `excluded` counts can overlap). `removed_by_floor` is the caller's own `min_review_status`. `filters.applied` lists a narrower
  `permitted_quality`, `member_refs` and a `model_revisions` population too, and `filters.note` says so when the filters removed everything.
  A determination with no conformer observation reports `review_status: null` (its species entry's status is not copied onto it), and a
  basin hides with a conformer group below the profile.
- A species or reaction entry is a scoping parent: its own review status no longer excludes a statmech candidate, a calculation or a conformer
  basin. A transition-state entry still gates its evidence and statmech candidates.
- Recorded decisions now carry the filters and eligibility settings, so replay reproduces them. Manifest formats move to version 3
  (`thermo`, `kinetics`, `network`, `statmech`, `structure`, relative conformer energies); a manifest in format 2 is refused on replay.
- New TypedDicts: `SelectionFilters`, `SelectionEligibilityIn`, `EligibilityDefaultEcho`, `SelectionFunnel`, `SelectionFilterAnswer`.

- `PublicAssessmentSummary.deterministic_trust` is now the typed `DeterministicTrustSummary` (it was a plain `JSONDict`), and both it and
  `ReproducibilityAssessmentSummary` gain `made_under` (new `MadeUnder` type): the rubric an assessment was made under, the version it was made under, the
  current version, `state` (`current`, `stale`, `unassessed`, `inputs_unchecked`), `stale_reason` and `inputs_checked`. `ReproducibilityAssessmentSummary.state`
  takes `inputs_unchecked` too: a list or search read compares the rubric version only and never says `current`. Version 0 means stamped before the 2026-10
  versioning reset. Additive.
- `get_species_thermo` and `get_reaction_kinetics` take `check_inputs` (with `include=assessments`, at most 10 records): compare each stored assessment's
  inputs with today's. Requires `tckdb-schemas>=0.134.0`. `RejectionCode` gains `assessment_input_check_limit`, `check_inputs_needs_assessments` and `check_inputs_not_supported`. `MadeUnder` gains `inputs_unchecked_reason` (`curated_profile`).

## 0.164.0 - 2026-10-24

- The deprecated `GET /species-entries/{id}/conformer-observations/lowest-sp` route is removed from the server (it was a silent pick and named records the profile hides); the parity table drops it. Use `relative_conformer_energies`.

## 0.163.0 - 2026-10-24

- `RejectionCode` gains `lowest_energy_across_levels` (the `/lookup` refusal above).
- `get_calculation_hessian` takes `profile`: the legacy entity reads now honour the read profile like the scientific reads.
- Requires `tckdb-schemas>=0.133.0`.

## 0.162.0 - 2026-10-23

No read and no export picks a record for you. Browse reads list every match in display order; "give me one" is the `select_*` methods.

- `collapse` is gone from every read method (`search_species`, `browse_species`, `search_reactions`, `browse_reactions`, `get_reaction_kinetics`,
  `get_species_thermo`, `search_thermo`, `search_kinetics`, `search_species_calculations`, and the other searches that took it). The server refuses
  `collapse` and `selection_policy` with 422 `browse_parameter_removed`, which names the select endpoint to use.
- On `get_species_thermo`, `search_thermo`, `get_reaction_kinetics` and `search_kinetics`, `temperature_min` / `temperature_max` are now
  `coverage_temperature_min_k` / `coverage_temperature_max_k`: they never filtered, they only set the window each record's `temperature_coverage`
  is computed against. The old names get 422 `parameter_renamed`. `pressure_bar` on the kinetics reads is unchanged (it does filter).
- A thermo and a kinetics record carry `created_at` (deposition time), the second key of the display order. `OrderEcho` gains `requested_by`
  (`"ranking=lowest_energy"`, `"mode=substructure"`; `None` for the default order). The statmech and transport `effective_order`,
  `selection_policy` and `selection_policy_applied` echoes are gone.
- `pagination.post_collapse_total` is gone (the server no longer sends it and the `Pagination` type drops it); `iter_paginated_records` no longer
  reads `collapse` and follows `pagination.total`.
- `export_ndjson` and `export_chemkin` no longer take `selection_policy` (the server refuses it). `export_chemkin` takes `thermo_refs`,
  `transport_refs` and `kinetics_refs`: Chemkin holds one record per species or reaction and the server never picks, so name the record where a
  species or reaction has several candidates, or the call fails with 422 `export_selection_ambiguous` (which lists every ambiguous subject).
- The ML species export's record carries `thermos`, `frequency_results` and `hessians` (lists); the ML reactions record carries
  `transition_states`, `barriers` and `barriers_unavailable` in place of `transition_state` / `barrier`. Format `tckdb.ml` version 2.
- Requires `tckdb-schemas>=0.132.0`.
- `RejectionCode` gains `browse_parameter_removed`, `parameter_renamed`, `export_selection_ambiguous` and `export_ref_unmatched`.

## 0.161.0 - 2026-10-22

The method-preference rules are gone from the selection endpoints, and the browse order is named in every list response.

- `select_species_thermo`, `select_reaction_kinetics` and `select_network_kinetics`: `policy` is `default` (the server default), `most_reviewed` or
  `latest`. `method_preferred` is retired (the server refuses it). Every policy is an administrative display order, never a method claim.
- The selection response types lose `policy.rules[]`, `relations`, `rule_matches` and `pair_checks`; the outcome tokens lose `policy_preferred` and
  `policy_conflict`, and a pick's `basis` is `sole_eligible_candidate` or `administrative_first`.
- `select_network_kinetics` no longer takes `objective`, `reference_model_ref` or `reference_outputs`.
- The structure selection methods no longer take `apply_rules`, `objective` or `reference_model`; `StructureSelectionOutcomeToken` has 11 values.
  `protocol_coverage` now lists the protocols that cover every requested member, in display order.
- `StatmechSelectionRequest` loses `comparison_objective` and `reference_model_ref`; `StatmechSelectionResponse` loses `edges`, `conflicts`,
  `undecided` and `protocol` and gains `administrative_order` and `administrative_key`; `StatmechSelectionSelection` loses `scientific_ref`;
  the outcome token loses `policy_preferred`, `policy_conflict` and `unresolved_comparability`.
- `request.sort` on every browse and list response is a structured `OrderEcho` (`kind: "display_order"`, `keys`, `statement`), not a string; its keys
  carry a direction and a meaning (`created_at` is deposition time). Statmech's `effective_order` has the same shape. `OrderEcho` and
  `OrderKeyEcho` are exported.
- Decision manifests returned by the selection routes are format version 2; the shape that held rules and edges is refused on replay.

## 0.160.0 - 2026-10-21

Follows `tckdb-schemas` 0.131.0 (review fixes to the versioning change). The floor is raised to `tckdb-schemas>=0.131.0`: the client now speaks the
`ParserStamp` / `{name, version}` wire that older schemas packages do not have, and the old floor (`>=0.116.0`) let a resolver pick one of them.

- The selection manifests the client returns (`RelativeConformerEnergyManifest`, `RelativeConformerEnergyCompareManifest`, and the engines' manifests,
  which the client passes through untouched) open with a root `format` block, `{"name": ..., "version": ...}`, in place of
  `manifest_format_version` (and, for the relative-energy manifests, the separate `manifest_format` name string). A manifest's
  `assessment_semantics` block gains a `name`, and its `source_findings` is a `{name, version}` pair instead of a bare integer.
- `tckdb-qcschema` 0.9.1: its floors are now `tckdb-client>=0.160.0` and `tckdb-schemas>=0.131.0` (they were unpinned).

## 0.159.0 - 2026-10-20

Follows `tckdb-schemas` 0.130.0 (a name and an integer version everywhere, every TCKDB-owned version reset to 1).

- The replay sidecar's `bundle_format_version` is the integer `1` (it was the string `"0"`); `DEFAULT_FORMAT_VERSIONS` is `(1,)`. A sidecar written by an
  older client holds `"0"` and is marked failed with `unsupported bundle_format_version`; re-export the bundle.
- `ReproducibilityAssessmentSummary.rubric_version` is `int | None` (was `str | None`).
- `ExecutionEnvironmentManifestRecord` carries `schema_name` and an integer `schema_version`.
- `StatmechSelectionRequest`-shaped records carry `contract_version: 1` (was `"statmech-selection-v1"`).

## 0.158.0 - 2026-10-20

`RejectionCode` gains one member, `unknown_manifest_schema` (409), for a release manifest whose stored format tag this server cannot
render. `tckdb-schemas` is 0.128.0 (the same code in the shipped contract).

## 0.157.0 - 2026-10-19

The two curator routes for structure-evidence findings (`POST` and `GET /api/v1/curation/structure-evidence-findings`) are registered in
the parity matrix as curation workflow, like the other curator routes: no typed method, reachable through the raw request helpers.
`RejectionCode` gains twelve members, all prefixed `structure_finding_`, for the refusals those routes can return.
`tckdb-schemas` is unchanged.

## 0.156.0 - 2026-10-18

`NetworkSolveRecord.network` and `NetworkKineticsRecord.network` are `JSONDict | None`: under `profile="curated"` a visible
network solve (or fit) whose network is not approved comes back with `network` null instead of naming the network (the key is
always present). Code that indexes `record["network"]["network_ref"]` under a type checker now needs a `None` check; the default
profile never returns `None`. No method changed, and `tckdb-schemas` is unchanged.

## 0.155.0 - 2026-10-18

`TransitionStateEntryRecord.transition_state` is `JSONDict | None`: under `profile="curated"` a visible transition-state entry whose
transition state is not approved comes back with `transition_state` null instead of naming the owner (the key is always present).
Code that indexes `record["transition_state"]["transition_state_ref"]` under a type checker now needs a `None` check; the default
profile never returns `None`. Also under `profile="curated"`, a kinetics record's `determination`, `tunneling_application` and
`provenance["irc"]` are `None` when the transition-state entry, network channel or calculation they name is not approved
(documented in the type's comment). No method changed, and `tckdb-schemas` is unchanged.

## 0.154.0 - 2026-10-18

Four typed methods for the relative conformer energy reads: `relative_conformer_energies`, `get_relative_conformer_energy_manifest`,
`compare_relative_conformer_energies` and `get_relative_conformer_energy_comparison_manifest` (the four `.../conformers/relative-energies`
routes, previously raw-only). The scientific choices are required keyword arguments with no default: the reference conformer,
`energy_kind`, `certificate` and the level (exactly one of `level_of_theory_ref` and `composite_scheme_ref`, else `ValueError` before any
request); the comparison also requires `candidate`, `reference` and `pairing`. Optional fields left unset are not sent. The manifest methods
return the server's JSON unchanged, for replay. New types: `RelativeConformerEnergyResponse`, `RelativeConformerEnergyManifest`,
`RelativeConformerEnergyCompareResponse`, `RelativeConformerEnergyCompareManifest`, `RelativeEnergyMember`, `RelativeEnergyComparePair`,
`RelativeEnergyCompareClaims`, `RelativeEnergyPairing`. No new dependency.

## 0.153.0 - 2026-10-18

`RejectionCode` gains `relative_conformer_energy_compare_identical_protocols` (`tckdb-schemas` 0.125.0): the code of the new server read
`POST /scientific/species-entries/{ref}/conformers/relative-energies/compare` (a descriptive comparison of two stored protocols). No
method changed; a client method for the route is a separate release.

## 0.152.0 - 2026-10-17

`ConformerObservationRecord.conformer_group` is `JSONDict | None`: under `profile="curated"` a visible observation whose conformer
group is not approved comes back with `conformer_group` null instead of naming the group. Code that indexes
`record["conformer_group"]` under a type checker now needs a `None` check; the default profile never returns `None`. Also under
`profile="curated"`, `StatmechRecord.species` and `StatmechRecord.transition_state` are both `None` when the record's subject is a
transition-state entry that is not approved (documented in the type's comment). No method changed, and `tckdb-schemas` is unchanged.

## 0.151.0 - 2026-10-17

`RejectionCode` gains `relative_conformer_energy_unsupported`, `relative_conformer_energy_population_too_large` and
`relative_conformer_energy_scope_owner_mismatch` (`tckdb-schemas` 0.124.0): the codes of the new server read
`POST /scientific/species-entries/{ref}/conformers/relative-energies` (relative conformer energies against a named reference
conformer). No method changed; a client method for the route is a separate release.

## 0.149.0 - 2026-10-13

`RejectionCode` gains `superseded_record_not_approvable` (`tckdb-schemas` 0.123.0): a curator re-approving a record that a correction
has replaced is refused with 409 on `PATCH /record-reviews/{type}/{id}`. Submission approval does not return it (it leaves a replaced
member deprecated). No method changed.

## 0.147.0 - 2026-10-12

`search_statmech` (and `iter_statmech`) take `transition_state_entry_ref` and `declared_conformer_group_ref`. The server now
applies the first (it used to ignore it); the second matches only records whose own declaration is that basin. In the typed
`StatmechRecord`, `species` is optional (`None` on a transition-state-owned record), and `transition_state`, `supersession` and
`levels` are added. Code that indexes `record["species"]` under a type checker now needs a `None` check, because
transition-state-owned records always sent `null`. No other method changed.

## 0.146.0 - 2026-10-12

`RejectionCode` gains `calculation_geometry_conformer_mismatch`, `calculation_input_geometry_mismatch`,
`transition_state_calculation_conformer_key` and `transition_state_calculation_species_geometry` (`tckdb-schemas` 0.121.0): a
calculation whose conformer and geometry keys, or geometry and explicit inputs, disagree is now refused. No method changed.

## 0.145.0 - 2026-10-11

Statmech selection: `select_statmech_models` and `get_statmech_selection_manifest`, with typed `StatmechSelectionRequest` and
`StatmechSelectionResponse`. The client sends the request as given, refuses an integer id, a ref of the wrong kind and any
bound, page, sort or rule before a request is made, never chooses a candidate, and returns the server's answer untouched
(`tckdb-schemas` 0.120.0). `RejectionCode` gains `statmech_selection_scope_owner_mismatch`. Each candidate's `advisory` and the response `notices` disclose
`imported_parameters_not_revalidated:<role>` and `source_literature_unidentified:<role>`.

## 0.144.0 - 2026-10-11

`RejectionCode` gains `scf_stability_source_cycle`, `scf_stability_source_conformer_unanchored` and
`ts_energy_ordering_source_type_mismatch` (`tckdb-schemas` 0.119.0). No method changed.

## 0.142.0 - 2026-10-11

Breaking: artifact uploads take the calculation's `calc_` ref only. `upload_artifact(calculation_ref, ...)` raises
`ValueError` for anything that is not a `calc_` ref (an integer included), and `upload_artifacts` checks every plan item
for a `calculation_ref` before sending any request. The integer fallback is gone, along with the server's integer path
form; the server's minimum supported `tckdb-client` is now 0.97.0, the first release that addresses a calculation by its
ref. The client never called `POST /submissions/{submission_ref}/rights-attestations`, which now takes the `sub_` ref
only. Requires `tckdb-schemas` 0.116.0.

Retry caveat, narrowed: idempotency keys are scoped by URL path, so a lost-response retry sent through a different path
form is not a replay. An upload committed by 0.96 through the integer path before this change can still be retried with
the same key on the same integer path until its receipt expires (it replays, `Idempotency-Replayed: true`); a new key on
the integer path is refused (422 `invalid_handle`) and a client below 0.97.0 gets 426.

## 0.141.0 - 2026-10-11

`RejectionCode` gains `statmech_selection_bound_exceeded`, `statmech_selection_unsupported` and `unknown_statmech_candidate_ref` (`tckdb-schemas` 0.114.0).
No method changed; nothing in the server serves them yet.

## 0.140.0 - 2026-10-11

`RejectionCode` gains `statmech_model_declaration_invalid`, `statmech_model_declaration_version_unsupported`,
`statmech_model_declaration_mismatch` and `unknown_structure_determination_ref` (`tckdb-schemas` 0.113.0). No method changed:
the statmech blocks the client builds pass a `model_declaration` through untouched.

## 0.139.0 - 2026-10-06

Structure selection: `select_species_calculations`, `select_conformer_basins`, `select_transition_state_evidence` and
their `get_..._selection_manifest` siblings, with typed requests and `StructureSelectionResponse`. The client invents no default
of the question, sends `quantity=None` as JSON null only (evidence-only qualification), refuses an integer id, a ref of the wrong
kind and any bound, page, sort or rule before a request is made, and returns the server's answer untouched.

## 0.138.0 - 2026-10-05

`RejectionCode` gains `structure_selection_manifest_too_large` (`tckdb-schemas` 0.107.0). No method changed; nothing in the
server serves it yet.

## 0.137.0 - 2026-10-05

`RejectionCode` gains `structure_selection_population_too_large`, `structure_selection_evidence_too_large`,
`structure_selection_traversal_too_deep`, `structure_selection_unsupported` and `unknown_structure_member_ref` (`tckdb-schemas` 0.106.0).
No method changed; nothing in the server serves them yet.

## 0.136.0 - 2026-10-05

`Calculation.opt/freq/sp(..., actual_protocol_declaration=...)` carries a calculation's declared actual protocol
(electronic state and root, spin and relativistic treatment, core potential, core correlation, material numerical
approximations, included corrections) to both bundle wires (`tckdb-schemas` 0.105.0). It is validated against the shared
model when the builder is made; left out it is not sent, which the server reads as "not stated", never as a standard
recipe or gas phase. `RejectionCode` gains `structure_declaration_invalid`, `structure_declaration_version_unsupported`,
`structure_determination_invalid` and `structure_determination_mismatch`.

## 0.135.0 - 2026-10-04

`export_selected_network_kinetics(network_ref, *, manifest, node_ref, representation_refs, format=None,
allow_administrative_choice=None, energy_units=None, naming_policy=None, profile=None)` posts to
`/scientific/networks/{ref}/kinetics/export-selected` and serialises one network selection you saved with
`get_network_kinetics_selection_manifest`. The server replays the manifest, re-checks it against its own content under
one snapshot and refuses a stale, forged or incomplete one with a structured 422 (`network_export_manifest_invalid`,
`network_export_manifest_stale`, `network_export_choice_not_allowed`, `network_export_representation_choice_invalid`,
`network_export_unsupported_form`, now in `RejectionCode`). `allow_administrative_choice` is false on the server unless
you pass true. It takes a public `net_` ref only (an integer id is refused before any request); `None` options are
dropped, never sent as null. `include_reported` (CHEMKIN only) writes a solve of kind `reported` with its literature annotated. New typed shapes `NetworkSelectedKineticsExportRequest` and `NetworkSelectedKineticsExport`.

## 0.134.0 - 2026-10-04

Method-aware selection among a network's stored pressure-dependent solves, for one stated gas-phase question
(`tckdb-schemas` 0.103.0 only lists the two new read-only routes in the contract). Read-only; the network reads are unchanged.

- `select_network_kinetics(network_ref, *, coefficient_basis, temperature_min_k, temperature_max_k, pressure_min_bar,
  pressure_max_bar, bath, partition, scope=None, channel_key=None, observable=None, outputs=None, ...,
  profile=None)` posts to `/scientific/networks/{ref}/kinetics/select`. It takes a public `net_` ref only (an
  integer id is refused before any request), and `channel_key` is a body field, never part of the path. The question
  is required and never defaulted; optional fields that are `None` are dropped, never sent as JSON null.
- `get_network_kinetics_selection_manifest(...)` returns the replayable decision manifest of the same request
  (`/kinetics/select/manifest`), a new snapshot of the current data and not a retrieval of an earlier selection.
- New typed shapes: `NetworkSelectionRequest`, `NetworkSelectionBathIn`, `NetworkSelectionPartitionIn`,
  `NetworkSelectionBoundaryIn`, `NetworkSelectionRegimeIn`, `NetworkSelectionOutputIn`, `NetworkSelectionResponse`,
  `NetworkSelectionPick`, `NetworkSelectionMember`, `NetworkSelectionDisclosures` and `NetworkSelectionOutcomeToken`.
- A population over a server bound, including more than 200 required outputs, is a 422
  `network_selection_population_too_large`; the client never caps or pages it itself.

## 0.133.0 - 2026-10-04

`RejectionCode` gains `network_selection_population_too_large` and `network_selection_snapshot_too_large`, regenerated from the server's catalogue; nothing else changes. The selection service they belong to is not routed yet.

## 0.132.0 - 2026-10-04

`RejectionCode` gains `network_declaration_invalid`, `network_declaration_version_unsupported` and `unknown_network_solve_ref`, regenerated from the server's catalogue; nothing else changes. The server accepts optional network solve declarations and fit determinations on `POST /uploads/networks/pdep` (`tckdb-schemas` 0.101.0); the client has no network upload builder.

Method-aware selection among a reaction entry's stored rate coefficients, for one stated gas-phase question
(`tckdb-schemas` is unchanged; the producer contract is unchanged). Read-only; browsing (`get_reaction_kinetics`) is
unchanged.

- `select_reaction_kinetics(reaction_entry_ref, *, direction, target, coefficient_basis, temperature_min_k,
  temperature_max_k, pressure, collider=None, policy=None, mode=None, min_review_status=None, phase=None,
  profile=None)` posts to `/scientific/reaction-entries/{ref}/kinetics/select`. It takes a public `rxe_` ref only
  (an integer id is refused before any request). The question is required and never defaulted; the optional fields
  are sent only when you supply them.
- `get_reaction_kinetics_selection_manifest(...)` returns the replayable decision manifest of the same request
  (`/kinetics/select/manifest`), a new snapshot of the current data and not a retrieval of an earlier selection.
- New typed shapes: `KineticsSelectionRequest`, `KineticsSelectionTargetIn`, `KineticsSelectionPressureIn`,
  `KineticsSelectionColliderIn`, `KineticsSelectionResponse`, `KineticsSelectionPick`, `KineticsSelectionCandidate`,
  `KineticsSelectionDisclosures` and the `KineticsSelectionOutcomeToken` vocabulary (`policy_preferred`,
  `incomparable_alternatives`, `sole_eligible_candidate`, `no_applicable_candidate`, `policy_conflict`). A
  population over the server's cap of 500 visible records is a 422 (`kinetics_selection_population_too_large`); the
  client never caps or pages it itself.
- Every rule in this server release is inactive, so `method_preferred` ranks nothing yet: expect
  `incomparable_alternatives` or `sole_eligible_candidate`, with the administrative order and the reasons.

## 0.130.0 - 2026-10-04

`RejectionCode` gains `kinetics_energy_level_contradiction`, regenerated from the server's catalogue; nothing else changes.

## 0.129.0 - 2026-10-04

`RejectionCode` gains `kinetics_selection_population_too_large`, regenerated from the server's catalogue; nothing
else changes. The server-side selection service it belongs to is not routed yet.

## 0.128.0 - 2026-10-04

`Kinetics.modified_arrhenius` can state a fit's `direction`, `determination`, `applicability` and `protocol`
(`tckdb-schemas` 0.96.0), optional attributed claims checked here by the rule the server applies and never
defaulted. A protocol's supporting calculations are given as `protocol_calculations`, `(purpose, Calculation)`
pairs the assembler names by bundle key. A fit that declares nothing emits the payload it always did.
`KineticsDetailRecord` gains `determination`, `applicability`, `protocol` and `declaration_unreadable`.
`RejectionCode` gains the kinetics declaration codes, regenerated from the server's catalogue.

## 0.127.0 - 2026-10-04

Adds the `RejectionCode.NETWORK_STATE_ENERGY_SUM_MISMATCH` member (`tckdb-schemas` 0.95.0): the
network-PDep upload now refuses a state energy that contradicts the sum of the energies stored for the
per-participant source calculations it cites. Nothing in the client's code changes.

## 0.126.0 - 2026-10-03

Method-aware selection of a species entry's thermo record for the gas-phase formation enthalpy at
298.15 K (`tckdb-schemas` 0.90.0 carries the matching producer-contract note). Read-only; browsing
(`get_species_thermo`) is unchanged.

- `select_species_thermo(species_entry_ref, *, target, policy=None, result_mode=None,
  min_review_status=None, temperature_k=None, phase=None, profile=None)` posts to
  `/scientific/species-entries/{ref}/thermo/select`. It takes a public `spe_` ref only (an integer id is
  refused before any request) and sends only the fields you supply.
- `get_species_thermo_selection_manifest(...)` returns the replayable decision manifest of the same
  request (`/thermo/select/manifest`).
- New typed shapes: `ThermoSelectionRequest`, `ThermoSelectionTargetIn`, `ThermoSelectionResponse`,
  `ThermoSelectionPick`, `ThermoSelectionCandidate`, `ThermoSelectionDisclosures` and the
  `ThermoSelectionOutcomeToken` vocabulary (`policy_preferred`, `incomparable_alternatives`,
  `sole_eligible_candidate`, `no_applicable_candidate`, `policy_conflict`). A population over the server's cap of 500 visible records is a 422 (`thermo_selection_population_too_large`).
- `RejectionCode` gains `thermo_selection_condition_conflict` and `thermo_selection_population_too_large`, regenerated from the server's catalogue.

## 0.125.0 - 2026-10-03

Adds the `RejectionCode.GEOMETRY_ISOTOPE_SYMBOL_CONFLICT` member (`tckdb-schemas` 0.89.0). A
`D`/`T` element spelling now means deuterium/tritium: an `isotopes` entry that contradicts the spelling
(`D` with mass 3 or 1, `T` with mass 2) is refused with this code. **A `D`/`T`-spelled geometry on a
protium species, previously accepted, is now refused** with the existing
`species_geometry_isotope_mismatch`; label the species (`[2H]O[2H]`) or spell the atom `H` with
`isotopes`. Nothing in the client's code changes.

## 0.122.0 - 2026-10-03

Adds the `RejectionCode.CALCULATION_GEOMETRY_ISOTOPE_MISMATCH` member (`tckdb-schemas` 0.78.0): an
upload is refused when a geometry linked to a calculation carries different isotope substitutions than
the species (or, for a transition state, the reaction's reactants) the calculation is filed under.
Nothing in the client's code changes.

## 0.121.0 - 2026-10-03

Thermo builders can state what a record's values describe and how they were produced
(`tckdb-schemas` 0.85.0). Both are optional attributed claims; leave them out and the payload is
byte-for-byte what it was.

- `Thermo.scalar` / `Thermo.nasa` / `Thermo.points` accept `thermodynamic_target`
  (`"equilibrium_ensemble"` or `"single_conformer"`), `protocol` (a `ThermoProtocolDeclaration` or the
  equivalent dict, without its supporting calculations) and `protocol_calculations` (the
  `Calculation` builders the protocol rests on, named by bundle key at assembly).
- A `single_conformer` target names the species' own conformer: `ComputedSpeciesUpload` and
  `ComputedReactionUpload` resolve it to the conformer key they mint, and refuse it
  (`TCKDBBuilderValidationError`) when the species has no conformer in the upload. The reaction
  block's `thermo` keeps its place in the species block either way.
- The builder runs the shared `thermo_declaration_error` rule before any request, so a
  self-contradicting target, an unknown protocol field or an unsupported protocol version is refused
  locally with the server's code in the message (`thermo_target_group_required`,
  `thermo_protocol_version_unsupported`, ...).
- `RejectionCode` gains the codes above, regenerated from the server's catalogue:
  `thermo_target_group_required`, `thermo_target_group_not_allowed`,
  `thermo_target_group_owner_mismatch`, `thermo_declaration_invalid`,
  `thermo_protocol_version_unsupported`, `thermo_protocol_calculation_owner_mismatch`.
- Thermo reads gain `thermodynamic_target` (`kind`, `conformer_group_ref`) and `protocol`, both `null`
  on a record that declared nothing. `ThermoDetailRecord` types them.
- `tckdb-schemas>=0.85.0` is now required.
- `tckdb-schemas>=0.77.0` is now required.

## 0.117.0 - 2026-10-03

Adds the `RejectionCode.TS_ENERGY_ORDERING_STATED_ENERGY_MISMATCH` member (`tckdb-schemas` 0.81.0):
a transition-state `energy_ordering` energy that contradicts the energy TCKDB stores for the calculation
it cites is refused. An `e0` energy built with a scaled zero-point energy states the new optional
`zpe_scale_factor` (same release). Nothing in the client's code changes.

## 0.116.0 - 2026-10-03

Adds the `RejectionCode.NETWORK_ENERGY_SOURCE_SUBJECT_MISMATCH` member (`tckdb-schemas` 0.79.0):
the network-PDep upload now refuses a state energy, barrier or `well_energy` / `barrier_energy` source
link whose cited calculation belongs to another subject than the one the energy is stated for (a
species outside the state, another transition state, or a species calculation for a barrier). Nothing
in the client's code changes.

## 0.113.0 - 2026-10-03

Adds the `RejectionCode.NETWORK_ENERGY_SOURCE_TYPE_MISMATCH` member (`tckdb-schemas` 0.76.0): the
network-PDep upload now refuses a state energy, barrier energy or `well_energy` / `barrier_energy` source
link whose cited calculation is of a type that carries no such energy (an IRC, scan, path search or
conformer search; a `freq` for an `electronic_only` energy). Nothing in the client's code changes.

## 0.112.0 - 2026-10-03

A polyatomic species whose only calculation is a single point that declares no geometry is told what
is actually wrong again. `ComputedSpeciesUpload` and `ComputedReactionUpload` now raise
"primary_calculation.type must be 'opt', got 'sp'; the bundle endpoint anchors each conformer on an
opt" (species) and "must contain at least one opt calculation" (reaction), as they did before the
one-atom `sp` primary was accepted, instead of "must declare output_geometry or input_geometry".
Both messages now also say that a single atom may anchor on its `sp` when that `sp` declares the
atom's geometry. Builders raise `TCKDBBuilderValidationError`, which carries no code, so no code
changes. A calculation that does declare a geometry is judged exactly as before, and an `opt`
primary without a geometry still gets the geometry message.

## 0.111.0 - 2026-10-03

Reads gain the composite annotations (`tckdb-schemas` 0.73.0).
The client's read methods return the server's JSON as dictionaries, so nothing in the client's code
changes; this release records which keys a caller may now find, all additions:

- `levels` on a thermo, statmech or kinetics record gains `notation` (for example
  `CCSD(T)-F12/cc-pVTZ-F12//wB97X-D/def2-TZVP`, or `CBS-QB3`; `null` when the energy or geometry level
  is absent), `composite_energy_verification` (`state`: `recomputed`, `recompute_mismatch`,
  `log_reconciled`, `program_reported` or `unverifiable`, with an optional `reason`,
  `difference_hartree` and `tolerance_hartree`; `null` unless the energy comes from a composite) and
  `legacy_composite_shape` (`null` unless the record was deposited the way it was before the
  `composite` calculation type existed).
- A calculation record gains `composite_energy_verification` and `legacy_composite_shape`.
- A level-of-theory summary gains `aux_basis`, `cabs_basis` and `solvent_model` (`null` when not stated), and `notation` writes every stated part of each level: `method/basis (aux=..., cabs=..., disp=..., solvent=model:name, spin=..., core=...)`, so levels that differ only in dispersion, solvent model, spin or core treatment read differently.
- The ML-dataset export's level-of-theory `label` is written by the same renderer, so its text changes for a level that states a spin treatment, a core treatment or an auxiliary or CABS basis (it already wrote dispersion and solvent). `lot_hash` stays the key; the label is not.
- A level-of-theory summary's `composite_scheme` gains `geometry_level_of_theory_ref`.
- `GET /scientific/composite-schemes/{ref}`: each term gains `linearity`, each term input a
  `coefficient`, and the record `linear_in_energies`.
- `GET /levels-of-theory` returns `core_treatment` and `spin_treatment` and accepts a `core_treatment`
  filter, as do the scientific level-of-theory search and browse reads; the ML-dataset level-of-theory
  block carries `core_treatment`.

## 0.110.0 - 2026-10-02

`RejectionCode` gains the codes of user-built composite schemes, regenerated from
the server's catalogue (`tckdb-schemas` 0.72.0):
`calculation_software_release_required`, `composite_assembled_cannot_be_primary`,
`composite_input_duplicate`,
`composite_input_edge_is_derived`, `composite_input_geometry_mismatch`,
`composite_input_level_mismatch`, `composite_input_missing`,
`composite_input_owner_mismatch`, `composite_input_reference_invalid`,
`composite_input_slot_unknown`, `composite_input_type_invalid`,
`composite_inputs_require_assembled`, `composite_scheme_malformed`,
`composite_scheme_named_method_not_sendable`, `composite_scheme_nested`,
`composite_total_mismatch`, `composite_total_required`,
`level_of_theory_method_with_composite_scheme`,
`level_of_theory_requires_method_or_composite_scheme` and `sp_energy_component_derived`. They are the refusals of
the new `composite_scheme` level of theory and the assembled composite, whose
payload shapes ship in `tckdb-schemas`. Nothing else in the client changes: the
typed builders still build only `opt`, `freq` and `sp` calculations, and a
composite calculation is sent as a payload.

## 0.109.0 - 2026-10-01

`RejectionCode` gains ten codes, regenerated from the server's catalogue
(`tckdb-schemas` 0.70.0): `composite_assembled_not_accepted`,
`composite_e0_inconsistent`, `composite_level_not_scheme_bound`,
`composite_program_run_requires_software`,
`composite_result_requires_composite_type`, `composite_term_position_unknown`,
`composite_terms_do_not_sum`, `composite_type_requires_composite_result`,
`statmech_energy_sp_and_composite_linked` and
`thermo_energy_sp_and_composite_linked`. They are the refusals of the new
`composite` calculation type, whose payload shape ships in `tckdb-schemas`. A
conformer primary of type `composite` now passes the builders' primary-type
check (the rule is `tckdb-schemas`'). The typed builders still build only
`opt`, `freq` and `sp` calculations; send a composite calculation as a payload.
Nothing else in the client changes.

## 0.108.0 - 2026-10-01

`RejectionCode` gains `sp_energy_component_not_on_sp`,
`sp_energy_components_require_energy`, `sp_energy_component_duplicate`, `sp_energy_component_total_mismatch` and
`sp_energy_components_do_not_sum`, regenerated from the server's catalogue
(`tckdb-schemas` 0.69.0). They are the refusals for the new
`sp_energy_components[]` field on single points. Reads of a level of theory now carry
`core_treatment` (`frozen_core`, `all_electron` or `null`) and a single point's
result carries `energy_components`; both arrive in the existing JSON shapes. The
client's request builders are unchanged.

## 0.107.0 - 2026-10-01

`Client.get_composite_scheme(ref)` reads `GET /scientific/composite-schemes/{ref}`
(`tckdb-schemas` 0.68.0): the recipe behind a composite level of
theory such as CBS-QB3, with its internal levels, terms and the levels of theory
bound to it. A level of theory's own summary now carries `composite_scheme`
(`composite_scheme_ref`, `kind`, `name`, or `null` for an ordinary level); pass
that ref here. New typed shapes `CompositeSchemeRecord` and
`CompositeSchemeDetailResponse`. Nothing else in the client changes.

## 0.106.0 - 2026-10-01

Docs and help text only: README, `examples/query_cookbook.py` and
`examples/scientific_reads.py` now say that `temperature_min` / `temperature_max`
on the thermo and kinetics reads only fill each record's coverage field (they are
not filters) and that the top record is chosen by review status, then newest. No
API change.

## 0.105.0 - 2026-10-01

Docstring-only: the thermo search recipe in `examples/query_cookbook.py` now
describes the server's thermo order (review status, then newest). No API change.

## 0.104.0 - 2026-10-01

`RejectionCode` gains `level_of_theory_method_is_compound`, regenerated from the
server's catalogue (`tckdb-schemas` 0.67.0). A level of theory whose
`method` contains `//` (`"x//y"`, an energy level and a geometry level written as
one name) is now refused: send the single-point and the optimization levels as
separate calculations, each with its own level of theory. Nothing else in the
client changes.

## 0.103.0 - 2026-10-01

`RejectionCode` gains `energy_correction_scheme_frequency_level_not_applicable`
and `energy_correction_scheme_frequency_level_without_energy_level`, the two
refusals for `EnergyCorrectionSchemeRef.frequency_level_of_theory`
(`tckdb-schemas` 0.66.0). No client behaviour changed.

## 0.102.0 - 2026-09-30

`Kinetics.modified_arrhenius(..., T0=...)` carries the Arrhenius reference
temperature, matching `tckdb-schemas` 0.63.0, which now requires
`>=0.63.0`. `T0` is the temperature `A` was fitted at, in K, so the rate is
`A (T/T0)^n exp(-Ea/RT)`; leave it out for the plain `A T^n` form. It is sent
as `t0_k` and only when it is not 1 K, so a payload built without it is
byte-identical to one built before. Pass the fit's own T0 instead of folding
`A / T0**n` into `A`: the server then stores what was fitted. The bundle
kinetics block also accepts `interpretation_assignments`,
`tunneling_application` and `network_kinetics_ref` now, but these builders do
not emit them yet: they cite records that must already exist by public ref.

## 0.101.0 - 2026-09-30

`RejectionCode` gains three members, regenerated from the server's catalogue:
`transport_source_calculation_owner_mismatch`,
`scf_stability_source_calculation_owner_mismatch` and
`scf_stability_source_geometry_mismatch`. The first two are a cross-species
source calculation on a computed-reaction bundle's transport or SCF-stability
block; the third is a stability verdict whose measuring job is on another
conformer than the calculation carrying it (`tckdb-schemas` 0.61.0). The
first was already a code the server could raise; it is now one a depositor can
receive, so it is exported. Nothing else in the client changes.

## 0.100.0 - 2026-09-30

`upload_artifacts(batch_by_calculation=True)` no longer keeps only the response
body. Each `ArtifactUploadBatchResult` now also carries `status_code`,
`request_id` (the server's `X-Request-ID`), `replayed` (the server answered from
a stored `Idempotency-Key` receipt) and `warnings` (the body's `warnings`, as a
tuple). `response` is unchanged, so existing callers keep working; the four new
fields have defaults, so code that builds the dataclass itself keeps working
too. `TCKDBResponse` gains a `request_id` property. An adapter that called
`request_json` itself to get these can go back to `upload_artifacts`.

## 0.99.0 - 2026-09-30

A single atom may anchor its conformer on an `sp`, matching
`tckdb-schemas` 0.59.0, which now requires `>=0.59.0`. `ComputedSpeciesUpload`
and `ComputedReactionUpload` no longer refuse a non-`opt` primary
calculation outright: they apply the schema's own rule to the conformer
geometry they will send, so an `sp` primary is accepted when that geometry is
one atom, and refused (with the atom count) otherwise. With no explicit
`primary_calculation=` and no `opt`, the first `sp` is the candidate. Anything
with two or more atoms is unchanged. Producers should stop relabelling an
atom's single point as an `opt`.

## 0.98.0 - 2026-09-30

Adds `RejectionCode.BUNDLE_TOO_LARGE` (HTTP 413) and
`RejectionCode.BUNDLE_TOO_MANY_RECORDS` (HTTP 422). `POST /api/v1/bundles/dry-run`
and `/submit` now refuse a bundle whose request body exceeds the server's
`BUNDLE_MAX_BODY_BYTES` (default 5 MiB) or that carries more than
`BUNDLE_MAX_RECORDS` (default 500) thermo plus kinetics records; split the
bundle. The dry run also has a tighter rate limit than uploads.

## 0.97.0 - 2026-09-29

Artifact uploads address a calculation by its `calc_` ref. Upload results now
carry `calculation_ref` beside `calculation_id` (and `calculation_key_refs`
beside `calculation_keys` on a computed reaction), and `submission_ref` beside
`submission_id`. `PlannedArtifactUpload` gains an optional `calculation_ref`,
filled from those responses, and `upload_artifacts` / `upload_artifact` send it
in the path when they have one, falling back to the integer against a server
that predates it. `upload_artifact` now accepts either form. Nothing existing
is removed: plans built without refs behave as before.

Retry caveat: idempotency keys are scoped by URL path. An artifact upload
committed by 0.96 through `/calculations/{integer}/artifacts` whose response
was lost, then retried by 0.97 with the same key, goes to the `calc_` path, is
not treated as a replay, and attaches duplicate artifacts. Finish in-flight
uploads before upgrading.

## 0.96.0 - 2026-09-29

Adds `RejectionCode.SUBMISSION_SUPERSEDE_NOT_OWNER` (HTTP 403). The server now
refuses `POST /api/v1/submissions/{submission_ref}/supersede` unless the caller
created both submissions or holds the curator or admin role. The client has no
typed method for this route; a raw `post_json` caller can branch on the code.

## 0.95.1 - 2026-09-29

The parity table follows the server renaming the submission supersede route: it is now `POST /api/v1/submissions/{submission_ref}/supersede`,
and its body is `{"new_submission_ref": "sub_..."}`. Both submissions are named
by their public ref (`public_ref` on a submission read), and a row id is
refused with 422 in the path and in the body. The client has no typed method
for this route and never sent the integer, so nothing here changes behaviour;
a raw `post_json` caller must send the refs.

## 0.95.0 - 2026-09-29

A 2xx response that is not the API's answer now raises the new
`TCKDBUnexpectedResponseError` instead of being returned. Before,
a JSON endpoint that answered 200 with a body that is not JSON handed that
body back as a string in `data`; the usual cause is a `base_url` naming the
site root (`https://host`) rather than the API root (`https://host/api/v1`),
where the web app answers every path with its HTML page, and callers then
failed later with a bare `TypeError`. The message names the request
(`GET https://host/scientific/calculations/... returned HTTP 200 with an
HTML page`) and, for HTML, the base URL to use instead. The client still
does not append `/api/v1` itself: `base_url` is documented as the API root.

`TCKDBUnexpectedResponseError` subclasses `TCKDBHTTPError`, so existing
`except TCKDBHTTPError` handlers catch it; it carries `url`, `content_type`,
`status_code`, `response_text` and `headers`, and `code` is `None` because
no server sent one. The NDJSON and Chemkin exports refuse an HTML 200 the
same way. `download_artifact` does not: the server labels a download by its
stored filename, so an uploaded `.html` file is a legitimate `text/html` 200.
An empty success body (204) is still `data=None`.

## 0.94.0 - 2026-09-29

`RejectionCode.CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL` now also covers ARC
and RMG (`RMG-Py`), not only Arkane: the server refuses a calculation whose
`software_release.name` is any of them, in any
case or spelling, with or without a trailing version (`ARC 1.1.0`,
`ARC-1.1.0`, `rmgpy`, `rmg_py`, `RMG Py`, `RMG-Py 3.2.0`). A
calculation's software is the electronic-structure program that ran the job;
put ARC in `workflow_tool_release`. No enum member changed. A product's
`analysis_software_release` is still unaffected, so RMG remains valid there.

The server also now fills a missing version from an uploaded output log: a
calculation declared with no `software_release.version` whose `output_log`
banner names the same program with a version is re-pointed at that versioned
release, and the upload returns an informational
`software_release_version_filled_from_artifact` warning.

## 0.93.0 - 2026-09-28

Adds `RejectionCode.CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL` (HTTP 422). The
server now refuses a calculation whose `software_release.name` is a workflow
tool (Arkane): a calculation's software is the electronic-structure program
that ran it. Declare that program instead, and put Arkane in
`workflow_tool_release` if it orchestrated the job. A thermo, statmech or
kinetics record's `analysis_software_release` is unaffected.

## 0.92.0 - 2026-09-27

Requires `tckdb-schemas>=0.51.0`. The thermo builder (`Thermo`,
`Thermo.points`) now refuses tabulated Gibbs energies (`g_kj_mol`) without
`enthalpy_reference_kind`, with `enthalpy_declaration_absent`, and accepts
them when `formation_298k` is declared, even with no point enthalpy. A
stored G sits on the record's enthalpy zero, so it needs the same
declaration an enthalpy does. This matches the server, which applies the
same shared rule; with an older `tckdb-schemas` the builder would pass a
deposit the server refuses.

## 0.91.0 - 2026-09-23

**Breaking:** `tckdb` (the `get reaction`/`download artifact` CLI) no longer
defaults `--base-url` to a hardcoded deployment. Pass `--base-url`, or set
`TCKDB_BASE_URL`; omitting both is now a clear error naming both ways to
supply it, instead of a silent request to that host. If you relied on the
default, add `--base-url` or `TCKDB_BASE_URL` to your invocation.

## 0.89.0 - 2026-09-23

Explicit enthalpy reference declarations for thermo deposits and grouped reference reads.
No inferred defaults or legacy backfill.
