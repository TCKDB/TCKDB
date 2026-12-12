"""The only place stored artifact bytes become served bytes.

Stored objects, digests and every internal reader keep the original. Bytes that
leave over the API pass through :func:`serve_artifact_bytes`, which replaces the
timing values of a Gaussian output log with a fixed token.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.db.models.common import ArtifactStorageEncoding
from app.services.artifact_storage import _SIGNATURE_WINDOW, OUTPUT_LOG_SIGNATURES, load_artifact_bytes

MASK_TOKEN = b"<masked>"

# Timing line forms seen in the g03/g09/g16 fixtures: Leave Link (cpu, plus elap on g16), Job cpu time,
# Elapsed time, Time for triples, Normal/Error termination timestamps.
_LINE = re.compile(
    rb"^[ \t]*(?:Leave Link|Job cpu time:|Elapsed time:|Time for triples=|Normal termination|Error termination)[^\r\n]*",
    re.M,
)
_LEAVE_LINK = re.compile(rb"( Leave Link +\d+ at )(.*?)(, MaxMem=[ \t]*\d+[ \t]*cpu:)(.*?)(?:( elap:)(.*))?")
_LEAVE_LINK_PREFIX = re.compile(rb"([ \t]*Leave Link(?: +\d+)?)")
_LABELLED = re.compile(rb"([ \t]*(?:Job cpu time:|Elapsed time:|Time for triples=))(.*)")
_TERMINATION = re.compile(rb"([ \t]*(?:Normal|Error) termination.*) at (.*?)(\.?)")


def _mask_line(line: bytes) -> bytes:
    stripped = line.lstrip(b" \t")
    if stripped.startswith(b"Leave Link"):
        match = _LEAVE_LINK.fullmatch(line)
        if match:
            head, _stamp, mid, _cpu, elap_label, _elap = match.groups()
            out = head + MASK_TOKEN + mid + b" " + MASK_TOKEN
            return out + elap_label + b" " + MASK_TOKEN if elap_label else out
        prefix = _LEAVE_LINK_PREFIX.match(line)
        assert prefix is not None
        return prefix.group(1) + b" " + MASK_TOKEN
    if stripped.startswith((b"Normal termination", b"Error termination")):
        match = _TERMINATION.fullmatch(line)
        if match is None:
            return line
        head, _stamp, dot = match.groups()
        return head + b" at " + MASK_TOKEN + dot
    labelled = _LABELLED.fullmatch(line)
    if labelled is None:
        return line
    return labelled.group(1) + b" " + MASK_TOKEN


def _mask_gaussian_timing(content: bytes) -> tuple[bytes, int]:
    count = 0

    def replace(match: re.Match[bytes]) -> bytes:
        nonlocal count
        masked = _mask_line(match.group(0))
        if masked != match.group(0):
            count += 1
        return masked

    return _LINE.sub(replace, content), count


def _is_gaussian_output(content: bytes) -> bool:
    return OUTPUT_LOG_SIGNATURES["gaussian"] in content[:_SIGNATURE_WINDOW]


@dataclass(frozen=True)
class MaskingRule:
    name: str
    version: int
    detect: Callable[[bytes], bool]
    apply: Callable[[bytes], tuple[bytes, int]]


@dataclass(frozen=True)
class MaskingApplied:
    rule: str
    version: int
    lines_masked: int

    @property
    def header_value(self) -> str:
        return f"{self.rule}; version={self.version}"


@dataclass(frozen=True)
class ServedArtifact:
    content: bytes
    original_sha256: str
    served_sha256: str
    masking: MaskingApplied | None


_RULES: dict[str, dict[int, MaskingRule]] = {
    "gaussian_timing": {
        1: MaskingRule(name="gaussian_timing", version=1, detect=_is_gaussian_output, apply=_mask_gaussian_timing),
    },
}

#: The version served for each rule; a new version is a new registry entry and a change here.
ACTIVE_RULE_VERSIONS: dict[str, int] = {"gaussian_timing": 1}


def resolve_rule(name: str, version: int) -> MaskingRule:
    return _RULES[name][version]


def mask_for_egress(content: bytes) -> tuple[bytes, MaskingApplied | None]:
    """Return the bytes to serve and the masking applied, or the input untouched and ``None`` when nothing changed."""
    for name, version in ACTIVE_RULE_VERSIONS.items():
        rule = resolve_rule(name, version)
        if rule.detect(content):
            masked, lines = rule.apply(content)
            if not lines:
                return content, None
            return masked, MaskingApplied(rule=rule.name, version=rule.version, lines_masked=lines)
    return content, None


def serve_artifact_bytes(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    expected_bytes: int | None = None,
) -> ServedArtifact:
    """Load verified stored bytes and return the copy that may leave TCKDB.

    Storage and integrity errors propagate before any masking.
    """
    original = load_artifact_bytes(sha256, encoding=encoding, expected_bytes=expected_bytes)
    content, masking = mask_for_egress(original)
    served_sha256 = sha256 if content is original else hashlib.sha256(content).hexdigest()
    return ServedArtifact(content=content, original_sha256=sha256, served_sha256=served_sha256, masking=masking)
