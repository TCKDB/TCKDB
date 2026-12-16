## Schemas: method comparison keys are shared with producers

- The rule that says which spellings of a method name are the same method (a core-correlation option, `(FC)` or `(Full)`, a spin prefix, an RI
  prefix or suffix, a dispersion suffix stated apart, `PBE1PBE` for `PBE0`) moved out of
  `app/services/parameter_reconciliation.py` into `tckdb_schemas.method_keys.method_comparison_keys`, so a producer
  computes exactly the keys the server compares under. `NOT_SPIN_PREFIXED` and `strip_core_option` are exported with it.
- `ROCBS-QB3` is no longer compared as `CBS-QB3` (a different recipe, so its spin prefix is not stripped): a level declared
  `CBS-QB3` and a log run as `ROCBS-QB3` now differ in the method warning and job binding.
- No migration and no new environment variable.
- `tckdb-schemas` 0.221.0 (the backend floor moves with it) and `tckdb-client` 0.285.0, window `>=0.221,<0.222`.
