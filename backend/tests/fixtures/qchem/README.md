# Q-Chem fixtures

Real Q-Chem output logs, copied from the ARC and Arkane test data (both MIT-licensed). User names and scratch paths are replaced with
`user` and `/home/user`; cluster host names are left as printed; no number is edited.

| File | Source | Q-Chem | Contents |
|---|---|---|---|
| `C2H6_freq_QChem.out` | ARC `arc/testing/freq/C2H6_freq_QChem.out` | 4.4 | ethane, one frequency job (analytic Hessian) |
| `CH4_sp.out` | Arkane `arkane/data/qchem/CH4_sp.out` | 4.4 | methane, one single-point job |
| `co.out` | Arkane `arkane/data/qchem/co.out` | 4.2 | carbon monoxide, optimisation then frequency (finite-difference Hessian) |
| `formyl_azide.out` | Arkane `arkane/data/qchem/formyl_azide.out` | 5.1 | formyl azide, optimisation then frequency |
| `H2_opt.out` | ARC `arc/testing/trsh/qchem/H2_opt.out` | 5.1 | dihydrogen, one optimisation job |
| `N2H4_opt_QChem.out` | ARC `arc/testing/N2H4_opt_QChem.out` | 4.4 | hydrazine, one optimisation job |
| `NO3_freq_QChem_fails_on_cclib.out` | ARC `arc/testing/freq/NO3_freq_QChem_fails_on_cclib.out` | 4.4 | nitrate radical, frequency job a generic parser cannot read |
| `npropyl.out` | Arkane `arkane/data/qchem/npropyl.out` | 4.2 | n-propyl radical, single point then frequency (finite-difference Hessian) |
| `qchem.in` | ARC `arc/testing/xyz/qchem.in` | n/a | the input deck of the first job of `qchem_output.out` |
| `qchem_output.out` | ARC `arc/testing/xyz/qchem_output.out` | 4.4 | transition-state search then frequency job |
| `ts004630.log` | Arkane `arkane/data/qchem/ts004630.log` | 5.1 | frequency, transition-state search that reads a Hessian from disk, frequency |

Tests that edit a file (truncate a block, change a value) do so in memory and say so.
