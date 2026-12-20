# tckdb-mcp

Read-only Model Context Protocol (MCP) server that wraps the TCKDB
scientific HTTP API. Lets agents query species, reactions, calculations,
transition states, conformers, statmech, transport, network/PDep data,
literature links, correction references, and artifact metadata without
inventing ad-hoc HTTP wrappers, ever seeing raw SQL, or having any path
to mutate the database.

> **Read-only.** This integration deliberately exposes no upload, auth,
> admin, moderation, bulk-export, or artifact-download tools. Every
> capability is a named tool with an explicit schema; there is no
> generic endpoint-passthrough escape hatch.

## Status

**Current scientific read/query tools implemented.** The MCP tracks the
committed backend OpenAPI golden snapshot at
[`backend/tests/api/golden/openapi.json`](https://github.com/TCKDB/TCKDB/blob/main/backend/tests/api/golden/openapi.json).

| Tool | Endpoint | Purpose |
|---|---|---|
| `tckdb_health` | `GET /health` | Reachability probe |
| `tckdb_search_species` | `GET /api/v1/scientific/species/search` | Species discovery |
| `tckdb_species_structure_search` | `POST /api/v1/scientific/species/structure-search` | RDKit-backed species structure search |
| `tckdb_search_reactions` | `POST /api/v1/scientific/reactions/search` | Reaction-entry discovery |
| `tckdb_search_thermo` | `POST /api/v1/scientific/thermo/search` | Chemistry-first thermo |
| `tckdb_search_kinetics` | `POST /api/v1/scientific/kinetics/search` | Chemistry-first kinetics |
| `tckdb_get_reaction_entry_kinetics` | `GET /api/v1/scientific/reaction-entries/{rxe_ref}/kinetics` | Entry-scoped kinetics |
| `tckdb_get_species_entry_thermo` | `GET /api/v1/scientific/species-entries/{spe_ref}/thermo` | Entry-scoped thermo |
| `tckdb_select_species_entry_thermo` | `POST /api/v1/scientific/species-entries/{spe_ref}/thermo/select` | Method-aware 298 K formation-enthalpy selection |
| `tckdb_select_reaction_entry_kinetics` | `POST /api/v1/scientific/reaction-entries/{rxe_ref}/kinetics/select` | Method-aware gas-phase rate-coefficient selection |
| `tckdb_select_network_kinetics` | `POST /api/v1/scientific/networks/{net_ref}/kinetics/select` | Method-aware pressure-dependent network selection |
| `tckdb_select_species_entry_calculations` | `POST /api/v1/scientific/species-entries/{spe_ref}/calculations/select` | Lowest comparable recorded energy among an entry's calculations |
| `tckdb_select_species_entry_conformers` | `POST /api/v1/scientific/species-entries/{spe_ref}/conformers/select` | Validated conformer basins: lowest, claim support, protocol preference |
| `tckdb_select_transition_state_entry_evidence` | `POST /api/v1/scientific/transition-state-entries/{tse_ref}/evidence/select` | Saddle determinations of one transition state entry |
| `tckdb_select_statmech_models` | `POST /api/v1/scientific/statmech/select` | Which supplied statistical-mechanics models of an entry support a stated use; no computed value |
| `tckdb_export_selected_network_kinetics` | `POST /api/v1/scientific/networks/{net_ref}/kinetics/export-selected` | Serialise a verified network selection (native or CHEMKIN) |
| `tckdb_get_geometry` | `GET /api/v1/scientific/geometries/{geom_ref}` | Geometry detail |
| `tckdb_get_reaction_entry_full` | `GET /api/v1/scientific/reaction-entries/{rxe_ref}/full` | Composite reaction record |
| `tckdb_calculation_search` | `POST /api/v1/scientific/calculations/search` | Calculation search |
| `tckdb_calculation_detail` | `GET /api/v1/scientific/calculations/{calc_ref}` | Calculation detail |
| `tckdb_transition_state_search` | `POST /api/v1/scientific/transition-states/search` | Transition-state search |
| `tckdb_transition_state_detail` | `GET /api/v1/scientific/transition-states/{ts_ref}` | Transition-state detail |
| `tckdb_transition_state_entry_detail` | `GET /api/v1/scientific/transition-state-entries/{tse_ref}` | Transition-state entry detail |
| `tckdb_conformer_search` | `POST /api/v1/scientific/conformers/search` | Conformer search |
| `tckdb_conformer_group_detail` | `GET /api/v1/scientific/conformer-groups/{cg_ref}` | Conformer group detail |
| `tckdb_conformer_observation_detail` | `GET /api/v1/scientific/conformer-observations/{co_ref}` | Conformer observation detail |
| `tckdb_statmech_search` | `POST /api/v1/scientific/statmech/search` | Statmech search. Every backend filter is a discriminator, an explicit `false` included (`has_torsions: false`), plus `transition_state_entry_ref` and `declared_conformer_group_ref`. `include` accepts `electronic_levels` and `trust`; `trust` is forwarded only when named, and `all` never expands to it |
| `tckdb_statmech_detail` | `GET /api/v1/scientific/statmech/{sm_ref}` | Statmech detail (`include` accepts `electronic_levels` and an explicitly named `trust`) |
| `tckdb_transport_search` | `POST /api/v1/scientific/transport/search` | Transport search |
| `tckdb_transport_detail` | `GET /api/v1/scientific/transport/{trn_ref}` | Transport detail |
| `tckdb_network_search` | `POST /api/v1/scientific/networks/search` | Network/PDep search |
| `tckdb_network_detail` | `GET /api/v1/scientific/networks/{net_ref}` | Network/PDep detail |
| `tckdb_network_solve_search` | `POST /api/v1/scientific/network-solves/search` | Network-solve search |
| `tckdb_network_solve_detail` | `GET /api/v1/scientific/network-solves/{nsolve_ref}` | Network-solve detail |
| `tckdb_network_kinetics_search` | `POST /api/v1/scientific/network-kinetics/search` | Network-kinetics search |
| `tckdb_network_kinetics_detail` | `GET /api/v1/scientific/network-kinetics/{nkin_ref}` | Network-kinetics detail |
| `tckdb_literature_records` | `GET /api/v1/scientific/literature/{lit_ref}/records` | Literature inverse records |
| `tckdb_artifact_search` | `POST /api/v1/scientific/artifacts/search` | Artifact metadata search |
| `tckdb_frequency_scale_factor_search` | `POST /api/v1/scientific/frequency-scale-factors/search` | Frequency-scale-factor references |
| `tckdb_energy_correction_scheme_search` | `POST /api/v1/scientific/energy-correction-schemes/search` | Energy-correction-scheme references |

## Deployment model — who runs what

The MCP is a small local process you run *next to* your agent host. It
translates tool calls into HTTP requests against an already-running
TCKDB API somewhere — local, lab-private, or hosted.

```
┌────────────────────────────────────┐
│ Agent host (Claude Desktop /       │
│   Claude Code / Codex / …)         │
└──────────────┬─────────────────────┘
               │  MCP stdio
               ▼
┌────────────────────────────────────┐
│ tckdb-mcp (local Python process)   │
│   • reads TCKDB_BASE_URL           │
│   • reads optional TCKDB_API_KEY   │
└──────────────┬─────────────────────┘
               │  HTTP(S) + X-API-Key
               ▼
┌────────────────────────────────────┐
│ TCKDB API (FastAPI server)         │
│   • run by the deployment hoster   │
│   • exposes /api/v1/scientific/*   │
└────────────────────────────────────┘
```

| Role | What they do |
|---|---|
| **TCKDB hoster** (the deployment operator — could be you, your lab, or a shared server) | Runs the FastAPI backend on a reachable host:port. May issue API keys. Does **not** need to run the MCP — the MCP is a client. |
| **User / agent operator** | Installs `tckdb-mcp` locally, sets `TCKDB_BASE_URL` to point at a TCKDB API, optionally sets `TCKDB_API_KEY`, registers the server in their MCP-compatible agent host's config. |
| **Agent** (Claude / etc.) | Invokes tools by name. Never sees raw SQL, never gets DB integer IDs, never has a path to mutate the database. |
| **`tckdb-mcp`** (this package) | Validates tool inputs locally, makes a single HTTP call per tool invocation, normalizes errors into a stable envelope. |

Implications:

- For normal local use, **the TCKDB API hoster does not need to deploy the MCP** — each user runs their own copy alongside their agent host.
- The MCP has no persistent state, no caching, no database connection. Restarting it is free.
- An instance can also serve the same tools over MCP streamable HTTP at its own URL, so a user adds a URL instead of installing this package: see [HTTP mode](#http-mode).

## Configuration

All configuration is via environment variables. No config files.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `TCKDB_BASE_URL` | no | `http://127.0.0.1:8010/api/v1` | API root including `/api/v1` |
| `TCKDB_API_KEY` | no | unset | Sent as `X-API-Key` when set; never logged |
| `TCKDB_MCP_DEFAULT_LIMIT` | no | `25` | Default for `limit` on search tools |
| `TCKDB_MCP_MAX_LIMIT` | no | `50` | Cap applied to every `limit` |
| `TCKDB_MCP_TIMEOUT_SECONDS` | no | `30` | Per-request httpx timeout |

HTTP mode (`--http`) adds the variables in [HTTP mode](#http-mode) and refuses
to start with `TCKDB_API_KEY` set.

URL resolution rules:

- `GET /health` is at server root, not under `/api/v1`. With the default
  `TCKDB_BASE_URL` it resolves to `http://127.0.0.1:8010/health`.
- Scientific endpoints sit under `/api/v1`. Species search resolves to
  `http://127.0.0.1:8010/api/v1/scientific/species/search`.

## Running locally

### Install

Python 3.11+ is required.

```bash
python -m pip install tckdb-mcp
```

From a checkout of [TCKDB](https://github.com/TCKDB/TCKDB), install from the
repo root in editable mode:

```bash
# Runtime only: pulls httpx and the `mcp` SDK.
python -m pip install -e integrations/mcp

# To also run the test suite:
python -m pip install -e "integrations/mcp[test]"
```

The package exposes a single console script — `tckdb-mcp` — which starts
the stdio MCP server. It is defined in
[`pyproject.toml`](https://github.com/TCKDB/TCKDB/blob/main/integrations/mcp/pyproject.toml) as
`tckdb-mcp = "tckdb_mcp.server:main"`.

### Configure and run

```bash
# Point at any running TCKDB API. The default is the local dev compose port.
export TCKDB_BASE_URL="http://127.0.0.1:8010/api/v1"

# Optional. Scientific reads are public on every deployment; set this
# only when the deployment requires an API key for reads (or when you
# want your traffic attributed to your account).
# export TCKDB_API_KEY="tck_..."

# Start the stdio MCP server. It reads from stdin and writes to stdout.
tckdb-mcp
```

Running `tckdb-mcp` in a shell on its own is rarely useful — the stdio
transport waits for an MCP client to drive it. Wire it into your agent
host instead (next section).

### Register with an MCP-compatible agent host

Most MCP hosts (Claude Desktop, Claude Code, Codex, and other MCP
clients) accept a JSON config of the shape below. The exact location
of that config varies by host — consult your host's documentation for
the file path.

**Console-script form** (recommended once the package is installed in
the agent host's Python environment):

```json
{
  "mcpServers": {
    "tckdb": {
      "command": "tckdb-mcp",
      "env": {
        "TCKDB_BASE_URL": "http://127.0.0.1:8010/api/v1"
      }
    }
  }
}
```

**Python-module form** (useful when the host can't find the console
script on PATH — `python` resolves more reliably than entry points
across virtualenvs):

```json
{
  "mcpServers": {
    "tckdb": {
      "command": "python",
      "args": ["-m", "tckdb_mcp.server"],
      "env": {
        "TCKDB_BASE_URL": "http://127.0.0.1:8010/api/v1"
      }
    }
  }
}
```

With an API key:

```json
{
  "mcpServers": {
    "tckdb": {
      "command": "tckdb-mcp",
      "env": {
        "TCKDB_BASE_URL": "https://your-tckdb-host.example/api/v1",
        "TCKDB_API_KEY": "tck_replace_me"
      }
    }
  }
}
```

Restart the agent host after editing its config so it re-spawns the
MCP subprocess.

## HTTP mode

`tckdb-mcp --http` serves the same tools over MCP streamable HTTP instead of
stdio, so one process can serve many assistants and a user only adds a URL.
With no flag, `tckdb-mcp` is the stdio server described above, unchanged.

```bash
tckdb-mcp --http --host 127.0.0.1 --port 8020 --path /mcp
```

| Flag | Default | Purpose |
|---|---|---|
| `--http` | off | Serve streamable HTTP instead of stdio |
| `--host` | `127.0.0.1` | Bind address |
| `--port` | `8020` | Port |
| `--path` | `/mcp` | Endpoint path |

The server is stateless and answers every `POST` as JSON. It holds no API key:
the caller's `Authorization: Bearer <key>` (or `X-API-Key`) is sent to the API
as `X-API-Key` on that caller's calls, and a request with neither reads
anonymously. A request with a disallowed `Origin` gets 403, a body over the cap
gets 413, and `GET /healthz` answers without calling the API.

| Variable | Default | Purpose |
|---|---|---|
| `TRUSTED_PROXY_HEADER` | unset | Header the API reads the client address from; set it to the API's value so rate limits count the real caller |
| `TCKDB_MCP_TRUSTED_PROXIES` | unset | Address ranges, or `*`, whose value of that header is believed; any other peer is sent as its own address |
| `TCKDB_PUBLIC_BASE_URL` | unset | Public URL of the instance; its origin is an allowed `Origin` |
| `TCKDB_MCP_ALLOWED_ORIGINS` | unset | More allowed `Origin` values, comma-separated |
| `TCKDB_MCP_MAX_BODY_BYTES` | `1048576` | Request body cap |

Container image, compose profile, nginx route and the full behaviour:
[Serve MCP over HTTP](https://github.com/TCKDB/TCKDB/blob/main/docs/deployment/mcp_over_http.md). Adding the URL
to an assistant: [Use TCKDB from an AI assistant](https://github.com/TCKDB/TCKDB/blob/main/docs/guides/assistant_mcp.md).

## Smoke test

A two-minute end-to-end check that the MCP, configuration, and your
TCKDB API are all wired up correctly.

1. **Start (or point to) a running TCKDB API.** For a local development
   deployment the project's `docker compose up -d` brings up Postgres
   and the FastAPI server on port 8010.
2. **Set `TCKDB_BASE_URL`** in the agent host's MCP config to that
   instance.
3. **Restart the agent host** so it spawns `tckdb-mcp`.
4. **Ask the agent to call `tckdb_health`** — for example:
   > Use the TCKDB MCP to check server health.

   Expected result: `{"status": "ok"}` (the response may include extra
   fields the backend chooses to publish; the MCP forwards them
   through).
5. **Try a simple search**:
   > Use the TCKDB MCP to search for species matching SMILES `CCO`.

If the database is empty, `tckdb_health` will still succeed but
searches will return zero records. That's expected; it confirms the
plumbing is correct.

More example prompts (chemistry plausible, but no claim your DB
contains them):

> Use the TCKDB MCP to search for reactions with reactants `["[CH3]", "C"]` and products `["CH4", "[CH3]"]`.
>
> Use the TCKDB MCP to search for thermo records for SMILES `CCO` between 298 K and 1500 K.
>
> Use the TCKDB MCP to search for kinetics for reactants `["[OH]", "CC"]` and products `["O", "[CH2]C"]`.
>
> Use the TCKDB MCP to fetch the full record for reaction entry `rxe_…` (replace with a real ref from a prior search).

## Public refs

TCKDB exposes stable, opaque public handles for the entities the MCP
returns. Every input that takes a handle uses one of these prefixes:

| Prefix | Entity |
|---|---|
| `spc_*` | species (the chemistry-only identity) |
| `spe_*` | species entry (one observation/record of a species) |
| `rxn_*` | reaction (the chemistry-only identity) |
| `rxe_*` | reaction entry (one observation/record of a reaction) |
| `geom_*` | geometry (3D coordinates payload) |
| `lot_*` | level of theory |
| `calc_*` | calculation |
| `ts_*` | transition-state concept |
| `tse_*` | transition-state entry |
| `cg_*` | conformer group |
| `co_*` | conformer observation |
| `sm_*` | statmech record |
| `trn_*` | transport record |
| `net_*` | network/PDep model |
| `nsolve_*` | network solve |
| `nkin_*` | network kinetics |
| `lit_*` | literature reference |
| `fsf_*` | frequency scale factor |
| `ecs_*` | energy correction scheme |

Rules the MCP enforces locally, before any HTTP call:

- Refs must start with the right prefix for the field they're supplied
  to — `species_ref` must be `spc_…`, `reaction_entry_ref` must be
  `rxe_…`, etc.
- **Integer IDs are rejected outright** even when the underlying backend
  route could accept them. Fields like `species_id`, `reaction_entry_id`,
  `geometry_id`, `level_of_theory_id`, etc. raise `invalid_input` with a
  teaching message pointing to the corresponding `*_ref` handle.
- The MCP never requests `include=internal_ids` — DB integer IDs do not
  reach the agent.
- `include=all` is allowed only where the backend defines safe bounded
  semantics; it does not expose `internal_ids`. For network kinetics,
  tabulated `points` are explicit-only: request `include: ["points"]`
  when point data is actually needed.
- Rejected/deprecated records are hidden by default by backend defaults
  (`include_rejected=false`, `include_deprecated=false`). Tools expose
  those flags for scientific transparency when a caller explicitly asks.
- Artifact search is metadata-only. The MCP does not expose artifact
  bodies, presigned URLs, download URLs, or raw content. A raw storage
  `uri` may appear if the backend returns one; storage remains private.

Why: agents should query against stable handles that survive renames,
re-imports, and ID-space changes. DB primary keys are an implementation
detail; refs are the public surface.

## Tool workflow

The tools group naturally by what an agent is trying to do:

```
Health
  └─ tckdb_health

Chemistry discovery
  ├─ tckdb_search_species
  ├─ tckdb_species_structure_search
  ├─ tckdb_search_reactions
  ├─ tckdb_search_thermo
  └─ tckdb_search_kinetics

Scientific record search/detail
  ├─ tckdb_calculation_search / tckdb_calculation_detail
  ├─ tckdb_transition_state_search / tckdb_transition_state_detail
  ├─ tckdb_conformer_search / conformer detail tools
  ├─ tckdb_statmech_search / tckdb_statmech_detail
  ├─ tckdb_transport_search / tckdb_transport_detail
  └─ tckdb_network_* and tckdb_network_kinetics_*

References and metadata
  ├─ tckdb_literature_records
  ├─ tckdb_artifact_search
  ├─ tckdb_frequency_scale_factor_search
  └─ tckdb_energy_correction_scheme_search
```

Typical chain: `tckdb_search_reactions` → pick an `rxe_*` ref →
`tckdb_get_reaction_entry_full` to expand species, kinetics, and
transition states in a single follow-up.

## Reference-tier records: `include_reference`

A reference-tier record is a product record (thermo, kinetics, statmech, transport, network solve) that is not backed
by calculations with output files. Reads leave them out. Every tool except `tckdb_health` takes
`include_reference` (boolean, default false), sent on the query string only when you pass it.

- **Default call:** the result gains `reference_tier_note`, for example `3 reference records not shown; pass
  include_reference to list them`. No reference item is listed.
- **`include_reference: true`:** reference items come back under their own key, `reference_records` (or
  `reference_entries` on a species or reaction search, with `reference_pagination`), never inside `records`. A by-ref
  detail tool serves the record under `reference_record` and leaves `record` null.
- **By-ref read of a reference-tier record:** answered with the server's code `record_is_reference_tier`, its message
  and a hint to repeat the call with `include_reference`. It is not a crash.
- **Paging the reference list:** the tools over a route with a reference list (`tckdb_search_species`,
  `tckdb_search_reactions`, `tckdb_search_thermo`, `tckdb_search_kinetics`, `tckdb_get_species_entry_thermo`,
  `tckdb_get_reaction_entry_kinetics`, `tckdb_species_structure_search`, `tckdb_statmech_search`,
  `tckdb_transport_search`, `tckdb_network_solve_search`, `tckdb_network_kinetics_search`,
  `tckdb_literature_records`) also take `reference_offset`, `reference_limit` (1 to 200, default 50) and
  `reference_cursor`. They need `include_reference: true`. Pass `reference_pagination.next_cursor` back as
  `reference_cursor` for the next page; without paging inputs only the first 50 come back.
- **Routes that count and never list** (`tckdb_network_search`, `tckdb_network_detail`,
  `tckdb_transition_state_search`, `tckdb_get_reaction_entry_full`): the switch changes nothing. The note says the
  records exist, that the route does not list them, and which tools do.
- **Selections and selection exports:** they never consider a reference-tier record, so the switch changes nothing
  there; the note counts the ones left out.

## What an approval rests on: `review.rests_on`

A product record's `review` badge carries `rests_on`: counts of the sources its approval rests on, by review status
(`required` for the sources the approval needs, `identities` for the records it only names), and
`not_approved_required`. The tools return it unchanged.

- **`sources_withdrawn`:** true when a required source is rejected or deprecated and no curator has cleared the
  record. A rejected source withdraws through the chain of required sources at any depth; a deprecated one withdraws
  only its direct dependents. A curator's `stands` on a record in the middle of a chain means no record above it is withdrawn by
  that source through it, while the source keeps the status it had when the task was resolved.
- **`withdrawn_roots`:** the rejected or deprecated sources that withdraw the record, each as `ref`, `kind`, `status`
  and `direct` (true for one of the record's own required sources, false when reached further down the chain). Empty
  when `sources_withdrawn` is false, and empty in a curated detail even when it is true: read the flag, not the list.
- **Curated reads** leave a withdrawn record out of lists, so the roots appear only under an exploratory profile.
- **Source tasks:** the server opens a task for each withdrawn approved record, and a curator resolves it. There is
  no tool for them: none of this server's tools writes a record or calls a curator route.

## Current Examples

Species structure search:

```json
{
  "query_smarts": "[OH]",
  "mode": "substructure",
  "include": ["review"],
  "limit": 10
}
```

Reaction search:

```json
{
  "reactants": ["[OH]", "CC"],
  "products": ["O", "[CH2]C"],
  "include": ["species", "kinetics", "review"],
  "limit": 10
}
```

Network kinetics detail with explicit points:

```json
{
  "network_kinetics_ref": "nkin_...",
  "include": ["coefficients", "plog", "points", "review"]
}
```

Literature inverse records:

```json
{
  "literature_ref": "lit_...",
  "record_type": "calculation",
  "limit": 25
}
```

## Tools

### `tckdb_health`

Reachability probe. No arguments.

```json
// call
{}
// result
{"status": "ok"}
```

### `tckdb_search_species`

Search species and species_entries by public chemistry identifiers.

Inputs (all optional individually, but **at least one identity field is
required**: `smiles`, `inchi`, `inchi_key`, `formula`, `species_ref`,
or `species_entry_ref`):

```text
smiles?: string
inchi?: string
inchi_key?: string
formula?: string
charge?: integer
multiplicity?: integer
species_ref?: string         # must start with "spc_"
species_entry_ref?: string   # must start with "spe_"
electronic_state_kind?: string
species_entry_kind?: string
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>=0, default 0)
limit?: integer (>=1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]           # subset of {thermo, statmech, transport,
                             #            conformers, review, all}
```

Example:

```json
{"smiles": "CCO", "include": ["thermo"], "limit": 5}
```

Output: the server search envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

### `tckdb_search_reactions`

Search reactions and reaction_entries by reactant/product SMILES, family,
orientation, or public ref.

At least one discriminator is required: `reactants`, `products`,
`reaction_ref`, `reaction_entry_ref`, or `family`. Modifiers alone
(`orientation`, `match`, `min_review_status`) do not constitute a search.

Matching defaults to containment. `reactants: ["NN"]` on its own returns
every reaction with NN among its reactants and leaves the product side
unconstrained; `match: "exact"` asks for one whole equation instead.

```text
reactants?: string[]            # non-empty list of non-empty SMILES
products?: string[]             # non-empty list of non-empty SMILES
orientation?: "as_queried" | "opposite" | "any"   # default "any"; each record's
                                #   entry_orientation says how the entry is written
                                #   against the sides searched (null with no side)
match?: "contains" | "exact"    # default "contains" (set containment
                                #   per role; "exact" = whole equation)
family?: string
reaction_ref?: string           # must start with "rxn_"
reaction_entry_ref?: string     # must start with "rxe_"
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>=0, default 0)
limit?: integer (>=1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]              # subset of {species, kinetics,
                                #            transition_states, review, all}
```

Example:

```json
{
  "reactants": ["[OH]", "CC"],
  "products": ["O", "[CH2]C"],
  "include": ["kinetics", "transition_states"],
  "limit": 10
}
```

Output: the server search envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

> **List reads never pick a record.** The search and per-entry read tools below return every matching record in display order (review
> status, newest deposited, id) and no longer take `collapse`; the first record is first in display order, not a recommendation. For
> "give me one", use the `tckdb_select_*` tools. `coverage_temperature_min_k` / `coverage_temperature_max_k` filter nothing: they set the
> window each record's `temperature_coverage` is computed against.

### `tckdb_get_reaction_entry_kinetics`

Fetch kinetics records scoped to a single reaction entry by its public
`rxe_*` ref. First path-handle tool — the ref is injected into the URL
after both prefix and path-safety validation.

```text
reaction_entry_ref: string         # REQUIRED, must start with "rxe_"
quantity?: "rate_coefficient"      # must be this if given (server refuses otherwise)
coverage_temperature_min_k?: number
coverage_temperature_max_k?: number
pressure?: number
model_kind?: string                # validated server-side
level_of_theory_ref?: string       # must start with "lot_"
software?: string
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>=0, default 0)
limit?: integer (>=1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]                 # subset of {provenance, calculations,
                                   #            transition_states, path_search,
                                   #            irc, review, artifacts, all};
                                   # defaults to ["provenance"]
```

Example:

```json
{
  "reaction_entry_ref": "rxe_01HZY3K9X2",
  "coverage_temperature_min_k": 300,
  "coverage_temperature_max_k": 2000,
  "include": ["provenance", "transition_states"]
}
```

Output: the server kinetics envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

### `tckdb_get_species_entry_thermo`

Fetch thermo records scoped to a single species entry by its public
`spe_*` ref.

```text
species_entry_ref: string         # REQUIRED, must start with "spe_"
coverage_temperature_min_k?: number
coverage_temperature_max_k?: number
model_kind?: string                # validated server-side
level_of_theory_ref?: string       # must start with "lot_"
software?: string
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>=0, default 0)
limit?: integer (>=1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]                 # subset of {provenance, calculations,
                                   #            statmech, review, artifacts,
                                   #            all}; defaults to ["provenance"]
```

Example:

```json
{
  "species_entry_ref": "spe_01HZ5K9X2A",
  "coverage_temperature_min_k": 298,
  "coverage_temperature_max_k": 1500,
  "include": ["provenance", "statmech"]
}
```

Output: the server thermo envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

### `tckdb_select_species_entry_thermo`

Ask which stored thermo record of a species entry to use for the gas-phase
formation enthalpy at 298.15 K, and why. Read-only; the browse order of
`tckdb_get_species_entry_thermo` is unchanged.

```text
species_entry_ref: string          # REQUIRED, must start with "spe_"
target: object                     # REQUIRED
  kind: "equilibrium_ensemble" | "single_conformer"
  conformer_group_ref?: string     # "cg_...", required for single_conformer
ordering?: string                  # "ord_...", a stored ordering; absent: the instance default
policy?: "default" | "most_reviewed" | "latest"   # administrative display order only
result_mode?: "all" | "first"      # default "all"
min_review_status?: string
temperature_k?: number             # must be 298.15 if given (server refuses otherwise)
phase?: string                     # must be "gas" if given (server refuses otherwise)
profile?: "exploratory" | "curated"
```

Output: the server response, unchanged. `outcome` and `basis` are the
server's explanation and should be quoted verbatim.
`first_under_ordering` means several records are eligible and the applied
ordering puts one first, by the rule the basis names. `incomparable_alternatives`
means several records tie on every rule of the ordering and none is chosen, and
a `selection` with `administrative: true` is first in display order, not a
method claim. There is no candidate-cap
argument: the cap is fixed by the server. See
`docs/guides/selecting_thermo_for_h298.md`.

### `tckdb_select_reaction_entry_kinetics`

Ask which stored kinetics record of a reaction entry to use for one stated gas-phase rate-coefficient question, and
why. Read-only; the browse order of `tckdb_get_reaction_entry_kinetics` is unchanged.

```text
reaction_entry_ref: string         # REQUIRED, must start with "rxe_"
reactant_side: string[]            # REQUIRED, "spe_..." refs the rate consumes, one per
                                   #   molecule: one whole side of the entry
target: object                     # REQUIRED
  kind: "whole_reaction" | "resolved_channel"
  transition_state_entry_ref?: string   # "tse_...", for a resolved_channel
  network_ref?: string                  # "net_...", with channel_key, for a resolved_channel
  channel_key?: string
coefficient_basis: "elementary_coefficient" | "third_body_kernel" | "composition_effective_coefficient"  # REQUIRED
temperature_min_k: number          # REQUIRED, positive
temperature_max_k: number          # REQUIRED, positive
pressure: object                   # REQUIRED
  kind: "independent" | "high_pressure_limit" | "finite"
  min_bar?: number                 # finite only
  max_bar?: number                 # finite only (equal for a point)
collider?: object                  # required for a finite pressure and a composition-effective coefficient
  components: [{species_ref: "spc_...", mole_fraction?: number}]
policy?: "default" | "most_reviewed" | "latest"   # administrative display order only
mode?: "all" | "first"             # default "all"
min_review_status?: string
phase?: string                     # must be "gas" if given (server refuses otherwise)
profile?: "exploratory" | "curated"
```

Output: the server response, unchanged. `outcome` and `basis` are the server's explanation and should be quoted
verbatim. `incomparable_alternatives` means several determinations are eligible and none is preferred,
`sole_eligible_candidate` is not a comparative accuracy claim, and a `selection` with `administrative: true` is first
in display order, not a method claim. A selection names a determination with every eligible fitted
representation of it, and `disclosures` lists the records that did not compete. There is no candidate-cap or paging argument: the cap is fixed by
the server and this tool never pages the population. See `docs/guides/selecting_kinetics.md`.

### `tckdb_select_network_kinetics`

Ask which stored pressure-dependent solve of a network (or which declared product set of one solve) to use for one
stated gas-phase rate-coefficient question, and why. Read-only; the network browse and evaluation tools are unchanged.

```text
network_ref: string                # REQUIRED, must start with "net_"; the only thing in the URL path
coefficient_basis: "kernel" | "composition_effective"   # REQUIRED
temperature_min_k, temperature_max_k: number            # REQUIRED, positive
pressure_min_bar, pressure_max_bar: number              # REQUIRED, positive
bath: object                       # REQUIRED
  components: [{species_ref: "spe_...", mole_fraction?: number}]
partition: object                  # REQUIRED, states by composition hash
  retained?: [string], eliminated?: [string], lumps?: [[string]]
scope?: "single_channel" | "projected_bundle" | "full_network"   # default single_channel
channel_key?: string               # single channel; a body field, never a path segment
observable?: string                # single channel, e.g. "product_resolved_coefficient"
outputs?: [{channel_key, observable}]   # bundle and full network
degeneracy_applied?: boolean
boundaries?: [{state, kind}]
regime?: {kind?: "time_independent" | "initial_population_restricted", initial_state_hashes?: [string]}
source_composition_hash?, sink_composition_hash?: string
policy?: "default" | "most_reviewed" | "latest"   # administrative display order only
mode?: "all" | "first"             # default "all"
min_review_status?: string
phase?: string                     # must be "gas" if given (server refuses otherwise)
profile?: "exploratory" | "curated"
```

Output: the server response, unchanged. `outcome` and `basis` are the server's explanation and should be quoted
verbatim. `incomparable_alternatives` means several nodes are eligible and none is preferred,
`sole_eligible_candidate` is not a comparative accuracy claim, and a `selection` with `administrative: true` is first
in display order, not a method claim. Integer ids, a candidate cap, bounds and paging arguments are refused: the bounds are the server's (a
422 `network_selection_population_too_large` over one) and this tool never pages the population. See
`docs/guides/selecting_network_kinetics.md`.

### `tckdb_export_selected_network_kinetics`

Serialise one network selection you already made with `tckdb_select_network_kinetics`. Read-only. The server replays the
submitted manifest, re-checks it against its own content under one snapshot, and refuses a stale, forged or incomplete
one with a structured 422.

```text
network_ref: string                # REQUIRED, must start with "net_"; the only thing in the URL path
manifest: object                   # REQUIRED, the server's decision manifest exactly as returned
node_ref: string                   # REQUIRED, the chosen determination ref or "<solve ref>/<product set key>"
representation_refs: [string]      # REQUIRED, exactly one eligible fit ref per member of the node
format?: "native" | "chemkin"      # default "native"; CHEMKIN is forward-only with no thermodynamics
allow_administrative_choice?: boolean   # default false on the server
energy_units?: string              # CHEMKIN only
naming_policy?: "formula" | "public_ref"
profile?: "exploratory" | "curated"
```

Output: the server response, unchanged, or its refusal code (`network_export_manifest_invalid`,
`network_export_manifest_stale`, `network_export_choice_not_allowed`, `network_export_representation_choice_invalid`,
`network_export_unsupported_form`), which should be reported verbatim. Integer ids and any rule or verdict field are
refused here. See `docs/guides/selecting_network_kinetics.md`.

### `tckdb_select_species_entry_calculations`, `tckdb_select_species_entry_conformers`, `tckdb_select_transition_state_entry_evidence`

Structure selection: which stored energy, conformer basin or saddle of ONE entry answers a stated question, and why.
Read-only; browse orders are unchanged. The transition-state tool takes a transition state *entry* (`tse_`), not the
transition-state concept (`ts_`).

```text
<entry ref>: string                 # REQUIRED: species_entry_ref ("spe_") or transition_state_entry_ref ("tse_")
intent?: string                     # recorded_minimum | protocol_coverage (calculations);
                                    # validated_minimum | qualify_evidence | protocol_coverage (conformers);
                                    # validated_saddle | qualify_evidence | protocol_coverage (transition states)
quantity?: string | null            # electronic_energy (default) | zero_kelvin_energy; null only for qualify_evidence
coverage_requirement?: "known_values" | "all_requested_members"
validation_claim?: "local_minimum" | "first_order_saddle" | "higher_order_saddle" | "reactive_connectivity"
min_review_status?, geometry_ref? ("geom_"), member_refs?, recipe?, require_stable_reference?
require_connectivity?: boolean      # transition states only
administrative_policy?, result_mode?, repeat_policy?
profile?: "exploratory" | "curated"
```

Output: the server response, unchanged. Quote its `outcome` and `basis` verbatim: `incomparable_alternatives`
(several cohorts or protocols, none preferred), `unresolved_comparability` and `evidence_conflict` mean nothing was selected, and a
`representative_minimum` is not the minimum of all stored values. Integer ids, `bounds`, `max_candidates`, `manifest_bytes`
and any paging or sort field are refused here; the engineering bounds are the server's and above them it refuses with
a coded 422 (`structure_selection_population_too_large`, `..._evidence_too_large`, `..._traversal_too_deep`,
`..._manifest_too_large`). A deferred quantity (enthalpy, Gibbs energy, barrier, rate) is
`structure_selection_unsupported`. See `docs/guides/selecting_structures.md`.

### `tckdb_species_entry_relative_conformer_energies` and `tckdb_compare_relative_conformer_energies`

Read-only. How much higher or lower in energy each conformer group of one species entry is than the conformer you name, and a
descriptive comparison of two stored protocols on those relative energies. Nothing is stored.

```
species_entry_ref: "spe_..."
reference_conformer_ref: "cg_..."   # required, no default
energy_kind: "electronic_energy" | "zero_kelvin_energy"   # required, no default
certificate: "local_minimum_any_surface" | "local_minimum_on_energy_surface"   # required, no default
level: {level_of_theory_ref ("lot_") | composite_scheme_ref ("csch_")}   # relative energies: required, exactly one ref
candidate, reference: {level: {level_of_theory_ref | composite_scheme_ref}, recipe?}   # comparison: required
pairing: "same_geometry" | "same_basin"   # comparison: required, no default
member_refs? ("cg_"), recipe?, coverage_requirement?, repeat_policy?, min_review_status?, require_stable_reference?, profile?
```

Output: the server response, unchanged. Quote `outcome`, `basis` and `claims.statement` verbatim. Members are ordered by conformer ref
and the order is not a ranking. The comparison is descriptive only (it names no better protocol) and every deviation depends on the
reference conformer you named. See `docs/guides/relative_conformer_energies.md`.

### `tckdb_select_statmech_models`

Statmech selection: which supplied statistical-mechanics model of ONE species entry or transition state entry supports a
stated use, and, with `protocol_coverage`, the qualified whole models in display order (none is preferred). Read-only; browse orders are
unchanged; no computed value is returned.

```text
intent: "qualify" | "protocol_coverage"          # REQUIRED
task: string                                      # REQUIRED: within_basin_thermal, canonical_model, zpe_component, ...
target: object                                    # REQUIRED: {kind: species_entry|transition_state_entry,
                                                  #   species_entry_ref ("spe_") | transition_state_entry_ref ("tse_"),
                                                  #   scope: {...}, isotope_convention, electronic_scope, stereochemical_scope}
observable?, conditions?, population?             # population.model_refs are "sm_" / "smd_" refs
coverage_requirement?, administrative_policy?, result_mode?,
min_review_status?, profile?: "exploratory" | "curated"
```

Output: the server response, unchanged. Quote its `outcome` and `basis` verbatim and read each candidate's `advisory` and the
response `notices`: `imported_parameters_not_revalidated:<role>` and `source_literature_unidentified:<role>` are disclosed
there. TCKDB ranks no model above another, so the answer is the qualified models, a sole eligible model or
`incomparable_alternatives` (listed in display order, none preferred); `evidence_conflict` and every
unresolved outcome mean nothing was selected. Integer ids, `bounds`, `max_candidates`, `manifest_bytes` and any paging
or sort field are refused here; above the server's bounds it refuses with the coded 422
`statmech_selection_bound_exceeded`; a ref that belongs to another entry than the target is the coded 422 `statmech_selection_scope_owner_mismatch`, and a hidden ref is the same 404 as an unknown one. See `docs/guides/selecting_statmech_models.md`.

### `tckdb_get_geometry`

Fetch a molecular geometry payload by its public `geom_*` ref. The
simplest path-handle tool — one required ref and one optional include
list, no filters, no pagination.

```text
geometry_ref: string         # REQUIRED, must start with "geom_"
include?: string[]           # subset of {review, provenance, all}; default []
```

Example:

```json
{
  "geometry_ref": "geom_01HZ7AAA",
  "include": ["provenance"]
}
```

Output: the server geometry payload (atomic symbols + Cartesian
coords; optional review/provenance metadata when requested) propagated
unchanged.

### `tckdb_get_reaction_entry_full`

Composite scientific read for a single reaction entry — species,
kinetics, transition states, and optional calculations / path_search /
IRC / scans / conformers / artifacts / review joined into one document.
No pagination, no collapse, no temperature filters — agents either get
the resource or they don't.

```text
reaction_entry_ref: string         # REQUIRED, must start with "rxe_"
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
include?: string[]                 # subset of {species, kinetics,
                                   #            transition_states, calculations,
                                   #            path_search, irc, scans,
                                   #            conformers, artifacts, review,
                                   #            all};
                                   # defaults to ["species", "kinetics",
                                   #              "transition_states"]
include_review?: "summary" | "full" # default "summary"
```

Example:

```json
{
  "reaction_entry_ref": "rxe_01HZY3K9X2",
  "include": ["species", "kinetics", "transition_states", "calculations", "irc"]
}
```

Output: the server full-response envelope propagated unchanged.

### `tckdb_search_thermo`

Chemistry-first thermo search. Find thermo records starting from
SMILES / InChI / formula or a public species ref, without first running
`tckdb_search_species` to get a `spe_*` handle. Complements
`tckdb_get_species_entry_thermo`.

At least one identity discriminator is **required**: `smiles`, `inchi`,
`inchi_key`, `formula`, `species_ref`, or `species_entry_ref`.
Modifier-only requests (temperature/model/review filters alone) are
rejected to avoid unbounded scans.

```text
smiles?: string
inchi?: string
inchi_key?: string
formula?: string
charge?: integer
multiplicity?: integer
electronic_state_kind?: string
species_entry_kind?: string
species_ref?: string                 # must start with "spc_"
species_entry_ref?: string           # must start with "spe_"
coverage_temperature_min_k?: number (> 0 K)
coverage_temperature_max_k?: number (> 0 K)     # min <= max if both provided
model_kind?: "nasa" | "points" | "scalar"
level_of_theory_ref?: string         # must start with "lot_"
software?: string
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>= 0, default 0)
limit?: integer (>= 1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]                   # subset of {provenance, calculations,
                                     #            artifacts, review, all};
                                     # defaults to ["provenance"]
```

Example by SMILES:

```json
{"smiles": "CCO", "coverage_temperature_min_k": 298, "coverage_temperature_max_k": 1500}
```

Example by InChIKey:

```json
{"inchi_key": "LFQSCWFLJHTTHZ-UHFFFAOYSA-N", "include": ["provenance", "calculations"]}
```

Example by `spe_` ref:

```json
{"species_entry_ref": "spe_01HZ5K9X2A", "model_kind": "nasa"}
```

Integer-ID fields (`species_id`, `species_entry_id`, `thermo_id`,
`level_of_theory_id`, `calculation_id`) and `include=internal_ids` are
not accepted — use the corresponding `*_ref` handles.

Output: the server search envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

### `tckdb_search_kinetics`

Chemistry-first kinetics search. Find kinetics records starting from
reactant/product SMILES, a reaction family, or a public reaction ref —
without first running `tckdb_search_reactions` to get an `rxe_*` handle.
Complements `tckdb_get_reaction_entry_kinetics`.

At least one identity discriminator is **required**: `reactants`,
`products`, `reaction_ref`, `reaction_entry_ref`, or `family`. Modifiers
alone (`orientation`, `match`, temperature/pressure, model_kind, review
filters) are rejected to avoid unbounded scans.

```text
reactants?: string[]                 # non-empty SMILES list
products?: string[]                  # non-empty SMILES list
orientation?: "as_queried" | "opposite" | "any"   # modifier; default "any"
match?: "contains" | "exact"         # modifier; default "contains"
family?: string
reaction_ref?: string                # must start with "rxn_"
reaction_entry_ref?: string          # must start with "rxe_"
coverage_temperature_min_k?: number (> 0)
coverage_temperature_max_k?: number (> 0)       # min <= max if both provided
pressure?: number (> 0)
model_kind?: "arrhenius" | "modified_arrhenius"
level_of_theory_ref?: string         # must start with "lot_"
software?: string
min_review_status?: string
include_rejected?: boolean
include_deprecated?: boolean
offset?: integer (>= 0, default 0)
limit?: integer (>= 1, capped at TCKDB_MCP_MAX_LIMIT)
include?: string[]                   # subset of {provenance, calculations,
                                     #            artifacts, review, species,
                                     #            transition_states, path_search,
                                     #            irc, all};
                                     # defaults to ["provenance"]
```

Example by reactants/products:

```json
{
  "reactants": ["[OH]", "CC"],
  "products": ["O", "[CH2]C"],
  "coverage_temperature_min_k": 300,
  "coverage_temperature_max_k": 2000,
  "include": ["provenance", "transition_states"]
}
```

Example by `rxe_` ref:

```json
{"reaction_entry_ref": "rxe_01HZY3K9X2", "model_kind": "arrhenius"}
```

Example by family:

```json
{"family": "H_Abstraction", "include": ["species", "transition_states"]}
```

Integer-ID fields (`reaction_id`, `reaction_entry_id`, `species_id`,
`species_entry_id`, `kinetics_id`, `level_of_theory_id`, `calculation_id`)
and `include=internal_ids` are not accepted — use the corresponding
`*_ref` handles.

Output: the server search envelope (`request`, `pagination`, `records`,
`review_summary`) propagated unchanged.

## What this package does NOT expose

By design — adding any of these requires an explicit spec amendment, not
a config flag.

- ❌ Raw SQL, query-string passthrough, or generic endpoint dispatch
- ❌ `/api/v1/uploads/*` and `/api/v1/submissions/*` (write surface)
- ❌ `/auth/*` (login, register, API-key management)
- ❌ Admin, moderation, curation, or review-action tools
- ❌ Bulk export
- ❌ Artifact / output-file download
- ❌ `include=internal_ids` (DB integer IDs)
- ❌ Integer-ID inputs — agents pass `*_ref` handles only

## Architecture

The MCP server talks **HTTP** to the TCKDB FastAPI backend. It does not
query Postgres directly, does not import backend services or ORM
models, and contains no chemistry logic. The HTTP boundary enforces
visibility, auth, and review-status policy server-side; the MCP is a
thin agent-facing wrapper.

```
Agent host (Claude, ARC, …)
        │  MCP stdio
        ▼
tckdb_mcp.server
        │  validates input, dispatches tools
        ▼
tckdb_mcp.http_client (httpx)
        │  HTTP + X-API-Key
        ▼
TCKDB FastAPI  ──►  Postgres
```

### Why not `tckdb-client` yet?

The first slice uses an internal ~80-line `httpx` wrapper rather than
the existing [`clients/python`](https://github.com/TCKDB/TCKDB/tree/main/clients/python)
package. Two reasons:

1. `tckdb-client.health()` calls `{base_url}/health`. With the
   documented base URL of `http://host/api/v1` this resolves to
   `http://host/api/v1/health` — but health is root-mounted at
   `http://host/health`.
2. The MCP now covers many current scientific read/search endpoints.
   Keeping the wrapper local avoids coupling this integration to
   broader client generation until those surfaces settle.

The long-term plan is still to depend on `tckdb-client`. Revisit when
it supports root-relative health checks and the full scientific read
surface used here.

## Troubleshooting

Common setup issues and the first things to check.

### `tckdb_health` fails with `network_error` or `timeout`

The MCP can't reach the TCKDB API at all.

- Is the API actually running? Hit it directly:
  `curl http://127.0.0.1:8010/health` (substitute your `TCKDB_BASE_URL`'s
  host/port).
- Is `TCKDB_BASE_URL` correct? Health is mounted at server root, but
  the env var must still include the `/api/vN` suffix because scientific
  endpoints expect it. The MCP strips the suffix only for `/health`.
- If the API is remote, check the network path: firewall, VPN, SSH
  tunnel, port forward, TLS cert validity.

### `tckdb_health` works but every search returns 0 records

The wiring is fine; the data isn't there.

- The database may simply be empty (fresh local dev DB, freshly migrated
  test instance).
- Your query may not match: try fewer constraints. For chemistry
  identifiers, try a SMILES that's definitely in the dataset.
- Confirm you're pointing at the right deployment — `TCKDB_BASE_URL`
  may be pointing at a different instance than you expect.

### Server returns `auth_required` (401) or `forbidden` (403)

The deployment requires authentication for the call you made.

- Set `TCKDB_API_KEY` to a valid API key from the deployment operator
  and restart the agent host so it re-spawns the MCP with the new env.
- The MCP forwards the key as `X-API-Key`. Scientific reads are public
  on local dev; hosted deployments may gate them.
- Check the key hasn't been revoked or expired.

### MCP returns `invalid_input` before reaching the server

The MCP validated something client-side. The error `detail` says
which field. Common causes:

- You passed an integer ID (e.g. `species_id: 42`). Use the public
  `*_ref` form instead (`species_ref: "spc_…"`).
- You passed an `include` token that's legal for a sibling endpoint
  but not this one (`statmech` on `tckdb_search_thermo`,
  `transition_states` on `tckdb_get_species_entry_thermo`, etc.). The
  error lists the legal tokens for this tool.
- A search tool was called with only modifiers (e.g. `coverage_temperature_min_k`
  alone) and no identity discriminator. Add at least one of
  `smiles`/`inchi`/`inchi_key`/`formula`/`species_ref`/`species_entry_ref`
  (species and thermo searches) or
  `reactants`/`products`/`reaction_ref`/`reaction_entry_ref`/`family`
  (reaction and kinetics searches).
- A ref started with the wrong prefix or contained a path-unsafe
  character (`/`, `?`, `#`, `&`, whitespace).

### The MCP starts but the agent host doesn't list the tools

The host can't find or spawn the MCP binary.

- Confirm `tckdb-mcp` is on the PATH used by the host. The console
  script lives in the same Python environment's `bin/` (or `Scripts/`
  on Windows) directory where you ran `pip install`.
- If the host runs in a different shell/env than you installed into,
  prefer the Python-module config form: `"command": "python", "args":
  ["-m", "tckdb_mcp.server"]`, with the full path to the right
  `python` interpreter if needed.
- Check the host's MCP logs (most hosts surface MCP subprocess
  stderr); the MCP itself logs startup to stderr.
- Restart the host process after any config edit.

### Tests fail with `ModuleNotFoundError: tckdb_mcp`

The test bootstrap puts `src/` on `sys.path` via `conftest.py`. If
that's not enough — for example, you're running pytest from outside
the `integrations/mcp/` directory and the conftest didn't fire — do
the editable install: `pip install -e "integrations/mcp[test]"`.

## Tests

```bash
python -m pip install -e "integrations/mcp[test]"
pytest integrations/mcp/tests
```

Tests mock the HTTP transport via `httpx.MockTransport` — no live
backend is required. The HTTP-mode tests need the `mcp` SDK, which the
install above provides; without it they are skipped locally and fail on CI.

## Error envelope

Every tool error surfaces as:

```json
{
  "code": "<stable_token>",
  "detail": "<human-readable, safe>",
  "http_status": 422
}
```

Stable codes: `invalid_input`, `auth_required`, `forbidden`,
`not_found`, `conflict`, `rate_limited`, `service_unavailable`,
`timeout`, `network_error`, `internal_error`. Raw `httpx` exceptions
and DB integer IDs are never surfaced to the agent.
