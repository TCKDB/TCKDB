## Deployment: deploy script for the MCP service

- `integrations/mcp/scripts/ops/tckdb_mcp_deploy.sh sha-<commit>` deploys the MCP service as a single container on a host that runs the API and frontend without compose. It pulls first, keeps the previous container until the new one passes `/healthz` and a `tckdb_health` call through the frontend, and restores it on failure. Site settings come from `.env.mcp` (gitignored) or `TCKDB_MCP_ENV_FILE`; a file that sets `TCKDB_API_KEY` is refused.
