# TeraChem fixtures

Real TeraChem v1.9-2018.07-dev output files. TCKDB reads nothing from them; they exercise acceptance of a TeraChem
`output_log` by the `TeraChem v` banner within the first 4 KB.

- Source: RMG-Py `arkane/data/terachem/` at commit `a3c2d210a`.
- Licence: MIT, "Copyright (c) 2002-2026 Prof. William H. Green (whgreen@mit.edu), Prof. Richard H. West (r.west@neu.edu) and the RMG Team (rmg_dev@mit.edu)".

Every byte is what TeraChem wrote except these placeholders:

- `<host>`: the compute node's name.
- `<user>`: the account that compiled the binary.
- `<terachem_root>`: the TeraChem installation directory.
- `<cuda_lib>`, `<system_lib>`: shared-library directories in the loader listing.
- `<host_id>`: a license host id.

| Fixture | Covers |
|---|---|
| `formaldehyde_sp_terachem_output.out` | Single-point energy of formaldehyde |
| `formaldehyde_freq_output.out` | Frequency job by finite difference of analytic gradients |
| `ethane_minimize_output.out` | Geometry minimisation of ethylene (C2H4; the upstream file name says ethane) that ran in demo mode (no license found) |
| `failed_freq_job.out` | Frequency job that stopped on "Maximum component of gradient is too large"; CRLF line endings |
