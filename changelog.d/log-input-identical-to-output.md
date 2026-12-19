## Machine review: Record a starting geometry that equals the optimised output

- When the starting geometry read from an optimisation's own input file or log is the optimised output, the output geometry is now stored as the calculation's input geometry with source `extracted_from_artifact`. An existing deposited placeholder row is relabelled instead of a second row being added.
- The optimisation check gives such a calculation `already_optimized_start` when it converged in at most two steps, with an RMSD of 0. `not_converged` still takes precedence, and more steps give `ok`.
- A depositor-declared input that is the output row stays `unknown` with `input_is_output`, because nothing was read from a file.
