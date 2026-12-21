"""Serializing a selected scientific record and its candidates for a release.

A dataset release has to ship numbers a reader can actually use. Emitting only
the ``thermo`` row without its NASA polynomial, or the ``kinetics`` row without
its Arrhenius parameters, would produce a checksummed file that is
scientifically empty.

Which child tables carry a record's *values* is stated explicitly in
:data:`RECORD_VALUE_TABLES` rather than discovered by walking foreign keys.
Generic FK traversal was tried and rejected: from ``statmech`` it reaches
``thermo`` (a sibling product, not a part of statmech), and from
``transition_state_entry`` it reaches the entire calculation graph. An explicit
map is bounded, reviewable, and says what a maintainer means. A test asserts it
covers every selectable record type.

Internal integer keys are stripped using the same predicate the public read API
uses (:func:`app.services.scientific_read.internal_ids.is_internal_id_key`), so
a release artifact addresses records the same way every other public surface
does: by public ref.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy import Table, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.dataset_release import SELECTABLE_RECORD_TYPES
from app.db.models.kinetics import Kinetics
from app.db.models.network_pdep import NetworkSolve
from app.db.models.record_review import RecordReview
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.db.models.transition_state import TransitionStateEntry
from app.db.models.transport import Transport
from app.services.evidence_basis import PRODUCT_RECORD_TYPES
from app.services.scientific_read.internal_ids import is_internal_id_key
from app.services.scientific_read.reference_tier import is_reference_tier


@dataclass(frozen=True)
class ChildTable:
    """One table holding part of a record's scientific value.

    ``fk_column`` is the column pointing back at the parent row. ``children``
    nests one further level for genuinely nested value structures (torsion →
    torsion definition, network kinetics → its Chebyshev/PLOG parameters).
    """

    table: str
    fk_column: str
    children: tuple["ChildTable", ...] = field(default=())


#: Table + column identifying the record itself, per selectable record type.
RECORD_TABLES: dict[SubmissionRecordType, str] = {
    SubmissionRecordType.thermo: "thermo",
    SubmissionRecordType.statmech: "statmech",
    SubmissionRecordType.transport: "transport",
    SubmissionRecordType.kinetics: "kinetics",
    SubmissionRecordType.network_solve: "network_solve",
    SubmissionRecordType.transition_state_entry: "transition_state_entry",
}


#: The value-bearing children of each selectable record type.
RECORD_VALUE_TABLES: dict[SubmissionRecordType, tuple[ChildTable, ...]] = {
    SubmissionRecordType.thermo: (
        ChildTable("thermo_nasa", "thermo_id"),
        ChildTable("thermo_nasa9_interval", "thermo_id"),
        ChildTable("thermo_wilhoit", "thermo_id"),
        ChildTable("thermo_point", "thermo_id"),
        ChildTable("thermo_source_calculation", "thermo_id"),
        # Group-additivity provenance. Without this a GA-*estimated* thermo
        # ships in a citable release looking exactly like a computed one, with
        # no indication that it is an estimate and no record of which Benson
        # groups produced it — the single most misleading thing a curated
        # thermochemistry release could do.
        ChildTable(
            "applied_group_additivity",
            "thermo_id",
            children=(
                ChildTable(
                    "applied_group_additivity_component",
                    "applied_group_additivity_id",
                ),
            ),
        ),
    ),
    SubmissionRecordType.statmech: (
        ChildTable("statmech_electronic_level", "statmech_id"),
        ChildTable(
            "statmech_torsion",
            "statmech_id",
            children=(ChildTable("statmech_torsion_definition", "torsion_id"),),
        ),
        ChildTable("statmech_source_calculation", "statmech_id"),
        # The model this record declares it supplies: scope, attribution, recipe, ensemble members and the sources each
        # part rests on. It is scientific content of the record, so a released record without it would read as one that
        # never stated its model. Members are cited by ref: a member is another statmech record of the same species
        # entry, shipped as its own candidate, and citing it here does not select or endorse it.
        ChildTable(
            "statmech_model_declaration",
            "statmech_id",
            children=(
                ChildTable("statmech_model_member", "declaration_id"),
                ChildTable("statmech_model_source", "declaration_id"),
            ),
        ),
    ),
    SubmissionRecordType.transport: (
        ChildTable("transport_source_calculation", "transport_id"),
    ),
    SubmissionRecordType.kinetics: (
        ChildTable("kinetics_arrhenius_entry", "kinetics_id"),
        ChildTable("kinetics_chebyshev", "kinetics_id"),
        ChildTable("kinetics_plog", "kinetics_id"),
        ChildTable("kinetics_falloff", "kinetics_id"),
        ChildTable("kinetics_third_body_efficiency", "kinetics_id"),
        ChildTable("kinetics_bath_gas", "kinetics_id"),
        ChildTable("kinetics_barrierless_treatment", "kinetics_id"),
        ChildTable("kinetics_artifact", "kinetics_id"),
        ChildTable("kinetics_tunneling_application", "kinetics_id"),
        ChildTable("kinetics_source_calculation", "kinetics_id"),
        # Interpretation provenance, not a curation overlay. It carries
        # ``standard_state_convention`` and ``ensemble_policy``, which change
        # how a released A-factor must be *read* — a rate coefficient reported
        # under a different standard state is a different number. The shipped
        # ``kinetics`` row already discloses degeneracy, its convention, the
        # A-factor units and the tunneling model, so omitting this was
        # survivable; it was never correct.
        ChildTable("kinetics_interpretation_assignment", "kinetics_id"),
    ),
    SubmissionRecordType.network_solve: (
        ChildTable("network_solve_bath_gas", "solve_id"),
        ChildTable("network_solve_energy_transfer", "solve_id"),
        ChildTable("network_solve_state_energy", "solve_id"),
        ChildTable("network_solve_state_energy_source", "solve_id"),
        ChildTable("network_solve_channel_barrier", "solve_id"),
        ChildTable("network_solve_transport", "solve_id"),
        ChildTable("network_solve_channel_treatment", "solve_id"),
        ChildTable("network_solve_source_calculation", "solve_id"),
        # Before ``network_kinetics``: a fit's ``determination_ref`` names a row shipped beside it.
        ChildTable("network_kinetics_determination", "solve_id"),
        ChildTable(
            "network_kinetics",
            "solve_id",
            children=(
                ChildTable("network_kinetics_chebyshev", "network_kinetics_id"),
                ChildTable("network_kinetics_fit_error", "fit_kinetics_id"),
                ChildTable("network_kinetics_plog", "network_kinetics_id"),
                ChildTable("network_kinetics_point", "network_kinetics_id"),
            ),
        ),
    ),
    SubmissionRecordType.transition_state_entry: (
        # An ``energy_ordering`` record's verdict rests on the energies it
        # compared, so they ship with it: a released record that carried the
        # verdict and not the numbers could not be checked by its reader.
        ChildTable(
            "transition_state_validation_evidence",
            "transition_state_entry_id",
            children=(
                ChildTable("transition_state_validation_energy", "evidence_id"),
            ),
        ),
        # The atom map is scientific content of the released saddle point, not
        # a curation overlay: it is what says which bonds break and form, and
        # it is the difference between a record a reader can check and a bare
        # assertion that this TS connects those endpoints. Shipping the entry
        # without it would make a mapped reaction read in a citable release
        # exactly like an unmapped one. ``source`` rides along, so an inferred map never
        # ships looking like a declared one.
        ChildTable(
            "reaction_atom_map",
            "transition_state_entry_id",
            children=(ChildTable("reaction_atom_map_pair", "atom_map_id"),),
        ),
        # A structure determination is the source-attributed claim about this saddle that a task-aware
        # selection reads (its target, recipe, energy convention, pinned calculations and any finding about
        # it). It is what says which calculation supplied which role, so a released entry without it would
        # read like one that never stated them. A determination is shipped with its sources and its own
        # findings; findings scoped to a bare geometry or calculation are cited by ref elsewhere.
        ChildTable(
            "structure_determination",
            "transition_state_entry_id",
            children=(
                ChildTable("structure_determination_source", "determination_id"),
                ChildTable("structure_evidence_finding", "subject_determination_id"),
            ),
        ),
    ),
}


#: Columns of a shipped child table that a release must not carry. ``identity_hash`` of a
#: network determination digests this database's row ids (solve and channel), which a release
#: must not carry.
RELEASE_OMITTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "network_kinetics_determination": ("identity_hash",),
    # Both digests are over this database's row ids (the owner, the geometry, the source calculations).
    "structure_determination": ("identity_hash", "content_hash"),
}


#: Child tables **deliberately not** shipped under a given parent, and why.
#:
#: Keyed on ``(parent_table, child_table)``, not on the child alone. A global
#: excuse is unsafe: four tables here are legitimately shipped under one parent
#: while being excused under another, so a single-name registry would let a
#: refactor drop ``network_kinetics`` from ``RECORD_VALUE_TABLES[network_solve]``
#: and still satisfy the guard — every PDep release would silently stop shipping
#: its k(T,P). That is exactly the bug class this registry exists to prevent.
#:
#: Every child (and grandchild) of a shipped table must appear either in
#: :data:`RECORD_VALUE_TABLES` under that parent or here under that parent; a
#: test enforces it, so a new table added to the schema fails loudly instead of
#: being silently omitted from every future release. This guard is what caught
#: ``applied_group_additivity`` being missing, which would have shipped
#: Benson-group *estimates* looking exactly like computed values.
RECORD_CHILD_EXCLUSIONS: dict[tuple[str, str], str] = {
    # --- provenance cited by ref, not embedded ----------------------------
    # A calculation is provenance, not part of the product's value. Releases
    # cite it by ref with its level of theory and software (see
    # ``calculation_provenance``); embedding it would pull in the entire ESS
    # result graph.
    ("transition_state_entry", "calculation"): (
        "cited by ref with level of theory and software instead"
    ),
    # --- sibling products with their own selection candidacy ---------------
    # A thermo derived from a statmech is its own selectable record. Nesting it
    # would duplicate it and imply this release endorsed it.
    ("statmech", "thermo"): "sibling product with its own selection candidacy",
    ("transition_state_entry", "statmech"): (
        "sibling product with its own selection candidacy"
    ),
    ("network_kinetics", "kinetics"): (
        "sibling product with its own selection candidacy"
    ),
    # --- owned by a different parent, and shipped there --------------------
    ("statmech", "kinetics_interpretation_assignment"): (
        "owned by its kinetics parent, and shipped under kinetics"
    ),
    ("transition_state_entry", "kinetics_interpretation_assignment"): (
        "owned by its kinetics parent, and shipped under kinetics"
    ),
    ("transition_state_entry", "kinetics_tunneling_application"): (
        "owned by its kinetics parent, and shipped under kinetics"
    ),
    # A determination is identity shared by several kinetics records, not a part of
    # any one saddle point; it ships embedded under each kinetics record that
    # belongs to it (``determination``), by ``_determination_payloads``.
    ("transition_state_entry", "kinetics_determination"): (
        "identity shared by kinetics records, and embedded under each of them"
    ),
    ("transition_state_entry", "reaction_entry_derived_family"): (
        "derived from the reaction entry's structures and maps, and recomputed; not content of the saddle point"
    ),
    ("transport", "network_solve_transport"): (
        "owned by its network_solve parent, and shipped under network_solve; it cites the transport record by ref"
    ),
    ("kinetics", "network_solve_channel_treatment"): (
        "owned by its network_solve parent, and shipped under network_solve; it cites the kinetics record by ref"
    ),
    ("transition_state_entry", "network_solve_channel_barrier"): (
        "owned by its network_solve parent, and shipped under network_solve"
    ),
    ("network_channel", "network_kinetics"): (
        "owned by its network_solve parent, and shipped under network_solve"
    ),
    ("network_channel", "network_kinetics_determination"): (
        "owned by its network_solve parent, and shipped under network_solve"
    ),
    ("network_kinetics_determination", "network_kinetics"): (
        "owned by its network_solve parent, and shipped under network_solve; each fit names its determination "
        "by determination_ref"
    ),
    # A state energy has a composite key (solve, state), so a nested child has no single id
    # to hang on; its per-participant sources ship flat under network_solve, each row carrying
    # the state's composition hash, the participant's species ref and the calculation ref.
    ("network_solve_state_energy", "network_solve_state_energy_source"): (
        "owned by its network_solve parent, and shipped under network_solve"
    ),
    ("transition_state_entry", "transition_state_validation_evidence"): (
        "shipped under transition_state_entry itself"
    ),
    ("statmech", "statmech_model_member"): (
        "shipped nested under statmech_model_declaration; its member_statmech_id cites another record by ref"
    ),
    ("statmech_model_member", "statmech_model_source"): "shipped nested under statmech_model_declaration itself",
    ("structure_determination", "statmech_model_declaration"): (
        "a declaration is a child of its statmech record; a ts_determination scope only cites the determination by ref"
    ),
    ("structure_evidence_finding", "structure_evidence_finding"): (
        "a superseding finding is a row of the same list, naming the finding it supersedes by ref"
    ),
    ("transition_state_entry", "structure_determination_source"): (
        "shipped nested under structure_determination, which is shipped under transition_state_entry"
    ),
    # --- belongs to the network, not to any one solve ----------------------
    ("transition_state_entry", "network_channel_microreaction"): (
        "belongs to the network's composition, not to a solve"
    ),
    # --- corrections reachable through calculation provenance --------------
    ("transition_state_entry", "applied_energy_correction"): (
        "reachable via calculation provenance"
    ),
}


@dataclass(frozen=True)
class CandidateOwner:
    """One way a record of a type can belong to a subject.

    ``fk_attr`` is the column on ``model`` holding the owner's id and
    ``subject_type`` is the kind of record that id points at.
    """

    model: type
    fk_attr: str
    subject_type: SubmissionRecordType


#: How to enumerate every *candidate* of a record type for one subject.
#: A tuple of :class:`CandidateOwner`, one per kind of owner the type can have.
#:
#: Almost every type has exactly one owner. ``statmech`` has two: a species
#: entry or a transition-state entry, exactly one of which is set
#: (``statmech_exactly_one_subject``). Species comes first, so species-only
#: releases enumerate exactly as they did before the second owner existed.
#:
#: This is what makes "you can still retrieve the underlying candidates" a
#: property of the release rather than a promise: a release ships not only what
#: a curator chose but every scientific record it was chosen *from*. A
#: reference-tier record is owned by the subject but is not a candidate
#: (:func:`candidate_ids_for_subjects`).
CANDIDATE_SOURCES: dict[SubmissionRecordType, tuple[CandidateOwner, ...]] = {
    SubmissionRecordType.thermo: (
        CandidateOwner(Thermo, "species_entry_id", SubmissionRecordType.species_entry),
    ),
    SubmissionRecordType.statmech: (
        CandidateOwner(Statmech, "species_entry_id", SubmissionRecordType.species_entry),
        CandidateOwner(Statmech, "transition_state_entry_id", SubmissionRecordType.transition_state_entry),
    ),
    SubmissionRecordType.transport: (
        CandidateOwner(Transport, "species_entry_id", SubmissionRecordType.species_entry),
    ),
    SubmissionRecordType.kinetics: (
        CandidateOwner(Kinetics, "reaction_entry_id", SubmissionRecordType.reaction_entry),
    ),
    SubmissionRecordType.network_solve: (
        CandidateOwner(NetworkSolve, "network_id", SubmissionRecordType.network),
    ),
    SubmissionRecordType.transition_state_entry: (
        CandidateOwner(TransitionStateEntry, "transition_state_id", SubmissionRecordType.transition_state),
    ),
}


class UnsupportedRecordTypeError(ValueError):
    """Raised for a record type the release layer cannot serialize."""


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


def encode_scalar(value: Any) -> Any:
    """Coerce a database value to a JSON-safe, byte-stable representation.

    Determinism matters more than prettiness here: these values are hashed, so
    two renderings of the same row must produce identical bytes. ``Decimal``
    becomes a string rather than a float precisely because float repr is where
    that guarantee would quietly break.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (list, tuple)):
        return [encode_scalar(v) for v in value]
    if isinstance(value, dict):
        return {str(k): encode_scalar(v) for k, v in sorted(value.items())}
    return str(value)


#: Stable natural keys for FK targets that carry no ``public_ref``.
#:
#: ``network_channel`` and ``network_state`` are *intra-network* structure —
#: wells and channels of one master-equation network — rather than
#: independently addressable records, so they were never given public refs.
#: Without a substitute, a released ``network_solve`` shipped
#: ``network_solve_channel_barrier`` and ``network_solve_state_energy`` rows
#: naming no channel and no state: barriers and well energies that could not be
#: attached to anything. ``channel_key`` and ``composition_hash`` are both
#: already unique within their network and stable across reseeds.
#:
#: Targets absent from here *and* lacking a public ref keep the old behaviour
#: of dropping the key, which is correct for ``created_by`` (a user primary key
#: must never reach a public artifact). ``calculation_artifact`` no longer
#: needs an entry here: it carries its own ``public_ref`` since the public-ref
#: backfill (``backend/docs/deployment/migrations.md``), so FKs to it resolve
#: through the ``public_ref`` branch of :meth:`RefResolver.fk_targets` instead.
NATURAL_KEYS: dict[str, str] = {
    "network_channel": "channel_key",
    "network_state": "composition_hash",
}


#: FK targets with neither a ``public_ref`` nor a natural key, identified by their own foreign keys.
#: A row that points at one ships those keys' identifiers in place of the pointer: a path of a network
#: channel is its channel, its reaction entry and its transition state entry.
SPELLED_OUT_TARGETS: dict[str, tuple[str, ...]] = {
    "network_channel_microreaction": ("channel_id", "reaction_entry_id", "transition_state_entry_id"),
}


class RefResolver:
    """Turns internal foreign keys into public refs, batched and cached.

    A release artifact must not leak integer primary keys — but stripping them
    with no substitute is worse than leaking them. It was: a published
    ``thermo`` line kept its numbers and lost ``species_entry_id``,
    ``statmech_id``, ``literature_id``, ``software_release_id`` and
    ``workflow_tool_release_id``, and each ``thermo_source_calculation`` row
    serialized to a bare ``{"role": "..."}`` naming no calculation. The
    deposited file stated a heat of formation for an opaque handle with no
    level of theory, no software and no citation — strictly less science than
    the unauthenticated read API already gives away.

    Substitution is driven by real SQLAlchemy foreign-key metadata rather than
    a hand-written column list, so a new FK to a ref-bearing table is carried
    into releases automatically instead of being silently dropped.

    Some FK targets have no ``public_ref`` because they are *intra-network*
    structure rather than independently addressable records —
    ``network_channel`` and ``network_state``. Dropping those left a released
    ``network_solve`` shipping channel barriers and state energies that named
    no channel and no state, so the numbers could not be attached to the wells
    or channels they belong to. :data:`NATURAL_KEYS` gives each a stable
    natural key to emit instead.
    """

    def __init__(self, session: Session) -> None:
        self._session = session
        self._cache: dict[tuple[str, int], str | None] = {}

    @staticmethod
    def fk_targets(table: Table) -> dict[str, tuple[str, str]]:
        """``{column: (target_table, identifying_column)}`` for resolvable FKs.

        The identifying column is ``public_ref`` where the target has one, and
        otherwise the target's declared natural key. A target with neither is
        omitted, and its FK is dropped as before — that is correct for
        ``created_by`` (a user primary key must never reach a public artifact).
        ``calculation_artifact`` carries a ``public_ref``, so FKs to it (e.g.
        ``kinetics_tunneling_application.result_artifact_id``) resolve like
        any other ref-bearing target instead of being dropped.
        """
        targets: dict[str, tuple[str, str]] = {}
        for column in table.c:
            # A column can carry its own foreign key and also sit inside a composite one that guards a scope
            # (``network_kinetics``: ``solve_id`` and ``channel_id`` are in the determination-scope key).
            # The column's own foreign key says what it identifies, so it wins; a composite key resolves a
            # column only when nothing simpler does.
            for fk in sorted(column.foreign_keys, key=lambda f: len(f.constraint.elements) if f.constraint else 1):
                target = fk.column.table
                if "public_ref" in target.c:
                    targets[column.name] = (target.name, "public_ref")
                    break
                if target.name in NATURAL_KEYS:
                    targets[column.name] = (target.name, NATURAL_KEYS[target.name])
                    break
        return targets

    @staticmethod
    def emitted_field(fk_column: str, identifying_column: str) -> str:
        """Deterministic output field name for a substituted foreign key.

        ``lot_id`` + ``public_ref`` → ``lot_ref``;
        ``channel_id`` + ``channel_key`` → ``channel_key``;
        ``state_id`` + ``composition_hash`` → ``state_composition_hash``.
        """
        base = fk_column[:-3] if fk_column.endswith("_id") else fk_column
        if identifying_column == "public_ref":
            return f"{base}_ref"
        if identifying_column.startswith(f"{base}_"):
            return identifying_column
        return f"{base}_{identifying_column}"

    def prime(self, table: Table, mappings: list[dict[str, Any]]) -> None:
        """Bulk-load every identifier this batch will need: one query per target."""
        wanted: dict[tuple[str, str], set[int]] = {}
        for column_name, (target_name, id_column) in self.fk_targets(table).items():
            for mapping in mappings:
                value = mapping.get(column_name)
                if isinstance(value, int) and (target_name, value) not in self._cache:
                    wanted.setdefault((target_name, id_column), set()).add(value)
        for (target_name, id_column), ids in wanted.items():
            target = _table(target_name)
            rows = self._session.execute(
                select(target.c.id, target.c[id_column]).where(
                    target.c.id.in_(sorted(ids))
                )
            ).all()
            found = dict(rows)
            for row_id in ids:
                self._cache[(target_name, row_id)] = found.get(row_id)

    def identifier(self, target_table: str, id_column: str, row_id: int) -> str | None:
        key = (target_table, row_id)
        if key not in self._cache:
            target = _table(target_table)
            self._cache[key] = self._session.scalar(
                select(target.c[id_column]).where(target.c.id == row_id)
            )
        return self._cache[key]

    def ref(self, target_table: str, row_id: int) -> str | None:
        """Public ref for a ref-bearing target."""
        return self.identifier(target_table, "public_ref", row_id)

    def encode_row(self, table: Table, mapping: dict[str, Any]) -> dict[str, Any]:
        """JSON-safe row payload: integer keys replaced by stable identifiers."""
        targets = self.fk_targets(table)
        out: dict[str, Any] = {}
        for key, value in sorted(mapping.items()):
            if not is_internal_id_key(key):
                out[key] = encode_scalar(value)
                continue
            resolved = targets.get(key)
            if resolved is None or not isinstance(value, int):
                # No resolvable target (or a NULL FK): the raw key stays out.
                continue
            target_name, id_column = resolved
            out[self.emitted_field(key, id_column)] = encode_scalar(
                self.identifier(target_name, id_column, value)
            )
        return out


def _encode_row(mapping: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe row payload with internal integer keys removed (no refs)."""
    return {
        key: encode_scalar(value)
        for key, value in sorted(mapping.items())
        if not is_internal_id_key(key)
    }


def _spelled_out_targets(
    session: Session, table: Table, payload: dict[str, Any], resolver: RefResolver
) -> dict[str, Any]:
    """The identifying fields of every :data:`SPELLED_OUT_TARGETS` row this row points at."""
    out: dict[str, Any] = {}
    for column in table.c:
        for fk in column.foreign_keys:
            target = fk.column.table
            value = payload.get(column.name)
            if target.name not in SPELLED_OUT_TARGETS or not isinstance(value, int):
                continue
            row = session.execute(
                select(*(target.c[name] for name in SPELLED_OUT_TARGETS[target.name])).where(target.c.id == value)
            ).mappings().one()
            out.update(resolver.encode_row(target, dict(row)))
    return out


def _fetch_children(
    session: Session,
    spec: ChildTable,
    parent_ids: list[int],
    resolver: RefResolver,
) -> dict[int, list[dict[str, Any]]]:
    """Load one child table's rows for a set of parent ids, keyed by parent."""
    if not parent_ids:
        return {}
    table = _table(spec.table)
    fk = table.c[spec.fk_column]
    stmt = select(table).where(fk.in_(parent_ids)).order_by(*table.primary_key.columns)
    out: dict[int, list[dict[str, Any]]] = {}
    raw: dict[int, list[tuple[int, dict[str, Any]]]] = {}
    payloads: list[dict[str, Any]] = []
    for row in session.execute(stmt).mappings():
        payload = dict(row)
        parent = payload[spec.fk_column]
        pk = tuple(payload[c.name] for c in table.primary_key.columns)
        raw.setdefault(parent, []).append((pk, payload))
        payloads.append(payload)
    resolver.prime(table, payloads)

    for parent, entries in raw.items():
        rendered: list[dict[str, Any]] = []
        for pk, payload in entries:
            encoded = resolver.encode_row(table, payload)
            encoded.update(_spelled_out_targets(session, table, payload, resolver))
            for column in RELEASE_OMITTED_COLUMNS.get(spec.table, ()):
                encoded.pop(column, None)
            for nested in spec.children:
                nested_rows = _fetch_children(session, nested, [pk[0]], resolver)
                encoded[nested.table] = nested_rows.get(pk[0], [])
            rendered.append(encoded)
        out[parent] = rendered
    return out


def serialize_records(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_ids: list[int],
    resolver: "RefResolver | None" = None,
) -> dict[int, dict[str, Any]]:
    """Render each record's own row plus its value-bearing child rows.

    Foreign keys become public refs (``statmech_ref``, ``literature_ref``,
    ``calculation_ref``, …) rather than being dropped, so a released record
    still points at the science that produced it.

    :raises UnsupportedRecordTypeError: ``record_type`` is not selectable.
    """
    if record_type not in SELECTABLE_RECORD_TYPES:
        raise UnsupportedRecordTypeError(
            f"unsupported_release_record_type: {record_type.value}"
        )
    if not record_ids:
        return {}

    resolver = resolver or RefResolver(session)
    table = _table(RECORD_TABLES[record_type])
    stmt = select(table).where(table.c.id.in_(record_ids)).order_by(table.c.id)
    rows = {row["id"]: dict(row) for row in session.execute(stmt).mappings()}
    resolver.prime(table, list(rows.values()))

    child_payloads = {
        spec.table: _fetch_children(session, spec, list(rows), resolver)
        for spec in RECORD_VALUE_TABLES[record_type]
    }

    determinations = (
        _determination_payloads(
            session,
            resolver,
            {p["determination_id"] for p in rows.values() if p.get("determination_id")},
        )
        if record_type is SubmissionRecordType.kinetics
        else {}
    )

    rendered: dict[int, dict[str, Any]] = {}
    for record_id, payload in rows.items():
        encoded = resolver.encode_row(table, payload)
        for spec in RECORD_VALUE_TABLES[record_type]:
            encoded[spec.table] = child_payloads[spec.table].get(record_id, [])
        if record_type is SubmissionRecordType.kinetics and payload.get("determination_id"):
            # ``determination_ref`` is already in the row; the content it stands for ships
            # with it, so a released record's determination can be read without this database.
            encoded["determination"] = determinations.get(payload["determination_id"])
        rendered[record_id] = encoded
    return rendered


def _determination_payloads(
    session: Session, resolver: "RefResolver", determination_ids: set[int]
) -> dict[int, dict[str, Any]]:
    """The content of each determination a batch of kinetics records belongs to.

    ``identity_hash`` is left out: it is a digest of this database's row ids, which a
    release must not carry.
    """
    if not determination_ids:
        return {}
    table = _table("kinetics_determination")
    rows = [
        dict(row)
        for row in session.execute(
            select(table).where(table.c.id.in_(sorted(determination_ids)))
        ).mappings()
    ]
    resolver.prime(table, rows)
    out: dict[int, dict[str, Any]] = {}
    for row in rows:
        encoded = resolver.encode_row(table, row)
        encoded.pop("identity_hash", None)
        out[row["id"]] = encoded
    return out


def subject_identities(
    session: Session,
    *,
    subject_type: SubmissionRecordType,
    subject_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """Chemical identity for each subject a release makes a claim about.

    A released heat of formation attached only to ``spe_2mvs3dbw…`` is not
    checkable offline — the reader cannot even tell which molecule it is. This
    emits the identity a chemist actually needs (SMILES, InChIKey, charge,
    multiplicity, electronic state; reactant/product SMILES for a reaction) so
    a deposited file stands on its own.

    Unknown subject types degrade to just the ref rather than raising: a
    missing label is a gap, not a reason to refuse to publish.
    """
    if not subject_ids:
        return {}
    ids = sorted(set(subject_ids))

    if subject_type is SubmissionRecordType.species_entry:
        entry = _table("species_entry")
        species = _table("species")
        stmt = (
            select(
                entry.c.id,
                entry.c.public_ref,
                entry.c.stereo_label,
                entry.c.electronic_state_label,
                entry.c.isotopologue_label,
                entry.c.kind,
                species.c.public_ref.label("species_ref"),
                species.c.smiles,
                species.c.inchi_key,
                species.c.charge,
                species.c.multiplicity,
            )
            .select_from(entry.join(species, entry.c.species_id == species.c.id))
            .where(entry.c.id.in_(ids))
        )
        return {
            row.id: {
                "species_entry_ref": row.public_ref,
                "species_ref": row.species_ref,
                "smiles": row.smiles,
                "inchi_key": row.inchi_key,
                "charge": row.charge,
                "multiplicity": row.multiplicity,
                "stereo_label": row.stereo_label,
                "electronic_state_label": row.electronic_state_label,
                "isotopologue_label": row.isotopologue_label,
                "stationary_point_kind": encode_scalar(row.kind),
            }
            for row in session.execute(stmt)
        }

    if subject_type is SubmissionRecordType.reaction_entry:
        return _reaction_entry_identities(session, ids)

    if subject_type is SubmissionRecordType.transition_state_entry:
        tse = _table("transition_state_entry")
        ts = _table("transition_state")
        ts_rows = session.execute(
            select(
                tse.c.id,
                tse.c.public_ref,
                tse.c.charge,
                tse.c.multiplicity,
                ts.c.public_ref.label("transition_state_ref"),
                ts.c.label,
                ts.c.reaction_entry_id,
            )
            .select_from(tse.join(ts, tse.c.transition_state_id == ts.c.id))
            .where(tse.c.id.in_(ids))
        ).all()
        ts_reactions = _reaction_entry_identities(
            session, sorted({r.reaction_entry_id for r in ts_rows if r.reaction_entry_id})
        )
        return {
            row.id: {
                "transition_state_entry_ref": row.public_ref,
                "transition_state_ref": row.transition_state_ref,
                "label": row.label,
                "charge": row.charge,
                "multiplicity": row.multiplicity,
                "reaction": ts_reactions.get(row.reaction_entry_id),
            }
            for row in ts_rows
        }

    if subject_type is SubmissionRecordType.transition_state:
        ts = _table("transition_state")
        rows = session.execute(
            select(ts.c.id, ts.c.public_ref, ts.c.label, ts.c.reaction_entry_id).where(
                ts.c.id.in_(ids)
            )
        ).all()
        reactions = _reaction_entry_identities(
            session, sorted({r.reaction_entry_id for r in rows if r.reaction_entry_id})
        )
        return {
            row.id: {
                "transition_state_ref": row.public_ref,
                "label": row.label,
                "reaction": reactions.get(row.reaction_entry_id),
            }
            for row in rows
        }

    if subject_type is SubmissionRecordType.network:
        net = _table("network")
        return {
            row.id: {
                "network_ref": row.public_ref,
                "name": row.name,
                "description": row.description,
                "surface_key": row.surface_key,
            }
            for row in session.execute(
                select(net.c.id, net.c.public_ref, net.c.name, net.c.description, net.c.surface_key).where(
                    net.c.id.in_(ids)
                )
            )
        }

    table = _table(subject_type.value)
    if "public_ref" not in table.c:
        return {}
    return {
        row.id: {f"{subject_type.value}_ref": row.public_ref}
        for row in session.execute(
            select(table.c.id, table.c.public_ref).where(table.c.id.in_(ids))
        )
    }


def _depositor_family(row: Any) -> dict[str, Any] | None:
    """The family text the depositor typed, as the scientific reads state it; ``None`` when it adds nothing.

    Text equal to the seeded family the entry resolved to is the same statement, not a second one.
    """
    raw = row.reaction_family_raw
    if raw is None or raw == row.reaction_family_name:
        return None
    return {"reaction_family": raw, "reaction_family_source_note": row.reaction_family_source_note}


def _reaction_entry_identities(
    session: Session, ids: list[int]
) -> dict[int, dict[str, Any]]:
    """Reaction identity with reactant/product SMILES as the entry writes them, one per molecule."""
    if not ids:
        return {}
    entry = _table("reaction_entry")
    reaction = _table("chem_reaction")
    family = _table("reaction_family")
    rows = session.execute(
        select(
            entry.c.id,
            entry.c.public_ref,
            reaction.c.public_ref.label("reaction_ref"),
            entry.c.reaction_family_raw,
            entry.c.reaction_family_source_note,
            family.c.name.label("reaction_family_name"),
        )
        .select_from(
            entry.join(reaction, entry.c.reaction_id == reaction.c.id).outerjoin(
                family, entry.c.reaction_family_id == family.c.id
            )
        )
        .where(entry.c.id.in_(ids))
    ).all()

    participants = _table("reaction_entry_structure_participant")
    species_entry = _table("species_entry")
    species = _table("species")
    by_entry: dict[int, dict[str, list[str]]] = {}
    prows = session.execute(
        select(
            participants.c.reaction_entry_id,
            participants.c.role,
            species.c.smiles,
        )
        .select_from(
            participants.join(species_entry, participants.c.species_entry_id == species_entry.c.id).join(
                species, species_entry.c.species_id == species.c.id
            )
        )
        .where(participants.c.reaction_entry_id.in_(ids))
        .order_by(participants.c.reaction_entry_id, species.c.smiles, participants.c.participant_index)
    ).all()
    for prow in prows:
        side = by_entry.setdefault(prow.reaction_entry_id, {"reactants": [], "products": []})
        key = "reactants" if str(prow.role).endswith("reactant") else "products"
        side[key].append(prow.smiles)

    return {
        row.id: {
            "reaction_entry_ref": row.public_ref,
            "reaction_ref": row.reaction_ref,
            "reaction_family": row.reaction_family_name,
            "depositor_supplied": _depositor_family(row),
            **by_entry.get(row.id, {"reactants": [], "products": []}),
        }
        for row in rows
    }


def calculation_provenance(
    session: Session, calculation_ids: list[int]
) -> dict[int, dict[str, Any]]:
    """Level of theory and software for each cited calculation.

    A ``*_source_calculation`` row that names only a role
    (``{"role": "sp"}``) tells a reader nothing. This is what makes the cited
    provenance interpretable without querying the database the release came
    from.
    """
    if not calculation_ids:
        return {}
    calc = _table("calculation")
    lot = _table("level_of_theory")
    srel = _table("software_release")
    soft = _table("software")
    stmt = (
        select(
            calc.c.id,
            calc.c.public_ref,
            calc.c.type,
            calc.c.actual_protocol_declaration,
            lot.c.public_ref.label("lot_ref"),
            lot.c.method,
            lot.c.basis,
            lot.c.dispersion,
            lot.c.solvent,
            lot.c.solvent_model,
            soft.c.name.label("software_name"),
            srel.c.version.label("software_version"),
            srel.c.public_ref.label("software_release_ref"),
        )
        .select_from(
            calc.outerjoin(lot, calc.c.lot_id == lot.c.id)
            .outerjoin(srel, calc.c.software_release_id == srel.c.id)
            .outerjoin(soft, srel.c.software_id == soft.c.id)
        )
        .where(calc.c.id.in_(sorted(set(calculation_ids))))
    )
    return {
        row.id: {
            "calculation_ref": row.public_ref,
            "calculation_type": encode_scalar(row.type),
            # The recipe the depositor declared this calculation ran. Present only when stated, so a calculation
            # deposited without one keeps the provenance block (and the release digest) it always had.
            **(
                {"actual_protocol_declaration": encode_scalar(row.actual_protocol_declaration)}
                if row.actual_protocol_declaration is not None
                else {}
            ),
            "level_of_theory": (
                {
                    "level_of_theory_ref": row.lot_ref,
                    "method": row.method,
                    "basis": row.basis,
                    "dispersion": row.dispersion,
                    "solvent": row.solvent,
                    "solvent_model": row.solvent_model,
                }
                if row.lot_ref is not None
                else None
            ),
            "software": (
                {
                    "software_release_ref": row.software_release_ref,
                    "name": row.software_name,
                    "version": row.software_version,
                }
                if row.software_release_ref is not None
                else None
            ),
        }
        for row in session.execute(stmt)
    }


def cited_calculation_ids(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_ids: list[int],
) -> dict[int, list[int]]:
    """Calculation ids each record cites: through its ``*_source_calculation``, for a transition state entry through
    the sources of its structure determinations, and for a statmech record through its declared model's sources."""
    if not record_ids:
        return {}
    out: dict[int, list[int]] = {}
    for spec in RECORD_VALUE_TABLES.get(record_type, ()):
        if not spec.table.endswith("_source_calculation"):
            continue
        table = _table(spec.table)
        if "calculation_id" not in table.c:
            continue
        fk = table.c[spec.fk_column]
        rows = session.execute(
            select(fk, table.c.calculation_id).where(fk.in_(sorted(set(record_ids))))
        ).all()
        for parent_id, calculation_id in rows:
            if calculation_id is not None:
                out.setdefault(parent_id, []).append(calculation_id)
    if record_type is SubmissionRecordType.transition_state_entry:
        # The calculations a structure determination of the entry pins are cited provenance too. They sit one level
        # down (determination, then source), so the ``*_source_calculation`` naming above does not reach them.
        determination = _table("structure_determination")
        source = _table("structure_determination_source")
        rows = session.execute(
            select(determination.c.transition_state_entry_id, source.c.calculation_id)
            .select_from(source.join(determination, source.c.determination_id == determination.c.id))
            .where(determination.c.transition_state_entry_id.in_(sorted(set(record_ids))))
        ).all()
        for parent_id, calculation_id in rows:
            out.setdefault(parent_id, []).append(calculation_id)
    if record_type is SubmissionRecordType.statmech:
        # The calculations a declared model rests on are cited provenance too; they sit under the declaration, so the
        # ``*_source_calculation`` naming above does not reach them.
        declaration = _table("statmech_model_declaration")
        model_source = _table("statmech_model_source")
        rows = session.execute(
            select(declaration.c.statmech_id, model_source.c.calculation_id)
            .select_from(model_source.join(declaration, model_source.c.declaration_id == declaration.c.id))
            .where(declaration.c.statmech_id.in_(sorted(set(record_ids))), model_source.c.calculation_id.is_not(None))
        ).all()
        for parent_id, calculation_id in rows:
            out.setdefault(parent_id, []).append(calculation_id)
    return {k: sorted(set(v)) for k, v in out.items()}


def stored_bases(
    session: Session, *, record_type: SubmissionRecordType, record_ids: list[int]
) -> dict[int, EvidenceBasis | None]:
    """The stored evidence basis of each product record (``None``: no review row, or no basis stored).

    Empty for a type that carries no basis (a transition state entry).
    """
    if record_type not in PRODUCT_RECORD_TYPES or not record_ids:
        return {}
    found = dict(
        session.execute(
            select(RecordReview.record_id, RecordReview.evidence_basis).where(
                RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(set(record_ids)))
            )
        ).all()
    )
    return {record_id: found.get(record_id) for record_id in record_ids}


def reference_tier_ids(
    session: Session, *, record_type: SubmissionRecordType, record_ids: list[int]
) -> set[int]:
    """The ids among ``record_ids`` whose stored basis is reference tier."""
    bases = stored_bases(session, record_type=record_type, record_ids=record_ids)
    return {record_id for record_id, basis in bases.items() if is_reference_tier(basis)}


@dataclass(frozen=True)
class SubjectCandidates:
    """The records of one type owned by each subject, split by tier. Both map a subject id to record ids, ascending."""

    scientific: dict[int, list[int]]
    reference: dict[int, list[int]]


def candidate_ids_for_subjects(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    subject_type: SubmissionRecordType,
    subject_ids: list[int],
) -> SubjectCandidates:
    """Every record of ``record_type`` owned by a ``subject_type``, grouped by subject id and split by tier.

    The scientific records are the candidates. A reference-tier record (stored evidence basis not
    scientific) is never one; it is returned apart so the release can count it.

    The owner is picked by ``subject_type``; a subject type that does not own
    the record type has no candidates (an integer id is never read across
    subject types).

    :raises UnsupportedRecordTypeError: ``record_type`` is not selectable.
    """
    if record_type not in CANDIDATE_SOURCES:
        raise UnsupportedRecordTypeError(
            f"unsupported_release_record_type: {record_type.value}"
        )
    owner = next((o for o in CANDIDATE_SOURCES[record_type] if o.subject_type is subject_type), None)
    if owner is None or not subject_ids:
        return SubjectCandidates({}, {})
    model = owner.model
    fk = getattr(model, owner.fk_attr)
    rows = session.execute(select(model.id, fk).where(fk.in_(subject_ids)).order_by(model.id)).all()
    reference = reference_tier_ids(session, record_type=record_type, record_ids=[record_id for record_id, _ in rows])
    scientific_by_subject: dict[int, list[int]] = {}
    reference_by_subject: dict[int, list[int]] = {}
    for record_id, subject_id in rows:
        target = reference_by_subject if record_id in reference else scientific_by_subject
        target.setdefault(subject_id, []).append(record_id)
    return SubjectCandidates(scientific_by_subject, reference_by_subject)


def public_refs_for(
    session: Session, *, record_type: SubmissionRecordType, record_ids: list[int]
) -> dict[int, str]:
    """Map record ids to public refs for any ref-bearing selectable type."""
    if not record_ids:
        return {}
    table = _table(RECORD_TABLES.get(record_type) or record_type.value)
    if "public_ref" not in table.c:
        return {}
    stmt = select(table.c.id, table.c.public_ref).where(table.c.id.in_(record_ids))
    return dict(session.execute(stmt).all())


__all__ = [
    "CANDIDATE_SOURCES",
    "NATURAL_KEYS",
    "RECORD_CHILD_EXCLUSIONS",
    "RECORD_TABLES",
    "RECORD_VALUE_TABLES",
    "ChildTable",
    "RefResolver",
    "SubjectCandidates",
    "UnsupportedRecordTypeError",
    "calculation_provenance",
    "candidate_ids_for_subjects",
    "cited_calculation_ids",
    "encode_scalar",
    "public_refs_for",
    "reference_tier_ids",
    "serialize_records",
    "stored_bases",
    "subject_identities",
]
