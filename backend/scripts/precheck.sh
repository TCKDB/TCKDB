#!/usr/bin/env bash
# Every fast check a pull request must pass, in one command, before the slow gates.
#
# Runs what CI's quick-checks job and the repo gate run, plus every generator's
# --check (their tests otherwise fail only inside the slow gates): lint, the
# runtime-ASCII lint, mypy, whitespace, the OpenAPI snapshot, the MCP gate,
# generated files in sync, rubric pins, gate coverage, the narrative check, the
# package-version, changelog-fragment and versioned-names checks against the base, and the alembic
# checks when the branch touches models or migrations. It runs every check and
# reports all failures together. It does not run the three pytest gates.
#
# PYTHONPATH is pointed at this checkout's tckdb-schemas, so a worktree never
# tests the main checkout's copy of the package.
#
# Usage (from anywhere in the checkout):
#   conda run -n tckdb_env bash backend/scripts/precheck.sh [--base origin/main]
# The alembic checks use a scratch database named by PRECHECK_DB_NAME
# (default tckdb_test_precheck), created and dropped here.
set -uo pipefail

BASE="origin/main"
if [ "${1:-}" = "--base" ]; then BASE="${2:?--base needs a ref}"; fi

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export PYTHONPATH="$ROOT/schemas/python/tckdb-schemas${PYTHONPATH:+:$PYTHONPATH}"
cd "$ROOT"

failed=()
run() {
    local label="$1"; shift
    printf '==> %s\n' "$label"
    local out
    if out="$("$@" 2>&1)"; then
        printf '    ok\n'
    else
        printf '%s\n' "$out" | tail -n 25 | sed 's/^/    /'
        failed+=("$label")
    fi
}

run "whitespace (git diff --check)" git diff --check "$BASE"...HEAD
run "ruff" bash -c 'cd backend && ruff check app tests scripts'
run "runtime ASCII" bash -c 'cd backend && python scripts/check_runtime_ascii.py --audit >/dev/null && python scripts/check_runtime_ascii.py'
run "mypy" bash -c 'cd backend && mypy'

for gen in api_vocabulary client_rejection_codes dbml producer_contract rubric_pins schema_reference scientific_check_register; do
    run "generated: $gen" bash -c "cd backend && python scripts/generate_$gen.py --check"
done

run "OpenAPI snapshot" bash -c 'cd backend && pytest -q -p no:randomly tests/api/test_openapi_snapshot.py'
run "MCP integration gate" bash -c 'cd integrations/mcp && pytest -q'
run "gate coverage" python -m pytest --noconftest -q backend/tests/scripts/test_gate_coverage.py
run "no decision narrative" python -m pytest --noconftest -q backend/tests/invariants/test_no_decision_narrative.py
run "package versions" python backend/scripts/check_package_version_bump.py --base-ref "$BASE" --head-ref HEAD --main-ref "$BASE"
run "changelog fragments" python backend/scripts/changelog_fragments.py check --base "$BASE"
run "versioned-names debt" python backend/scripts/check_versioned_debt_not_grown.py --base-ref "$BASE" --head-ref HEAD

if git diff --name-only "$BASE"...HEAD | grep -qE '^backend/(alembic/|app/db/models/)'; then
    db="${PRECHECK_DB_NAME:-tckdb_test_precheck}"
    case "$db" in tckdb_test*) ;; *) echo "PRECHECK_DB_NAME must start with tckdb_test" >&2; exit 2 ;; esac
    # Connection settings come from the environment, else from the checkout's .env (as docker compose reads it).
    # A worktree has no .env of its own; the main checkout's is next to the shared .git directory.
    envfile="$ROOT/.env"
    [ -f "$envfile" ] || envfile="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.env"
    if [ -z "${DB_PASSWORD:-}" ] && [ -f "$envfile" ]; then
        eval "$(grep -E '^DB_(USER|PASSWORD|HOST|PORT)=' "$envfile" | sed 's/^/export /')"
    fi
    export DB_HOST="${DB_HOST:-127.0.0.1}" DB_PORT="${DB_PORT:-5432}"
    sql() { python - "$1" <<'PY'
import os, sys
import psycopg
dsn = (f"host={os.environ['DB_HOST']} port={os.environ['DB_PORT']} "
       f"user={os.environ['DB_USER']} password={os.environ['DB_PASSWORD']} dbname=postgres")
with psycopg.connect(dsn, autocommit=True) as conn:
    conn.execute(sys.argv[1])
PY
    }
    sql "DROP DATABASE IF EXISTS \"$db\""
    if sql "CREATE DATABASE \"$db\""; then
        run "alembic upgrade head, one head" bash -c "cd backend && DB_NAME=$db alembic upgrade head >/dev/null && test \"\$(DB_NAME=$db alembic heads | grep -c '(head)')\" -eq 1"
        run "alembic check (models match migrations)" bash -c "cd backend && DB_NAME=$db alembic check"
        sql "DROP DATABASE IF EXISTS \"$db\""
    else
        failed+=("alembic (could not create $db)")
    fi
else
    echo "==> alembic: skipped (no model or migration change against $BASE)"
fi

if [ "${#failed[@]}" -gt 0 ]; then
    printf '\nprecheck FAILED (%d): %s\n' "${#failed[@]}" "$(IFS=';'; echo "${failed[*]}")"
    exit 1
fi
printf '\nprecheck passed\n'
