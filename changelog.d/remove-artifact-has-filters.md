## Scientific reads: Remove the artifact search has_sha256 and has_bytes filters

- Every artifact stores a digest and a byte count, so `has_sha256=true` and `has_bytes=true` kept every row and `=false` returned nothing. Both filters are gone from `GET` and `POST /api/v1/scientific/artifacts/search`.
- A `GET` that still sends either key answers 422 `unknown_query_parameter`. A `POST` body that still carries either key answers 422 `extra_forbidden`.
- `tckdb-client` 0.300.0 and `tckdb-mcp` 0.26.0 drop the two arguments.
- No migration and no new environment variable.
