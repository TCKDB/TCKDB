## Deployment: one command for operating a compose self-host

- `./tckdb` at the repository root runs a compose self-host with the right env files and profiles: `env`, `up`, `down`, `restart`, `ps`, `logs`, `pull`, `config`, `upgrade`, `backup`, `status` and `compose` for any other compose command. The env file is `TCKDB_ENV_FILE` (default `.env.selfhosted`), with `.env.db-admin` beside it when present. The profiles are `--profile`, else `TCKDB_COMPOSE_PROFILES`, else `COMPOSE_PROFILES` in the env file, else `selfhost`, the rule `deploy/scripts/tckdb_selfhost_upgrade.sh` follows.
- `./tckdb down` stops every profile in use and every other profile the compose file defines, so no container is left behind. `./tckdb config` with no arguments lists services and prints no secret.
- `./tckdb env`, `upgrade` and `backup` run `backend/scripts/ops/tckdb_make_env.sh`, `deploy/scripts/tckdb_selfhost_upgrade.sh` and `backend/scripts/ops/tckdb_backup.sh` with their arguments unchanged; those scripts stay at their paths.
- `./tckdb status` lists the containers, then requests `/api/v1/status` on the stack's bind address and port (`TCKDB_STATUS_URL` overrides).
- The self-host release bundle ships `./tckdb`. It has no upgrade script, so `./tckdb upgrade` there points to the README's Upgrade steps.
- The self-host docs lead with `./tckdb` and keep the raw `docker compose` commands as the equivalent. A documented `--profile selfhost` on its own no longer appears where `COMPOSE_PROFILES` adds `caddy` or `cloudflare`.
- `integrations/mcp/scripts/ops/tckdb_mcp_deploy.sh` moved to `deploy/scripts/tckdb_mcp_deploy.sh`; it finds `.env.mcp` at the repository root as before, and now answers `--help`.
- `backend/scripts/check_runtime_ascii.py` checks `tckdb`, and treats any file with a bash or sh shebang as a shell script.
