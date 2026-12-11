"""Finding integer database ids on the wire, independent of the code that strips them."""

from __future__ import annotations

from typing import Any

from app.services.scientific_read.internal_ids import _LITERAL_INTERNAL_KEYS


def names_an_id(key: str) -> bool:
    """A key that names a database id: ``id``, ``ids``, a name ending ``_id`` / ``_ids``, or a user-FK key the stripper lists."""
    return key == "ids" or key in _LITERAL_INTERNAL_KEYS or key.endswith(("_id", "_ids"))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def integer_id_leaks(
    obj: Any, *, path: str = "", under_id_key: bool = False, top: bool = True
) -> list[tuple[str, int]]:
    """``(path, value)`` for every integer held by an id-named key, directly or inside a list under it.

    The top-level ``request`` echo is skipped: it mirrors what the caller sent.
    """
    found: list[tuple[str, int]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if top and key == "request":
                continue
            found += integer_id_leaks(
                value, path=f"{path}.{key}" if path else key, under_id_key=names_an_id(key), top=False
            )
    elif isinstance(obj, list):
        for item in obj:
            found += integer_id_leaks(item, path=f"{path}[*]", under_id_key=under_id_key, top=False)
    elif under_id_key and _is_int(obj):
        found.append((path, obj))
    return found
