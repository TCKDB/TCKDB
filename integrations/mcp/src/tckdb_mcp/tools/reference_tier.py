"""The reference-tier switch, shared by every tool over a scientific route.

A reference-tier record is a product record that is not backed by calculations with output files. The backend leaves
it out of every read and counts what it left out; ``include_reference=true`` lists it under a key of its own
(``reference_records``, ``reference_entries`` or, on a by-ref read, ``reference_record``), never inside the main list.

This module is the one place the tools meet that wall:

- :func:`extend_catalogue` gives each tool the ``include_reference`` input, the paging inputs of the reference list
  where the route has one, and a sentence in its description;
- :func:`take_inputs` pulls those arguments out before a tool validates its own fields;
- :class:`SwitchedClient` sends them on the query string of whatever request the tool makes;
- :func:`annotate` adds ``reference_tier_note``, one sentence that states the count the server returned.

Nothing here moves, merges or filters a record.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..errors import invalid_input
from ..http_client import TCKDBHttpClient

SWITCH = "include_reference"
NOTE_KEY = "reference_tier_note"

#: Tools with no scientific route, so no switch.
NO_SWITCH_TOOLS = frozenset({"tckdb_health"})

#: Tools over a selection or an export of one. The server accepts the switch there and ignores it.
_SELECTING_PREFIXES = ("tckdb_select_", "tckdb_export_selected_")

#: Tools over a route that accepts the switch and counts what it leaves out but lists nothing, each with the tools whose
#: routes list what it counts.
COUNT_ONLY_TOOLS: Mapping[str, tuple[str, ...]] = {
    "tckdb_network_search": ("tckdb_network_solve_search", "tckdb_network_kinetics_search"),
    "tckdb_network_detail": ("tckdb_network_solve_search", "tckdb_network_kinetics_search"),
    "tckdb_transition_state_search": ("tckdb_statmech_search", "tckdb_search_kinetics"),
    "tckdb_get_reaction_entry_full": ("tckdb_get_reaction_entry_kinetics",),
}

#: Tools over a route whose reference list is paged on ``reference_offset``, ``reference_limit`` and
#: ``reference_cursor``.
PAGED_TOOLS = frozenset(
    {
        "tckdb_get_reaction_entry_kinetics",
        "tckdb_get_species_entry_thermo",
        "tckdb_literature_records",
        "tckdb_network_kinetics_search",
        "tckdb_network_solve_search",
        "tckdb_search_kinetics",
        "tckdb_search_reactions",
        "tckdb_search_species",
        "tckdb_search_thermo",
        "tckdb_species_structure_search",
        "tckdb_statmech_search",
        "tckdb_transport_search",
    }
)
PAGING = ("reference_offset", "reference_limit", "reference_cursor")
_MAX_LIMIT = 200
_MAX_CURSOR_LENGTH = 4096

_LISTING_SENTENCE = (
    " Reference-tier records (not backed by calculations with output files) are left out and counted in "
    f"{NOTE_KEY}; pass {SWITCH}=true to list them under reference_records, reference_entries or reference_record, "
    "apart from the main records."
)
_SELECTING_SENTENCE = (
    " A selection never considers a reference-tier record: "
    f"{SWITCH} has no effect, and {NOTE_KEY} counts the ones left out."
)
_COUNT_ONLY_SENTENCE = (
    f" Reference-tier records (not backed by calculations with output files) are counted in {NOTE_KEY}; this route "
    f"does not list them, so {SWITCH} changes nothing here. "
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
_COUNT_ONLY_PROPERTY = {
    "type": "boolean",
    "default": False,
    "description": (
        "No effect on this route: it counts reference-tier records and never lists them. The reference_tier_note "
        "names the tools that do."
    ),
}
_PAGING_PROPERTIES = {
    "reference_offset": {
        "type": "integer",
        "minimum": 0,
        "description": "Offset of the reference list; needs include_reference=true. Not with reference_cursor.",
    },
    "reference_limit": {
        "type": "integer",
        "minimum": 1,
        "maximum": _MAX_LIMIT,
        "description": "Page size of the reference list (default 50); needs include_reference=true.",
    },
    "reference_cursor": {
        "type": "string",
        "minLength": 1,
        "maxLength": _MAX_CURSOR_LENGTH,
        "description": "reference_pagination.next_cursor of the previous page; needs include_reference=true.",
    },
}


def is_selecting(tool_name: str) -> bool:
    """Whether the tool selects (or exports a selection), where the switch changes nothing."""
    return tool_name.startswith(_SELECTING_PREFIXES)


def _listing_tools(tool_name: str) -> str:
    return " and ".join(COUNT_ONLY_TOOLS[tool_name])


def extend_catalogue(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tool catalogue with ``include_reference`` added to every tool that reads a scientific route."""
    extended: list[dict[str, Any]] = []
    for entry in entries:
        name = entry["name"]
        if name in NO_SWITCH_TOOLS:
            extended.append(entry)
            continue
        if is_selecting(name):
            sentence, prop = _SELECTING_SENTENCE, _SELECTING_PROPERTY
        elif name in COUNT_ONLY_TOOLS:
            sentence, prop = f"{_COUNT_ONLY_SENTENCE}{_listing_tools(name)} list them.", _COUNT_ONLY_PROPERTY
        else:
            sentence, prop = _LISTING_SENTENCE, _LISTING_PROPERTY
        added = {SWITCH: dict(prop)}
        if name in PAGED_TOOLS:
            added.update({key: dict(value) for key, value in _PAGING_PROPERTIES.items()})
        schema = dict(entry["inputSchema"])
        schema["properties"] = {**schema.get("properties", {}), **added}
        extended.append({**entry, "description": entry["description"] + sentence, "inputSchema": schema})
    return extended


def _integer(name: str, value: Any, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or (maximum and value > maximum):
        bound = f"an integer >= {minimum}" if maximum is None else f"an integer from {minimum} to {maximum}"
        raise invalid_input(f"{name} must be {bound}; got {value!r}")
    return value


def take_inputs(tool_name: str, arguments: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Split the switch and the reference paging out of a tool call.

    Returns ``(arguments without them, the query parameters to send)``: only the ones the agent gave. A paging input
    on a tool whose route has no reference list is left in the arguments, where the tool refuses it as unknown.
    """
    if tool_name in NO_SWITCH_TOOLS or not arguments:
        return arguments, {}
    names = {SWITCH, *(PAGING if tool_name in PAGED_TOOLS else ())}
    query: dict[str, Any] = {}
    if SWITCH in arguments:
        if not isinstance(arguments[SWITCH], bool):
            raise invalid_input(f"{SWITCH} must be a boolean; got {arguments[SWITCH]!r}")
        query[SWITCH] = arguments[SWITCH]
    if "reference_offset" in names and "reference_offset" in arguments:
        query["reference_offset"] = _integer("reference_offset", arguments["reference_offset"], minimum=0)
    if "reference_limit" in names and "reference_limit" in arguments:
        query["reference_limit"] = _integer(
            "reference_limit", arguments["reference_limit"], minimum=1, maximum=_MAX_LIMIT
        )
    if "reference_cursor" in names and "reference_cursor" in arguments:
        cursor = arguments["reference_cursor"]
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= _MAX_CURSOR_LENGTH:
            raise invalid_input(f"reference_cursor must be a string of 1 to {_MAX_CURSOR_LENGTH} characters")
        query["reference_cursor"] = cursor
    return {k: v for k, v in arguments.items() if k not in names}, query


class SwitchedClient:
    """A client whose GET and POST requests carry the reference-tier switch and paging on the query string.

    They are read-contract knobs, not search fields, so they never go in a request body.
    """

    def __init__(self, client: TCKDBHttpClient, query: Mapping[str, Any]) -> None:
        self._client = client
        self._query = dict(query)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def get(self, url: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get(url, params={**(params or {}), **self._query})

    def post_json(self, url: str, body: Mapping[str, Any], *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.post_json(url, body, params={**(params or {}), **self._query})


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
                return (
                    f"{len(items)} of {total} reference {plural} listed under {key}, apart from records; "
                    "pass reference_pagination.next_cursor back as reference_cursor for the next page"
                )
            noun = singular if len(items) == 1 else plural
            return f"{len(items)} reference {noun} listed under {key}, apart from records"
    if result.get("reference_record"):
        return "this is a reference-tier record, listed under reference_record and not under record"
    return None


def _count_block(result: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The result's own ``reference_tier`` block (a selection or export), else the request echo's (a read)."""
    own = result.get("reference_tier")
    if isinstance(own, Mapping):
        return own
    request = result.get("request")
    echoed = request.get("reference_tier") if isinstance(request, Mapping) else None
    return echoed if isinstance(echoed, Mapping) else None


def _left_out(result: Mapping[str, Any], tool_name: str) -> str | None:
    tier = _count_block(result)
    if tier is None:
        return None
    not_shown = tier.get("not_shown")
    if not isinstance(not_shown, int) or isinstance(not_shown, bool) or not_shown <= 0:
        return None
    noun = _noun(tier.get("counted"), not_shown)
    if tool_name in COUNT_ONLY_TOOLS:
        verb = "exists" if not_shown == 1 else "exist"
        listing = _listing_tools(tool_name)
        return f"{not_shown} reference {noun} {verb} and this route does not list them; {listing} list them"
    count = f"{not_shown} reference {noun} not shown"
    if tier.get(SWITCH) == "not_applicable":
        return f"{count}; a selection never considers them, so {SWITCH} does not list them"
    return f"{count}; pass {SWITCH} to list them"


def reference_note(result: Mapping[str, Any], tool_name: str = "") -> str | None:
    """The sentence that says what the read left out or listed, or ``None`` when it counted none."""
    return _listed(result) or _left_out(result, tool_name)


def annotate(result: Any, tool_name: str = "") -> Any:
    """``result`` with ``reference_tier_note`` added, never replacing a field the server sent."""
    if not isinstance(result, dict) or NOTE_KEY in result:
        return result
    note = reference_note(result, tool_name)
    return result if note is None else {**result, NOTE_KEY: note}


__all__ = [
    "COUNT_ONLY_TOOLS",
    "NOTE_KEY",
    "NO_SWITCH_TOOLS",
    "PAGED_TOOLS",
    "PAGING",
    "SWITCH",
    "SwitchedClient",
    "annotate",
    "extend_catalogue",
    "is_selecting",
    "reference_note",
    "take_inputs",
]
