"""A subject with scientific and reference-tier records under each of the four product selections.

``build_case(kind, session, scientific=1, reference=1)`` builds the records through each selection's own test world and
returns a :class:`SelectionCase`: where to post, the request body, and every ref that names each record. The stored
basis of every record is checked before the case is returned, so a world that did not make a record the tier it claims
fails here and not as a vacuous pass.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.db.models.common import EvidenceBasis, NetworkSolveKind, SubmissionRecordType
from app.db.models.common import RecordReviewStatus as S
from app.db.models.record_review import RecordReview
from app.db.models.statmech_declaration import StatmechModelDeclaration
from app.services.evidence_basis import SCIENTIFIC_RECORD_BASES
from tests.services.kinetics_selection.test_service import declared, determination
from tests.services.network_selection._protocol import protocol as network_protocol
from tests.services.network_selection._world import add_solve, build_world, fit_spec
from tests.services.scientific_read._factories import make_statmech, set_review
from tests.services.statmech_selection.test_request import THERMAL, make
from tests.services.statmech_selection.test_service import build as build_statmech_scene
from tests.services.thermo_selection._support import make_thermo, protocol, species_entry_for

KINDS = ("thermo", "kinetics", "statmech", "network")
BASE = "/api/v1/scientific"


@dataclass
class SelectionCase:
    kind: str
    url: str
    body: dict[str, Any]
    #: Every ref that names a scientific record (the record itself, and what is selected through it), one set per record.
    scientific: list[set[str]] = field(default_factory=list)
    reference: list[set[str]] = field(default_factory=list)
    #: The records themselves (ORM rows), for a test that changes them.
    scientific_rows: list[Any] = field(default_factory=list)
    reference_rows: list[Any] = field(default_factory=list)
    #: Parents the subject hangs off that a curated read shows only when approved: ``(record type, row)``.
    parents: list[tuple[SubmissionRecordType, Any]] = field(default_factory=list)

    def approve_parents(self, session) -> None:
        for record_type, row in self.parents:
            set_review(session, record_type=record_type, record_id=row.id, status=S.approved)

    @property
    def scientific_refs(self) -> set[str]:
        return set().union(*self.scientific) if self.scientific else set()

    @property
    def reference_refs(self) -> set[str]:
        return set().union(*self.reference) if self.reference else set()

    def post(self, client, *, manifest: bool = False, **params):
        return client.post(self.url + ("/manifest" if manifest else ""), json=copy.deepcopy(self.body), params=params or None)


def stored_basis(session, record_type: SubmissionRecordType, record_id: int) -> EvidenceBasis | None:
    return session.scalar(
        select(RecordReview.evidence_basis).where(
            RecordReview.record_type == record_type, RecordReview.record_id == record_id
        )
    )


def demote(session, record_type: SubmissionRecordType, record_id: int) -> None:
    """Store the record as a deposit with no calculations behind it (a not-reviewed record cannot be approved)."""
    row = session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )
    row.status = S.not_reviewed
    row.evidence_basis = EvidenceBasis.none
    session.flush()


def _check(session, record_type: SubmissionRecordType, scientific: list, reference: list) -> None:
    for row in scientific:
        assert stored_basis(session, record_type, row.id) in SCIENTIFIC_RECORD_BASES
    for row in reference:
        assert stored_basis(session, record_type, row.id) not in SCIENTIFIC_RECORD_BASES


def _thermo(session, *, scientific: int, reference: int) -> SelectionCase:
    entry = species_entry_for(session, "Methane")
    sci = [make_thermo(session, entry, proto=protocol("g4"), age_days=10 + i, status=S.approved) for i in range(scientific)]
    ref = [make_thermo(session, entry, proto=protocol("g3"), age_days=1 + i, status=S.not_reviewed) for i in range(reference)]
    for row in ref:
        demote(session, SubmissionRecordType.thermo, row.id)
    _check(session, SubmissionRecordType.thermo, sci, ref)
    return SelectionCase(
        "thermo",
        f"{BASE}/species-entries/{entry.public_ref}/thermo/select",
        {"target": {"kind": "equilibrium_ensemble"}},
        [{t.public_ref} for t in sci],
        [{t.public_ref} for t in ref],
        sci,
        ref,
    )


def _kinetics(session, world, *, scientific: int, reference: int) -> SelectionCase:
    preferred = {"version": 1, "method_kind": "saddle_point_tst"}

    def make_one(key: str, status):
        det = determination(session, world, key)

        def attach(k):
            k.protocol_declaration = preferred
            session.flush()

        return declared(session, world, det, status=status, children=attach), det

    built = [make_one(f"sci{i}", S.approved) for i in range(scientific)]
    sci = [k for k, _ in built]
    built_ref = [make_one(f"ref{i}", S.not_reviewed) for i in range(reference)]
    ref = [k for k, _ in built_ref]
    for row in ref:
        demote(session, SubmissionRecordType.kinetics, row.id)
    _check(session, SubmissionRecordType.kinetics, sci, ref)
    body = {
        "target": {"kind": "whole_reaction"},
        "coefficient_basis": "elementary_coefficient",
        "temperature_min_k": 500.0,
        "temperature_max_k": 1500.0,
        "pressure": {"kind": "independent"},
        "reactant_side": [world.h.public_ref, world.ch4.public_ref],
    }
    return SelectionCase(
        "kinetics",
        f"{BASE}/reaction-entries/{world.entry.public_ref}/kinetics/select",
        body,
        [{k.public_ref, d.public_ref} for k, d in built],
        [{k.public_ref, d.public_ref} for k, d in built_ref],
        sci,
        ref,
    )


def _statmech(session, *, scientific: int, reference: int) -> SelectionCase:
    scene = build_statmech_scene(session, host_status=S.approved if scientific else None)
    host = scene.host
    sci_rows, sci_refs = [], []
    if scientific:
        declaration = session.scalar(select(StatmechModelDeclaration).where(StatmechModelDeclaration.statmech_id == host.id))
        sci_rows, sci_refs = [host], [{host.public_ref, declaration.public_ref}]
    else:
        demote(session, SubmissionRecordType.statmech, host.id)
    extra = [make_statmech(session, species_entry=scene.world.entry, backed=False) for _ in range(reference - (0 if scientific else 1))]
    reference_rows = ([] if scientific else [host]) + extra
    if not scientific:
        declaration = session.scalar(select(StatmechModelDeclaration).where(StatmechModelDeclaration.statmech_id == host.id))
        ref_sets = [{host.public_ref, declaration.public_ref}] + [{r.public_ref} for r in extra]
    else:
        ref_sets = [{r.public_ref} for r in extra]
    _check(session, SubmissionRecordType.statmech, sci_rows, reference_rows)
    body = make(
        THERMAL,
        **{
            "target__species_entry_ref": scene.world.entry.public_ref,
            "target__scope__conformer_group_ref": scene.group.public_ref,
            "intent": "protocol_coverage",
        },
    )
    return SelectionCase(
        "statmech", f"{BASE}/statmech/select", body, sci_refs, ref_sets, sci_rows, reference_rows,
        parents=[(SubmissionRecordType.conformer_group, scene.group)],
    )


def _network(session, *, scientific: int, reference: int) -> SelectionCase:
    from tests.api.scientific.test_api_network_select import question

    world = build_world(session)

    def refs_of(solve) -> set[str]:
        return {solve.public_ref, *(f.public_ref for f in solve._fits), *(d.public_ref for d in solve._dets.values())}

    sci = [
        add_solve(session, world, fits=[fit_spec("assoc")], protocol=network_protocol("chemically_significant_eigenvalues"), review=S.approved)
        for _ in range(scientific)
    ]
    ref = [
        add_solve(
            session, world, fits=[fit_spec("assoc")], protocol=network_protocol("modified_strong_collision"),
            kind=NetworkSolveKind.reported, review=S.not_reviewed,
        )
        for _ in range(reference)
    ]
    _check(session, SubmissionRecordType.network_solve, sci, ref)
    return SelectionCase(
        "network",
        f"{BASE}/networks/{world.ref}/kinetics/select",
        question(world),
        [refs_of(s) for s in sci],
        [refs_of(s) for s in ref],
        sci,
        ref,
        parents=[(SubmissionRecordType.network, world.network)],
    )


def build_case(kind: str, session, *, world=None, scientific: int = 1, reference: int = 1) -> SelectionCase:
    if kind == "thermo":
        return _thermo(session, scientific=scientific, reference=reference)
    if kind == "kinetics":
        return _kinetics(session, world, scientific=scientific, reference=reference)
    if kind == "statmech":
        return _statmech(session, scientific=scientific, reference=reference)
    if kind == "network":
        return _network(session, scientific=scientific, reference=reference)
    raise ValueError(kind)
