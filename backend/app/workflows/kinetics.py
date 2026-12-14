from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload
from tckdb_schemas.fragments.kinetics_evidence import (
    KineticsInterpretationAssignmentUpload,
    KineticsTunnelingApplicationUpload,
)
from tckdb_schemas.kinetics_declarations import W_KINETICS_DETERMINATION_INVALID
from tckdb_schemas.upload_warning import UploadWarning

from app.api.error_contract import CodedValueError
from app.chemistry.units import convert_ea_to_kj_mol
from app.db.models.calculation import Calculation, CalculationArtifact
from app.db.models.common import (
    CalculationType,
    KineticsCalculationRole,
    KineticsRepresentationRole,
    ReactionRole,
    RiApproximation,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import (
    Kinetics,
    KineticsArrheniusEntry,
    KineticsChebyshev,
    KineticsDetermination,
    KineticsFalloff,
    KineticsInterpretationAssignment,
    KineticsPlog,
    KineticsSourceCalculation,
    KineticsThirdBodyEfficiency,
    KineticsTunnelingApplication,
)
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.reaction import (
    ReactionEntry,
    ReactionEntryStructureParticipant,
)
from app.db.models.species import (
    ConformerAssignmentScheme,
    ConformerGroup,
    ConformerSelection,
    SpeciesEntry,
)
from app.db.models.statmech import Statmech, StatmechSourceCalculation
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.schemas.reaction_family import find_canonical_reaction_family
from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.schemas.workflows.reaction_upload import ReactionUploadRequest
from app.services.calculation_levels import (
    declared_scheme_level_ids,
    kinetics_closed_shell_exempt,
    kinetics_energy_level_violation,
    kinetics_level_fields_match,
    kinetics_one_electron_hf_substitutions,
    kinetics_spin_facts,
    level_spin_value,
    one_electron_calculation_ids,
    one_electron_hf_warnings,
)
from app.services.calculation_ownership import (
    W_KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH,
    W_KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH,
    assert_owned_by,
    assert_statmech_owned_by,
)
from app.services.calculation_resolution import resolve_level_of_theory_ref
from app.services.conformer_group_forwarding import forwarded_group_id
from app.services.conformer_selection_locator import (
    SelectionCandidate,
    ambiguous_conformer_selection_locator,
    selection_kind_token,
    unknown_conformer_selection,
)
from app.services.deposit_warnings import note_anchor
from app.services.kinetics_bath_gas import persist_kinetics_bath_gas
from app.services.kinetics_declaration_resolution import W_KINETICS_DETERMINATION_MISMATCH
from app.services.kinetics_resolution import persist_kinetics, resolve_kinetics_upload
from app.services.kinetics_ts_scope import (
    TransitionStateScope,
)
from app.services.kinetics_ts_scope import (
    transition_state_belongs_to_rate as _transition_state_belongs_to_rate,
)
from app.services.reaction_resolution import entry_states_family
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
)
from app.services.species_resolution import resolve_species, resolve_species_entry
from app.services.upload_reference import (
    W_UNKNOWN_CALCULATION_ARTIFACT_REF,
    W_UNKNOWN_CALCULATION_REF,
    W_UNKNOWN_CONFORMER_GROUP_REF,
    W_UNKNOWN_KINETICS_DETERMINATION_REF,
    W_UNKNOWN_STATMECH_REF,
    W_UNKNOWN_TRANSITION_STATE_ENTRY_REF,
    unknown_reference,
)
from app.workflows.reaction import persist_reaction_upload


class EnergySourceLookupError(ValueError):
    """No single energy calculation at the declared level could be found for a participant.

    Still a ``ValueError`` with the same message, so the standalone route refuses exactly as before; a bundle import
    catches this one class (and nothing else) to state the level without linking calculations.

    :ivar reason: ``"none"`` (no calculation at that level) or ``"ambiguous"`` (more than one).
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


def _calculations_at_declared_level(
    session: Session, species_entry_id: int, calc_type: CalculationType, lot_id: int
) -> list[Calculation]:
    """The species entry's calculations of a type that can stand for the declared kinetics energy level.

    Fields: every level-identity field but the spin treatment must match, except that a one-electron species'
    Hartree-Fock calculation stands for a correlated declared level
    (:func:`~app.services.calculation_levels.kinetics_level_fields_match`).

    Spin, when the declaration states one: a calculation that ran with it is eligible, and so is one
    that is closed-shell exempt for its species
    (:func:`~app.services.calculation_levels.kinetics_closed_shell_exempt`; a singlet run restricted).
    A radical with no calculation at the declared spin therefore finds none. Calculations
    at the declared spin are preferred. With no spin declared, the calculation on the declared level's own
    row is preferred, then every field match; the cross-participant spin rule is then applied to the links by
    :func:`~app.services.calculation_levels.kinetics_energy_level_violation`.
    """
    declared = session.get(LevelOfTheory, lot_id)
    candidates = session.scalars(
        select(Calculation)
        .options(joinedload(Calculation.lot))
        .where(
            Calculation.species_entry_id == species_entry_id,
            Calculation.type == calc_type,
            Calculation.lot_id.is_not(None),
        )
        .order_by(Calculation.id)
    ).all()
    scheme_ids = declared_scheme_level_ids(session, [lot_id, *{c.lot_id for c in candidates}])
    matching = [c for c in candidates if kinetics_level_fields_match(declared, c.lot, scheme_ids=scheme_ids)]
    substituted = not matching
    if substituted:
        # A one-electron species' Hartree-Fock calculation stands in only when nothing matches exactly.
        one_electron = one_electron_calculation_ids(session, [c.id for c in candidates])
        matching = [
            c
            for c in candidates
            if c.id in one_electron
            and kinetics_level_fields_match(declared, c.lot, scheme_ids=scheme_ids, one_electron=True)
        ]

    def prefer_exact_integrals(calcs: list[Calculation]) -> list[Calculation]:
        # Exact integrals are preferred to an RI approximation on one electron, among the spin-eligible.
        if not substituted:
            return calcs
        exact_integrals = [c for c in calcs if c.lot.ri_approximation in (None, RiApproximation.none)]
        return exact_integrals or calcs

    spin = level_spin_value(declared)
    if spin is None:
        return prefer_exact_integrals([c for c in matching if c.lot_id == lot_id] or matching)
    facts = kinetics_spin_facts(session, [c.id for c in matching])
    exact = [c for c in matching if level_spin_value(c.lot) == spin]
    eligible = [
        c
        for c in matching
        if c in exact or kinetics_closed_shell_exempt(*_exempt_args(c, facts))
    ]
    return prefer_exact_integrals(exact or eligible)


def _exempt_args(calc: Calculation, facts: dict) -> tuple[int | None, str | None, float | None]:
    multiplicity, s_squared = facts.get(calc.id, (None, None))
    return multiplicity, level_spin_value(calc.lot), s_squared


def _find_sp_for_species(
    session: Session,
    *,
    species_entry_id: int,
    lot_id: int,
) -> Calculation:
    """Find exactly one SP calculation for a species entry at a given LOT.

    :raises ValueError: If zero or multiple matches are found.
    """
    results = _calculations_at_declared_level(session, species_entry_id, CalculationType.sp, lot_id)[:2]

    if len(results) == 0:
        raise EnergySourceLookupError(
            "No SP calculation found for the requested species entry "
            "at the declared energy level of theory. "
            "Upload the conformer with the SP as an additional calculation first.",
            reason="none",
        )
    if len(results) > 1:
        raise EnergySourceLookupError(
            "Multiple SP calculations found for the requested species entry "
            "at the declared energy level of theory. "
            "Cannot auto-resolve: multi-conformer disambiguation not yet supported.",
            reason="ambiguous",
        )
    return results[0]


def _find_energy_calculation_for_species(
    session: Session,
    *,
    species_entry_id: int,
    lot_id: int,
) -> Calculation:
    """Find the one energy calculation for a species entry at a given level of theory.

    Same priority as every other energy-level rule:
    a ``composite`` calculation at the level wins; only when the species entry
    has none there is the single point looked for. A level of
    theory bound to a composite scheme (``CBS-QB3``) carries composite
    calculations, so this is what makes ``energy_level_of_theory: CBS-QB3``
    resolve to the program-run composite instead of failing for want of an
    ``sp``.

    :raises ValueError: If more than one composite matches, or (with none)
        zero or more than one single point does.
    """
    composites = _calculations_at_declared_level(session, species_entry_id, CalculationType.composite, lot_id)[:2]
    if len(composites) == 1:
        return composites[0]
    if len(composites) > 1:
        raise EnergySourceLookupError(
            "Multiple composite calculations found for the requested species entry "
            "at the declared energy level of theory. "
            "Cannot auto-resolve: multi-conformer disambiguation not yet supported.",
            reason="ambiguous",
        )
    return _find_sp_for_species(session, species_entry_id=species_entry_id, lot_id=lot_id)


def _resolve_ts_anchored_reaction_entry(
    session: Session,
    request: KineticsUploadRequest,
    *,
    created_by: int | None,
) -> ReactionEntry | None:
    """Resolve a rate's existing reaction entry from its declared TS evidence.

    A transition-state entry is specific to a structured reaction entry, not
    merely to graph-level stoichiometry.  When an upload names a TS in either
    its interpretation or tunneling evidence, that public reference therefore
    anchors the kinetics record to the already-deposited reaction entry.  The
    submitted reaction content remains mandatory and is checked before a
    ``Kinetics`` row is created.
    """

    ts_refs = {
        assignment.transition_state_entry_ref
        for assignment in request.interpretation_assignments
        if assignment.role == "transition_state"
    }
    if request.tunneling_application is not None:
        ts_refs.add(request.tunneling_application.transition_state_entry_ref)
    target_ref = None
    if request.determination is not None:
        # A determination of one resolved channel is of that saddle point's reaction entry.
        target_ref = request.determination.transition_state_entry_ref
        ts_refs.add(target_ref)
    ts_refs.discard(None)
    if not ts_refs:
        return None
    if len(ts_refs) != 1:
        raise ValueError(
            "transition-state interpretation, tunneling evidence and determination target "
            "must reference the same TS entry."
        )

    ts_ref = next(iter(ts_refs))
    named_by_target = ts_ref == target_ref
    reaction_entry_id = session.scalar(
        select(TransitionState.reaction_entry_id)
        .join(TransitionStateEntry, TransitionStateEntry.transition_state_id == TransitionState.id)
        .where(TransitionStateEntry.public_ref == ts_ref)
    )
    if reaction_entry_id is None:
        raise unknown_reference(
            code=W_UNKNOWN_TRANSITION_STATE_ENTRY_REF,
            field=(
                "determination.transition_state_entry_ref"
                if named_by_target
                else "transition_state_entry_ref"
            ),
            kind="transition_state_entry",
            ref=ts_ref,
            remedy=(
                "Deposit the transition state first, or correct the ref. This "
                "is the ref that anchors the rate to an already-deposited "
                "reaction entry, so it is read before anything else."
            ),
        )
    reaction_entry = session.get(ReactionEntry, reaction_entry_id)
    assert reaction_entry is not None

    if not _request_matches_entry(session, request, reaction_entry, created_by=created_by):
        if named_by_target:
            raise CodedValueError(
                W_KINETICS_DETERMINATION_MISMATCH,
                "determination.transition_state_entry_ref names a transition state "
                "that does not belong to this record's reaction.",
                context={"field": "determination.transition_state_entry_ref", "reason": "target"},
                message_prefix=False,
            )
        raise ValueError(
            "submitted reaction content and direction do not match the reaction entry owned by the declared TS."
        )
    return reaction_entry


def _request_matches_entry(
    session: Session,
    request: KineticsUploadRequest,
    reaction_entry: ReactionEntry,
    *,
    created_by: int | None,
) -> bool:
    """Whether the submitted reaction content is exactly this entry's structured reaction."""
    submitted = [
        (ReactionRole.reactant, index, resolve_species_entry(session, item.species_entry, created_by=created_by).id)
        for index, item in enumerate(request.reaction.reactants, start=1)
    ] + [
        (ReactionRole.product, index, resolve_species_entry(session, item.species_entry, created_by=created_by).id)
        for index, item in enumerate(request.reaction.products, start=1)
    ]
    expected = [
        (participant.role, participant.participant_index, participant.species_entry_id)
        for participant in session.scalars(
            select(ReactionEntryStructureParticipant)
            .where(ReactionEntryStructureParticipant.reaction_entry_id == reaction_entry.id)
            .order_by(ReactionEntryStructureParticipant.role, ReactionEntryStructureParticipant.participant_index)
        )
    ]
    submitted.sort(key=lambda item: (item[0].value, item[1]))
    expected.sort(key=lambda item: (item[0].value, item[1]))
    return submitted == expected


def determination_content_key(request: KineticsUploadRequest) -> str | None:
    """What makes two uploads in one bundle state the same determination, or ``None`` if none is stated.

    Every reaction entry is created by exactly one upload, so a determination (which is of a
    reaction entry) is shared by a later upload only if that upload is anchored to the same
    entry: by a transition-state ref, by citing the determination's ref, or, inside one bundle
    import, by stating the same determination content. The key is that content: the
    determination's key, the record's direction, the target, the whole source attribution, and
    the reaction it is of, and the bundle-local ``group`` handle when one is stated, which is how an
    export keeps two determinations that read alike apart. A channel target names rows of the database,
    so it never enters a bundle-scoped key (a channel is anchored by its own refs).
    """
    determination = request.determination
    if determination is None or determination.key is None:
        return None
    if determination.target_kind is None or determination.target_kind.value != "whole_reaction":
        return None
    return json.dumps(
        {
            "key": determination.key,
            "group": determination.group,
            "direction": request.direction.value if request.direction is not None else None,
            "literature": (
                request.literature.model_dump(mode="json") if request.literature is not None else None
            ),
            "workflow_tool_release": (
                request.workflow_tool_release.model_dump(mode="json")
                if request.workflow_tool_release is not None
                else None
            ),
            "reaction": request.reaction.model_dump(mode="json"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _resolve_anchored_reaction_entry(
    session: Session,
    request: KineticsUploadRequest,
    *,
    created_by: int | None,
    determination_anchors: dict[str, int] | None,
) -> ReactionEntry | None:
    """The reaction entry a rate must be stored under, when its evidence names one.

    Three things anchor a rate to an already-deposited entry: a transition-state ref (see
    :func:`_resolve_ts_anchored_reaction_entry`), a cited ``determination_ref`` (the rate joins
    the entry its determination is of), and, inside one bundle import, an earlier upload that
    stated the same determination content (``determination_anchors``). The submitted reaction
    content must be exactly the entry's, and two anchors must name the same entry.
    """
    ts_entry = _resolve_ts_anchored_reaction_entry(session, request, created_by=created_by)
    det_entry: ReactionEntry | None = None
    determination = request.determination
    if determination is not None and determination.determination_ref is not None:
        row = session.scalar(
            select(KineticsDetermination).where(
                KineticsDetermination.public_ref == determination.determination_ref
            )
        )
        if row is None:
            raise unknown_reference(
                code=W_UNKNOWN_KINETICS_DETERMINATION_REF,
                field="determination.determination_ref",
                kind="kinetics_determination",
                ref=determination.determination_ref,
                remedy=(
                    "Cite the ref this API returned for the determination, or state its "
                    "content with key and target."
                ),
            )
        det_entry = session.get(ReactionEntry, row.reaction_entry_id)
    elif determination_anchors is not None:
        key = determination_content_key(request)
        anchored_id = determination_anchors.get(key) if key is not None else None
        if anchored_id is not None:
            det_entry = session.get(ReactionEntry, anchored_id)
    if det_entry is not None:
        if not _request_matches_entry(session, request, det_entry, created_by=created_by):
            raise CodedValueError(
                W_KINETICS_DETERMINATION_MISMATCH,
                "The submitted reaction content does not match the reaction entry its "
                "determination is of. A record joins a determination only under that "
                "determination's own reaction entry.",
                context={"field": "determination", "reason": "reaction"},
                message_prefix=False,
            )
        if ts_entry is not None and ts_entry.id != det_entry.id:
            raise CodedValueError(
                W_KINETICS_DETERMINATION_MISMATCH,
                "The record's transition state and its determination belong to different "
                "reaction entries.",
                context={"field": "determination", "reason": "reaction"},
                message_prefix=False,
            )
    return ts_entry if ts_entry is not None else det_entry


def _ts_not_owned_message(what: str, scope: TransitionStateScope) -> str:
    if scope == "entry":
        return f"{what} does not belong to this reaction entry."
    return (
        f"{what} is not a transition state of this rate's reaction: its reaction "
        "entry has different structures (another electronic state, stereoisomer "
        "or isotopologue) or is another reaction."
    )


@dataclass(frozen=True)
class _ResolvedInterpretation:
    """One validated interpretation assignment, ready to persist."""

    assignment: KineticsInterpretationAssignmentUpload
    subject_key: str
    statmech: Statmech
    transition_state_entry_id: int | None
    conformer_selection_id: int | None


def resolve_interpretation_assignments(
    session: Session,
    assignments: Sequence[KineticsInterpretationAssignmentUpload],
    *,
    reactant_entries: Sequence[SpeciesEntry],
    product_entries: Sequence[SpeciesEntry],
    created_by: int | None,
    reaction_entry: ReactionEntry | None = None,
    ts_scope: TransitionStateScope = "entry",
    field_prefix: str = "",
) -> list[_ResolvedInterpretation]:
    """Validate and resolve every interpretation subject in one pass.

    Single source of truth for interpretation ownership: it runs before any
    kinetics row is written, and the persistence loop consumes its output
    rather than repeating the same checks. The standalone kinetics route and
    the reaction bundle both call it, so they refuse the same mistakes.

    :param reactant_entries: The rate's reactant species entries, in
        ``participant_index`` order.
    :param product_entries: The rate's product species entries, likewise.
    :param reaction_entry: The reaction entry the rate is stored under. When
        given, a transition-state subject must belong to it (see
        :data:`TransitionStateScope`). The standalone route derives the
        reaction entry from the TS, so there the check cannot fail; the bundle
        fixes the reaction entry first, so there it is what stops a rate
        citing another reaction's TS.
    :param ts_scope: How strictly the TS must belong to ``reaction_entry``.
    :param field_prefix: Prepended to every payload path in a refusal
        (``"kinetics[0]."`` on the bundle, empty on the standalone route).
    """

    resolved: list[_ResolvedInterpretation] = []
    for index, assignment in enumerate(assignments):
        field = f"{field_prefix}interpretation_assignments[{index}]"
        statmech = session.scalar(
            select(Statmech).where(Statmech.public_ref == assignment.statmech_ref)
        )
        if statmech is None:
            raise unknown_reference(
                code=W_UNKNOWN_STATMECH_REF,
                field=f"{field}.statmech_ref",
                kind="statmech",
                ref=assignment.statmech_ref,
                remedy=(
                    "Deposit the partition function first, or correct the ref."
                ),
            )
        # This is the point at which a rate coefficient actually *depends* on
        # a partition function, so this is where the reproducibility claim is
        # made and enforced. Deposit-time statmech only warns about a missing
        # source link (a monatomic species has no frequencies, an experimental
        # record has no calculation); a computed statmech that a computed rate
        # is built from has no such excuse.
        if statmech.scientific_origin == ScientificOriginKind.computed and not session.scalar(
            select(StatmechSourceCalculation.statmech_id)
            .where(StatmechSourceCalculation.statmech_id == statmech.id)
            .limit(1)
        ):
            raise ValueError(
                "interpretation statmech_ref names a computed statmech record with no "
                "source calculations, so the rate it supports is not reproducible. "
                "Link the calculations that statmech was derived from first."
            )

        ts_entry_id: int | None = None
        if assignment.transition_state_entry_ref is not None:
            ts_entry_id = session.scalar(
                select(TransitionStateEntry.id).where(
                    TransitionStateEntry.public_ref == assignment.transition_state_entry_ref
                )
            )
            # Unreachable on the standalone route: the schema confines this
            # ref to role='transition_state', and every such ref is resolved
            # by the TS-anchored reaction lookup, which refuses first with the
            # same code. On the reaction bundle nothing anchors the reaction,
            # so this is where an unknown ref is refused.
            if ts_entry_id is None:
                raise unknown_reference(
                    code=W_UNKNOWN_TRANSITION_STATE_ENTRY_REF,
                    field=f"{field}.transition_state_entry_ref",
                    kind="transition_state_entry",
                    ref=assignment.transition_state_entry_ref,
                    remedy="Deposit the transition state first, or correct the ref.",
                )
            if reaction_entry is not None and not _transition_state_belongs_to_rate(
                session, ts_entry_id, reaction_entry, ts_scope
            ):
                raise ValueError(
                    _ts_not_owned_message(
                        "interpretation transition_state_entry_ref", ts_scope
                    )
                )

        species_entry_id: int | None = None
        if assignment.role in {"reactant", "product"}:
            participants = (
                reactant_entries if assignment.role == "reactant" else product_entries
            )
            assert assignment.participant_index is not None  # enforced by schema
            if assignment.participant_index > len(participants):
                raise ValueError("interpretation participant_index is outside the reaction participant list.")
            participant_entry = participants[assignment.participant_index - 1]
            species_entry_id = participant_entry.id
            assert_statmech_owned_by(
                statmech,
                code=W_KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH,
                target=f"{assignment.role} {assignment.participant_index}",
                context=f"{field}.statmech_ref",
                species_entry_id=species_entry_id,
            )
            subject_key = f"{assignment.role}:{assignment.participant_index}"
        else:
            # ``ts_entry_id`` cannot be None here: the schema requires
            # ``transition_state_entry_ref`` for this role and the lookup
            # above refuses a ref that names nothing, so the guard always
            # has an owner to compare against.
            assert_statmech_owned_by(
                statmech,
                code=W_KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH,
                target="transition state",
                context=f"{field}.statmech_ref",
                transition_state_entry_id=ts_entry_id,
            )
            subject_key = "transition_state"

        selection_id: int | None = None
        if assignment.conformer_selection is not None:
            locator = assignment.conformer_selection
            selection_species_entry = resolve_species_entry(
                session, locator.species_entry, created_by=created_by
            )
            # ``conformer_group_ref`` is resolved to a row *before* it is
            # used as a filter, rather than folded into the ``WHERE``
            # clause below. Folded in, all three of "no such group", "that
            # group is another species entry's" and "that group holds no
            # such selection" would arrive as the same empty result and
            # the same 404 -- three different repairs behind one sentence,
            # which is the defect this whole module split apart in the
            # first place.
            selection_group = None
            if locator.conformer_group_ref is not None:
                selection_group = session.execute(
                    select(ConformerGroup.id, ConformerGroup.species_entry_id).where(
                        ConformerGroup.public_ref == locator.conformer_group_ref
                    )
                ).first()
                if selection_group is not None:
                    # a basin emptied by a merge is forwarded to the group that took its members
                    forwarded = forwarded_group_id(session, selection_group.id)
                    if forwarded != selection_group.id:
                        selection_group = session.execute(
                            select(ConformerGroup.id, ConformerGroup.species_entry_id).where(
                                ConformerGroup.id == forwarded
                            )
                        ).first()
                if selection_group is None:
                    raise unknown_reference(
                        code=W_UNKNOWN_CONFORMER_GROUP_REF,
                        field=f"{field}.conformer_selection.conformer_group_ref",
                        # Snake case, like every other kind on this route
                        # ("transition_state_entry", "calculation_artifact")
                        # and like the "conformer_selection" the sibling
                        # refusals publish: a client keys off one spelling.
                        kind="conformer_group",
                        ref=locator.conformer_group_ref,
                        remedy=(
                            "Deposit the conformer group first, or correct "
                            "the ref."
                        ),
                    )
                # A real group belonging to somebody else. Not the 404
                # above -- the row exists, and telling a depositor to
                # deposit a row they can already read is advice that
                # cannot be followed. The locator contradicts itself
                # instead: its ``species_entry`` and its
                # ``conformer_group_ref`` name two different subjects, and
                # exactly one of the two is wrong.
                assert_owned_by(
                    subject_noun="conformer group",
                    row_id=selection_group.id,
                    row_species_entry_id=selection_group.species_entry_id,
                    row_transition_state_entry_id=None,
                    code=W_KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH,
                    target="conformer_selection locator",
                    context=f"{field}.conformer_selection.conformer_group_ref",
                    species_entry_id=selection_species_entry.id,
                )
            # The scheme join is an OUTER join and was an inner one: the
            # refusal below has to be able to report the scheme each
            # candidate carries, including the NULL-scheme case, and an
            # inner join cannot see a row that has none. The ``WHERE``
            # clauses are unchanged, and a predicate on an outer-joined
            # column filters exactly as the inner join did.
            stmt = (
                select(
                    ConformerSelection.id,
                    ConformerSelection.selection_kind,
                    ConformerGroup.label,
                    ConformerGroup.public_ref,
                    ConformerAssignmentScheme.public_ref,
                )
                .join(ConformerGroup, ConformerGroup.id == ConformerSelection.conformer_group_id)
                .outerjoin(
                    ConformerAssignmentScheme,
                    ConformerAssignmentScheme.id == ConformerSelection.assignment_scheme_id,
                )
                .where(
                    ConformerGroup.species_entry_id == selection_species_entry.id,
                    ConformerSelection.selection_kind == locator.selection_kind,
                    # a group a merge emptied is not a candidate: its members, and the selection that matters, live
                    # in the group that took them (a ref that names it is forwarded above)
                    ConformerGroup.merged_into_conformer_group_id.is_(None),
                )
                # Label first so the values the refusal prints come out in
                # an order a human can scan, and ``public_ref`` after it so
                # unlabelled groups -- of which one species entry may have
                # many, the constraint treating NULL labels as distinct --
                # still order deterministically. A published list whose
                # order shifts between two identical requests is a
                # contract nobody can write a test against.
                .order_by(ConformerGroup.label, ConformerGroup.public_ref)
            )
            if locator.assignment_scheme_ref is None:
                stmt = stmt.where(ConformerSelection.assignment_scheme_id.is_(None))
            else:
                stmt = stmt.where(
                    ConformerAssignmentScheme.public_ref == locator.assignment_scheme_ref
                )
            if selection_group is not None:
                # Filtered on the resolved id, not on the ref again: the
                # ref has already been held to name a group of this
                # species entry, and re-deriving it here would be a second
                # place for the two to disagree.
                stmt = stmt.where(
                    ConformerSelection.conformer_group_id == selection_group.id
                )
            # Unbounded on purpose, where the old lookup took ``limit(2)``:
            # the 422 has to publish an honest ``match_count`` and the
            # values that separate the candidates, and a capped fetch would
            # report a count that is not the count. The set is small by
            # construction -- one species entry, one selection kind, one
            # scheme, and ``uq_conformer_selection_conformer_group_id``
            # permits at most one row per conformer group of that entry.
            candidates = [
                SelectionCandidate(
                    selection_id=row[0],
                    selection_kind=selection_kind_token(row[1]),
                    conformer_group_label=row[2],
                    conformer_group_ref=row[3],
                    assignment_scheme_ref=row[4],
                )
                for row in session.execute(stmt).all()
            ]
            # Zero and several are opposite repairs and used to share one
            # sentence at 422 with an empty context. See
            # :mod:`app.services.conformer_selection_locator`.
            if not candidates:
                raise unknown_conformer_selection(
                    field=f"{field}.conformer_selection",
                    selection_kind=locator.selection_kind,
                    assignment_scheme_ref=locator.assignment_scheme_ref,
                    conformer_group_ref=locator.conformer_group_ref,
                )
            if len(candidates) > 1:
                raise ambiguous_conformer_selection_locator(
                    field=f"{field}.conformer_selection",
                    candidates=candidates,
                )
            selection_id = candidates[0].selection_id
            # The role test is defence in depth, not a live branch:
            # ``validate_role_shape`` already refuses a conformer_selection
            # on a transition-state assignment, so nothing reaching here
            # can carry one. Kept because the guard below reads
            # ``statmech.species_entry_id``, which a TS statmech has as
            # NULL -- the comparison would be against nothing.
            if assignment.role != "transition_state":
                # The cited row is the *selection*; the subject it must
                # agree with is the statmech this assignment names. So the
                # selection's species entry is the row's owner and the
                # statmech's is the target's -- the reverse of the reading
                # the sentence invites, and the reason this calls the core
                # helper rather than a statmech-shaped wrapper.
                #
                # ``statmech.species_entry_id`` is non-null here: the
                # branch above has just held it equal to the participant's
                # species entry.
                assert_owned_by(
                    subject_noun="conformer selection",
                    row_id=selection_id,
                    row_species_entry_id=selection_species_entry.id,
                    row_transition_state_entry_id=None,
                    code=(
                        W_KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH
                    ),
                    target=f"{assignment.role} {assignment.participant_index}",
                    context=f"{field}.conformer_selection",
                    species_entry_id=statmech.species_entry_id,
                )

        resolved.append(
            _ResolvedInterpretation(
                assignment=assignment,
                subject_key=subject_key,
                statmech=statmech,
                transition_state_entry_id=ts_entry_id,
                conformer_selection_id=selection_id,
            )
        )
    return resolved


def persist_interpretation_assignments(
    session: Session,
    kinetics: Kinetics,
    resolved_interpretations: Sequence[_ResolvedInterpretation],
) -> None:
    """Write the interpretations :func:`resolve_interpretation_assignments` validated.

    Ownership was already checked in one pass; this only writes.
    """
    for resolved in resolved_interpretations:
        assignment = resolved.assignment
        session.add(KineticsInterpretationAssignment(
            kinetics_id=kinetics.id, subject_key=resolved.subject_key, role=assignment.role,
            statmech_id=resolved.statmech.id,
            conformer_selection_id=resolved.conformer_selection_id,
            transition_state_entry_id=resolved.transition_state_entry_id,
            ensemble_policy=assignment.ensemble_policy,
            standard_state_convention=assignment.standard_state_convention,
            degeneracy_interpretation=assignment.degeneracy_interpretation,
            convention_note=assignment.convention_note,
        ))


def persist_tunneling_application(
    session: Session,
    kinetics: Kinetics,
    tunneling: KineticsTunnelingApplicationUpload,
    *,
    reaction_entry: ReactionEntry,
    ts_scope: TransitionStateScope = "entry",
    field_prefix: str = "",
) -> None:
    """Validate and write one rate's typed tunneling evidence.

    Shared by the standalone kinetics route and the reaction bundle. The
    transition state must belong to ``reaction_entry`` (see
    :data:`TransitionStateScope`); every calculation and artifact reference
    must resolve to a stored row.

    :param field_prefix: Prepended to the payload path in a refusal
        (``"kinetics[0]."`` on the bundle, empty on the standalone route).
    """
    ts_entry_id = session.scalar(
        select(TransitionStateEntry.id).where(
            TransitionStateEntry.public_ref == tunneling.transition_state_entry_ref
        )
    )
    # Unreachable on the standalone route, for the same reason as its sibling
    # in resolve_interpretation_assignments: the TS-anchored reaction lookup
    # resolves the tunneling ref first and refuses with the same code. On the
    # reaction bundle nothing anchors the reaction to the ref, so this is the
    # first place it is resolved and the refusal is live.
    if ts_entry_id is None:
        raise unknown_reference(
            code=W_UNKNOWN_TRANSITION_STATE_ENTRY_REF,
            field=f"{field_prefix}tunneling_application.transition_state_entry_ref",
            kind="transition_state_entry",
            ref=tunneling.transition_state_entry_ref,
            remedy="Deposit the transition state first, or correct the ref.",
        )

    def resolve_artifact(
        calculation_ref: str | None,
        sha256: str | None,
        label: str,
        field_name: str,
    ) -> int | None:
        if calculation_ref is None:
            return None
        artifact_id = session.scalar(
            select(CalculationArtifact.id)
            .join(Calculation, Calculation.id == CalculationArtifact.calculation_id)
            .where(
                Calculation.public_ref == calculation_ref,
                # A Gaussian log is stored masked; its producer still cites the digest of the file it sent.
                or_(CalculationArtifact.sha256 == sha256, CalculationArtifact.original_sha256 == sha256),
            )
            .order_by(CalculationArtifact.id)
            .limit(1)
        )
        if artifact_id is None:
            raise unknown_reference(
                code=W_UNKNOWN_CALCULATION_ARTIFACT_REF,
                field=f"{field_prefix}tunneling_application.{field_name}",
                kind="calculation_artifact",
                ref=calculation_ref,
                remedy=(
                    f"The {label} artifact locator is a (calculation ref, "
                    "SHA-256) pair and no stored artifact matches it. "
                    "Upload the artifact, or correct either half."
                ),
                sha256=sha256,
            )
        return artifact_id
    result_artifact_id = resolve_artifact(
        tunneling.result_artifact_calculation_ref,
        tunneling.result_artifact_sha256,
        "result",
        "result_artifact_calculation_ref",
    )
    sct_path_artifact_id = resolve_artifact(
        tunneling.sct_path_integral_artifact_calculation_ref,
        tunneling.sct_path_integral_artifact_sha256,
        "SCT path-integral",
        "sct_path_integral_artifact_calculation_ref",
    )
    # A rate's tunneling TS must be one of this reaction's TS concepts.
    if not _transition_state_belongs_to_rate(
        session, ts_entry_id, reaction_entry, ts_scope
    ):
        raise ValueError(
            _ts_not_owned_message("tunneling transition_state_entry_ref", ts_scope)
        )
    tunneling_source_calculation_id: int | None = None
    if tunneling.source_calculation_ref is not None:
        tunneling_source_calculation_id = session.scalar(
            select(Calculation.id).where(
                Calculation.public_ref == tunneling.source_calculation_ref
            )
        )
        if tunneling_source_calculation_id is None:
            raise unknown_reference(
                code=W_UNKNOWN_CALCULATION_REF,
                field=f"{field_prefix}tunneling_application.source_calculation_ref",
                kind="calculation",
                ref=tunneling.source_calculation_ref,
                remedy=(
                    "Deposit the calculation the tunneling energies were "
                    "read from first, or correct the ref."
                ),
            )
    session.add(KineticsTunnelingApplication(
        kinetics_id=kinetics.id, model=tunneling.model,
        model_identifier=tunneling.model_identifier,
        transition_state_entry_id=ts_entry_id,
        source_calculation_id=tunneling_source_calculation_id,
        imaginary_frequency_cm1=tunneling.imaginary_frequency_cm1,
        frequency_sign_convention=tunneling.frequency_sign_convention,
        reactant_energy_kj_mol=tunneling.reactant_energy_kj_mol,
        product_energy_kj_mol=tunneling.product_energy_kj_mol,
        forward_barrier_kj_mol=tunneling.forward_barrier_kj_mol,
        reverse_barrier_kj_mol=tunneling.reverse_barrier_kj_mol,
        energy_zero_convention=tunneling.energy_zero_convention,
        energy_correction_convention=tunneling.energy_correction_convention,
        convention_note=tunneling.convention_note,
        result_artifact_id=result_artifact_id,
        sct_path_integral_artifact_id=sct_path_artifact_id,
    ))


#: A summed rate is deposited with all its terms in one bundle, not one term at a time.
W_KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP = "kinetics_additive_component_needs_group"


def refuse_lone_additive_component(request: KineticsUploadRequest) -> None:
    """Refuse a standalone upload whose determination is an additive component stated by ``key``.

    One record is one term of a sum, so it is not a reaction's rate alone. A record that cites ``determination_ref``
    joins an existing determination and is accepted.

    :raises CodedValueError: 422 ``kinetics_additive_component_needs_group``.
    """
    determination = request.determination
    if (
        determination is None
        or determination.representation_role.value != KineticsRepresentationRole.additive_component.value
        or determination.determination_ref is not None
    ):
        return
    raise CodedValueError(
        W_KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP,
        "An additive component is one term of a summed rate, and a single upload would store it as a rate on its "
        "own. Deposit the terms together in one contribution bundle (records.kinetics_uploads sharing "
        "determination.group), or cite determination_ref of a determination that already holds additive components.",
        context={"field": "determination.representation_role", "representation_role": "additive_component"},
        message_prefix=False,
    )


def persist_kinetics_upload(
    session: Session,
    request: KineticsUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
    warnings: list[UploadWarning] | None = None,
    determination_anchors: dict[str, int] | None = None,
    require_energy_sources: bool = True,
) -> Kinetics:
    """Persist a complete kinetics upload workflow.

    :param session: Active SQLAlchemy session.
    :param request: Workflow-facing kinetics upload payload.
    :param created_by: Optional application user id for newly created rows.
    :param warnings: Optional sink for non-blocking upload warnings.
    :param determination_anchors: Shared by the uploads of one bundle import, so that uploads
        stating the same determination content land under one reaction entry and share one
        determination (see :func:`determination_content_key`). ``None`` on the standalone
        route, where every upload gets its own reaction entry.
    :param require_energy_sources: When a level of theory is declared, refuse the upload if
        its source calculations cannot be found (the standalone route). A bundle import
        passes ``False``: it stores the declared level and links the calculations only when
        every participant's resolves to exactly one, so a bundle exported from another
        instance can be imported where those calculations were never deposited.
    :returns: Newly created ``Kinetics`` row attached to a backend-resolved reaction entry.
    """
    warning_sink = warnings if warnings is not None else []
    if determination_anchors is None and request.determination is not None and request.determination.group is not None:
        raise CodedValueError(
            W_KINETICS_DETERMINATION_INVALID,
            "determination.group groups the records of one contribution bundle import; this upload is "
            "not part of one, so it states none.",
            context={"field": "determination.group"},
            message_prefix=False,
        )

    # 1. Resolve reaction
    #    Pass the same review_policy so the reaction_entry created en route is
    #    captured in the same review state as the kinetics row this workflow
    #    is producing.
    reaction_entry = _resolve_anchored_reaction_entry(
        session,
        request,
        created_by=created_by,
        determination_anchors=determination_anchors,
    )
    if reaction_entry is not None and request.reaction.reaction_family is not None:
        # An anchored rate reuses an already-deposited reaction entry: a submitted family is not
        # written to it. A family the entry contradicts is refused; one it does not state is reported.
        canonical = find_canonical_reaction_family(request.reaction.reaction_family)
        submitted_family = canonical or request.reaction.reaction_family
        if not entry_states_family(session, reaction_entry, request.reaction.reaction_family):
            warning_sink.append(
                UploadWarning.from_code(
                    field="reaction.reaction_family",
                    code="reaction_family_not_applied",
                    context=(
                        {"reaction_family": canonical}
                        if canonical
                        else {"depositor_supplied": {"reaction_family": submitted_family}}
                    ),
                )
            )
    if reaction_entry is None:
        reaction_entry = persist_reaction_upload(
            session,
            ReactionUploadRequest(
                reaction_family=request.reaction.reaction_family,
                reaction_family_source_note=request.reaction.reaction_family_source_note,
                reaction_family_not_listed=request.reaction.reaction_family_not_listed,
                reactants=[
                    {
                        "species_entry": participant.species_entry,
                        "note": participant.note,
                    }
                    for participant in request.reaction.reactants
                ],
                products=[
                    {
                        "species_entry": participant.species_entry,
                        "note": participant.note,
                    }
                    for participant in request.reaction.products
                ],
            ),
            created_by=created_by,
            review_policy=review_policy,
            warnings=warning_sink,
            has_kinetics=True,  # this upload IS the kinetics record of the reaction
        )

    if determination_anchors is not None:
        content_key = determination_content_key(request)
        if content_key is not None:
            determination_anchors.setdefault(content_key, reaction_entry.id)

    resolved_interpretations = resolve_interpretation_assignments(
        session,
        request.interpretation_assignments,
        reactant_entries=[
            resolve_species_entry(session, p.species_entry, created_by=created_by)
            for p in request.reaction.reactants
        ]
        if request.interpretation_assignments
        else [],
        product_entries=[
            resolve_species_entry(session, p.species_entry, created_by=created_by)
            for p in request.reaction.products
        ]
        if request.interpretation_assignments
        else [],
        created_by=created_by,
        reaction_entry=reaction_entry,
    )

    # 2. Create kinetics record
    kinetics_create = resolve_kinetics_upload(
        session,
        request,
        reaction_entry_id=reaction_entry.id,
        warnings_out=warning_sink,
        created_by=created_by,
    )
    kinetics = persist_kinetics(session, kinetics_create, created_by=created_by)

    # 2b. Pressure-dependent falloff + third-body efficiencies.
    if request.falloff is not None:
        f = request.falloff
        session.add(
            KineticsFalloff(
                kinetics_id=kinetics.id,
                low_a=f.low_a,
                low_a_units=f.low_a_units,
                low_n=f.low_n,
                low_ea_kj_mol=f.low_ea_kj_mol,
                troe_alpha=f.troe_alpha,
                troe_t3=f.troe_t3,
                troe_t1=f.troe_t1,
                troe_t2=f.troe_t2,
                sri_a=f.sri_a,
                sri_b=f.sri_b,
                sri_c=f.sri_c,
                sri_d=f.sri_d,
                sri_e=f.sri_e,
                note=f.note,
            )
        )
    for tb in request.third_body_efficiencies:
        collider = resolve_species(session, tb.collider)
        session.add(
            KineticsThirdBodyEfficiency(
                kinetics_id=kinetics.id,
                collider_species_id=collider.id,
                efficiency=tb.efficiency,
            )
        )
    # The bath gas the rate states, if any (never inferred).
    persist_kinetics_bath_gas(
        session,
        kinetics,
        [
            (resolve_species_entry(session, bg.species_entry, created_by=created_by), bg.mole_fraction)
            for bg in request.bath_gas
        ],
    )
    # 2c. Standalone PLOG / Chebyshev fits.
    for entry in request.plog_entries:
        session.add(
            KineticsPlog(
                kinetics_id=kinetics.id,
                entry_index=entry.entry_index,
                pressure_bar=entry.pressure_bar,
                a=entry.a,
                a_units=entry.a_units,
                n=entry.n,
                ea_kj_mol=entry.ea_kj_mol,
            )
        )
    # A multi_plog term is a PLOG table of its own, numbered from 1; a plain PLOG record is term 0.
    for term_index, table in enumerate(request.plog_terms, start=1):
        for entry in table:
            session.add(
                KineticsPlog(
                    kinetics_id=kinetics.id,
                    term_index=term_index,
                    entry_index=entry.entry_index,
                    pressure_bar=entry.pressure_bar,
                    a=entry.a,
                    a_units=entry.a_units,
                    n=entry.n,
                    ea_kj_mol=entry.ea_kj_mol,
                )
            )
    # 2d. Sum-of-Arrhenius (Chemkin DUPLICATE) terms.
    for term in request.arrhenius_entries:
        session.add(
            KineticsArrheniusEntry(
                kinetics_id=kinetics.id,
                entry_index=term.entry_index,
                a=term.a,
                a_units=term.a_units,
                n=term.n,
                ea_kj_mol=(
                    convert_ea_to_kj_mol(term.reported_ea, term.reported_ea_units)
                    if term.reported_ea is not None
                    else None
                ),
            )
        )
    if request.chebyshev is not None:
        c = request.chebyshev
        session.add(
            KineticsChebyshev(
                kinetics_id=kinetics.id,
                n_temperature=c.n_temperature,
                n_pressure=c.n_pressure,
                tmin_k=c.tmin_k,
                tmax_k=c.tmax_k,
                pmin_bar=c.pmin_bar,
                pmax_bar=c.pmax_bar,
                coefficients=c.coefficients,
            )
        )
    if (
        request.falloff is not None
        or request.third_body_efficiencies
        or request.bath_gas
        or request.plog_entries
        or request.plog_terms
        or request.arrhenius_entries
        or request.chebyshev is not None
    ):
        session.flush()

    # 2e. Preserve the exact interpretations used to build a rate rather
    # than merely relying on species-level provenance inferred later.
    # Ownership was already validated in one pass above; this only writes.
    persist_interpretation_assignments(session, kinetics, resolved_interpretations)

    if request.tunneling_application is not None:
        persist_tunneling_application(
            session,
            kinetics,
            request.tunneling_application,
            reaction_entry=reaction_entry,
        )
    session.flush()

    # 3. Auto-resolve source calculations from energy_level_of_theory
    #    For each reaction participant, find the energy calculation at that LOT
    #    (a composite if there is one, else the SP) and link it. The level is
    #    stored on the row either way (``resolve_kinetics_upload``); this step
    #    only finds the calculations it names.
    if request.energy_level_of_theory is not None:
        lot = resolve_level_of_theory_ref(session, request.energy_level_of_theory)
        links: list[tuple[Calculation, KineticsCalculationRole]] = []
        # A bundle record is portable and carries no calculations, so a bundle import states the
        # level without being able to name them; it links all of them or none, never some, and
        # says so. The same goes when the found calculations contradict the declared level.
        unlinked_reason: str | None = None
        try:
            for participants, role in (
                (request.reaction.reactants, KineticsCalculationRole.reactant_energy),
                (request.reaction.products, KineticsCalculationRole.product_energy),
            ):
                for participant in participants:
                    species_entry = resolve_species_entry(
                        session, participant.species_entry, created_by=created_by
                    )
                    calc = _find_energy_calculation_for_species(
                        session, species_entry_id=species_entry.id, lot_id=lot.id
                    )
                    # H + H names one species twice: a (calculation, role) is linked once. The
                    # stoichiometry stays on the reaction's participants, not on the links.
                    if all((calc.id, role) != (other.id, other_role) for other, other_role in links):
                        links.append((calc, role))
        except EnergySourceLookupError as error:
            if require_energy_sources:
                raise
            unlinked_reason = "none" if error.reason == "none" else "ambiguous"
        if unlinked_reason is None:
            # The same rule the computed-reaction route applies to its linked energies.
            violation = kinetics_energy_level_violation([calc for calc, _role in links], lot)
            if violation is not None:
                if require_energy_sources:
                    raise violation
                unlinked_reason = "contradiction"
            else:
                warning_sink.extend(
                    one_electron_hf_warnings(
                        kinetics_one_electron_hf_substitutions([calc for calc, _role in links], lot),
                        lot,
                        field="energy_level_of_theory",
                    )
                )
        if unlinked_reason is not None:
            links = []
            warning_sink.append(
                UploadWarning.from_code(
                    field="energy_level_of_theory",
                    code="energy_level_stored_without_source_calculations",
                    context={"reason": unlinked_reason},
                )
            )
        for calc, role in links:
            session.add(
                KineticsSourceCalculation(
                    kinetics_id=kinetics.id, calculation_id=calc.id, role=role
                )
            )
        session.flush()

    note_anchor(session, "", SubmissionRecordType.kinetics, kinetics.id)
    apply_review_policy(
        session,
        targets=[
            RecordRef(SubmissionRecordType.kinetics, kinetics.id),
            RecordRef(SubmissionRecordType.reaction_entry, reaction_entry.id),
        ],
        policy=review_policy,
        created_by=created_by,
    )

    return kinetics
