"""Public reference (handle) generation for hosted TCKDB scientific reads.

Implements the public identifier policy.

Two ref categories per spec:

- **Content-derived refs** (identity-bearing tables: LoT, species,
  chem_reaction, geometry, software, software_release, workflow_tool,
  workflow_tool_release, literature, conformer_assignment_scheme,
  energy_correction_scheme, frequency_scale_factor) — same canonical
  identity → same ref on any TCKDB instance. Computed from existing
  canonical hashes (``lot_hash``, ``geom_hash``, ``stoichiometry_hash``)
  or from canonicalized identity-field tuples.

- **Opaque refs** (event/provenance tables: species_entry,
  reaction_entry, calculation, kinetics, thermo, statmech, transport,
  conformer_group, conformer_observation, transition_state,
  transition_state_entry, submission) — 130 random bits, base32
  lowercase, prefixed by record type.

Both forms produce a 26-character body after the prefix to match
ULID character length. The bodies are URL-safe and
case-insensitive (always lowercase).

Public refs are populated at row
INSERT time via a global SQLAlchemy ``before_insert`` listener wired
in at the bottom of this module.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable

from sqlalchemy import event
from sqlalchemy.orm import Mapper, Session

if TYPE_CHECKING:
    pass


# ---------------------------------------------------------------------------
# Prefix registry
# ---------------------------------------------------------------------------


# Per-class prefix registry. Keyed by ORM class name (string) so this
# module can be imported without pulling in every model module.
PREFIXES: dict[str, str] = {
    # Identity (content-derived)
    "Species": "spc",
    "ChemReaction": "rxn",
    "Geometry": "geom",
    "LevelOfTheory": "lot",
    "Software": "soft",
    "SoftwareRelease": "srel",
    "WorkflowTool": "wft",
    "WorkflowToolRelease": "wfr",
    "Literature": "lit",
    "ConformerAssignmentScheme": "cas",
    "FrequencyScaleFactor": "fsf",
    "EnergyCorrectionScheme": "ecs",
    "GroupAdditivityScheme": "gasch",
    # Composite recipe. Content-derived from ``definition_hash``:
    # the same recipe is the same ref on any TCKDB instance.
    "CompositeScheme": "csch",
    # Method and basis-set catalogue entries. Content-derived from the entry's identity key.
    "MethodCatalogue": "mcat",
    "BasisSetCatalogue": "bcat",
    "SelectionOrdering": "ord",
    # Events / provenance (opaque)
    "SpeciesEntry": "spe",
    "ReactionEntry": "rxe",
    "Calculation": "calc",
    "Thermo": "thm",
    "Kinetics": "kin",
    # A complete determination of a rate (kinetics selection). Opaque: the identity
    # content names this instance's reaction entry, so the same canonical content
    # is not the same identity on another instance. Deduplicated on identity_hash.
    "KineticsDetermination": "kdet",
    "Statmech": "sm",
    "Transport": "trn",
    "ConformerGroup": "cg",
    "ConformerObservation": "co",
    "TransitionState": "ts",
    "TransitionStateEntry": "tse",
    "Network": "net",
    "NetworkSolve": "nsolve",
    "NetworkKinetics": "nkin",
    # One complete determination of a channel's coefficient within one solve (network selection).
    # Opaque, like KineticsDetermination; deduplicated on identity_hash.
    "NetworkKineticsDetermination": "nkdet",
    # One source-attributed claim about a geometry, basin or saddle (structure selection). Opaque, like
    # KineticsDetermination: its identity names this instance's owner rows. Deduplicated on identity_hash.
    "StructureDetermination": "sdet",
    # An appended, scoped finding about a geometry, calculation or determination. Opaque: a finding is an
    # event by an author, and a correction is a new finding that supersedes it.
    "StructureEvidenceFinding": "sfnd",
    # A declared statistical model of a statmech record (statmech selection). Opaque: a declaration is an event by
    # an author, scoped to one record of this instance.
    "StatmechModelDeclaration": "smd",
    "Submission": "sub",
    "RecordReproducibilityAssessment": "rpa",
    # Append-only upload log (see CalculationArtifact docstring). Opaque:
    # two rows with identical bytes are two distinct upload events and
    # must stay separately citable, same reasoning as ArtifactIntegrityEvent.
    "CalculationArtifact": "art",
    # Custody of stored evidence. Opaque: an observation about
    # an object at a moment is an event, and the log is deliberately
    # append-only, so two observations of one digest must be separately
    # citable rather than collapsing onto a content-derived ref.
    "ArtifactIntegrityEvent": "aie",
    # Curation overlay / citable releases. Opaque: a curation
    # decision is an event, not a content-derived identity.
    "CurationPolicy": "cpol",
    "DatasetRelease": "rel",
    "ReleaseSelection": "rsel",
    "ReleaseManifest": "rman",
    # Rights basis of a deposit. Opaque: an attestation is an event by
    # an actor, and a correction is a new event that supersedes it.
    "SubmissionRightsAttestation": "sra",
    # Molecular-property observation. Opaque: two rows with
    # identical scalar bytes from two distinct import/attach events must
    # stay separately citable -- same reasoning as CalculationArtifact.
    "MolecularPropertyObservation": "mpo",
    # A name of a species. Opaque: a name is an event by a curator or an import, and a retired name keeps its ref.
    "SpeciesName": "snm",
    # A contributor group and a request for an account. Opaque: a group is a maintained list entry, a request an event.
    "ContributorGroup": "grp",
    "AccountRequest": "areq",
}

# Classes whose ref is content-derived from existing identity columns.
_CONTENT_DERIVED: set[str] = {
    "Species",
    "ChemReaction",
    "Geometry",
    "LevelOfTheory",
    "Software",
    "SoftwareRelease",
    "WorkflowTool",
    "WorkflowToolRelease",
    "Literature",
    "ConformerAssignmentScheme",
    "FrequencyScaleFactor",
    "EnergyCorrectionScheme",
    "CompositeScheme",
    "MethodCatalogue",
    "BasisSetCatalogue",
    "SelectionOrdering",
}

# Body length (after the ``{prefix}_`` separator). 26 characters matches
# the visual length of a ULID and is what both :func:`_b32` truncates to
# for content-derived refs and :func:`make_opaque_ref` produces for
# opaque refs. Exposed as a named constant so the prefix-budget invariant
# below stays in sync with the actual body width.
PUBLIC_REF_BODY_LEN = 26

# Maximum stored length. Must match the ``String(length=...)`` of
# ``PublicRefMixin.public_ref`` and the migration column. Sized for the
# longest prefix in :data:`PREFIXES` + underscore + body, with headroom
# for future prefixes (current longest is ``nsolve`` at 6 chars
# → 6 + 1 + 26 = 33).
PUBLIC_REF_LEN = 40


def _assert_public_ref_prefix_budget() -> None:
    """Guard: the longest prefix + ``_`` + body must fit in the column.

    Catches a future ``PREFIXES`` addition that would overflow
    :data:`PUBLIC_REF_LEN` at import time, before any insert truncates a
    ref and breaks resolution.
    """
    max_prefix = max(len(prefix) for prefix in PREFIXES.values())
    needed = max_prefix + 1 + PUBLIC_REF_BODY_LEN
    if needed > PUBLIC_REF_LEN:
        raise RuntimeError(
            "Public ref prefix budget exceeded: longest prefix "
            f"({max_prefix} chars) + '_' + body ({PUBLIC_REF_BODY_LEN}) "
            f"= {needed} > PUBLIC_REF_LEN={PUBLIC_REF_LEN}. "
            "Either widen PUBLIC_REF_LEN (and the column / migration) or "
            "shorten the prefix."
        )


_assert_public_ref_prefix_budget()


# ---------------------------------------------------------------------------
# Format helpers
# ---------------------------------------------------------------------------


def _b32(data: bytes) -> str:
    """Lowercase base32 encoding, no padding.

    Returns up to :data:`PUBLIC_REF_BODY_LEN` chars from 16 bytes of input.
    """
    raw = base64.b32encode(data).decode("ascii").lower().rstrip("=")
    return raw[:PUBLIC_REF_BODY_LEN]


def make_content_ref(prefix: str, canonical_identity: str | bytes) -> str:
    """Deterministic content-derived ref.

    Same ``canonical_identity`` always produces the same ref. Use for
    identity-bearing tables (LoT, species, software, etc.) where the
    same scientific entity should resolve consistently across instances.

    :param prefix: short type prefix (e.g. ``"lot"``, ``"spc"``).
    :param canonical_identity: stable canonical identity string or bytes.
    :returns: ``f"{prefix}_{base32_lowercase_truncated_to_26}"``.
    """
    if isinstance(canonical_identity, str):
        canonical_identity = canonical_identity.encode("utf-8")
    digest = hashlib.sha256(canonical_identity).digest()[:16]
    return f"{prefix}_{_b32(digest)}"


def make_opaque_ref(prefix: str) -> str:
    """Generate an opaque, random ref for event/provenance tables.

    Uses 130 random bits via ``secrets.token_bytes(16)`` → base32
    lowercase, truncated to 26 characters to match the visual format of
    a ULID. Per-instance unique; not stable across instances.

    :param prefix: short type prefix (e.g. ``"calc"``, ``"thm"``).
    """
    return f"{prefix}_{_b32(secrets.token_bytes(16))}"


# ---------------------------------------------------------------------------
# Per-class canonical identity extraction
# ---------------------------------------------------------------------------


def _canonical_lot(obj: Any) -> str:
    """LoT identity: prefer the existing ``lot_hash``, fall back to
    canonical-tuple form so unsaved instances can still be hashed.
    """
    if getattr(obj, "lot_hash", None):
        return f"lot_hash:{obj.lot_hash}"
    parts = [
        ("method", obj.method or ""),
        ("basis", obj.basis or ""),
        ("aux_basis", obj.aux_basis or ""),
        ("cabs_basis", obj.cabs_basis or ""),
        ("dispersion", obj.dispersion or ""),
        ("solvent", obj.solvent or ""),
        ("solvent_model", obj.solvent_model or ""),
    ]
    return "lot:" + "|".join(f"{k}={v}" for k, v in parts)


def _canonical_species(obj: Any) -> str:
    """Species identity: ``(smiles, charge, multiplicity, stereo_kind)``.

    ``smiles`` is the stored display drawing, stereo-blind: a stereo mark never reaches it, so the ref does not
    move with how much stereo a depositor wrote. A ref is a citation and is never recomputed.
    Keying the public ref on ``inchi_key`` would collide the refs of standard-InChIKey-merged tautomers (2-pyridone
    vs 2-hydroxypyridine), which are distinct species.

    ``kind`` (:class:`~app.db.models.common.MoleculeKind`) is deliberately
    **not** here, and that is an invariant rather than an oversight: species
    identity is ``uq_species_identity`` on ``(smiles, charge, multiplicity)``,
    which does not carry ``kind`` either. Adding ``kind`` to this string alone
    would mint two distinct refs for a pair of rows the database's own unique
    constraint cannot hold, which is worse than the omission. The consequence
    — that a ``pseudo`` species cannot coexist with a ``molecule`` of the same
    ``(smiles, charge, multiplicity)`` — is a property of the identity key,
    and changing it is a schema decision (new constraint + migration +
    backfill), not a ref-generation one.

    A collision across ``kind`` is refused before insert:
    :func:`app.services.species_resolution.resolve_species` is the only
    writer of a ``species`` row in the application, and it raises
    ``species_kind_conflict`` when a pseudo label equals a stored molecule's
    SMILES (or the reverse). ``electron`` is pinned by
    ``SpeciesIdentityPayload.check_electron_identity`` to
    ``smiles="[e-]", charge=-1, multiplicity=2`` in *both* directions — a
    molecule may not carry ``[e-]`` and an electron may not carry anything
    else — so it occupies an identity tuple
    no molecule can reach. See
    ``tests/invariants/test_structure_invariants.py`` for the executable
    statement of that chain.
    """
    return (
        f"species:smiles={obj.smiles};"
        f"charge={obj.charge};"
        f"multiplicity={obj.multiplicity};"
        f"stereo_kind={getattr(obj.stereo_kind, 'value', obj.stereo_kind)}"
    )


def _canonical_chem_reaction(obj: Any) -> str | None:
    """ChemReaction identity: ``stoichiometry_hash`` when populated.

    Returns ``None`` when the hash is unset so the dispatcher falls back
    to an opaque ref (same contract as :func:`_canonical_literature`
    without a DOI/ISBN). The previous behavior — synthesizing a canonical
    string that included ``id(obj)`` — was non-deterministic across
    instances and could collide because CPython recycles object IDs;
    every fresh insert now gets its own per-row random ref instead.

    Production callers (``resolve_chem_reaction``) always populate
    ``stoichiometry_hash`` before insert, so the content-derived path is
    still the norm. The opaque fallback only applies to the rare paths
    (e.g. demo seed scripts) that create a ChemReaction without a hash.
    """
    sh = getattr(obj, "stoichiometry_hash", None)
    if sh:
        return f"chem_reaction:stoichiometry_hash={sh}"
    return None


def _canonical_geometry(obj: Any) -> str:
    """Geometry identity: existing ``geom_hash``."""
    return f"geometry:geom_hash={obj.geom_hash}"


def _canonical_software(obj: Any) -> str:
    """Software identity: lowercased trimmed name."""
    name = (obj.name or "").strip().lower()
    return f"software:name={name}"


def software_public_ref(name: str) -> str:
    """The public ref a ``Software`` row named *name* is given on insert."""
    return make_content_ref(PREFIXES["Software"], _canonical_software(SimpleNamespace(name=name)))


def workflow_tool_public_ref(name: str) -> str:
    """The public ref a ``WorkflowTool`` row named *name* is given on insert."""
    return make_content_ref(PREFIXES["WorkflowTool"], _canonical_workflow_tool(SimpleNamespace(name=name)))


def _canonical_software_release(obj: Any) -> str:
    """SoftwareRelease identity: software_id + version/revision/build/release_date.

    Uses the FK ``software_id`` rather than re-canonicalizing the
    Software row so two instances with the same software get the same
    ref iff they also resolved to the same software identity.
    """
    return (
        f"software_release:software_id={obj.software_id};"
        f"version={obj.version or ''};"
        f"revision={obj.revision or ''};"
        f"build={obj.build or ''};"
        f"release_date={obj.release_date.isoformat() if obj.release_date else ''}"
    )


def _canonical_workflow_tool(obj: Any) -> str:
    name = (obj.name or "").strip().lower()
    return f"workflow_tool:name={name}"


def _canonical_workflow_tool_release(obj: Any) -> str:
    return (
        f"workflow_tool_release:workflow_tool_id={obj.workflow_tool_id};"
        f"version={obj.version or ''};"
        f"git_commit={obj.git_commit or ''};"
        f"release_date={obj.release_date.isoformat() if obj.release_date else ''}"
    )


#: Resolver URL prefixes a DOI may be written with, lower case.
DOI_URL_PREFIXES = ("https://dx.doi.org/", "http://dx.doi.org/", "https://doi.org/", "http://doi.org/")


def _normalize_doi(doi: str | None) -> str:
    if not doi:
        return ""
    s = doi.strip().lower()
    for prefix in DOI_URL_PREFIXES:
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    return s


def _canonical_literature(obj: Any) -> str | None:
    """Literature identity: prefer normalized DOI > normalized ISBN.

    When neither DOI nor ISBN is supplied we cannot safely produce a
    content-derived ref — two physically distinct catalog entries can
    share kind/title/year/journal (different volumes, different
    editions, errata, conference repeats). Returning ``None`` signals
    the dispatcher to fall back to an opaque ref. The rule:
    content-derived where canonical content exists, opaque otherwise.
    """
    doi = _normalize_doi(obj.doi)
    if doi:
        return f"literature:doi={doi}"
    isbn = (obj.isbn or "").replace("-", "").replace(" ", "").lower()
    if isbn:
        return f"literature:isbn={isbn}"
    return None


def literature_doi_public_ref(doi: str) -> str | None:
    """The public ref a ``Literature`` row storing *doi* is given on insert, or ``None`` when *doi* is blank."""
    canonical = _canonical_literature(SimpleNamespace(doi=doi, isbn=None))
    return make_content_ref(PREFIXES["Literature"], canonical) if canonical is not None else None


def _canonical_conformer_assignment_scheme(obj: Any) -> str:
    return (
        f"cas:name={(obj.name or '').strip().lower()};"
        f"version={obj.version};"
        f"scope={getattr(obj.scope, 'value', obj.scope)}"
    )


def _canonical_frequency_scale_factor(obj: Any) -> str:
    """FrequencyScaleFactor identity matches the table's natural uniqueness.

    Per the model, the natural
    identity is the full tuple ``(level_of_theory_id,
    software_release_id, scale_kind, value, source_literature_id,
    workflow_tool_release_id)`` -- ``software_release_id`` replaced the
    coarser ``software_id`` in that revision, the release-grain sibling of
    what the same plan did for ``EnergyCorrectionScheme``. Two rows with
    the same tuple are the same physical scale factor; different
    ``value`` or different provenance sources are different rows and
    must get different refs.
    """
    return (
        f"fsf:level_of_theory_id={obj.level_of_theory_id};"
        f"software_release_id={obj.software_release_id};"
        f"scale_kind={getattr(obj.scale_kind, 'value', obj.scale_kind)};"
        f"value={obj.value};"
        f"source_literature_id={obj.source_literature_id};"
        f"workflow_tool_release_id={obj.workflow_tool_release_id}"
    )


def _canonical_energy_correction_scheme(obj: Any) -> str:
    """EnergyCorrectionScheme identity must include every field the
    resolver/database treats as part of the row's identity.

    The database uniqueness constraint (``uq_energy_correction_scheme_
    identity``) and ``resolve_or_create_scheme`` both dedup on
    ``(kind, name, level_of_theory_id, source_literature_id,
    software_release_id, workflow_tool_release_id)``. This function must list **exactly** those fields:
    narrower than the index and two index-distinct rows collide on
    ``ix_energy_correction_scheme_public_ref`` at insert; wider and two
    rows the resolver considers identical would be handed different
    refs, which the resolver never asks for but which would make this
    function disagree with the key it exists to mirror.

    **Two forms, selected by ``data_revision``**: a row
    with no data revision keeps the six-field string above; a row with one
    swaps ``workflow_tool_release_id`` for ``data_revision``, matching
    ``uq_energy_correction_scheme_identity_revised``. The two strings name
    different fields, so a revised and an unrevised scheme can never share
    a ref.

    **The frequency level** joins both forms, after
    ``level_of_theory_id`` and only when set: a NULL one contributes
    nothing, so every pre-existing row's string is unchanged.

    ``units`` and ``version`` were both here and are both gone.
    ``version`` no longer exists as a column at all: it was nullable
    free text, null on every live row, and versioned nothing.
    ``units`` still exists but is not identity — an energy correction is
    always an energy, so hartree and kcal/mol are one library written
    two ways. The unit-blind value comparison that once justified
    keeping it here is fixed at its cause: the resolver converts before
    it compares.
    """
    head = (
        f"ecs:kind={getattr(obj.kind, 'value', obj.kind)};"
        f"name={(obj.name or '').strip().lower()};"
        f"level_of_theory_id={obj.level_of_theory_id};"
    )
    frequency_level_id = getattr(obj, "frequency_level_of_theory_id", None)
    if frequency_level_id is not None:
        # Part of identity. A scheme with no frequency
        # level adds nothing here, so its string is the same as without the column.
        head += f"frequency_level_of_theory_id={frequency_level_id};"
    head += (
        f"source_literature_id={obj.source_literature_id};"
        f"software_release_id={obj.software_release_id};"
    )
    data_revision = getattr(obj, "data_revision", None)
    if data_revision is None:
        # Byte-for-byte what this returned before ``data_revision``
        # existed, so no existing row's ref changes.
        return f"{head}workflow_tool_release_id={obj.workflow_tool_release_id}"
    # A stated data revision replaces the tool build in the identity
    # (``uq_energy_correction_scheme_identity_revised``), so the build must
    # not reach the ref: two builds of one revision are one scheme.
    return f"{head}data_revision={data_revision}"


def energy_correction_scheme_public_ref(
    *,
    kind: Any,
    name: str,
    level_of_theory_id: int | None,
    frequency_level_of_theory_id: int | None,
    source_literature_id: int | None,
    software_release_id: int | None,
    workflow_tool_release_id: int | None,
    data_revision: str | None,
) -> str:
    """The public ref an ``EnergyCorrectionScheme`` row with these identity fields is given on insert."""
    return make_content_ref(
        PREFIXES["EnergyCorrectionScheme"],
        _canonical_energy_correction_scheme(
            SimpleNamespace(
                kind=kind,
                name=name,
                level_of_theory_id=level_of_theory_id,
                frequency_level_of_theory_id=frequency_level_of_theory_id,
                source_literature_id=source_literature_id,
                software_release_id=software_release_id,
                workflow_tool_release_id=workflow_tool_release_id,
                data_revision=data_revision,
            )
        ),
    )


def _canonical_composite_scheme(obj: Any) -> str | None:
    """CompositeScheme identity: its ``definition_hash``.

    ``None`` when the hash is not set yet, so the dispatcher falls back to an
    opaque ref rather than minting a ref from an empty identity. The resolver
    always sets the hash before the insert.
    """
    definition_hash = getattr(obj, "definition_hash", None)
    if definition_hash:
        return f"csch:definition_hash={definition_hash}"
    return None


def _canonical_method_catalogue(obj: Any) -> str:
    return f"method_catalogue:key={obj.key}"


def _canonical_basis_set_catalogue(obj: Any) -> str:
    return f"basis_set_catalogue:key={obj.key}"


def _canonical_selection_ordering(obj: Any) -> str:
    """A published ordering version: its name, version and the digest of its rules."""
    return f"selection_ordering:name={obj.name};version={obj.version};rules_digest={obj.rules_digest}"


# Dispatch table from class name → canonical-identity extractor.
# Extractors may return ``None`` to signal "no canonical identity
# available, fall back to opaque ref" (see ``_canonical_literature`` and
# ``_canonical_chem_reaction``).
_CANONICALIZERS: dict[str, Callable[[Any], str | None]] = {
    "Species": _canonical_species,
    "ChemReaction": _canonical_chem_reaction,
    "Geometry": _canonical_geometry,
    "LevelOfTheory": _canonical_lot,
    "Software": _canonical_software,
    "SoftwareRelease": _canonical_software_release,
    "WorkflowTool": _canonical_workflow_tool,
    "WorkflowToolRelease": _canonical_workflow_tool_release,
    "Literature": _canonical_literature,
    "ConformerAssignmentScheme": _canonical_conformer_assignment_scheme,
    "FrequencyScaleFactor": _canonical_frequency_scale_factor,
    "EnergyCorrectionScheme": _canonical_energy_correction_scheme,
    "CompositeScheme": _canonical_composite_scheme,
    "MethodCatalogue": _canonical_method_catalogue,
    "BasisSetCatalogue": _canonical_basis_set_catalogue,
    "SelectionOrdering": _canonical_selection_ordering,
}


# ---------------------------------------------------------------------------
# Per-row dispatch
# ---------------------------------------------------------------------------


def generate_ref_for(obj: Any) -> str:
    """Return the public ref appropriate for ``obj``.

    Dispatches by the ORM class name:

    - Content-derived classes use ``make_content_ref`` over the per-class
      canonical identity (see ``_CANONICALIZERS``).
    - Event/opaque classes use ``make_opaque_ref``.

    :raises ValueError: if the object's class name is not in PREFIXES,
        i.e. the class isn't on the ref-bearing list.
    """
    cls_name = type(obj).__name__
    prefix = PREFIXES.get(cls_name)
    if prefix is None:
        raise ValueError(
            f"{cls_name!r} is not a public-ref-bearing class. "
            "Add it to PREFIXES in app.services.public_refs first."
        )
    if cls_name in _CONTENT_DERIVED:
        canonical = _CANONICALIZERS[cls_name](obj)
        # Some canonicalizers (notably literature without DOI/ISBN)
        # legitimately return None when the row's canonical content is
        # incomplete — fall back to an opaque ref in that case.
        if canonical is not None:
            return make_content_ref(prefix, canonical)
    return make_opaque_ref(prefix)


def ensure_public_ref(obj: Any) -> str:
    """If ``obj.public_ref`` is unset, generate and assign one.

    Returns the ref currently on the object. Safe to call repeatedly —
    once a ref is set it is never overwritten (even if the underlying
    canonical identity changes later, which would be a separate
    integrity problem).
    """
    current = getattr(obj, "public_ref", None)
    if current:
        return current
    ref = generate_ref_for(obj)
    obj.public_ref = ref
    return ref


def public_refs_by_id(session: Any, model_cls: type, ids: Any) -> dict[int, str]:
    """Return ``{row id: public ref}`` for the given rows of *model_cls*.

    The producer-facing responses that still carry an integer id use this to
    name the same row by its ref beside it (the sibling-ref rule). One query, whatever the
    number of ids; an id with no row, or a row with no ref yet, is left out
    rather than mapped to ``None`` so a caller cannot mistake "absent" for a
    ref.
    """
    from sqlalchemy import select

    wanted = {int(i) for i in ids}
    if not wanted:
        return {}
    rows = session.execute(
        select(model_cls.id, model_cls.public_ref).where(model_cls.id.in_(wanted))
    ).all()
    return {row_id: ref for row_id, ref in rows if ref}


# ---------------------------------------------------------------------------
# SQLAlchemy event listener — wired in app.db.base when Base is imported
# ---------------------------------------------------------------------------


def install_public_ref_listener() -> None:
    """Install a global ``before_insert`` listener that auto-populates
    ``public_ref`` on any ref-bearing ORM row that doesn't already have one.

    Idempotent: safe to call multiple times; the second call is a no-op
    because SQLAlchemy short-circuits duplicate listener registration
    for the same callable.
    """
    @event.listens_for(Mapper, "before_insert")
    def _before_insert(mapper, connection, target):
        cls_name = type(target).__name__
        if cls_name not in PREFIXES:
            return
        if not getattr(target, "public_ref", None):
            target.public_ref = generate_ref_for(target)


# ---------------------------------------------------------------------------
# Backfill helper
# ---------------------------------------------------------------------------


def backfill_public_refs(session: Session) -> dict[str, int]:
    """Fill missing ``public_ref`` rows for every ref-bearing class.

    Returns a dict of ``{table_name: filled_count}``. Safe to run against
    a database where most rows already have refs; only rows with NULL
    refs are updated. Callers must commit the session.

    Intended for use against existing dev DBs after the initial migration
    has been edited to add public_ref columns; the test fixture rebuilds
    the DB per session so test rows pick up refs at INSERT time via the
    event listener instead.
    """
    # Imports done lazily so this module stays importable from places
    # that don't have the full ORM available (e.g. Alembic env).
    from app.db.models.calculation import Calculation
    from app.db.models.composite_scheme import CompositeScheme
    from app.db.models.energy_correction import (
        EnergyCorrectionScheme,
        FrequencyScaleFactor,
    )
    from app.db.models.geometry import Geometry
    from app.db.models.kinetics import Kinetics
    from app.db.models.level_of_theory import LevelOfTheory
    from app.db.models.literature import Literature
    from app.db.models.molecular_property_observation import (
        MolecularPropertyObservation,
    )
    from app.db.models.reaction import ChemReaction, ReactionEntry
    from app.db.models.reproducibility_assessment import RecordReproducibilityAssessment
    from app.db.models.software import Software, SoftwareRelease
    from app.db.models.species import (
        ConformerAssignmentScheme,
        ConformerGroup,
        ConformerObservation,
        Species,
        SpeciesEntry,
    )
    from app.db.models.statmech import Statmech
    from app.db.models.submission import Submission
    from app.db.models.thermo import Thermo
    from app.db.models.transition_state import (
        TransitionState,
        TransitionStateEntry,
    )
    from app.db.models.transport import Transport
    from app.db.models.workflow import WorkflowTool, WorkflowToolRelease

    classes = [
        Species, SpeciesEntry,
        ChemReaction, ReactionEntry,
        Thermo, Kinetics,
        Calculation,
        Geometry,
        ConformerGroup, ConformerObservation, ConformerAssignmentScheme,
        Statmech, Transport,
        TransitionState, TransitionStateEntry,
        LevelOfTheory,
        Software, SoftwareRelease,
        WorkflowTool, WorkflowToolRelease,
        Literature,
        FrequencyScaleFactor, EnergyCorrectionScheme,
        CompositeScheme,
        Submission,
        RecordReproducibilityAssessment,
        MolecularPropertyObservation,
    ]

    counts: dict[str, int] = {}
    for cls in classes:
        rows = session.query(cls).filter(cls.public_ref.is_(None)).all()
        n = 0
        for row in rows:
            row.public_ref = generate_ref_for(row)
            n += 1
        counts[cls.__tablename__] = n
        if rows:
            session.flush()
    return counts


__all__ = [
    "PREFIXES",
    "PUBLIC_REF_BODY_LEN",
    "PUBLIC_REF_LEN",
    "backfill_public_refs",
    "ensure_public_ref",
    "generate_ref_for",
    "install_public_ref_listener",
    "make_content_ref",
    "make_opaque_ref",
]
