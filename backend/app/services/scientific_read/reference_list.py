"""The separate reference list a read returns under ``include_reference=true``.

A list route runs its own service twice when the switch is on: once for ``records`` (the scientific list, as without
the switch) and once more, here, with the population flipped to the reference-tier records. The second run uses its own
paging (``reference_offset`` / ``reference_limit`` / ``reference_cursor``) and its own count, hidden-by-default and
cursor holders, so it moves nothing in the first. Its items go to ``reference_records`` (or ``reference_entries`` on a
species or reaction listing), each the route's own item plus ``tier``, ``reported_as`` and ``evidence_basis``; its paging
goes to ``reference_pagination``. The two lists are never merged and never ranked together.

The facts on an item are read as stored: ``reported_as`` is the record's ``scientific_origin`` (the solve's ``kind``
for a network solve and for a network kinetics fit), ``evidence_basis`` the basis on its review row (its solve's for a
fit; ``none`` for a record with no review row).
"""

from __future__ import annotations

import dataclasses
import typing
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis
from app.db.models.network_pdep import NetworkKinetics, NetworkSolve
from app.db.models.record_review import RecordReview
from app.schemas.reads.scientific_common import ReferencePagination
from app.services.scientific_read import hidden_by_default, keyset, reference_tier
from app.services.scientific_read.profile import (
    current_read_profile,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.ref_guard import GATED_TYPES, SUBJECT_IDENTITY

_RECORDS_KEY = "reference_records"
_ENTRIES_KEY = "reference_entries"


@dataclass(frozen=True)
class ReferencePage:
    """The paging of the reference list, as the request stated it."""

    offset: int = 0
    limit: int = 50
    token: str | None = None

    def as_update(self) -> dict[str, Any]:
        """The fields of a route's request model that this paging replaces for the second run."""
        return {"offset": self.offset, "limit": self.limit, "cursor": self.token}


def _item_model(payload: BaseModel, key: str) -> type[BaseModel]:
    annotation = type(payload).model_fields[key].annotation
    for arg in typing.get_args(annotation):
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            return arg
        for inner in typing.get_args(arg):
            if isinstance(inner, type) and issubclass(inner, BaseModel):
                return inner
    raise TypeError(f"{type(payload).__name__}.{key} names no item model")


def _identity_of(item: BaseModel) -> tuple[str, ...] | None:
    for cls in type(item).__mro__:
        identity = SUBJECT_IDENTITY.get(cls.__name__)
        if identity is not None:
            return identity
    return None


def _ref_of(item: BaseModel) -> str | None:
    node: Any = item
    for key in _identity_of(item) or ():
        node = getattr(node, key, None)
    return node if isinstance(node, str) else None


class ReferenceFactsMissing(RuntimeError):
    """A reference item has no stored facts (origin, basis): the list fails rather than invent a label."""

    def __init__(self, where: str, ref: str | None) -> None:
        super().__init__(f"no stored origin or evidence basis for reference item {ref or '(no ref)'} at {where}")
        self.where = where
        self.ref = ref


def stored_fact(facts: dict[str, tuple[str, EvidenceBasis]], ref: str | None, where: str) -> tuple[str, EvidenceBasis]:
    """The stored ``(reported_as, evidence_basis)`` of ``ref``; raises when there is none."""
    fact = facts.get(ref) if ref else None
    if fact is None:
        raise ReferenceFactsMissing(where, ref)
    return fact


def reference_facts(session: Session, refs: list[str]) -> dict[str, tuple[str, EvidenceBasis]]:
    """``ref -> (reported_as, evidence_basis)`` of reference-tier product records, one statement per record type."""
    by_prefix: dict[str, list[str]] = {}
    for ref in set(refs):
        by_prefix.setdefault(ref.split("_", 1)[0], []).append(ref)
    out: dict[str, tuple[str, EvidenceBasis]] = {}
    for prefix, group in by_prefix.items():
        gated = GATED_TYPES.get(prefix)
        if gated is None:
            continue
        model = gated.model
        if model is NetworkKinetics:
            rows = session.execute(
                select(NetworkKinetics.public_ref, NetworkSolve.kind, NetworkSolve.id)
                .join(NetworkSolve, NetworkSolve.id == NetworkKinetics.solve_id)
                .where(NetworkKinetics.public_ref.in_(group))
            ).all()
            review_type = gated.parent_record_type
            origin = {ref: (kind, solve_id) for ref, kind, solve_id in rows}
        else:
            column = model.kind if model is NetworkSolve else model.scientific_origin
            rows = session.execute(select(model.public_ref, column, model.id).where(model.public_ref.in_(group))).all()
            review_type = gated.record_type
            origin = {ref: (kind, record_id) for ref, kind, record_id in rows}
        basis = dict(
            session.execute(
                select(RecordReview.record_id, RecordReview.evidence_basis).where(
                    RecordReview.record_type == review_type,
                    RecordReview.record_id.in_({record_id for _kind, record_id in origin.values()}),
                )
            ).all()
        )
        for ref, (kind, record_id) in origin.items():
            out[ref] = (getattr(kind, "value", str(kind)), basis.get(record_id) or EvidenceBasis.none)
    return out


def _convert(session: Session | None, items: list[BaseModel], model: type[BaseModel], *, entries: bool) -> list[BaseModel]:
    if entries:
        facts: dict[str, tuple[str, EvidenceBasis]] = {}
    else:
        if session is None:
            raise TypeError("a record listing needs a session to read reference facts")
        facts = reference_facts(session, [r for r in (_ref_of(i) for i in items) if r])
    out: list[BaseModel] = []
    for item in items:
        values = {name: getattr(item, name) for name in type(item).model_fields}
        extra: dict[str, Any] = {"tier": "reference"}
        if not entries:
            reported_as, basis = stored_fact(facts, _ref_of(item), f"{_RECORDS_KEY}[*] ({type(item).__name__})")
            extra.update(reported_as=reported_as, evidence_basis=basis)
        converted = model.model_construct(**values, **extra)
        private = getattr(item, "__pydantic_private__", None)
        if private:
            converted.__pydantic_private__ = dict(private)
        out.append(converted)
    return out


def reference_entry_items(items: list[BaseModel], model: type[BaseModel]) -> list[BaseModel]:
    """``items`` of an entry listing as ``model`` (the route's item plus ``tier``), for a route that builds its own list."""
    return _convert(None, items, model, entries=True)


@contextmanager
def reference_listing() -> Iterator[None]:
    """Build a list under the reference listing: the profile's listing flipped, with count, hidden and paging holders of its own.

    Everything the first list recorded (its count, its hidden-by-default block, its cursor) is untouched on exit.
    """
    profile = current_read_profile()
    profile_token = set_current_read_profile(dataclasses.replace(profile, listing="reference"))
    count_token = reference_tier.set_count_holder()
    hidden_token = hidden_by_default.set_holder()
    paging_token = keyset.set_paging_holder()
    try:
        yield
    finally:
        keyset.reset_paging_holder(paging_token)
        hidden_by_default.reset_holder(hidden_token)
        reference_tier.reset_count_holder(count_token)
        reset_current_read_profile(profile_token)


def attach_reference_list(
    payload: Any,
    session: Session,
    page: ReferencePage,
    rerun: Callable[[ReferencePage], Any],
) -> Any:
    """With ``include_reference=true``, add the reference list to ``payload``; otherwise return it untouched.

    ``rerun(page)`` runs the route's own service again with ``page`` in place of the request's paging. It is called with
    the profile's listing set to ``reference`` and its own holders, all restored before this returns.
    """
    profile = current_read_profile()
    if not profile.include_reference or not reference_tier.wall_active():
        return payload
    key = _ENTRIES_KEY if _ENTRIES_KEY in type(payload).model_fields else _RECORDS_KEY
    entries = key == _ENTRIES_KEY
    profile_token = set_current_read_profile(dataclasses.replace(profile, listing="reference"))
    count_token = reference_tier.set_count_holder()
    hidden_token = hidden_by_default.set_holder()
    paging_token = keyset.set_paging_holder()
    try:
        second = rerun(page)
        resumed = keyset._HOLDER.get().resume is not None
    finally:
        keyset.reset_paging_holder(paging_token)
        hidden_by_default.reset_holder(hidden_token)
        reference_tier.reset_count_holder(count_token)
        reset_current_read_profile(profile_token)
    model = _item_model(payload, key)
    setattr(payload, key, _convert(session, list(second.records), model, entries=entries))
    paging = second.pagination
    payload.reference_pagination = ReferencePagination(
        offset=paging.offset,
        limit=paging.limit,
        returned=paging.returned,
        total=paging.total,
        mode="cursor" if resumed else paging.mode,
        next_cursor=getattr(second, "next_cursor", None),
    )
    return payload


__all__ = [
    "ReferenceFactsMissing",
    "ReferencePage",
    "attach_reference_list",
    "reference_entry_items",
    "reference_facts",
    "reference_listing",
    "stored_fact",
]
