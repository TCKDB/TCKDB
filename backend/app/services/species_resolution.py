from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from rdkit import Chem
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from app.api.error_contract import CodedValueError
from app.chemistry import resonance, stereo, stereo_union
from app.chemistry.geometry import parse_xyz, resolve_element_symbol
from app.chemistry.isotopes import render_isotope_substitutions
from app.chemistry.resonance import resonance_representative
from app.chemistry.smiles_reading import mol_from_smiles, refuse_dative_acceptor_hydrogen_change
from app.chemistry.species import (
    canonical_isotope_key,
    canonical_species_identity,
    classify_stereo_kind,
    derive_unmapped_smiles,
    drawn_identity_mol_from_smiles,
    element_counts_from_smiles,
    format_element_counts,
    has_structure,
    identity_mol_from_smiles,
    is_electron,
    isotope_substitutions,
    species_identity_key_of,
    species_stereo_kinds,
    strip_isotopes,
)
from app.db.models.common import MoleculeKind, StereoKind, StereoResolution
from app.db.models.species import Species, SpeciesEntry, identity_key_is
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.upload_warning import UploadWarning
from app.scientific_checks import (
    CheckTier,
    CodeChannel,
    PythonCheck,
    ScientificCheck,
)
from app.services.species_merge import canonical_species_entry, live

#: Raised when a geometry is not made of the atoms its own SMILES declares.
W_SPECIES_GEOMETRY_COMPOSITION_MISMATCH = "species_geometry_composition_mismatch"

#: Raised when the isotope substitutions in a SMILES and in the geometry
#: deposited under it are different multisets.
W_SPECIES_GEOMETRY_ISOTOPE_MISMATCH = "species_geometry_isotope_mismatch"

#: Raised when a deposit's ``molecule_kind`` contradicts the kind already
#: stored for the species its identity resolves to.
W_SPECIES_KIND_CONFLICT = "species_kind_conflict"

#: Informational: a sigma-shaped radical drawing is stored as another drawing of its species, with no state label.
W_SPECIES_ENTRY_SIGMA_RADICAL_STATE_UNLABELLED = "species_entry_sigma_radical_state_unlabelled"


def null_safe_equals(column: ColumnElement, value: str | None) -> ColumnElement[bool]:
    """Build a nullable equality predicate for identity lookups.

    :param column: SQLAlchemy column expression to compare.
    :param value: Candidate value, possibly ``None``.
    :returns: ``column IS NULL`` when ``value`` is ``None``, otherwise ``column = value``.
    """

    return column.is_(None) if value is None else column == value


def find_species(session: Session, payload: SpeciesEntryIdentityPayload) -> Species | None:
    """The live species row ``payload`` resolves to, or ``None``. Read-only; the lookup submit performs.

    A species merged into another keeps its row and forwards; it is never what an upload resolves to.
    """

    canonical_species_identity(payload)
    return session.execute(
        select(Species).where(
            identity_key_is(species_identity_key_of(payload)),
            Species.charge == payload.charge,
            Species.multiplicity == payload.multiplicity,
            live(Species),
        )
    ).scalar_one_or_none()


def find_species_entry(
    session: Session,
    species: Species,
    payload: SpeciesEntryIdentityPayload,
    resolved_stereo: stereo.ResolvedStereo,
) -> SpeciesEntry | None:
    """The live entry of ``species`` that ``payload`` and its resolved stereo name, or ``None``. Read-only."""

    isotope_key = canonical_isotope_key(payload.smiles) if has_structure(payload) else None
    return session.scalar(
        select(SpeciesEntry).where(
            live(SpeciesEntry),
            SpeciesEntry.species_id == species.id,
            SpeciesEntry.kind == payload.species_entry_kind,
            null_safe_equals(SpeciesEntry.stereo_descriptor, resolved_stereo.descriptor),
            SpeciesEntry.electronic_state_kind == payload.electronic_state_kind,
            null_safe_equals(SpeciesEntry.electronic_state_label, payload.electronic_state_label),
            null_safe_equals(SpeciesEntry.term_symbol, payload.term_symbol),
            null_safe_equals(SpeciesEntry.isotope_key, isotope_key),
        )
    )


def resolve_species(
    session: Session,
    payload: SpeciesEntryIdentityPayload,
) -> Species:
    """Resolve or create a species row from upload identity data.

    A free electron resolves like anything else — one row, deduped on the same
    ``(identity key, charge, multiplicity)`` identity as every other species — but
    with the graph-derived steps skipped, because it has no graph. There is
    exactly one electron, so every deposit that declares one converges on that
    single row.

    ``kind`` is asserted, not inherited
    ----------------------------------
    ``molecule_kind`` is written when the row is created and is **not** part of
    the identity, so a later deposit of the same
    ``(identity key, charge, multiplicity)`` would receive the stored row whatever
    kind it declared, and its own claim would be dropped without a word. That is not
    a cosmetic loss: :func:`app.services.reaction_resolution.validate_reaction_elemental_balance`
    and its charge-conservation twin decline to judge any reaction containing a
    ``pseudo`` participant, and they read ``species.kind`` — the stored row —
    not the payload. So a ``pseudo`` row whose free-text ``smiles`` happens to
    collide with a real canonical SMILES would silently switch mass balance and
    charge conservation off for every subsequent deposit of that molecule, and
    nothing on any surface would say so. The reverse direction loses the exemption a
    lumped construct was declared to need.

    Both are contradictions rather than incompleteness — one identity cannot be
    two kinds of thing — so the disagreement is refused here instead of being
    resolved in favour of whichever deposit arrived first.

    :param session: Active SQLAlchemy session.
    :param payload: Upload-facing species-entry identity payload.
    :returns: Existing or newly created ``Species`` row.
    :raises ValueError: If the payload cannot be canonicalized into a valid
        species identity, or declares a ``molecule_kind`` that contradicts the
        kind already stored for that identity.
    """

    canonical_smiles, inchi_key = canonical_species_identity(payload)
    identity_key = species_identity_key_of(payload)

    # Derive stereo_kind from molecular graph if not explicitly provided
    stereo_kind = payload.stereo_kind
    if stereo_kind == StereoKind.unspecified:
        if not has_structure(payload):
            # No graph, no stereocentres, and nothing that could ever acquire
            # one — not "unspecified pending better data".
            stereo_kind = StereoKind.achiral
        else:
            ident_mol = stereo.constitution_mol(
                strip_isotopes(identity_mol_from_smiles(payload.smiles))
            )
            kinds = (
                species_stereo_kinds(canonical_smiles, payload.multiplicity)
                if payload.molecule_kind == MoleculeKind.molecule
                else None
            )
            stereo_kind, _auto_label = classify_stereo_kind(ident_mol, kinds)

    # Identity is (identity key, charge, multiplicity), stereo-blind. smiles is the display drawing and inchi_key the
    # standard InChIKey of it: neither is the dedup key (the InChIKey cannot tell spin states apart and merges some
    # tautomers, 2-pyridone with 2-hydroxypyridine).
    species = find_species(session, payload)
    if species is None:
        # A non-molecule row is keyed on its label, so the key lookup cannot see it: a row of another kind that carries
        # this drawing as its label is the same identity declared as something else.
        species = session.scalar(
            select(Species).where(
                Species.smiles == canonical_smiles,
                Species.charge == payload.charge,
                Species.multiplicity == payload.multiplicity,
                Species.kind != payload.molecule_kind,
                live(Species),
            )
        )
    if species is None:
        try:
            with session.begin_nested():
                species = Species(
                    kind=payload.molecule_kind,
                    smiles=canonical_smiles,
                    inchi_key=inchi_key,
                    identity_inchi_fixedh=identity_key,
                    charge=payload.charge,
                    multiplicity=payload.multiplicity,
                    stereo_kind=stereo_kind,
                )
                session.add(species)
                session.flush()
        except IntegrityError:
            species = find_species(session, payload)
            if species is None:
                raise

    assert_declared_kind_matches_stored(payload, species)
    return species


def assert_declared_kind_matches_stored(
    payload: SpeciesEntryIdentityPayload,
    species: Species,
) -> None:
    """Refuse a deposit whose ``molecule_kind`` contradicts the stored row.

    Called on every path out of :func:`resolve_species`, including the one that
    just created the row — where it is a no-op by construction, and cheap
    enough that it is not worth a branch to skip.

    :param payload: Upload-facing resolved identity payload.
    :param species: The species row the identity resolved to.
    :raises CodedValueError: If the two disagree about what kind of thing this
        identity is.
    """

    if species.kind == payload.molecule_kind:
        return

    raise CodedValueError(
        W_SPECIES_KIND_CONFLICT,
        f"This deposit declares molecule_kind={payload.molecule_kind.value!r}, "
        f"but the species identity it resolves to (smiles={species.smiles!r}, "
        f"charge={species.charge}, multiplicity={species.multiplicity}) is "
        f"already stored as molecule_kind={species.kind.value!r} "
        "(species_kind_conflict). Species identity is "
        "(identity key, charge, multiplicity), so both deposits address the same row "
        "and only one kind can be true of it. Accepting the stored kind would "
        "discard the declared one in silence, and the two are not "
        "interchangeable: a pseudo-species excuses every reaction it appears "
        "in from elemental balance and charge conservation, so inheriting "
        "pseudo turns those checks off for a molecule nobody exempted, and "
        "inheriting molecule denies a lumped construct the exemption it was "
        "declared to need. Deposit the identity under the kind it really is, "
        "or give the pseudo-species a smiles that no real structure "
        "canonicalises to.",
        context={
            "declared_molecule_kind": payload.molecule_kind.value,
            "stored_molecule_kind": species.kind.value,
            "smiles": species.smiles,
            "charge": species.charge,
            "multiplicity": species.multiplicity,
        },
        message_prefix=False,
    )


CHECK_SPECIES_KIND_MATCHES_STORED_IDENTITY = ScientificCheck(
    group="A structure against its own label",
    sort_key=0,
    code=W_SPECIES_KIND_CONFLICT,
    asserts=(
        "A deposit's ``molecule_kind`` agrees with the kind already stored for the species "
        "identity it resolves to."
    ),
    tier=CheckTier.block,
    channel=CodeChannel.error_envelope,
    enforced_by=(
        PythonCheck(assert_declared_kind_matches_stored),
    ),
    escape_hatch="None.",
)


def assert_geometry_isotopes_match_identity(
    payload: SpeciesEntryIdentityPayload,
    geometry: GeometryPayload,
) -> None:
    """Reject a deposit whose geometry and identity disagree about isotopes.

    The species entry's isotope identity comes from the SMILES; the per-atom
    masses that a normal-mode analysis needs come from the geometry. If those
    two disagree, one of them is wrong and there is no defensible way to pick
    a winner — a CD3OH identity attached to an all-protium geometry would
    produce frequencies for a molecule nobody deposited.

    Only the *multiset* of substitutions is compared.

    **Known limitation — isotopomers are NOT distinguished.** The check counts
    how many atoms of each element carry which mass number; it does not check
    *which* atoms. An identity of ``[2H]OC`` (CH3-OD) therefore ACCEPTS a
    geometry that labels a methyl hydrogen instead (CH2D-OH): both carry one
    deuterium, so the multisets agree. Those are different molecules with
    different zero-point energies, and nothing downstream will notice.

    This is a false *acceptance*, not a false rejection: the check never
    rejects a correctly-labelled deposit. Closing it needs an atom-level
    correspondence between the SMILES graph and the XYZ ordering, which this
    repository does not have — 3D bond perception fails silently on exactly
    the strained and radical cases where it would matter most, so guessing a
    mapping would trade a visible gap for an invisible one.

    **Authority for masses.** Where the two disagree in a way this check
    cannot see, the *geometry* is authoritative for per-atom masses: a
    normal-mode analysis reads them from ``geometry.isotopes``, and
    ``geometry_atom`` stores them per atom index. The SMILES is authoritative
    only for *identity* — it decides which ``species_entry`` the deposit
    resolves to via ``isotope_key``. A consumer that needs position-resolved
    isotope labelling must read the geometry, never the SMILES.

    The multiset check remains exact for the errors that actually occur in
    practice: wrong count, wrong element, or isotopes declared on one side
    only.

    :param payload: Upload-facing resolved identity payload.
    :param geometry: Upload-facing geometry payload deposited alongside it.
    :raises ValueError: If the isotope substitutions disagree.
    """

    if not has_structure(payload):
        # ``[e-]`` is a sentinel and a pseudo-species' label is not SMILES; neither names nuclei to label.
        return

    from_smiles = isotope_substitutions(payload.smiles)
    from_geometry = parse_xyz(geometry).isotope_substitutions()
    if from_smiles == from_geometry:
        return

    smiles_text = render_isotope_substitutions(from_smiles)
    geometry_text = render_isotope_substitutions(from_geometry)
    raise CodedValueError(
        W_SPECIES_GEOMETRY_ISOTOPE_MISMATCH,
        "Isotope substitution declared in species_entry.smiles does not match "
        "the uploaded geometry. "
        f"smiles={smiles_text}; geometry.isotopes={geometry_text}. "
        "Declare the same substitution on both: use SMILES isotope notation "
        "(e.g. [2H]) for identity and geometry.isotopes for the per-atom masses.",
        context={
            "smiles_substitutions": smiles_text,
            "geometry_substitutions": geometry_text,
        },
        message_prefix=False,
    )


CHECK_GEOMETRY_ISOTOPES_MATCH_IDENTITY = ScientificCheck(
    group="A structure against its own label",
    sort_key=2,
    code=W_SPECIES_GEOMETRY_ISOTOPE_MISMATCH,
    asserts=(
        "The multiset of isotopic substitutions declared in a species entry's "
        "SMILES equals the multiset carried by the geometry deposited under it."
    ),
    tier=CheckTier.block,
    channel=CodeChannel.error_envelope,
    enforced_by=(
        PythonCheck(assert_geometry_isotopes_match_identity),
    ),
    escape_hatch="Deposit no geometry.",
    divergence=(
        "Only the multiset of isotopes is compared, so isotopomers such as CH3-OD and CH2D-OH "
        "are not distinguished."
    ),
)


def assert_geometry_composition_matches_identity(
    payload: SpeciesEntryIdentityPayload,
    geometry: GeometryPayload,
) -> None:
    """Refuse a conformer geometry not made of the atoms its entry declares.

    Nothing checked this before. A species entry declares what it is in
    ``smiles``; the conformer geometry deposited under it is the structure that
    the numbers hanging off that conformer — energies, frequencies, partition
    functions, thermo — are computed from. If the two name different molecules,
    the record is internally contradictory: the identity says methane and the
    coordinates describe methyl, and every consumer that trusts the label gets
    numbers for a molecule nobody deposited.

    Formula agreement between a structure and its own identifier is
    **definitional** — no correct calculation can produce a
    geometry that is not made of its own molecule's atoms — so it blocks,
    exactly as :func:`app.services.reaction_resolution.validate_reaction_elemental_balance`
    blocks the same class of contradiction one layer up and
    :func:`~app.services.reaction_resolution.validate_transition_state_composition`
    blocks it for a saddle point.

    This is not a hypothetical. The pressure-dependent test fixtures stored
    geometries with hydrogen omitted entirely — ethyl as three atoms, HO2 as
    two — for as long as they existed, and nothing looked, because the only
    composition check in the codebase compared a reaction's two *sides*
    against each other and never a structure against its own label.

    Which geometries this reaches, and which it does not
    ---------------------------------------------------
    **Conformer geometries only.** This function is called from
    :func:`resolve_species_entry` and its coverage is exactly that of the
    isotope check beside it: the geometry deposited with a species entry and
    the further conformer geometries deposited under the same entry. That
    reaches the computed-species bundle, ``/uploads/conformers``, the
    computed-reaction bundle and the PDep bundle, because all four resolve
    their conformer geometries through this one seam.

    **Calculation geometries are reached by a sibling rule, not by this one.**
    ``CalculationIn.input_geometries`` and ``output_geometries`` are attached
    to a ``calculation`` row and never resolved through
    :func:`resolve_species_entry`, so this function does not see them. They are
    owned by
    :func:`app.services.calculation_geometry_composition.assert_calculation_geometry_composition`,
    which applies the same comparison against whichever subject the
    calculation is filed under — this entry's own formula for a species-owned
    calculation, the reaction's reactant sum for a transition-state-owned one. Benzene coordinates therefore
    cannot be attached as a calculation geometry under a ``smiles: "C"``
    species entry.

    The note that stood here said closing the gap for *output* geometries
    would be wrong because "an optimisation that dissociated is science to
    record". That is true of connectivity and false of composition: every
    calculation type is a map over a fixed set of nuclei, so a dissociated
    optimisation has exactly the atoms it started with. The sibling rule
    therefore covers both directions.

    What is compared, and what deliberately is not
    ----------------------------------------------
    **Elements, not nuclides.** ``[2H]`` is stored as element ``H`` in the
    canonical form, so counting isotope-resolved would refuse every
    isotopologue. The XYZ element column gets the same treatment from the
    other direction: ``D`` and ``T`` name hydrogen, so they are counted as the
    hydrogen they are (see
    :func:`app.chemistry.geometry.resolve_element_symbol`). What they also name
    is a nuclide, and that is not ignored: :func:`parse_xyz` reads the spelling
    as a 2H/3H declaration, so isotope agreement -- checked separately and
    exactly by :func:`assert_geometry_isotopes_match_identity` -- refuses a
    ``D`` geometry under a protium identity.

    **Counts, not positions.** Two structures with the same formula pass, even
    if the connectivity differs — an isomer deposited under the wrong
    identity is not caught here. Catching that needs 3D bond perception, which
    fails silently on strained and radical systems, i.e. exactly where it
    would matter; the same reasoning that stops
    :func:`assert_geometry_isotopes_match_identity` from distinguishing
    isotopomers.

    **Charge is already owned elsewhere.** The SMILES formal charge is
    compared against the declared ``charge`` by
    :func:`app.chemistry.species.canonical_species_identity`, which blocks. The
    blocking tier owns a rule and the others cite it rather than
    re-deriving it, so this function does not re-check charge — a second copy
    could only disagree with the first.

    **Absence does not block.** No geometry, or a SMILES RDKit will not parse,
    is incompleteness rather than contradiction, and gets the tier an absent
    atom map gets. (In practice an unparseable SMILES is already refused
    upstream by the identity canonicalisation; the branch here exists so this
    function is safe to call from anywhere.)

    Pseudo-species are exempt, mirroring
    :func:`~app.services.reaction_resolution.validate_reaction_elemental_balance`:
    a lumped or phenomenological construct has no atom-resolved composition
    for a geometry to agree with.

    A free electron is **not** exempt, and this is the point of separating the
    two kinds. Its composition is not unknown, it is empty: zero atoms. Any
    geometry deposited under an electron therefore contradicts it and is
    refused here, which is what keeps ``molecule_kind: electron`` from becoming
    a second, quieter way to smuggle a structure past this check.

    :param payload: Upload-facing resolved identity payload.
    :param geometry: Upload-facing geometry payload deposited alongside it.
    :raises ValueError: If the geometry's element counts contradict the
        identity's own SMILES.
    """

    if payload.molecule_kind == MoleculeKind.pseudo:
        return

    if is_electron(payload):
        from_smiles: Counter[str] = Counter()
    else:
        try:
            from_smiles = element_counts_from_smiles(payload.smiles)
        except ValueError:
            return

    from_geometry: Counter[str] = Counter(
        resolve_element_symbol(element)
        for element, _x, _y, _z in parse_xyz(geometry).atoms
    )
    if from_smiles == from_geometry:
        return

    geometry_formula = format_element_counts(from_geometry) or "empty"
    identity_formula = (
        format_element_counts(from_smiles)
        # Not reported by scripts/check_runtime_ascii.py: the literal is bound
        # to a local and only later interpolated into the raise below, which
        # is past what a no-dataflow checker can follow. Fixed by hand.
        or "nothing at all -- a free electron has no atoms"
    )
    raise CodedValueError(
        W_SPECIES_GEOMETRY_COMPOSITION_MISMATCH,
        f"Species geometry is {geometry_formula}, but "
        f"species_entry.smiles={payload.smiles!r} is "
        f"{identity_formula} "
        "(species_geometry_composition_mismatch). A deposited structure must "
        "be made of the atoms its own identifier declares, or every number "
        "computed from it describes a different molecule. Hydrogens are "
        "counted explicitly on both sides, and isotope labels are counted as "
        "their element -- SMILES [2H] and the XYZ symbols D and T all count as "
        "H -- so an isotopologue is not a mismatch.",
        context={
            "geometry_formula": geometry_formula,
            "identity_formula": identity_formula,
        },
        message_prefix=False,
    )


CHECK_GEOMETRY_COMPOSITION_MATCHES_IDENTITY = ScientificCheck(
    group="A structure against its own label",
    sort_key=1,
    code="species_geometry_composition_mismatch",
    asserts=(
        "A conformer geometry deposited under a species entry is made of the "
        "atoms that entry's own SMILES declares."
    ),
    tier=CheckTier.block,
    channel=CodeChannel.error_envelope,
    enforced_by=(
        PythonCheck(assert_geometry_composition_matches_identity),
    ),
    escape_hatch="Declare ``molecule_kind: pseudo``, or deposit no geometry.",
)


def _refuse_label_on_other_resonance_form(representative: Chem.Mol, label: str) -> None:
    """A label naming an element when the drawing has none, and the stored resonance form does."""
    stored = Chem.MolToSmiles(representative)
    raise CodedValueError(
        stereo.W_SPECIES_STEREO_LABEL_INVALID,
        "species_entry.stereo_label does not fit the molecule: the SMILES as drawn has no stereo element, and it is "
        f"stored as another resonance form ({stored}). Deposit the stored form with its own label or marks, or leave "
        "the label '?'.",
        context={"stored_smiles": stored, "problem": "label_on_other_resonance_form"},
        message_prefix=False,
    )


def _display_mol(payload: SpeciesEntryIdentityPayload, display_smiles: str | None) -> Chem.Mol:
    """The species' stored drawing; the drawing a new species of this deposit would store."""
    return drawn_identity_mol_from_smiles(display_smiles or canonical_species_identity(payload)[0])


def _entry_frame_of(
    payload: SpeciesEntryIdentityPayload, display_smiles: str | None = None
) -> stereo_union.EntryFrame:
    """The frame an entry's stereo is read on: the species' stored drawing with the deposit laid onto it."""
    drawn = drawn_identity_mol_from_smiles(payload.smiles)
    label = payload.stereo_label
    if label is not None and any(t.strip() != stereo.UNKNOWN for t in label.split(",")):
        representative = resonance_representative(drawn)
        if representative is not drawn and not stereo.frame_from_mol(drawn).elements:
            _refuse_label_on_other_resonance_form(representative, label)
    entry = stereo_union.entry_frame(drawn, _display_mol(payload, display_smiles), payload.multiplicity)
    stereo_union.refuse_stray_marks(entry)
    return entry


def resolve_entry_stereo(
    payload: SpeciesEntryIdentityPayload,
    geometries: Sequence[GeometryPayload] = (),
    *,
    display_smiles: str | None = None,
) -> stereo.ResolvedStereo:
    """The stereo an entry deposited with ``payload`` and ``geometries`` resolves to. Pure: no database.

    The one resolution that submit, the request-derived warnings and the bundle dry run share, so none of them can
    predict something submit does not do. Order of authority: every linked geometry, then the marks in the SMILES,
    then a supplied label; each fills only what the earlier ones left unknown, and any element two of them state
    differently is refused. Torsional conformers share one configuration, so every geometry takes part: a conformer
    deposited as the other isomer is a contradiction, not something to ignore.

    The elements are those of the species' stored drawing ``display_smiles`` (default: the deposit's own display
    form) and of the partial double bonds of its connected resonance set (:mod:`app.chemistry.stereo_union`).

    :raises CodedValueError: ``species_stereo_contradiction``, ``species_stereo_label_invalid`` or
        ``species_stereo_on_non_element_bond``.
    """

    if not has_structure(payload):
        return stereo.ResolvedStereo(None, None, None)
    return _resolve_on(_entry_frame_of(payload, display_smiles), payload, geometries)


def query_stereo_patterns(
    payload: SpeciesEntryIdentityPayload, *, display_smiles: str
) -> tuple[tuple[str, ...], ...] | None:
    """The token patterns an isomeric search for the SMILES ``payload`` accepts on the species stored as ``display_smiles``.

    One pattern per symmetry image of the query's tokens, so a stored (canonical) descriptor matches when it agrees
    with some pattern token by token. :data:`~app.chemistry.stereo.WILDCARD` matches any token; ``?`` only ``?``.
    ``None`` when the species has no stereo element.

    :raises CodedValueError: As :func:`resolve_entry_stereo`.
    """

    if not has_structure(payload):
        return None
    entry = _entry_frame_of(payload, display_smiles)
    descriptor = _resolve_on(entry, payload, ()).descriptor
    if descriptor is None:
        return None
    resolved = tuple(descriptor.split(","))
    patterns = stereo.token_orbit(entry.frame, stereo_union.query_tokens(entry))
    if not any(all(p in (stereo.WILDCARD, t) for p, t in zip(pattern, resolved, strict=True)) for pattern in patterns):
        return (resolved,)
    return patterns


def _resolve_on(
    entry: stereo_union.EntryFrame, payload: SpeciesEntryIdentityPayload, geometries: Sequence[GeometryPayload]
) -> stereo.ResolvedStereo:
    sources = [(g.xyz_text, dict(parse_xyz(g).isotopes)) for g in geometries]
    tokens = None if payload.stereo_label is None else stereo_union.label_tokens(entry, payload.stereo_label)
    return stereo.resolve_stereo(entry.frame, geometries=sources, supplied_tokens=tokens)


def resolve_species_entry(
    session: Session,
    payload: SpeciesEntryIdentityPayload,
    *,
    created_by: int | None = None,
    geometry: GeometryPayload | None = None,
    additional_geometries: Sequence[GeometryPayload] = (),
) -> SpeciesEntry:
    """Resolve or create a species-entry row from upload identity data.

    Isotopic resolution is atom-resolved and derived, never uploaded: the
    entry's ``isotope_key`` is computed from the isotope labels carried by
    ``payload.smiles`` (see
    :func:`app.chemistry.species.canonical_isotope_key`). Two deposits that
    differ only in deuteration therefore resolve to different entries under
    one shared species, and two all-standard deposits dedupe onto one entry.

    A free electron (``molecule_kind: electron``) resolves through here too,
    so a reaction can declare one as a participant, but every graph-derived
    column of its entry stays ``NULL`` — it has no molecular graph — and any
    geometry deposited under it is refused, because an electron has no atoms
    for a structure to be made of.

    :param session: Active SQLAlchemy session.
    :param payload: Upload-facing resolved identity payload.
    :param created_by: Optional application user id for new rows.
    :param geometry: Optional geometry deposited with this entry. When given,
        it supplies 3D stereo perception and is cross-checked against the
        identity's element composition and isotope labels.
    :param additional_geometries: Any further geometries deposited under this
        same entry (the second and later conformers). They are composition- and
        isotope-checked too, and are passed to stereo perception with the first
        geometry (:func:`resolve_entry_stereo`). Checking only
        the first conformer let a deuterated entry store all-protium geometries
        for every other conformer.
    :returns: Existing or newly created ``SpeciesEntry`` row.
    :raises ValueError: If the underlying species identity cannot be
        canonicalized, or a geometry contradicts the declared composition or
        isotopes.
    """

    # Composition first: a geometry made of the wrong atoms is the larger
    # contradiction, and reporting "this is CH3, not CH4" reads better than an
    # isotope-multiset complaint derived from the same broken structure.
    for candidate_geometry in (
        *(() if geometry is None else (geometry,)),
        *additional_geometries,
    ):
        assert_geometry_composition_matches_identity(payload, candidate_geometry)
        assert_geometry_isotopes_match_identity(payload, candidate_geometry)

    # Stereo is resolved before the species row is touched: a contradiction is a
    # refusal, and a refused deposit should leave nothing behind.
    stored = find_species(session, payload)
    all_geometries = [*(() if geometry is None else (geometry,)), *additional_geometries]
    entry_mol: Chem.Mol | None = None
    if not has_structure(payload):
        resolved_stereo = stereo.ResolvedStereo(None, None, None)
    else:
        entry_frame = _entry_frame_of(payload, None if stored is None else stored.smiles)
        resolved_stereo = _resolve_on(entry_frame, payload, all_geometries)
        entry_mol = entry_frame.frame.marked

    species = resolve_species(session, payload)

    # A free electron has no molecular graph and a pseudo-species' label is not
    # one, so every graph-derived column stays NULL: no isotope key (no nuclei
    # to label), no ``mol`` and no ``unmapped_smiles`` (nothing for the RDKit
    # cartridge to hold, and nothing a structure search should ever return).
    isotope_key = canonical_isotope_key(payload.smiles) if has_structure(payload) else None

    # A supplied label is stored as sent, so a fold in it is refused; an unreadable one stays accepted.
    if payload.unmapped_smiles is not None:
        mol_from_smiles(payload.unmapped_smiles)
        refuse_dative_acceptor_hydrogen_change(payload.unmapped_smiles)

    species_entry = find_species_entry(session, species, payload, resolved_stereo)
    if species_entry is None:
        # Auto-derive unmapped_smiles and mol SMILES for the RDKit cartridge
        unmapped = payload.unmapped_smiles
        mol_smiles: str | None
        if entry_mol is None:
            unmapped = None
            mol_smiles = None
        else:
            if unmapped is None:
                unmapped = derive_unmapped_smiles(payload.smiles)

            mol_smiles = Chem.MolToSmiles(entry_mol, canonical=True)

        try:
            with session.begin_nested():
                species_entry = SpeciesEntry(
                    species_id=species.id,
                    kind=payload.species_entry_kind,
                    mol=mol_smiles,
                    unmapped_smiles=unmapped,
                    stereo_label=resolved_stereo.label,
                    stereo_descriptor=resolved_stereo.descriptor,
                    stereo_resolution=resolved_stereo.resolution,
                    stereo_smiles=resolved_stereo.stereo_smiles,
                    electronic_state_kind=payload.electronic_state_kind,
                    electronic_state_label=payload.electronic_state_label,
                    term_symbol_raw=payload.term_symbol_raw,
                    term_symbol=payload.term_symbol,
                    isotope_key=isotope_key,
                    created_by=created_by,
                )
                session.add(species_entry)
                session.flush()
        except IntegrityError:
            species_entry = find_species_entry(session, species, payload, resolved_stereo)

    return species_entry


def resolve_species_entry_reference(
    session: Session,
    *,
    species_entry_id: int | None = None,
    payload: SpeciesEntryIdentityPayload | None = None,
    created_by: int | None = None,
) -> SpeciesEntry:
    """Resolve a species entry from either an existing id or an identity payload.

    :param session: Active SQLAlchemy session.
    :param species_entry_id: Existing species-entry id to reuse.
    :param payload: Upload-facing resolved identity payload to resolve when no id is supplied.
    :param created_by: Optional application user id for newly created rows.
    :returns: Existing or newly created ``SpeciesEntry`` row.
    :raises ValueError: If the reference is missing, ambiguous, or points at no stored row.
    """

    if (species_entry_id is None) == (payload is None):
        raise ValueError(
            "Provide exactly one of species_entry_id or species_entry payload."
        )

    if species_entry_id is not None:
        species_entry = session.get(SpeciesEntry, species_entry_id)
        if species_entry is None:
            raise ValueError("Unknown species_entry")
        # A merged-away entry resolves to the entry it was merged into: results belong to the survivor.
        return canonical_species_entry(session, species_entry)

    assert payload is not None
    return resolve_species_entry(session, payload, created_by=created_by)


def _not_represented_warning(resolved: stereo.ResolvedStereo, field: str) -> UploadWarning:
    """The warning for an entry that has a stereo element the vocabulary cannot state yet.

    It is a code of its own, not the "unresolved" one: no further data would settle these elements, so the
    depositor must not read it as a request for more.
    """

    return UploadWarning.from_code(
        field=field,
        code=stereo.W_SPECIES_ENTRY_STEREO_NOT_REPRESENTED,
        context={
            "reasons": list(resolved.unrepresented),
            "descriptor": resolved.descriptor,
            "unknown_elements": resolved.unknown_elements,
        },
    )


def sigma_radical_warning(payload: SpeciesEntryIdentityPayload, *, field: str = "species_entry") -> UploadWarning | None:
    """Warn when a sigma-shaped drawing is stored as another form.

    Both drawings belong to one species, so the record goes into its ground-state entry; a calculation of a specific
    state (a planar sigma radical) needs its ``electronic_state_label``.
    """
    if not has_structure(payload) or payload.electronic_state_label is not None:
        return None
    try:
        drawn = drawn_identity_mol_from_smiles(payload.smiles)
    except ValueError:
        return None
    display = resonance_representative(drawn)
    if display is drawn:
        return None
    if not resonance.has_sigma_radical_carbon(drawn):
        return None
    if Chem.MolToSmiles(stereo.constitution_mol(strip_isotopes(drawn))) == Chem.MolToSmiles(
        stereo.constitution_mol(strip_isotopes(display))
    ):
        return None
    return UploadWarning.from_code(field=field, code=W_SPECIES_ENTRY_SIGMA_RADICAL_STATE_UNLABELLED)


def stereo_unresolved_warning(
    resolved: stereo.ResolvedStereo,
    *,
    field: str = "species_entry",
) -> UploadWarning | None:
    """Warn when a stereo-capable entry ends with a stereo element still unknown, or when the elements could not all
    be found (``resonance_capped``).

    The entry is accepted: ``E,?`` and ``?`` are honest entries of their own,
    and a later, fully specified deposit does not merge into it.
    The warning tells the depositor the configuration was not pinned down by
    geometry, marks or label, so they can supply it.

    :param resolved: What the entry's stereo resolves to.
    :param field: Dot-path of the entry in the request, for the warning.
    :returns: A warning, or ``None`` when the entry is resolved or has no stereo element.
    """

    if resolved.resolution is None and resolved.unrepresented:
        return _not_represented_warning(resolved, field)
    if resolved.resolution not in (StereoResolution.partial, StereoResolution.unresolved):
        return None
    if resolved.unrepresented:
        return _not_represented_warning(resolved, field)
    return UploadWarning.from_code(
        field=field,
        code=stereo.W_SPECIES_ENTRY_STEREO_UNRESOLVED,
        context={
            "resolution": resolved.resolution.value,
            "descriptor": resolved.descriptor,
            "unknown_elements": resolved.unknown_elements,
        },
    )
