# PySCF fixtures

Real PySCF 2.13.1 output logs written by ARC's PySCF adapter. They exercise acceptance of a PySCF `output_log` by the version line of its banner,
within the first 4 KB, and the reader of `app/services/pyscf_parameter_parser.py`: version, charge and spin, level of theory, settings, starting geometry and
the energy of a log that is one converged SCF run. No fixture prints a Hessian, so none is read.

Every byte is what PySCF or ARC wrote except these placeholders:

- `<host>`, `<kernel>`, `<kernel build>`: the machine's name and kernel.
- `<pyscf_env>`: the Python environment PySCF ran from.
- `<arc>`: the ARC checkout.
- `<job_dir>`: the job's working directory.
- `<tmp>`: a random temporary path.

| Fixture | Covers |
|---|---|
| `success_closed_shell_opt.pyscf.log` | Closed-shell H2O geometry optimisation that converged |
| `success_open_shell_freq.pyscf.log` | Open-shell OH, UKS B3LYP/STO-3G |
| `failed_opt_not_converged.pyscf.log` | Geometry optimisation that ran out of cycles |
| `failed_scf_not_converged.pyscf.log` | SCF that did not converge |
| `failed_exception.pyscf.log` | Python traceback only: the job failed before PySCF printed its banner |
| `disp_d3bj.pyscf.log` | Water single point, RKS B3LYP/def2-SVP, `mf.xc = 'b3lyp'` and `mf.disp = 'd3bj'`: prints `Calc dispersion correction with DFTD3.` and `Parameters: xc=b3lyp, version=d3bj, atm=False` before `init E=` |
| `xc_suffix_d3bj.pyscf.log` | The same single point with the dispersion named in the functional (`mf.xc = 'b3lyp-d3bj'`): `XC functionals = b3lyp-d3bj` and the same two dispersion lines |
| `disp_d4.pyscf.log` | The same single point with `mf.disp = 'd4'`: prints `Calc dispersion correction with DFTD4.` and `Parameters: xc=b3lyp, atm=True`, with no `version=` |
| `no_disp.pyscf.log` | The same single point with no dispersion (control): neither line is printed |

The four dispersion logs were written with PySCF 2.13.1 and pyscf-dispersion 1.7.0 at `verbose = 4`. Unlike the logs above they
echo the script that produced them (the `#INFO: **** input file is <job_dir>/pyscf_disp_logs.py ****` block at the top), so the
script's own comments, which name `mf.disp = 'd3bj'` and the like, are part of the file; the reader takes its dispersion from the
SCF blocks only. `<job_dir>` masks the path of that script.
