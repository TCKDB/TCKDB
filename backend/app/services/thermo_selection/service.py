"""H298 candidate selection: load, assess, order, and record the decision.

Service layer only. No HTTP, no persistence, no change to curator endorsements: the
function reads, decides, and returns a result whose ``manifest`` is the replayable
decision record. Browse order and every existing read are untouched.

Flow: scan the visible population (review floor first, rejected and deprecated out) and
refuse above the cap; load and normalise it; assess every record for H298 applicability;
hand the physically eligible ones to the ordering engine; build the manifest.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import not_found
from app.db.models.common import RecordReviewStatus, ScientificOriginKind
from app.db.models.species import ConformerGroup
from app.db.models.thermo import Thermo
from app.schemas.reads.scientific_common import SelectionPolicy
from app.services.calculation_ownership import assert_owned_by
from app.services.read_snapshot import begin_read_snapshot
from app.services.scientific_read.ref_guard import withhold_selection_facts
from app.services.selection_kernel import Applicability, OrderingSpec
from app.services.selection_kernel.evidence_view import evidence_subject
from app.services.selection_kernel.requested import Eligibility, judge
from app.services.selection_kernel.requested import funnel as kernel_funnel
from app.services.structure_selection.source_findings import assess_source_findings, thermo_uses
from app.services.thermo_declaration_resolution import W_THERMO_TARGET_GROUP_OWNER_MISMATCH
from app.services.thermo_selection.assessment import assess_candidate, blocking_codes
from app.services.thermo_selection.engine import decide
from app.services.thermo_selection.loader import (
    PopulationScan,
    load_population,
    load_subject,
    normalize_candidates,
    scan_population,
)
from app.services.thermo_selection.manifest import build_manifest
from app.services.thermo_selection.models import (
    CandidateAssessment,
    Decision,
    H298Request,
    H298Selection,
    Outcome,
)
from app.services.trust import evaluate_loaded_thermo


def _excluded_refs(session: Session, scan: PopulationScan) -> list[dict[str, str]]:
    if not scan.excluded:
        return []
    refs: dict[int, str] = {}
    for thermo_id, public_ref in session.execute(
        select(Thermo.id, Thermo.public_ref).where(Thermo.id.in_([i for i, _, _ in scan.excluded]))
    ):
        refs[thermo_id] = public_ref
    return [
        {"thermo_ref": refs[i], "review_status": status.value, "reason": reason}
        for i, status, reason in scan.excluded
    ]


def funnel(scan: PopulationScan, verdicts: list) -> dict:
    return kernel_funnel(
        considered=scan.considered,
        removed_by_filters=scan.removed_by_filters,
            removed_by_floor=scan.removed_by_floor,
        terminal_excluded=scan.terminal_excluded,
        verdicts=verdicts,
    )


#: The eligibility a caller that has already applied its own review floor asks for: the review-status defaults
#: (rejected, deprecated) are lifted, so what remains is the record-level exclusions every selection shares, a
#: hard-failed evidence evaluation and a confirmed finding about a source calculation.
RECORD_LEVEL_ELIGIBILITY = Eligibility(include_rejected=True, include_deprecated=True)


@dataclass(frozen=True)
class OrderedCandidates:
    """What :func:`order_candidates` decided, and which records it kept out of the ordering and why."""

    decision: Decision
    #: Thermo ref -> the named eligibility defaults that kept the record out, for each record that was not ranked.
    excluded: dict[str, tuple[str, ...]]


def order_candidates(
    session: Session,
    ids: Sequence[int],
    review_status: dict[int, RecordReviewStatus],
    *,
    ordering: OrderingSpec,
) -> OrderedCandidates:
    """Order the thermo records ``ids`` under a stored ordering, as :func:`select_h298` orders its eligible ones.

    Applies the record-level eligibility defaults :func:`select_h298` applies, by the same code
    (:func:`~app.services.thermo_selection.assessment.blocking_codes` read through
    :func:`~app.services.selection_kernel.requested.judge`): a hard-failed evidence evaluation and a confirmed finding
    about a source calculation keep a record out of the ranking. The H298 applicability of the record (can it answer
    H298 for a target) is not asked, and neither are the review-status defaults: the caller has already settled the
    review floor and which records can be written. What remains is normalised by
    :func:`~app.services.thermo_selection.loader.normalize_candidates` and decided by the same engine.
    """
    rows, candidates, unavailable = normalize_candidates(session, ids, review_status)
    source_findings = assess_source_findings(session, {t.id: thermo_uses(t, unavailable) for t in rows})
    competing = []
    excluded: dict[str, tuple[str, ...]] = {}
    for thermo in rows:
        evidence = (
            evaluate_loaded_thermo(evidence_subject(thermo, unavailable))
            if thermo.scientific_origin is ScientificOriginKind.computed
            else None
        )
        verdict = judge(
            applicable=True,
            review_status=review_status[thermo.id],
            blocking=blocking_codes(evidence, source_findings[thermo.id]),
            eligibility=RECORD_LEVEL_ELIGIBILITY,
        )
        if verdict.competes:
            competing.append(candidates[thermo.id])
        else:
            excluded[thermo.public_ref] = verdict.blocked_by
    return OrderedCandidates(
        decision=decide(competing, admin_policy=SelectionPolicy.default, ordering=ordering), excluded=excluded
    )


def _group_ref(session: Session, request: H298Request, species_entry_id: int) -> str | None:
    if request.conformer_group_id is None:
        return None
    group = session.get(ConformerGroup, request.conformer_group_id)
    if group is None:
        raise not_found("conformer_group", row_id=request.conformer_group_id)
    assert_owned_by(
        subject_noun="conformer group",
        row_id=group.id,
        row_species_entry_id=group.species_entry_id,
        row_transition_state_entry_id=None,
        code=W_THERMO_TARGET_GROUP_OWNER_MISMATCH,
        target="selection request",
        context="thermodynamic_target.conformer_group_ref",
        species_entry_id=species_entry_id,
    )
    return group.public_ref


def select_h298(
    session: Session,
    *,
    species_entry_id: int,
    request: H298Request,
    require_snapshot: bool = True,
) -> H298Selection:
    """Assess every visible thermo record of a species entry for H298 and decide among the eligible.

    :param require_snapshot: Insist that the read runs in one read-only REPEATABLE READ snapshot, so the review
        states, rows, children and source findings are one consistent state (``SnapshotNotConsistentError``
        otherwise). A route opens a session for the purpose (``get_snapshot_db``); only a caller that cannot hold
        one (a test inside one outer transaction) passes ``False``.
    :raises NotFoundError: unknown species entry or conformer group.
    :raises CodedValueError: the conformer group belongs to another species entry
        (``thermo_target_group_owner_mismatch``).
    """
    begin_read_snapshot(session, require=require_snapshot)
    group_ref = _group_ref(session, request, species_entry_id)
    scan = scan_population(session, species_entry_id=species_entry_id, request=request)
    excluded = _excluded_refs(session, scan)

    if scan.over_cap:
        # Refuse before loading or assessing anything: an answer chosen from a prefix would be a claim
        # about a population that was never examined.
        manifest = build_manifest(
            request=request, conformer_group_ref=group_ref, effective_statuses=scan.effective_statuses,
            subject=load_subject(session, species_entry_id)[1], total_rows=scan.total_rows,
            visible_candidates=len(scan.population_ids), cap=scan.cap,
            excluded_by_review=excluded, candidates=[], decision=None, outcome=Outcome.bounded_search_exceeded,
            funnel=funnel(scan, []), reference_not_shown=scan.reference_not_shown,
        )
        return H298Selection(
            outcome=Outcome.bounded_search_exceeded, selected_ref=None, assessments=(), decision=None,
            manifest=manifest,
            notes=(f"{len(scan.population_ids)} visible candidates exceed the limit of {scan.cap}; nothing was assessed",),
        )

    loaded = load_population(session, scan)
    # The loader to engine seam: a hidden ref in the captured facts becomes a placeholder token BEFORE the
    # candidates are assessed, ordered, decided or written to the manifest. The engine is pure over these facts.
    loaded.subject, loaded.candidates = withhold_selection_facts(session, (loaded.subject, loaded.candidates))
    assessments: list[CandidateAssessment] = []
    rows = []
    elig = request.eligibility
    source_findings = assess_source_findings(session, {t.id: thermo_uses(t, loaded.unavailable) for t in loaded.rows})
    for thermo in loaded.rows:
        evidence = evaluate_loaded_thermo(evidence_subject(thermo, loaded.unavailable)) if thermo.scientific_origin is ScientificOriginKind.computed else None
        assessment = assess_candidate(
            thermo, request=request, evidence=evidence, source_findings=source_findings[thermo.id]
        )
        assessments.append(assessment)
        verdict = judge(
            applicable=assessment.applicability is Applicability.applicable,
            review_status=scan.review_status[thermo.id],
            blocking=assessment.blocking,
            eligibility=elig,
        )
        rows.append((loaded.candidates[thermo.id], assessment, verdict))

    eligible = [norm for norm, _, verdict in rows if verdict.competes]
    decision = decide(eligible, admin_policy=request.admin_policy, ordering=request.ordering)
    manifest = build_manifest(
        request=request, conformer_group_ref=group_ref, effective_statuses=scan.effective_statuses,
        subject=loaded.subject, total_rows=scan.total_rows,
        visible_candidates=len(scan.population_ids), cap=scan.cap, excluded_by_review=excluded,
        candidates=rows, decision=decision, outcome=decision.outcome,
        funnel=funnel(scan, [v for _, _, v in rows]), reference_not_shown=scan.reference_not_shown,
    )
    unresolved = tuple(a.thermo_ref for a in assessments if a.applicability is Applicability.unresolved)
    unsupported = tuple(a.thermo_ref for a in assessments if a.applicability is Applicability.unsupported)
    manifest["disclosures"] = {"unresolved_refs": list(unresolved), "unsupported_refs": list(unsupported)}
    notes: list[str] = []
    if unresolved or unsupported:
        # Uniform across every outcome: a result is scoped to what is eligible now, and these records
        # might compete if their missing facts were recorded or their form were evaluated.
        notes.append(
            f"{len(unresolved)} candidate(s) are unresolved and {len(unsupported)} unsupported; they do not compete "
            "in this result and may be applicable if their missing facts were recorded or their form evaluated"
        )
    return H298Selection(
        outcome=decision.outcome, selected_ref=decision.selected_ref, assessments=tuple(assessments),
        decision=decision, manifest=manifest, unresolved_refs=unresolved, unsupported_refs=unsupported,
        notes=tuple(notes),
    )
