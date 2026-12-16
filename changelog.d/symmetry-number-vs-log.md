## Statmech: Warn when a stated symmetry number disagrees with the output log

- A statmech record's `external_symmetry` is compared with the rotational symmetry number the full point group printed in
  the output log of the calculation it cites implies (the frequency calculation; the optimisation calculation when the
  record cites no frequency calculation). A record that disagrees is accepted as deposited and carries the warning
  `statmech_external_symmetry_disagrees_with_output_log`, which names the stated number, the point group, the implied
  number, the program and the calculation. No trust tier, rubric verdict, review status, approval or selection reads it.
- Only a line that prints the full point group is read: Gaussian `Full point group` and Q-Chem `Molecular Point Group`.
  A `Largest Abelian subgroup` line, Molpro's `Point group` (Abelian groups only), ORCA's thermochemistry line (the
  D2h-reduced group) and a log that prints no group say nothing, so ethane (`D3d`, 6, printed with the Abelian subgroup
  `C2h`) is not flagged. A single atom is never judged.
- The group is the one printed before the log's last frequency block (the geometry the frequencies were run at, which
  in a multi-step composite log is not the last one in the file). A calculation whose geometry carries a hydrogen
  isotope or an isotope mass number is not compared, because a program finds the group at default masses.
- The check runs when a bundle carries the log, and again for every statmech that already cites a calculation when a log
  is attached to it with `POST /calculations/{ref}/artifacts`; the warning is stored on the statmech record, not on the
  calculation. Logs stored by an earlier request are not read back.
- New scientific check register entry 111 in the group "Symmetry number against the output log". `point_group` joins the
  parts of an output log TCKDB reads for Gaussian and Q-Chem (`OUTPUT_LOG_READS`).
- No migration and no new environment variable.
- `tckdb-schemas` 0.227.0 (the backend floor moves with it) and `tckdb-client` 0.292.0, window `>=0.227,<0.228`.
