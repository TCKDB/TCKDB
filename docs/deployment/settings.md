# All settings

You rarely need this page. `./tckdb env` writes the few settings a server
needs, and every other one has a working default. To change one, add
`NAME=value` on its own line to `.env.selfhosted`, then run `./tckdb up`.

**Set only what you want to differ.** A line that repeats a default keeps the
old value when a later version improves it.

## Which file is which

| File | For | Holds |
|---|---|---|
| `.env.selfhosted` | a server | Everything on this page except the database admin settings. The API reads it. |
| `.env.db-admin` | a server | [Database admin](#database-admin) passwords, kept away from the API. |
| `.env` and `backend/.env` | [developing TCKDB](local-v0.md) | Values for Compose, and for an API run from source. |

`./tckdb env` writes the two server files. The files ending in `.example` are
templates; nothing reads them at run time.

"Default" is what applies when the setting is absent. A dash means unset.

## Your site

| Setting | Default | What it does |
|---|---|---|
| `DEPLOYMENT_MODE` | `local` | `local`, `shared_private` (a lab) or `hosted_public` (the internet). The last two refuse to start on an unsafe setting. |
| `TCKDB_PUBLIC_BASE_URL` | - | Address clients reach the API at, ending in `/api/v1`. |
| `TRUSTED_PROXY_HEADER` | - | Header holding the visitor's address: `CF-Connecting-IP` behind Cloudflare, `X-Real-IP` behind Caddy, nginx or the web UI. Set it only behind a proxy that always overwrites it. |
| `CLOUDFLARED_TUNNEL_TOKEN` | - | Secret token of the Cloudflare Tunnel (`cloudflare` profile). |
| `TCKDB_DOMAIN` | - | Domain name for HTTPS with Caddy (`caddy` profile). Its DNS record must point at this server. |
| `TCKDB_ACME_EMAIL` | - | Contact address for Let's Encrypt. |
| `TCKDB_TLS` | - | `internal` uses Caddy's own certificate authority, which browsers do not trust. For testing. |

## What runs

| Setting | Default | What it does |
|---|---|---|
| `COMPOSE_PROFILES` | - | Parts to start: `selfhost`, plus `caddy`, `cloudflare`, `worker` or `mcp`, separated by commas. `./tckdb` uses `selfhost` when unset. |
| `COMPOSE_PROJECT_NAME` | - | Prefix of the data volumes. Changing it starts an empty database. |
| `TCKDB_IMAGE_TAG` | - | Version of every TCKDB image. Unset runs the release named in `docker-compose.yml`. |
| `TCKDB_API_IMAGE_TAG` | - | Version of the API image, over `TCKDB_IMAGE_TAG`. `./tckdb upgrade` writes it. |
| `TCKDB_FRONTEND_IMAGE_TAG` | - | The same for the web UI. |
| `TCKDB_MCP_IMAGE_TAG` | - | The same for the MCP server. |
| `TCKDB_INLINE_WORKER` | `false` | Process uploads inside the API. Set `false` when you run the `worker` profile. |
| `TCKDB_MCP_ALLOWED_ORIGINS` | - | Browser origins the [MCP server](mcp_over_http.md) accepts. |
| `TCKDB_EXTRA_NETWORKS` | - | `tckdb_deploy.sh` only: Docker networks the API container also joins, such as `tckdb_storage` for the bundled object store. |

## Ports and addresses

| Setting | Default | What it does |
|---|---|---|
| `TCKDB_WEB_BIND` | `127.0.0.1` | Address the web UI listens on. A lab-network address opens it to the lab. |
| `TCKDB_WEB_PORT` | `8011` | Port of the web UI. |
| `TCKDB_API_PORT` | `8010` | Port of the API, on 127.0.0.1. |
| `S3_PORT` | `9000` | Port of the bundled object store, on 127.0.0.1. |
| `TCKDB_HTTP_PORT` | `80` | Caddy's HTTP port. Let's Encrypt must still reach it as 80. |
| `TCKDB_HTTPS_PORT` | `443` | Caddy's HTTPS port. Let's Encrypt must still reach it as 443. |

## Database

| Setting | Default | What it does |
|---|---|---|
| `DB_PASSWORD` | `tckdb` | Password of `DB_USER`. Changing it later also needs `ALTER ROLE`; see `.env.db-admin.example`. |
| `DB_USER` | `tckdb` | Login of the API. A server uses the restricted `tckdb_app`. |
| `DB_NAME` | `tckdb_dev` | Database name. A server uses `tckdb`. |
| `DB_HOST` | `127.0.0.1` | Database address for programs outside Docker. Containers use `db`. |
| `DB_PORT` | `5432` | Port of the database on 127.0.0.1. |
| `DB_CLIENT_ENCODING` | `utf8` | Leave it. |
| `DB_STATEMENT_TIMEOUT_MS` | `30000` | Longest one query may run, in milliseconds. |
| `DB_CONNECT_TIMEOUT_SECONDS` | `10` | Longest wait for a connection. `0` uses the operating system's. |
| `DB_MAX_CONNECTIONS` | `200` | Postgres's connection limit. Applied by `./tckdb compose up -d --force-recreate db`. |

## Database admin

These go in `.env.db-admin`, never in `.env.selfhosted`.

| Setting | Default | What it does |
|---|---|---|
| `DB_ADMIN_USER` | - | Superuser, for setup and recovery. |
| `DB_ADMIN_PASSWORD` | - | Its password. |
| `DB_OWNER_USER` | - | Owner of the tables. Migrations run as it. |
| `DB_OWNER_PASSWORD` | - | Its password. |
| `TCKDB_BOOTSTRAP_USERNAME` | - | First administrator of the site, created at the first start. |
| `TCKDB_BOOTSTRAP_EMAIL` | - | Their email address. Optional. |
| `TCKDB_BOOTSTRAP_PASSWORD` | - | Their first password. Changing it later does nothing; delete the line once you can sign in. |

## Object store

| Setting | Default | What it does |
|---|---|---|
| `S3_ACCESS_KEY` | `tckdb` | Access key. |
| `S3_SECRET_KEY` | `tckdb_secret` | Secret key. |
| `S3_BUCKET` | `tckdb-artifacts` | Bucket that holds uploaded files. |
| `S3_REGION` | `us-east-1` | Region. |
| `S3_ENDPOINT_URL` | `http://localhost:9000` | Address for programs outside Docker. The `selfhost` profile sets its own; an API started by `tckdb_deploy.sh` needs `http://seaweedfs:9000`. |
| `S3_SEAWEEDFS_MASTER_URL` | - | `http://seaweedfs:9333` lets the API report a full store and warn before it fills. |
| `SEAWEEDFS_JWT_KEY` | - | Secret of 16 or more characters that the bundled store requires. |

## Accounts and sign-in

| Setting | Default | What it does |
|---|---|---|
| `AUTH_ALLOW_OPEN_REGISTRATION` | `true` | Anyone may create an account. Must be `false` on a server. |
| `ACCOUNT_REQUESTS_ENABLED` | `true` | The request-an-account form. |
| `ACCOUNT_REQUEST_MAX_PENDING` | `200` | Requests waiting before the form closes. |
| `ACCOUNT_INVITE_TTL_HOURS` | `168` | Hours an invite link works. |
| `ACCOUNT_REQUEST_DECLINED_RETENTION_DAYS` | `90` | Days before a declined request's personal details are cleared. |
| `ACCOUNT_REQUEST_APPROVED_RETENTION_DAYS` | `30` | The same for an approved request. |
| `SESSION_COOKIE_SECURE` | `true` | Send the sign-in cookie over HTTPS only. |
| `SESSION_COOKIE_ALLOW_PLAIN_HTTP` | `false` | Lets a `shared_private` server set the line above to `false`. |
| `SESSION_COOKIE_SAMESITE` | `lax` | Cookie policy for links from other sites. |
| `SESSION_COOKIE_HTTPONLY` | `true` | Hide the cookie from page scripts. |

## What the API exposes

| Setting | Default | What it does |
|---|---|---|
| `EXPOSE_API_DOCS` | `true` | The interactive `/docs` console. Must be `false` on a server. |
| `EXPOSE_API_REFERENCE` | `false` | A read-only reference at `/redoc` and `/openapi.json`. |
| `LEGACY_READS_REQUIRE_AUTH` | `true` | Older routes that show database ids need a login. |
| `ALLOW_PUBLIC_INTERNAL_IDS` | `false` | Show database ids in public answers. |
| `PAGING_CURSOR_KEY` | - | Secret of 32 or more characters that seals paging cursors. Required on a server. |
| `CORS_ALLOW_ORIGINS` | - | Browser apps on other sites that may call the API, separated by commas, such as `https://app.example.org`. |
| `CORS_ALLOW_CREDENTIALS` | `false` | Let those apps send the sign-in cookie. |
| `CORS_ALLOW_METHODS` | `GET,POST,OPTIONS` | Methods they may use. |
| `CORS_ALLOW_HEADERS` | `Authorization,Content-Type,X-API-Key` | Headers they may send. |

## Rate limits

Requests allowed per minute unless the name says per hour. `0` refuses every
request.

| Setting | Default | What it does |
|---|---|---|
| `RATE_LIMIT_ENABLED` | `true` | Must be `true` on a server. |
| `RATE_LIMIT_ANON_READ_PER_MINUTE` | `60` | Reads without an account, per address. |
| `RATE_LIMIT_AUTH_READ_PER_MINUTE` | `300` | Reads with a key or session. |
| `RATE_LIMIT_AUTH_WRITE_PER_MINUTE` | `30` | Uploads and other changes. |
| `RATE_LIMIT_BUNDLE_DRY_RUN_PER_MINUTE` | `10` | Bundle dry runs. |
| `RATE_LIMIT_ANON_OTHER_PER_MINUTE` | `20` | Anything else without an account. |
| `RATE_LIMIT_NAME_SEARCH_ANON_PER_MINUTE` | `30` | Name search without an account. |
| `RATE_LIMIT_NAME_SEARCH_AUTH_PER_MINUTE` | `120` | Name search with a key or session. |
| `RATE_LIMIT_NAME_SEARCH_IP_PER_MINUTE` | `120` | Name search per address, whoever asks. |
| `RATE_LIMIT_AUTH_LOGIN_PER_MINUTE` | `10` | Sign-in attempts per address. |
| `RATE_LIMIT_REGISTER_PER_HOUR` | `10` | New accounts per address. |
| `RATE_LIMIT_ACCOUNT_REQUEST_PER_HOUR` | `5` | Account requests per address. |

## Size limits

| Setting | Default | What it does |
|---|---|---|
| `ANONYMOUS_MAX_BODY_BYTES` | `1048576` | Largest request without an account, in bytes. `0` removes the limit. |
| `BUNDLE_MAX_BODY_BYTES` | `5242880` | Largest contribution bundle, in bytes. `0` removes the limit. |
| `BUNDLE_MAX_RECORDS` | `500` | Records in one bundle. `0` removes the limit. |
| `NAME_SEARCH_STATEMENT_TIMEOUT_MS` | `2000` | Longest name-search query, in milliseconds. |
| `PUBLIC_MAX_LIMIT` | `200` | Largest page of results. |
| `PUBLIC_MAX_OFFSET` | `10000` | Furthest offset into results. |
| `MAX_GEOMETRY_ATOMS_PUBLIC` | `500` | Atoms in one geometry answer. |
| `MAX_FULL_CALCULATIONS_PUBLIC` | `100` | Calculations in one full answer. |
| `MAX_FULL_GEOMETRIES_PUBLIC` | `100` | Geometries in one full answer. |
| `MAX_FULL_ARTIFACTS_PUBLIC` | `100` | Files listed in one full answer. |
| `MAX_FULL_CONFORMER_GROUPS_PUBLIC` | `100` | Conformer groups in one full answer. |
| `MAX_FULL_ATOM_MAP_PAIRS_PUBLIC` | `2000` | Atom-map pairs in one full answer. |

## Clients, logs and outside services

| Setting | Default | What it does |
|---|---|---|
| `MIN_SUPPORTED_TCKDB_CLIENT_VERSION` | `0.97.0` | Oldest `tckdb-client` that may upload. |
| `ENFORCE_TCKDB_CLIENT_VERSION_ON_WRITES` | `true` | Refuse older clients. |
| `LOG_FORMAT` | `text` | `json` writes one object per line. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `TCKDB_METRICS_PORT` | - | Port for Prometheus metrics, inside the container network. Unset is off. Never publish it: it has no login. |
| `TCKDB_METRICS_HOST` | `127.0.0.1` | Address the metrics port listens on. The API image sets `0.0.0.0`. |
| `TCKDB_CONTACT_EMAIL` | - | Address added to lookups at Crossref, which then uses its faster pool. |

## Machine reviewer

Off unless `AI_REVIEW_ASSISTANT_MODE` is set.

| Setting | Default | What it does |
|---|---|---|
| `AI_REVIEW_ASSISTANT_MODE` | `off` | `off`, `cloud` or `local`. |
| `LLM_PRECHECK_MODEL` | - | Model name. |
| `LLM_PRECHECK_API_KEY_ENV` | - | Name of the variable that holds the API key. |
| `LLM_PRECHECK_BASE_URL` | - | Address of the model server. |
| `LLM_PRECHECK_TIMEOUT_SECONDS` | `180` | Longest model call. |
| `LLM_PRECHECK_MAX_INPUT_TOKENS` | `16000` | Size of the review context. |
| `LLM_PRECHECK_MAX_OUTPUT_TOKENS` | `1200` | Size of the answer. |
| `LLM_PRECHECK_THINKING_BUDGET_TOKENS` | `1024` | Local only: reasoning tokens per call. |
| `LLM_PRECHECK_MAX_STEPS` | `6` | Local only: model calls per review. |
| `LLM_PRECHECK_MAX_TOOL_CALLS` | `10` | Local only: tool calls per review. |
| `LLM_PRECHECK_RUN_WALL_SECONDS` | `900` | Local only: longest review. |
| `LLM_PRECHECK_STRUCTURED_OUTPUT` | `json_schema` | Local only: `json_object` for servers that do not enforce a schema. |
| `LLM_PRECHECK_INCLUDE_ARTIFACT_TEXT` | `false` | Send text of uploaded files to the model. |
| `LLM_PRECHECK_INCLUDE_COORDINATES` | `false` | Send coordinates to the model. |
| `LLM_PRECHECK_STORE_FULL_CONTEXT` | `false` | Keep what was sent. |
| `REFERENCE_ENTHALPY_TABLE_PATH` | - | CSV of reference enthalpies to compare with; see [Public server](self_hosted_single_node.md#optional-a-reference-enthalpy-table-for-the-machine-reviewer). |
| `REFERENCE_ENTHALPY_TABLE_SOURCE` | - | Name cited for that table. |
| `REFERENCE_ENTHALPY_UNCERTAINTY_KIND` | - | What its uncertainties are, such as `95% confidence limit`. |
