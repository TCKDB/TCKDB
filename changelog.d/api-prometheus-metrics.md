## Deployment: Prometheus metrics on a private port

- Set `TCKDB_METRICS_PORT` to serve `/metrics` on its own port: request count and duration by route template,
  requests in progress, database pool use, job queue backlog and process figures. Off when unset.
- `TCKDB_METRICS_HOST` sets the bind address. It is `127.0.0.1` by default and `0.0.0.0` in the API image.
- The port has no authentication and must never be published. Run one API process per container.
- New runtime dependency: `prometheus-client`.
