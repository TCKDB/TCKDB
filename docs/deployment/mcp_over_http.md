# Serve MCP over HTTP

An instance can serve the read-only [MCP](../guides/assistant_mcp.md) tools at
`https://<instance>/mcp`, so a user adds a URL to an assistant instead of
installing a package. The service is a separate container beside the API. It
holds no key and no session, and it changes nothing in the database.

```text
assistant --HTTPS--> proxy --> frontend nginx --/mcp--> tckdb-mcp --> tckdb-api
                                                      (port 8020, not published)
```

## Turn it on

The service is part of the `mcp` compose profile, which is off by default.
Add the profile to the ones you already run:

```bash
docker compose --env-file .env.selfhosted --env-file .env.db-admin \
    --profile selfhost --profile mcp up -d --wait
```

or put `mcp` in `COMPOSE_PROFILES` in `.env.selfhosted`. The frontend's nginx
already routes `/mcp` to a container named `tckdb-mcp`; an instance without
the container answers `502` on that one path and is otherwise unaffected.

The image is `laxzal/tckdb-mcp`, built by `build-mcp-image.yml` from `main`
(tag `sha-<commit>`) and from release tags (tag `<version>`). A release before
the one that first includes the image has no `tckdb-mcp` tag, so until then set
`TCKDB_MCP_IMAGE_TAG` to a `sha-<commit>` tag that does. The API and web UI
stay on their own tag.

## Deploy without compose

A host that runs the API and the frontend as single containers (no compose)
deploys the service with the script in the repo:

```bash
integrations/mcp/scripts/ops/tckdb_mcp_deploy.sh sha-<commit>
integrations/mcp/scripts/ops/tckdb_mcp_deploy.sh --check
```

It pulls the image first, keeps the running container stopped under another
name, starts the new one on the API's network under the name `tckdb-mcp`, and
checks `/healthz` inside it and the `tckdb_health` tool through the frontend
(`http://127.0.0.1:8011/mcp`). A failed check puts the previous container back.
Site settings from the table below go in `.env.mcp` at the repo root (or the
file named by `TCKDB_MCP_ENV_FILE`); the script refuses one that sets
`TCKDB_API_KEY`. `TCKDB_MCP_CONTAINER`, `TCKDB_MCP_NETWORK`,
`TCKDB_API_CONTAINER` and `TCKDB_MCP_CHECK_URL` (empty skips the frontend
check) override the defaults.

## Settings

The service reads these from its environment; the compose file passes the
first three through from your `.env.selfhosted`.

| Variable | Default | Meaning |
|---|---|---|
| `TRUSTED_PROXY_HEADER` | unset | The header the API reads the client address from. Set it to the same value as on the API (`X-Real-IP` behind the frontend's nginx; `tckdb_make_env.sh --access` sets it). |
| `TCKDB_PUBLIC_BASE_URL` | unset | The instance's public URL. Its origin is added to the allowed `Origin` values. |
| `TCKDB_MCP_ALLOWED_ORIGINS` | unset | More allowed `Origin` values, comma-separated (`https://app.example.org`). |
| `TCKDB_MCP_TRUSTED_PROXIES` | unset (compose sets `*`) | Address ranges, comma-separated, or `*`, whose client-address header is believed. |
| `TCKDB_MCP_MAX_BODY_BYTES` | `1048576` | Largest request body accepted; a larger one gets `413`. |
| `TCKDB_BASE_URL` | `http://tckdb-api:8010/api/v1` in the image | Where the API is reached, over the internal network. |
| `TCKDB_MCP_DEFAULT_LIMIT`, `TCKDB_MCP_MAX_LIMIT`, `TCKDB_MCP_TIMEOUT_SECONDS` | as the package | The same limits and timeout as the stdio server. |

`TCKDB_API_KEY` must not be set: the service refuses to start with it, because
every call is made with its caller's own key.

## What the service does with a request

- **Credential.** `Authorization: Bearer <key>` (or `X-API-Key: <key>`) is sent
  to the API as `X-API-Key` for that caller's calls only. With neither, the
  calls are anonymous. Two different keys in one request, or an `Authorization`
  scheme other than `Bearer`, get `400`. Cookies are never read or forwarded.
  The service never answers `401`; a key the API refuses comes back as the
  tool's error.
- **Client address.** The API rate-limits by the address under
  `TRUSTED_PROXY_HEADER`. The service sets that header on every call it makes:
  from a peer in `TCKDB_MCP_TRUSTED_PROXIES` it passes the sender's value
  through; from any other peer it sends the peer's own address, whatever the
  caller sent. With `TRUSTED_PROXY_HEADER` unset it sends nothing, and the API
  sees the MCP container as the caller, so all anonymous MCP callers share one
  anonymous budget.
- **Origin.** A request with an `Origin` that is not allowed gets `403` before
  anything else (this is the protection against DNS rebinding). Allowed:
  loopback origins, `TCKDB_PUBLIC_BASE_URL`'s origin and
  `TCKDB_MCP_ALLOWED_ORIGINS`. A request with no `Origin`, which is every
  non-browser client, passes.
- **Stateless.** Every `POST /mcp` is answered as JSON and nothing is kept
  between requests, so a restart or a second replica needs no coordination.
  `GET /mcp` answers `405`: read-only tools have no server-to-client stream.
- **Health.** `GET /healthz` returns `200` without calling the API. `initialize`
  and `tools/list` never reach the API, so its rate limiter does not count them.

## Keep the port closed

`TCKDB_MCP_TRUSTED_PROXIES=*` is safe only because the compose service
publishes no port: the frontend's nginx is the only caller and it sets the
client address itself. If you publish 8020, or put a proxy in front that does
not overwrite the header, a caller can choose the address it is rate-limited
under; list the proxy's addresses instead of `*`.

## Without Docker

```bash
python -m pip install tckdb-mcp
TCKDB_BASE_URL=http://127.0.0.1:8010/api/v1 tckdb-mcp --http --host 127.0.0.1 --port 8020
```

`--path` changes the endpoint (default `/mcp`). The default bind address is
loopback; put a TLS-terminating proxy in front of it for anything beyond the
machine, and route its path there. Running `tckdb-mcp` with no flag is the
stdio server, unchanged.
