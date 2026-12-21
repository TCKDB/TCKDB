## Deployment: Remove MinIO support

- The `minio` compose profile, the `minio` service and the `tckdb_minio` volume are gone from `docker-compose.yml`. The `selfhost`, `caddy`, `cloudflare`, `mcp` and `worker` profiles render as before. The bundled object store is SeaweedFS.
- `S3_CONSOLE_PORT` and `TCKDB_STORAGE_QUOTA_TTL_SECONDS` are removed from the env examples and are no longer read.
- The `/status` headroom warning no longer reports `source: bucket_quota` or the `quota_bytes`, `ledger_bytes`, `ledger_raw_bytes` and `quota_age_seconds` keys. `source` is `free_space` or `volume_slots`, and a warning is raised only when `S3_SEAWEEDFS_MASTER_URL` names a SeaweedFS. Against any other store `/status` makes no capacity request and says nothing.
- The store error codes `XMinioStorageFull`, `XMinioStorageFullError` and `XMinioAdminBucketQuotaExceeded` are no longer recognised as "full": an upload refused with one answers `503 artifact_storage_unavailable` instead of `507 artifact_storage_full`. `QuotaExceeded` and `InsufficientStorage` still answer 507.
- The MinIO to SeaweedFS runbook is removed. `backend/scripts/ops/migrate_object_store.py` stays as a copier between any two S3-compatible stores.
- If you still run MinIO: copy its objects into SeaweedFS with `migrate_object_store.py` (the runbook in an earlier release describes the steps), or keep MinIO outside this compose file and point `S3_ENDPOINT_URL` at it, where it is treated as any other S3 store.
- No schema or migration change: `artifact_storage_capacity_event.s3_code` stays free text, and the `capacity_report` observation is still written for SeaweedFS.
