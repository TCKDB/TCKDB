## Backend: Read PySCF output logs

- A PySCF output log is read for six of the seven things TCKDB reads from a log: its settings, the single-point energy,
  charge and multiplicity, program version, the level-of-theory check and the starting geometry. The Hessian is not read
  (no PySCF log prints one), so `output_log_not_fully_read` names `hessian` for a PySCF frequency calculation and
  nothing for an optimisation that matches its declaration.
- Version comes from the `PySCF version X.Y.Z` line. Charge comes from `[INPUT] charge`. The `[INPUT] spin` line is 2S,
  not the multiplicity, so the multiplicity is the magnitude of the printed value plus one (PySCF prints a negative
  value when beta electrons are in excess).
- Level of theory is the `XC functionals` and `basis` lines (a basis that is not one token is not read) and the SCF
  reference from `method = RKS` or `UKS`. PySCF echoes both as the script spelled them, so a basis written without its
  hyphens (`ccpvdz`, `631g*`, `def2svp`) and a functional written with libxc underscores (`wb97x_d`, `wb97m_v`) are read
  in the catalogue's spelling. A functional that is not a known method, or a basis that is not one of those forms, is
  left unread and is not compared. Settings are what the SCF blocks report: the SCF threshold, cycle limit,
  initial guess and disabled symmetry, plus a short list of other lines as raw rows. A setting the SCF blocks do not all
  print alike is not recorded.
- The starting geometry is the `[INPUT]` atom block, in angstrom.
- The single-point energy is the `converged SCF energy` line of a log that holds exactly one SCF run and no
  `SCF not converged.` line. PySCF does not raise on an unconverged SCF, so an unconverged run gives no energy. An
  optimisation log, which holds many SCF runs, gives none.
- Convergence, termination, failure kind and frequencies are not read from a PySCF log.
- No dispersion setting is read from a PySCF log. A declared method with a dispersion suffix (`B3LYP-D3BJ`) is
  therefore not compared on the suffix: the log's functional is compared with the declared method without it, so a log
  naming a different functional still earns a method warning and the dispersion itself is not checked.
- No schema, migration or environment variable. tckdb-schemas 0.223.0, tckdb-client 0.287.0.
