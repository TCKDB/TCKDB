#!/usr/bin/env bash
# Deploy a published tckdb-mcp image (the read-only MCP tools over HTTP) to a
# host that already runs the API and the frontend, without docker compose.
#
# The container joins the API's Docker network under the alias tckdb-mcp, which
# is the name the frontend's nginx proxies /mcp to. No port is published: the
# frontend is the only caller, which is why TCKDB_MCP_TRUSTED_PROXIES is "*".
#
# USAGE
#   tckdb_mcp_deploy.sh sha-<40-char-commit>
#   tckdb_mcp_deploy.sh --check
#   tckdb_mcp_deploy.sh -h | --help
#
# Site settings (TRUSTED_PROXY_HEADER, TCKDB_PUBLIC_BASE_URL,
# TCKDB_MCP_ALLOWED_ORIGINS, ...) come from an optional env file:
# TCKDB_MCP_ENV_FILE, else <repository root>/.env.mcp when it exists. The
# service holds no key, so the file must not set TCKDB_API_KEY. Its contents
# are never printed.
#
# After the swap the script checks /healthz inside the container, then calls
# the tckdb_health tool through the frontend (TCKDB_MCP_CHECK_URL, default
# http://127.0.0.1:8011/mcp; set it empty to skip), which also proves the
# nginx route and the API behind it. A failed check restores the previous
# container.
#
# ENVIRONMENT
#   TCKDB_MCP_IMAGE_REPO       image repository, default laxzal/tckdb-mcp
#   TCKDB_MCP_CONTAINER        container name, default tckdb-mcp
#   TCKDB_API_CONTAINER        the API container, default tckdb-api
#   TCKDB_MCP_NETWORK          the API's Docker network, default tckdbv2_default
#   TCKDB_MCP_CHECK_URL        MCP endpoint probed after the swap; empty skips it
#   TCKDB_MCP_LOCK_FILE        lock file, default /tmp/tckdb-mcp-deploy.lock
#   TCKDB_MCP_HEALTH_ATTEMPTS  health attempts, one per second, default 30
#   TCKDB_MCP_ENV_FILE         env file for the container, default <repository root>/.env.mcp
#
# EXIT CODES
#   0  deployed (or --check, --help)
#   1  refused, or failed and rolled back
#   2  failed and the previous container could not be restored
set -euo pipefail

IMAGE_REPO="${TCKDB_MCP_IMAGE_REPO:-laxzal/tckdb-mcp}"
CONTAINER="${TCKDB_MCP_CONTAINER:-tckdb-mcp}"
ALIAS="tckdb-mcp"
API_CONTAINER="${TCKDB_API_CONTAINER:-tckdb-api}"
NETWORK="${TCKDB_MCP_NETWORK:-tckdbv2_default}"
CHECK_URL="${TCKDB_MCP_CHECK_URL-http://127.0.0.1:8011/mcp}"
LOCK_FILE="${TCKDB_MCP_LOCK_FILE:-/tmp/tckdb-mcp-deploy.lock}"
HEALTH_ATTEMPTS="${TCKDB_MCP_HEALTH_ATTEMPTS:-30}"
REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/../.." && pwd -P)"
ENV_FILE="${TCKDB_MCP_ENV_FILE:-}"
if [[ -z "$ENV_FILE" && -f "$REPO_ROOT/.env.mcp" ]]; then
    ENV_FILE="$REPO_ROOT/.env.mcp"
fi
HAS_PREVIOUS=false
PREVIOUS_CONTAINER=""
INCUMBENT_ID=""

die() { echo "error: $*" >&2; exit 1; }
usage() { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; }

for arg in "$@"; do
    case "$arg" in -h|--help) usage; exit 0 ;; esac
done

[[ "$HEALTH_ATTEMPTS" =~ ^[1-9][0-9]{0,2}$ ]] || die "TCKDB_MCP_HEALTH_ATTEMPTS must be an integer 1-999"
command -v jq >/dev/null 2>&1 || die "jq is required"
if [[ -n "$ENV_FILE" ]]; then
    [[ -f "$ENV_FILE" ]] || die "env file $ENV_FILE does not exist"
    ! grep -Eq '^[[:space:]]*(export[[:space:]]+)?TCKDB_API_KEY=' "$ENV_FILE" \
        || die "the env file sets TCKDB_API_KEY; the MCP service forwards each caller's key and must hold none"
fi

running_image() {
    docker inspect "$CONTAINER" --format '{{.Config.Image}}' 2>/dev/null || echo "(not running as a container)"
}

if [[ "${1:-}" == "--check" ]]; then
    echo "container: $(running_image)"
    echo "health:    $(docker inspect "$CONTAINER" --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' 2>/dev/null || echo -)"
    echo "network:   $NETWORK (alias $ALIAS)"
    echo "env file:  ${ENV_FILE:-(none)}"
    exit 0
fi

TAG="${1:-}"
[[ "$TAG" =~ ^sha-[0-9a-f]{40}$ ]] || die "usage: $0 sha-<40-char-commit>|--check"
IMAGE="${IMAGE_REPO}:${TAG}"

exec 9>"$LOCK_FILE"
flock -n 9 || die "another MCP deployment holds $LOCK_FILE"

docker inspect "$API_CONTAINER" >/dev/null 2>&1 || die "required API container '$API_CONTAINER' does not exist"
docker network inspect "$NETWORK" >/dev/null 2>&1 || die "required Docker network '$NETWORK' does not exist"

echo "==> deploying $IMAGE"
# Pull first, so an unavailable tag leaves the running service untouched.
docker pull --quiet "$IMAGE" >/dev/null || die "could not pull $IMAGE"

# One probe of the new container. Quiet: failures while it starts are expected,
# and only the last reason is reported if the whole window runs out.
verify_mcp() {
    docker exec "$CONTAINER" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8020/healthz', timeout=4)" \
        >/dev/null 2>&1 || { LAST_FAILURE="/healthz inside the container did not answer"; return 1; }
    [[ -z "$CHECK_URL" ]] && return 0
    local body
    body="$(curl -s --max-time 10 -X POST "$CHECK_URL" \
        -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
        -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"tckdb_health","arguments":{}}}')" \
        || { LAST_FAILURE="POST $CHECK_URL failed"; return 1; }
    jq -e '.result.isError == false and (.result.content[0].text | fromjson | .status == "ok")' \
        <<<"$body" >/dev/null 2>&1 \
        || { LAST_FAILURE="tckdb_health through $CHECK_URL did not report ok"; return 1; }
}

restore_previous() {
    echo "error: $1; restoring the previous MCP container" >&2
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    if ! "$HAS_PREVIOUS"; then
        echo "first install removed; /mcp answers 502 until a deploy succeeds" >&2
        return 0
    fi
    [[ "$(docker inspect "$PREVIOUS_CONTAINER" --format '{{.Id}}' 2>/dev/null || true)" == "$INCUMBENT_ID" ]] \
        || { echo "manual recovery: inspect docker ps -a before changing $CONTAINER" >&2; return 1; }
    docker rename "$PREVIOUS_CONTAINER" "$CONTAINER" && docker start "$CONTAINER" >/dev/null \
        || { echo "manual recovery: docker rename $PREVIOUS_CONTAINER $CONTAINER && docker start $CONTAINER" >&2; return 1; }
    echo "restored: $PREVIOUS_IMAGE" >&2
}

if docker inspect "$CONTAINER" >/dev/null 2>&1; then
    HAS_PREVIOUS=true
    PREVIOUS_IMAGE="$(running_image)"
    INCUMBENT_ID="$(docker inspect "$CONTAINER" --format '{{.Id}}')"
    PREVIOUS_CONTAINER="${CONTAINER}-previous-${INCUMBENT_ID:0:12}"
    docker inspect "$PREVIOUS_CONTAINER" >/dev/null 2>&1 \
        && die "preservation name $PREVIOUS_CONTAINER is already occupied; inspect it before retrying"
else
    echo "    no existing container named $CONTAINER: performing a first install"
fi

# From here on, any failure or signal puts the previous container back.
trap 'trap - ERR INT TERM; restore_previous "deployment interrupted"; exit 1' ERR INT TERM

if "$HAS_PREVIOUS"; then
    # Stopped and kept under another name, so a failed candidate can be undone exactly.
    docker stop "$CONTAINER" >/dev/null
    docker rename "$CONTAINER" "$PREVIOUS_CONTAINER"
fi

RUN_ARGS=(--network "$NETWORK" --network-alias "$ALIAS" --restart unless-stopped
    --log-opt max-size=10m --log-opt max-file=5
    -e "TCKDB_BASE_URL=http://${API_CONTAINER}:8010/api/v1" -e "TCKDB_MCP_TRUSTED_PROXIES=*")
[[ -n "$ENV_FILE" ]] && RUN_ARGS+=(--env-file "$ENV_FILE")
docker run -d --name "$CONTAINER" "${RUN_ARGS[@]}" "$IMAGE" >/dev/null

LAST_FAILURE="no probe ran"
for attempt in $(seq 1 "$HEALTH_ATTEMPTS"); do
    if verify_mcp; then
        trap - ERR INT TERM
        if "$HAS_PREVIOUS" && ! docker rm "$PREVIOUS_CONTAINER" >/dev/null; then
            echo "warning: deployed, but the preserved container remains: $PREVIOUS_CONTAINER" >&2
        fi
        echo "==> MCP healthy (attempt ${attempt}/${HEALTH_ATTEMPTS})"
        echo "==> deployed $IMAGE"
        exit 0
    fi
    sleep 1
done

trap - ERR INT TERM
echo "error: MCP not healthy after ${HEALTH_ATTEMPTS} attempts: $LAST_FAILURE" >&2
docker logs "$CONTAINER" 2>&1 | tail -30 >&2 || true
restore_previous "candidate $IMAGE failed its health check" || exit 2
exit 1
