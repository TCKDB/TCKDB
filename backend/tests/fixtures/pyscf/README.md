# PySCF fixtures

Real PySCF 2.13.1 output logs written by ARC's PySCF adapter. TCKDB reads nothing from them; they exercise
acceptance of a PySCF `output_log` by the version line of its banner, within the first 4 KB.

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
