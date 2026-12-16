"""A mechanism export's thermo, ordered by a stored ordering the request named.

A mechanism format holds one thermo record per species, and the exporter never picks one on its own. A request may name
a stored ordering instead (``ordering``); for each species that still has several thermo candidates and whose candidates
the request did not name, the candidates are narrowed and then ordered:

* a candidate the target format cannot write is dropped, by the check the writer itself applies when it writes a species
  (``writable_reasons``), so the ordering never ranks a record the file could not hold;
* a candidate that the thermo selection endpoint's record-level eligibility defaults exclude is dropped, by the same
  code (a hard-failed evidence evaluation, a confirmed finding about a source calculation);
* what remains is ordered with the selection endpoint's normalisation and engine
  (:func:`app.services.thermo_selection.order_candidates`).

The selection endpoint's H298-specific rules (can the record answer H298 for a target, the declared target and phase
read as that question) are not applied: the export writes a whole polynomial record, not the H298 scalar. The review
floor and the mechanism filters have already been applied to the candidates the export holds.
"""

from __future__ import annotations

from collections.abc import Callable, Collection

from sqlalchemy.orm import Session

from app.services.scientific_read.export import ExportRecordSet, SelectedThermo, ThermoOrderingDecision
from app.services.selection_kernel import OrderingSpec
from app.services.thermo_selection import order_candidates

#: The reason code of a candidate the target format cannot write.
NOT_WRITABLE = "not_writable_by_format"


def decide_unnamed_thermo(
    session: Session,
    record_set: ExportRecordSet,
    ordering: OrderingSpec,
    thermo_refs: Collection[str],
    *,
    writable_reasons: Callable[[SelectedThermo], list[str]],
) -> dict[str, ThermoOrderingDecision]:
    """The decision ``ordering`` reaches for each species that has several thermo candidates and names none of them.

    Keyed by the species entry's public ref. A species with one candidate has nothing to decide, a species with a
    candidate in ``thermo_refs`` is decided by the request, and a species none of whose candidates the file can write
    or the selection endpoint's record-level defaults admit has no decision (it is refused or gapped exactly as without
    an ordering).

    :param writable_reasons: The reasons the target format cannot write a selected thermo; empty when it can. It is the
        check the writer applies, not a second definition.
    """
    named = set(thermo_refs)
    decisions: dict[str, ThermoOrderingDecision] = {}
    for sr in record_set.species_records:
        if len(sr.thermos) < 2 or any(t.thermo.public_ref in named for t in sr.thermos):
            continue
        not_ranked: list[dict] = []
        writable = []
        for t in sr.thermos:
            reasons = writable_reasons(t)
            if reasons:
                not_ranked.append({"thermo_ref": t.thermo.public_ref, "reasons": [NOT_WRITABLE]})
            else:
                writable.append(t)
        if not writable:
            continue
        status = {t.thermo.id: t.review_status for t in writable}
        ordered = order_candidates(session, list(status), status, ordering=ordering)
        if ordered.decision.selected_ref is None and not ordered.decision.fronts:
            continue
        not_ranked.extend({"thermo_ref": ref, "reasons": list(names)} for ref, names in ordered.excluded.items())
        decisions[sr.species_entry.public_ref] = ThermoOrderingDecision(ordered.decision, not_ranked)
    return decisions


__all__ = ["NOT_WRITABLE", "decide_unnamed_thermo"]
