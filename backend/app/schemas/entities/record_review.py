"""Pydantic schemas for the record-review (per-record trust state) API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.db.models.common import (
    MachineReviewSeverity,
    MachineReviewStatus,
    RecordReviewEventKind,
    RecordReviewStatus,
    SpeciesEntryStateKind,
    StationaryPointKind,
    StereoResolution,
    SubmissionRecordType,
)
from app.schemas.common import (
    SchemaBase,
    TimestampedCreatedByReadSchema,
)
from app.schemas.entities.submission import SubmissionKeptRecordRead
from app.schemas.reads.evidence_gaps import EvidenceGapRead, evidence_gap_reads
from app.schemas.reads.scientific_check_results import ScientificCheckResultRead
from app.schemas.reads.scientific_entry_facets import EntryFacetFields


class RecordReviewRead(TimestampedCreatedByReadSchema):
    """Read schema for one ``record_review`` row."""

    record_type: SubmissionRecordType
    record_id: int
    #: The handle the archive is addressed by, resolved at read time.
    #:
    #: ``record_id`` alone names a row and nothing a reader can use: it
    #: cannot be pasted into a URL, quoted in an issue, or looked up
    #: through any public route. A review queue whose whole job is "go and
    #: look at this record" is unusable without this field, which is why
    #: it is resolved here rather than left to the client.
    #:
    #: ``None`` for either of the two reasons a record cannot be named:
    #: its table has no ``public_ref`` column
    #: (``applied_energy_correction``), or the row is gone. The same
    #: contract ``AdminCuratorTaskResponse.record_public_ref`` carries.
    #:
    #: The ``description`` is not a duplicate of the above: these ``#:``
    #: comments reach a reader of this file, and the description is what
    #: reaches a reader of the published OpenAPI, who has neither this
    #: source nor any other statement of when the field is null.
    record_public_ref: str | None = Field(
        default=None,
        description=(
            "The public handle naming this record, resolved at read time. "
            "Null when the record cannot be named: its table has no "
            "public_ref column (applied_energy_correction), or the row "
            "does not exist. Prefer this over record_id, which is an "
            "internal row id and resolves through no public route."
        ),
    )
    #: Where this record can be *seen*, when it has no page of its own.
    #:
    #: ``record_public_ref`` names the record; these two say where to go and
    #: look at it. Six record types are rendered only inside their parent --
    #: thermo and statmech on the species entry page, kinetics and transition
    #: states on the reaction entry page -- so for those a ref addresses no
    #: route and a review queue built on the ref alone can point at nothing.
    #:
    #: The pair moves together on purpose. A ref with no type cannot be turned
    #: into a link, because the ``spc_``/``rxn_`` prefixes are a naming
    #: convention and not a contract a client may parse; a type with no ref
    #: names nothing. Either both are set or both are null.
    #:
    #: This is the record's owner in the schema (``thermo.species_entry_id``
    #: and its siblings), NOT a statement about which client can display what.
    #: Types that are perfectly addressable on their own carry it too, and a
    #: client that can already open the record simply prefers the record.
    #:
    #: Null is a NORMAL answer, not a failure, and it has exactly four causes.
    #: They are listed canonically in
    #: :mod:`app.services.record_containers` (``container-null-causes``); the
    #: ``description`` below restates the same four, in the same order, and
    #: must not drift from them.
    #:
    #: The ``description`` is not a duplicate of this comment: it is what
    #: reaches a reader of the published OpenAPI, who has neither this source
    #: nor any other statement of when the field is null.
    container_type: SubmissionRecordType | None = Field(
        default=None,
        description=(
            "The record type of the record this one belongs to and is "
            "displayed inside, e.g. species_entry for a thermo or statmech, "
            "reaction_entry for a kinetics or transition state. Null for any "
            "of four reasons, all of them normal answers rather than errors: "
            "the record type has no owning parent (species, reaction and "
            "network are roots of their own trees); the record itself does "
            "not exist; the record names no owner (not reachable for any "
            "type, since every owning key is NOT NULL or covered by an "
            "exclusive-or constraint); or the owner does not exist. Always "
            "null or non-null together with container_ref."
        ),
    )
    container_ref: str | None = Field(
        default=None,
        description=(
            "The public handle naming the record given by container_type, "
            "resolved at read time. This is what to open to see a record "
            "that has no page of its own: an applied_energy_correction "
            "cannot be named at all, but 'a correction on species entry "
            "spc_...' still says where to look. Null under exactly the "
            "conditions container_type is null."
        ),
    )
    status: RecordReviewStatus
    #: Whether the reading actor may approve this record; set on the review queue only.
    actor_may_approve: bool | None = Field(
        default=None,
        description=(
            "Whether the signed-in reader may approve this record: false when "
            "the self-approval rule would refuse them (record_self_approval). "
            "Present on the review queue only; null on an approved or "
            "rejected row and on every other route."
        ),
    )
    evidence_gaps: list[EvidenceGapRead] = Field(
        default_factory=list,
        description=(
            "What this statmech, thermo, kinetics, transport or network solve record leaves unstated that "
            "approval needs, each with its field and TCKDB's sentence. A record with a gap cannot be approved "
            "until the field is stated. Empty for a record with no gap and for any other record type."
        ),
    )
    submission_id: int | None = None
    reviewed_by: int | None = None
    reviewed_at: datetime | None = None
    first_approved_at: datetime | None = None
    note: str | None = None

    @field_validator("evidence_gaps", mode="before")
    @classmethod
    def _gap_codes(cls, value):
        return evidence_gap_reads(value) if value and isinstance(value[0], str) else (value or [])


class RecordReviewStatusChangeRead(RecordReviewRead):
    """A review row after a status change.

    ``superseded_records_kept`` lists the replaced records an approval left approved because the approved record
    rests on them, by public ref.
    """

    superseded_records_kept: list[SubmissionKeptRecordRead] = Field(default_factory=list)


class RecordReviewSetStatusRequest(SchemaBase):
    """Payload for a curator manually setting a record's review status."""

    status: RecordReviewStatus
    submission_id: int | None = None
    note: str | None = Field(default=None)


class RecordReviewCheckRequest(SchemaBase):
    """Payload for a curator marking one record checked."""

    note: str | None = Field(default=None)


class RecordReviewCheckRead(SchemaBase):
    """One ``checked`` event: the record, who marked it checked and when. The record's status is unchanged."""

    record_type: SubmissionRecordType
    record_id: int
    record_ref: str | None = Field(
        default=None,
        description="The record's public ref; null for a record type that has none.",
    )
    checked_by: int
    checked_at: datetime


class RecordReviewEventRead(SchemaBase):
    """One event of a record's review history: what happened, to which status, by whom and when."""

    event_kind: RecordReviewEventKind
    from_status: RecordReviewStatus | None = Field(
        default=None, description="The status before a status change; null for any other event."
    )
    to_status: RecordReviewStatus | None = Field(
        default=None, description="The status after a status change, or the first status; null for any other event."
    )
    actor_user_id: int | None = Field(
        default=None, description="The user who acted; null for an event the system wrote."
    )
    note: str | None = Field(default=None, description="The reason given with the event, if any.")
    created_at: datetime


class ReviewQueueSubjectChemistry(SchemaBase):
    """Best-effort chemistry context for a review-queue subject block.

    Every field is independently optional. A ``None`` here is never a
    failure to compute -- it is one of two honest facts: this subject type
    carries no such axis at all (a conformer group has no stereo label to
    report, ever), or the value genuinely was never recorded (a
    transition-state entry's ``unmapped_smiles`` is optional and often
    absent). See :mod:`app.services.review_queue` for which subject types
    populate which fields and why.
    """

    formula: str | None = Field(
        default=None,
        description=(
            "Hill-notation molecular formula, derived by the RDKit "
            "cartridge from the subject's own identity SMILES -- "
            "species.smiles for a species_entry subject, "
            "transition_state_entry.unmapped_smiles for a "
            "transition_state_entry subject. Null when the subject type "
            "has no such column, the SMILES was never recorded, or it "
            "failed to parse."
        ),
    )
    multiplicity: int | None = Field(
        default=None,
        description="Spin multiplicity (2S+1) of the subject, when it has one.",
    )
    species_entry_kind: StationaryPointKind | None = None
    electronic_state_kind: SpeciesEntryStateKind | None = None
    electronic_state_label: str | None = None
    term_symbol: str | None = None
    stereo_label: str | None = None
    stereo_descriptor: str | None = Field(
        default=None,
        description=(
            "The species entry's stereo key, null only for an achiral species. `stereo_label` is "
            "its display text and is null while nothing is resolved, which must not be read as achiral."
        ),
    )
    stereo_resolution: StereoResolution | None = None
    isotope_key: str | None = None
    unmapped_smiles: str | None = Field(
        default=None,
        description=(
            "The transition-state entry's OWN structural SMILES, as "
            "deposited -- never null merely because `formula` is null. "
            "The two can disagree: a depositor can record a "
            "reaction-shaped string (e.g. '[CH3].[H]>>C') that the RDKit "
            "single-molecule parser rejects, which leaves `formula` null "
            "while this field is set. A client should use this to tell "
            "'nothing was ever recorded' (both null) apart from "
            "'recorded, but no formula could be derived from it' (this "
            "set, formula null) -- the two are different facts and read "
            "as different sentences. Always null for a species_entry "
            "subject, which has no analogous raw-text fallback."
        ),
    )
    canonical_smiles: str | None = Field(
        default=None,
        description=(
            "The species' canonical SMILES. Set for species_entry subjects; null for every other subject type, "
            "including transition states, which have no canonical SMILES."
        ),
    )


class ReviewQueueReactionParticipantRead(SchemaBase, EntryFacetFields):
    """One participant in a reaction_entry subject's own equation, with the facets that tell two entries apart."""

    species_entry_ref: str
    species_entry_label: str | None = None
    smiles: str
    formula: str | None = None
    stoichiometry: int
    participant_index: int


class ReviewQueueReactionEquation(SchemaBase):
    """A reaction_entry subject's own chemistry: the equation itself.

    A reaction_entry has no formula -- it is not one molecule -- so this
    is what fills the role `chemistry` plays for a species_entry or
    transition_state_entry subject. Field names match
    `frontend/src/domain/reactionEquation.ts`'s `EquationParticipantInput`
    exactly so the client's existing `<ReactionEquation>` component (the
    same one the reaction entry page renders) draws this one directly,
    rather than a second reaction-equation vocabulary being invented here.
    """

    reactants: list[ReviewQueueReactionParticipantRead]
    products: list[ReviewQueueReactionParticipantRead]


class ReviewQueueMachineFindingsRead(SchemaBase):
    """What the machine reviewer last said about one record, and the open work on it.

    ``status`` is ``not_run`` (with zero counts and no ids) when no review has
    mapped a finding to this record: a record is judged only by findings that
    name it, never by a sibling's or the submission's. ``open_task_ids`` are the
    curator tasks on the record in an open state, sorted.
    """

    status: MachineReviewStatus
    highest_severity: MachineReviewSeverity | None = None
    findings_count: int = 0
    reviewed_at: datetime | None = None
    open_task_count: int = 0
    open_task_ids: list[int] = Field(default_factory=list)


class ReviewQueueDepositWarningRead(SchemaBase):
    """One deposit warning on a queue record, in TCKDB's words: rendered from the code, never the depositor's text."""

    code: str = Field(description="The warning's machine-readable code. Match on this, never on message.")
    message: str = Field(description="TCKDB's sentence for the code and the values that triggered it.")
    field: str = Field(
        description="The payload path the warning is about, with every depositor key replaced by [*]."
    )
    register_entry: int | None = Field(
        default=None, description="The scientific check register entry number of the code, when it has one."
    )


class ReviewQueueRecordRead(RecordReviewRead):
    """A queue record: the review row plus its machine-review summary, deposit warnings and check results."""

    machine_findings: ReviewQueueMachineFindingsRead
    deposit_warnings: list[ReviewQueueDepositWarningRead] = Field(
        description=(
            "The deposit warnings that are current on this record, each in TCKDB's words. Empty for a record "
            "with none. A warning has no severity: every current one counts."
        )
    )
    scientific_checks: list[ScientificCheckResultRead] = Field(
        description=(
            "The latest result of each single-record scientific check that applies to this record's type. A "
            "check that has no stored result reads not_run with code never_run. Empty for a record type no "
            "check applies to."
        )
    )
    flagged: bool = Field(
        description=(
            "True when the record has a current deposit warning, a scientific check that found a disagreement, "
            "or a named evidence gap. It is what order=flagged_first lists first."
        )
    )


class ReviewQueueSubjectRead(SchemaBase):
    """One subject block: the record a reviewer judges as one unit, and
    every review row nested under it.

    ``subject_type``/``subject_ref`` are NOT the same null contract as
    ``container_type``/``container_ref`` on :class:`RecordReviewRead`.
    Three shapes, not two:

    * both set -- the ordinary case, a named, addressable subject;
    * both null -- the orphan case: a record with no public ref of its
      own whose container also could not be resolved (see
      :mod:`app.services.review_queue`'s ``SubjectKey`` docstring) --
      still one block, just one this page cannot link anywhere;
    * ``subject_type`` set, ``subject_ref`` null -- a review row of a type
      that is unconditionally its OWN subject (see
      :mod:`app.services.review_queue`'s ``_SELF_SUBJECT_TYPES`` and the
      module docstring's container-is-the-subject exception --
      ``species_entry``, ``transition_state_entry`` and ``reaction_entry``
      as of this writing, but read the set, not this list: it is stated
      as a rule rather than enumerated here on purpose, after the
      enumeration went stale the last time this file named the set by
      hand) whose OWN record has since been deleted. Such a type has
      nowhere else for its subject identity to fall back to, so losing
      the record loses the ref but not the type.

    A client must therefore treat ``subject_ref is None`` as "cannot
    link", exactly as for the orphan case, but must not infer from a null
    ref that ``subject_type`` is null too.
    """

    subject_type: SubmissionRecordType | None = None
    subject_ref: str | None = None
    chemistry: ReviewQueueSubjectChemistry
    #: Set only for a `reaction_entry` subject whose participants could be
    #: resolved. `chemistry` above is a species/TS-shaped fact and does
    #: not apply to a reaction, which is not one molecule; this is what
    #: names a reaction_entry subject instead, the same way `chemistry`
    #: names a species_entry or transition_state_entry one.
    reaction: ReviewQueueReactionEquation | None = None
    records: list[ReviewQueueRecordRead]


class ReviewQueueReferenceTierRead(SchemaBase):
    """The records matching the filter that the queue does not list.

    A statmech, thermo, kinetics, transport or network solve record that is
    not backed by calculations with output files for every required role, or
    that carries a named evidence gap and is not approved yet, cannot be
    approved, so ``subjects`` leaves it out. ``not_shown`` counts those
    records; ``include_with`` is the query that lists them.
    """

    not_shown: int
    include_with: Literal["include_reference=true"] = "include_reference=true"
    counted: Literal["records"] = "records"


class ReviewQueuePageRead(SchemaBase):
    """One page of the subject-grouped review queue.

    With ``include_reference=true`` the records the queue leaves out are
    listed under ``reference_subjects``, paged by the same ``offset`` and
    ``limit`` and never mixed into ``subjects``; they can be rejected or
    deprecated, not approved.

    ``offset``/``limit`` count SUBJECTS. ``subject_total`` and
    ``record_total`` are computed over every row matching the filter, not
    just this page -- both are honest counts, never estimates, because
    building this page required reading every matching row to know where
    the subject boundaries fall. See :func:`app.services.review_queue.
    list_review_queue`.
    """

    subjects: list[ReviewQueueSubjectRead]
    subject_total: int
    record_total: int
    offset: int
    limit: int
    reference_tier: ReviewQueueReferenceTierRead
    reference_subjects: list[ReviewQueueSubjectRead] | None = None
    reference_subject_total: int | None = None
