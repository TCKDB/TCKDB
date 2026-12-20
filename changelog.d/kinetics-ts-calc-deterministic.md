## Kinetics: Transition-state calculations a rate reports are its own and stable

- A rate's transition-state optimisation, frequency, IRC and path search are only ever calculations of the rate's own transition state. A reactant's, product's, path point's or another transition state's calculation is no longer reported there; when none qualifies the field is `null`.
- When several calculations qualify, the one cited under the field's own role wins, then the other roles in declaration order, then the newest calculation. The answer no longer depends on the order the database returns the citations in.
- `ts_opt_calculation_id` is the rate's own optimisation when `fit_source` or `master_equation` cites one; its description no longer says it is always `null`.
- Browse-row energy levels for a rate follow the same rule, so they match the level the rate's read reports.
- A barrierless rate whose only frequency is a reaction-path point's now reports `null` transition-state geometry, frequency and energy levels, on its read and its browse row: it has no saddle point, and its sampling and correction levels are in its `barrierless` block.
- When two qualifying calculations under one role are at different levels of theory, the level reported is the newest calculation's.
