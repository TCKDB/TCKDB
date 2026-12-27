## Deployment: remove the bundled Caddy service

- The `caddy` compose service and profile, `deploy/caddy/`, `tckdb_make_env.sh --access https` and `--acme-email` are removed. `--access` takes `local`, `lan` or `cloudflare`.
- Removed settings: `TCKDB_DOMAIN`, `TCKDB_ACME_EMAIL`, `TCKDB_TLS`, `TCKDB_HTTP_PORT`, `TCKDB_HTTPS_PORT`.
- An install that uses the `caddy` profile: run `./tckdb down` before upgrading, remove `caddy` from `COMPOSE_PROFILES`, and put your own reverse proxy in front of the web UI port.
- No schema or migration impact.
