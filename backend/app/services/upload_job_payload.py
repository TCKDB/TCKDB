"""The stored request of a finished upload job holds no uploaded file content."""

from __future__ import annotations

from typing import Any

_CONTENT_KEY = "content_base64"


def without_artifact_content(value: Any) -> Any:
    """A copy of a stored request with every inline file body removed; the rest is unchanged."""
    if isinstance(value, dict):
        return {key: without_artifact_content(item) for key, item in value.items() if key != _CONTENT_KEY}
    if isinstance(value, list):
        return [without_artifact_content(item) for item in value]
    return value


def holds_artifact_content(value: Any) -> bool:
    """Whether a stored request still carries an inline file body."""
    if isinstance(value, dict):
        return _CONTENT_KEY in value or any(holds_artifact_content(item) for item in value.values())
    if isinstance(value, list):
        return any(holds_artifact_content(item) for item in value)
    return False
