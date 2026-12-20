## MCP: health tool calls the API's own health route

- `tckdb_health` now calls `/api/v1/health`; it called `/health` at the server root and reported a 404 against a healthy API.
- `https://<instance>/mcp/` redirects to `/mcp` with a relative `Location`, so the redirect keeps the public scheme and host.
