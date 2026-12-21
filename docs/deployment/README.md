# Self-host TCKDB

Run your own TCKDB with Docker. A download and two commands give you the
database, the object store, the API and the web UI, with every password
generated for you.

<figure class="tk-figure">
--8<-- "assets/install-flow.svg"
</figure>

## What you need

- `curl`, `bash` and `openssl`.
- Docker Engine or Docker Desktop with Compose v2. Check with `docker compose version`.
- A 64-bit machine, x86_64 or arm64. The images are built for both, so a
  Raspberry Pi 4 or 5 on a 64-bit OS works.
- About 5 GB of disk for the images, plus room for your data. Use an SSD, not an SD card.
- 4 GB of RAM. 8 GB is more comfortable.

## Install

Run these in order. After the `cd`, every command on this page runs from
that directory.

```bash
VERSION=0.4.1
curl -fLO https://github.com/TCKDB/TCKDB/releases/download/v$VERSION/tckdb-selfhost-$VERSION.tar.gz
curl -fLO https://github.com/TCKDB/TCKDB/releases/download/v$VERSION/tckdb-selfhost-$VERSION.tar.gz.sha256
sha256sum -c tckdb-selfhost-$VERSION.tar.gz.sha256
tar xzf tckdb-selfhost-$VERSION.tar.gz
cd tckdb-selfhost-$VERSION
./tckdb env
./tckdb up
```

`./tckdb` is the one command for everything below. It runs `docker compose`
from this directory with the env files and the profiles from
`.env.selfhosted`, so you never type those flags. `./tckdb --help` lists its
commands. The last two lines are the same as:

```bash
backend/scripts/ops/tckdb_make_env.sh
docker compose --env-file .env.selfhosted --env-file .env.db-admin \
    --profile selfhost up -d --wait
```

Give `--profile` once for each profile in `COMPOSE_PROFILES`. A single
`--profile selfhost` replaces that list, so a stack made with `--access https`
or `--access cloudflare` would start without Caddy or the tunnel.

On macOS, check the download with `shasum -a 256 -c` instead of `sha256sum -c`.

**1. Download the bundle.** Each [release](https://github.com/TCKDB/TCKDB/releases)
carries `tckdb-selfhost-<version>.tar.gz`: the compose file, the env
templates, the Caddyfile and the scripts, at the same paths as in the
repository. The application itself comes as published images, whose default
tag is the bundle's version.

**On a server, use a stable path.** Each release unpacks into its own
directory, so point a symlink at the current one and use the symlink in
systemd units, cron jobs and scripts. The example units expect `/opt/tckdb`:

```bash
sudo tar xzf tckdb-selfhost-$VERSION.tar.gz -C /opt
sudo ln -sfn /opt/tckdb-selfhost-$VERSION /opt/tckdb
cd /opt/tckdb
```

An upgrade then moves the symlink, and nothing that names `/opt/tckdb`
changes.

**From a git checkout.** Developers can use a clone instead:
`git clone https://github.com/TCKDB/TCKDB.git && cd TCKDB`, then the same
two commands. There `make selfhost` does both in one go, running the env
script only if the env files are missing.

**2. Make the env files.** `./tckdb env` runs `tckdb_make_env.sh`, which asks
a few questions. Press Enter to take the default:

| Question | Default |
|---|---|
| Who should reach TCKDB? | this machine only. See [Make it reachable](#make-it-reachable) for the other three answers |
| Deployment mode | `shared_private`, or `hosted_public` for the internet answers (`local` for a laptop) |
| Administrator username | `admin` |
| Administrator email | none |

It writes two files, both readable by you only:

- `.env.selfhosted` holds the API's settings and secrets.
- `.env.db-admin` holds the database admin and owner passwords and the first
  administrator. The database container and the one-off `init` container
  use it. The API never sees it.

It generates every password and prints the administrator's password once.
Save it. `--yes` takes every default without asking, each question has a
flag, and `--set KEY=VALUE` sets anything else, such as
`--set TCKDB_WEB_PORT=9011`. Run `./tckdb env --help` for the list.
It will not overwrite existing files unless you pass `--force`.

**3. Start the stack.** `./tckdb up` runs `up -d --wait`. Compose starts the
services in this order:

1. `db` (Postgres with the RDKit cartridge) and `seaweedfs` (the S3 object store).
2. `init` sets up the database roles, runs the migrations, creates the first
   administrator and exits. It runs on every start. Steps already done are
   skipped, with one exception: if the first administrator was deactivated,
   `init` reactivates it, and if its role was changed, `init` fails and the
   API does not start. To retire that account, change
   `TCKDB_BOOTSTRAP_USERNAME` in `.env.db-admin` to the account that should
   stay an administrator.
3. `tckdb-api` and `frontend` start once `init` has succeeded.

`--wait` returns when everything is healthy. The first start downloads the
images. With the images already downloaded, the stack is healthy about 50
seconds after unpacking the bundle.

The stack refuses to start while a secret is empty or still a `change-me`
placeholder.

## Day to day

Run these from the install directory. Each is `docker compose` with the env
files and profiles added, except the ones that run a script.

| Command | What it does |
|---|---|
| `./tckdb up` | start or update the stack, and wait until it is healthy |
| `./tckdb down` | stop and remove the containers of every profile; the data stays |
| `./tckdb restart [service]` | restart one service or all of them |
| `./tckdb ps` | list the containers |
| `./tckdb logs tckdb-api -f` | follow a service's log (`tckdb-api` is the API; leave the name out for all) |
| `./tckdb pull` | pull the images |
| `./tckdb status` | the container list, then the API's `/api/v1/status` |
| `./tckdb config` | list the services the profiles enable |
| `./tckdb upgrade` | upgrade a git checkout, see [Upgrade](#upgrade) |
| `./tckdb backup` | back up the database, see [Back up](#back-up) |
| `./tckdb compose ...` | any other compose command, such as `./tckdb compose exec -T db true` |

`TCKDB_ENV_FILE` names a different env file, and `--profile NAME` before the
command chooses the profiles for that one command. `./tckdb COMMAND --help`
describes a command.

## What you get

| | Address |
|---|---|
| Web UI | <http://127.0.0.1:8011> |
| API | `http://127.0.0.1:8010/api/v1` |
| Administrator | the username you chose, with the printed password |
| Data | Compose volumes `tckdb_pgdata` (database) and `tckdb_seaweedfs` (files) |

Open the web UI and log in as the administrator. With the default answer
every port binds to 127.0.0.1, so nothing is reachable from another machine
yet.

## Make an API key

Scripts, `tckdb-client` and ARC send an API key with every upload. Log in
and mint one:

```bash
TCKDB_BASE_URL=http://127.0.0.1:8010/api/v1 \
    backend/scripts/tckdb_auth.sh login-create-key
source .tckdb_auth.env
```

The script asks for your username and password, then writes `TCKDB_BASE_URL`
and `TCKDB_API_KEY` to `.tckdb_auth.env` (mode 600). Point any client at
those two values. More users, roles and key handling are on
[Admin accounts and API keys](admin_auth_quickstart.md).

## Check it

```bash
backend/scripts/check_selfhosted_deployment.sh
./tckdb status
```

The first checks that no secret is a placeholder, that every container is
running and healthy, that the RDKit extension is installed, that the database
is at the latest migration, and that the API answers. It exits non-zero if any
check fails. `./tckdb status` is the quick look: the container list and the
status route.

## Make it reachable

TCKDB starts on this machine only. To let others in, answer the env
script's first question, or pass `--access`. The script then sets the
address, the cookies and the rate limiter's client header together, and
prints the start command.

<figure class="tk-figure">
--8<-- "assets/reachable-ports.svg"
</figure>

| Who reaches it | `--access` | Ports opened | Profiles |
|---|---|---|---|
| This machine only | `local` (default) | none | `selfhost` |
| Your lab network | `lan` | the web UI port, on the lab address | `selfhost` |
| The internet, with your domain name | `https` | 80/tcp, 443/tcp, 443/udp | `selfhost`, `caddy` |
| The internet, no open port | `cloudflare` | none | `selfhost`, `cloudflare` |

The database (5432), the object store (9000) and the API port (8010) stay on
127.0.0.1 in every option. The script records the profiles in
`.env.selfhosted` as `COMPOSE_PROFILES`, so `./tckdb up`, `./tckdb down` and
`make selfhost` use the right ones. Each `./tckdb up` below is the same as
`docker compose --env-file .env.selfhosted --env-file .env.db-admin` followed
by one `--profile` for each profile in the table and `up -d --wait`.

### 1. This machine only

The default. Open <http://127.0.0.1:8011>.

### 2. Your lab network

You need this machine's IPv4 address on the lab network. If the machine
runs a firewall, allow TCP 8011 from the lab.

```bash
./tckdb env --access lan --lan-address 192.168.1.20
./tckdb up
```

Options 2 and 3 need release 0.3.0 or newer; the default tag is. With 0.2.0 the API
refuses the plain-HTTP cookie setting and does not start, and the web UI passes
on any `X-Real-IP` a client sends.

Without `--lan-address` the script offers the address of the default route.
It sets:

- `TCKDB_WEB_BIND=192.168.1.20`. The web UI listens on that address, and no
  longer on 127.0.0.1.
- `TCKDB_PUBLIC_BASE_URL=http://192.168.1.20:8011/api/v1`.
- `TRUSTED_PROXY_HEADER=X-Real-IP`. The web UI sets `X-Real-IP` to the
  address each lab machine connects from, and drops any value the client
  sent.
- `SESSION_COOKIE_SECURE=false` and `SESSION_COOKIE_ALLOW_PLAIN_HTTP=true`.
  This is plain HTTP, so the login cookie crosses the network unencrypted.
  Use it only on a network you trust. Otherwise use option 3, or your own
  proxy with a lab certificate.

Check from another machine on the network:

```bash
curl -i http://192.168.1.20:8011/api/v1/health
```

Then open `http://192.168.1.20:8011` and log in.

Docker opens a published port ahead of ufw and firewalld rules. To limit
which machines can connect, filter at the network's firewall or in Docker's
`DOCKER-USER` chain. The script warns if the address is a public one.

Rootless Docker does not pass on the client's address: every lab machine
then looks like one client to the rate limiter.

### 3. The internet, with your domain name

You need:

- a domain name with a DNS A record (AAAA for IPv6) pointing at the
  server's public address;
- TCP 80 and 443, and UDP 443, reaching the server from the internet. Let's
  Encrypt checks the domain on port 80 or 443 before it issues a
  certificate.

```bash
./tckdb env --access https --domain tckdb.example.org --acme-email admin@example.org
./tckdb up
```

Options 2 and 3 need release 0.3.0 or newer; the default tag is.

The `caddy` profile adds [Caddy](https://caddyserver.com/) with
`deploy/caddy/Caddyfile`. On first start it gets a certificate for the
domain. It renews it, redirects HTTP to HTTPS, and passes every request to
the web UI over the compose network. The web UI port stays on 127.0.0.1.

The script sets `TCKDB_DOMAIN`, `TCKDB_ACME_EMAIL` (optional),
`TCKDB_PUBLIC_BASE_URL=https://tckdb.example.org/api/v1` and
`TRUSTED_PROXY_HEADER=X-Real-IP`. Caddy replaces `X-Real-IP` with the
address it was reached from. The mode is `hosted_public`; pass
`--mode shared_private` for a private group server.

Check:

```bash
curl -i https://tckdb.example.org/api/v1/health
./tckdb logs caddy
```

If no certificate arrives, the Caddy log says why. Usually the DNS record
does not point at the server yet, or port 80 or 443 is blocked.

### 4. The internet, with no open port

A tunnel dials out from the server. No port is opened and the server needs
no public address.

**Cloudflare Tunnel.** You need a domain on Cloudflare and a tunnel: in the
Zero Trust dashboard, Networks → Tunnels → Create a tunnel → Cloudflared.
Copy its token. Give the tunnel a public hostname with the service
`http://127.0.0.1:8011`.

```bash
./tckdb env --access cloudflare --domain tckdb.example.org
./tckdb up
```

The script asks for the token. Without a terminal, add
`CLOUDFLARED_TUNNEL_TOKEN=<token>` to `.env.selfhosted`. It sets
`TRUSTED_PROXY_HEADER=CF-Connecting-IP`, which Cloudflare's edge sets.
Check with `curl -i https://tckdb.example.org/api/v1/health`.
[Public server](self_hosted_single_node.md#cloudflare-tunnel) has the
details.

**Tailscale.** For devices on your tailnet. You need Tailscale on the
server, with MagicDNS and HTTPS certificates turned on for the tailnet.

```bash
./tckdb env --public-url https://tckdb.your-tailnet.ts.net
./tckdb up
tailscale serve --bg 8011
```

`tailscale serve` gives the web UI an HTTPS address on the tailnet,
`https://<machine name>.<tailnet name>.ts.net`. Use that address as the
public URL. Leave `TRUSTED_PROXY_HEADER` unset. Check from another tailnet
device with `curl -i https://<machine name>.<tailnet name>.ts.net/api/v1/health`.
To give people outside your tailnet the same private access, share the
machine with them from the admin console (Machines → the machine → Share).
They need a Tailscale account and see only that machine.

**Tailscale Funnel.** Opens the same `.ts.net` address to the whole
internet. Visitors need no Tailscale, the address does not change when the
server restarts, and no port is opened. Every record is then readable by
anyone with the address: reading needs no account. Job files, deposits and
review still need a login.

1. Install Tailscale on the server and sign in:

    ```bash
    curl -fsSL https://tailscale.com/install.sh | sh
    sudo tailscale up
    ```

2. In the Tailscale admin console, on the DNS page, turn on MagicDNS and
   HTTPS certificates.

3. Find the machine's address:

    ```bash
    tailscale status --json | python3 -c \
        "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))"
    ```

4. Make the env files with that address and start TCKDB:

    ```bash
    ./tckdb env --public-url https://<machine>.<tailnet>.ts.net --mode hosted_public
    ./tckdb up
    ```

5. Open it to the internet:

    ```bash
    sudo tailscale funnel --bg 8011
    tailscale funnel status
    ```

    The first time, the command prints a link to allow Funnel for this
    machine. Open it, allow Funnel, and run the command again.

6. Check from a device outside the tailnet, such as a phone on mobile data:
   `curl -i https://<machine>.<tailnet>.ts.net/api/v1/health`.

The public name can take a few minutes to resolve after Funnel is turned
on. The first request also makes Tailscale fetch the certificate, and a
browser that connects during that fetch reports a TLS error
(`SSL_ERROR_INTERNAL_ERROR_ALERT` in Firefox); reload. Funnel serves HTTPS
on port 443 only. The server must stay on: when it is off, the address
does not answer. `sudo tailscale funnel reset` closes public access and
leaves TCKDB running.

### Your own proxy

Already run nginx, Traefik or an institutional proxy? Keep option 1 and
point the proxy at `127.0.0.1:8011` for the web UI and the API together, or
`127.0.0.1:8010` for the API alone.

<figure class="tk-figure">
--8<-- "assets/what-runs-where.svg"
</figure>

Set `TCKDB_PUBLIC_BASE_URL` to the public address, ending in `/api/v1`. Set
`TRUSTED_PROXY_HEADER=X-Real-IP` only if the proxy overwrites `X-Real-IP`
with the client's address. The web UI keeps an `X-Real-IP` that arrives
from this machine, so a proxy that passes the client's value on lets the
client choose its own rate-limit key. [Lab server](shared-private-deployment.md#reverse-proxy)
has an nginx example.

The web UI trusts `X-Real-IP` only from its own IPv4 Docker networks, which
is where a connection to `127.0.0.1:8011` arrives from. Point the proxy at
`127.0.0.1`, not at `localhost` (which may resolve to `::1`) or the
machine's own address. From anywhere else the header is replaced and every
request looks like it came from the proxy.

### Change an existing install

Edit `.env.selfhosted` to match the option: `TCKDB_WEB_BIND`,
`TCKDB_PUBLIC_BASE_URL`, `TRUSTED_PROXY_HEADER`, `DEPLOYMENT_MODE`, the two
cookie settings, `TCKDB_DOMAIN` and `COMPOSE_PROFILES`. Then run `./tckdb up`,
which uses the profiles in `COMPOSE_PROFILES`. Compose recreates the containers whose settings
changed. Don't rerun the script with `--force`: it makes new database
passwords, which the existing database refuses.

## Upgrade

Each release has its own bundle. The data stays in the Compose volumes, and
the two env files carry over.

1. [Back up](#back-up) first.
2. Download, check and unpack the new release's bundle beside the old
   directory, as in [Install](#install).
3. Copy `.env.selfhosted` and `.env.db-admin` from the old directory into the
   new one. Don't run `./tckdb env` in the new directory: it makes new
   passwords, which the existing database refuses.

    The env files carry `COMPOSE_PROJECT_NAME`, and that is what makes the new
    directory use the old volumes: Compose starts every volume name with the
    project name, which is otherwise the directory's name. Check that
    `.env.selfhosted` has the line. If it has none (files written before the
    template set it), the new directory would start on new, empty volumes:
    add the project that `docker compose ls` shows, such as
    `COMPOSE_PROJECT_NAME=tckdb` for a clone in `TCKDB/`, before the first
    `up` there.

    Copy anything else you made or changed by hand as well: `.tckdb_auth.env`
    (the API key file from [Make an API key](#make-an-api-key)) and any edit
    to `deploy/caddy/Caddyfile`. The new bundle has its own Caddyfile, so
    carry an edit over rather than the old file.

4. If `.env.selfhosted` sets `TCKDB_IMAGE_TAG`, `TCKDB_API_IMAGE_TAG`,
   `TCKDB_FRONTEND_IMAGE_TAG` or `TCKDB_MCP_IMAGE_TAG`, delete each line or
   change it to the new release. A per-image line keeps its image on the old
   tag. Unset, the new compose file's default is used, which is the bundle's
   version.
5. With a symlink, point it at the new directory:
   `sudo ln -sfn /opt/tckdb-selfhost-<new version> /opt/tckdb`.
6. In the new directory, run `./tckdb up` again.

`init` runs the migrations before the new API starts.

**From a git checkout.** Run `git pull`, then steps 4 and 6 in the same
directory. Or let `./tckdb upgrade` do it, with `TCKDB_BACKUP_DEST` set to
the directory for the backup. It runs `deploy/scripts/tckdb_selfhost_upgrade.sh`
with your arguments, and the script can be run directly with the same effect.
A release bundle has no upgrade script: use the steps above.

```bash
TCKDB_BACKUP_DEST=/srv/tckdb/backups ./tckdb upgrade --check
TCKDB_BACKUP_DEST=/srv/tckdb/backups ./tckdb upgrade
TCKDB_BACKUP_DEST=/srv/tckdb/backups ./tckdb upgrade --release 0.5.0
```

- `--check` shows the running tag of each image and the newest one available,
  and changes nothing.
- With no option it follows `main`. It refuses if the working tree has
  uncommitted changes to tracked files, fetches, and pins each image to
  `sha-<commit>` of the newest `origin/main` commit that touched that image's
  build paths. If one of those tags is not in the registry (the build is
  queued or failed), it stops and names the image before changing anything.
  Otherwise it backs up the database, fast-forwards the checkout, writes the
  per-image tags into `.env.selfhosted`, pulls the TCKDB images, runs
  `up -d --wait` and checks `/api/v1/health`.
- `--release <version>` sets every image to a release instead and needs no git.
- The profiles come from `--profile` (repeatable), else
  `TCKDB_COMPOSE_PROFILES`, else `COMPOSE_PROFILES` in `.env.selfhosted`, else
  `selfhost`.

If the health check fails, the script puts the previous tags and commit back
and starts the stack again. It never restores the database: if a migration
ran, restore it yourself from the backup the script names. Run
`./tckdb upgrade --help` for every setting.

**Another image.** To run a tag other than the default, set
`TCKDB_IMAGE_TAG=<tag>` in `.env.selfhosted` and run `./tckdb up`. The tag
is a release such as `0.4.1` or `sha-<commit>`. One tag then names every TCKDB
image, so a `sha-` tag must come from a commit that built each of them. A
release tag carries every image that existed at that release; see
[Serve MCP over HTTP](mcp_over_http.md) for the MCP image.

Each image can have its own tag instead, which is what lets a host follow
`main`: an image is built only when its own paths change, so no single commit
usually has all of them.

| Variable | Image | Services |
|---|---|---|
| `TCKDB_API_IMAGE_TAG` | `laxzal/tckdb-api` | `tckdb-api`, `init`, `worker` |
| `TCKDB_FRONTEND_IMAGE_TAG` | `laxzal/tckdb-frontend` | `frontend` |
| `TCKDB_MCP_IMAGE_TAG` | `laxzal/tckdb-mcp` | `tckdb-mcp` |

Each falls back to `TCKDB_IMAGE_TAG`, and that to the release in the compose
file. `tckdb-api`, `init` and `worker` share one variable so the migrations
`init` runs always belong to the API that starts. A `sha-` tag for one image
needs only a commit that built that image. Keep the tags in the env file.
Passed only on the command line, they revert to the compose default on the
next `up`.

To roll back, point the symlink back and run `./tckdb up` from the old
directory, or set the previous tags. If the upgrade ran a migration,
restore the database backup as well.

## Back up

Back up three things:

- **The database.** This writes a compressed dump to the directory and checks
  it by restoring it into a scratch database:

    ```bash
    TCKDB_BACKUP_DEST=/srv/tckdb/backups ./tckdb backup
    ```

    By hand, this writes a dump to the current directory:

    ```bash
    ./tckdb compose exec -T db \
        sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > tckdb-$(date +%F).dump
    ```

    It is `docker compose --env-file .env.selfhosted --env-file .env.db-admin
    exec -T db ...`. Keep the `-T`. Without it Docker allocates a terminal,
    which corrupts the binary dump.

- **The files** in SeaweedFS. Copy the bucket with any S3 client, using the
  endpoint `http://127.0.0.1:9000` and the `S3_ACCESS_KEY` / `S3_SECRET_KEY`
  from `.env.selfhosted`.
- **Both env files.** The database roles keep the passwords they were created
  with, so a restore needs the same files.

Copy the backups to another machine. Scheduled backups, restore and rollback
are on [Public server](self_hosted_single_node.md#backups-and-restore).

## Stop and remove

```bash
./tckdb down
```

It stops and removes the containers of every profile, so none is left running
(a `down` that names only `selfhost` leaves Caddy or the tunnel behind). By
hand, name every profile: `docker compose --env-file .env.selfhosted
--env-file .env.db-admin --profile '*' down`. `down` keeps the data.
`./tckdb down -v` deletes the volumes, and with them every record and file.

The database passwords are set when the volume is first created. To change
one later, change the role first with `ALTER ROLE`, then the env file. The
command is in `.env.db-admin.example`. Use `./tckdb env --force` only
together with a fresh volume.

## Good to know

- The `selfhost` profile always uses the bundled SeaweedFS. For an external
  S3 store (AWS S3, Google Cloud Storage, an existing MinIO), run the API
  container with `backend/scripts/ops/tckdb_deploy.sh` instead. Its header
  lists the settings; `tckdb_deploy.sh --help` prints it, as `--help` does
  for every script in `backend/scripts/ops/`, `tckdb_backup.sh` included.
- `TCKDB_BOOTSTRAP_PASSWORD` can be removed from `.env.db-admin` after the
  first start.
- `TCKDB_API_PORT`, `TCKDB_WEB_PORT`, `DB_PORT` and `S3_PORT` move the
  loopback ports. `TCKDB_HTTP_PORT` and `TCKDB_HTTPS_PORT` move Caddy's.
- `DB_MAX_CONNECTIONS` sets Postgres's `max_connections` (default 200). A new
  value takes effect only after `up -d --force-recreate db`, not a restart.
- Uploads are processed inside the API by default. To run a separate upload
  worker from the same image, set `TCKDB_INLINE_WORKER=false`, add `worker` to
  `COMPOSE_PROFILES` in `.env.selfhosted` and run `./tckdb up`.

## Next

- [Which setup do I need?](deployment_modes.md)
- [Production checklist](production_checklist.md) before anyone else can
  reach it.
- [Troubleshooting](troubleshooting.md)
- Operator runbooks on GitHub:
  [migrations on a live database](../../backend/docs/deployment/migrations.md),
  [monitoring](../../backend/docs/deployment/monitoring.md),
  [moving from MinIO to SeaweedFS](../../backend/docs/deployment/migrating_minio_to_seaweedfs.md),
  [cutting a citable dataset release](../../backend/docs/deployment/cutting_a_dataset_release.md).
