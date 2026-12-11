"""The reference-tier switch, shared by every tool over a scientific route.

A reference-tier record is a product record that is not backed by calculations with output files. The backend leaves
it out of every read and counts what it left out; ``include_reference=true`` lists it under a key of its own
(``reference_records``, ``reference_entries`` or, on a by-ref read, ``reference_record``), never inside the main list.

This module is the one place the tools meet that wall:

- :func:`extend_catalogue` gives each tool the ``include_reference`` input and a sentence in its description;
- :func:`take_switch` pulls the argument out before a tool validates its own fields;
- :class:`SwitchedClient` sends the switch on the query string of whatever request the tool makes;
- :func:`annotate` adds ``reference_tier_note``, one sentence that states the count the server returned.

Nothing here moves, merges or filters a record.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..errors import invalid_input
from ..http_client import TCKDBHttpClient

SWITCH = "include_reference"
NOTE_KEY = "reference_tier_note"

#: Tools with no scientific route, so no switch.
NO_SWITCH_TOOLS = frozenset({"tckdb_health"})

#: Tools over a selection or an export of one. The server accepts the switch there and ignores it.
_SELECTING_PREFIXES = ("tckdb_select_", "tckdb_export_selected_")

_LISTING_SENTENCE = (
    " Reference-tier records (not backed by calculations with output files) are left out and counted in "
    f"{NOTE_KEY}; pass {SWITCH}=true to list them under reference_records, reference_entries or reference_record, "
    "apart from the main records."
)
_SELECTING_SENTENCE = (
    " A selection never considers a reference-tier record: "
    f"{SWITCH} has no effect, and {NOTE_KEY} counts the ones left out."
)
_LISTING_PROPERTY = {
    "type": "boolean",
    "default": False,
    "description": (
        "Also list the matching reference-tier records (not backed by calculations with output files). They come "
        "under reference_records, reference_entries or reference_record, never inside the main records. A by-ref "
        "read of a reference-tier record is refused with record_is_reference_tier unless this is true."
    ),
}
_SELECTING_PROPERTY = {
    "type": "boolean",
    "default": False,
    "description": (
        "No effect on a selection: it never considers a reference-tier record. The result's reference_tier "
        "counts the reference-tier records left out."
    ),
}


def is_selecting(tool_name: str) -> bool:
    """Whether the tool selects (or exports a selection), where the switch changes nothing."""
    return tool_name.startswith(_SELECTING_PREFIXES)


def extend_catalogue(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tool catalogue with ``include_reference`` added to every tool that reads a scientific route."""
    extended: list[dict[str, Any]] = []
    for entry in entries:
        if entry["name"] in NO_SWITCH_TOOLS:
            extended.append(entry)
            continue
        selecting = is_selecting(entry["name"])
        schema = dict(entry["inputSchema"])
        schema["properties"] = {
            **schema.get("properties", {}),
            SWITCH: dict(_SELECTING_PROPERTY if selecting else _LISTING_PROPERTY),
        }
        extended.append(
            {
                **entry,
                "description": entry["description"] + (_SELECTING_SENTENCE if selecting else _LISTING_SENTENCE),
                "inputSchema": schema,
            }
        )
    return extended


def take_switch(tool_name: str, arguments: dict[str, Any] | None) -> tuple[dict[str, Any] | None, bool | None]:
    """Split the switch out of a tool call: ``(arguments without it, its value or None when not given)``."""
    if tool_name in NO_SWITCH_TOOLS or not arguments or SWITCH not in arguments:
        return arguments, None
    value = arguments[SWITCH]
    if not isinstance(value, bool):
        raise invalid_input(f"{SWITCH} must be a boolean; got {value!r}")
    return {k: v for k, v in arguments.items() if k != SWITCH}, value


class SwitchedClient:
    """A client whose GET and POST requests carry ``include_reference`` on the query string.

    The switch is a read-contract knob, not a search field, so it never goes in a request body.
    """

    def __init__(self, client: TCKDBHttpClient, switch: bool) -> None:
        self._client = client
        self._switch = switch

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def get(self, url: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get(url, params={**(params or {}), SWITCH: self._switch})

    def post_json(self, url: str, body: Mapping[str, Any], *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.post_json(url, body, params={**(params or {}), SWITCH: self._switch})


def _noun(counted: object, n: int) -> str:
    entries = counted == "entries"
    return ("entry" if n == 1 else "entries") if entries else ("record" if n == 1 else "records")


def _listed(result: Mapping[str, Any]) -> str | None:
    for key, singular, plural in (
        ("reference_records", "record", "records"),
        ("reference_entries", "entry", "entries"),
    ):
        items = result.get(key)
        if isinstance(items, list) and items:
            paging = result.get("reference_pagination")
            total = paging.get("total") if isinstance(paging, Mapping) else None
            if isinstance(total, int) and total > len(items):
                return f"{len(items)} of {total} reference {plural} listed under {key}, apart from records"
            noun = singular if len(items) == 1 else plural
            return f"{len(items)} reference {noun} listed under {key}, apart from records"
    if result.get("reference_record"):
        return "this is a reference-tier record, listed under reference_record and not under record"
    return None


def _left_out(result: Mapping[str, Any]) -> str | None:
    request = result.get("request")
    tier = request.get("reference_tier") if isinstance(request, Mapping) else None
    if tier is None:
        tier = result.get("reference_tier")
    if not isinstance(tier, Mapping):
        return None
    not_shown = tier.get("not_shown")
    if not isinstance(not_shown, int) or isinstance(not_shown, bool) or not_shown <= 0:
        return None
    count = f"{not_shown} reference {_noun(tier.get('counted'), not_shown)} not shown"
    if tier.get(SWITCH) == "not_applicable":
        return f"{count}; a selection never considers them, so {SWITCH} does not list them"
    return f"{count}; pass {SWITCH} to list them"


def reference_note(result: Mapping[str, Any]) -> str | None:
    """The sentence that says what the read left out or listed, or ``None`` when it counted none."""
    return _listed(result) or _left_out(result)


def annotate(result: Any) -> Any:
    """``result`` with ``reference_tier_note`` added, never replacing a field the server sent."""
    if not isinstance(result, dict) or NOTE_KEY in result:
        return result
    note = reference_note(result)
    return result if note is None else {**result, NOTE_KEY: note}


__all__ = [
    "NOTE_KEY",
    "NO_SWITCH_TOOLS",
    "SWITCH",
    "SwitchedClient",
    "annotate",
    "extend_catalogue",
    "is_selecting",
    "reference_note",
    "take_switch",
]
