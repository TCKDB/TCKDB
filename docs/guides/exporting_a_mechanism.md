# Exporting a mechanism

TCKDB writes a mechanism in two formats. Both take the same request and make
the same selection; they differ only in the file they write.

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
request is refused with 422 `export_no_reaction_direction`.

## The manifest

`manifest.json` states what was written and what was not:

- `counts.reaction_lines`: reactions written. A sum of Arrhenius terms writes
  one reaction per term.
- `gaps`: one entry for each species or reaction that is missing or
  incomplete in the file, with its ref, a `kind` and the reason.
- `counts.gaps_by_kind`: the gaps counted by kind.
- `transport` (Cantera) or `transport_file` (CHEMKIN): whether transport was
  written and for how many species.

Read the gaps before using the file. Nothing is approximated to fill one.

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
| One-way rate | `=>` in the equation; otherwise `<=>` |

Each species and reaction carries a `note` with its TCKDB refs, so a line in
the file can be traced to its record.

What differs from the CHEMKIN export:

- A species needs thermo to have an entry. A species with no writable thermo
  is left out of the file, and so is every reaction that names it. Each is a
  gap. A file in which no species has writable thermo holds no species, and
  Cantera does not load it.
- NASA-9 thermo is written. CHEMKIN holds NASA-7 only.
- The phase names the `mixture-averaged` transport model only when every
  species in the file has transport data. Otherwise the species that have
  data keep it, the phase names no transport model, and the manifest says so
  under `transport.phase_model`.
- Numbers are written with every stored digit.

What the file does not hold, each reported as a gap:

- Thermo that is not gas phase at a reference pressure of 1 atm
  (1.01325 bar), or that has neither a NASA-7 nor a NASA-9 fit.
- NASA-9 intervals that do not share their boundaries.
- Isotope labels: the species is written with its elements and the gap says
  the labels were dropped.
- Collider efficiencies on a rate with no third body, and a third-body PLOG
  or Chebyshev rate.
- Chebyshev coefficients stated in units other than mol, cm, s.
- A rate with a missing or non-finite parameter.
- A rate whose pre-exponential factor has no stored unit is written as a mol,
  cm, s value and reported as a gap.

Uncertainties, reaction-path degeneracy and tunnelling corrections are stored
by TCKDB and written by neither format.
