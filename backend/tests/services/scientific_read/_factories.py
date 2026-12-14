"""Lightweight ORM factory helpers for scientific_read service tests.

These build up the minimum fixture data needed to exercise service-layer
behavior without going through the upload workflow. They commit nothing —
the per-test transaction in conftest rolls back at end of test.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.calculation import (
    ArtifactIntegrityEvent,
    Calculation,
    CalculationArtifact,
    CalculationDependency,
    CalculationFreqMode,
    CalculationFreqResult,
    CalculationGeometryValidation,
    CalculationHessian,
    CalculationInputGeometry,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationSCFStability,
    CalculationSpinDiagnostic,
    CalculationSPResult,
)
from app.db.models.common import (
    AppliedCorrectionComponentKind,
    AppUserRole,
    ArrheniusAUnits,
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationType,
    ConformerSelectionKind,
    EnergyCorrectionApplicationRole,
    EnergyCorrectionSchemeKind,
    EnergyUnit,
    EnthalpyReferenceKind,
    FrequencyScaleKind,
    HessianSource,
    ImaginaryModeDisposition,
    KineticsModelKind,
    MeliusBacComponentKind,
    MolecularPropertyKind,
    MoleculeKind,
    ReactionRole,
    RecordReviewStatus,
    SCFStabilityStatus,
    ScientificOriginKind,
    SpeciesEntryStateKind,
    SpinTreatment,
    StationaryPointKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    StereoKind,
    StereoResolution,
    SubmissionRecordType,
    ThermoCalculationRole,
    ThermoTargetKind,
    TorsionTreatmentKind,
    TransitionStateEntryStatus,
    TransportCalculationRole,
    ValidationStatus,
)
from app.db.models.common import (
    ScientificOriginKind as _ScientificOriginKind,
)
from app.db.models.energy_correction import (
    AppliedEnergyCorrection,
    AppliedEnergyCorrectionComponent,
    EnergyCorrectionScheme,
    EnergyCorrectionSchemeAtomParam,
    EnergyCorrectionSchemeBondParam,
    EnergyCorrectionSchemeComponentParam,
    FrequencyScaleFactor,
)
from app.db.models.external_source import ExternalSource, ExternalSourceRecord
from app.db.models.geometry import Geometry, GeometryAtom
from app.db.models.kinetics import Kinetics
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.literature import Literature
from app.db.models.molecular_property_observation import (
    MolecularPropertyObservation,
)
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
    ReactionParticipant,
)
from app.db.models.record_review import RecordReview
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import (
    ConformerGroup,
    ConformerObservation,
    ConformerSelection,
    Species,
    SpeciesEntry,
)
from app.db.models.statmech import (
    Statmech,
    StatmechElectronicLevel,
    StatmechSourceCalculation,
    StatmechTorsion,
    StatmechTorsionDefinition,
)
from app.db.models.thermo import (
    Thermo,
    ThermoNASA,
    ThermoNASA9Interval,
    ThermoPoint,
    ThermoSourceCalculation,
    ThermoWilhoit,
)
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.db.models.transport import Transport, TransportSourceCalculation
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.services.evidence_basis import PRODUCT_RECORD_TYPES
from app.services.species_resolution import null_safe_equals

_INCHI_COUNTER = 0


def next_inchi_key(prefix: str = "ABCDEF") -> str:
    """Generate a unique-looking InChI key for tests (27 chars total)."""
    global _INCHI_COUNTER
    _INCHI_COUNTER += 1
    stem = f"{prefix}{_INCHI_COUNTER:0>21}"
    return stem[:27]


_SMILES_COUNTER = 0


#: Linear alkanes up to this length, then a second scheme. A long serial run generates thousands of species, and
#: ``"C" * n`` passes the 2048-character SMILES bound of the search request after ~2000 of them, which failed
#: ``test_min_review_status_excluding_every_entry_still_returns_the_species`` (a ``ValidationError``) by position in
#: the run, not by anything it does.
_LINEAR_LIMIT = 1500


def _smiles_for(n: int) -> str:
    """The n-th generated SMILES: ``"C" * n`` up to :data:`_LINEAR_LIMIT`, then ``C...C[Si]C...C`` (a distinct, short,
    RDKit-valid pair of chain lengths per n; no test uses a silane literal)."""
    if n <= _LINEAR_LIMIT:
        return "C" * n
    left, right = divmod(n - _LINEAR_LIMIT, 1000)
    # The arms differ (right arm longer by at least one): the species key is canonical, and ``C..C[Si]C..C`` with equal
    # or swapped arms canonicalises to the same SMILES, which would make two n one species. Both arms are non-empty:
    # one alkyl arm on the bare Si gives an odd electron count, and a generated species is closed-shell.
    return "C" * (left + 1) + "[Si]" + "C" * (left + 2 + right)


def unique_smiles(session: Session | None = None) -> str:
    """Return a distinct, RDKit-valid SMILES per call (linear alkane).

    With a ``session`` the value is also checked against the species table and skipped when taken: a SMILES search
    matches on the SMILES alone (any multiplicity), so a row another test COMMITTED to the shared database
    with the same SMILES would be returned beside the species a test just made. Tests that search by the SMILES they
    generated pass their session.

    Species identity is (smiles, charge, multiplicity), so
    fixtures that need several *distinct* species — or that run against the
    shared session-scoped DB where other tests committed common SMILES —
    must not reuse a literal like ``"CCO"``. Callers that assert on a
    specific SMILES still pass one explicitly.
    """
    global _SMILES_COUNTER
    while True:
        _SMILES_COUNTER += 1
        # Canonical, as stored: a search flattens its query to the species key, so a spelling that is not
        # already canonical (``C...C[Si]C...C`` with unequal arms) would never match the row made from it.
        from app.chemistry.species import display_identity
        from app.services.scientific_read.structure_query import identity_key_of_query

        candidate = display_identity(_smiles_for(_SMILES_COUNTER))[0]
        key = identity_key_of_query(candidate)
        if session is None or session.scalar(select(Species.id).where(Species.identity_inchi_fixedh == key).limit(1)) is None:
            return candidate


def _fits_parity(smiles: str, charge: int, multiplicity: int) -> bool | None:
    """Whether *multiplicity* has the parity of the electron count of *smiles* at *charge*; ``None`` when RDKit cannot read it."""
    from rdkit import Chem

    from app.chemistry.species import electron_count

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    return (multiplicity % 2 == 0) == (electron_count(mol, charge) % 2 == 1)


def _radical_variant(smiles: str) -> str | None:
    """*smiles* with its first carbon turned into a ``[CH2]`` radical (one electron fewer); ``None`` without a leading C."""
    if not smiles.startswith("C"):
        return None
    from app.chemistry.species import display_identity

    return display_identity("[CH2]" + smiles[1:])[0]


def _generated_smiles(session: Session, charge: int, multiplicity: int | None) -> str:
    """A generated SMILES not yet stored whose electron parity allows *multiplicity* (any when ``None``)."""
    from app.services.scientific_read.structure_query import identity_key_of_query

    while True:
        candidate: str | None = unique_smiles(session)
        if multiplicity is None or _fits_parity(candidate, charge, multiplicity):
            return candidate
        candidate = _radical_variant(candidate)
        if candidate is None or not _fits_parity(candidate, charge, multiplicity):
            continue
        key = identity_key_of_query(candidate)
        if session.scalar(select(Species.id).where(Species.identity_inchi_fixedh == key).limit(1)) is None:
            return candidate


def make_species(
    session: Session,
    *,
    smiles: str | None = None,
    inchi_key: str | None = None,
    charge: int = 0,
    multiplicity: int | None = None,
    kind: MoleculeKind = MoleculeKind.molecule,
    stereo_kind: StereoKind = StereoKind.achiral,
    identity_key: str | None = None,
) -> Species:
    """Resolve a test Species by its production graph-identity key.

    ``identity_key`` states the row's ``identity_inchi_fixedh`` for a test that needs two live rows whose SMILES name
    one structure; left out, the key is the structure's.

    ``Species.public_ref`` is content-addressed, and production enforces the
    same ``(smiles, charge, multiplicity)`` identity.  Shared test databases
    can therefore already contain ordinary colliders such as water or argon;
    return that row instead of trying to manufacture a duplicate with a fake
    InChI key.

    ``multiplicity`` left out is 1, or 2 when the electron count is odd. A stated multiplicity of the wrong parity
    raises for a given ``smiles``, as an upload would be refused; for a generated SMILES it picks a radical one.
    A SMILES RDKit cannot read is stored as stated.
    """
    if smiles is not None:
        resolved_smiles = smiles
    else:
        # A generated SMILES must not collide with a species another test COMMITTED to the shared session database:
        # `get-or-create` below would then hand back that species (with its entries and reviews) as if it were new, and
        # which counter value collides depends on how many species every earlier test generated.
        resolved_smiles = _generated_smiles(session, charge, multiplicity)
    if multiplicity is None:
        multiplicity = 1 if _fits_parity(resolved_smiles, charge, 1) is not False else 2
    elif _fits_parity(resolved_smiles, charge, multiplicity) is False:
        raise ValueError(f"multiplicity {multiplicity} cannot have the electron parity of {resolved_smiles!r} at charge {charge}")
    existing = session.scalar(
        select(Species).where(
            Species.kind == kind,
            Species.smiles == resolved_smiles,
            Species.charge == charge,
            Species.multiplicity == multiplicity,
        )
    )
    if existing is not None:
        return existing
    if identity_key is None and re.search(r":\d+\]", resolved_smiles):
        identity_key = resolved_smiles  # an atom-mapped SMILES is a test label for a distinct row
    if identity_key is None:
        from app.chemistry.identity_key import identity_key_of_smiles
        from app.db.models.species import identity_key_is

        structural = identity_key_of_smiles(resolved_smiles)
        taken = structural and session.scalar(
            select(Species.id)
            .where(identity_key_is(structural), Species.charge == charge, Species.multiplicity == multiplicity)
            .where(Species.merged_into_species_id.is_(None))
            .limit(1)
        )
        if taken:
            identity_key = resolved_smiles  # another label for a structure already stored stays a row of its own
    extra = {} if identity_key is None else {"identity_inchi_fixedh": identity_key}
    species = Species(
        kind=kind,
        smiles=resolved_smiles,
        inchi_key=inchi_key or next_inchi_key(),
        **extra,
        charge=charge,
        multiplicity=multiplicity,
        stereo_kind=stereo_kind,
    )
    session.add(species)
    session.flush()
    return species


def make_species_entry(
    session: Session,
    species: Species,
    *,
    kind: StationaryPointKind = StationaryPointKind.minimum,
    electronic_state_kind: SpeciesEntryStateKind = SpeciesEntryStateKind.ground,
    stereo_label: str | None = None,
    electronic_state_label: str | None = None,
    term_symbol: str | None = None,
    isotope_key: str | None = None,
) -> SpeciesEntry:
    """Resolve a SpeciesEntry attached to a Species, creating it if absent.

    Get-or-create, for the same reason :func:`make_species` is: the two are
    almost always called as a pair, and once ``make_species`` returns a row
    another suite has already committed, a blind ``INSERT`` here violates
    ``uq_species_entry_species_id`` — which is unique on
    ``(species_id, stereo_descriptor, electronic_state_kind, electronic_state_label,
    term_symbol, isotope_key)`` with ``NULLS NOT DISTINCT``. Every one of
    those discriminators is a parameter here and every one participates in the
    get-or-create lookup, so two calls that differ in any of them produce two
    rows and two calls that agree produce one -- which is exactly the
    constraint, and is what lets a test build the pair of entries that differ
    only by ``stereo_label`` (cis- and trans-diazene under one ``N=N``).
    ``kind`` is deliberately not part of the lookup: it is not part of the
    constraint, so treating it as identity here would ask for a row the
    database cannot hold.

    Populates the RDKit cartridge ``mol`` column from the parent
    species's SMILES so structure-search tests exercise the same
    indexed path as production (the real resolver does the same on
    insert via :mod:`app.services.species_resolution`).

    Some tests use placeholder SMILES (e.g. ``"C1"``) that the
    cartridge cannot parse; for those we leave ``mol`` NULL — same as
    the migration backfill behavior and the structure-search service
    treats NULL ``mol`` rows as un-searchable.
    """
    import re

    from rdkit import Chem

    # ``stereo_label`` is display text; the entry's key is ``stereo_descriptor``, whose vocabulary is
    # closed. A caller that passes a descriptor-shaped label means that configuration. A caller that passes free text
    # only wants two entries of one species to be different rows, so it is carried on ``term_symbol``, a key column
    # with no vocabulary, and kept as the label too.
    stereo_descriptor = (
        stereo_label if stereo_label is not None and re.fullmatch(r"[RSEZ?](,[RSEZ?])*", stereo_label) else None
    )
    if stereo_label is not None and stereo_descriptor is None and term_symbol is None:
        term_symbol = stereo_label[:64]
    stereo_resolution = (
        None
        if stereo_descriptor is None
        else (
            StereoResolution.resolved
            if "?" not in stereo_descriptor
            else StereoResolution.partial
            if stereo_descriptor.replace("?", "").replace(",", "")
            else StereoResolution.unresolved
        )
    )

    existing = session.scalar(
        select(SpeciesEntry).where(
            SpeciesEntry.species_id == species.id,
            null_safe_equals(SpeciesEntry.stereo_descriptor, stereo_descriptor),
            SpeciesEntry.electronic_state_kind == electronic_state_kind,
            null_safe_equals(
                SpeciesEntry.electronic_state_label, electronic_state_label
            ),
            null_safe_equals(SpeciesEntry.term_symbol, term_symbol),
            null_safe_equals(SpeciesEntry.isotope_key, isotope_key),
        )
    )
    if existing is not None:
        return existing

    mol_value: str | None = None
    if species.smiles is not None:
        parsed = Chem.MolFromSmiles(species.smiles)
        if parsed is not None:
            mol_value = Chem.MolToSmiles(parsed, canonical=True)

    entry = SpeciesEntry(
        species_id=species.id,
        kind=kind,
        electronic_state_kind=electronic_state_kind,
        stereo_label=stereo_label,
        stereo_descriptor=stereo_descriptor,
        stereo_resolution=stereo_resolution,
        electronic_state_label=electronic_state_label,
        term_symbol=term_symbol,
        isotope_key=isotope_key,
        mol=mol_value,
    )
    session.add(entry)
    session.flush()
    return entry


_TERMINAL_STATUSES = {
    RecordReviewStatus.approved,
    RecordReviewStatus.rejected,
    RecordReviewStatus.deprecated,
}

_REVIEWER_COUNTER = 0


def _ensure_reviewer(session: Session) -> int:
    """Create a curator AppUser for tests requiring a reviewed_by FK."""
    global _REVIEWER_COUNTER
    _REVIEWER_COUNTER += 1
    user = AppUser(
        username=f"sci_read_reviewer_{_REVIEWER_COUNTER}",
        role=AppUserRole.curator,
    )
    session.add(user)
    session.flush()
    return user.id


def set_review(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    status: RecordReviewStatus,
    reviewed_by: int | None = None,
    note: str | None = None,
    log_approved_calculation: bool = True,
    store_energy: bool = True,
) -> RecordReview:
    """Set a polymorphic RecordReview row for a record.

    Terminal statuses (``approved``, ``rejected``, ``deprecated``) require
    a ``reviewed_by`` user — one is created on the fly if not supplied.

    A product record gets its derived evidence basis on the row. Before it is
    approved it is backed with calculations and output logs
    (:func:`tests.services.scientific_read._backing.back_with_outputs`).

    ``log_approved_calculation`` attaches an output log to a calculation before
    it is approved, because an approved calculation is frozen and a product
    record approved after it could not be given one. Pass ``False`` for a
    world that needs an approved calculation with no output log. ``store_energy=False`` leaves the calculation
    without an energy it does not state, so a world that needs a null energy keeps it.
    """
    from tests.services.scientific_read._backing import (
        back_with_outputs,
        log_calculations,
        stamped_basis,
        stamped_gaps,
    )

    if status in _TERMINAL_STATUSES and reviewed_by is None:
        reviewed_by = _ensure_reviewer(session)
    if status is RecordReviewStatus.approved and record_type in PRODUCT_RECORD_TYPES:
        back_with_outputs(session, record_type, record_id)
    if (
        log_approved_calculation
        and status is RecordReviewStatus.approved
        and record_type is SubmissionRecordType.calculation
    ):
        log_calculations(session, [record_id], energies=store_energy)
    basis = stamped_basis(session, record_type, record_id)

    now = datetime.now(timezone.utc)
    gaps = stamped_gaps(session, record_type, record_id)
    review = session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )
    if review is not None:
        # A product record's factory already wrote its not-reviewed row.
        review.status = status
        review.reviewed_at = now
        review.reviewed_by = reviewed_by
        review.note = note
        review.evidence_basis = basis
        review.evidence_gaps = gaps
        review.basis_checked_at = now if basis is not None else None
        session.flush()
        return review
    review = RecordReview(
        record_type=record_type,
        record_id=record_id,
        status=status,
        reviewed_at=now,
        reviewed_by=reviewed_by,
        note=note,
        evidence_basis=basis,
        evidence_gaps=gaps,
        basis_checked_at=now if basis is not None else None,
    )
    session.add(review)
    session.flush()
    return review


def stamp_not_reviewed(
    session: Session, record_type: SubmissionRecordType, record_id: int, *, backed: bool = True
) -> None:
    """Give a product record the review row a deposit gives it: not reviewed, with its derived basis.

    ``backed`` first adds the calculations and output logs the record needs to be calculation-backed. ``backed=False``
    stamps the record as deposited (a reference tier basis unless the test already attached its own calculations).
    ``backed=None`` writes no review row at all, for a test that writes its own.
    """
    from tests.services.scientific_read._backing import back_with_outputs, stamped_basis, stamped_gaps

    if backed is None:
        return
    if backed:
        back_with_outputs(session, record_type, record_id, expire=False)
    basis = stamped_basis(session, record_type, record_id)
    gaps = stamped_gaps(session, record_type, record_id)
    existing = session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )
    if existing is not None:
        existing.evidence_basis, existing.evidence_gaps = basis, gaps
        existing.basis_checked_at = datetime.now(timezone.utc)
    else:
        session.add(
            RecordReview(
                record_type=record_type,
                record_id=record_id,
                status=RecordReviewStatus.not_reviewed,
                evidence_basis=basis,
                evidence_gaps=gaps,
                basis_checked_at=datetime.now(timezone.utc),
            )
        )
    session.flush()


def restamp(session: Session, record_type: SubmissionRecordType, record_id: int) -> None:
    """Re-derive a product record's basis and gaps onto its review row (writing a not-reviewed one if it has none)."""
    from tests.services.scientific_read._backing import stamped_basis, stamped_gaps

    review = session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )
    if review is None:
        stamp_not_reviewed(session, record_type, record_id, backed=False)
        return
    review.evidence_basis = stamped_basis(session, record_type, record_id)
    review.evidence_gaps = stamped_gaps(session, record_type, record_id)
    review.basis_checked_at = datetime.now(timezone.utc)
    session.flush()


def make_lot(
    session: Session,
    *,
    method: str = "wb97xd",
    basis: str | None = "def2tzvp",
    spin_treatment: SpinTreatment | None = None,
    dispersion: str | None = None,
    solvent: str | None = None,
) -> LevelOfTheory:
    """Create or fetch a LevelOfTheory row.

    The ``lot_hash`` column is uniquely constrained; repeated calls with
    the same (method, basis, spin_treatment) reuse the existing row so
    factory callers don't trip the constraint when they don't care which
    LOT they get. ``spin_treatment`` is folded into the hash:
    this is what lets a caller build the "two LOTs share method/basis,
    differ only in spin_treatment" fixture the join-on-FK-not-text
    invariant is tested against.
    """
    import hashlib

    from sqlalchemy import select as _select

    spin_key = spin_treatment.value if spin_treatment is not None else ""
    raw = f"{method}|{basis or ''}|{spin_key}".encode()
    if dispersion is not None or solvent is not None:
        # Only when given, so every existing caller keeps its hash.
        raw += f"|{dispersion or ''}|{solvent or ''}".encode()
    lot_hash = hashlib.sha256(raw).hexdigest()
    existing = session.scalar(
        _select(LevelOfTheory).where(LevelOfTheory.lot_hash == lot_hash)
    )
    if existing is not None:
        return existing
    lot = LevelOfTheory(
        method=method,
        basis=basis,
        spin_treatment=spin_treatment,
        dispersion=dispersion,
        solvent=solvent,
        lot_hash=lot_hash,
    )
    session.add(lot)
    session.flush()
    return lot


def make_calculation(
    session: Session,
    *,
    type: CalculationType = CalculationType.opt,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    lot_id: int | None = None,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    conformer_observation_id: int | None = None,
    energy: bool = False,
) -> Calculation:
    """Create a minimal Calculation row.

    Either ``species_entry_id`` or ``transition_state_entry_id`` should be
    provided in realistic data, but neither is enforced here — tests can
    override. ``energy=True`` gives a single point, optimisation or composite its energy value.
    """
    calc = Calculation(
        type=type,
        species_entry_id=species_entry_id,
        transition_state_entry_id=transition_state_entry_id,
        lot_id=lot_id,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        conformer_observation_id=conformer_observation_id,
    )
    session.add(calc)
    session.flush()
    if energy:
        store_energy_if_missing(session, calc)
    return calc


def make_chem_reaction(
    session: Session,
    *,
    reactants: list[Species],
    products: list[Species],
    stoichiometry_hash: str | None = None,
) -> ChemReaction:
    """Get-or-create a ChemReaction with participants, keyed by ``stoichiometry_hash``.

    Behavior:

    - ``stoichiometry_hash`` is computed from participants by default
      (mirroring ``app.services.reaction_resolution``), so the public-ref
      listener takes the content-derived path.
    - If a ChemReaction with that hash already exists in the session, it is
      returned as-is. This mirrors the resolver's dedup contract and means
      successive calls with the same participants do not violate the
      ``stoichiometry_hash`` unique constraint.
    - To force a distinct row, pass distinct participants or supply an
      explicit ``stoichiometry_hash`` override.
    """
    from sqlalchemy import select as _select

    if stoichiometry_hash is None:
        from collections import Counter

        from app.services.reaction_resolution import reaction_stoichiometry_hash

        stoichiometry_hash = reaction_stoichiometry_hash(
            dict(Counter(sp.id for sp in reactants)),
            dict(Counter(sp.id for sp in products)),
        )

    existing = session.scalar(
        _select(ChemReaction).where(
            ChemReaction.stoichiometry_hash == stoichiometry_hash
        )
    )
    if existing is not None:
        return existing

    reaction = ChemReaction(stoichiometry_hash=stoichiometry_hash)
    session.add(reaction)
    session.flush()

    # Collapse duplicates into stoichiometry (A + A -> stoichiometry=2),
    # mirroring the compressed participant contract of the resolver and
    # matching the Counter-based hash computed above.
    from collections import Counter as _Counter

    for sp_id, count in _Counter(sp.id for sp in reactants).items():
        session.add(
            ReactionParticipant(
                reaction_id=reaction.id,
                species_id=sp_id,
                side=1,
                stoichiometry=count,
            )
        )
    for sp_id, count in _Counter(sp.id for sp in products).items():
        session.add(
            ReactionParticipant(
                reaction_id=reaction.id,
                species_id=sp_id,
                side=2,
                stoichiometry=count,
            )
        )
    session.flush()
    return reaction


def make_reaction_entry(
    session: Session,
    *,
    reaction: ChemReaction,
    reactant_entries: list[SpeciesEntry],
    product_entries: list[SpeciesEntry],
) -> ReactionEntry:
    """Create a ReactionEntry plus its structure participants."""
    entry = ReactionEntry(reaction_id=reaction.id)
    session.add(entry)
    session.flush()

    for idx, se in enumerate(reactant_entries, start=1):
        session.add(
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=se.id,
                role=ReactionRole.reactant,
                participant_index=idx,
            )
        )
    for idx, se in enumerate(product_entries, start=1):
        session.add(
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=se.id,
                role=ReactionRole.product,
                participant_index=idx,
            )
        )
    session.flush()
    return entry


def make_transition_state(
    session: Session,
    *,
    reaction_entry: ReactionEntry,
    label: str | None = None,
    note: str | None = None,
) -> TransitionState:
    """Create a TransitionState attached to *reaction_entry*."""
    ts = TransitionState(
        reaction_entry_id=reaction_entry.id,
        label=label,
        note=note,
    )
    session.add(ts)
    session.flush()
    return ts


def make_transition_state_entry(
    session: Session,
    *,
    transition_state: TransitionState,
    charge: int = 0,
    multiplicity: int = 2,
    status: TransitionStateEntryStatus = TransitionStateEntryStatus.optimized,
    unmapped_smiles: str | None = None,
) -> TransitionStateEntry:
    """Create a TransitionStateEntry attached to *transition_state*."""
    tse = TransitionStateEntry(
        transition_state_id=transition_state.id,
        charge=charge,
        multiplicity=multiplicity,
        status=status,
        unmapped_smiles=unmapped_smiles,
    )
    session.add(tse)
    session.flush()
    return tse


def make_kinetics(
    session: Session,
    *,
    reaction_entry: ReactionEntry,
    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed,
    model_kind: KineticsModelKind = KineticsModelKind.modified_arrhenius,
    a: float | None = 1.2e-12,
    a_units: ArrheniusAUnits | None = ArrheniusAUnits.cm3_molecule_s,
    n: float | None = 2.1,
    t0_k: float = 1.0,
    ea_kj_mol: float | None = 15.4,
    tmin_k: float | None = 300.0,
    tmax_k: float | None = 2000.0,
    tunneling_model: str | None = None,
    direction=None,
    network_kinetics_id: int | None = None,
    is_third_body: bool = False,
    pressure_context=None,
    pressure_bar: float | None = None,
    degeneracy: float | None = None,
    a_uncertainty: float | None = None,
    a_uncertainty_kind=None,
    n_uncertainty: float | None = None,
    ea_uncertainty_kj_mol: float | None = None,
    backed: bool = True,
) -> Kinetics:
    """Create a Kinetics row attached to a reaction entry.

    ``backed`` (the default) makes it calculation-backed with a not-reviewed review row, as a deposited scientific
    record is; ``backed=False`` leaves the calculations to the test.
    """
    k = Kinetics(
        reaction_entry_id=reaction_entry.id,
        scientific_origin=scientific_origin,
        model_kind=model_kind,
        a=a,
        a_units=a_units,
        n=n,
        t0_k=t0_k,
        ea_kj_mol=ea_kj_mol,
        tmin_k=tmin_k,
        tmax_k=tmax_k,
        tunneling_model=tunneling_model,
        direction=direction,
        network_kinetics_id=network_kinetics_id,
        is_third_body=is_third_body,
        pressure_context=pressure_context,
        pressure_bar=pressure_bar,
        degeneracy=degeneracy,
        a_uncertainty=a_uncertainty,
        a_uncertainty_kind=a_uncertainty_kind,
        n_uncertainty=n_uncertainty,
        ea_uncertainty_kj_mol=ea_uncertainty_kj_mol,
    )
    session.add(k)
    session.flush()
    stamp_not_reviewed(session, SubmissionRecordType.kinetics, k.id, backed=backed)
    return k


def make_additive_component(
    session: Session,
    *,
    reaction_entry: ReactionEntry,
    determination=None,
    determination_key: str = "parts",
    **kinetics_kwargs,
) -> Kinetics:
    """A kinetics row that is one additive component of a determination; the second term joins ``determination``."""
    from uuid import uuid4

    from app.db.models.common import KineticsDeterminationTargetKind, KineticsDirection, KineticsRepresentationRole
    from app.db.models.kinetics import KineticsDetermination

    k = make_kinetics(session, reaction_entry=reaction_entry, **kinetics_kwargs)
    if determination is None:
        determination = KineticsDetermination(
            reaction_entry_id=reaction_entry.id,
            direction=KineticsDirection.forward,
            target_kind=KineticsDeterminationTargetKind.whole_reaction,
            literature_id=make_literature(session).id,
            determination_key=determination_key,
            identity_hash=uuid4().hex * 2,
        )
        session.add(determination)
        session.flush()
    k.determination_id = determination.id
    k.representation_role = KineticsRepresentationRole.additive_component
    session.flush()
    return k


def attach_kinetics_arrhenius_entry(
    session: Session,
    *,
    kinetics: Kinetics,
    entry_index: int,
    a: float,
    a_units: ArrheniusAUnits = ArrheniusAUnits.cm3_molecule_s,
    n: float | None = None,
    ea_kj_mol: float | None = None,
):
    """Attach one sum-of-Arrhenius (DUPLICATE) term to a kinetics row."""
    from app.db.models.kinetics import KineticsArrheniusEntry

    row = KineticsArrheniusEntry(
        kinetics_id=kinetics.id,
        entry_index=entry_index,
        a=a,
        a_units=a_units,
        n=n,
        ea_kj_mol=ea_kj_mol,
    )
    session.add(row)
    session.flush()
    return row


def attach_kinetics_plog_entry(
    session: Session,
    *,
    kinetics: Kinetics,
    entry_index: int,
    pressure_bar: float,
    a: float,
    a_units: ArrheniusAUnits = ArrheniusAUnits.cm3_mol_s,
    n: float | None = None,
    ea_kj_mol: float | None = None,
    term_index: int = 0,
):
    """Attach one PLOG pressure entry to a kinetics row; a ``multi_plog`` term is 1 or more, a plain table is 0."""
    from app.db.models.kinetics import KineticsPlog

    row = KineticsPlog(
        kinetics_id=kinetics.id,
        **({"term_index": term_index} if term_index else {}),
        entry_index=entry_index,
        pressure_bar=pressure_bar,
        a=a,
        a_units=a_units,
        n=n,
        ea_kj_mol=ea_kj_mol,
    )
    session.add(row)
    session.flush()
    return row


def attach_kinetics_chebyshev(
    session: Session,
    *,
    kinetics: Kinetics,
    n_temperature: int,
    n_pressure: int,
    coefficients: list[list[float]],
    tmin_k: float | None = None,
    tmax_k: float | None = None,
    pmin_bar: float | None = None,
    pmax_bar: float | None = None,
):
    """Attach a Chebyshev k(T,P) surface to a kinetics row."""
    from app.db.models.kinetics import KineticsChebyshev

    row = KineticsChebyshev(
        kinetics_id=kinetics.id,
        n_temperature=n_temperature,
        n_pressure=n_pressure,
        tmin_k=tmin_k,
        tmax_k=tmax_k,
        pmin_bar=pmin_bar,
        pmax_bar=pmax_bar,
        coefficients=coefficients,
    )
    session.add(row)
    session.flush()
    return row


def attach_kinetics_falloff(
    session: Session,
    *,
    kinetics: Kinetics,
    low_a: float,
    low_a_units: ArrheniusAUnits = ArrheniusAUnits.cm6_mol2_s,
    low_n: float | None = None,
    low_ea_kj_mol: float | None = None,
    troe_alpha: float | None = None,
    troe_t3: float | None = None,
    troe_t1: float | None = None,
    troe_t2: float | None = None,
    sri_a: float | None = None,
    sri_b: float | None = None,
    sri_c: float | None = None,
    sri_d: float | None = None,
    sri_e: float | None = None,
):
    """Attach falloff (low-P Arrhenius + broadening) to a kinetics row."""
    from app.db.models.kinetics import KineticsFalloff

    row = KineticsFalloff(
        kinetics_id=kinetics.id,
        low_a=low_a,
        low_a_units=low_a_units,
        low_n=low_n,
        low_ea_kj_mol=low_ea_kj_mol,
        troe_alpha=troe_alpha,
        troe_t3=troe_t3,
        troe_t1=troe_t1,
        troe_t2=troe_t2,
        sri_a=sri_a,
        sri_b=sri_b,
        sri_c=sri_c,
        sri_d=sri_d,
        sri_e=sri_e,
    )
    session.add(row)
    session.flush()
    return row


def attach_kinetics_third_body_efficiency(
    session: Session,
    *,
    kinetics: Kinetics,
    collider_species: Species,
    efficiency: float,
):
    """Attach one per-collider third-body efficiency to a kinetics row."""
    from app.db.models.kinetics import KineticsThirdBodyEfficiency

    row = KineticsThirdBodyEfficiency(
        kinetics_id=kinetics.id,
        collider_species_id=collider_species.id,
        efficiency=efficiency,
    )
    session.add(row)
    session.flush()
    return row


def make_thermo_scalar(
    session: Session,
    *,
    species_entry: SpeciesEntry,
    h298_kj_mol: float = -12.3,
    s298_j_mol_k: float = 250.1,
    tmin_k: float | None = None,
    tmax_k: float | None = None,
    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    statmech_id: int | None = None,
    thermodynamic_target_kind: ThermoTargetKind | None = ThermoTargetKind.equilibrium_ensemble,
    backed: bool = True,
) -> Thermo:
    """Create a Thermo row with only scalar h298/s298 (no NASA, no points).

    ``backed`` (the default) makes it calculation-backed with a not-reviewed review row, as a deposited scientific
    record is; ``backed=False`` leaves the calculations to the test.

    It states the ``equilibrium_ensemble`` target so approval finds no gap; pass
    ``thermodynamic_target_kind=None`` for a row that states none and carries ``thermo_target_not_stated``.

    ``software_release_id`` / ``workflow_tool_release_id`` are the thermo's
    OWN provenance FKs (e.g. Arkane / ARC) — distinct from any software on
    a source calculation. See ``ThermoProvenance``.
    """
    t = Thermo(
        enthalpy_reference_kind=EnthalpyReferenceKind.formation_298k,
        thermodynamic_target_kind=thermodynamic_target_kind,
        species_entry_id=species_entry.id,
        scientific_origin=scientific_origin,
        h298_kj_mol=h298_kj_mol,
        s298_j_mol_k=s298_j_mol_k,
        tmin_k=tmin_k,
        tmax_k=tmax_k,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        statmech_id=statmech_id,
    )
    session.add(t)
    session.flush()
    stamp_not_reviewed(session, SubmissionRecordType.thermo, t.id, backed=backed)
    return t


def attach_thermo_source_calculation(
    session: Session,
    *,
    thermo: Thermo,
    calculation: Calculation,
    role: ThermoCalculationRole = ThermoCalculationRole.sp,
) -> ThermoSourceCalculation:
    """Link a Calculation to a Thermo with a given role."""
    row = ThermoSourceCalculation(
        thermo_id=thermo.id,
        calculation_id=calculation.id,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


def attach_thermo_nasa(
    session: Session,
    *,
    thermo: Thermo,
    t_low: float = 200.0,
    t_mid: float = 1000.0,
    t_high: float = 6000.0,
) -> ThermoNASA:
    """Attach a ThermoNASA child to an existing Thermo row."""
    nasa = ThermoNASA(
        thermo_id=thermo.id,
        t_low=t_low,
        t_mid=t_mid,
        t_high=t_high,
        a1=3.5,
        a2=0.0,
        a3=0.0,
        a4=0.0,
        a5=0.0,
        a6=-1000.0,
        a7=4.0,
        b1=3.2,
        b2=0.0,
        b3=0.0,
        b4=0.0,
        b5=0.0,
        b6=-950.0,
        b7=5.0,
    )
    session.add(nasa)
    session.flush()
    return nasa


def attach_thermo_nasa9(
    session: Session,
    *,
    thermo: Thermo,
) -> list[ThermoNASA9Interval]:
    """Attach two NASA-9 polynomial intervals to an existing Thermo row.

    NASA-9 interval bounds are NOT NULL, so their presence alone constitutes a
    valid, range-bearing thermo representation.
    """
    rows = [
        ThermoNASA9Interval(
            thermo_id=thermo.id,
            interval_index=1,
            t_min_k=200.0,
            t_max_k=1000.0,
            a1=1.0,
            a2=2.0,
            a3=3.0,
            a4=4.0,
            a5=5.0,
            a6=6.0,
            a7=7.0,
            a8=8.0,
            a9=9.0,
        ),
        ThermoNASA9Interval(
            thermo_id=thermo.id,
            interval_index=2,
            t_min_k=1000.0,
            t_max_k=6000.0,
            a1=1.1,
            a2=2.1,
            a3=3.1,
            a4=4.1,
            a5=5.1,
            a6=6.1,
            a7=7.1,
            a8=8.1,
            a9=9.1,
        ),
    ]
    session.add_all(rows)
    session.flush()
    return rows


def attach_thermo_wilhoit(
    session: Session,
    *,
    thermo: Thermo,
) -> ThermoWilhoit:
    """Attach a Wilhoit heat-capacity form to an existing Thermo row."""
    row = ThermoWilhoit(
        thermo_id=thermo.id,
        cp0_j_mol_k=33.0,
        cp_inf_j_mol_k=120.0,
        b_k=500.0,
        a0=1.0,
        a1=0.5,
        a2=0.25,
        a3=0.125,
        h0_kj_mol=-45.0,
        s0_j_mol_k=210.0,
    )
    session.add(row)
    session.flush()
    return row


def attach_thermo_points(
    session: Session,
    *,
    thermo: Thermo,
    temperatures_k: list[float],
    cp_j_mol_k: list[float | None] | None = None,
    h_kj_mol: list[float | None] | None = None,
    s_j_mol_k: list[float | None] | None = None,
    g_kj_mol: list[float | None] | None = None,
) -> list[ThermoPoint]:
    """Attach a list of ThermoPoint rows to an existing Thermo row.

    The optional value lists are positional, parallel to ``temperatures_k``
    (index *i* of each list belongs to ``temperatures_k[i]``). Omitted
    lists leave the corresponding column ``NULL`` on every row, matching
    the historical temperature-only behavior.
    """
    n = len(temperatures_k)

    def _column(values: list[float | None] | None) -> list[float | None]:
        if values is None:
            return [None] * n
        assert len(values) == n, "value list must be parallel to temperatures_k"
        return values

    cp_col = _column(cp_j_mol_k)
    h_col = _column(h_kj_mol)
    s_col = _column(s_j_mol_k)
    g_col = _column(g_kj_mol)

    rows = [
        ThermoPoint(
            thermo_id=thermo.id,
            temperature_k=temperatures_k[i],
            cp_j_mol_k=cp_col[i],
            h_kj_mol=h_col[i],
            s_j_mol_k=s_col[i],
            g_kj_mol=g_col[i],
        )
        for i in range(n)
    ]
    session.add_all(rows)
    session.flush()
    return rows


# ---------------------------------------------------------------------------
# Helpers: calc results, conformer, artifacts, dependencies, geometry
# ---------------------------------------------------------------------------


_GEOM_HASH_COUNTER = 0


def _next_geom_hash() -> str:
    global _GEOM_HASH_COUNTER
    _GEOM_HASH_COUNTER += 1
    return f"{_GEOM_HASH_COUNTER:0>64}"


def make_geometry(
    session: Session, *, natoms: int = 3, xyz_text: str | None = None
) -> Geometry:
    """Create a minimal Geometry row."""
    g = Geometry(natoms=natoms, geom_hash=_next_geom_hash(), xyz_text=xyz_text)
    session.add(g)
    session.flush()
    return g


def attach_sp_result(
    session: Session,
    *,
    calculation: Calculation,
    electronic_energy_hartree: float,
) -> CalculationSPResult:
    """Attach a CalculationSPResult row to an existing SP calculation."""
    row = CalculationSPResult(
        calculation_id=calculation.id,
        electronic_energy_hartree=electronic_energy_hartree,
    )
    session.add(row)
    session.flush()
    return row


def attach_opt_result(
    session: Session,
    *,
    calculation: Calculation,
    final_energy_hartree: float | None = None,
    converged: bool = True,
) -> CalculationOptResult:
    """Attach a CalculationOptResult row to an existing opt calculation."""
    row = CalculationOptResult(
        calculation_id=calculation.id,
        final_energy_hartree=final_energy_hartree,
        converged=converged,
    )
    session.add(row)
    session.flush()
    return row


def attach_output_geometry(
    session: Session,
    *,
    calculation: Calculation,
    geometry: Geometry,
    role: CalculationGeometryRole = CalculationGeometryRole.final,
    output_order: int = 1,
) -> CalculationOutputGeometry:
    """Attach a CalculationOutputGeometry link with the given role."""
    row = CalculationOutputGeometry(
        calculation_id=calculation.id,
        geometry_id=geometry.id,
        output_order=output_order,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


def attach_geometry_atoms(
    session: Session,
    *,
    geometry: Geometry,
    symbols: list[str],
    coords: list[list[float]],
) -> list[GeometryAtom]:
    """Attach per-atom coordinate rows to a geometry (1-based atom_index)."""
    rows: list[GeometryAtom] = []
    for i, (sym, (x, y, z)) in enumerate(zip(symbols, coords, strict=True), start=1):
        atom = GeometryAtom(
            geometry_id=geometry.id,
            atom_index=i,
            element=sym,
            x=x,
            y=y,
            z=z,
        )
        session.add(atom)
        rows.append(atom)
    session.flush()
    return rows


def attach_input_geometry(
    session: Session,
    *,
    calculation: Calculation,
    geometry: Geometry,
    input_order: int = 1,
) -> CalculationInputGeometry:
    """Attach a CalculationInputGeometry link (for sp/freq calcs)."""
    row = CalculationInputGeometry(
        calculation_id=calculation.id,
        geometry_id=geometry.id,
        input_order=input_order,
    )
    session.add(row)
    session.flush()
    return row


def attach_freq_result(
    session: Session,
    *,
    calculation: Calculation,
    frequencies_cm1: list[float],
    zpe_hartree: float | None = None,
    reduced_masses_amu: list[float | None] | None = None,
    force_constants_mdyne_angstrom: list[float | None] | None = None,
    imaginary_dispositions: list[ImaginaryModeDisposition | None] | None = None,
    reaction_coordinate_mode_index: int | None = None,
    imaginary_mode_tau_cm1: float | None = None,
    imaginary_mode_tau_basis: str | None = None,
    imaginary_mode_structural_flag: bool | None = None,
) -> CalculationFreqResult:
    """Attach a CalculationFreqResult plus its per-mode rows.

    Imaginary modes are supplied as negative wavenumbers; ``n_imag`` and
    ``imag_freq_cm1`` are derived from the sign, matching the schema's
    signed-frequency convention.

    Optional ``reduced_masses_amu`` / ``force_constants_mdyne_angstrom`` /
    ``imaginary_dispositions`` are positional-aligned with
    ``frequencies_cm1`` (same length) so tests can assert those per-mode
    columns surface through the read API; when omitted the columns stay
    ``NULL``. A disposition on a non-imaginary mode is refused by a CHECK
    constraint, so only supply one where the frequency is negative.

    The persisted imaginary-mode judgement -- ``reaction_coordinate_mode_index``,
    ``imaginary_mode_tau_cm1``, ``imaginary_mode_tau_basis`` and
    ``imaginary_mode_structural_flag`` -- defaults to NULL, matching a
    record deposited before that decision shipped. Tests that exercise
    the read-time tau block set them explicitly, because writing them
    from the frequency list here would make the factory a second
    implementation of the rule it is used to test.
    """
    imag = [f for f in frequencies_cm1 if f < 0]
    result = CalculationFreqResult(
        calculation_id=calculation.id,
        n_imag=len(imag),
        imag_freq_cm1=imag[0] if imag else None,
        zpe_hartree=zpe_hartree,
        reaction_coordinate_mode_index=reaction_coordinate_mode_index,
        imaginary_mode_tau_cm1=imaginary_mode_tau_cm1,
        imaginary_mode_tau_basis=imaginary_mode_tau_basis,
        imaginary_mode_structural_flag=imaginary_mode_structural_flag,
    )
    session.add(result)
    for i, freq in enumerate(frequencies_cm1, start=1):
        session.add(
            CalculationFreqMode(
                calculation_id=calculation.id,
                mode_index=i,
                frequency_cm1=freq,
                is_imaginary=freq < 0,
                reduced_mass_amu=(
                    reduced_masses_amu[i - 1]
                    if reduced_masses_amu is not None
                    else None
                ),
                force_constant_mdyne_angstrom=(
                    force_constants_mdyne_angstrom[i - 1]
                    if force_constants_mdyne_angstrom is not None
                    else None
                ),
                imaginary_disposition=(
                    imaginary_dispositions[i - 1]
                    if imaginary_dispositions is not None
                    else None
                ),
            )
        )
    session.flush()
    return result


def attach_hessian(
    session: Session,
    *,
    calculation: Calculation,
    geometry: Geometry,
    natoms: int,
    source: HessianSource = HessianSource.parsed_log,
    lower_triangle: list[float] | None = None,
) -> CalculationHessian:
    """Attach a CalculationHessian.

    The default lower triangle is all zeros, which is the right shape and
    no physics -- fine for tests that only assert the row's presence.
    Anything that reads the *numbers* (the imaginary-mode
    projections do) must pass a real matrix through ``lower_triangle``,
    because a zero Hessian has no normal modes to recover.
    """
    if lower_triangle is None:
        n = 3 * natoms
        lower_triangle = [0.0] * (n * (n + 1) // 2)
    row = CalculationHessian(
        calculation_id=calculation.id,
        geometry_id=geometry.id,
        natoms=natoms,
        lower_triangle_hartree_bohr2=lower_triangle,
        source=source,
    )
    session.add(row)
    session.flush()
    return row


def attach_geometry_validation(
    session: Session,
    *,
    calculation: Calculation,
    status: ValidationStatus = ValidationStatus.passed,
    species_smiles: str = "C",
    is_isomorphic: bool = True,
) -> CalculationGeometryValidation:
    """Attach a CalculationGeometryValidation row.

    Required fields per the schema: species_smiles (text), is_isomorphic
    (bool). Tests only care about the validation_status surfacing through
    the read API, so defaults are deliberately minimal.
    """
    row = CalculationGeometryValidation(
        calculation_id=calculation.id,
        validation_status=status,
        species_smiles=species_smiles,
        is_isomorphic=is_isomorphic,
    )
    session.add(row)
    session.flush()
    return row


def attach_scf_stability(
    session: Session,
    *,
    calculation: Calculation,
    status: SCFStabilityStatus = SCFStabilityStatus.stable,
) -> CalculationSCFStability:
    """Attach a CalculationSCFStability row."""
    row = CalculationSCFStability(
        calculation_id=calculation.id,
        status=status,
    )
    session.add(row)
    session.flush()
    return row


def attach_spin_diagnostic(
    session: Session,
    *,
    calculation: Calculation,
    s_squared: float = 0.7538,
    s_squared_expected: float | None = 0.75,
    s_squared_annihilated: float | None = 0.7501,
    note: str | None = None,
) -> CalculationSpinDiagnostic:
    """Attach a CalculationSpinDiagnostic (<S^2>) row."""
    row = CalculationSpinDiagnostic(
        calculation_id=calculation.id,
        s_squared=s_squared,
        s_squared_expected=s_squared_expected,
        s_squared_annihilated=s_squared_annihilated,
        note=note,
    )
    session.add(row)
    session.flush()
    return row


def store_energy_if_missing(session: Session, calculation: Calculation) -> None:
    """Give a single point, optimisation or composite an energy value unless its result row already exists."""
    from sqlalchemy import text

    table, column = {
        CalculationType.sp: ("calc_sp_result", "electronic_energy_hartree"),
        CalculationType.opt: ("calc_opt_result", "final_energy_hartree"),
        CalculationType.composite: ("calc_composite_result", "electronic_energy_hartree"),
    }.get(calculation.type, (None, None))
    if table is None:
        return
    extra_column, extra_value = (", assembly", ", 'program_run'") if table == "calc_composite_result" else ("", "")
    session.execute(
        text(
            f"INSERT INTO {table} (calculation_id, {column}{extra_column}) VALUES (:id, -1.0{extra_value}) "
            "ON CONFLICT (calculation_id) DO NOTHING"
        ),
        {"id": calculation.id},
    )
    session.flush()


def attach_artifact(
    session: Session,
    *,
    calculation: Calculation,
    kind: ArtifactKind = ArtifactKind.output_log,
    filename: str = "output.log",
    uri: str = "s3://bucket/output.log",
    sha256: str = "0" * 64,
    bytes_: int = 1,
    store_energy: bool = True,
) -> CalculationArtifact:
    """Attach a CalculationArtifact row.

    An output log is of a calculation that states its energy, so a single point, optimisation or composite
    without a result row gets one; ``store_energy=False`` leaves the calculation as it is.
    """
    row = CalculationArtifact(
        calculation_id=calculation.id,
        kind=kind,
        uri=uri,
        sha256=sha256,
        bytes=bytes_,
        filename=filename,
    )
    session.add(row)
    session.flush()
    if store_energy and kind is ArtifactKind.output_log:
        store_energy_if_missing(session, calculation)
    return row


def break_custody(session: Session, calculation: Calculation) -> CalculationArtifact:
    """Hard-fail ``calculation``: give it an artifact whose latest integrity observation is a digest mismatch."""
    sha = f"{calculation.id:064x}"
    artifact = attach_artifact(session, calculation=calculation, sha256=sha, filename=f"broken-{calculation.id}.log")
    session.add(
        ArtifactIntegrityEvent(
            sha256=sha,
            artifact_id=artifact.id,
            finding=ArtifactIntegrityFinding.digest_mismatch,
            detected_during=ArtifactIntegrityDetectionContext.verification_sweep,
            observed_sha256="f" * 64,
            expected_bytes=1,
            observed_bytes=1,
            detail="test custody break",
        )
    )
    session.flush()
    session.expire(calculation, ["artifacts"])
    return artifact


def attach_dependency(
    session: Session,
    *,
    parent: Calculation,
    child: Calculation,
    role: CalculationDependencyRole = CalculationDependencyRole.optimized_from,
) -> CalculationDependency:
    """Attach a CalculationDependency edge from parent → child."""
    row = CalculationDependency(
        parent_calculation_id=parent.id,
        child_calculation_id=child.id,
        dependency_role=role,
    )
    session.add(row)
    session.flush()
    return row


def make_conformer_group(
    session: Session,
    species_entry,
    *,
    label: str | None = None,
    representative_fingerprint_json: dict | None = None,
) -> ConformerGroup:
    """Create a ConformerGroup row attached to a species entry."""
    g = ConformerGroup(
        species_entry_id=species_entry.id,
        label=label,
        representative_fingerprint_json=representative_fingerprint_json,
    )
    session.add(g)
    session.flush()
    return g


def make_conformer_observation(
    session: Session,
    *,
    conformer_group: ConformerGroup,
    torsion_fingerprint_json: dict | None = None,
) -> ConformerObservation:
    """Create a ConformerObservation row attached to a conformer group."""
    o = ConformerObservation(
        conformer_group_id=conformer_group.id,
        torsion_fingerprint_json=torsion_fingerprint_json,
    )
    session.add(o)
    session.flush()
    return o


def attach_conformer_selection(
    session: Session,
    *,
    conformer_group: ConformerGroup,
    selection_kind: ConformerSelectionKind = ConformerSelectionKind.lowest_energy,
) -> ConformerSelection:
    """Attach a ConformerSelection row to a conformer group."""
    row = ConformerSelection(
        conformer_group_id=conformer_group.id,
        selection_kind=selection_kind,
    )
    session.add(row)
    session.flush()
    return row


def make_calculation_with_conformer(
    session: Session,
    *,
    species_entry,
    conformer_observation: ConformerObservation,
    type=CalculationType.sp,
    lot_id: int | None = None,
):
    """Create a Calculation row tied to a conformer observation."""
    calc = Calculation(
        type=type,
        species_entry_id=species_entry.id,
        lot_id=lot_id,
        conformer_observation_id=conformer_observation.id,
    )
    session.add(calc)
    session.flush()
    return calc


def make_statmech(
    session: Session,
    *,
    species_entry,
    scientific_origin: _ScientificOriginKind = _ScientificOriginKind.computed,
    external_symmetry: int | None = 1,
    point_group: str | None = "C2v",
    is_linear: bool | None = False,
    statmech_treatment: StatmechTreatmentKind | None = StatmechTreatmentKind.rrho,
    optical_isomers: int | None = None,
    frequency_scale_factor_id: int | None = None,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    literature_id: int | None = None,
    note: str | None = None,
    backed: bool = True,
) -> Statmech:
    """Create a Statmech row attached to a species entry (calculation-backed unless ``backed=False``)."""
    sm = Statmech(
        species_entry_id=species_entry.id,
        scientific_origin=scientific_origin,
        external_symmetry=external_symmetry,
        point_group=point_group,
        is_linear=is_linear,
        statmech_treatment=statmech_treatment,
        optical_isomers=optical_isomers,
        frequency_scale_factor_id=frequency_scale_factor_id,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        literature_id=literature_id,
        note=note,
    )
    session.add(sm)
    session.flush()
    stamp_not_reviewed(session, SubmissionRecordType.statmech, sm.id, backed=backed)
    return sm


def attach_statmech_source_calculation(
    session: Session,
    *,
    statmech: Statmech,
    calculation,
    role: StatmechCalculationRole = StatmechCalculationRole.freq,
) -> StatmechSourceCalculation:
    """Link a Calculation to a Statmech with a given role."""
    row = StatmechSourceCalculation(
        statmech_id=statmech.id,
        calculation_id=calculation.id,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


def attach_statmech_torsion(
    session: Session,
    *,
    statmech: Statmech,
    torsion_index: int = 1,
    treatment_kind: TorsionTreatmentKind | None = TorsionTreatmentKind.hindered_rotor,
    dimension: int = 1,
    symmetry_number: int | None = 1,
    source_scan_calculation=None,
    atoms: tuple[int, int, int, int] | None = (1, 2, 3, 4),
    note: str | None = None,
    invalidated_reason: str | None = None,
) -> StatmechTorsion:
    """Create a StatmechTorsion + optional torsion definition row."""
    row = StatmechTorsion(
        statmech_id=statmech.id,
        torsion_index=torsion_index,
        treatment_kind=treatment_kind,
        dimension=dimension,
        symmetry_number=symmetry_number,
        source_scan_calculation_id=(
            source_scan_calculation.id if source_scan_calculation is not None else None
        ),
        note=note,
        invalidated_reason=invalidated_reason,
    )
    session.add(row)
    session.flush()
    if atoms is not None:
        a1, a2, a3, a4 = atoms
        session.add(
            StatmechTorsionDefinition(
                torsion_id=row.id,
                coordinate_index=1,
                atom1_index=a1,
                atom2_index=a2,
                atom3_index=a3,
                atom4_index=a4,
            )
        )
        session.flush()
    return row


def attach_statmech_electronic_level(
    session: Session,
    *,
    statmech: Statmech,
    level_index: int,
    energy_cm1: float,
    degeneracy: int,
) -> StatmechElectronicLevel:
    """Create a StatmechElectronicLevel row on a Statmech."""
    row = StatmechElectronicLevel(
        statmech_id=statmech.id,
        level_index=level_index,
        energy_cm1=energy_cm1,
        degeneracy=degeneracy,
    )
    session.add(row)
    session.flush()
    return row


def make_transport(
    session: Session,
    *,
    species_entry,
    scientific_origin: _ScientificOriginKind = _ScientificOriginKind.computed,
    sigma_angstrom: float | None = 3.5,
    epsilon_over_k_k: float | None = 200.0,
    dipole_debye: float | None = None,
    polarizability_angstrom3: float | None = None,
    rotational_relaxation: float | None = None,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    literature_id: int | None = None,
    note: str | None = None,
    backed: bool = True,
) -> Transport:
    """Create a Transport row attached to a species entry (calculation-backed unless ``backed=False``).

    Defaults populate the LJ pair (sigma + epsilon_over_k_k) so the
    schema's ``lj_pair_both_or_neither`` constraint is satisfied. Pass
    both as ``None`` to create a transport row without LJ params.
    """
    tr = Transport(
        species_entry_id=species_entry.id,
        scientific_origin=scientific_origin,
        sigma_angstrom=sigma_angstrom,
        epsilon_over_k_k=epsilon_over_k_k,
        dipole_debye=dipole_debye,
        polarizability_angstrom3=polarizability_angstrom3,
        rotational_relaxation=rotational_relaxation,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        literature_id=literature_id,
        note=note,
    )
    session.add(tr)
    session.flush()
    stamp_not_reviewed(session, SubmissionRecordType.transport, tr.id, backed=backed)
    return tr


def make_observation(
    session: Session,
    *,
    species_entry=None,
    property_kind: MolecularPropertyKind = MolecularPropertyKind.dipole_moment,
    property_label: str | None = None,
    scalar_value: float | None = 1.85,
    scalar_unit: str | None = "D",
    scalar_uncertainty: float | None = None,
    uncertainty_kind=None,
    uncertainty_coverage_factor: float | None = None,
    uncertainty_level_of_confidence_pct: float | None = None,
    uncertainty_assessor=None,
    scientific_origin: _ScientificOriginKind = _ScientificOriginKind.experimental,
    temperature_k: float | None = None,
    pressure_bar: float | None = None,
    state_basis=None,
    state_label_raw: str | None = None,
    method_note: str | None = None,
    literature_id: int | None = None,
    external_source_name: str | None = None,
    external_source_release: str | None = None,
    external_source_record_id: int | None = None,
    reference_label: str | None = None,
    raw_payload_json: dict | None = None,
) -> MolecularPropertyObservation:
    """Create a MolecularPropertyObservation row.

    Defaults populate a plausible CCCBDB-style dipole-moment observation.
    ``species_entry=None`` creates an identity-unresolved row (nullable
    ``species_entry_id``, see the model's module docstring).
    """
    obs = MolecularPropertyObservation(
        species_entry_id=species_entry.id if species_entry is not None else None,
        scientific_origin=scientific_origin,
        property_kind=property_kind,
        property_label=property_label,
        scalar_value=scalar_value,
        scalar_unit=scalar_unit,
        scalar_uncertainty=scalar_uncertainty,
        uncertainty_kind=uncertainty_kind,
        uncertainty_coverage_factor=uncertainty_coverage_factor,
        uncertainty_level_of_confidence_pct=uncertainty_level_of_confidence_pct,
        uncertainty_assessor=uncertainty_assessor,
        temperature_k=temperature_k,
        pressure_bar=pressure_bar,
        state_basis=state_basis,
        state_label_raw=state_label_raw,
        method_note=method_note,
        literature_id=literature_id,
        external_source_name=external_source_name,
        external_source_release=external_source_release,
        external_source_record_id=external_source_record_id,
        reference_label=reference_label,
        raw_payload_json=raw_payload_json,
    )
    session.add(obs)
    session.flush()
    return obs


def make_external_source(
    session: Session,
    *,
    source_name: str = "NIST ThermoML Archive",
    source_release: str = "2024-06",
) -> ExternalSource:
    src = ExternalSource(source_name=source_name, source_release=source_release)
    session.add(src)
    session.flush()
    return src


def make_external_source_record(
    session: Session,
    *,
    external_source: ExternalSource,
    source_record_key: str = "rec-1",
    content_sha256: str = "a" * 64,
    schema_id: str | None = "thermoml.v1",
    parser_version: str = "1.0.0",
    mapping_version: str = "1.0.0",
    record_kind=None,
) -> ExternalSourceRecord:
    from datetime import datetime, timezone

    from app.db.models.common import ExternalSourceRecordKind

    row = ExternalSourceRecord(
        external_source_id=external_source.id,
        record_kind=record_kind or ExternalSourceRecordKind.thermoml_article,
        source_uri="https://example.invalid/doc",
        source_record_key=source_record_key,
        retrieved_at=datetime.now(timezone.utc).replace(tzinfo=None),
        content_sha256=content_sha256,
        content_length=1024,
        raw_uri="s3://bucket/key",
        schema_id=schema_id,
        parser_name="thermoml_parser",
        parser_version=parser_version,
        mapping_name="thermoml_cp_mapping",
        mapping_version=mapping_version,
    )
    session.add(row)
    session.flush()
    return row


def attach_transport_source_calculation(
    session: Session,
    *,
    transport: Transport,
    calculation,
    role: TransportCalculationRole = TransportCalculationRole.full_transport,
) -> TransportSourceCalculation:
    """Link a Calculation to a Transport with a given role."""
    row = TransportSourceCalculation(
        transport_id=transport.id,
        calculation_id=calculation.id,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


# ---------------------------------------------------------------------------
# Network / PDep factories
# ---------------------------------------------------------------------------


def make_network(
    session: Session,
    *,
    name: str | None = "test-network",
    description: str | None = None,
    literature_id: int | None = None,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    surface_key: str | None = None,
):
    """Create a Network row."""
    from app.db.models.network import Network

    n = Network(
        name=name,
        description=description,
        literature_id=literature_id,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        **({} if surface_key is None else {"surface_key": surface_key}),
    )
    session.add(n)
    session.flush()
    return n


def attach_network_species(
    session: Session,
    *,
    network,
    species_entry,
    role,
):
    """Attach a SpeciesEntry to a Network with a given role."""
    from app.db.models.network import NetworkSpecies

    row = NetworkSpecies(
        network_id=network.id,
        species_entry_id=species_entry.id,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


def attach_network_reaction(session: Session, *, network, reaction_entry):
    """Attach a ReactionEntry to a Network."""
    from app.db.models.network import NetworkReaction

    row = NetworkReaction(
        network_id=network.id,
        reaction_entry_id=reaction_entry.id,
    )
    session.add(row)
    session.flush()
    return row


def make_network_state(
    session: Session,
    *,
    network,
    kind,
    composition_hash: str,
    label: str | None = None,
):
    from app.db.models.network_pdep import NetworkState

    row = NetworkState(
        network_id=network.id,
        kind=kind,
        composition_hash=composition_hash,
        label=label,
    )
    session.add(row)
    session.flush()
    return row


def attach_network_state_participant(
    session: Session,
    *,
    state,
    species_entry,
    stoichiometry: int = 1,
):
    from app.db.models.network_pdep import NetworkStateParticipant

    row = NetworkStateParticipant(
        state_id=state.id,
        species_entry_id=species_entry.id,
        stoichiometry=stoichiometry,
    )
    session.add(row)
    session.flush()
    return row


def make_network_channel(
    session: Session,
    *,
    network,
    source_state,
    sink_state,
    kind=None,
    channel_key: str | None = None,
):
    """Create a NetworkChannel.

    ``kind`` is derived from the two states (``derive_channel_kind``), as the upload path does. A fixture
    may still name it, but it must agree with the states: a disagreeing kind is the one thing the
    schema does not let anyone store, so the factory refuses it too.

    ``channel_key`` is NOT NULL in the schema — it is the producer-visible
    identity that lets parallel mechanistic paths share endpoints — so a
    unique default is derived from the endpoints when the caller does not
    care which key it gets.
    """
    from tckdb_schemas.network_channel_kind import derive_channel_kind

    from app.db.models.common import NetworkChannelKind
    from app.db.models.network_pdep import NetworkChannel

    derived = NetworkChannelKind(derive_channel_kind(source_state.kind, sink_state.kind).value)
    if kind is not None and NetworkChannelKind(kind) is not derived:
        raise AssertionError(
            f"fixture channel kind {NetworkChannelKind(kind).value!r} disagrees with its states "
            f"({source_state.kind.value} -> {sink_state.kind.value} is {derived.value!r})"
        )
    kind = derived
    row = NetworkChannel(
        network_id=network.id,
        source_state_id=source_state.id,
        sink_state_id=sink_state.id,
        kind=kind,
        channel_key=(
            channel_key
            if channel_key is not None
            else f"channel_{source_state.id}_{sink_state.id}"
        ),
    )
    session.add(row)
    session.flush()
    return row


def make_network_solve(
    session: Session,
    *,
    network,
    me_method: str | None = "reservoir_state",
    tmin_k: float | None = 300.0,
    tmax_k: float | None = 2000.0,
    pmin_bar: float | None = 0.01,
    pmax_bar: float | None = 100.0,
    software_release_id: int | None = None,
    workflow_tool_release_id: int | None = None,
    literature_id: int | None = None,
    note: str | None = None,
    kind=None,
    backed: bool = True,
):
    from app.db.models.common import NetworkSolveKind, NetworkSolveMethod
    from app.db.models.network_pdep import NetworkSolve

    row = NetworkSolve(
        network_id=network.id,
        kind=kind if kind is not None else NetworkSolveKind.computed,
        me_method=NetworkSolveMethod(me_method) if me_method is not None else None,
        tmin_k=tmin_k,
        tmax_k=tmax_k,
        pmin_bar=pmin_bar,
        pmax_bar=pmax_bar,
        software_release_id=software_release_id,
        workflow_tool_release_id=workflow_tool_release_id,
        literature_id=literature_id,
        note=note,
    )
    session.add(row)
    session.flush()
    # A reported solve is a literature value: no calculation can back it.
    reported = row.kind is NetworkSolveKind.reported
    stamp_not_reviewed(session, SubmissionRecordType.network_solve, row.id, backed=backed and not reported)
    return row


def attach_network_solve_source_calculation(
    session: Session,
    *,
    solve,
    calculation,
    role,
):
    from app.db.models.network_pdep import NetworkSolveSourceCalculation

    row = NetworkSolveSourceCalculation(
        solve_id=solve.id,
        calculation_id=calculation.id,
        role=role,
    )
    session.add(row)
    session.flush()
    return row


def attach_network_solve_bath_gas(
    session: Session,
    *,
    solve,
    species_entry,
    mole_fraction: float = 1.0,
):
    from app.db.models.network_pdep import NetworkSolveBathGas

    row = NetworkSolveBathGas(
        solve_id=solve.id,
        species_entry_id=species_entry.id,
        mole_fraction=mole_fraction,
    )
    session.add(row)
    session.flush()
    return row


def make_network_kinetics(
    session: Session,
    *,
    channel,
    solve,
    model_kind,
    tmin_k: float | None = 300.0,
    tmax_k: float | None = 2000.0,
    pmin_bar: float | None = 0.01,
    pmax_bar: float | None = 100.0,
    rate_units=None,
    stores_log10_k: bool | None = None,
):
    from app.db.models.network_pdep import NetworkKinetics

    row = NetworkKinetics(
        channel_id=channel.id,
        solve_id=solve.id,
        model_kind=model_kind,
        tmin_k=tmin_k,
        tmax_k=tmax_k,
        pmin_bar=pmin_bar,
        pmax_bar=pmax_bar,
        rate_units=rate_units,
        stores_log10_k=stores_log10_k,
    )
    session.add(row)
    session.flush()
    return row


def attach_network_kinetics_chebyshev(
    session: Session, *, kinetics, n_temperature: int = 6, n_pressure: int = 4,
    coefficients: dict | None = None,
):
    from app.db.models.network_pdep import NetworkKineticsChebyshev

    row = NetworkKineticsChebyshev(
        network_kinetics_id=kinetics.id,
        n_temperature=n_temperature,
        n_pressure=n_pressure,
        coefficients=coefficients or {"coeffs": [[0.0] * n_pressure] * n_temperature},
    )
    session.add(row)
    session.flush()
    return row


def attach_network_kinetics_plog(
    session: Session,
    *,
    kinetics,
    pressure_bar: float = 1.0,
    entry_index: int = 1,
    a: float = 1e12,
    n: float = 0.0,
    ea_kj_mol: float = 0.0,
):
    from app.db.models.network_pdep import NetworkKineticsPlog

    row = NetworkKineticsPlog(
        network_kinetics_id=kinetics.id,
        pressure_bar=pressure_bar,
        entry_index=entry_index,
        a=a,
        n=n,
        ea_kj_mol=ea_kj_mol,
    )
    session.add(row)
    session.flush()
    return row


def attach_network_kinetics_point(
    session: Session,
    *,
    kinetics,
    temperature_k: float,
    pressure_bar: float,
    rate_value: float,
):
    from app.db.models.network_pdep import NetworkKineticsPoint

    row = NetworkKineticsPoint(
        network_kinetics_id=kinetics.id,
        temperature_k=temperature_k,
        pressure_bar=pressure_bar,
        rate_value=rate_value,
    )
    session.add(row)
    session.flush()
    return row

# ---------------------------------------------------------------------------
# Energy correction / frequency scale factor factories
# ---------------------------------------------------------------------------


_FSF_COUNTER = 0
_LITERATURE_COUNTER = 0


def _next_fsf_value() -> float:
    """Return a unique-ish FSF value for test data.

    Stays within a plausible-looking range (0.90xx); only used to keep the
    ``FrequencyScaleFactor`` natural-identity index distinct across
    successive factory calls in one test. Not a production value generator.
    """
    global _FSF_COUNTER
    _FSF_COUNTER += 1
    return 0.9000 + _FSF_COUNTER * 0.0001


def _next_literature_doi() -> str:
    """Return a unique synthetic DOI for test literature rows.

    Independent of :func:`_next_fsf_value` so the two domains can't drift
    into shared state (the prior code reused the FSF counter for DOIs,
    coupling unrelated uniqueness needs).
    """
    global _LITERATURE_COUNTER
    _LITERATURE_COUNTER += 1
    return f"10.0000/test-{_LITERATURE_COUNTER:06d}"


def make_literature(
    session: Session,
    *,
    title: str = "Test paper",
    doi: str | None = None,
    year: int | None = 2024,
) -> Literature:
    """Create a Literature row. DOI defaults to a unique counter-derived value."""
    from app.db.models.common import LiteratureKind

    doi = doi or _next_literature_doi()
    lit = Literature(
        kind=LiteratureKind.article,
        title=title,
        year=year,
        doi=doi,
    )
    session.add(lit)
    session.flush()
    return lit


def make_software(session: Session, *, name: str = "gaussian") -> Software:
    """Create a Software row."""
    sw = Software(name=name)
    session.add(sw)
    session.flush()
    return sw


def make_software_release(
    session: Session,
    *,
    name: str = "gaussian",
    version: str | None = "16",
    revision: str | None = None,
    build: str | None = None,
) -> SoftwareRelease:
    """Get-or-create a Software + SoftwareRelease pair.

    Mirrors ``make_workflow_tool_release``'s pattern and the real
    uniqueness constraints:

    - ``Software`` is uniquely keyed by ``name``; repeated calls with the
      same ``name`` reuse the existing software rather than violating the
      ``UniqueConstraint("name")``.
    - ``SoftwareRelease`` is uniquely keyed by
      ``(software_id, version, revision, build)`` (``NULLS NOT DISTINCT``);
      repeated calls with the same tuple reuse the existing release. Two
      default-named calls in one test do not raise ``IntegrityError`` on
      the ``Software.name`` constraint, because this is get-or-create.

    Callers that want a fresh distinct release should pass a different
    ``name``, ``version``, ``revision``, or ``build``.
    """
    from sqlalchemy import select as _select

    sw = session.scalar(_select(Software).where(Software.name == name))
    if sw is None:
        sw = Software(name=name)
        session.add(sw)
        session.flush()

    existing = session.scalar(
        _select(SoftwareRelease).where(
            SoftwareRelease.software_id == sw.id,
            SoftwareRelease.version.is_(version)
            if version is None
            else SoftwareRelease.version == version,
            SoftwareRelease.revision.is_(revision)
            if revision is None
            else SoftwareRelease.revision == revision,
            SoftwareRelease.build.is_(build)
            if build is None
            else SoftwareRelease.build == build,
        )
    )
    if existing is not None:
        return existing

    sr = SoftwareRelease(software_id=sw.id, version=version, revision=revision, build=build)
    session.add(sr)
    session.flush()
    return sr


def make_workflow_tool_release(
    session: Session,
    *,
    name: str = "arc",
    version: str = "1.2.3",
    git_commit: str | None = None,
) -> WorkflowToolRelease:
    """Get-or-create a WorkflowTool + WorkflowToolRelease pair.

    Mirrors the real uniqueness constraints:

    - ``WorkflowTool`` is uniquely keyed by ``name``; repeated calls with
      the same ``name`` reuse the existing tool rather than violating the
      ``UniqueConstraint("name")``.
    - ``WorkflowToolRelease`` is uniquely keyed by
      ``(workflow_tool_id, version, git_commit)`` (``NULLS NOT DISTINCT``);
      repeated calls with the same tuple reuse the existing release.

    Callers that want a fresh distinct release should pass a different
    ``version`` or ``git_commit``.
    """
    from sqlalchemy import select as _select

    wt = session.scalar(_select(WorkflowTool).where(WorkflowTool.name == name))
    if wt is None:
        wt = WorkflowTool(name=name)
        session.add(wt)
        session.flush()

    existing = session.scalar(
        _select(WorkflowToolRelease).where(
            WorkflowToolRelease.workflow_tool_id == wt.id,
            WorkflowToolRelease.version == version,
            WorkflowToolRelease.git_commit.is_(git_commit)
            if git_commit is None
            else WorkflowToolRelease.git_commit == git_commit,
        )
    )
    if existing is not None:
        return existing

    wtr = WorkflowToolRelease(
        workflow_tool_id=wt.id, version=version, git_commit=git_commit
    )
    session.add(wtr)
    session.flush()
    return wtr


def make_frequency_scale_factor(
    session: Session,
    *,
    lot: LevelOfTheory | None = None,
    software_release: SoftwareRelease | None = None,
    scale_kind: FrequencyScaleKind = FrequencyScaleKind.fundamental,
    value: float | None = None,
    source_literature: Literature | None = None,
    workflow_tool_release: WorkflowToolRelease | None = None,
    note: str | None = None,
) -> FrequencyScaleFactor:
    """Create a FrequencyScaleFactor row.

    The natural-identity uniqueness index covers (lot, software_release,
    scale_kind, value, source_literature, workflow_tool_release); the
    factory bumps ``value`` per call by default so successive calls
    with identical other-keys still insert successfully.

    ``software_release`` (not ``software``):
    the column is ``software_release_id``, keyed
    on the release the same way ``EnergyCorrectionScheme`` is (and the
    same way ``make_energy_correction_scheme`` below takes
    ``software_release``, not ``software``). Build one with
    ``make_software_release``.
    """
    if lot is None:
        lot = make_lot(session)
    fsf = FrequencyScaleFactor(
        level_of_theory_id=lot.id,
        software_release_id=(
            software_release.id if software_release is not None else None
        ),
        scale_kind=scale_kind,
        value=value if value is not None else _next_fsf_value(),
        source_literature_id=(
            source_literature.id if source_literature is not None else None
        ),
        workflow_tool_release_id=(
            workflow_tool_release.id
            if workflow_tool_release is not None
            else None
        ),
        note=note,
    )
    session.add(fsf)
    session.flush()
    return fsf


def make_energy_correction_scheme(
    session: Session,
    *,
    name: str = "test_scheme",
    kind: EnergyCorrectionSchemeKind = EnergyCorrectionSchemeKind.bac_petersson,
    lot: LevelOfTheory | None = None,
    source_literature: Literature | None = None,
    software_release: SoftwareRelease | None = None,
    workflow_tool_release: WorkflowToolRelease | None = None,
    units: EnergyUnit | None = EnergyUnit.hartree,
    note: str | None = None,
) -> EnergyCorrectionScheme:
    """Create an EnergyCorrectionScheme row.

    ``software_release`` (not ``software``):
    the column is ``software_release_id``, keyed on
    the release the same way every other provenance-bearing table in
    this schema is (plan §2.2/§3). Build one with
    ``make_software_release`` (e.g. ``make_software_release(session,
    name="gaussian", version=None)`` for the version-less "program
    known, build not stated" row).
    """
    ecs = EnergyCorrectionScheme(
        kind=kind,
        name=name,
        level_of_theory_id=lot.id if lot is not None else None,
        source_literature_id=(
            source_literature.id if source_literature is not None else None
        ),
        software_release_id=(
            software_release.id if software_release is not None else None
        ),
        workflow_tool_release_id=(
            workflow_tool_release.id if workflow_tool_release is not None else None
        ),
                units=units,
        note=note,
    )
    session.add(ecs)
    session.flush()
    return ecs


def attach_ecs_atom_param(
    session: Session,
    *,
    scheme: EnergyCorrectionScheme,
    element: str,
    value: float,
) -> EnergyCorrectionSchemeAtomParam:
    row = EnergyCorrectionSchemeAtomParam(
        scheme_id=scheme.id, element=element, value=value
    )
    session.add(row)
    session.flush()
    return row


def attach_ecs_bond_param(
    session: Session,
    *,
    scheme: EnergyCorrectionScheme,
    bond_key: str,
    value: float,
) -> EnergyCorrectionSchemeBondParam:
    row = EnergyCorrectionSchemeBondParam(
        scheme_id=scheme.id, bond_key=bond_key, value=value
    )
    session.add(row)
    session.flush()
    return row


def attach_ecs_component_param(
    session: Session,
    *,
    scheme: EnergyCorrectionScheme,
    component_kind: MeliusBacComponentKind,
    key: str,
    value: float,
) -> EnergyCorrectionSchemeComponentParam:
    row = EnergyCorrectionSchemeComponentParam(
        scheme_id=scheme.id,
        component_kind=component_kind,
        key=key,
        value=value,
    )
    session.add(row)
    session.flush()
    return row


def make_applied_energy_correction(
    session: Session,
    *,
    target_species_entry=None,
    target_reaction_entry=None,
    target_transition_state_entry=None,
    scheme: EnergyCorrectionScheme | None = None,
    frequency_scale_factor: FrequencyScaleFactor | None = None,
    application_role: EnergyCorrectionApplicationRole = (
        EnergyCorrectionApplicationRole.bac_total
    ),
    value: float = 0.001,
    value_unit: EnergyUnit = EnergyUnit.hartree,
    source_calculation=None,
    source_conformer_observation=None,
    temperature_k: float | None = None,
    note: str | None = None,
    components: (
        list[tuple[AppliedCorrectionComponentKind, str, int, float, float]] | None
    ) = None,
) -> AppliedEnergyCorrection:
    """Create an AppliedEnergyCorrection row with the requested provenance.

    Exactly one of ``target_*_entry`` and exactly one of ``scheme`` /
    ``frequency_scale_factor`` must be supplied (db CHECK enforces this).

    ``components`` takes ``(component_kind, key, multiplicity,
    parameter_value, contribution_value)`` tuples and attaches one
    ``applied_energy_correction_component`` row per tuple.
    """
    row = AppliedEnergyCorrection(
        target_species_entry_id=(
            target_species_entry.id if target_species_entry is not None else None
        ),
        target_reaction_entry_id=(
            target_reaction_entry.id if target_reaction_entry is not None else None
        ),
        target_transition_state_entry_id=(
            target_transition_state_entry.id
            if target_transition_state_entry is not None
            else None
        ),
        scheme_id=scheme.id if scheme is not None else None,
        frequency_scale_factor_id=(
            frequency_scale_factor.id
            if frequency_scale_factor is not None
            else None
        ),
        application_role=application_role,
        value=value,
        value_unit=value_unit,
        source_calculation_id=(
            source_calculation.id if source_calculation is not None else None
        ),
        source_conformer_observation_id=(
            source_conformer_observation.id
            if source_conformer_observation is not None
            else None
        ),
        temperature_k=temperature_k,
        note=note,
    )
    session.add(row)
    session.flush()
    for kind, key, multiplicity, parameter_value, contribution_value in (
        components or []
    ):
        session.add(
            AppliedEnergyCorrectionComponent(
                applied_correction_id=row.id,
                component_kind=kind,
                key=key,
                multiplicity=multiplicity,
                parameter_value=parameter_value,
                contribution_value=contribution_value,
            )
        )
    if components:
        session.flush()
    return row


def unbacked(factory):
    """A factory that deposits the record as given, with no calculations or output logs added to back it.

    For a test that attaches its own source calculations, or needs a record with none.
    """

    def wrapper(session, **kwargs):
        kwargs.setdefault("backed", False)
        return factory(session, **kwargs)

    wrapper.__name__ = getattr(factory, "__name__", "unbacked")
    return wrapper


def bare(factory):
    """A factory that writes the record alone: no calculations, no output logs and no review row.

    For a test that writes the review rows itself.
    """

    def wrapper(session, **kwargs):
        kwargs.setdefault("backed", None)
        return factory(session, **kwargs)

    wrapper.__name__ = getattr(factory, "__name__", "bare")
    return wrapper
