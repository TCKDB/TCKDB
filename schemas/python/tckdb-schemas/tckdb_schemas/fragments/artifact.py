"""Reusable artifact upload fragment shared across workflows and the
calculation-targeted artifact upload endpoint."""

from __future__ import annotations

import base64
import binascii
import contextvars
import hashlib
import os
import unicodedata
from typing import Any, Literal

import zstandard
from pydantic import (
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    ValidationError,
    model_serializer,
    model_validator,
)

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.common import SchemaBase
from tckdb_schemas.enums import ArtifactKind, KineticsArtifactKind

#: Per-component limit on most filesystems (ext4, NTFS, APFS).
MAX_FILENAME_LENGTH = 255

#: Maximum size for a single artifact (bytes), 64 MiB, raw.
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024

#: Maximum total raw size across all artifacts in one request (bytes), 200 MiB.
MAX_TOTAL_UPLOAD_BYTES = 200 * 1024 * 1024

#: ``model_dump`` context key that makes a decoded zstd artifact dump as the frame it arrived as.
WIRE_FORM_CONTEXT_KEY = "artifact_wire_form"

_INT_ADAPTER: TypeAdapter[int] = TypeAdapter(int)

#: Raw bytes decoded so far by the request being validated; None outside an artifact-carrying request.
_DECODED_BYTES: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar("artifact_decoded_bytes", default=None)

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_ZSTD_SIZE_UNKNOWN = -1

#: Compressed bytes handed to the decompressor at a time; bounds how far one step can overshoot the cap.
_ZSTD_FEED_BYTES = 256

#: Per-kind filename extension allowlist. Compared case-insensitively
#: against the single trailing extension — ``foo.log.exe`` is rejected
#: because ``.exe`` is not in any kind's set. Content validation
#: (ESS-header signature, UTF-8 check) lives in ``artifact_storage``;
#: this set is the coarse first-pass label check.
KIND_ALLOWED_EXTENSIONS: dict[ArtifactKind | KineticsArtifactKind, frozenset[str]] = {
    ArtifactKind.input: frozenset({".gjf", ".in"}),
    ArtifactKind.output_log: frozenset({".out", ".log", ".orca"}),
    ArtifactKind.checkpoint: frozenset({".chk", ".gbw"}),
    ArtifactKind.formatted_checkpoint: frozenset({".fchk"}),
    # Raw Hessian sidecars: ORCA ``.hess``, Gaussian formatted checkpoint
    # ``.fchk`` (Cartesian Force Constants block). The parsed matrix in
    # ``calc_hessian`` is the queryable source of truth; this artifact is
    # the byte-exact audit trail.
    ArtifactKind.hessian: frozenset({".hess", ".fchk"}),
    ArtifactKind.ancillary: frozenset(
        {".txt", ".dat", ".csv", ".json", ".yml", ".yaml"}
    ),
    # Files of a barrierless kinetics record, stored as text and never parsed.
    KineticsArtifactKind.mess_input: frozenset({".inp", ".txt", ".dat", ".mess"}),
    KineticsArtifactKind.vrc_flux: frozenset({".dat", ".out", ".txt", ".flux"}),
    KineticsArtifactKind.vrc_sampling_template: frozenset({".tml", ".inp", ".txt", ".dat"}),
    KineticsArtifactKind.vrc_tst_input: frozenset({".inp", ".txt", ".dat"}),
    KineticsArtifactKind.vrc_dividing_surfaces: frozenset({".inp", ".txt", ".dat"}),
    KineticsArtifactKind.vrc_structure_input: frozenset({".inp", ".txt", ".dat"}),
    KineticsArtifactKind.vrc_raw_flux: frozenset({".dat", ".out", ".txt", ".flux"}),
    KineticsArtifactKind.mess_output: frozenset({".out", ".log", ".txt", ".dat"}),
}


def _validate_filename(value: str, kind: ArtifactKind | KineticsArtifactKind) -> str:
    """Reject filenames that would be unsafe to echo back, log, or
    surface in UIs, and enforce a per-kind extension allowlist.

    Storage paths never use this value (artifacts are content-addressed
    by sha256 in :func:`artifact_storage.content_addressed_key`), so
    these rules are about defending downstream consumers of the audit
    trail and constraining filenames to a per-kind allowlist of safe
    extensions for an ESS workflow.
    """
    value = unicodedata.normalize("NFC", value)

    if len(value) > MAX_FILENAME_LENGTH:
        raise ValueError(
            f"filename exceeds {MAX_FILENAME_LENGTH}-character limit"
        )

    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError("filename contains control or NUL characters")

    if "/" in value or "\\" in value:
        raise ValueError("filename must not contain path separators")

    if value.startswith(".") or value.startswith("-"):
        raise ValueError("filename must not start with '.' or '-'")

    if ".." in value:
        raise ValueError("filename must not contain '..'")

    _, ext = os.path.splitext(value)
    allowed = KIND_ALLOWED_EXTENSIONS.get(kind, frozenset())
    if ext.lower() not in allowed:
        permitted = ", ".join(sorted(allowed)) if allowed else "(none)"
        raise ValueError(
            f"filename extension '{ext}' is not allowed for kind "
            f"'{kind.value}'; permitted: {permitted}"
        )

    return value


def _refusal(code: str, detail: str, **context: Any) -> CodedValidationError:
    return CodedValidationError(code, detail, context=context, message_prefix=False)


def _too_large(size: int) -> CodedValidationError:
    return _refusal(
        "artifact_too_large",
        f"Artifact exceeds maximum size: {size:,} bytes (limit: {MAX_ARTIFACT_BYTES:,} bytes).",
        size_bytes=size,
        limit_bytes=MAX_ARTIFACT_BYTES,
    )


def _total_too_large(total: int) -> CodedValidationError:
    return _refusal(
        "artifact_total_size_too_large",
        f"Total artifact upload size {total:,} bytes exceeds limit of {MAX_TOTAL_UPLOAD_BYTES:,} bytes.",
        total_bytes=total,
        limit_bytes=MAX_TOTAL_UPLOAD_BYTES,
    )


def _decompression_failed(reason: str) -> CodedValidationError:
    return CodedValidationError(
        "artifact_decompression_failed",
        f"Artifact content is not one complete zstd frame: {reason}.",
        context={"reason": reason},
        message_prefix=False,
    )


def _decompressed_too_large(declared_bytes: int) -> CodedValidationError:
    return CodedValidationError(
        "artifact_decompressed_too_large",
        f"Artifact content decompresses to more than its declared {declared_bytes:,} bytes.",
        context={"declared_bytes": declared_bytes},
        message_prefix=False,
    )


def decode_zstd_frame(frame: bytes, declared_bytes: int) -> bytes:
    """The raw file inside one zstd frame, never expanding it past ``declared_bytes``.

    :raises CodedValidationError: ``artifact_decompression_failed`` for anything that is not exactly one complete
        frame, ``artifact_decompressed_too_large`` for a frame that holds more than ``declared_bytes``.
    """
    if not frame.startswith(_ZSTD_MAGIC):
        raise _decompression_failed("no zstd magic number")
    try:
        header_size = zstandard.frame_content_size(frame)
    except zstandard.ZstdError as exc:
        raise _decompression_failed("unreadable frame header") from exc
    if header_size != _ZSTD_SIZE_UNKNOWN and header_size > declared_bytes:
        raise _decompressed_too_large(declared_bytes)
    # Fed in small slices so a frame with no size header, or a false one, cannot expand far past the cap.
    inflater = zstandard.ZstdDecompressor().decompressobj()
    view = memoryview(frame)
    parts: list[bytes] = []
    produced = 0
    trailing = False
    try:
        for start in range(0, len(view), _ZSTD_FEED_BYTES):
            piece = view[start : start + _ZSTD_FEED_BYTES]
            if inflater.eof:
                trailing = True
                break
            out = inflater.decompress(piece)
            produced += len(out)
            if produced > declared_bytes:
                raise _decompressed_too_large(declared_bytes)
            parts.append(out)
    except zstandard.ZstdError as exc:
        raise _decompression_failed("corrupt data") from exc
    if not inflater.eof:
        raise _decompression_failed("the frame is truncated")
    if trailing or inflater.unused_data:
        raise _decompression_failed("data follows the frame")
    return b"".join(parts)


def _artifact_entries(data: Any) -> list[dict[str, Any]]:
    """Every dict in a raw request body that looks like an artifact (carries ``content_base64``)."""
    found: list[dict[str, Any]] = []
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "content_base64" in node:
                found.append(node)
            else:
                stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def _coerce_declared_bytes(value: Any) -> int | None:
    """``value`` as the ``bytes`` field will read it (so ``"7"`` and ``7.0`` count), or None if it will be refused."""
    try:
        return _INT_ADAPTER.validate_python(value)
    except ValidationError:
        return None


def check_declared_artifact_totals(data: Any) -> None:
    """Refuse a request whose raw artifacts pass the size caps, before any decode.

    Runs only when some artifact is zstd: an identity-only request is judged where it always was. A zstd artifact
    counts as its declared ``bytes`` (read as the field reads it), an identity one as the size its base64 decodes
    to. A value that field validation will refuse is not counted, because its artifact is never decoded.

    :raises CodedValidationError: ``artifact_too_large`` or ``artifact_total_size_too_large``.
    """
    entries = _artifact_entries(data)
    if not any(entry.get("content_encoding") == "zstd" for entry in entries):
        return
    total = 0
    for entry in entries:
        if entry.get("content_encoding") == "zstd":
            declared = _coerce_declared_bytes(entry.get("bytes"))
            if declared is not None:
                if declared > MAX_ARTIFACT_BYTES:
                    raise _too_large(declared)
                total += max(declared, 0)
        elif isinstance(entry.get("content_base64"), str):
            total += len(entry["content_base64"]) * 3 // 4
    if total > MAX_TOTAL_UPLOAD_BYTES:
        raise _total_too_large(total)


class ArtifactCarryingRequest(SchemaBase):
    """A request body that holds artifacts, anywhere inside it.

    Its raw artifact total is checked against :data:`MAX_TOTAL_UPLOAD_BYTES` before any zstd artifact is decoded, and
    the bytes actually decoded while it validates are held to the same cap.
    """

    @model_validator(mode="wrap")
    @classmethod
    def _check_totals(cls, data: Any, handler: ModelWrapValidatorHandler[Any]) -> Any:
        check_declared_artifact_totals(data)
        if _DECODED_BYTES.get() is not None:
            return handler(data)
        token = _DECODED_BYTES.set([0])
        try:
            return handler(data)
        finally:
            _DECODED_BYTES.reset(token)


class ArtifactIn(SchemaBase):
    """An artifact (file) attached to a calculation — upload transport only.

    Provide ``content_base64`` to upload file content inline.  The server
    validates the content (ESS signature, size limits, SHA-256 integrity),
    writes it to a content-addressed store, and creates a
    ``CalculationArtifact`` row with the final URI.

    This schema is strictly upload-facing.  The DB model
    (``CalculationArtifact``) stores ``uri``, ``sha256``, ``bytes``, and
    ``kind`` — no inline content. The ``uri`` is backend-generated only
    and is intentionally not exposed on this schema.

    :param kind: Artifact type (input, output_log, checkpoint, etc.).
    :param filename: Original filename (provenance metadata, not used for
        storage path).  E.g. ``"input.log"``. Extension must be in
        :data:`KIND_ALLOWED_EXTENSIONS` for the supplied ``kind`` and
        must pass the character / length / leading-character rules in
        :func:`_validate_filename`.
    :param content_base64: Base64-encoded file content (under ``zstd``, of one
        zstd frame of the file).
    :param content_encoding: ``identity`` (the default) or ``zstd``; the server
        decompresses a frame once, while the request is validated. ``sha256``
        and ``bytes`` describe the raw file and are required under ``zstd``.
    :param sha256: Optional SHA-256 hash declared by the uploader. Must be
        64 lowercase hex characters; if provided, the server verifies it
        matches the content.
    :param bytes: Optional declared file size; must be > 0. If provided,
        the server verifies it matches the decoded content length.
    """

    kind: ArtifactKind
    filename: str = Field(min_length=1, max_length=MAX_FILENAME_LENGTH)
    content_base64: str = Field(min_length=1)
    content_encoding: Literal["identity", "zstd"] = Field(
        default="identity",
        description=(
            "identity, or zstd: one zstd frame of the file, with sha256 and bytes required for the raw file."
        ),
    )
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    bytes: int | None = Field(default=None, gt=0)

    #: The frame as sent, kept so a queued request can be stored as small as it arrived.
    _wire_frame_base64: str | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check_filename(self) -> "ArtifactIn":
        # Re-assigns the normalized form back onto the model so callers
        # see the NFC version, not whatever decomposed form arrived.
        object.__setattr__(
            self, "filename", _validate_filename(self.filename, self.kind)
        )
        return self

    @model_validator(mode="after")
    def _decode_content(self) -> "ArtifactIn":
        """Replace a zstd frame with the raw file it holds."""
        if self.content_encoding != "zstd":
            return self
        if self.sha256 is None or self.bytes is None:
            raise CodedValidationError(
                "artifact_zstd_declaration_missing",
                "A zstd artifact must declare the sha256 and the size of the raw file.",
                context={"missing": [name for name in ("sha256", "bytes") if getattr(self, name) is None]},
                message_prefix=False,
            )
        if self.bytes > MAX_ARTIFACT_BYTES:
            raise _too_large(self.bytes)
        try:
            frame = base64.b64decode(self.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise _refusal(
                "artifact_invalid_base64",
                "Artifact content is not valid base64.",
                depositor_supplied={"filename": self.filename},
            ) from exc
        raw = decode_zstd_frame(frame, self.bytes)
        decoded = _DECODED_BYTES.get()
        if decoded is not None:
            decoded[0] += len(raw)
            if decoded[0] > MAX_TOTAL_UPLOAD_BYTES:
                raise _total_too_large(decoded[0])
        if len(raw) != self.bytes:
            raise _refusal(
                "artifact_size_mismatch",
                f"Size mismatch: declared {self.bytes:,} bytes, actual {len(raw):,} bytes.",
                declared_bytes=self.bytes,
                actual_bytes=len(raw),
            )
        computed = hashlib.sha256(raw).hexdigest()
        if computed != self.sha256:
            raise _refusal(
                "artifact_sha256_mismatch",
                f"SHA-256 mismatch: declared {self.sha256}, computed {computed}.",
                declared_sha256=self.sha256,
                computed_sha256=computed,
            )
        self._wire_frame_base64 = self.content_base64
        object.__setattr__(self, "content_base64", base64.b64encode(raw).decode("ascii"))
        object.__setattr__(self, "content_encoding", "identity")
        return self

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler, info: SerializationInfo) -> dict[str, Any]:
        """The raw file by default; the frame it arrived as when the dump context asks for the wire form."""
        data = handler(self)
        context = info.context
        if self._wire_frame_base64 is not None and isinstance(context, dict) and context.get(WIRE_FORM_CONTEXT_KEY):
            data["content_base64"] = self._wire_frame_base64
            data["content_encoding"] = "zstd"
        return data
