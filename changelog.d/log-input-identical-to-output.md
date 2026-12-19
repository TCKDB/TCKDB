## Machine review: Record a starting geometry that equals the optimised output

- When the starting geometry read from an optimisation's own input file or log is the optimised output, the output geometry is now stored as the calculation's input geometry with source `extracted_from_artifact`. An existing deposited placeholder row is relabelled instead of a second row being added.
- The optimisation check gives such a calculation `already_optimized_start` when it converged in at most two steps, with an RMSD of 0. `not_converged` still takes precedence. A converged run of more than two steps whose start equals its stored output is `unknown` with `start_equals_output_after_steps`: an optimiser that moved does not end where it began, so the stored output is the likelier error.
- Calculation reads now list that output geometry as the input (source `extracted_from_artifact`), and the input-geometry-present trust check passes for these calculations.
- A depositor-declared input that is the output row stays `unknown` with `input_is_output`, because nothing was read from a file.
