"""A mechanism export's thermo, ordered by a stored ordering the request named.

A mechanism format holds one thermo record per species, and the exporter never picks one on its own. A request may name
a stored ordering instead (``ordering``); for each species that still has several thermo candidates and whose candidates
the request did not name, those candidates are ordered by the ordering the thermo selection endpoint applies, with the
same normalisation and the same engine (:func:`app.services.thermo_selection.order_candidates`). Only thermo is ordered:
kinetics and transport are named or refused as before.

The candidates ranked here are the ones the export holds: the review floor and the mechanism filters have already been
applied, and the selection endpoint's own eligibility defaults (hard-failed evidence, confirmed findings, H298
applicability) are not.
"""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy.orm import Session

from app.services.scientific_read.export import ExportRecordSet
from app.services.selection_kernel import OrderingSpec
from app.services.thermo_selection import order_candidates
from app.services.thermo_selection.models import Decision


def decide_unnamed_thermo(
    session: Session,
    record_set: ExportRecordSet,
    ordering: OrderingSpec,
    thermo_refs: Collection[str],
) -> dict[str, Decision]:
    """The decision ``ordering`` reaches for each species that has several thermo candidates and names none of them.

    Keyed by the species entry's public ref. A species with one candidate has nothing to decide, and a species with a
    candidate in ``thermo_refs`` is decided by the request.
    """
    named = set(thermo_refs)
    decisions: dict[str, Decision] = {}
    for sr in record_set.species_records:
        if len(sr.thermos) < 2 or any(t.thermo.public_ref in named for t in sr.thermos):
            continue
        status = {t.thermo.id: t.review_status for t in sr.thermos}
        decisions[sr.species_entry.public_ref] = order_candidates(session, list(status), status, ordering=ordering)
    return decisions


__all__ = ["decide_unnamed_thermo"]
