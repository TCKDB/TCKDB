## Uploads: A cut-off or failed output log is named to the depositor

- An `output_log` that does not end the way its program ends a finished run is still accepted, and earns a warning: `output_log_cut_off` (no ending near the end of the file) or `output_log_ends_in_failure` (the program's own failure ending). Gaussian, ORCA, Q-Chem, Molpro, TeraChem, Psi4 and xtb are judged; PySCF, NWChem, Turbomole and CFOUR are not. A Psi4 log is never reported cut off, because a run through the Psi4 Python API prints no ending line. No stored value changes.
- The warnings come back on the artifact attach route, computed species, computed reaction (transition-state calculations included) and network pressure-dependent uploads.
- A complete log of the same program attached later to the calculation retires the earlier warning.
- `tckdb_schemas.output_log_ending.judge_output_log_ending` gives a producer the same judgement before sending.
- `backend/scripts/ops/warn_unfinished_output_logs.py` judges the logs already stored. It is a dry run unless given `--apply`.
- No migration and no new environment variable. `tckdb-schemas` 0.233.0 and `tckdb-client` 0.304.0.
