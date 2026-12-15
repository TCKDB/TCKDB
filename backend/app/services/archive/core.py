"""Deterministic ``tckdb.archive`` writer and empty-target restorer.

The archive is a portable scientific-state archive, not an operational
PostgreSQL backup.  Its declared registry excludes credentials and ephemeral
worker/request state while preserving all classified scientific, provenance,
submission, and curation rows plus byte-exact calculation artifacts.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum as PyEnum
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import cast, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Session
from sqlalchemy.sql.sqltypes import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Double,
    Enum,
    Float,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
)
from tckdb_schemas.fragments.version import VersionRef

import app.db.models  # noqa: F401 -- register the complete mapper graph
from app.db.base import Base
from app.db.models.common import ArtifactIntegrityDetectionContext, ArtifactStorageEncoding
from app.db.types import RDKitMol
from app.services.archive.registry import (
    EXCLUDED_COLUMNS,
    EXCLUDED_TABLES,
    MIGRATION_WRITTEN_TABLES,
    PRESEEDED_TABLES,
    RETAINED_PRESEEDED_TABLES,
    included_column_names,
    included_tables_in_fk_order,
)
from app.services.artifact_compression import enqueue as enqueue_for_compression
from app.services.artifact_compression import lock_digest_for_reference
from app.services.artifact_integrity import record_from_error
from app.services.artifact_storage import (
    ArtifactIntegrityError,
    load_artifact_bytes,
    store_artifact,
)
from app.services.document_formats import ARCHIVE, FORMATS, header_of, reads_as
from app.services.review_sources import RECORD_REVIEW_RESTORING_SETTING

ARCHIVE_FORMAT: VersionRef = FORMATS.current(ARCHIVE)
_MANIFEST_PATH = "manifest.json"
_ROWS_PATH = "rows.ndjson"
_BLOB_PREFIX = "blobs/"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SPOOL_LIMIT = 8 * 1024 * 1024

PathOrBinaryIO = str | os.PathLike[str] | BinaryIO


class ArchiveError(RuntimeError):
    """Base archive failure."""


class ArchiveIntegrityError(ArchiveError):
    """Archive bytes or declared checksums are inconsistent."""


class ArchiveCompatibilityError(ArchiveError):
    """Archive contract or database schema is incompatible with this code."""


class ArchiveNotEmptyError(ArchiveError):
    """A v1 restore target contains non-seed data or seed identity drift."""


@dataclass(frozen=True)
class ArchiveRestoreReport:
    """Verified row/blob counts produced by a successful restore."""

    rows_restored: int
    blobs_restored: int
    table_row_counts: Mapping[str, int]


@dataclass
class _BlobSpool:
    sha256: str
    size: int
    file: BinaryIO


def _canonical_json(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        + b"\n"
    )


def _encode_value(value: Any, sql_type) -> Any:
    if value is None:
        return None
    if isinstance(sql_type, JSONB):
        return value
    if isinstance(sql_type, ARRAY):
        return [_encode_value(item, sql_type.item_type) for item in value]
    if isinstance(sql_type, Enum):
        return value.value if isinstance(value, PyEnum) else str(value)
    if isinstance(sql_type, DateTime):
        if not isinstance(value, datetime):
            raise ArchiveError(f"Expected datetime, got {type(value).__name__}")
        return value.isoformat(timespec="microseconds")
    if isinstance(sql_type, Date):
        if not isinstance(value, date):
            raise ArchiveError(f"Expected date, got {type(value).__name__}")
        return value.isoformat()
    if isinstance(sql_type, (Double, Float)):
        return {"$float": float(value).hex()}
    if isinstance(sql_type, LargeBinary):
        # Tagged like ``$float`` so a byte string can never be confused with a
        # text column that happens to hold base64. Base64 rather than hex
        # because these payloads (frozen release artifacts) are large.
        return {"$bytes": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(sql_type, Boolean):
        return bool(value)
    if isinstance(sql_type, (BigInteger, Integer, SmallInteger)):
        return int(value)
    if isinstance(sql_type, UUID):
        return str(value)
    if isinstance(sql_type, (CHAR, String, Text, RDKitMol)):
        return str(value)
    raise ArchiveCompatibilityError(f"No tckdb.archive codec for SQL type {type(sql_type)!r}")


def _decode_value(value: Any, sql_type) -> Any:
    if value is None:
        return None
    if isinstance(sql_type, JSONB):
        return value
    if isinstance(sql_type, ARRAY):
        if not isinstance(value, list):
            raise ArchiveIntegrityError("ARRAY archive value is not a list")
        return [_decode_value(item, sql_type.item_type) for item in value]
    if isinstance(sql_type, Enum):
        if not isinstance(value, str):
            raise ArchiveIntegrityError("Enum archive value is not a string")
        return value
    if isinstance(sql_type, DateTime):
        if not isinstance(value, str):
            raise ArchiveIntegrityError("Datetime archive value is not a string")
        return datetime.fromisoformat(value)
    if isinstance(sql_type, Date):
        if not isinstance(value, str):
            raise ArchiveIntegrityError("Date archive value is not a string")
        return date.fromisoformat(value)
    if isinstance(sql_type, (Double, Float)):
        if not isinstance(value, dict) or set(value) != {"$float"}:
            raise ArchiveIntegrityError("Floating-point archive value is malformed")
        return float.fromhex(value["$float"])
    if isinstance(sql_type, LargeBinary):
        if not isinstance(value, dict) or set(value) != {"$bytes"}:
            raise ArchiveIntegrityError("Binary archive value is malformed")
        try:
            return base64.b64decode(value["$bytes"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ArchiveIntegrityError("Binary archive value is not valid base64") from exc
    if isinstance(sql_type, Boolean):
        if not isinstance(value, bool):
            raise ArchiveIntegrityError("Boolean archive value is malformed")
        return value
    if isinstance(sql_type, (BigInteger, Integer, SmallInteger)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ArchiveIntegrityError("Integer archive value is malformed")
        return value
    if isinstance(sql_type, (UUID, CHAR, String, Text, RDKitMol)):
        if not isinstance(value, str):
            raise ArchiveIntegrityError("Text archive value is malformed")
        return value
    raise ArchiveCompatibilityError(f"No tckdb.archive codec for SQL type {type(sql_type)!r}")


def _supports_type(sql_type) -> bool:
    if isinstance(sql_type, ARRAY):
        return _supports_type(sql_type.item_type)
    return isinstance(
        sql_type,
        (
            JSONB,
            Enum,
            DateTime,
            Date,
            Double,
            Float,
            LargeBinary,
            Boolean,
            BigInteger,
            Integer,
            SmallInteger,
            UUID,
            CHAR,
            String,
            Text,
            RDKitMol,
        ),
    )


def _validate_column_codecs(tables) -> None:
    unsupported = [
        f"{table.name}.{column.name}:{type(column.type).__name__}"
        for table in tables
        for column in table.columns
        if column.name in included_column_names(table) and not _supports_type(column.type)
    ]
    if unsupported:
        raise ArchiveCompatibilityError(f"Archive registry has unsupported SQL columns: {unsupported}")


def _select_expression(column):
    # psycopg/RDKit's binary ``mol`` representation is deployment-specific;
    # its canonical text cast round-trips through the cartridge input codec.
    if isinstance(column.type, RDKitMol):
        return cast(column, Text).label(column.name)
    return column


def _pk_order_expression(column):
    """Order a primary-key column the way ``_parse_rows`` compares it.

    The reader checks sortedness with Python comparison of the decoded value.
    Enums are decoded to their label string, but PostgreSQL orders an enum by
    declaration position (``reactant`` < ``product``), and orders text by the
    database collation (``en_US`` is not codepoint order). Casting to text with
    the ``C`` collation orders by UTF-8 bytes, which is Python's codepoint
    order, so writer and reader agree.

    Integer keys already agree. So do the four Double key columns
    (``network_kinetics_plog.pressure_bar``, ``network_kinetics_point``
    ``temperature_k``/``pressure_bar``, ``thermo_point.temperature_k``); NaN
    would order differently, but the reader's ``<=`` check is lenient about it
    and these columns hold finite values.

    The text cast assumes an enum's label equals its encoded archive value
    (true today). It would break with ``values_callable`` or an enum whose
    name differs from its value.
    """

    if isinstance(column.type, (Enum, CHAR, String, Text)):
        return cast(column, Text).collate("C")
    return column


def _current_revisions(session: Session) -> list[str]:
    try:
        revisions = session.scalars(text("SELECT version_num FROM alembic_version ORDER BY version_num")).all()
    except Exception as exc:  # pragma: no cover - defensive for unmanaged DBs
        raise ArchiveCompatibilityError("Database has no readable Alembic revision state") from exc
    if not revisions:
        raise ArchiveCompatibilityError("Database has no Alembic head revision")
    return list(revisions)


def _lock_snapshot_tables(session: Session, tables) -> None:
    """Freeze included table contents for the caller's transaction.

    PostgreSQL ``SHARE`` locks allow concurrent ``SELECT`` queries but conflict
    with the ``ROW EXCLUSIVE`` lock taken by INSERT/UPDATE/DELETE. Acquiring all
    relations in one stable lexical order prevents two archive writers from
    choosing different lock orders. Locks live until the surrounding session
    transaction commits or rolls back; this function intentionally never owns
    that transaction.
    """

    preparer = session.get_bind().dialect.identifier_preparer
    names = ["alembic_version", *(table.name for table in tables)]
    quoted = ", ".join(preparer.quote(name) for name in sorted(names))
    session.execute(text(f"LOCK TABLE {quoted} IN SHARE MODE"))


def _write_rows(session: Session, tables) -> tuple[BinaryIO, dict[str, int], str, int]:
    spool = tempfile.SpooledTemporaryFile(max_size=_SPOOL_LIMIT, mode="w+b")
    digest = hashlib.sha256()
    counts: dict[str, int] = {}
    total = 0

    try:
        for table in tables:
            names = included_column_names(table)
            columns = [table.c[name] for name in names]
            expressions = [_select_expression(column) for column in columns]
            order_by = [_pk_order_expression(column) for column in table.primary_key.columns]
            rows = session.execute(select(*expressions).select_from(table).order_by(*order_by)).mappings()
            count = 0
            for row in rows:
                values = {column.name: _encode_value(row[column.name], column.type) for column in columns}
                line = _canonical_json({"record_type": "row", "table": table.name, "values": values})
                spool.write(line)
                digest.update(line)
                count += 1
                total += 1
            counts[table.name] = count
        spool.seek(0)
        return spool, counts, digest.hexdigest(), total
    except Exception:
        spool.close()
        raise


def _load_blob_spools(session: Session) -> list[_BlobSpool]:
    artifact = Base.metadata.tables["calculation_artifact"]
    persisted: dict[str, int] = {}
    encodings: dict[str, ArtifactStorageEncoding] = {}
    for sha256, size, encoding in session.execute(
        select(artifact.c.sha256, artifact.c.bytes, artifact.c.storage_encoding)
        .distinct()
        .order_by(artifact.c.sha256, artifact.c.bytes)
    ):
        prior = persisted.setdefault(sha256, size)
        if prior != size:
            raise ArchiveIntegrityError(f"Artifact rows disagree on byte count for sha256={sha256}")
        # A digest held both ways has both objects; either reads back the same content.
        if encodings.get(sha256) is not ArtifactStorageEncoding.zstd:
            encodings[sha256] = ArtifactStorageEncoding(encoding)

    spools: list[_BlobSpool] = []
    try:
        for sha256, expected_size in sorted(persisted.items()):
            if not _SHA256_RE.fullmatch(sha256):
                raise ArchiveIntegrityError(f"Malformed artifact sha256: {sha256!r}")
            try:
                content = load_artifact_bytes(sha256, encoding=encodings[sha256], expected_bytes=expected_size)
            except ArtifactIntegrityError as exc:
                # An archive export already re-reads and re-verifies every
                # stored object — it has been a full verification pass all
                # along, and it threw the answer away. Record the break
                # before failing the export; refusing to
                # archive corrupt evidence is right, but so is knowing
                # afterwards which object it was.
                record_from_error(
                    exc,
                    detected_during=ArtifactIntegrityDetectionContext.archive,
                )
                raise
            actual_sha = hashlib.sha256(content).hexdigest()
            if actual_sha != sha256 or len(content) != expected_size:
                raise ArchiveIntegrityError(f"Artifact storage returned invalid bytes for sha256={sha256}")
            spool = tempfile.SpooledTemporaryFile(max_size=_SPOOL_LIMIT, mode="w+b")
            spool.write(content)
            spool.seek(0)
            spools.append(_BlobSpool(sha256=sha256, size=len(content), file=spool))
        return spools
    except Exception:
        for blob in spools:
            blob.file.close()
        raise


def _manifest(
    *,
    revisions: list[str],
    tables,
    counts: Mapping[str, int],
    rows_sha256: str,
    rows_size: int,
    total_rows: int,
    blobs: list[_BlobSpool],
) -> dict[str, Any]:
    return {
        "format": header_of(ARCHIVE_FORMAT),
        "database_revisions": revisions,
        "tables": [
            {
                "name": table.name,
                "columns": included_column_names(table),
                "rows": counts[table.name],
            }
            for table in tables
        ],
        "excluded_tables": dict(EXCLUDED_TABLES),
        "excluded_columns": {table: dict(columns) for table, columns in EXCLUDED_COLUMNS.items()},
        "rows": {
            "path": _ROWS_PATH,
            "sha256": rows_sha256,
            "bytes": rows_size,
            "count": total_rows,
        },
        "blobs": [
            {
                "path": f"{_BLOB_PREFIX}{blob.sha256}",
                "sha256": blob.sha256,
                "bytes": blob.size,
            }
            for blob in blobs
        ],
        "restore_transformations": {
            "calculation_artifact.uri": ("rewritten to the destination content-addressed artifact store"),
            "excluded_columns": "restored as NULL/default",
        },
    }


def _tar_info(name: str, size: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = size
    info.mtime = 0
    info.mode = 0o600
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    return info


@contextmanager
def _open_tar(value: PathOrBinaryIO, mode: str) -> Iterator[tarfile.TarFile]:
    if isinstance(value, (str, os.PathLike, Path)):
        with tarfile.open(name=os.fspath(value), mode=mode) as archive:
            yield archive
    else:
        with tarfile.open(fileobj=value, mode=mode) as archive:
            yield archive


def _add_bytes(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    archive.addfile(_tar_info(name, len(content)), io.BytesIO(content))


def write_archive(session: Session, destination: PathOrBinaryIO) -> dict[str, Any]:
    """Write a deterministic ``tckdb.archive`` tar archive.

    ``destination`` may be a filesystem path or a seekable binary file object.
    Before reading any revision, row, or artifact metadata, the writer takes
    PostgreSQL ``SHARE`` locks on every included table in lexical order. Reads
    remain available, while concurrent INSERT/UPDATE/DELETE waits, preventing a
    cross-statement archive under PostgreSQL's default READ COMMITTED isolation.
    The caller controls the surrounding transaction and therefore the lock
    lifetime: commit or roll back promptly after this function returns.
    """

    tables = included_tables_in_fk_order(Base.metadata)
    _validate_column_codecs(tables)
    _lock_snapshot_tables(session, tables)
    revisions = _current_revisions(session)
    row_file, counts, rows_sha256, total_rows = _write_rows(session, tables)
    blob_spools: list[_BlobSpool] = []
    try:
        row_file.seek(0, io.SEEK_END)
        rows_size = row_file.tell()
        row_file.seek(0)
        blob_spools = _load_blob_spools(session)
        manifest = _manifest(
            revisions=revisions,
            tables=tables,
            counts=counts,
            rows_sha256=rows_sha256,
            rows_size=rows_size,
            total_rows=total_rows,
            blobs=blob_spools,
        )
        manifest_bytes = _canonical_json(manifest)

        with _open_tar(destination, "w") as archive:
            _add_bytes(archive, _MANIFEST_PATH, manifest_bytes)
            archive.addfile(_tar_info(_ROWS_PATH, rows_size), row_file)
            for blob in blob_spools:
                archive.addfile(
                    _tar_info(f"{_BLOB_PREFIX}{blob.sha256}", blob.size),
                    blob.file,
                )
        return manifest
    finally:
        row_file.close()
        for blob in blob_spools:
            blob.file.close()


def _read_member_bytes(archive: tarfile.TarFile, member: tarfile.TarInfo, *, max_bytes: int | None = None) -> bytes:
    if max_bytes is not None and member.size > max_bytes:
        raise ArchiveIntegrityError(f"Archive member {member.name!r} is too large")
    handle = archive.extractfile(member)
    if handle is None:
        raise ArchiveIntegrityError(f"Archive member {member.name!r} is unreadable")
    content = handle.read()
    if len(content) != member.size:
        raise ArchiveIntegrityError(f"Archive member {member.name!r} is truncated")
    return content


def _members_by_name(archive: tarfile.TarFile) -> dict[str, tarfile.TarInfo]:
    members: dict[str, tarfile.TarInfo] = {}
    for member in archive.getmembers():
        if not member.isfile():
            raise ArchiveIntegrityError(f"Archive contains non-file member {member.name!r}")
        if member.name in members:
            raise ArchiveIntegrityError(f"Duplicate archive member {member.name!r}")
        members[member.name] = member
    return members


def _expected_table_manifest(tables) -> list[dict[str, Any]]:
    return [{"name": table.name, "columns": included_column_names(table)} for table in tables]


def _validate_manifest(
    manifest: Any,
    *,
    tables,
    revisions: list[str],
) -> None:
    if not isinstance(manifest, dict) or reads_as(manifest.get("format"), ARCHIVE) != ARCHIVE_FORMAT:
        raise ArchiveCompatibilityError("Not a tckdb.archive manifest of the format this release reads")
    if manifest.get("database_revisions") != revisions:
        raise ArchiveCompatibilityError("Archive Alembic revision does not match the target database")
    if manifest.get("excluded_tables") != dict(EXCLUDED_TABLES):
        raise ArchiveCompatibilityError("Archive excluded-table policy differs")
    expected_excluded_columns = {table: dict(columns) for table, columns in EXCLUDED_COLUMNS.items()}
    if manifest.get("excluded_columns") != expected_excluded_columns:
        raise ArchiveCompatibilityError("Archive excluded-column policy differs")

    declared_tables = manifest.get("tables")
    if not isinstance(declared_tables, list):
        raise ArchiveIntegrityError("Manifest tables block is malformed")
    expected = _expected_table_manifest(tables)
    stripped: list[dict[str, Any]] = []
    for item in declared_tables:
        if not isinstance(item, dict) or not isinstance(item.get("rows"), int):
            raise ArchiveIntegrityError("Manifest table entry is malformed")
        stripped.append({"name": item.get("name"), "columns": item.get("columns")})
    if stripped != expected:
        raise ArchiveCompatibilityError("Archive table/column registry differs")


def _parse_rows(
    content: bytes,
    *,
    manifest: Mapping[str, Any],
    tables,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    rows_block = manifest.get("rows")
    if not isinstance(rows_block, dict):
        raise ArchiveIntegrityError("Manifest rows block is malformed")
    if rows_block.get("path") != _ROWS_PATH:
        raise ArchiveIntegrityError("Manifest rows path is invalid")
    if rows_block.get("bytes") != len(content):
        raise ArchiveIntegrityError("rows.ndjson byte count differs from manifest")
    if rows_block.get("sha256") != hashlib.sha256(content).hexdigest():
        raise ArchiveIntegrityError("rows.ndjson checksum mismatch")

    table_by_name = {table.name: table for table in tables}
    table_index = {table.name: index for index, table in enumerate(tables)}
    decoded: dict[str, list[dict[str, Any]]] = defaultdict(list)
    counts = {table.name: 0 for table in tables}
    prior_table_index = -1
    prior_pk: dict[str, tuple[Any, ...]] = {}

    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        if not raw_line:
            raise ArchiveIntegrityError(f"Blank rows.ndjson line {line_number}")
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ArchiveIntegrityError(f"Invalid rows.ndjson JSON at line {line_number}") from exc
        if not isinstance(record, dict) or record.get("record_type") != "row":
            raise ArchiveIntegrityError(f"Malformed row record at line {line_number}")
        table_name = record.get("table")
        table = table_by_name.get(table_name)
        if table is None:
            raise ArchiveIntegrityError(f"Unknown archived table {table_name!r}")
        current_index = table_index[table_name]
        if current_index < prior_table_index:
            raise ArchiveIntegrityError("rows.ndjson table order is not deterministic")
        prior_table_index = current_index

        values = record.get("values")
        expected_names = included_column_names(table)
        if not isinstance(values, dict) or set(values) != set(expected_names):
            raise ArchiveIntegrityError(f"Archived columns differ for table {table_name!r}")
        row = {name: _decode_value(values[name], table.c[name].type) for name in expected_names}
        pk = tuple(row[column.name] for column in table.primary_key.columns)
        previous = prior_pk.get(table_name)
        if previous is not None and pk <= previous:
            raise ArchiveIntegrityError(f"Primary keys are duplicated or unsorted for table {table_name!r}")
        prior_pk[table_name] = pk
        decoded[table_name].append(row)
        counts[table_name] += 1

    if rows_block.get("count") != sum(counts.values()):
        raise ArchiveIntegrityError("rows.ndjson row count differs from manifest")
    declared_counts = {item["name"]: item["rows"] for item in manifest["tables"]}
    if counts != declared_counts:
        raise ArchiveIntegrityError("Per-table row counts differ from manifest")
    return decoded, counts


def _read_blobs(
    archive: tarfile.TarFile,
    members: Mapping[str, tarfile.TarInfo],
    manifest: Mapping[str, Any],
) -> dict[str, bytes]:
    declarations = manifest.get("blobs")
    if not isinstance(declarations, list):
        raise ArchiveIntegrityError("Manifest blobs block is malformed")
    blobs: dict[str, bytes] = {}
    expected_paths: set[str] = set()
    for declaration in declarations:
        if not isinstance(declaration, dict):
            raise ArchiveIntegrityError("Manifest blob entry is malformed")
        sha256 = declaration.get("sha256")
        path = declaration.get("path")
        size = declaration.get("bytes")
        if (
            not isinstance(sha256, str)
            or not _SHA256_RE.fullmatch(sha256)
            or path != f"{_BLOB_PREFIX}{sha256}"
            or not isinstance(size, int)
            or size < 0
        ):
            raise ArchiveIntegrityError("Manifest blob entry is malformed")
        if path in expected_paths:
            raise ArchiveIntegrityError(f"Duplicate manifest blob {path!r}")
        expected_paths.add(path)
        member = members.get(path)
        if member is None:
            raise ArchiveIntegrityError(f"Missing blob member {path!r}")
        content = _read_member_bytes(archive, member)
        if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
            raise ArchiveIntegrityError(f"Blob checksum/size mismatch for {path!r}")
        blobs[sha256] = content

    actual_blob_paths = {name for name in members if name.startswith(_BLOB_PREFIX)}
    if actual_blob_paths != expected_paths:
        raise ArchiveIntegrityError("Archive has undeclared or missing blob members")
    return blobs


def _ensure_restore_target(session: Session, tables) -> None:
    """Require only the exact identities seeded by the migrations.

    Rows in :data:`MIGRATION_WRITTEN_TABLES` are tolerated: a migration to
    head writes its own repair declarations there, so a target produced by
    nothing but ``alembic upgrade head`` legitimately holds them, and they
    are outside the archive in both directions.
    """

    for table in tables:
        if table.name in MIGRATION_WRITTEN_TABLES:
            continue
        preseed = PRESEEDED_TABLES.get(table.name)
        if preseed is not None:
            identity_names, expected = preseed
            columns = [table.c[name] for name in identity_names]
            actual = frozenset(tuple(row) for row in session.execute(select(*columns)))
            if actual != expected:
                raise ArchiveNotEmptyError(f"Target migration seeds differ in table {table.name!r}")
            continue
        if session.scalar(select(func.count()).select_from(table)):
            raise ArchiveNotEmptyError(f"Target contains rows in table {table.name!r}")


def _remove_target_preseeds(session: Session, tables) -> None:
    """Remove verified migration seeds before inserting archive-owned rows."""

    by_name = {table.name: table for table in tables}
    for table_name in reversed(tuple(PRESEEDED_TABLES)):
        if table_name in RETAINED_PRESEEDED_TABLES:
            continue
        session.execute(by_name[table_name].delete())


def _without_retained_seeds(session: Session, table, rows: list[dict]) -> list[dict]:
    """Drop archived rows the target already holds as retained seeds, keyed by the registry identity.

    The target's row stays as it is, ``created_at`` included. Every other column, ``id`` too, must equal the archived
    row's: a different id is a compatibility failure, any other difference an integrity failure.
    """

    identity_names = PRESEEDED_TABLES[table.name][0]

    def identity(row) -> tuple:
        return tuple(row[name] for name in identity_names)

    kept = {identity(row): row for row in session.execute(select(table)).mappings()}
    remaining = []
    for row in rows:
        seed = kept.get(identity(row))
        if seed is None:
            remaining.append(row)
            continue
        label = f"{table.name!r} {identity(row)!r}"
        if seed["id"] != row["id"]:
            raise ArchiveCompatibilityError(f"Archived seed {label} has a different id from the target's seed")
        if any(seed[name] != row[name] for name in row if name in seed and name not in ("created_at",)):
            raise ArchiveIntegrityError(f"Archived seed {label} differs from the target's seed")
    return remaining


def _repair_sequences(session: Session, tables) -> None:
    # A deleted record's id stays taken: reads look deleted records up by ``(record_type, record_id)``.
    deleted_floor = dict(
        session.execute(text("SELECT record_type::text, max(record_id) FROM record_deletion GROUP BY 1")).all()
    )
    for table in tables:
        for column in table.primary_key.columns:
            if not isinstance(column.type, (BigInteger, Integer, SmallInteger)):
                continue
            sequence = session.scalar(
                text("SELECT pg_get_serial_sequence(:table_name, :column_name)"),
                {"table_name": table.fullname, "column_name": column.name},
            )
            if sequence is None:
                continue
            maximum = session.scalar(select(func.max(column)))
            floor = deleted_floor.get(table.name) if column.name == "id" else None
            if floor is not None and (maximum is None or floor > maximum):
                maximum = floor
            if maximum is None:
                session.execute(
                    text("SELECT setval(CAST(:sequence AS regclass), 1, false)"),
                    {"sequence": sequence},
                )
            else:
                session.execute(
                    text("SELECT setval(CAST(:sequence AS regclass), :value, true)"),
                    {"sequence": sequence, "value": maximum},
                )


@dataclass(frozen=True)
class ArchiveVerificationReport:
    """Result of the offline member-hash check of one archive file."""

    format: VersionRef | None
    database_revisions: list[str]
    rows_declared: int
    blobs_declared: int
    members_checked: int
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems


def _hash_member(archive: tarfile.TarFile, member: tarfile.TarInfo) -> tuple[str, int]:
    handle = archive.extractfile(member)
    if handle is None:
        raise ArchiveIntegrityError(f"Archive member {member.name!r} is unreadable")
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = handle.read(1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def verify_archive(source: PathOrBinaryIO) -> ArchiveVerificationReport:
    """Check an archive file against its own manifest, without a database.

    Re-hashes ``rows.ndjson`` and every packaged blob against the digests and
    byte counts ``manifest.json`` declares, and refuses undeclared, missing or
    duplicate members. It does **not** check the registry or the revision
    against a database -- that is :func:`restore_archive`'s job, and it can
    only be answered with a target in hand. A clean report here means the
    bytes are the bytes the writer produced; it says nothing about whether
    any particular database can accept them.
    """

    problems: list[str] = []
    declared: VersionRef | None = None
    revisions: list[str] = []
    rows_declared = 0
    blobs_declared = 0
    members_checked = 0

    with _open_tar(source, "r:*") as archive:
        try:
            members = _members_by_name(archive)
        except ArchiveIntegrityError as exc:
            return ArchiveVerificationReport(None, [], 0, 0, 0, [str(exc)])

        manifest_member = members.get(_MANIFEST_PATH)
        rows_member = members.get(_ROWS_PATH)
        if manifest_member is None or rows_member is None:
            problems.append("archive lacks manifest.json or rows.ndjson")
            return ArchiveVerificationReport(None, [], 0, 0, 0, problems)
        try:
            manifest = json.loads(_read_member_bytes(archive, manifest_member, max_bytes=10 * 1024 * 1024))
        except (json.JSONDecodeError, ArchiveIntegrityError) as exc:
            problems.append(f"manifest.json is unreadable: {exc}")
            return ArchiveVerificationReport(None, [], 0, 0, 0, problems)
        if not isinstance(manifest, dict):
            return ArchiveVerificationReport(None, [], 0, 0, 0, ["manifest.json is not an object"])

        declared_format = manifest.get("format")
        declared = reads_as(declared_format, ARCHIVE)
        if declared != ARCHIVE_FORMAT:
            problems.append(f"manifest format is {declared_format!r}, expected {header_of(ARCHIVE_FORMAT)!r}")
        declared_revisions = manifest.get("database_revisions")
        if isinstance(declared_revisions, list) and all(isinstance(r, str) for r in declared_revisions):
            revisions = list(declared_revisions)
        else:
            problems.append("manifest database_revisions block is malformed")

        rows_block = manifest.get("rows")
        if not isinstance(rows_block, dict):
            problems.append("manifest rows block is malformed")
        else:
            rows_declared = rows_block.get("count") if isinstance(rows_block.get("count"), int) else 0
            digest, size = _hash_member(archive, rows_member)
            members_checked += 1
            if rows_block.get("path") != _ROWS_PATH:
                problems.append("manifest rows path is invalid")
            if rows_block.get("bytes") != size:
                problems.append(f"rows.ndjson is {size} bytes, manifest declares {rows_block.get('bytes')}")
            if rows_block.get("sha256") != digest:
                problems.append(f"rows.ndjson hashes to {digest}, manifest declares {rows_block.get('sha256')}")

        declarations = manifest.get("blobs")
        expected_paths: set[str] = set()
        if not isinstance(declarations, list):
            problems.append("manifest blobs block is malformed")
        else:
            blobs_declared = len(declarations)
            for declaration in declarations:
                if not isinstance(declaration, dict):
                    problems.append("manifest blob entry is malformed")
                    continue
                sha256 = declaration.get("sha256")
                path = declaration.get("path")
                size = declaration.get("bytes")
                if (
                    not isinstance(sha256, str)
                    or not _SHA256_RE.fullmatch(sha256)
                    or path != f"{_BLOB_PREFIX}{sha256}"
                    or not isinstance(size, int)
                ):
                    problems.append(f"manifest blob entry is malformed: {path!r}")
                    continue
                if path in expected_paths:
                    problems.append(f"duplicate manifest blob {path!r}")
                    continue
                expected_paths.add(path)
                member = members.get(path)
                if member is None:
                    problems.append(f"missing blob member {path!r}")
                    continue
                actual_digest, actual_size = _hash_member(archive, member)
                members_checked += 1
                if actual_size != size or actual_digest != sha256:
                    problems.append(f"blob {path!r} hashes to {actual_digest} ({actual_size} bytes), declared {sha256} ({size} bytes)")

        undeclared = sorted(
            name for name in members if name not in {_MANIFEST_PATH, _ROWS_PATH} and name not in expected_paths
        )
        if undeclared:
            problems.append(f"archive contains undeclared members: {undeclared}")

    return ArchiveVerificationReport(
        format=declared,
        database_revisions=revisions,
        rows_declared=rows_declared,
        blobs_declared=blobs_declared,
        members_checked=members_checked,
        problems=problems,
    )


#: Defensive ceiling for one statement of a restore, in milliseconds (one hour).
#:
#: A restore is an operator-run, once-per-database load into an empty target,
#: not a request, so the API's per-statement limit (``DB_STATEMENT_TIMEOUT_MS``,
#: 30 s) does not describe it. What the ceiling covers is the restore's
#: statements -- the bulk INSERTs, the sequence repair and any lock wait --
#: and *not* the final ``COMMIT``: PostgreSQL disarms ``statement_timeout``
#: before COMMIT, so the deferred foreign-key checks that make that step slow
#: (16.2 s at 3.47 million rows on a fast workstation) were never subject to
#: the limit. The INSERTs measured under 250 ms each at that scale, so this is
#: headroom for a slower host or a larger archive, not a fix for a failure
#: seen. Raised only (see :func:`_long_restore_statements`).
ARCHIVE_RESTORE_STATEMENT_TIMEOUT_MS = 3_600_000


@contextmanager
def _long_restore_statements(session: Session) -> Iterator[None]:
    """Raise ``statement_timeout`` to the restore ceiling, then put it back.

    Never lowers a limit and never adds one: an operator who disabled the
    timeout (``0``) keeps it disabled, and one who chose a longer ceiling
    keeps that. The value is restored on exit rather than left to
    ``SET LOCAL``'s transaction scope, because the restore runs in a
    SAVEPOINT inside the caller's transaction (``_current_revisions``
    autobegins it), and a released savepoint keeps its ``SET LOCAL``:
    without the reset the caller's remaining statements would run with an
    hour-long limit.
    """
    previous, previous_ms = session.execute(
        text(
            "SELECT current_setting('statement_timeout'), setting::bigint "
            "FROM pg_settings WHERE name = 'statement_timeout'"
        )
    ).one()
    if not 0 < previous_ms < ARCHIVE_RESTORE_STATEMENT_TIMEOUT_MS:
        yield
        return
    session.execute(text(f"SET LOCAL statement_timeout = {int(ARCHIVE_RESTORE_STATEMENT_TIMEOUT_MS)}"))
    try:
        yield
    finally:
        session.execute(text("SELECT set_config('statement_timeout', :previous, true)"), {"previous": previous})


def _refuse_unrenderable_releases(manifest_rows: list[dict[str, Any]]) -> None:
    """Refuse an archive whose release manifest was frozen under a format this build cannot render.

    Such a release restores as bytes that still hash, but it can neither be verified nor served by manifest, so the
    restore is refused before anything is written.
    """
    from app.services.release.manifest import RENDERERS
    from app.versioning import UnknownVersion

    for row in manifest_rows:
        name, version = row.get("manifest_format_name"), row.get("manifest_format_version")
        try:
            RENDERERS.get(name, version)
        except UnknownVersion:
            raise ArchiveCompatibilityError(
                f"Archive holds release {row.get('release_tag')!r}, frozen under dataset-release format {name} "
                f"version {version}, which this build cannot render (unknown_manifest_schema). Restore it with a "
                "build that reads that format."
            ) from None


def restore_archive(
    session: Session,
    source: PathOrBinaryIO,
) -> ArchiveRestoreReport:
    """Verify and restore a ``tckdb.archive`` archive.

    Validation completes before blob or database writes begin. V1 requires an
    otherwise-empty migrated target with its exact canonical seed identities
    and has no merge/upsert mode. Artifact-store writes precede the database
    commit, so a later database failure can leave harmless unreferenced
    content-addressed blobs.
    """

    tables = included_tables_in_fk_order(Base.metadata)
    target_tables = list(Base.metadata.sorted_tables)
    _validate_column_codecs(tables)
    revisions = _current_revisions(session)

    with _open_tar(source, "r:*") as archive:
        members = _members_by_name(archive)
        allowed_fixed = {_MANIFEST_PATH, _ROWS_PATH}
        unexpected = {name for name in members if name not in allowed_fixed and not name.startswith(_BLOB_PREFIX)}
        if unexpected:
            raise ArchiveIntegrityError(f"Archive contains unexpected members: {sorted(unexpected)}")
        manifest_member = members.get(_MANIFEST_PATH)
        rows_member = members.get(_ROWS_PATH)
        if manifest_member is None or rows_member is None:
            raise ArchiveIntegrityError("Archive lacks manifest.json or rows.ndjson")
        try:
            manifest = json.loads(_read_member_bytes(archive, manifest_member, max_bytes=10 * 1024 * 1024))
        except json.JSONDecodeError as exc:
            raise ArchiveIntegrityError("manifest.json is not valid JSON") from exc
        _validate_manifest(manifest, tables=tables, revisions=revisions)
        rows_content = _read_member_bytes(archive, rows_member)
        rows_by_table, counts = _parse_rows(rows_content, manifest=manifest, tables=tables)
        blobs = _read_blobs(archive, members, manifest)
        referenced_blobs = {row["sha256"] for row in rows_by_table.get("calculation_artifact", [])}
        if referenced_blobs != set(blobs):
            raise ArchiveIntegrityError("Artifact rows and packaged blob declarations differ")

    _refuse_unrenderable_releases(rows_by_table.get("release_manifest", []))

    # Reject before the first external blob-store write. The check is repeated
    # inside the write transaction to close the local race.
    _ensure_restore_target(session, target_tables)

    artifact_uris: dict[str, str] = {}
    for sha256, content in sorted(blobs.items()):
        lock_digest_for_reference(session, sha256)
        try:
            artifact_uris[sha256] = store_artifact(content, sha256)
        except ArtifactIntegrityError as exc:
            # ``store_artifact`` verifies an object that is already in the
            # destination store before attaching anything else to the
            # shared content-addressed key. Reaching here means the store
            # being restored *into* holds a corrupt twin of a blob this
            # archive carries. Aborting is right — restoring on top of it
            # would bless bytes we cannot vouch for — but the abort alone
            # would throw away the one moment TCKDB discovered corruption in
            # that store. Record it, then fail loudly.
            record_from_error(
                exc,
                detected_during=ArtifactIntegrityDetectionContext.archive,
            )
            raise

    # ``_current_revisions`` above has already autobegun the session's
    # transaction, so the restore is always a SAVEPOINT inside it.
    with _long_restore_statements(session), session.begin_nested():
        _lock_snapshot_tables(session, target_tables)
        _ensure_restore_target(session, target_tables)
        session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        _remove_target_preseeds(session, target_tables)
        for table in tables:
            rows = rows_by_table.get(table.name, [])
            if not rows:
                continue
            if table.name in RETAINED_PRESEEDED_TABLES:
                rows = _without_retained_seeds(session, table, rows)
                if not rows:
                    continue
            if table.name == "calculation_artifact":
                rows = [{**row, "uri": artifact_uris[row["sha256"]]} for row in rows]
                for sha256 in sorted({row["sha256"] for row in rows}):
                    enqueue_for_compression(session, sha256)
            if table.name == "structure_determination_source":
                # A source is pinned when its determination is created; the restore creates the determinations (an
                # earlier table in this loop) and their sources in this one transaction, so it says so for exactly
                # the determinations it carries. Nothing else is opened by it.
                restoring = ",".join(str(i) for i in sorted({row["determination_id"] for row in rows}))
                session.execute(text("SELECT set_config('tckdb.structure_determination_writing', :ids, true)"), {"ids": restoring})
            if table.name == "record_deletion":
                # The audit names records that are gone, so the insert check that the record exists and was approved
                # is skipped for this insert only; the rows are stored without a transaction id.
                session.execute(text("SELECT set_config('tckdb.record_deletion_restoring', 'on', true)"))
            if table.name == "record_review":
                # Restored reviews are stored as they were, including an approval whose sources are not approved.
                session.execute(text("SELECT set_config(:name, 'on', true)"), {"name": RECORD_REVIEW_RESTORING_SETTING})
            session.execute(table.insert(), rows)
            if table.name == "record_review":
                session.execute(text("SELECT set_config(:name, '', true)"), {"name": RECORD_REVIEW_RESTORING_SETTING})
            if table.name == "structure_determination_source":
                session.execute(text("SELECT set_config('tckdb.structure_determination_writing', '', true)"))
            if table.name == "record_deletion":
                session.execute(text("SELECT set_config('tckdb.record_deletion_restoring', '', true)"))
        _repair_sequences(session, tables)

    return ArchiveRestoreReport(
        rows_restored=sum(counts.values()),
        blobs_restored=len(blobs),
        table_row_counts=dict(counts),
    )


__all__ = [
    "ARCHIVE_FORMAT",
    "ArchiveCompatibilityError",
    "ArchiveError",
    "ArchiveIntegrityError",
    "ArchiveNotEmptyError",
    "ArchiveRestoreReport",
    "ArchiveVerificationReport",
    "restore_archive",
    "verify_archive",
    "write_archive",
]
