# Changelog

## 0.28.0

- `tckdb_search_reactions` results carry `family_display`, `family_display_name` and `family_match` on each record and `family_filter` on the envelope. The `family` filter now also matches a family TCKDB derived from the structures when the depositor stated none; `family_match` says which kind of match a record is, and `family_filter` counts the entries the filter could not consider. The tool passes the server envelope through unchanged, so no input changed.

## 0.27.1

- `tckdb_health` calls `{TCKDB_BASE_URL}/health` (`/api/v1/health` with the default). It called `/health` at the server root, which the API does not serve, so the tool reported `http_404` against a healthy API.

## 0.27.0

- `tckdb-mcp --http [--host H] [--port P] [--path /mcp]` serves the same tools over MCP streamable HTTP, stateless and answered as JSON. Defaults: `127.0.0.1`, `8020`, `/mcp`. With no flag the stdio server runs exactly as before; the stdio and HTTP servers are built by one shared function (`build_server`).
- HTTP mode holds no API key and refuses to start with `TCKDB_API_KEY` set. A caller's `Authorization: Bearer <key>` (or `X-API-Key`) is sent to the API as `X-API-Key` on that caller's calls only; a request with neither reads anonymously. Cookies are never forwarded. Two different keys in one request, or an `Authorization` scheme other than `Bearer`, get 400; the service never answers 401.
- HTTP mode sets the client address on every call under the header the API trusts, so the API's rate limiter counts the caller: `TRUSTED_PROXY_HEADER` names the header, and `TCKDB_MCP_TRUSTED_PROXIES` (address ranges or `*`) names the peers whose value is believed; any other peer is sent as its own address.
- HTTP mode refuses a request whose `Origin` is not allowed (403; loopback origins, the origin of `TCKDB_PUBLIC_BASE_URL` and `TCKDB_MCP_ALLOWED_ORIGINS` are allowed, and a request without an `Origin` passes) and a body over `TCKDB_MCP_MAX_BODY_BYTES` (1 MiB; 413). `GET /healthz` answers without calling the API.
- New environment variables, HTTP mode only: `TRUSTED_PROXY_HEADER`, `TCKDB_MCP_TRUSTED_PROXIES`, `TCKDB_PUBLIC_BASE_URL`, `TCKDB_MCP_ALLOWED_ORIGINS`, `TCKDB_MCP_MAX_BODY_BYTES`.
- The `mcp` SDK requirement is now `mcp>=1.10,<2` (it was `mcp>=1.0`). The stdio server registers its tools with `Server.list_tools()` and `Server.call_tool()`, which `mcp` 2.x does not have, so an install that resolved to 2.x failed at startup. `uvicorn` and `anyio` are now direct requirements.
- `TCKDBHttpClient` takes two optional keyword arguments, `extra_headers` and a shared `http` client; without them it behaves as before.
- No tool, input or result changed. `tckdb_select_species_entry_thermo` still takes `ordering` and sends it only when given, over either transport.

## 0.26.0

- `tckdb_artifact_search` no longer accepts `has_sha256` or `has_bytes`. Every stored artifact has a digest and a byte count, so `=true` selected every row and `=false` none. A call that passes either is refused with `invalid_input` before a request is sent.
- Nothing else changed. There is no migration and no new environment variable.

## 0.25.0

- `tckdb_select_species_entry_thermo` takes `ordering`, the `ord_...` ref of a stored selection ordering, and sends it in the request body only when given; absent, the server applies the instance default. A value that is not a string or does not start with `ord_` is refused with `invalid_input` before a request is sent.
- The tool description no longer says that TCKDB ranks no method above another. It says that the eligible records are ordered by a stored ordering, what `first_under_ordering` means, and still asks the agent to report `outcome` and `basis` verbatim.
- There is no tool for the CHEMKIN or Cantera export, so none takes `ordering`.

## 0.24.0

- The description of each tool whose records carry a review badge (`tckdb_get_species_entry_thermo`, `tckdb_search_thermo`, `tckdb_get_reaction_entry_kinetics`, `tckdb_search_kinetics`, `tckdb_statmech_search`, `tckdb_statmech_detail`, `tckdb_transport_search`, `tckdb_transport_detail`, `tckdb_network_solve_search`, `tckdb_network_solve_detail`) now says what `review.rests_on`, `sources_withdrawn` and `withdrawn_roots` mean: a rejected source withdraws through the chain, a deprecated one only its direct dependents, and a curator's `stands` mid-chain means no record above it is withdrawn by that source through it, while the source keeps the status it had when the task was resolved. A curated detail sends `withdrawn_roots` empty. Each root carries `direct`.
- Results are unchanged. There is no tool for record-source tasks: none of the server's tools writes a record or calls a curator route.

## 0.23.0 - 2026-12-11

Needs a server with the reference-tier wall.

- Every tool except `tckdb_health` takes `include_reference` (boolean, default false), sent on the query string only when set. A non-boolean value is refused before a request is sent.
- The 12 tools over a route with a reference list also take `reference_offset`, `reference_limit` and `reference_cursor`, sent only when set and validated before any request, so the list can be read past its first page.
- A result that counts reference-tier records gains `reference_tier_note`: how many were left out, or how many were listed. On the four tools over a route that counts and never lists (`tckdb_network_search`, `tckdb_network_detail`, `tckdb_transition_state_search`, `tckdb_get_reaction_entry_full`) it says the records exist, that the route does not list them, and which tools do, with or without the switch. A partial reference list says to pass `reference_pagination.next_cursor` back as `reference_cursor`. Reference items stay under `reference_records`, `reference_entries` or `reference_record`, never inside `records`.
- A by-ref read of a reference-tier record returns the server's `record_is_reference_tier` message with a hint to pass `include_reference`; the hint does not say where the record then comes.
- Breaking: `tckdb_export_selected_network_kinetics` no longer takes `include_reported`.

## 0.22.0 - 2026-12-03

- The README states that a reaction record's `entry_orientation` is null when the search names no side.

## 0.21.0 - 2026-12-03

`tckdb_network_solve_search` takes `solve_method` as one of `modified_strong_collision`, `reservoir_state`, `chemically_significant_eigenvalues`, `simulation_least_squares`, `other`. Any other value is refused before a request is sent, and the tool's input schema lists the tokens.

## 0.20.0 - 2026-12-03

Breaking. Needs a server with the orientation-free reaction key.

- `tckdb_search_reactions` and `tckdb_search_kinetics` take `orientation` (`as_queried`, `opposite`, `any`) in place of `direction`.
- `tckdb_select_reaction_entry_kinetics` takes `reactant_side` (a non-empty list of `spe_` refs, one per molecule) in place of `direction`. A list that is empty or names another kind of ref is refused before any request is sent.

## 0.19.0 - 2026-12-03

The network-solve search and record tools accept four more `include` tokens the server already serves: `state_energies`, `channel_barriers`, `collision_parameters` (the Lennard-Jones parameters a solve used per species, with the transport record they are from) and `channel_treatments` (the rate treatment of each channel path).

## 0.18.0 - 2026-12-02

`tckdb_network_search` takes `surface_key` (`<formula>.q<charge>` of a network's states, for example `H4N2.q0`; a value of another shape is refused before any request is sent) and `well_species_entry_ref` (the species entry of a well of the network). Either one alone satisfies the tool's "at least one filter" rule.

## 0.17.0 - 2026-12-02

The structure-selection and relative-conformer-energy tools no longer take `permitted_quality`, and the calculation and artifact search tools no longer forward `quality` or `include_rejected_quality`: the server has no calculation quality tag and its calculation, species-calculation and artifact search routes do not refuse unknown parameters, so a removed filter sent to them gives unfiltered results. Use `min_review_status`.

## 0.16.3 - 2026-11-21

No tool or behaviour changed. A docstring no longer points at a spec that is not in the repository.

## 0.16.2 - 2026-11-21

No tool or behaviour changed. Docstrings and comments no longer cite a maintainer document that is not in the repository.

## 0.16.1 - 2026-11-21

No tool or behaviour changed. The package metadata is ready for PyPI.

- The licence is declared as `license = "MIT"` with `license-files`, and the MIT `LICENSE` ships in the wheel and sdist.
- `project.urls` point at `https://github.com/TCKDB/TCKDB` and `https://tckdb.github.io/TCKDB/` (they pointed at addresses that do not exist), and add `Repository`, `Issues`, `Source` and `Changelog`.
- Python 3.13 is listed in the classifiers; the build needs setuptools 77 or later. The sdist leaves out the tests.
- The README's links are absolute, so they work on PyPI, and it gives `pip install tckdb-mcp`.

## 0.16.0 - 2026-11-04

The statmech tools take `include=calculation_settings`.

- `tckdb_statmech_search` and the statmech detail tool accept `calculation_settings`: for the geometry, frequency and energy levels, the
  source calculation the record links and its grid and SCF convergence, each marked reported, requested or an assumed program default.

## 0.15.0 - 2026-10-26

The thermo and kinetics select tools take the full provenance filters.

- `tckdb_select_species_thermo` and `tckdb_select_reaction_kinetics` accept `filters` of `model_kind`, `scientific_origin`, `level_of_theory_ref`,
  `method`, `basis`, `software`, `software_version`, `workflow_tool` and `workflow_tool_version`. ONE source calculation has to match every provenance
  field supplied (until now level of theory and software were matched through any calculation each, independently). They also take
  `method_family` (one family name or a list) and `dft_rung_min` / `dft_rung_max` (integers 1 to 5), a classification of the method and not an accuracy measure.
- `tckdb_select_statmech_models` accepts `filters.scientific_origin`.
- `tckdb_statmech_search` accepts `scientific_origin` (`computed`, `experimental` or `estimated`), matched on the record itself.

## 0.14.0 - 2026-10-25

The paged search tools take `cursor`.

- `tckdb_search_species`, `tckdb_get_species_entry_thermo`, `tckdb_search_reactions`, `tckdb_search_thermo`,
  `tckdb_get_reaction_entry_kinetics`, `tckdb_search_kinetics` and the scientific search and literature-record tools accept `cursor`: the previous response's `next_cursor`.
  The answer is returned unchanged, so `next_cursor` (null on the last page) and `pagination.mode` reach the agent.
- `cursor` cannot be combined with a non-zero `offset`; the tool refuses it before calling the server. `offset` is random access and can
  skip or repeat a record when the database changes between pages, so an agent that walks a whole list should follow the cursor.

## 0.13.0 - 2026-10-24

The `tckdb_select_*` tools take `filters` and `eligibility`.

- `filters` narrows the candidates by facts before anything is judged, with the matching search's vocabulary (thermo and kinetics:
  `model_kind`, `level_of_theory_ref`, `software`; network and statmech: `model_kind` and the six provenance fields; the structure tools:
  the provenance fields). `eligibility` lifts named defaults (`include_rejected`, `include_deprecated`, and where the record has them
  `include_hard_failed_evidence`, `include_confirmed_findings`). An unknown filter or default is refused here with a teaching error.
- Both are forwarded unchanged and the server's answer is returned unchanged: its `filters`, `eligibility` and `funnel` fields say what each step
  did. The `curated` profile cannot be overridden.

## 0.12.0 - 2026-10-23

List reads no longer pick a record.

- `tckdb_search_species`, `tckdb_search_reactions`, `tckdb_search_thermo`, `tckdb_search_kinetics`, `tckdb_get_species_entry_thermo` and
  `tckdb_get_reaction_entry_kinetics` lose `collapse`. Every matching record is returned in display order; for one record under a stated
  policy use the `tckdb_select_*` tools.
- On the four thermo and kinetics tools, `temperature_min` / `temperature_max` are now `coverage_temperature_min_k` /
  `coverage_temperature_max_k`: they never filtered, they only set the window `temperature_coverage` is computed against. `pressure` on the
  kinetics tools is unchanged (it does filter).

## 0.11.0 - 2026-10-22

The selection tools follow the removal of the method-preference rules.

- `tckdb_select_species_entry_thermo`, `tckdb_select_reaction_entry_kinetics`, `tckdb_select_network_kinetics`: `policy` is `default` (the
  default), `most_reviewed` or `latest`; `method_preferred` is retired. Every policy is an administrative display order. The descriptions say that
  `incomparable_alternatives` means several records are eligible and none is preferred, and that an administrative selection is first in display order.
- `tckdb_select_network_kinetics` drops `objective`, `reference_model_ref` and `reference_outputs`.
- The structure selection tools drop `apply_rules`, `objective` and `reference_model`; `protocol_coverage` lists the protocols that cover every
  requested member in display order.
- `tckdb_select_statmech_models` drops `comparison_objective` and `reference_model_ref`.

## 0.10.0 - 2026-10-18

Two read-only tools for relative conformer energies: `tckdb_species_entry_relative_conformer_energies` and
`tckdb_compare_relative_conformer_energies`, wrapping `POST .../species-entries/{spe_ref}/conformers/relative-energies` and
`.../compare`. The reference conformer (`cg_`), energy kind, certificate and the level (exactly one of `lot_` and `csch_`) are
required with no default; the comparison also requires `candidate`, `reference` and `pairing`. Ref prefixes are checked before any
request. The response is returned unchanged; quote `outcome`, `basis` and `claims.statement` verbatim. The comparison is
descriptive only and every deviation depends on the named reference conformer.
