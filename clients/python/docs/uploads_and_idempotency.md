# Raw uploads, idempotency keys and contribution bundles

## Authenticated upload

`upload()` accepts:

- a known short name from `UPLOAD_ENDPOINTS`
  (`conformer`, `reaction`, `kinetics`, `thermo`, `statmech`,
  `transport`, `transition_state`, `network`, `network_pdep`,
  `computed_reaction`),
- an explicit path beginning with `/`
  (e.g. `/uploads/some-future-endpoint`),
- or an absolute URL for advanced use.

Unknown short names are rejected client-side — `upload("thermos", ...)`
fails fast rather than silently posting to `/uploads/thermos`.

```python
from tckdb_client import TCKDBClient

with TCKDBClient(base_url, api_key=api_key) as client:
    # preferred: known short name
    client.upload("thermo", payload, idempotency_key="mytool:job-123:thermo:eth")

    # forward-compatible: explicit path for future endpoints
    client.upload("/uploads/some-future-endpoint", payload)
```

## Compressing attached files

Output logs compress about 7 times at the default level, which keeps a large upload under the proxy body limit.
Ask for it per file, or per call when you upload a plan:

```python
calc.add_artifact("opt.log", kind="output_log", content_encoding="zstd", zstd_level=3)
client.upload_artifact(calculation_ref, "freq.log", "output_log", content_encoding="zstd")
client.upload_artifacts(plan, batch_by_calculation=True, content_encoding="zstd")
```

- The file travels as one zstd frame, with the raw file's `sha256` and `bytes`. `zstd_level` is 1 to 19 (default 3).
- The server's limits apply to the raw file: 64 MiB per file and 200 MiB per request. `INLINE_TOTAL_BUDGET_BYTES` counts the frame, so more files fit inline.
- The server stores and serves the raw file, exactly as for an uncompressed upload; the same file sent both ways is one stored object.
- An idempotency key covers each file's raw content and the request's other fields, not the encoding. The same key with the same file as identity, as zstd or at another `zstd_level` replays; a changed byte, filename or kind answers 409.
- A server that predates `content_encoding` answers 422 `extra_forbidden`. A replayed sidecar (`replay`) always sends the file as is.

## Output logs that are cut off or failed

An output log that does not end the way its program ends a finished run is stored, the upload stays 201, and the
response carries a warning that names the file's position (`artifacts[0]`):

- `output_log_cut_off`: neither a success nor a failure ending is at the end of the file. Upload the complete file.
- `output_log_ends_in_failure`: the program reports that the run failed. A failed calculation may be deposited on
  purpose; no stored value changes.

Each log is judged by itself, on the bytes sent. When a complete log of the same program is attached to the same
calculation later, the earlier warning is retired. Check a file before sending it with
`tckdb_schemas.output_log_ending.judge_output_log_ending`; the
[schemas README](../../../schemas/python/tckdb-schemas/README.md) lists the endings per program.

## Idempotency keys

Retry-safe writes use the conventional `Idempotency-Key` header. Build a
generic key with the helper, or supply your own opaque string (16-200
chars, `[A-Za-z0-9._:-]`):

```python
from tckdb_client import make_idempotency_key

key = make_idempotency_key("mytool", "job-123", "thermo", "ethanol")
client.upload("thermo", payload, idempotency_key=key)
```

### Caveat: `make_idempotency_key` sanitizes parts

`make_idempotency_key(*parts)` replaces any character outside
`[A-Za-z0-9._:-]` with `-` so callers don't have to pre-sanitize labels
like `"n-butane (s)"`. **This is lossy.** Two distinct logical inputs
that differ only in disallowed characters collapse to the same key:

```python
make_idempotency_key("foo bar", ...)   # -> "foo-bar:..."
make_idempotency_key("foo-bar", ...)   # -> "foo-bar:..."  (collision!)
```

For most v0 producers (a single tool naming jobs from its own ID space)
that's fine. Producer adapters that need stronger uniqueness guarantees
should either pass pre-normalized parts or append a stable payload-hash
suffix:

```python
key = make_idempotency_key("arc", job_id, output_kind, stable_payload_hash[:12])
```

The server treats the key as opaque — it never parses structure — so
adding a hash suffix is purely a producer-side strengthening.

To detect whether the server **replayed** a stored response (rather than
re-executing the write), use the lower-level wrapper:

```python
response = client.request_json(
    "POST", "/uploads/thermo", json=payload, idempotency_key=key,
)
if response.idempotency_replayed:
    print("server replayed a prior response")
print(response.data)
```

## Contribution bundles

```python
preview = client.bundle_dry_run(bundle)
result  = client.bundle_submit(bundle, idempotency_key=key)
```
