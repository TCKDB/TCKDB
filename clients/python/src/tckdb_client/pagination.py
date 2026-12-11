"""Safe lazy pagination for scientific search envelopes.

Two traversals live here. :func:`iter_keyset_records` follows the server's
``next_cursor``; every ``iter_*`` helper on the client uses it, because offset
paging over a corpus that is still being written to can skip or duplicate rows
-- a dataset built that way is not reproducible, and nothing in the response
would tell the caller it happened. :func:`iter_paginated_records` walks offsets
(random access, deterministic only for a static corpus); it is the fallback for
a caller who pins a starting ``offset``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any, TypeVar, cast

from tckdb_client.errors import TCKDBPaginationError
from tckdb_client.scientific_types import ScientificSearchResponse

RecordT = TypeVar("RecordT")
_DEFAULT_LIMIT = 50


def _integer_field(pagination: Mapping[str, object], name: str) -> int:
    value = pagination.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TCKDBPaginationError(
            f"Malformed pagination: {name!r} must be an integer."
        )
    return value


def _initial_value(value: object, *, name: str, default: int, minimum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise TCKDBPaginationError(
            f"Invalid iterator {name}: expected an integer >= {minimum}."
        )
    return value


def iter_paginated_records(
    fetch_page: Callable[..., ScientificSearchResponse[RecordT]],
    parameters: Mapping[str, Any],
) -> Iterator[RecordT]:
    """Yield records while following the server's pagination metadata.

    The supplied filter/include arguments are copied unchanged. Only
    ``offset`` and ``limit`` advance. Malformed, inconsistent, or
    non-advancing pages raise :class:`TCKDBPaginationError` instead of
    silently dropping records or looping forever.
    """

    stable_parameters = dict(parameters)
    requested_offset = _initial_value(
        stable_parameters.pop("offset", None),
        name="offset",
        default=0,
        minimum=0,
    )
    requested_limit = _initial_value(
        stable_parameters.pop("limit", None),
        name="limit",
        default=_DEFAULT_LIMIT,
        minimum=1,
    )
    expected_total: int | None = None

    while True:
        page = fetch_page(
            **stable_parameters,
            offset=requested_offset,
            limit=requested_limit,
        )
        if not isinstance(page, Mapping):
            raise TCKDBPaginationError("Malformed page: response must be an object.")

        records = page.get("records")
        pagination = page.get("pagination")
        if not isinstance(records, list):
            raise TCKDBPaginationError("Malformed page: 'records' must be a list.")
        if not isinstance(pagination, Mapping):
            raise TCKDBPaginationError(
                "Malformed page: 'pagination' must be an object."
            )

        page_offset = _integer_field(pagination, "offset")
        page_limit = _integer_field(pagination, "limit")
        returned = _integer_field(pagination, "returned")
        total = _integer_field(pagination, "total")
        if page_offset < 0 or page_limit < 1 or returned < 0 or total < 0:
            raise TCKDBPaginationError(
                "Malformed pagination: offset/returned/total must be non-negative "
                "and limit must be positive."
            )
        if page_offset != requested_offset:
            raise TCKDBPaginationError(
                "Malformed pagination: server offset does not match the requested offset."
            )
        if returned != len(records):
            raise TCKDBPaginationError(
                "Malformed pagination: returned does not match len(records)."
            )
        if returned > page_limit:
            raise TCKDBPaginationError(
                "Malformed pagination: returned exceeds the server page limit."
            )
        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise TCKDBPaginationError(
                "Pagination total changed while iterating; restart the query."
            )
        if returned == 0 and page_offset >= total:
            return
        if page_offset + returned > total:
            raise TCKDBPaginationError(
                "Malformed pagination: page extends beyond the reported total."
            )

        yield from cast(list[RecordT], records)

        next_offset = page_offset + returned
        if next_offset >= total:
            return
        if returned == 0 or next_offset <= requested_offset:
            raise TCKDBPaginationError(
                "Pagination did not advance before reaching the reported total."
            )
        requested_offset = next_offset


def _keyset_page_records(page: object) -> list[Any]:
    """Validate one keyset page and return its records."""

    if not isinstance(page, Mapping):
        raise TCKDBPaginationError("Malformed page: response must be an object.")
    records = page.get("records")
    pagination = page.get("pagination")
    if not isinstance(records, list):
        raise TCKDBPaginationError("Malformed page: 'records' must be a list.")
    if not isinstance(pagination, Mapping):
        raise TCKDBPaginationError("Malformed page: 'pagination' must be an object.")
    page_limit = _integer_field(pagination, "limit")
    returned = _integer_field(pagination, "returned")
    if page_limit < 1 or returned < 0:
        raise TCKDBPaginationError(
            "Malformed pagination: returned must be non-negative and limit "
            "must be positive."
        )
    if returned != len(records):
        raise TCKDBPaginationError(
            "Malformed pagination: returned does not match len(records)."
        )
    if returned > page_limit:
        raise TCKDBPaginationError(
            "Malformed pagination: returned exceeds the server page limit."
        )
    return records


def iter_keyset_records(
    fetch_page: Callable[..., Mapping[str, Any]],
    parameters: Mapping[str, Any],
) -> Iterator[RecordT]:
    """Yield records by following the server's ``next_cursor``.

    Two situations fall back to :func:`iter_paginated_records`, because a
    cursor cannot express either of them:

    * the caller pinned a starting ``offset`` — keyset traversal has no
      notion of "start at row 100";
    * the server does not publish ``next_cursor`` at all, i.e. it predates
      the keyset contract. Truncating to one page there would silently hand
      back a fraction of the result set.

    Everything else is a protocol violation and raises
    :class:`TCKDBPaginationError` rather than looping forever or returning
    a set the caller cannot tell is incomplete.
    """

    stable_parameters = dict(parameters)
    cursor = stable_parameters.pop("cursor", None)
    if cursor is not None and not isinstance(cursor, str):
        raise TCKDBPaginationError("Invalid iterator cursor: expected a string.")

    offset = stable_parameters.get("offset")
    if offset is not None and offset != 0:
        yield from iter_paginated_records(fetch_page, stable_parameters)
        return
    stable_parameters.pop("offset", None)

    seen_cursors: set[str] = set()
    first_page = True
    while True:
        page = fetch_page(**stable_parameters, cursor=cursor)
        records = _keyset_page_records(page)

        if "next_cursor" not in page:
            if first_page:
                # A pre-keyset server. Restart from offset zero rather than
                # yield this probe page twice.
                yield from iter_paginated_records(fetch_page, stable_parameters)
                return
            raise TCKDBPaginationError(
                "Malformed page: a keyset traversal received a page with no "
                "'next_cursor'; the result set may be truncated."
            )
        first_page = False

        next_cursor = page.get("next_cursor")
        if next_cursor is not None and not isinstance(next_cursor, str):
            raise TCKDBPaginationError(
                "Malformed page: 'next_cursor' must be a string or null."
            )
        if next_cursor is not None and not records:
            raise TCKDBPaginationError(
                "Pagination did not advance: the server returned an empty page "
                "with a next_cursor."
            )

        yield from cast(list[RecordT], records)

        if next_cursor is None:
            return
        if next_cursor in seen_cursors:
            raise TCKDBPaginationError(
                "Pagination looped: the server repeated a cursor it had "
                "already issued."
            )
        seen_cursors.add(next_cursor)
        cursor = next_cursor


_REFERENCE_LIST_KEYS = ("reference_records", "reference_entries")


def _reference_page(page: object) -> tuple[list[Any], str | None]:
    """Validate one page of a reference list and return its items and the cursor of the next page."""

    if not isinstance(page, Mapping):
        raise TCKDBPaginationError("Malformed page: response must be an object.")
    key = next((k for k in _REFERENCE_LIST_KEYS if isinstance(page.get(k), list)), None)
    if key is None:
        raise TCKDBPaginationError(
            "Malformed page: no 'reference_records' or 'reference_entries' list; the server may predate the "
            "reference-tier switch."
        )
    items: list[Any] = page[key]
    paging = page.get("reference_pagination")
    if not isinstance(paging, Mapping):
        raise TCKDBPaginationError("Malformed page: 'reference_pagination' must be an object.")
    if _integer_field(paging, "returned") != len(items):
        raise TCKDBPaginationError("Malformed pagination: returned does not match the reference list.")
    if "next_cursor" not in paging:
        raise TCKDBPaginationError(
            "Malformed page: 'reference_pagination' has no 'next_cursor'; the reference list may be truncated."
        )
    next_cursor = paging["next_cursor"]
    if next_cursor is not None and not isinstance(next_cursor, str):
        raise TCKDBPaginationError("Malformed page: 'next_cursor' must be a string or null.")
    if next_cursor is not None and not items:
        raise TCKDBPaginationError(
            "Pagination did not advance: the server returned an empty reference page with a next_cursor."
        )
    return items, next_cursor


def iter_reference_records(
    fetch_page: Callable[..., Mapping[str, Any]],
    parameters: Mapping[str, Any],
) -> Iterator[RecordT]:
    """Yield the reference-tier records of a search by following ``reference_pagination.next_cursor``.

    The reference list pages on its own parameters, so the main list's filters and paging are passed through
    unchanged and only ``reference_cursor`` advances. A caller-supplied ``reference_offset`` starts the walk
    part-way (the first page only: a cursor encodes the position from then on) and ``reference_cursor`` resumes one.
    A server that sends no reference list, no paging block, a repeated cursor or an empty page that promises more
    raises :class:`TCKDBPaginationError` rather than looping or returning a set the caller cannot tell is incomplete.
    """

    stable_parameters = dict(parameters)
    cursor = stable_parameters.pop("reference_cursor", None)
    if cursor is not None and not isinstance(cursor, str):
        raise TCKDBPaginationError("Invalid iterator reference_cursor: expected a string.")
    start = stable_parameters.pop("reference_offset", None)
    stable_parameters["include_reference"] = True

    seen_cursors: set[str] = set() if cursor is None else {cursor}
    while True:
        position: dict[str, Any] = {"reference_cursor": cursor} if cursor is not None else {}
        if cursor is None and start:
            position["reference_offset"] = start
        items, next_cursor = _reference_page(fetch_page(**stable_parameters, **position))
        yield from cast(list[RecordT], items)

        if next_cursor is None:
            return
        if next_cursor in seen_cursors:
            raise TCKDBPaginationError("Pagination looped: the server repeated a cursor it had already issued.")
        seen_cursors.add(next_cursor)
        cursor = next_cursor


__all__ = ["iter_keyset_records", "iter_paginated_records", "iter_reference_records"]
