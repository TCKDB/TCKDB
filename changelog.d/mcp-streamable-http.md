## MCP: serve the read-only tools over streamable HTTP

- `tckdb-mcp --http` serves the read-only MCP tools over stateless MCP streamable HTTP, so an assistant is given an instance's URL (`https://<instance>/mcp`) with no install. It forwards the caller's `Authorization: Bearer <key>` to the API as `X-API-Key`, reads anonymously without one, passes the client address under the API's trusted-proxy header, refuses a disallowed `Origin` (403) and a body over 1 MiB (413). stdio is unchanged. `tckdb-mcp` 0.27.0.
- New image `tckdb-mcp` (`docker.io/<user>/tckdb-mcp`, tags as the API and frontend images, including `sha-<commit>`), built and smoke-tested by `build-mcp-image.yml`.
- New `mcp` compose profile with a `tckdb-mcp` service: no published port, no env file, no key. The frontend's nginx routes `/mcp` to it; an instance without the container answers 502 on that path only.
- Docs: [Serve MCP over HTTP](docs/deployment/mcp_over_http.md) for operators and [Use TCKDB from an AI assistant](docs/guides/assistant_mcp.md) for users.
- New environment variables for the service: `TCKDB_MCP_TRUSTED_PROXIES`, `TCKDB_MCP_ALLOWED_ORIGINS`, `TCKDB_MCP_MAX_BODY_BYTES` (and the existing `TRUSTED_PROXY_HEADER`, `TCKDB_PUBLIC_BASE_URL`).
- The `mcp` SDK requirement is pinned below 2; under `mcp` 2.x the stdio server did not start. The backend CI quick-checks job installs the package so the HTTP tests run.
- No schema or migration change.
