# tckdb-schemas

Pure Pydantic wire-contract schemas for TCKDB upload payloads.

This package exposes TCKDB's published upload request bodies (plus their
direct dependency closure) so external workflow tools and clients can
validate TCKDB public upload payloads without installing the full backend
(FastAPI, SQLAlchemy, RDKit, etc.).

| Route | Request model |
|---|---|
| `POST /api/v1/uploads/computed-species` | `ComputedSpeciesUploadRequest` |
| `POST /api/v1/uploads/computed-reaction` | `ComputedReactionUploadRequest` |
| `POST /api/v1/uploads/conformers` | `ConformerUploadRequest` |
| `POST /api/v1/uploads/transition-states` | `TransitionStateUploadRequest` |

All four are importable straight from `tckdb_schemas.workflows`.

## Producer contract

If you are writing a producer adapter -- code that turns another tool's
output into TCKDB deposits -- read the producer contract that ships with
this package before changing any mapping:

```bash
python -m tckdb_schemas.contract --print          # the whole contract (markdown)
python -m tckdb_schemas.contract --since 0.49.0   # what changed since the version you target
python -m tckdb_schemas.contract --schemas        # one JSON Schema per upload payload
```

It lists every upload route, every payload field with its unit and allowed
values, the rules the server enforces (including the ones applied by the
upload workflows rather than by the models), the refusal codes each route
can return, and a minimal valid example. Validate the payloads your adapter
builds against the shipped JSON Schemas in your own tests:

```python
from tckdb_schemas import contract

schema = contract.json_schema("ThermoUploadRequest")
```

The contract is generated from the TCKDB backend and checked in CI, so the
copy in a given version of this package is what that version of TCKDB
accepts.

Stability: the schemas mirror the backend's wire contract. Until the
TCKDB API hits 1.0, expect coordinated bumps with the backend. A contract
that lives here can be pinned, and a breaking change to it forces a
version bump a consumer can act on — which is the reason to put it here
rather than inside the server.

## Changelog

See [CHANGELOG.md](https://github.com/TCKDB/TCKDB/blob/main/schemas/python/tckdb-schemas/CHANGELOG.md).

## Layout

```
tckdb_schemas/
  enums.py                 — wire-contract enum mirror
  common.py                — SchemaBase
  utils.py                 — text/ORCID normalization helpers
  upload_warning.py        — UploadWarning
  output_log_signature.py  — the program banner an output_log must carry
  reaction_family.py       — reaction family vocabulary (RMG's names and TCKDB's own)
  fragments/               — reusable upload fragments
  literature.py            — LiteratureUploadRequest
  energy_correction.py     — applied energy-correction payloads
  thermo.py                — ThermoPoint / ThermoNASA upload pieces
  statmech_bits.py         — torsion / source-calculation fragments
  shared/calculation_in.py — base CalculationIn / GeometryIn + adapter
  workflows/
    __init__.py            — the published request models, re-exported
    computed_species_upload.py
    computed_reaction_upload.py
    conformer_upload.py
    transition_state_upload.py
    transport_upload.py    — TransportUploadPayload, nested in the above
```

## Installation (development)

From the repo root:

```bash
pip install -e schemas/python/tckdb-schemas
```

## Usage

```python
from tckdb_schemas.workflows.computed_species_upload import (
    ComputedSpeciesUploadRequest,
)

payload = ComputedSpeciesUploadRequest.model_validate(data)
wire = payload.model_dump(mode="json", exclude_none=True)
```

## Kinetics checks before sending

The server's checks on a summed rate are importable, so a producer judges a record from the payload it is about to
POST. They need no RDKit:

```python
from tckdb_schemas.fragments.kinetics_arrhenius import ea_to_kj_mol
from tckdb_schemas.fragments.kinetics_plog import kinetics_sum_refusal, kinetics_sum_warnings

refusal = kinetics_sum_refusal(payload)  # payload: the dict about to be sent, or a KineticsUploadRequest
if refusal is None:
    warnings = kinetics_sum_warnings(payload)  # what the server will store with the record
ea_kj_mol = ea_to_kj_mol(10.0, "kcal_mol")  # 41.84
```

`kinetics_sum_refusal` runs the server's checks on the sums of a rate in the server's order: the lone `a` and each
term's `a`, the units and range of each sum, the unit shared by the terms of a `multi_plog`, then its total. It returns
the first refusal, with the code and context the server would return, or `None` when the server would accept the sums.
Which fields a `model_kind` takes and the unit of `A` against the reaction's molecularity are the schema's checks and
are not part of it. The pieces are importable on their own: `kinetics_sum_groups`, `judge_arrhenius_sums`,
`multi_plog_total_refusal`.

`kinetics_sum_warnings` lists the sum warnings the server stores with a record that `kinetics_sum_refusal` accepts, each
as `field`, `code` and `context`, in the server's order. It does not check for refusals itself.

## Output log check before sending

An `output_log` artifact must open with a known program banner, so a producer checks a file before sending it as one.
The check needs no RDKit:

```python
from tckdb_schemas.output_log_signature import output_log_program

program = output_log_program(path.read_bytes())  # "pyscf", "terachem", "gaussian", ... or None
```

It looks for the banner in the first `OUTPUT_LOG_SIGNATURE_WINDOW` (4096) bytes, case-sensitively, and returns the first
program of `OUTPUT_LOG_SIGNATURES` that matches. `None` means the server refuses the file as `output_log` with
`output_log_signature_unrecognized`. Such a file, for example a Python traceback written before PySCF printed its
banner, can be sent as `ancillary` under one of that kind's extensions (`.txt`, not `.log`).

The check is reliable for a log that opens with the program's banner, as the logs ARC writes do. A PySCF log that
begins with a dumped input script longer than the window is not recognised, and a script that names another program
in its text can be recognised as that program.

## Output log ending before sending

The server accepts a log that is cut off or whose run failed, and warns about it (`output_log_cut_off`,
`output_log_ends_in_failure`). A producer can run the same judgement first:

```python
from tckdb_schemas.output_log_ending import judge_output_log_ending

program, verdict = judge_output_log_ending(path.read_bytes())
```

`verdict` is `complete`, `failed` (the program printed its own failure ending), `cut_off` (neither ending is there, or
a further job started after the last one and did not end) or `not_judged`. The endings looked for in the last 64 KiB,
each at the start of a line:

| Program | Success | Failure |
| --- | --- | --- |
| Gaussian | `Normal termination of Gaussian` | `Error termination` |
| ORCA | `ORCA TERMINATED NORMALLY` | `ORCA finished by error termination`, `aborting the run` |
| Q-Chem | `Thank you very much for using Q-Chem` | `Q-Chem fatal error` |
| Molpro | `Molpro calculation terminated`, `Variable memory released` | `GLOBAL ERROR`, `? The problem occurs in` |
| TeraChem | `Job finished:` | `Job terminated:` |
| Psi4 | `*** Psi4 exiting successfully` | `*** Psi4 encountered an error` |
| xtb | `* finished run on` | `abnormal termination of xtb` |

PySCF, NWChem, Turbomole, CFOUR and the `g98.out` file xtb writes are not judged. The two Psi4 lines are printed
by the `psi4` command, not by a run through the Python API, so a Psi4 log with neither is `not_judged` rather than
`cut_off`. Some runs stop without printing a
failure line and read as `cut_off`. A log of several jobs cut exactly between two of them reads as `complete`, except
for Q-Chem, which numbers its jobs. xtb writes its failure line to standard error, so a failed xtb run whose standard
error was not captured reads as `cut_off`.

## Chemistry rules (optional)

The rule that decides a species' thermodynamic target from its structure is
shared with the in-tree ARC builder, so a producer can run the same code. It needs RDKit:

```bash
pip install "tckdb-schemas[chem]"
```

```python
from tckdb_schemas.chemistry import RotorFacts, thermo_target_from_structure

target = thermo_target_from_structure("CCCC", rotor_facts=RotorFacts(rotors_used=3, rotor_scans=3))
target.kind, target.source  # ("equilibrium_ensemble", "producer_facts")
```

A rotor scan on a delocalised bond (a CH2 torsion of allyl) does not make the species' target a single conformer. A
producer that knows a scan only by the atoms of a geometry maps its pivot atoms onto the molecular graph with
`delocalised_pivots`, then passes the count as `delocalised_scans`:

```python
from tckdb_schemas.chemistry import RotorFacts, delocalised_pivots, thermo_target_from_structure

xyz = "8\nallyl\nC 1.220 -0.196 0.000\nC 0.000 0.443 0.000\nC -1.220 -0.196 0.000\nH 2.148 0.359 0.000\nH 1.282 -1.278 0.000\nH 0.000 1.530 0.000\nH -1.282 -1.278 0.000\nH -2.148 0.359 0.000"
flags = delocalised_pivots("[CH2]C=C", xyz, [(1, 2)])  # (True,); None when the geometry is not the species
facts = RotorFacts(rotors_used=0, rotor_scans=1, delocalised_scans=int(bool(flags and all(flags))))
thermo_target_from_structure("[CH2]C=C", rotor_facts=facts).kind  # "equilibrium_ensemble"
```

`structural_rotor_bonds` and `resonance_multiple_bonds` give the rotor bonds and the delocalised bonds of a molecule as
atom-index pairs.

The species key the server resolves a structure to, and the SMILES reading before it, are shared the same way:

```python
from tckdb_schemas.chemistry import identity_key_of_smiles

identity_key_of_smiles("C=C[CH]C") == identity_key_of_smiles("[CH2]C=CC")  # True: resonance drawings share a key
identity_key_of_smiles("C[H+]")  # None: the text is refused
```

`identity_key_of_smiles` returns `None` where the server refuses the text, and where InChI cannot encode the structure (the
server then keys it on its display form). Importing `tckdb_schemas.chemistry` without RDKit raises an `ImportError` that names
the `chem` extra.

## Boundary

`tckdb_schemas` must not import FastAPI, SQLAlchemy, Alembic, RDKit, or
any backend `app.*` module, except under `tckdb_schemas/chemistry`, which
imports RDKit and is reached only by importing it. The package depends only
on `pydantic` plus the standard library. The boundary is enforced by
`tests/test_import_boundaries.py`.
