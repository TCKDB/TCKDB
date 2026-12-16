#!/usr/bin/env python3
"""Load a local TCKDB database with realistic data, through the API.

    python backend/scripts/dev/seed_dev_backend.py --db-name tckdb_dev_seed --api-key-file ~/.tckdb_dev_key

One command gives a developer or a UI reviewer a current backend to test against instead of hand-written mocks.
It does not write scientific rows itself. Every record is created by a request to the real application (an
in-process client with real ``X-API-Key`` authentication and an ``Idempotency-Key`` on each write), so the data is
what a producer would have created.

What it does, in order
----------------------
1. Refuses any database name that is not ``tckdb_test`` / ``tckdb_dev`` (optionally followed by ``_suffix``), and any
   host that is not this machine, before it opens a connection. Nothing is ever dropped.
2. Creates the database when it is absent (UTF8, from ``template0``) and runs ``alembic upgrade head``.
3. Creates an admin user and an API key. The key is written to ``--api-key-file`` (mode 0600) and printed only with
   ``--print-api-key``. A later run reuses the key found there.
4. Uploads the recorded ARC payloads under ``tests/fixtures/arc_runs`` and the hydrazine pressure-dependent network
   built from ``tests/fixtures/pdep``, each once.
5. Prints row counts and the refs and page URLs worth opening.

The artifact store (S3 or SeaweedFS, ``S3_ENDPOINT_URL``) must be reachable: the ARC payloads carry their ESS logs.
``docker compose up -d db seaweedfs`` starts both.

A second run on the same database sends nothing. An upload is skipped when an idempotency receipt for its key
already exists, expired or not, so the data is not written again after the receipt's retention window.

Exit codes: 0 done, 1 a step failed (including Postgres being unreachable), 2 refused or unusable arguments,
3 the artifact store is unreachable. A failure prints one message from this script, never a traceback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from psycopg import sql
from sqlalchemy.exc import OperationalError as SqlAlchemyOperationalError

SCRIPT_PATH = Path(__file__).resolve()
BACKEND_ROOT = SCRIPT_PATH.parents[2]
REPO_ROOT = SCRIPT_PATH.parents[3]
SCHEMAS_ROOT = REPO_ROOT / "schemas" / "python" / "tckdb-schemas"
FIXTURES = BACKEND_ROOT / "tests" / "fixtures"
ARC_RUNS = FIXTURES / "arc_runs"
PDEP_FIXTURES = FIXTURES / "pdep"

#: A database this script may touch: the test or development namespace, nothing else.
DB_NAME_PATTERN = re.compile(r"tckdb_(?:test|dev)(?:_[A-Za-z0-9_]+)?")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

#: The ARC scenarios loaded by default, and why each is there.
CURATED_ARC = (
    "neb_1",  # i-C3H7 / n-C3H7 with a transition state found from an ORCA NEB path search, and kinetics
    "rotor_scan_9",  # propene, propane, allyl and a second C[CH]C thermo record
    "scan_1",  # [O] + butane = [OH] + butyl, with rotor scans
    "rotor_scan_10",  # the same project again: byte-identical [O] and [OH] thermo
)
PDEP_ENDPOINT = "/api/v1/uploads/networks/pdep"
SEED_USERNAME = "seed-admin"
KEY_LABEL = "seed-dev-backend"

COUNT_TABLES = (
    "species",
    "species_entry",
    "reaction_entry",
    "transition_state_entry",
    "thermo",
    "statmech",
    "kinetics",
    "transport",
    "network",
    "network_kinetics",
)


class Refused(Exception):
    """The arguments or environment are outside what this script will touch."""


class StepFailed(Exception):
    """A step ran and failed; the message says what to look at."""


class ArtifactStoreUnavailable(Exception):
    """The object store the ARC payloads need cannot be reached."""


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------


def check_database_name(name: str) -> str:
    """Return ``name`` when it is in the test/development namespace; raise :class:`Refused` otherwise."""
    if not DB_NAME_PATTERN.fullmatch(name):
        raise Refused(
            f"database name {name!r} is outside the test and development namespace; "
            "only tckdb_test[_suffix] and tckdb_dev[_suffix] are accepted"
        )
    return name


def check_host(host: str, *, allow_remote: bool) -> str:
    if host in LOOPBACK_HOSTS or allow_remote:
        return host
    raise Refused(f"DB_HOST {host!r} is not this machine; pass --allow-remote-host to use it")


def _connection_settings() -> dict[str, Any]:
    """The server this run talks to: ``DB_*`` from the environment, with the defaults the test harness uses."""
    return {
        "host": os.environ.setdefault("DB_HOST", "127.0.0.1"),
        "port": int(os.environ.setdefault("DB_PORT", "5432")),
        "user": os.environ.setdefault("DB_USER", "tckdb"),
        "password": os.environ.setdefault("DB_PASSWORD", "tckdb"),
    }


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def ensure_database(name: str, settings: dict[str, Any]) -> bool:
    """Create ``name`` when absent; return whether this run created it.

    An existing database must already be UTF8: the encoding cannot be changed in place, and a database in
    another encoding rejects non-ASCII values that ordinary uploads contain.
    """
    with psycopg.connect(dbname="postgres", autocommit=True, **settings) as connection:
        row = connection.execute(
            "SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname = %s", (name,)
        ).fetchone()
        if row is None:
            connection.execute(
                sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(sql.Identifier(name))
            )
            return True
    if row[0].upper() != "UTF8":
        raise Refused(f"database {name!r} exists with encoding {row[0]}, not UTF8; use another name")
    return False


def _child_env(name: str) -> dict[str, str]:
    env = os.environ.copy()
    env["DB_NAME"] = name
    # This checkout first: ``app`` and ``tckdb_schemas`` may be installed editable from another one.
    rest = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND_ROOT), str(SCHEMAS_ROOT), *rest])
    return env


def migrate(name: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env=_child_env(name),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout)[-1500:]
        raise StepFailed(f"alembic upgrade head failed (exit {result.returncode}):\n{tail}")


# ---------------------------------------------------------------------------
# API key file
# ---------------------------------------------------------------------------


def check_key_file(path: Path) -> None:
    """Refuse a key file path this script would write somewhere it should not."""
    if path.is_symlink():
        raise Refused(f"{path} is a symbolic link; name a regular file")
    if path.exists() and not path.is_file():
        raise Refused(f"{path} exists and is not a regular file")
    if not path.parent.is_dir():
        raise Refused(f"the directory of {path} does not exist")


def write_key_file(path: Path, key: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(descriptor, stat.S_IRUSR | stat.S_IWUSR)
        os.write(descriptor, (key + "\n").encode("ascii"))
    finally:
        os.close(descriptor)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# What is uploaded
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Upload:
    """One request: where it goes, the key that makes it repeatable, and a label for the summary."""

    label: str
    endpoint: str
    idempotency_key: str
    payload: dict


def arc_uploads(scenarios: Sequence[str]) -> list[Upload]:
    """The recorded ARC payloads, each with the endpoint and Idempotency-Key its producer recorded."""
    uploads: list[Upload] = []
    for scenario in scenarios:
        root = ARC_RUNS / scenario / "tckdb_payloads"
        for payload_file in sorted(root.rglob("*.payload.json")):
            meta = json.loads(payload_file.with_name(payload_file.name.replace(".payload.json", ".meta.json")).read_text())
            endpoint = meta["endpoint"]
            if not endpoint.startswith("/api/"):
                endpoint = f"/api/v1{endpoint}"
            uploads.append(
                Upload(
                    label=f"arc:{scenario}",
                    endpoint=endpoint,
                    idempotency_key=meta["idempotency_key"],
                    payload=json.loads(payload_file.read_text(encoding="utf-8")),
                )
            )
    return uploads


def network_upload() -> Upload:
    """The hydrazine pressure-dependent network (Chebyshev and PLOG forms, with its transport declaration)."""
    from scripts.pdep_ingestion.builder import build_dual_form_payload, load_transport_declaration

    payload, _gaps = build_dual_form_payload(
        PDEP_FIXTURES / "hydrazine_mrci",
        PDEP_FIXTURES / "hydrazine_mrci_plog",
        transport_declaration=load_transport_declaration(PDEP_FIXTURES / "hydrazine_mrci_transport_sources.json"),
    )
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return Upload(
        label="network:hydrazine",
        endpoint=PDEP_ENDPOINT,
        idempotency_key=f"seed-dev-backend:network-pdep:hydrazine:{_sha256(canonical)[:16]}",
        payload=payload,
    )


# ---------------------------------------------------------------------------
# The application, imported only once the database name is fixed
# ---------------------------------------------------------------------------


def _import_application(name: str):
    """Import ``app`` bound to ``name``; the engine is built at import, so the environment is set first."""
    for path in (str(SCHEMAS_ROOT), str(BACKEND_ROOT)):
        if path not in sys.path:
            sys.path.insert(0, path)
    os.environ["DB_NAME"] = name
    os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
    os.environ.setdefault("LOG_LEVEL", "WARNING")
    from app.api.config import settings

    if settings.db_name != name:
        raise StepFailed(f"the application would use database {settings.db_name!r}, not {name!r}")
    return settings


def ensure_admin_and_key(session, key_file: Path) -> tuple[Any, str, bool]:
    """Return ``(user, key, minted)``; reuse the key in ``key_file`` when it belongs to the admin and is active.

    ``TCKDB_BOOTSTRAP_PASSWORD`` is the admin's password only on the run that creates the admin; an admin that
    already exists keeps the password it has.
    """
    from sqlalchemy import select

    from app.db.models.api_key import ApiKey
    from app.db.models.common import AppUserRole
    from app.services.auth import BootstrapResult, RoleChangeRefused, bootstrap_user, create_api_key

    chosen = os.environ.get("TCKDB_BOOTSTRAP_PASSWORD")
    try:
        user, outcome = bootstrap_user(
            session, username=SEED_USERNAME, role=AppUserRole.admin, password=chosen or secrets.token_urlsafe(24)
        )
    except RoleChangeRefused as exc:
        raise StepFailed(
            f"the user {SEED_USERNAME!r} already exists in this database with another role; "
            "use a different database or remove that user"
        ) from exc
    if chosen and outcome != BootstrapResult.CREATED:
        print(f"note: {SEED_USERNAME} already exists, so TCKDB_BOOTSTRAP_PASSWORD was ignored and its password kept")

    if key_file.is_file():
        existing = key_file.read_text(encoding="utf-8").strip()
        if existing and session.scalar(
            select(ApiKey.id).where(
                ApiKey.user_id == user.id, ApiKey.key_hash == _sha256(existing), ApiKey.revoked_at.is_(None)
            )
        ):
            return user, existing, False

    _row, key = create_api_key(session, user, label=KEY_LABEL)
    write_key_file(key_file, key)
    return user, key, True


def _check_artifact_store() -> None:
    """Say so before the first upload when the object store the logs go to is not there."""
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    from app.services import artifact_storage

    client = artifact_storage._get_s3_client(
        Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 1})
    )
    try:
        client.head_bucket(Bucket=artifact_storage.S3_BUCKET)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            raise ArtifactStoreUnavailable(
                f"the artifact store answered {code or 'an error'} for bucket {artifact_storage.S3_BUCKET!r}"
            ) from exc
    except BotoCoreError as exc:
        raise ArtifactStoreUnavailable(
            f"the artifact store at {artifact_storage.S3_ENDPOINT_URL} is not reachable "
            f"({type(exc).__name__}); check S3_ENDPOINT_URL and start it with: docker compose up -d seaweedfs"
        ) from exc


def _already_recorded(session, user_id: int, upload: Upload) -> bool:
    """Whether a receipt for this key exists, whatever its expiry (a replay stops working after the retention window)."""
    from sqlalchemy import text

    return (
        session.execute(
            text(
                "SELECT 1 FROM idempotency_record WHERE user_id = :u AND request_method = 'POST' "
                "AND endpoint = :e AND idempotency_key = :k"
            ),
            {"u": user_id, "e": upload.endpoint, "k": upload.idempotency_key},
        ).first()
        is not None
    )


def send_uploads(user_id: int, key: str, uploads: Sequence[Upload], session_factory) -> list[tuple[str, str]]:
    """POST each upload that has no receipt yet; return ``(label, outcome)`` per upload."""
    from fastapi.testclient import TestClient

    from app.api.app import create_app

    outcomes: list[tuple[str, str]] = []
    pending: list[Upload] = []
    with session_factory() as session:
        for upload in uploads:
            if _already_recorded(session, user_id, upload):
                outcomes.append((upload.label, "already loaded"))
            else:
                pending.append(upload)
    if not pending:
        return outcomes

    _check_artifact_store()
    # No dependency overrides: authentication, idempotency and the commit are the application's own.
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        for upload in pending:
            response = client.post(
                upload.endpoint,
                json=upload.payload,
                headers={"X-API-Key": key, "Idempotency-Key": upload.idempotency_key},
            )
            if not 200 <= response.status_code < 300:
                raise StepFailed(
                    f"POST {upload.endpoint} for {upload.label} returned {response.status_code}:\n{response.text[:2000]}"
                )
            replayed = "Idempotency-Replayed" in response.headers
            outcomes.append((upload.label, "already loaded" if replayed else "created"))
    return outcomes


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def _counts(session) -> dict[str, int]:
    from sqlalchemy import text

    return {t: session.execute(text(f'SELECT count(*) FROM "{t}"')).scalar_one() for t in COUNT_TABLES}


def _review_targets(session) -> list[tuple[str, str]]:
    """``(description, path)`` for the pages worth opening, read from what was loaded."""
    from sqlalchemy import text

    targets: list[tuple[str, str]] = []

    for smiles, why in (("C[CH]C", "two different thermo records"), ("[O]", "identical thermo records")):
        row = session.execute(
            text(
                "SELECT s.public_ref, e.public_ref FROM species s "
                "JOIN species_entry e ON e.species_id = s.id "
                "LEFT JOIN thermo t ON t.species_entry_id = e.id "
                "WHERE s.smiles = :smiles GROUP BY s.id, e.id ORDER BY count(t.id) DESC, e.id LIMIT 1"
            ),
            {"smiles": smiles},
        ).first()
        if row is not None:
            targets.append((f"/species/{row[0]}", f"{smiles} species"))
            targets.append((f"/species-entries/{row[1]}", f"{smiles} entry with {why}"))

    row = session.execute(
        text(
            "SELECT rxe.public_ref, tse.public_ref, c.public_ref "
            "FROM calc_path_search_result r "
            "JOIN calculation c ON c.id = r.calculation_id "
            "JOIN transition_state_entry tse ON tse.id = c.transition_state_entry_id "
            "JOIN transition_state ts ON ts.id = tse.transition_state_id "
            "JOIN reaction_entry rxe ON rxe.id = ts.reaction_entry_id "
            "ORDER BY r.calculation_id LIMIT 1"
        )
    ).first()
    if row is not None:
        targets.append((f"/reaction-entries/{row[0]}", "reaction entry with kinetics and a transition state"))
        targets.append((f"/transition-state-entries/{row[1]}", "transition state entry"))
        targets.append((f"/calculations/{row[2]}", "NEB calculation with its path-search points"))

    row = session.execute(
        text(
            "SELECT cr.public_ref FROM chem_reaction cr "
            "JOIN reaction_entry rxe ON rxe.reaction_id = cr.id "
            "JOIN kinetics k ON k.reaction_entry_id = rxe.id "
            "GROUP BY cr.id HAVING count(k.id) >= 2 ORDER BY count(k.id) DESC, cr.id LIMIT 1"
        )
    ).first()
    if row is not None:
        targets.append((f"/reactions/{row[0]}/compare", "reaction with several kinetics records to compare"))

    row = session.execute(text("SELECT public_ref FROM network ORDER BY id LIMIT 1")).first()
    if row is not None:
        targets.append((f"/networks/{row[0]}", "pressure-dependent network with Chebyshev and PLOG fits"))

    targets.append(("/methods", "levels of theory"))
    targets.append(("/", "home"))
    return targets


def summarise(session, outcomes: list[tuple[str, str]], web_base_url: str, name: str, key_file: Path) -> None:
    print(f"database: {name}")
    print("uploads:")
    for label, outcome in outcomes:
        print(f"  {label}: {outcome}")
    print("rows:")
    for table, n in _counts(session).items():
        print(f"  {table}: {n}")
    print(f"pages to review (web at {web_base_url}):")
    for path, description in _review_targets(session):
        print(f"  {web_base_url}{path}  ({description})")
    print(f"API key file: {key_file}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db-name", required=True, help="tckdb_test[_x] or tckdb_dev[_x]; never read from DB_NAME")
    parser.add_argument("--api-key-file", required=True, type=Path, help="file the API key is written to (mode 0600)")
    parser.add_argument("--print-api-key", action="store_true", help="also print the API key to stdout")
    parser.add_argument("--web-base-url", default="http://localhost:4173", help="frontend origin used in the page URLs")
    parser.add_argument("--all-arc", action="store_true", help="load every recorded ARC scenario, not the curated four")
    parser.add_argument("--allow-remote-host", action="store_true", help="accept a DB_HOST that is not this machine")
    return parser.parse_args(argv)


def _quiet_rdkit() -> None:
    """Stop RDKit writing a warning per molecule to stderr, which buries the summary. The application is unchanged."""
    from rdkit import RDLogger

    RDLogger.DisableLog("rdApp.*")


def _scrub(message: str, *secrets_: Optional[str]) -> str:
    """First line of ``message`` with any secret value removed."""
    line = message.strip().splitlines()[0] if message.strip() else ""
    for secret in secrets_:
        if secret:
            line = line.replace(secret, "***")
    return line


def _all_arc_scenarios() -> list[str]:
    return sorted(p.name for p in ARC_RUNS.iterdir() if (p / "tckdb_payloads").is_dir())


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    try:
        name = check_database_name(args.db_name)
        host = check_host(os.environ.get("DB_HOST", "127.0.0.1"), allow_remote=args.allow_remote_host)
        key_file = args.api_key_file.expanduser()
        check_key_file(key_file)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2

    settings = _connection_settings()
    settings["host"] = host
    try:
        created = ensure_database(name, settings)
        print(f"database {name}: {'created' if created else 'exists'}")
        migrate(name)
        app_settings = _import_application(name)
        _quiet_rdkit()

        from sqlalchemy.orm import Session, sessionmaker

        from app.api.deps import engine

        factory = sessionmaker(bind=engine, expire_on_commit=False)
        assert app_settings.db_name == name
        with Session(engine) as session, session.begin():
            user, key, _minted = ensure_admin_and_key(session, key_file)
            user_id = user.id
        uploads = [*arc_uploads(_all_arc_scenarios() if args.all_arc else CURATED_ARC), network_upload()]
        outcomes = send_uploads(user_id, key, uploads, factory)
        with factory() as session:
            summarise(session, outcomes, args.web_base_url.rstrip("/"), name, key_file)
        if args.print_api_key:
            print(f"API key: {key}")
        engine.dispose()
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except ArtifactStoreUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except StepFailed as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (psycopg.OperationalError, SqlAlchemyOperationalError) as exc:
        print(
            f"error: Postgres is not reachable at {settings['host']}:{settings['port']} as {settings['user']!r} "
            f"({_scrub(str(exc), settings['password'])}).\n"
            "Start it with: docker compose up -d db\n"
            "If the port is taken or differs, run: "
            "conda run -n tckdb_env python backend/scripts/dev/ensure_test_db_port.py --apply",
            file=sys.stderr,
        )
        return 1
    except (BotoCoreError, ClientError) as exc:
        print(
            f"error: the artifact store is not reachable ({type(exc).__name__}); "
            "check S3_ENDPOINT_URL and start it with: docker compose up -d seaweedfs",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
