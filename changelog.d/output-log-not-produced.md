## Schemas: A calculation can state its program wrote no output log

- New optional `output_log_absence` on every calculation shape (conformer, transition state, computed species,
  computed reaction, network upload), with the closed enum `OutputLogAbsence` (`not_produced`). Omitted means nothing
  is stated, which is not read as "a log exists" and is today's behaviour. tckdb-schemas 0.220.0, tckdb-client 0.284.0.
- Stored on the calculation (`calculation.output_log_absence`, nullable, no backfill) and returned on the calculation
  read and the scientific calculation provenance block.
- New refusal `calculation_output_log_contradiction` (422): a calculation that states `not_produced` and also carries
  an `output_log` artifact, inline in a bundle or attached later by `POST /calculations/{calculation_ref}/artifacts`.
  The same code refuses the statement on an assembled composite, which no program ran. No other refusal is added.
- Read wording only: a calculation that states it reads the effective-settings state
  `assumed_default_output_log_not_produced` (shown as "Assumed default (program wrote no log)") where it would read
  `assumed_default_no_output_log`, and a program-run composite energy with no log check reads the reason
  `output_log_not_produced`. The calculation page shows an "Output log" row only when it is stated.
- No trust, evidence-basis, approval, review or selection change, and no rubric version bump. The rubric pins are
  re-pinned without a bump because the calculation model gains an enum column the fingerprint walks.
- Schema impact: one Alembic revision adds the `output_log_absence` enum type and one nullable column to `calculation`;
  its downgrade drops both. No new environment variable.
