# Q-Chem fixtures

Real Q-Chem output logs, copied from the ARC and Arkane test data (both MIT-licensed). Local user names, hosts and
paths are replaced with `user`, `node*` and `/home/user`; no number is edited.

| File | Q-Chem | Contents |
|---|---|---|
| `C2H6_freq_QChem.out` | 4.4 | ethane, one frequency job (analytic Hessian) |
| `CH4_sp.out` | 4.4 | methane, one single-point job |
| `co.out` | 4.2 | carbon monoxide, optimisation then frequency (finite-difference Hessian) |
| `formyl_azide.out` | 5.1 | formyl azide, optimisation then frequency |
| `H2_opt.out` | 5.1 | dihydrogen, one optimisation job |
| `N2H4_opt_QChem.out` | 4.4 | hydrazine, one optimisation job |
| `NO3_freq_QChem_fails_on_cclib.out` | 4.4 | nitrate radical, frequency job a generic parser cannot read |
| `npropyl.out` | 4.2 | n-propyl radical, single point then frequency (finite-difference Hessian) |
| `qchem.in` | n/a | the input deck of the first job of `qchem_output.out` |
| `qchem_output.out` | 4.4 | transition-state search then frequency job |
| `ts004630.log` | 5.1 | frequency, transition-state search that reads a Hessian from disk, frequency |

Tests that edit a file (truncate a block, change a value) do so in memory and say so.
