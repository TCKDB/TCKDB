# TCKDB over HTTP

For when the MCP tools are not connected, and for what they do not cover: listing orderings, the full method filters on
a search, name search, decision manifests, exports and releases.

- **Base URL:** `https://<instance>/api/v1`. Ask the user for the instance if they have not named one. `GET /health`
  checks it.
- **Key:** `X-API-Key: tck_...`, read from the environment (`TCKDB_API_KEY`) so that it stays out of the conversation
  and out of files. Many instances allow reads without one.
- **Encoding:** send SMILES with `curl -G --data-urlencode "smiles=[CH3]"`. Repeat `reactants` and `products` once per
  molecule.
- **Python:** the `tckdb-client` package has a method for most routes (`search_thermo`, `export_cantera`).

The `_id` in a path also takes the public ref.

| Need | Route |
|---|---|
| Species by structure, by name | `GET /scientific/species/search`, `GET /scientific/species/name-search?q=` |
| Reactions, thermo, kinetics | `GET /scientific/reactions/search`, `GET /scientific/thermo/search`, `GET /scientific/kinetics/search` |
| All thermo of an entry, all rates of an entry | `GET /scientific/species-entries/{species_entry_id}/thermo`, `GET /scientific/reaction-entries/{reaction_entry_id}/kinetics` |
| Select thermo | `POST /scientific/species-entries/{species_entry_ref}/thermo/select` |
| Select a rate | `POST /scientific/reaction-entries/{reaction_entry_ref}/kinetics/select` |
| Published orderings, with their rules in words | `GET /scientific/selection-orderings` |
| Export a mechanism | `POST /scientific/export/chemkin`, `POST /scientific/export/cantera` |
| Citable releases | `GET /scientific/releases` |

The bodies take the same fields as the MCP tools. `profile` and `include_reference` go in the query string.

Smallest thermo selection:

```bash
curl -X POST "$TCKDB_BASE_URL/scientific/species-entries/spe_.../thermo/select" \
    -H "Content-Type: application/json" \
    -d '{"target": {"kind": "equilibrium_ensemble"}, "filters": {"method_family": ["composite", "wavefunction"]}}'
```

Smallest rate selection:

```json
{
  "reactant_side": ["spe_...", "spe_..."],
  "target": {"kind": "whole_reaction"},
  "coefficient_basis": "elementary_coefficient",
  "temperature_min_k": 500,
  "temperature_max_k": 1500,
  "pressure": {"kind": "high_pressure_limit"}
}
```

- `target.kind`: `whole_reaction`, or `resolved_channel` with a `transition_state_entry_ref`, or with a `network_ref` and
  `channel_key`.
- `coefficient_basis`: `elementary_coefficient`, `third_body_kernel` (still to be multiplied by a collider
  concentration) or `composition_effective_coefficient` (already evaluated for a mixture).
- `pressure.kind`: `independent`, `high_pressure_limit`, or `finite` with `min_bar` and `max_bar`.
- `collider`, needed for a finite pressure: `{"components": [{"species_ref": "spc_..."}]}`. A mixture gives each
  component a `mole_fraction`, summing to 1.

**Keeping a decision.** Add `/manifest` to a select route to get a record of the decision, for the user to keep with
their work. It is made from the data as it stands now.

## Exporting a mechanism

Needs a curator or admin key. Without one, offer the user the chosen records so that they can build the file themselves,
or suggest that they ask the instance's curators. The body is a `seed` plus the records to use:

```json
{
  "seed": {"reaction_refs": ["rxe_..."]},
  "thermo_refs": ["thm_..."],
  "kinetics_refs": ["kin_..."],
  "ordering": "ord_...",
  "energy_units": "kj/mol"
}
```

- A file holds one record per species or reaction. Where several fit, the export is refused with
  `export_selection_ambiguous`, which lists them. Put the choice to the user, then name it in `thermo_refs`,
  `kinetics_refs` or `transport_refs`.
- `ordering` settles thermochemistry only. A tie, a rate or transport still has to be named.
- Only approved records are exported unless `min_review_status` says otherwise (`not_reviewed`
  admits all but rejected and deprecated ones). Ask before lowering it.
- Check each record before offering it. Thermochemistry with no stated `thermodynamic_target` or enthalpy reference, and
  a rate with no stated `direction`, are left out even when the request names them. A reaction is also left out when one
  of its species has no usable thermochemistry.
- Transport is written where it is stored; `"include_transport": false` leaves it out.
- Read `gaps` in the zipped `manifest.json` and tell the user what was left out and why.

More: <https://tckdb.github.io/TCKDB/>.
