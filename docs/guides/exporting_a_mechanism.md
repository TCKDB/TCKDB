# Exporting a mechanism

TCKDB writes a mechanism in two formats. Both take the same request, make the
same selection of records and apply the same rules: a record one format
leaves out, the other leaves out too, with the same gap in the manifest. The
few records one format cannot express are listed under
[what differs between the formats](#what-differs-between-the-formats).

| Route | Archive contents |
|---|---|
| `POST /api/v1/scientific/export/chemkin` | `chem.inp`, `therm.dat`, `tran.dat` (when transport is written), `manifest.json` |
| `POST /api/v1/scientific/export/cantera` | `mechanism.yaml`, `manifest.json` |

Both routes need a curator or admin account.

## The request

```python
import os

from tckdb_client import TCKDBClient

with TCKDBClient(os.environ["TCKDB_BASE_URL"], api_key=os.environ["TCKDB_API_KEY"]) as client:
    archive = client.export_cantera(
        {"reaction_refs": ["rxe_..."], "species_refs": ["spe_..."]},
        thermo_refs=["thm_..."],      # only where a species has several thermo records
        kinetics_refs=["kin_..."],    # only where a reaction has several kinetics records
        ordering="ord_...",           # optional, thermo only: a stored ordering for the species left unnamed
        energy_units="kj/mol",        # cal/mol (default), kcal/mol, j/mol, kj/mol, k
    )
with open("tckdb_cantera_export.zip", "wb") as fh:
    fh.write(archive)
```

`export_chemkin` takes the same arguments.

`energy_units` is the unit of every activation energy in the file, and the
file names it: in the `REACTIONS` line of `chem.inp` and in the `units` block
of `mechanism.yaml`. The CHEMKIN words `cal/mole`, `kcal/mole`,
`joules/mole`, `kjoules/mole` and `kelvins` are accepted for the same five
units, in any letter case. Any other value is refused with 422
`export_energy_unit_unknown`; `context.accepted` lists the accepted values.

A mechanism holds one thermo, one transport and one kinetics record per
species or reaction, and TCKDB does not pick one on its own. Where there are
several candidates the request is refused with 422 `export_selection_ambiguous`,
which lists every candidate; name the one you want in `thermo_refs`,
`transport_refs` or `kinetics_refs` and send the request again. The
`select_*` methods of the client show the evidence behind each candidate.

### Naming an ordering for thermo

A request may instead name a stored ordering in `ordering`, the `ord_...` ref of
one of `GET /api/v1/scientific/selection-orderings`. It applies to thermo only.
For each species that has several thermo candidates and whose candidates you did
not name in `thermo_refs`, the export ranks the candidates it can write with the
ordering and writes the one the ordering puts first. The ranking uses the same
ordering kernel as `POST .../thermo/select`; which candidates take part is set
out under "Which candidates are ranked". Without `ordering` nothing changes: the
request is refused as above.

- **A tie is still refused.** When several candidates tie on every rule of the
  ordering, the request is refused with 422 `export_selection_ambiguous`. The
  entry in `context.ambiguous` then carries `tied_refs`, the candidates tied in
  the first tier, and `ordering`, the ordering's ref, name and version. Name one
  of them in `thermo_refs`.
- **A named ref wins.** A species with a candidate in `thermo_refs` takes that
  record whatever the ordering ranks first.
- **Kinetics and transport are not ordered.** Several candidates still need
  `kinetics_refs` or `transport_refs`.
- **Which candidates are ranked.** The ones the export holds for the species
  (at or above `min_review_status`, equilibrium ensemble with a stated enthalpy
  reference), narrowed twice before the ordering is applied. First, a candidate
  the format cannot write is dropped, by the check the writer applies when it
  writes the species: for CHEMKIN a candidate without a valid NASA-7 block, for
  Cantera one with neither a valid NASA-7 nor NASA-9 block, and for both a
  candidate that is not gas phase at 1 atm. Second, the select endpoint's
  record-level eligibility exclusions are applied, by the same code: a
  candidate whose evidence evaluation hard-fails, and one with a confirmed
  finding about a source calculation, is dropped. The select endpoint's
  H298-specific rules are not applied (whether a record can answer H298 for a
  target, and its declared phase and target as that question reads them),
  because the export writes a whole polynomial record, not the H298 scalar.
  What remains is ordered. If one candidate remains it is written, and the
  manifest records it with outcome `sole_eligible_candidate`. If none remains,
  the species is refused or gapped exactly as it is without an ordering. The
  manifest lists each dropped candidate under `not_ranked`.
- **A bad ref is refused first.** An unknown `ord_...` ref is 404
  `handle_not_found`, another kind of ref is 422 `handle_type_mismatch` and a
  string that is not a ref is 422 `invalid_handle`. The ordering is resolved
  before the records are read, and there is no fallback to the instance default.

An additive kinetics component is one term of a summed rate, not the reaction's rate, so neither format writes
one and it is not a candidate: a reaction with a complete record and components writes the complete record, a
reaction with only components is a `kinetics` gap with `reason_code` `additive_component_not_total_rate`, and a
component named in `kinetics_refs` is refused with 422 `export_ref_unmatched`. Components left out beside a written
complete record are listed as a `kinetics_additive_left_out` gap, and a reaction whose complete records are all
reference tier keeps the `only_reference_tier` gap, with the left-out components named in its detail. A
reference-tier component is not counted in `reference_tier` and is not offered to name: a reaction whose reference-tier
records are all components is the `additive_component_not_total_rate` gap.

The NDJSON export lists every qualifying kinetics record, so a component appears there; each kinetics record states its
`representation_role` (`additive_component`, `complete`, or `null` when none is declared), and a component is one term of
a sum, never the reaction's rate. The ML reaction export writes every record that is not an additive component: it leaves components out of
`kinetics[]` and counts them in `export_summary.counts.kinetics_additive_components_left_out`.

A reaction is written as a rate in one direction. A kinetics record that
states no direction is written as no reaction and listed as a
`kinetics_direction` gap. When no record in the export states a direction the
request is refused with 422 `export_no_reaction_direction`. Both formats
refuse the same requests with this code.

A mechanism file with no species does not load. When no species in the
export has thermo the format can state, the request is refused with 422
`export_no_species_entry`; `context.species` counts the species of the export.
A file with species and no reaction is returned.

## What is left out

A species entry in a mechanism file is its thermo. A species is left out of
every file of the export, with a gap, when:

- it has no thermo record, or its structure gives no composition;
- it is a free electron, which this export does not write;
- its thermo is not gas phase at a reference pressure of 1 atm (1.01325 bar);
- its thermo has no fit the format holds, or the fit is incomplete.

A thermo record is left out before the one-record-per-species choice, with a
`thermo` gap that names it (`thermo_ref`) and gives a `reason_code`, when its
target is not the equilibrium ensemble or it states no enthalpy reference
(formation from the elements). The choice is then among the records left:

- `thermo_single_conformer_not_exported`: its target is `single_conformer`;
- `thermo_target_not_stated`: it states no target;
- `thermo_enthalpy_reference_not_stated`: it states no enthalpy reference.

A record with two of these reasons gives the first in the order above, and
its `detail` states each. A species whose records are all left out is a
species with no thermo record. A request that names a left-out record in
`thermo_refs` is not refused for it; the record is a gap like any other.

A reaction is left out, with a `kinetics` gap, when:

- a participant or a third-body collider has no species entry in the file;
- a side of the reaction has no participant;
- it has collider efficiencies and no third body, or it is a third-body PLOG
  or Chebyshev rate;
- it is a Troe rate without alpha, T3 and T1, or an SRI rate without a, b and
  c or with only one of d and e;
- it is a fall-off rate whose low-pressure A has no stored unit. The unit of
  the high-pressure A is of another order and is not used for it;
- a mechanism reader refuses it, which would make the whole file unloadable:
  a fall-off rate whose high- and low-pressure A have opposite signs, and a
  PLOG rate that is not positive at one of its pressures;
- a parameter is missing or not finite.

A transport record of a species with no entry is a `transport` gap. When
transport is written for some species of the file, every species of the file
with no transport record is a `transport` gap too.

Written with an assumption, each a `kinetics_units_assumed` gap:

- An Arrhenius A with no stored unit, written as the mol, cm, s value.
- Chebyshev coefficients with no stored unit, written as mol, cm, s values.

Written after a conversion:

- Every A, to mol, cm, s.
- Chebyshev coefficients stored for a rate in other units. The series is of
  log10 k, so the logarithm of the unit factor is added to its first
  coefficient. Both files hold the converted fit to a relative 1e-12 of the
  stored one, in every unit TCKDB stores a rate in.

Isotope labels are not written: the species is written with its elements and
a `composition` gap says the labels were dropped. A missing activation energy
is written as zero.

A third-body collider is written under the name its species has in the file.
No file of an export contains a database id.

## Reference-tier records

A reference-tier record is a thermo, transport or kinetics record whose stored evidence basis is not calculations with
output files: a value deposited with no calculation behind it, such as one imported from a mechanism file. No export
includes one by default, under either read profile, and none picks one.

- **Left out and counted.** `manifest.reference_tier` (CHEMKIN and Cantera) and the `reference_tier` of the NDJSON
  header and trailing `export_summary` and of the ML `export_summary` are `{not_shown, counted: "records",
  include_reference}`. `not_shown` counts the distinct reference-tier records at or above `min_review_status` that the
  export left out. The default `min_review_status` is `approved` and a reference-tier record is never approved, so the
  count is 0 there; lower the floor to see it. `include_reference` is `named_records` for CHEMKIN and Cantera, where a
  record can be named, and `not_applicable` for NDJSON and ML, where it cannot.
- **A subject with only reference-tier records** has no record to write: a `thermo` or `kinetics` gap with
  `reason_code` `only_reference_tier`. When no species can be written for that reason,
  `export_no_species_entry` carries `species_with_only_reference_thermo`, and lowering the floor does not help.
- **Naming one.** A reference-tier ref in `thermo_refs`, `transport_refs` or `kinetics_refs` is refused with 422
  `export_ref_reference_tier` (`context.reference_refs`, `context.include_with`) unless the request is sent with the
  `include_reference=true` query parameter. It is not a body field; a body `include_reference` is refused. The switch
  admits only what is named, and the review floor applies to a named record as to any other, so a named
  reference-tier record needs `min_review_status` lowered as well (otherwise `export_ref_unmatched`).
- **Marked.** A named reference-tier record is written with `tier=reference` and its `literature=<ref>` on its own comment line:
  the species comment of `therm.dat` and `chem.inp`, the `! <kinetics ref>` line of `chem.inp`, the `tran.dat`
  species comment, and the `note` of the Cantera species, transport and reaction. A file that holds one opens with a
  comment line counting them. Never on a data line, so the cards and rate lines are those of an unmarked export.
- **Listed.** `manifest.reference_records` has one entry per such record the files hold (`record_kind`, `ref`,
  `subject_ref`, `reported_as`, `evidence_basis`, `literature_ref`, `literature_doi`); it is `[]` when none was named.
  `manifest.licenses` covers it like every packaged record.
- **ML exports** leave reference-tier thermo and kinetics out. A participant with one scientific and one
  reference-tier thermo has one candidate, so `delta_h298` is summed from the scientific record.

## The manifest

`manifest.json` states what was written and what was not:

- `records`: `named` for CHEMKIN and Cantera, because the records are the ones
  the request named or, for thermo, the ones a stored ordering the request named
  decided; `all_matching` for the formats that write every qualifying record.
- `counts.reaction_lines`: reactions written. A sum of Arrhenius terms writes
  one reaction per term.
- `gaps`: one entry for each species or reaction that is missing or
  incomplete in the file, with its ref, a `kind` and the reason.
- `counts.gaps_by_kind`: the gaps counted by kind.
- `transport` (Cantera) or `transport_file` (CHEMKIN): `written`, and when
  it is false a `reason_code` and `reason`. The Cantera block also has
  `phase_model`. Neither block counts species; a species whose transport is
  missing is a `transport` gap.
- `reference_tier` and `reference_records`: see Reference-tier records.
- `thermo_ordering`, only when the request named an `ordering`: its `ordering_ref`,
  `name`, `version` and `rules_digest`, and `decisions`, one entry for each
  species the ordering decided (`species_entry_ref`, `thermo_ref`, `outcome`,
  `decided_by` with the `rule` that separated the record from the next tier,
  `basis`, and `not_ranked`: the candidates dropped before the ordering, each
  with its `thermo_ref` and `reasons`, which are `not_writable_by_format`,
  `evidence_hard_fail` or `confirmed_blocking_findings`). A species whose record
  the request named has no entry.

Read the gaps before using the file. A gap of kind `kinetics` is a reaction
that is not in the file. A gap of kind `kinetics_units_assumed` is a reaction
that is in the file with a value read as mol, cm, s because the record stores
no unit for it. A gap of kind `kinetics_reversible` is a reaction that is in
the file with `<=>` because its kinetics record does not state whether the
rate is reversible.

## CHEMKIN

`chem.inp` and `therm.dat` load with Cantera's `ck2yaml`; the export is tested
against Cantera 3.2.0.

The charge of an ion is written as its electron count, element `E`, in the
`ELEMENTS` block and in the element fields of its NASA-7 card: `E  -1` for a
cation of charge +1. A composition that does not fit the four element fields
of a card (more than four elements, the charge counting as one, or a count of
more than three digits) is written in CHEMKIN's extended form: the first line
of the card ends with `&` and the next line lists every element and its
count. This is the `&` continuation of later CHEMKIN releases. Cantera's
`ck2yaml` reads it; a strict CHEMKIN-II reader will not. No other reader was
tested.

A species name is limited to 18 characters, the name field of a NASA-7 card;
a longer name would shift every column after it. The `public_ref` naming
policy is therefore refused with 422
`export_chemkin_naming_policy_unsupported`. Under the `formula` policy, an
export with a species whose name is longer is refused with 422
`export_chemkin_species_name_too_long`; `context.species` lists the species
entries. Leave them out, or use the Cantera YAML export, which has no limit.

`tran.dat` is written only when it has a line for every species of the file:
a reader that takes a transport file needs every species in it. When some
species have none, no `tran.dat` is written,
`transport_file.reason_code` is `not_every_species_has_transport`,
`transport_file.reason` counts the species that have a line, and each species
without one is a `transport` gap.

## Cantera YAML

`mechanism.yaml` is a Cantera input file with one `ideal-gas` phase. It loads
with `cantera.Solution("mechanism.yaml")`; the export is tested against
Cantera 3.2.0.

The `units` block is `length: cm`, `time: s`, `quantity: mol` and the
activation-energy unit you asked for. Pressures are written in bar.

| TCKDB record | Cantera YAML |
|---|---|
| NASA-7 thermo | `thermo: {model: NASA7}` |
| NASA-9 thermo | `thermo: {model: NASA9}` |
| Lennard-Jones transport | `transport: {model: gas}` with `geometry`, `well-depth`, `diameter` and, when stored, `dipole`, `polarizability`, `rotational-relaxation` |
| Arrhenius, modified Arrhenius | `type: elementary` |
| Third-body Arrhenius | `type: three-body` with `efficiencies` |
| Lindemann, Troe, SRI | `type: falloff` with `Troe` or `SRI` parameters and `efficiencies` |
| PLOG | `type: pressure-dependent-Arrhenius` |
| Chebyshev | `type: Chebyshev` |
| Sum of Arrhenius terms | one `elementary` reaction per term, each with `duplicate: true` |
| Rate whose record states `reversible: false` | `=>` in the equation; otherwise `<=>` |

Each species and reaction carries a `note` with its TCKDB refs, so a line in
the file can be traced to its record. A reaction written with an assumed unit
has `units_assumed=mol,cm,s` in its `note`.

## What differs between the formats

Only the Cantera file holds:

- NASA-9 thermo. CHEMKIN holds NASA-7 only, so a species with NASA-9 thermo
  alone has no entry in the CHEMKIN files and its reactions are `kinetics`
  gaps there.
- Numbers with every stored digit. The CHEMKIN files write nine significant
  digits, except a Chebyshev block, which is written with every digit.
- The `public_ref` naming policy, and a species name of more than 18
  characters. The CHEMKIN export refuses both.
- Transport for some species only. The Cantera phase names the
  `mixture-averaged` transport model only when every species in the file has
  transport data; otherwise the species that have data keep it, the phase
  names no transport model, and the manifest says so under
  `transport.phase_model`. The CHEMKIN export writes no `tran.dat` then.

For every other record the two manifests list the same gaps in the same
words, and `counts` is the same.

Uncertainties, reaction-path degeneracy and tunnelling corrections are stored
by TCKDB and written by neither format.
