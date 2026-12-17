## PySCF: compare a basis outside the known spellings

- A single basis name a PySCF log prints that is not a Dunning, def2, STO-3G or Pople spelling (`lanl2dz`, `pcseg1`) is read under the identity key every program compares basis names by, and compared with the declared basis, so a log that ran `lanl2dz` against a declared `def2-svp` now warns.
- For such a name, PySCF's own folding counts as agreement: `pcseg1` printed against a declared `pcseg-1` is not a disagreement. Known spellings are judged exactly as before, and PySCF's Pople spelling with `s` for a star (`631gs`, `631+gss`) reads as `6-31g*`, `6-31+g**`.
- A per-element basis, a basis given as a file path or data structure, and a log with no `basis =` line are still not compared.
