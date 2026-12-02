# `app/services/` — reusable business logic

The workhorse layer: entity resolution, deduplication, provenance
lookup, review, and read-time selection. Workflows and routes call
these; services never call routes. ~39 top-level modules + 4 subpackages.

## Naming conventions

- **`*_resolution.py`** (15 of them) — the core "resolve or create"
  services. Each takes scientific content and returns a persisted row,
  deduplicating identity and attaching provenance. `species_resolution`,
  `calculation_resolution`, `conformer_resolution`,
  `reaction_resolution`, `geometry_resolution`, `software_resolution`,
  `{kinetics,statmech,thermo,transport,network,literature,…}_resolution`.
  This is where identity dedup actually happens — read one (start with
  `species_resolution.py`) to understand the pattern.
- **`upload_submission.py`** — opens/closes submissions around every
  write; `upload_reconciliation.py` — non-blocking upload warnings.
- **`*_extraction.py`** — best-effort hooks that re-read an uploaded ESS
  artifact and cross-check it against what the submitter declared:
  `sp_energy_extraction` (single-point energy),
  `composite_energy_extraction` (a `composite` calculation's energy, read from
  the Gaussian summary block; warns, never fills),
  `charge_multiplicity_extraction` (charge / spin multiplicity),
  `hessian_extraction`, `calculation_parameter_extraction`. All are
  banner-sniff dispatched per program, never fail an upload, and stay
  silent when the log cannot be parsed — an absence is not a
  contradiction.
- **`record_review.py`** — the human review state machine + `apply_review_policy()`.
- **`evidence_basis.py`** — derives how far calculations back a product record and
  stamps it on the review row at deposit; `consistency/evidence_basis.py` re-checks the stamp.

## Subpackages (curation & reads)

| Package | Role |
|---|---|
| `trust/` | Deterministic, read-time trust fragment from evidence |
| `machine_review/` | Optional AI re-review; append-only verdicts, never mutates science |
| `llm_precheck/` | Optional submission-level advisory feedback |
| `scientific_read/` | Read-side query + **product selection sort** (e.g. `thermo.py` chooses which record to return) |
