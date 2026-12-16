## Schemas: the producer contract prints repeated table text once

- `PRODUCER_CONTRACT.md` is about 35 KB smaller with nothing dropped: the unknown-keys default is stated once instead of above
  every field table; a Default or Values / constraints column blank in every row is left off its table; a validator header
  names the validator without its model; a validator printed earlier with the same header and text is linked, not repeated,
  in the model reference; a group link no longer repeats the group's surface count.
- `tckdb-schemas` 0.226.0 and `tckdb-client` 0.290.0, window `>=0.226,<0.227`. No schema changed, no migration and no new
  environment variable.
