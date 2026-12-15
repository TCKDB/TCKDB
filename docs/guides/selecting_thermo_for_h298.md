# Selecting a thermo record for the 298 K formation enthalpy

This page is for readers who need one formation enthalpy
at 298.15 K, and for depositors who want to know when a deposit
can take part. It describes the selection endpoint, what each answer means,
and what the endpoint refuses to claim.

In plain terms: a species entry can hold many thermo records from different
sources. Browsing lists them in a fixed display order (review rank, then newest
deposited). Selection is a
separate, opt-in question: "which of the records can answer this exact
quantity, and what is the situation among them?" Eligible records are then ordered by a stored, versioned
ordering. The ordering only orders eligible records. It changes no value, and
records it cannot separate stay a tie.

## What it is, and what it is not

- **Read-only.** Nothing is stored, no curator endorsement is created or
  changed, and no record is edited.
- **Opt-in.** `GET /scientific/species-entries/{ref}/thermo` is unchanged.
  It lists every record in display order and never picks one: `collapse` and `selection_policy` are
  refused there (422 `browse_parameter_removed`, which points here). `coverage_temperature_min_k` does not turn selection on.
- **One quantity.** Gas-phase formation enthalpy at 298.15 K. Heat capacity
  intervals, entropy, coherent H/S/Cp sets and export are not covered.
- **Not a recommendation.** A curator or a dataset release recommends
  records. An ordering says which eligible record comes first under its rules; it is not a claim that the record
  is the best possible value.

## The request

`POST /api/v1/scientific/species-entries/{species_entry_ref}/thermo/select`

The path takes a public `spe_...` ref. An integer id is refused. The body:

```json
{
  "target": { "kind": "equilibrium_ensemble" },
  "policy": "default",
  "ordering": "ord_...",
  "result_mode": "all",
  "min_review_status": "approved"
}
```

| Field | Meaning |
| --- | --- |
| `target` (required) | `equilibrium_ensemble`, or `single_conformer` with `conformer_group_ref` (`cg_...`, a group of the same species entry). A record only competes when it declared the same target. |
| `quantity`, `temperature_k`, `phase` | Optional. If given they must be `formation_enthalpy_298k`, `298.15` and `gas`. Anything else is refused with 422, never changed (`thermo_selection_condition_conflict`). |
| `policy` | An administrative display order, never a method claim: `default` (default) and `most_reviewed` order by review rank then newest deposited; `latest` by newest deposited. It orders the display and the records inside one tier of the ordering. `method_preferred` was retired and is refused. |
| `ordering` | Optional. The `ord_...` ref of a stored ordering (see "Orderings"). Absent: the instance default. An unknown ref is a 404 and a ref of another kind is refused. |
| `result_mode` | `all` (default) returns the whole assessment. `first` additionally names one record where the outcome supports one (see below). |
| `min_review_status` | Optional review floor, applied on top of the read profile's floor. The stricter of the two wins. |

The read profile is the usual `?profile=exploratory|curated` query
parameter. There is no candidate cap field: the cap is fixed at 500 visible
candidates.

`POST .../thermo/select/manifest` takes the same body and returns the
decision manifest instead of the typed response (see "Replaying a decision").

## What each outcome means

`outcome` is the selection basis. Quote it, and `basis`, as written.

| Outcome | Meaning | `selection` |
| --- | --- | --- |
| `first_under_ordering` | More than one record is eligible and the applied ordering puts one first. `basis` names the first rule that separated it from the next tier. | That record, with `basis: first_under_ordering` and `administrative: false`. |
| `incomparable_alternatives` | More than one record is eligible and the first tier of the ordering holds several that tie on every rule. They are listed in one front, in display order. | `null` for `result_mode=all`. For `first`, the first record in display order, with `basis: administrative_first` and `administrative: true`. |
| `sole_eligible_candidate` | Exactly one record is eligible. | That record. It is the only one found, not a claim that it is the best possible value. |
| `no_applicable_candidate` | No record is eligible for this request. | `null`. |

More than 500 visible records is not an outcome but a refusal: 422
`thermo_selection_population_too_large`. Nothing is assessed, because an answer
picked from part of the population would say nothing about the rest. Only
records visible under the caller's read profile and review floor are counted,
so the refusal cannot reveal records the profile hides; `min_review_status` or
`profile=curated` narrows the population.

An `administrative_first` choice is a convenience for a caller who needs one
record regardless: it is the first record in display order. It is not a claim
that the record is better, preferred or recommended.

## How a record qualifies

Each visible record is assessed on its own. Its status is one of:

- **applicable**: it can supply this quantity (a finite stored value, an exact
  298.15 K point, or a NASA-7 or NASA-9 fit that covers 298.15 K). It must be
  gas phase, declare formation from the elements as its enthalpy reference,
  and declare the same target as the request.
- **incompatible**: something is known to be wrong (another phase or target,
  no enthalpy, a fit that excludes 298.15 K, a failed validation).
- **unsupported**: it may hold the answer in a form this release does not
  evaluate (a Wilhoit fit alone).
- **unresolved**: a needed fact was never recorded.

Only applicable records with no blocking finding compete. Rejected and
deprecated records never compete. Unresolved and unsupported records are
listed under `disclosures`, because they might compete if their missing facts
were recorded.

## Orderings

An ordering is a named, versioned, append-only list of rules from a closed
vocabulary. Rules apply in order, and a later rule only separates records every earlier rule
left equal. There is no rule that reads a database id, so a tie stays a tie.

| Rule | What it reads |
| --- | --- |
| `review_rank` | Approved before the rest; `not_reviewed` and `under_review` rank together. |
| `method_group` | The method group of the record's energy level of theory, in tiers, best tier first. |
| `deposited_at` | Newest or oldest deposited first. |

`GET /scientific/selection-orderings` lists the published orderings and
`GET /scientific/selection-orderings/{ordering_ref}` reads one, with its rules, its digest and a sentence per
rule. There is no write route: a new version is a new row.

The instance default is `tckdb_default` version 1: review rank, then method group, then newest deposited. Its method
group tiers, best first, are `cc_benchmark` with `cc_standard`; `multireference`; `coupled_cluster_high_t1`;
`composite`; `composite_unvalidated`; `dft_bac`; `dft` with `correlated_wavefunction`; `semiempirical`; `unclassified`.

- The method group comes from the energy level of theory the record's sources supply, by the same classification
  the outlier check uses. A record with no readable energy level is `unclassified`.
- `dft_bac` also holds a correlated wavefunction method (MP2 and kin) with a bond correction. Hartree-Fock and the
  active-space reference-only methods (CASSCF, MCSCF, RASSCF) are `semiempirical`. QCISD(T), BD(T) and full CI are
  `cc_standard`; G3, G3X, G4 and CBS-APNO are `composite`.
- The groups are a coarse family order. CCSD(T)-class methods (`cc_benchmark` and `cc_standard`) share the first tier in
  `tckdb_default` whatever their basis set or PNO threshold; within a tier nothing is compared and the next rule decides.
  In `tckdb_default` the finer split (`cc_benchmark` against `cc_standard`) sets only the outlier tolerance; a stored
  ordering may place the two in different tiers.
- `coupled_cluster_high_t1` is a key of the ordering only. A closed-shell `cc_benchmark` or `cc_standard` record whose
  energy calculation carries the T1 warning (T1 above 0.02) takes it, so it ranks below `multireference` and above
  `composite`. An open-shell record is never moved.
- An ordering never makes a record eligible and never changes or hides a value. Each candidate shows what each
  rule read on it (`ordering_values`) and its tier (`ordering_tier`).
- A record's declared protocol and linked levels are shown on each candidate as facts. The protocol label never
  ranks.

## Visibility

The same visibility rules as the other `/scientific/` reads apply.

- Under `profile=curated` the floor is `approved`. Records below the effective
  floor, including rejected and deprecated ones, are not listed anywhere in
  the response or the manifest, and the entry's total record count is replaced
  by the visible count so the difference cannot be recovered
  (`excluded_by_review_withheld` is `true`).
- Under `profile=exploratory` records excluded by the floor are listed by
  public ref with their review status and reason (`below_review_floor` or
  `terminal_review_status`), because each is already reachable through the
  ordinary read endpoints.
- `required_source_withdrawn` (curated only) is the reason for an approved record whose required source is rejected or
  deprecated. Such a record is not a candidate and is not listed anywhere in the response or the manifest.
- `review.effective_floor` always says which floor was applied.
- A reference-tier record (one whose stored evidence basis is not `calculations_with_outputs`, or that has no review row) is never a candidate and is not listed in
  `excluded_by_review`. `reference_tier.not_shown` counts those the request's own filters and review options would
  have admitted, under either profile. `include_reference` does not apply to a selection
  (`reference_tier.include_reference` is `not_applicable`).

## Replaying a decision

`POST .../thermo/select/manifest` downloads the decision manifest: the normalised
request, the effective floor, every assessed candidate with its normalised
inputs, the applied ordering with its rules and digest, the fronts and the administrative order.
It holds public refs only, and records the read profile it was made under. The decision can be recomputed from it with no
database (`app.services.thermo_selection.replay_decision`). A manifest made
under a format, policy, assessment or rule vocabulary version the running server does not carry, or whose
recorded ordering no longer matches its digest, is refused rather than replayed under another.

## From the client and the MCP server

```python
from tckdb_client import TCKDBClient

with TCKDBClient("https://example.org/api/v1") as client:
    result = client.select_species_thermo(
        "spe_...", target={"kind": "equilibrium_ensemble"}
    )
    print(result["outcome"], result["basis"])
    if result["selection"]:
        print(result["selection"]["thermo_ref"])

    named = client.list_selection_orderings()["records"][0]["ordering_ref"]
    result = client.select_species_thermo("spe_...", target={"kind": "equilibrium_ensemble"}, ordering=named)
```

The MCP tool is `tckdb_select_species_entry_thermo`. It takes the same
fields except `ordering`, accepts public refs only, and returns the server's response
unchanged. An agent that reports a result should quote `outcome` and `basis`
verbatim.

## For depositors

A record can answer a selection only if it declares its target (see
[`depositing_a_thermo_record.md`](depositing_a_thermo_record.md)). Declaring a
protocol makes the record's method visible to readers; it does not rank it. The method group an ordering reads
comes from the energy calculation linked to the record.
Records deposited without a target remain valid and visible; they are reported
as unresolved, never as lower quality. Declarations on an approved
record cannot be edited, so correcting one goes through the usual
replacement and supersession process.
