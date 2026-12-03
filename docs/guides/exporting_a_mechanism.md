# Exporting a mechanism

TCKDB writes a mechanism in two formats. Both take the same request and make
the same selection of records. They do not hold the same things: the Cantera
file leaves out some records the CHEMKIN files hold and writes some the
CHEMKIN files cannot. [The differences](#what-differs-from-the-chemkin-export)
are listed below.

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
        energy_units="kj/mol",        # cal/mol (default), kcal/mol, j/mol, kj/mol, k
    )
with open("tckdb_cantera_export.zip", "wb") as fh:
    fh.write(archive)
```

`export_chemkin` takes the same arguments.

A mechanism holds one thermo, one transport and one kinetics record per
species or reaction, and TCKDB does not pick one. Where there are several
candidates the request is refused with 422 `export_selection_ambiguous`, which
lists every candidate; name the one you want in `thermo_refs`,
`transport_refs` or `kinetics_refs` and send the request again. The
`select_*` methods of the client show the evidence behind each candidate.

A reaction is written as a rate in one direction. A kinetics record that
states no direction is written as no reaction and listed as a
`kinetics_direction` gap. When no record in the export states a direction the
request is refused with 422 `export_no_reaction_direction`. Both formats
refuse the same requests with this code.

A Cantera file with no species does not load. When no species in the export
has thermo the Cantera file can state, the Cantera request is refused with 422
`export_no_species_entry`; `context.species` counts the species of the export.
A file with species and no reaction is returned.

## The manifest

`manifest.json` states what was written and what was not:

- `counts.reaction_lines`: reactions written. A sum of Arrhenius terms writes
  one reaction per term.
- `gaps`: one entry for each species or reaction that is missing or
  incomplete in the file, with its ref, a `kind` and the reason.
- `counts.gaps_by_kind`: the gaps counted by kind.
- `transport` (Cantera) or `transport_file` (CHEMKIN): `written`, and when
  it is false a `reason_code` and `reason`. The Cantera block also has
  `phase_model`. Neither block counts species; a species whose transport is
  missing is a `transport` gap.

Read the gaps before using the file. A gap of kind `kinetics` is a reaction
that is not in the file. A gap of kind `kinetics_units_assumed` is a reaction
that is in the file with a value read as mol, cm, s because the record stores
no unit for it. A gap of kind `kinetics_reversible` is a reaction that is in
the file with `<=>` because its kinetics record does not state whether the
rate is reversible.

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
the file can be traced to its record.

### What differs from the CHEMKIN export

The Cantera file writes what the CHEMKIN files do not:

- NASA-9 thermo. CHEMKIN holds NASA-7 only.
- The charge of an ion, as electrons (`E`) in its composition.
- Each collider under its species name in the file.
- Numbers with every stored digit.

The Cantera file withholds what the CHEMKIN files write. Each is a gap:

- A species with no thermo the file can state: thermo that is not gas phase
  at a reference pressure of 1 atm (1.01325 bar), that has neither a NASA-7
  nor a NASA-9 fit, or whose NASA-9 intervals do not share their boundaries.
  The species has no entry, and every reaction that names it, as a
  participant or as a collider, is not written.
- Chebyshev coefficients stated in units other than mol, cm, s.
- Collider efficiencies on a rate with no third body, and a third-body PLOG
  or Chebyshev rate.
- A Troe rate without alpha, T3 and T1, and an SRI rate without a, b and c or
  with only one of d and e.
- A fall-off rate whose low-pressure A has no stored unit. The unit of the
  high-pressure A is of another order and is not used for it.
- A rate Cantera refuses, which would make the whole file unloadable: a
  fall-off rate whose high- and low-pressure A have opposite signs, and a
  PLOG rate that is not positive at one of its pressures.
- A rate with a missing or non-finite parameter.

Written with an assumption, each a `kinetics_units_assumed` gap and marked
`units_assumed=mol,cm,s` in the reaction's `note`:

- An Arrhenius A with no stored unit, written as the mol, cm, s value.
- Chebyshev coefficients with no stored unit, written as mol, cm, s values.

The CHEMKIN files make the same assumption and do not list it.

Also different:

- A missing activation energy is written as `Ea: 0.0`, in both formats.
- Isotope labels are not written: the species is written with its elements
  and a gap says the labels were dropped.
- The phase names the `mixture-averaged` transport model only when every
  species in the file has transport data. Otherwise the species that have
  data keep it, the phase names no transport model, and the manifest says so
  under `transport.phase_model`.

Uncertainties, reaction-path degeneracy and tunnelling corrections are stored
by TCKDB and written by neither format.
