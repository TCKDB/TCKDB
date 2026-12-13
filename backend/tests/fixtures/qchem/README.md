# Q-Chem fixtures

Real Q-Chem output logs, copied from the ARC and Arkane test data (both MIT-licensed) and, for `ch3oh_h_ts_freq_rpath` and
`CH2OH_freq_QChem61.out`, from ARC runs of the group. User names and scratch paths are replaced with `user` and `/home/user`;
no number is edited. Cluster host names are left as printed except in those two ARC-run logs, where they and the licensee are removed.

| File | Source | Q-Chem | Contents |
|---|---|---|---|
| `CH2OH_freq_QChem61.out` | ARC run | 6.1.0 | hydroxymethyl radical, one frequency job with `VIBMAN_PRINT 4`: the mass-weighted Hessian only, no Cartesian block |
| `C2H6_freq_QChem.out` | ARC `arc/testing/freq/C2H6_freq_QChem.out` | 4.4 | ethane, one frequency job (analytic Hessian) |
| `CH4_sp.out` | Arkane `arkane/data/qchem/CH4_sp.out` | 4.4 | methane, one single-point job |
| `ch3oh_h_ts_freq_rpath.in` | ARC Q-Chem 6.1 IRC run (group data) | n/a | the input deck of `ch3oh_h_ts_freq_rpath.out`: a frequency job, then an `rpath` job at the same level |
| `ch3oh_h_ts_freq_rpath.out` | ARC Q-Chem 6.1 IRC run (group data) | 6.1 | CH3OH + H transition state, frequency job then `rpath` job at one level; trimmed after the first IRC step of the second job |
| `co.out` | Arkane `arkane/data/qchem/co.out` | 4.2 | carbon monoxide, optimisation then frequency (finite-difference Hessian) |
| `formyl_azide.out` | Arkane `arkane/data/qchem/formyl_azide.out` | 5.1 | formyl azide, optimisation then frequency |
| `H2_opt.out` | ARC `arc/testing/trsh/qchem/H2_opt.out` | 5.1 | dihydrogen, one optimisation job |
| `N2H4_opt_QChem.out` | ARC `arc/testing/N2H4_opt_QChem.out` | 4.4 | hydrazine, one optimisation job |
| `NO3_freq_QChem_fails_on_cclib.out` | ARC `arc/testing/freq/NO3_freq_QChem_fails_on_cclib.out` | 4.4 | nitrate radical, frequency job a generic parser cannot read |
| `npropyl.out` | Arkane `arkane/data/qchem/npropyl.out` | 4.2 | n-propyl radical, single point then frequency (finite-difference Hessian) |
| `qchem.in` | ARC `arc/testing/xyz/qchem.in` | n/a | the input deck of the first job of `qchem_output.out` |
| `qchem_output.out` | ARC `arc/testing/xyz/qchem_output.out` | 4.4 | transition-state search then frequency job |
| `ts004630.log` | Arkane `arkane/data/qchem/ts004630.log` | 5.1 | frequency, transition-state search that reads a Hessian from disk, frequency |

In `ch3oh_h_ts_freq_rpath.out` the scratch and home paths are replaced and the licence-holder line is removed; the IRC iterations after the first step are cut.

Tests that edit a file (truncate a block, change a value) do so in memory and say so.
