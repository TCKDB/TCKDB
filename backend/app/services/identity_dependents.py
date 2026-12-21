"""Which identity records a submission links are also used by records outside it.

An identity record (a species entry, a reaction entry, a conformer group, ...)
is deduplicated and shared: several deposits hang results on the same row. A
review transition that follows one submission (its rejection, or its
deprecation when a correction is approved) must not move an identity record
that something outside the submission still uses.

"Uses" is read from the schema, not from which route linked what:

* another submission's ``submission_record_link`` to the record, unless that
  submission is rejected,
* a release selection that names the record as its candidate or its subject, or
* a row that references the record and whose owning record this submission does
  not link (a thermo record of the entry, a reaction entry the species
  participates in, a kinetics record naming it as bath gas, ...), unless the
  owning record is rejected. What holds the record is the owner's own review
  status: an owner that is not rejected holds it, whichever submissions link
  the owner, a rejected one among them. An owning identity record that no
  submission links at all counts only if it is used outside the submission in
  turn.

:data:`IDENTITY_REFERENCES` lists every referencing foreign-key column with the
record that owns the referencing row. :data:`IDENTITY_ATTRIBUTE_COLUMNS` lists
the foreign-key columns that describe the identity record itself and so are not
uses of it. A table can also point at a record with a ``(record type, record
id)`` pair and no foreign key: :data:`TYPED_POINTER_USES` lists the pairs that
are uses and :data:`TYPED_POINTER_ANNOTATIONS` the ones that annotate the record
(its review row, its warnings, its link). ``tests/services/test_identity_dependents.py``
reads the ORM metadata and fails on a foreign key to an identity table, or a
record-type column, that is in none of the lists. A pointer kept some other way
(a bare id in JSON, say) is not seen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import ColumnElement, FromClause, exists, literal, or_, select, text, union
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models.common import RecordReviewStatus, SubmissionRecordType, SubmissionStatus
from app.db.models.record_review import RecordReview
from app.db.models.submission import Submission, SubmissionRecordLink
from app.services.record_review import RecordRef

T = SubmissionRecordType

#: The deduplicated "what a thing is" record types a submission can link.
IDENTITY_RECORD_TYPES: frozenset[SubmissionRecordType] = frozenset(
    {
        T.species,
        T.species_entry,
        T.conformer_group,
        T.reaction,
        T.reaction_entry,
        T.transition_state,
        T.transition_state_entry,
    }
)


@dataclass(frozen=True)
class IdentityReference:
    """One column that references an identity table, and the record that owns the row.

    The owner is ``owner_column`` of the referencing table, or, with
    ``through = (local_column, parent_table, parent_owner_column)``, a column of
    the parent row the referencing row belongs to.
    """

    table: str
    column: str
    owner_type: SubmissionRecordType
    owner_column: str = "id"
    through: tuple[str, str, str] | None = None


def _own(table: str, column: str, owner_type: SubmissionRecordType) -> IdentityReference:
    """The referencing row is itself a record."""
    return IdentityReference(table, column, owner_type)


def _child(table: str, column: str, owner_type: SubmissionRecordType, owner_column: str) -> IdentityReference:
    """The referencing row belongs to the record its ``owner_column`` names."""
    return IdentityReference(table, column, owner_type, owner_column)


#: Every use of an identity record: ``identity type -> referencing columns``.
IDENTITY_REFERENCES: dict[SubmissionRecordType, tuple[IdentityReference, ...]] = {
    T.species: (
        _own("species_entry", "species_id", T.species_entry),
        _child("reaction_participant", "species_id", T.reaction, "reaction_id"),
        _child("kinetics_third_body_efficiency", "collider_species_id", T.kinetics, "kinetics_id"),
    ),
    T.species_entry: (
        _own("conformer_group", "species_entry_id", T.conformer_group),
        _own("calculation", "species_entry_id", T.calculation),
        _own("statmech", "species_entry_id", T.statmech),
        _own("thermo", "species_entry_id", T.thermo),
        _own("transport", "species_entry_id", T.transport),
        _own("applied_energy_correction", "target_species_entry_id", T.applied_energy_correction),
        _own("molecular_property_observation", "species_entry_id", T.molecular_property_observation),
        _child("reaction_entry_structure_participant", "species_entry_id", T.reaction_entry, "reaction_entry_id"),
        _child("kinetics_bath_gas", "species_entry_id", T.kinetics, "kinetics_id"),
        _child("network_species", "species_entry_id", T.network, "network_id"),
        IdentityReference(
            "network_state_participant",
            "species_entry_id",
            T.network,
            through=("state_id", "network_state", "network_id"),
        ),
        _child("network_solve_bath_gas", "species_entry_id", T.network_solve, "solve_id"),
        _child("network_solve_energy_transfer", "collider_species_entry_id", T.network_solve, "solve_id"),
        _child("network_solve_state_energy_source", "species_entry_id", T.network_solve, "solve_id"),
        _child("network_solve_transport", "species_entry_id", T.network_solve, "solve_id"),
        _child("structure_determination_source", "species_entry_id", T.calculation, "calculation_id"),
    ),
    T.conformer_group: (
        _own("conformer_observation", "conformer_group_id", T.conformer_observation),
        _own("thermo", "target_conformer_group_id", T.thermo),
        _child("statmech_model_declaration", "conformer_group_id", T.statmech, "statmech_id"),
        IdentityReference(
            "statmech_model_member",
            "conformer_group_id",
            T.statmech,
            through=("declaration_id", "statmech_model_declaration", "statmech_id"),
        ),
    ),
    T.reaction: (_own("reaction_entry", "reaction_id", T.reaction_entry),),
    T.reaction_entry: (
        _own("transition_state", "reaction_entry_id", T.transition_state),
        _own("kinetics", "reaction_entry_id", T.kinetics),
        _own("applied_energy_correction", "target_reaction_entry_id", T.applied_energy_correction),
        _child("network_reaction", "reaction_entry_id", T.network, "network_id"),
        IdentityReference(
            "network_channel_microreaction",
            "reaction_entry_id",
            T.network,
            through=("channel_id", "network_channel", "network_id"),
        ),
        _child("network_solve_channel_barrier", "reaction_entry_id", T.network_solve, "solve_id"),
    ),
    T.transition_state: (_own("transition_state_entry", "transition_state_id", T.transition_state_entry),),
    T.transition_state_entry: (
        _own("calculation", "transition_state_entry_id", T.calculation),
        _own("statmech", "transition_state_entry_id", T.statmech),
        _own("applied_energy_correction", "target_transition_state_entry_id", T.applied_energy_correction),
        _child("kinetics_determination", "target_transition_state_entry_id", T.reaction_entry, "reaction_entry_id"),
        _child("kinetics_interpretation_assignment", "transition_state_entry_id", T.kinetics, "kinetics_id"),
        _child("kinetics_tunneling_application", "transition_state_entry_id", T.kinetics, "kinetics_id"),
        IdentityReference(
            "network_channel_microreaction",
            "transition_state_entry_id",
            T.network,
            through=("channel_id", "network_channel", "network_id"),
        ),
        _child("network_solve_channel_barrier", "transition_state_entry_id", T.network_solve, "solve_id"),
        _child("structure_determination_source", "transition_state_entry_id", T.calculation, "calculation_id"),
    ),
}

#: Columns that reference an identity table from a row describing that same
#: identity record (its names, merge pointers, curation overlay, content), so
#: the row is not another record using it.
IDENTITY_ATTRIBUTE_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        # Merge pointers and merge bookkeeping.
        ("species", "merged_into_species_id"),
        ("species_entry", "merged_into_species_entry_id"),
        ("conformer_group", "merged_into_conformer_group_id"),
        ("chem_reaction", "merged_into_chem_reaction_id"),
        ("conformer_group_merge_pending", "species_entry_id"),
        ("conformer_group_merge_pending", "absorbed_conformer_group_id"),
        ("conformer_group_merge_pending", "kept_conformer_group_id"),
        # Names and the curation overlay.
        ("species_name", "species_id"),
        ("species_entry_review", "species_entry_id"),
        ("conformer_selection", "conformer_group_id"),
        ("transition_state_selection", "transition_state_id"),
        # The identity record's own content.
        ("reaction_participant", "reaction_id"),
        ("reaction_entry_structure_participant", "reaction_entry_id"),
        ("reaction_atom_map", "reaction_entry_id"),
        ("reaction_atom_map", "transition_state_entry_id"),
        ("transition_state_validation_evidence", "transition_state_entry_id"),
        # The families derived for the entry from those contents: recomputable, and not a use of the entry.
        ("reaction_entry_family_derivation", "reaction_entry_id"),
        ("reaction_entry_derived_family", "reaction_entry_id"),
        ("reaction_entry_derived_family", "transition_state_entry_id"),
        # Claims about the record; the calculations they rest on are counted
        # through ``calculation`` and ``structure_determination_source``.
        ("structure_determination", "species_entry_id"),
        ("structure_determination", "transition_state_entry_id"),
        # A determination is content of its reaction entry; the kinetics records
        # that are fits of it are counted through ``kinetics.reaction_entry_id``.
        ("kinetics_determination", "reaction_entry_id"),
    }
)

#: ``(table, record type column, record id column)`` pointers that are uses of
#: the record they name. The row has no owning record, so it always counts.
#: A selection's candidate is a result record today; its subject is an identity record.
TYPED_POINTER_USES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("release_selection", "record_type", "record_id"),
        ("release_selection", "subject_type", "subject_id"),
    }
)

#: Typed pointers that annotate the record they name and are not uses of it.
#: ``submission_record_link`` is here because the lookup reads it directly.
#: ``record_deletion.subject_type`` goes with a public ref, not an id.
TYPED_POINTER_ANNOTATIONS: frozenset[tuple[str, str, str | None]] = frozenset(
    {
        ("submission_record_link", "record_type", "record_id"),
        ("record_review", "record_type", "record_id"),
        ("submission_approval_sample_record", "record_type", "record_id"),
        ("record_machine_review", "record_type", "record_id"),
        ("machine_review_curator_task", "record_type", "record_id"),
        ("record_source_task", "record_type", "record_id"),
        ("record_source_task", "source_type", "source_id"),
        ("record_source_task", "via_type", "via_id"),
        ("machine_review_lesson", "record_type", None),
        ("record_reproducibility_assessment", "record_type", "record_id"),
        ("deposit_warning", "record_type", "record_id"),
        ("accepted_science_repair_change", "record_type", "record_id"),
        ("scientific_record_supersession", "record_type", "superseded_record_id"),
        ("record_deletion", "record_type", "record_id"),
        ("record_deletion", "subject_type", None),
    }
)

_RecordKey = tuple[SubmissionRecordType, int]


def _owner(reference: IdentityReference) -> tuple[FromClause, ColumnElement[int], ColumnElement[int]]:
    """``(from clause, owner id column, referencing column)`` for one reference, freshly aliased."""
    table = Base.metadata.tables[reference.table].alias()
    if reference.through is None:
        return table, table.c[reference.owner_column], table.c[reference.column]
    local_column, parent_name, parent_owner_column = reference.through
    parent = Base.metadata.tables[parent_name].alias()
    joined = table.join(parent, table.c[local_column] == parent.c.id)
    return joined, parent.c[parent_owner_column], table.c[reference.column]


def _is_rejected(record_type: SubmissionRecordType, record_id: ColumnElement[int]) -> ColumnElement[bool]:
    """Whether the record's review row says ``rejected``; a record without a review row is not."""
    review = RecordReview.__table__.alias()
    return exists(
        select(literal(1))
        .select_from(review)
        .where(
            review.c.record_type == record_type,
            review.c.record_id == record_id,
            review.c.status == RecordReviewStatus.rejected,
        )
    )


def _linked_by_any_submission(record_type: SubmissionRecordType, record_id: ColumnElement[int]) -> ColumnElement[bool]:
    """Whether any submission links the record, whatever the submission's status.

    The record's own review status decides whether it holds what it references (see ``_uses``); a link only
    separates a deposited record from one a route created without linking it.
    """
    link = SubmissionRecordLink.__table__.alias()
    return exists(
        select(literal(1))
        .select_from(link)
        .where(link.c.record_type == record_type, link.c.record_id == record_id)
    )


def _uses(
    record_type: SubmissionRecordType,
    members: dict[SubmissionRecordType, set[int]],
    path: frozenset[SubmissionRecordType],
) -> list[tuple[FromClause, ColumnElement[int], list[ColumnElement[bool]]]]:
    """One ``(from clause, referencing column, conditions)`` per use of ``record_type`` by a non-member.

    An owner that is an identity record no submission links counts only when it
    is used outside in turn, so a row a route created without linking it does
    not hold the record by itself. ``path`` stops the descent at an identity
    type already on it; such an owner counts.
    """
    uses = []
    for reference in IDENTITY_REFERENCES[record_type]:
        source, owner_id, referencing = _owner(reference)
        owner_type = reference.owner_type
        conditions: list[ColumnElement[bool]] = [
            owner_id.not_in(members.get(owner_type, set())),
            ~_is_rejected(owner_type, owner_id),
        ]
        if owner_type in IDENTITY_RECORD_TYPES and owner_type not in path:
            conditions.append(
                or_(
                    _linked_by_any_submission(owner_type, owner_id),
                    *(
                        exists(select(literal(1)).select_from(nested).where(column == owner_id, *nested_conditions))
                        for nested, column, nested_conditions in _uses(owner_type, members, path | {owner_type})
                    ),
                )
            )
        uses.append((source, referencing, conditions))
    for table_name, type_column, id_column in sorted(TYPED_POINTER_USES):
        pointer = Base.metadata.tables[table_name].alias()
        uses.append((pointer, pointer.c[id_column], [pointer.c[type_column] == record_type]))
    return uses


def identity_records_held_by_many(session: Session, keys: Iterable[_RecordKey]) -> dict[_RecordKey, set[_RecordKey]]:
    """The identity records each of ``keys`` references, each as ``(record type, id)``; a key that holds none is absent.

    The inverse of :data:`IDENTITY_REFERENCES`: every referencing column whose owner is the key's record, followed to
    the identity record it names. Only identity records the owner itself references; the lookup does not descend.
    One statement per referencing column whose owner type is among ``keys``, whatever their number.
    """
    ids: dict[SubmissionRecordType, set[int]] = {}
    for record_type, record_id in keys:
        ids.setdefault(record_type, set()).add(record_id)
    held: dict[_RecordKey, set[_RecordKey]] = {}
    for identity_type, references in IDENTITY_REFERENCES.items():
        for reference in references:
            owners = ids.get(reference.owner_type)
            if not owners:
                continue
            source, owner_id, referencing = _owner(reference)
            statement = (
                select(owner_id, referencing)
                .select_from(source)
                .where(owner_id.in_(owners), referencing.is_not(None))
                .distinct()
            )
            for owner, value in session.execute(statement):
                held.setdefault((reference.owner_type, owner), set()).add((identity_type, value))
    return held


def identity_records_held_by(session: Session, *, record_type: SubmissionRecordType, record_id: int) -> set[_RecordKey]:
    """The identity records the record references, each as ``(record type, id)``; see :func:`identity_records_held_by_many`."""
    return identity_records_held_by_many(session, [(record_type, record_id)]).get((record_type, record_id), set())


def identity_records_in_use(
    session: Session,
    *,
    submission_id: int,
    targets: Iterable[RecordRef],
) -> set[_RecordKey]:
    """The identity records among ``targets`` that something outside the submission uses.

    ``targets`` are the submission's linked records. A use is another
    submission's link, a release selection, or a referencing row whose owner the
    submission does not link; a rejected submission's link and a rejected owner
    are not uses. A record found in use stops counting as the submission's own, so the
    records it references are kept with it (a species entry with its conformer
    group); the lookup repeats until nothing more is found.

    One query per identity type present, per pass: a union of one select per
    referencing column, each filtered to the type's linked ids. A pass after the
    first only finds records referenced by ones the pass before it found, so
    there are at most as many passes as the identity hierarchy is deep.
    """
    members: dict[SubmissionRecordType, set[int]] = {}
    for target in targets:
        members.setdefault(target.record_type, set()).add(target.record_id)
    in_use: set[_RecordKey] = set()
    # Many small subqueries: JIT compilation costs far more than the statements take to run.
    session.execute(text("SET LOCAL jit = off"))
    while True:
        current = {
            member_type: {i for i in member_ids if (member_type, i) not in in_use}
            for member_type, member_ids in members.items()
        }
        found: set[_RecordKey] = set()
        for record_type in IDENTITY_RECORD_TYPES:
            ids = current.get(record_type)
            if not ids:
                continue
            link = SubmissionRecordLink.__table__.alias()
            linking = Submission.__table__.alias()
            selects = [
                select(link.c.record_id)
                .select_from(link.join(linking, linking.c.id == link.c.submission_id))
                .where(
                    link.c.record_type == record_type,
                    link.c.record_id.in_(ids),
                    link.c.submission_id != submission_id,
                    linking.c.status != SubmissionStatus.rejected,
                )
            ]
            for source, referencing, conditions in _uses(record_type, current, frozenset({record_type})):
                selects.append(select(referencing).select_from(source).where(referencing.in_(ids), *conditions))
            for (record_id,) in session.execute(union(*selects)):
                found.add((record_type, record_id))
        if not found:
            return in_use
        in_use |= found


__all__ = [
    "IDENTITY_ATTRIBUTE_COLUMNS",
    "IDENTITY_RECORD_TYPES",
    "IDENTITY_REFERENCES",
    "TYPED_POINTER_ANNOTATIONS",
    "TYPED_POINTER_USES",
    "IdentityReference",
    "identity_records_held_by",
    "identity_records_held_by_many",
    "identity_records_in_use",
]
