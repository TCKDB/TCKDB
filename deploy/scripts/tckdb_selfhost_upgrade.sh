#!/usr/bin/env bash
# Upgrade a compose self-host to new TCKDB images, with a backup and a rollback.
#
# WHAT IT DOES, IN ORDER, AND WHY THE ORDER MATTERS
#   1. Work out the tag of every TCKDB image the stack runs. Following `main`,
#      each image gets `sha-<commit>`, where the commit is the newest one on
#      origin/main that touched that image's build paths. An image is built
#      only when its own paths change, so the images of one commit rarely all
#      exist; each image is pinned to the commit that last built it. With
#      --release all of them get the release tag.
#   2. Check that every one of those tags is in the registry. If one is not (a
#      build is queued or failed), stop and name it. Nothing has changed yet.
#   3. Back up the database with tckdb_backup.sh.
#   4. Save the env file and the git commit, for rollback.
#   5. Fast-forward the checkout to origin/main, so the compose file is the
#      one the images were built from (following main only).
#   6. Write TCKDB_API_IMAGE_TAG, TCKDB_FRONTEND_IMAGE_TAG and, with the `mcp`
#      profile, TCKDB_MCP_IMAGE_TAG into the env file. TCKDB_IMAGE_TAG is left
#      as it is; the per-image variables win over it.
#   7. `docker compose pull` of the TCKDB services only. A failed pull restores
#      the env file and the commit; nothing was restarted.
#   8. `docker compose up -d --wait`. The `init` service runs the migrations
#      before the API starts.
#   9. Verify /api/v1/health through the web UI's port.
#
#   If step 8 or 9 fails, the previous env file and commit are restored and
#   `up -d --wait` runs again. The database is NEVER restored automatically: a
#   restore discards everything written since the backup, so a person decides.
#   If a migration ran, the old images may not work on the new schema, and the
#   database has to be restored from the backup taken in step 3.
#
#   tckdb_deploy.sh serves the single-container setup and is not used here.
#
# USAGE
#   tckdb_selfhost_upgrade.sh [--profile NAME]...             follow main
#   tckdb_selfhost_upgrade.sh --release VERSION [--profile NAME]...
#   tckdb_selfhost_upgrade.sh --check [--profile NAME]...
#   tckdb_selfhost_upgrade.sh --paths
#
# OPTIONS
#   (none)            follow main: refuse if the working tree has uncommitted
#                     changes to tracked files or HEAD is not an ancestor of
#                     origin/main, fetch, then upgrade as above
#   --release V       set every image to release V (a leading v is dropped)
#                     instead of following main; needs no git
#   --check           show the running tag of each image and the newest tag
#                     available, and change nothing but the remote-tracking
#                     refs the fetch updates
#   --profile NAME    compose profile; repeat for several. Without it the
#                     profiles come from TCKDB_COMPOSE_PROFILES, else
#                     COMPOSE_PROFILES in the env file, else `selfhost`
#   --paths           print `<image> <path>` for each path whose change
#                     builds that image, and exit
#   -h, --help        show this help
#
# ENVIRONMENT
#   TCKDB_ENV_FILE          the stack's env file, default <repository>/.env.selfhosted
#   TCKDB_ADMIN_ENV_FILE    the second env file, default .env.db-admin beside
#                           the first; passed to compose when it exists
#   TCKDB_BACKUP_DEST       required except for --check and --paths: directory
#                           for the backup (see tckdb_backup.sh)
#   TCKDB_COMPOSE_PROFILES  comma-separated profiles when no --profile is given
#   TCKDB_HEALTH_URL        default http://<TCKDB_WEB_BIND>:<TCKDB_WEB_PORT>/api/v1/health,
#                           the two read from the env file (127.0.0.1 and 8011
#                           when unset; 0.0.0.0 is reached as 127.0.0.1)
#   TCKDB_HEALTH_RETRIES    health attempts, default 10
#   TCKDB_HEALTH_INTERVAL   seconds between attempts, default 3
#
# EXAMPLES
#   TCKDB_BACKUP_DEST=/srv/tckdb/backups tckdb_selfhost_upgrade.sh --check
#   TCKDB_BACKUP_DEST=/srv/tckdb/backups tckdb_selfhost_upgrade.sh
#   TCKDB_BACKUP_DEST=/srv/tckdb/backups tckdb_selfhost_upgrade.sh --release 0.5.0 --profile selfhost --profile cloudflare
#
# EXIT CODES
#   0  upgraded (or --check, --paths, --help)
#   1  refused, failed, or rolled back
#   2  usage error
set -euo pipefail

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; }
die() { echo "error: $*" >&2; exit 1; }
usage_error() { echo "error: $*" >&2; echo "run with --help for usage" >&2; exit 2; }
say() { echo "==> $*"; }

for arg in "$@"; do
    case "$arg" in -h|--help) usage; exit 0 ;; esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

# The paths that build each image: `on.push.paths` of the matching
# .github/workflows/build-<image>-image.yml, verbatim. A test keeps them equal.
IMAGES=(api frontend mcp)
image_paths() {
    case "$1" in
        api) printf '%s\n' 'backend/**' 'schemas/python/**' '.github/workflows/build-api-image.yml' ;;
        frontend) printf '%s\n' 'frontend/**' '.github/workflows/build-frontend-image.yml' ;;
        mcp) printf '%s\n' 'integrations/mcp/**' '.github/workflows/build-mcp-image.yml' ;;
    esac
}
image_repo() { echo "laxzal/tckdb-$1"; }
image_var() { echo "TCKDB_$(echo "$1" | tr '[:lower:]' '[:upper:]')_IMAGE_TAG"; }

MODE=follow RELEASE="" PROFILE_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) MODE_CHECK=1; shift ;;
        --paths) MODE_PATHS=1; shift ;;
        --release)
            [[ $# -ge 2 ]] || usage_error "--release needs a version"
            RELEASE="${2#v}"
            [[ "$RELEASE" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.-]+)?$ ]] \
                || usage_error "--release needs a version such as 0.5.0, got '$2'"
            shift 2 ;;
        --profile)
            [[ $# -ge 2 && -n "$2" && "$2" != -* ]] || usage_error "--profile needs a name"
            PROFILE_ARGS+=("$2"); shift 2 ;;
        *) usage_error "unknown option '$1'" ;;
    esac
done
MODE_CHECK="${MODE_CHECK:-}" MODE_PATHS="${MODE_PATHS:-}"
[[ -z "$MODE_CHECK" || -z "$RELEASE" ]] || usage_error "--check and --release cannot be used together"
if [[ -n "$RELEASE" ]]; then MODE=release; fi

if [[ -n "$MODE_PATHS" ]]; then
    for img in "${IMAGES[@]}"; do
        while IFS= read -r path; do echo "$img $path"; done < <(image_paths "$img")
    done
    exit 0
fi

ENV_FILE="${TCKDB_ENV_FILE:-$REPO_ROOT/.env.selfhosted}"
ADMIN_ENV_FILE="${TCKDB_ADMIN_ENV_FILE:-$(dirname "$ENV_FILE")/.env.db-admin}"
BACKUP_DEST="${TCKDB_BACKUP_DEST:-}"
if [[ -z "$MODE_CHECK" && -z "$BACKUP_DEST" ]]; then
    usage_error "TCKDB_BACKUP_DEST is required: the directory for the backup taken before the upgrade"
fi
[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE (set TCKDB_ENV_FILE)"

command -v docker >/dev/null 2>&1 || die "docker is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
IN_GIT=""
if git -C "$REPO_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then IN_GIT=1; fi
if [[ -z "$MODE_CHECK" && "$MODE" == follow && -z "$IN_GIT" ]]; then
    die "$REPO_ROOT is not a git checkout; use --release VERSION to set the images to a release"
fi

env_value() { # last uncommented KEY=value in the env file, quotes removed
    local value
    value="$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1)"
    value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
    printf '%s' "$value"
}

# Profiles: --profile, else TCKDB_COMPOSE_PROFILES, else COMPOSE_PROFILES in the
# env file, else selfhost (the rule `make selfhost` follows).
if [[ ${#PROFILE_ARGS[@]} -eq 0 ]]; then
    profile_list="${TCKDB_COMPOSE_PROFILES:-}"
    [[ -n "$profile_list" ]] || profile_list="$(env_value COMPOSE_PROFILES)"
    [[ -n "$profile_list" ]] || profile_list="selfhost"
    IFS=',' read -r -a PROFILE_ARGS <<<"$profile_list"
fi
PROFILES=()
for p in "${PROFILE_ARGS[@]}"; do
    p="${p//[[:space:]]/}"
    [[ -z "$p" ]] || PROFILES+=("$p")
done
[[ ${#PROFILES[@]} -gt 0 ]] || usage_error "no compose profile given"
has_profile() { local p; for p in "${PROFILES[@]}"; do [[ "$p" == "$1" ]] && return 0; done; return 1; }

COMPOSE=(docker compose --env-file "$ENV_FILE")
[[ ! -f "$ADMIN_ENV_FILE" ]] || COMPOSE+=(--env-file "$ADMIN_ENV_FILE")
for p in "${PROFILES[@]}"; do COMPOSE+=(--profile "$p"); done

# The images this stack runs, and the services that use each. The worker shares
# the API image, so it is pinned by the API tag.
USED=(api)
has_profile selfhost && USED+=(frontend)
has_profile mcp && USED+=(mcp)
services_for() {
    case "$1" in
        api) printf '%s\n' init tckdb-api; if has_profile worker; then echo worker; fi ;;
        frontend) echo frontend ;;
        mcp) echo tckdb-mcp ;;
    esac
}

newest_commit() { # newest commit on origin/main that touched image $1's paths
    local paths
    mapfile -t paths < <(image_paths "$1")
    git -C "$REPO_ROOT" log -1 --format=%H origin/main -- "${paths[@]}"
}

in_registry() { docker manifest inspect "$1" >/dev/null 2>&1; }

running_tag() { # tag of the image a running service of image $1 uses
    local service image
    service="$(services_for "$1" | head -n 1)"
    image="$(cd "$REPO_ROOT" && "${COMPOSE[@]}" ps --format '{{.Image}}' "$service" 2>/dev/null | head -n 1 || true)"
    [[ -n "$image" ]] && echo "${image##*:}" || echo "not running"
}

# ---------------------------------------------------------------------------
# --check
# ---------------------------------------------------------------------------
if [[ -n "$MODE_CHECK" ]]; then
    if [[ -n "$IN_GIT" ]]; then
        git -C "$REPO_ROOT" fetch --quiet origin main || die "git fetch origin main failed"
    fi
    printf '%-10s %-24s %-52s %s\n' IMAGE RUNNING NEWEST IN-REGISTRY
    for img in "${USED[@]}"; do
        newest="unknown (not a git checkout)" found="-"
        if [[ -n "$IN_GIT" ]]; then
            commit="$(newest_commit "$img")"
            newest="sha-$commit"
            if in_registry "$(image_repo "$img"):$newest"; then found=yes; else found="no (build queued or failed)"; fi
        fi
        printf '%-10s %-24s %-52s %s\n' "tckdb-$img" "$(running_tag "$img")" "$newest" "$found"
    done
    exit 0
fi

# ---------------------------------------------------------------------------
# Plan: the tag of every image in use. Nothing changes until it is all in the registry.
# ---------------------------------------------------------------------------
declare -A NEW_TAG
if [[ "$MODE" == follow ]]; then
    [[ -z "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no)" ]] \
        || die "the working tree has uncommitted changes to tracked files; commit or stash them first"
    git -C "$REPO_ROOT" fetch --quiet origin main || die "git fetch origin main failed"
    git -C "$REPO_ROOT" merge-base --is-ancestor HEAD origin/main \
        || die "HEAD is not an ancestor of origin/main, so it cannot be fast-forwarded; resolve that first"
    for img in "${USED[@]}"; do
        commit="$(newest_commit "$img")"
        [[ -n "$commit" ]] || die "no commit on origin/main touches the paths of tckdb-$img"
        NEW_TAG[$img]="sha-$commit"
    done
else
    for img in "${USED[@]}"; do NEW_TAG[$img]="$RELEASE"; done
    if [[ -n "$IN_GIT" ]] && [[ "$(git -C "$REPO_ROOT" rev-parse -q --verify "refs/tags/v$RELEASE^{commit}" 2>/dev/null || true)" != "$(git -C "$REPO_ROOT" rev-parse HEAD)" ]]; then
        echo "warning: this checkout is not at tag v$RELEASE, so the compose file may differ from the one the images were built from" >&2
    fi
fi

missing=0
for img in "${USED[@]}"; do
    ref="$(image_repo "$img"):${NEW_TAG[$img]}"
    if in_registry "$ref"; then
        say "found $ref"
    else
        echo "error: $ref is not in the registry; its build may be queued or have failed" >&2
        missing=1
    fi
done
if [[ "$missing" -ne 0 ]]; then
    echo "nothing was changed; wait for the build, or use --release VERSION" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Change: backup, save state, move the checkout, write tags, pull, up, verify.
# ---------------------------------------------------------------------------
say "backing up the database to $BACKUP_DEST"
TCKDB_ENV_FILE="$ENV_FILE" TCKDB_BACKUP_DEST="$BACKUP_DEST" "$REPO_ROOT/backend/scripts/ops/tckdb_backup.sh" \
    || die "the backup failed; nothing was changed"
BACKUP_FILE="$(ls -t "$BACKUP_DEST"/tckdb_*.sql.gz 2>/dev/null | head -n 1 || true)"
[[ -n "$BACKUP_FILE" ]] || BACKUP_FILE="a file named tckdb_*.sql.gz in $BACKUP_DEST"
say "backup: $BACKUP_FILE"

STATE_DIR="$(mktemp -d)"
SAVED_ENV="$STATE_DIR/env"
cp -p "$ENV_FILE" "$SAVED_ENV"
PREV_COMMIT=""
[[ -z "$IN_GIT" ]] || PREV_COMMIT="$(git -C "$REPO_ROOT" rev-parse HEAD)"
PENDING=1
cleanup() {
    if [[ "$PENDING" -eq 1 ]]; then
        echo "interrupted: the previous env file is saved at $SAVED_ENV" >&2
    else
        rm -rf "$STATE_DIR"
    fi
}
trap cleanup EXIT

restore_state() {
    cat "$SAVED_ENV" >"$ENV_FILE"
    if [[ "$MODE" == follow ]]; then
        git -C "$REPO_ROOT" reset --keep "$PREV_COMMIT" >/dev/null \
            || echo "error: could not move the checkout back to $PREV_COMMIT; run: git -C $REPO_ROOT reset --keep $PREV_COMMIT" >&2
    fi
}

set_env_value() { # file key value: replace the key's line, else append it
    local file="$1" key="$2" value="$3" tmp
    tmp="$(mktemp)"
    awk -v k="$key" -v v="$value" '
        index($0, k "=") == 1 { if (!done) { print k "=" v; done = 1 } next }
        { print }
        END { if (!done) print k "=" v }
    ' "$file" >"$tmp"
    cat "$tmp" >"$file"
    rm -f "$tmp"
}

if [[ "$MODE" == follow ]]; then
    say "fast-forwarding the checkout to origin/main"
    if ! git -C "$REPO_ROOT" merge --ff-only --quiet origin/main; then
        restore_state
        PENDING=0
        die "the fast-forward failed; nothing else was changed"
    fi
fi

for img in "${USED[@]}"; do
    set_env_value "$ENV_FILE" "$(image_var "$img")" "${NEW_TAG[$img]}"
    say "$(image_var "$img")=${NEW_TAG[$img]}"
done

PULL_SERVICES=()
for img in "${USED[@]}"; do
    while IFS= read -r service; do PULL_SERVICES+=("$service"); done < <(services_for "$img")
done

say "pulling ${PULL_SERVICES[*]}"
if ! (cd "$REPO_ROOT" && "${COMPOSE[@]}" pull "${PULL_SERVICES[@]}"); then
    restore_state
    PENDING=0
    die "the pull failed; the previous tags and commit are restored and nothing was restarted"
fi

health_url="${TCKDB_HEALTH_URL:-}"
if [[ -z "$health_url" ]]; then
    # An exported value wins over the env file, as it does for compose.
    bind="${TCKDB_WEB_BIND-$(env_value TCKDB_WEB_BIND)}"
    case "$bind" in ""|0.0.0.0) bind=127.0.0.1 ;; "::") bind="[::1]" ;; \[*\]) ;; *:*) bind="[$bind]" ;; esac
    port="${TCKDB_WEB_PORT-$(env_value TCKDB_WEB_PORT)}"
    health_url="http://$bind:${port:-8011}/api/v1/health"
fi

verify_health() {
    local attempt retries="${TCKDB_HEALTH_RETRIES:-10}" interval="${TCKDB_HEALTH_INTERVAL:-3}"
    for ((attempt = 1; attempt <= retries; attempt++)); do
        if curl -fsS --max-time 10 -o /dev/null "$health_url"; then return 0; fi
        [[ "$attempt" -eq "$retries" ]] || sleep "$interval"
    done
    return 1
}

say "starting the stack"
if (cd "$REPO_ROOT" && "${COMPOSE[@]}" up -d --wait) && { say "checking $health_url"; verify_health; }; then
    PENDING=0
    say "upgraded:"
    for img in "${USED[@]}"; do echo "    $(image_repo "$img"):${NEW_TAG[$img]}"; done
    echo "    backup: $BACKUP_FILE"
    exit 0
fi

echo "error: the stack did not come up healthy on the new images; restoring the previous tags" >&2
restore_state
if (cd "$REPO_ROOT" && "${COMPOSE[@]}" up -d --wait); then
    echo "the previous tags and commit are restored and the stack was started on them" >&2
else
    echo "the previous tags and commit are restored, but the stack did not start on them either" >&2
fi
PENDING=0
cat >&2 <<EOF

The database was NOT restored.
If a migration ran, the previous images may not work on the new schema.
Then restore the database from the backup taken before this upgrade:
    $BACKUP_FILE
Restoring discards everything written after that backup.
EOF
exit 1
