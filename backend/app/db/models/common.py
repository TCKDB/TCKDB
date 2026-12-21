from __future__ import annotations

from enum import Enum


class MoleculeKind(str, Enum):
    # What sort of thing a reaction participant is.
    #
    # ``molecule`` is an atom-resolved structure with a SMILES, which is nearly
    # everything. ``pseudo`` is a lumped or phenomenological construct whose
    # composition and charge are not atom-resolved facts, so
    # ``validate_reaction_elemental_balance`` and
    # ``validate_reaction_charge_conservation`` decline to judge a reaction
    # containing one.
    #
    # ``electron`` is deliberately **not** a flavour of ``pseudo``. A free
    # electron has no SMILES and no atoms, but it is precisely known — zero
    # atoms, charge -1 — where a pseudo-species is unknowable by construction.
    # It therefore exempts a reaction from nothing: it contributes 0 to every
    # element count and -1 to the charge sum, and both conservation checks stay
    # live. Routing it through the ``pseudo`` exemption would have let any
    # depositor switch mass balance off by adding an electron, which is a worse
    # hole than the one the electron exists to close. See
    # ``app.services.reaction_resolution._load_participant_species``.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored as
    # ``tckdb_schemas.enums.MoleculeKind``, and the two JSON schemas merge into
    # one ``MoleculeKind`` component only while they are byte-identical. A
    # docstring on one side alone splits it into ``MoleculeKind-Output`` and
    # ``tckdb_schemas__enums__MoleculeKind`` and renames a published component.
    # The two enums are kept in lockstep by
    # ``tests/schemas/test_tckdb_schemas_enum_drift.py``.

    molecule = "molecule"
    pseudo = "pseudo"
    electron = "electron"


class StationaryPointKind(str, Enum):
    minimum = "minimum"
    vdw_complex = "vdw_complex"


class ImaginaryModeDisposition(str, Enum):
    # What an imaginary vibrational mode *is*, other than the reaction
    # coordinate. Declared by the depositor, never inferred: a transition state
    # carrying extra imaginary modes is accepted only because the record says
    # what they are. Read-time projections from ``calc_hessian`` are
    # reported beside it, never in place of it.
    #
    # ``unassigned`` is a real answer and not a placeholder: it says the
    # depositor looked and could not classify the mode. It is treated as
    # declared for the purposes of the reaction-coordinate contract --
    # an honest "I do not know" is still a statement a reader can act
    # on -- but it never suppresses the structural flag.
    #
    # Deliberately a comment rather than a docstring, for the same
    # reason as ``MoleculeKind`` above: the wire package mirrors this
    # enum and the two JSON schemas merge into one published component
    # only while they are byte-identical.

    rigid_body_residue = "rigid_body_residue"
    torsion = "torsion"
    ring_pucker = "ring_pucker"
    intermolecular = "intermolecular"
    symmetry_breaking = "symmetry_breaking"
    unassigned = "unassigned"


class HessianMethod(str, Enum):
    # How the second derivatives behind a frequency job were obtained.
    #
    # This is *not* ``opt.initial_hessian``, which names where the
    # optimiser got its starting Hessian. It is the frequency job's own
    # method, and it is the single largest term in the noise floor of a
    # small imaginary mode, so the imaginary-mode tolerance keys on it.
    #
    # Recorded only when the output says so explicitly (Gaussian
    # ``Freq=Numer``, ORCA ``NumFreq`` / ``AnFreq``). Absence means "not
    # recorded", which resolves to the producing program's assumed default
    # for the level of theory (tckdb_schemas.hessian_method_assumption,
    # stored with an ``assumed_*`` basis), or to the conservative tolerance
    # where that is unknown. A recorded value always wins over an assumption.
    #
    # Not a database column: it is the canonical *value* of the
    # ``freq.hessian_method`` parameter row, and lives here so the
    # parsers and the wire package name the same tokens.

    analytic = "analytic"
    finite_difference_gradient = "finite_difference_gradient"
    finite_difference_energy = "finite_difference_energy"


#: Every value ``calc_freq_result.imaginary_mode_tau_basis`` may hold --
#: which row of the protocol table set the tolerance this record
#: was judged at. A tuple rather than an ``Enum`` because the column is
#: deliberately ``TEXT`` in the ORM and ``str`` on the wire: a reader must
#: be shown a basis this build does not recognise rather than have the
#: record refused for it. The vocabulary is nonetheless closed at the
#: *write* side, by a CHECK constraint built from this tuple in
#: :class:`app.db.models.calculation.CalculationFreqResult`, because an
#: unrecognised value written by *this* build is a typo and not a newer
#: writer.
#:
#: Mirrors ``tckdb_schemas.stationary_point.TauBasis``, which is the sole
#: producer of the stored values. Duplicated rather than imported, for
#: the same reason the enums above are duplicated; the two are pinned
#: together by ``tests/db/test_imaginary_mode_tau_basis_constraint.py``,
#: so adding a ``TauBasis`` member without migrating the constraint fails
#: there rather than at the first upload that uses it.
IMAGINARY_MODE_TAU_BASIS_VALUES: tuple[str, ...] = (
    "analytic_tight",
    "analytic_default",
    "finite_difference_gradient",
    "finite_difference_energy",
    "protocol_not_recorded",
    # An unrecorded Hessian method may
    # be assumed from the producing program's documented default for the
    # level-of-theory's method family (see
    # tckdb_schemas.hessian_method_assumption). Never confusable with a
    # recorded statement -- hence separate members rather than reusing
    # the three above.
    "assumed_analytic_default",
    "assumed_finite_difference_gradient",
    "assumed_finite_difference_energy",
)


class ConformerSelectionKind(str, Enum):
    display_default = "display_default"
    curator_pick = "curator_pick"
    lowest_energy = "lowest_energy"
    benchmark_reference = "benchmark_reference"
    preferred_for_thermo = "preferred_for_thermo"
    preferred_for_kinetics = "preferred_for_kinetics"
    representative_geometry = "representative_geometry"


class TransitionStateSelectionKind(str, Enum):
    """Curation-overlay roles for transition-state candidate selection.

    Values are machine tokens (see feedback_enum_values memory), not display
    labels. This is the transition-state analog of
    :class:`ConformerSelectionKind`: ``lowest_barrier`` replaces the conformer
    ``lowest_energy`` role, and there is deliberately no ``preferred_for_thermo``
    (transition states feed kinetics, not thermochemistry).
    """

    display_default = "display_default"
    curator_pick = "curator_pick"
    lowest_barrier = "lowest_barrier"
    benchmark_reference = "benchmark_reference"
    preferred_for_kinetics = "preferred_for_kinetics"
    representative_geometry = "representative_geometry"


class ScientificOriginKind(str, Enum):
    computed = "computed"
    experimental = "experimental"
    estimated = "estimated"


class EnthalpyReferenceKind(str, Enum):
    """Formation zero with elemental reference enthalpies pinned at 298.15 K.

    H(T) = formation enthalpy at 298.15 K + the species enthalpy increment
    from 298.15 K. The elemental term is not reevaluated at T. Absence is
    null, never an unspecified enum member. No basis may be inferred.
    """

    formation_298k = "formation_298k"


class ThermoTargetKind(str, Enum):
    """The thermodynamic target a thermo record's values are claimed to describe.

    ``equilibrium_ensemble`` is the thermally equilibrated population of the
    species' conformers; ``single_conformer`` is one named conformer group
    (the record then names that group). A depositor's attributed claim:
    never inferred from a statmech link or a conformer selection, and null
    on every record deposited without one.
    """

    equilibrium_ensemble = "equilibrium_ensemble"
    single_conformer = "single_conformer"


class ThermoDeclarationSource(str, Enum):
    """Whose claim a thermo record's thermodynamic-target declaration is.

    ``depositor`` is the depositor's own statement. ``chemkin_format`` is a statement by the
    depositing client that the CHEMKIN format defines the target; the server checks it is coherent
    but cannot verify which tool produced it.
    """

    depositor = "depositor"
    chemkin_format = "chemkin_format"


class PhaseKind(str, Enum):
    """Physical phase a thermochemistry record is referenced to.

    Values are machine tokens (see feedback_enum_values memory), not
    display labels. ``gas`` is the standard state for computed gas-phase
    thermochemistry; ``aqueous`` denotes a solvated standard state.
    """

    gas = "gas"
    liquid = "liquid"
    solid = "solid"
    aqueous = "aqueous"


class MolecularPropertyKind(str, Enum):
    """Molecular-property observation kinds.

    Scalar/vector/tensor properties that don't belong on ``thermo``,
    ``statmech``, or ``transport``. Names are machine tokens, not
    display labels (see feedback_enum_values memory).
    """

    dipole_moment = "dipole_moment"
    quadrupole_moment = "quadrupole_moment"
    polarizability = "polarizability"
    polarizability_iso = "polarizability_iso"
    ionization_energy = "ionization_energy"
    electron_affinity = "electron_affinity"
    proton_affinity = "proton_affinity"
    enthalpy_of_formation = "enthalpy_of_formation"
    atomization_energy = "atomization_energy"
    homo_energy = "homo_energy"
    lumo_energy = "lumo_energy"
    homo_lumo_gap = "homo_lumo_gap"
    rotational_constant = "rotational_constant"
    spectroscopic_constant = "spectroscopic_constant"
    # Fixed-unit (J/mol/K) ideal-gas heat capacity observation.
    # See ``ck_mpo_heat_capacity_cp_unit_j_mol_k`` on
    # ``molecular_property_observation`` -- the unit is enforced by CHECK,
    # not left to ``scalar_unit`` free text, per the unit policy.
    heat_capacity_cp = "heat_capacity_cp"
    other = "other"


class ObservationIdentityBasis(str, Enum):
    """How a ``molecular_property_observation`` row came to carry a
    ``species_entry_id`` -- read-only, derived, never stored.

    Every row reachable through ``GET .../species-entries/{id}/observations``
    has a non-null ``species_entry_id`` by construction (see that schema's
    module docstring), so this is never absent on a returned record; it
    only distinguishes *how* the identity got there.

    ``external_identifier_match``  an importer resolved it automatically
                                    (:func:`app.services.
                                    external_observation_identity.
                                    resolve_identity`), by an exact
                                    single-InChIKey match.
    ``curator_attached``           a curator resolved it after deposit
                                    through the identity-attach service
                                    (``app/services/
                                    observation_identity_attach.py``),
                                    recorded as a ``SubmissionAuditEvent``
                                    of kind ``observation_identity_attached``.
    """

    external_identifier_match = "external_identifier_match"
    curator_attached = "curator_attached"


class ObservedUncertaintyKind(str, Enum):
    """Meaning of ``molecular_property_observation.scalar_uncertainty``.

    One-to-one with ThermoML's per-value uncertainty fields
    (``vDataUncertaintyType`` sub-elements): a standard deviation, an
    expanded interval at a stated coverage factor, or a combined
    (multi-source) variant of either. Deliberately has no "unspecified"
    member -- an uncertainty whose kind was not stated is
    absent, not an enum value pretending to carry meaning it doesn't have.
    """

    standard = "standard"
    expanded = "expanded"
    combined_standard = "combined_standard"
    combined_expanded = "combined_expanded"


class ObservedUncertaintyAssessor(str, Enum):
    """Who assessed an observation's uncertainty: the source's original
    author, or a later evaluator (e.g. a compilation/review editor)."""

    source_author = "source_author"
    source_evaluator = "source_evaluator"


class ObservedStateBasis(str, Enum):
    """Physical-state basis an experimental observation is referenced to.

    Distinct from :class:`PhaseKind` -- that enum names the phase of a
    *computed* thermochemistry record; this one names whether an
    *experimental* gas-phase measurement was reported on an ideal-gas or
    a real-gas basis, which the CCCBDB/ThermoML source states directly.
    """

    ideal_gas = "ideal_gas"
    real_gas = "real_gas"


class ExternalSourceRecordKind(str, Enum):
    """Kind of document an ``external_source_record`` custody row snapshots."""

    thermoml_article = "thermoml_article"
    cccbdb_page = "cccbdb_page"


class SpeciesEntryReviewRole(str, Enum):
    curator = "curator"
    reviewer = "reviewer"
    validator = "validator"
    linker = "linker"


class ConformerAssignmentScopeKind(str, Enum):
    canonical = "canonical"
    imported = "imported"
    experimental = "experimental"
    custom = "custom"


class RigidRotorKind(str, Enum):
    atom = "atom"
    linear = "linear"
    spherical_top = "spherical_top"
    symmetric_top = "symmetric_top"
    asymmetric_top = "asymmetric_top"


class StatmechTreatmentKind(str, Enum):
    rrho = "rrho"
    rrho_1d = "rrho_1d"
    rrho_nd = "rrho_nd"
    rrho_1d_nd = "rrho_1d_nd"
    rrho_ad = "rrho_ad"
    rrao = "rrao"


class StatmechCalculationRole(str, Enum):
    opt = "opt"
    freq = "freq"
    sp = "sp"
    scan = "scan"
    composite = "composite"
    imported = "imported"


class TorsionTreatmentKind(str, Enum):
    hindered_rotor = "hindered_rotor"
    free_rotor = "free_rotor"
    rigid_top = "rigid_top"
    hindered_rotor_dos = "hindered_rotor_dos"


class ReactionRole(str, Enum):
    reactant = "reactant"
    product = "product"


class ReactionFamilyDerivationState(str, Enum):
    """Whether the structures of a reaction entry could be read for a family derivation."""

    derived = "derived"
    structures_missing = "structures_missing"
    structures_unreadable = "structures_unreadable"


class DerivedFamilyRoute(str, Enum):
    """How a stored derived family was found: from the structures alone, or at a stored atom map."""

    atom_map = "atom_map"
    product_match = "product_match"


class DerivedFamilyDirection(str, Enum):
    """Whether the reaction is written along the family's own direction or against it."""

    as_written = "as_written"
    reverse = "reverse"


class AtomMapSource(str, Enum):
    """How a reaction atom map was obtained.

    ``declared``
        The depositor stated the correspondence. They ran the calculation and
        followed the intrinsic reaction coordinate, so they know which atom
        went where.
    ``inferred``
        An algorithm produced the correspondence. It is recorded and read back
        as inferred, never as though a human asserted it.

    The column carrying this token has no default. Defaulting to ``declared``
    would manufacture human attribution for a row nobody wrote by hand, and
    defaulting to ``inferred`` would understate a real declaration; a map that
    cannot say how it was obtained is not a map this database accepts.
    """

    declared = "declared"
    inferred = "inferred"


class CalculationType(str, Enum):
    # A comment, not a docstring: this enum is mirrored by
    # ``tckdb_schemas.enums.CalculationType`` and the two JSON schemas merge into
    # one OpenAPI component only while they are byte-identical.
    #
    # ``composite`` is one composite energy at a scheme-bound level
    # of theory: a program run of a named method (CBS-QB3, G4, ...), or in a
    # later phase an energy assembled from other calculations. Its number lives
    # in ``calc_composite_result``, not in an ``sp`` or ``opt`` result.
    opt = "opt"
    freq = "freq"
    sp = "sp"
    irc = "irc"
    scan = "scan"
    path_search = "path_search"
    conf = "conf"
    composite = "composite"


class CalculationRecordKind(str, Enum):
    """Which top-level record family a calculation's owner belongs to.

    A ``calculation`` row is attached to exactly one of
    ``species_entry_id`` / ``transition_state_entry_id``. This enum names
    that split at the ``species`` / ``transition_state`` granularity (not
    the entry-table granularity — that distinction is
    ``CalculationOwnerKind`` in
    ``app.schemas.reads.scientific_calculation_search``, used by the
    calculation-search ``owner_kind`` filter). It exists so a usage-derived
    vocabulary read (e.g. ``/meta/software``) can be scoped to "software
    used on a species calculation" vs "used on a transition-state
    calculation" without exposing the entry-level distinction to a caller
    who only wants the coarser split.
    """

    species = "species"
    transition_state = "transition_state"


class PathSearchMethod(str, Enum):
    """Algorithmic family of a path-search calculation.

    A ``path_search`` calculation explores a reaction path between or
    from molecular endpoints to produce a TS guess. The specific
    algorithm (NEB, GSM, ...) is data on the result row, not a separate
    top-level calculation type.
    """

    neb = "neb"
    gsm = "gsm"
    growing_string = "growing_string"
    freezing_string = "freezing_string"
    other = "other"


class CalculationGeometryRole(str, Enum):
    final = "final"
    initial = "initial"
    scan_point = "scan_point"
    irc_forward = "irc_forward"
    irc_reverse = "irc_reverse"
    path_search_point = "path_search_point"


class CalculationDependencyRole(str, Enum):
    """Role on a ``calculation_dependency`` edge, naming the edge from the
    *child* calculation's point of view (e.g. ``freq_on`` reads as "this
    freq is on [its parent opt]"; ``scan_parent`` reads as "this scan's
    parent" -- not "the parent is a scan"). Every value here has a fixed
    parent -> child direction; the enforcement table is
    ``_DEPENDENCY_ROLE_TO_PARENT_TYPE`` in
    ``app/services/calculation_resolution.py``, which is the ground truth
    a consumer should check against rather than re-deriving direction from
    the name:

    - ``optimized_from``: parent is ``opt`` or ``path_search`` -> child is
      ``opt`` (not pinned to one parent type; see the note beside that
      table).
    - ``freq_on``: parent ``opt`` -> child ``freq``.
    - ``single_point_on``: parent ``opt`` -> child ``sp``.
    - ``irc_start``: parent ``opt`` -> child ``irc``.
    - ``irc_followup``: parent ``irc`` -> child ``irc`` (a second-leg IRC
      continuing from the first).
    - ``scan_parent``: parent ``opt`` -> child ``scan``.
    - ``arkane_source``: scientific metadata, not pinned to a specific
      parent ``CalculationType``.
    - ``composite_input``: parent is an ``sp`` (or an ``opt``, whose final
      energy is the single-point value at its own level) that an assembled
      ``composite`` consumed -> child is that composite. Written by the server
      from ``calc_composite_input``, one edge per input row; never declared
      by a producer.

    Any consumer that buckets these roles by "which side of the edge is
    the calc of interest on" (e.g. the transition-state trust rubric's
    source-set traversal in ``app/services/trust/rubrics.py``) must agree
    with this table -- a prior version of that rubric put ``scan_parent``
    on the wrong side and silently reported missing path-search evidence
    for any TS whose opt had a scan child.
    """

    optimized_from = "optimized_from"
    freq_on = "freq_on"
    single_point_on = "single_point_on"
    arkane_source = "arkane_source"
    irc_start = "irc_start"
    irc_followup = "irc_followup"
    scan_parent = "scan_parent"
    composite_input = "composite_input"


class ValidationStatus(str, Enum):
    passed = "passed"
    warning = "warning"
    fail = "fail"


class IRCDirection(str, Enum):
    forward = "forward"
    reverse = "reverse"
    both = "both"


class ScanCoordinateKind(str, Enum):
    bond = "bond"
    angle = "angle"
    dihedral = "dihedral"
    improper = "improper"


class ConstraintKind(str, Enum):
    cartesian_atom = "cartesian_atom"
    bond = "bond"
    angle = "angle"
    dihedral = "dihedral"
    improper = "improper"


class ArtifactKind(str, Enum):
    input = "input"
    output_log = "output_log"
    checkpoint = "checkpoint"
    formatted_checkpoint = "formatted_checkpoint"
    hessian = "hessian"
    ancillary = "ancillary"


class OutputLogAbsence(str, Enum):
    # Why a calculation has no ``output_log`` artifact, when the depositor says so.
    #
    # ``not_produced``: the program wrote no native output log (for example a run at a verbosity that writes
    # none). That is a different statement from "a log exists but was not attached", which is the absence of
    # any statement. A provenance statement only: it changes no trust tier, check, gate or selection.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored by
    # ``tckdb_schemas.enums.OutputLogAbsence``, and the two JSON schemas merge into one component only while
    # they are byte-identical.

    not_produced = "not_produced"


class ArtifactStorageEncoding(str, Enum):
    """How an artifact's bytes are held in the object store.

    The object's identity is always the SHA-256 of the raw bytes; the encoding only says what the stored object holds.
    """

    identity = "identity"
    zstd = "zstd"


class ArtifactMaskingRule(str, Enum):
    """A masking rule applied to an artifact's bytes when it was uploaded; ``version`` is stored beside it."""

    gaussian_timing = "gaussian_timing"


class ArtifactIntegrityFinding(str, Enum):
    """What was observed when stored bytes were checked against their digest.

    Not severities: four different observations about a content-addressed
    object, and an operator needs to tell them apart before deciding what
    to do. Three are breaks; the fourth is the observation that clears
    them, which is what keeps the record append-only. Nothing is ever
    updated or deleted — a repaired object is a *new* observation that
    supersedes the older one, evidenced by the digest it now hashes to.
    """

    #: The object was read and its SHA-256 is not the key it is stored
    #: under. The bytes are not the bytes TCKDB claims to hold.
    digest_mismatch = "digest_mismatch"

    #: The object was read, its digest could not be faulted, but its
    #: length differs from the byte count persisted on the artifact row.
    #: Almost always a truncated read rather than a changed object, which
    #: is why it is not folded into ``digest_mismatch``.
    size_mismatch = "size_mismatch"

    #: The object is absent from the store entirely. A row references an
    #: object that is not there — a lifecycle rule, a manual delete, or a
    #: write that never landed.
    object_missing = "object_missing"

    #: The object was read and does hash to its key. Recorded **only**
    #: for a digest that already carries a break, so this table stays a
    #: log of incidents rather than a row per download. Without it a
    #: record whose evidence was restored would stay condemned forever,
    #: which would make the hard fail a trap rather than a judgement.
    verified = "verified"

    @property
    def is_break(self) -> bool:
        """Whether this observation is a break in custody."""
        return self is not ArtifactIntegrityFinding.verified


class ArtifactIntegrityDetectionContext(str, Enum):
    """Which read discovered an integrity failure.

    Recorded because coverage is uneven by construction: an artifact
    nobody downloads is verified by nothing, so "we have never seen a
    failure" means very different things depending on which contexts have
    actually run over a given object.
    """

    #: A curator-approved byte download (``GET /artifacts/{sha}/download``).
    download = "download"

    #: The operator-triggered verification pass.
    verification_sweep = "verification_sweep"

    #: ``store_artifact`` re-reading an existing content-addressed object
    #: before attaching another row to the shared key.
    store_dedup_verification = "store_dedup_verification"

    #: The ESS-parameter backfill reading a stored log.
    parameter_extraction = "parameter_extraction"

    #: Archive export or restore streaming stored objects.
    archive = "archive"

    #: The reproducibility rubric re-reading a graded calculation's output
    #: log. The rubric verifies those bytes and reports a failure to this
    #: table like every other detector.
    reproducibility_verification = "reproducibility_verification"

    #: The orphan reclaim putting an object back at its content-addressed
    #: key because a committed row turned out to reference it. Unlike
    #: every other value here, the read that produced the observation was
    #: not the point: the point is that TCKDB moved one of its own
    #: objects out of the content-addressed namespace and then moved it
    #: back, which is a change of custody and so is recorded rather than
    #: logged. The observation is what the object read back as *after*
    #: the restore, so the row still earns its finding by hashing bytes.
    reclaim_restore = "reclaim_restore"

    #: The input-geometry backfill/hook (:mod:`app.services.input_geometry_extraction`)
    #: reading a stored ``input`` or ``output_log`` artifact to re-derive a
    #: coarse ``opt`` calculation's starting geometry. Mirrors
    #: ``parameter_extraction``: a best-effort reader of already-stored bytes,
    #: not a new custody event.
    input_geometry_extraction = "input_geometry_extraction"


class ArtifactStorageCapacityObservation(str, Enum):
    """What was learned about the object store's willingness to accept bytes.

    Four observations, each carrying a byte count that means something
    slightly different but compares the same way — which is the whole
    reason they share a table. "Is the store full?" is answered by asking
    whether the most recent :attr:`refused` has been answered by a later
    observation whose byte count is at least as large.

    ==================  =============================================
    observation         what ``observed_bytes`` means
    ==================  =============================================
    ``refused``         the size of the write the store would not take
    ``accepted``        the size of a write the store did take
    ``capacity_report`` free bytes the store reported it has
    ``operator_clear``  nothing; it is NULL
    ==================  =============================================

    Why a size and not a boolean: **"full" is not all-or-nothing.**
    Whether a store has room depends on the size of the write, so a
    small write can succeed while a larger one is still refused. An
    implementation that cleared on any successful write would therefore
    restore a green light while every real artifact upload still failed.
    """

    #: The write path was refused for want of room. The authoritative
    #: onset signal: it comes from a correctly-sized real write, works
    #: against any S3-compatible store, and is the only observation that
    #: can see a bucket-quota refusal.
    refused = "refused"

    #: A real write of this size succeeded. Recorded **only** while a
    #: refusal is outstanding, so this table stays a log of incidents
    #: rather than a row per upload — the same discipline
    #: ``artifact_integrity_event`` applies to its ``verified`` rows.
    accepted = "accepted"

    #: The store reported this many free bytes: read-only, and only a
    #: SeaweedFS named by ``S3_SEAWEEDFS_MASTER_URL`` answers (see
    #: :mod:`app.services.artifact_storage_seaweedfs`). It exists so recovery
    #: does not have to wait for a depositor to happen along with a large
    #: enough upload.
    capacity_report = "capacity_report"

    #: An operator declared the condition resolved. The clearing path of
    #: last resort, and the only one that can answer a refusal whose size
    #: was never known or whose cause a capacity report cannot see.
    operator_clear = "operator_clear"


class HessianSource(str, Enum):
    """Where a stored Cartesian Hessian matrix was obtained from.

    Mirrors the "observation, not possibility" discipline of the rest of
    the calculation provenance: a row records how the matrix actually
    reached TCKDB, not a capability claim.
    """

    parsed_fchk = "parsed_fchk"
    parsed_hess = "parsed_hess"
    parsed_log = "parsed_log"
    parsed_log_archive = "parsed_log_archive"
    uploaded = "uploaded"
    derived = "derived"


class CalculationInputGeometrySource(str, Enum):
    """How a ``calculation_input_geometry`` row's geometry was obtained.

    ``deposited`` is the default for every existing write path — the
    producer declared the geometry explicitly, or TCKDB filled the
    freq/sp fallback from the calculation's own conformer geometry
    (:data:`app.services.calculation_resolution._INPUT_GEOMETRY_TYPES`).
    Neither is a guess; both are exactly what the depositor's payload
    said the calculation ran on.

    ``extracted_from_artifact`` marks the one exception:
    :mod:`app.services.input_geometry_extraction` re-derives a coarse
    ``opt`` calculation's true starting geometry from its own ``input``/
    ``output_log`` artifacts, for calculations where the depositor never
    stated one (or stated the converged output as a stand-in for it — a
    quirk of how the deposit was built, not a second geometry). The row may
    name the calculation's own output geometry: that records that the
    starting geometry TCKDB read from the artifact is the stored output
    geometry. This value is what lets
    a reader tell "the depositor said so" from "TCKDB worked it out
    afterwards" without re-deriving it themselves.
    """

    deposited = "deposited"
    extracted_from_artifact = "extracted_from_artifact"


class SCFStabilityStatus(str, Enum):
    """SCF wavefunction stability evidence status persisted on
    ``calc_scf_stability``.

    ``not_checked`` is intentionally NOT a stored value — absence of a
    ``calc_scf_stability`` row encodes "not checked" and the read API
    projects this when no row exists. Stored values must reflect a
    stability analysis that was actually attempted.
    """

    stable = "stable"
    unstable = "unstable"
    stabilized = "stabilized"
    inconclusive = "inconclusive"


class ParameterSource(str, Enum):
    """Provenance of a ``calculation_parameter`` row.

    Replace-all on re-parse only deletes ``parser`` rows; ``upload`` and
    ``curated`` rows are preserved.
    """

    parser = "parser"
    upload = "upload"
    curated = "curated"


class ParameterStatementKind(str, Enum):
    """What a parser-read ``calculation_parameter`` row says about a setting.

    ``requested`` is what the input deck, or the input a log echoes, asked for. ``reported`` is what the program
    printed in its output log as the value it used, defaults included. Only a log can carry a ``reported`` row.
    NULL on typed (``upload``) and ``curated`` rows.
    """

    requested = "requested"
    reported = "reported"


class SoftwareVersionEvidenceKind(str, Enum):
    """What a ``software_version_attestation`` rests on.

    * ``owner_attestation`` — a person's own statement about the version of
      a program they ran, recorded verbatim, for calculations whose stored
      artifacts carry no banner (or were never stored). Artifact banners are
      not recorded here: they are observations and live on the calculation
      (``observed_software_banner``).
    """

    owner_attestation = "owner_attestation"


class SoftwareReconciliationStatus(str, Enum):
    """Outcome of reconciling user-declared vs parser-observed software
    provenance on a ``calculation``.

    The user declares a software release in the upload payload; the ESS
    output parser observes a version banner. This status records how the
    two sources related when the calculation was ingested:

    * ``matched`` — both sources agree.
    * ``enriched`` — user gave partial info, the parser filled the gaps.
    * ``mismatch`` — the sources disagree on at least one field. This is
      provenance, not a trust gate: nothing is rejected. Where a
      *declared field* is disagreed with (``version``, ``revision``,
      ``build``), the declared value still takes precedence — the parser
      may have mis-read a banner and there is nothing on the calculation
      to check it against. For the *software identity*
      itself: when the parsed banner names a **different program** than
      the declared ``name``, the observed program wins on
      ``software_release_id`` — an artifact that positively identifies
      what actually ran outranks a declared label, which can be a stale
      value that rode along from an unrelated job. The declared string is never discarded even when
      outranked: it survives on ``calculation.declared_software_banner``.
    * ``declared_only`` — user declared, no parseable banner was observed.
      No parseable banner was observed (usually because no output log was uploaded), so there is
      nothing to reconcile against and the declared value is what the calculation records.
    * ``parsed_only`` — no user declaration, only a parsed banner.

    A NULL value means reconciliation was never run for the calculation
    (e.g. importer-created rows with neither a declared release nor a
    parsed banner). Values mirror
    ``SoftwareReconciliationResult.match_status`` exactly.
    """

    matched = "matched"
    enriched = "enriched"
    mismatch = "mismatch"
    declared_only = "declared_only"
    parsed_only = "parsed_only"


class TransitionStateEntryStatus(str, Enum):
    guess = "guess"
    optimized = "optimized"
    validated = "validated"
    rejected = "rejected"


class ThermoCalculationRole(str, Enum):
    opt = "opt"
    freq = "freq"
    sp = "sp"
    composite = "composite"
    imported = "imported"


class ThermoModelKind(str, Enum):
    """Explicit representation kind for a thermo record.

    The representation is explicit, so NASA-9 (arbitrary interval count) and
    Wilhoit forms can be distinguished from NASA-7 / tabulated / scalar.
    """

    nasa7 = "nasa7"
    nasa9 = "nasa9"
    wilhoit = "wilhoit"
    tabulated = "tabulated"
    scalar = "scalar"


class ActivationEnergyUnits(str, Enum):
    j_mol = "j_mol"
    kj_mol = "kj_mol"
    cal_mol = "cal_mol"
    kcal_mol = "kcal_mol"


class ArrheniusAUnits(str, Enum):
    per_s = "per_s"
    cm3_mol_s = "cm3_mol_s"
    cm3_molecule_s = "cm3_molecule_s"
    m3_mol_s = "m3_mol_s"
    cm6_mol2_s = "cm6_mol2_s"
    cm6_molecule2_s = "cm6_molecule2_s"
    m6_mol2_s = "m6_mol2_s"


class KineticsModelKind(str, Enum):
    arrhenius = "arrhenius"
    modified_arrhenius = "modified_arrhenius"
    # Sum-of-modified-Arrhenius form. Represents a Chemkin
    # ``DUPLICATE`` channel whose rate coefficient is the *sum* of N
    # modified-Arrhenius terms. The individual terms live in
    # ``kinetics_arrhenius_entry``; the parent ``a``/``n``/``ea_kj_mol``
    # columns stay null.
    multi_arrhenius = "multi_arrhenius"
    # A sum of complete PLOG tables: each term has its own pressure grid and the rate is the sum of the terms' PLOG
    # values. The terms are ``kinetics_plog`` rows numbered by ``term_index``, from 1.
    multi_plog = "multi_plog"
    # Pressure-dependent falloff forms. The k∞ Arrhenius
    # lives on the kinetics row; k0 and broadening params live in
    # ``kinetics_falloff``.
    lindemann = "lindemann"
    troe = "troe"
    sri = "sri"
    # Standalone pressure-dependent fits — parameters in
    # ``kinetics_plog`` / ``kinetics_chebyshev`` with no master-equation
    # solve required (for literature fits).
    plog = "plog"
    chebyshev = "chebyshev"


class KineticsDirection(str, Enum):
    """Direction a reaction-level kinetics fit describes.

    ``forward`` / ``reverse`` are relative to the orientation its reaction
    entry was written in, so a forward and a reverse fit of one entry are
    distinct records. A ``NULL`` column means the producer did not specify.
    """

    forward = "forward"
    reverse = "reverse"


class RateOrientationBasis(str, Enum):
    """What a read's statement of the sides a rate consumes and produces rests on.

    ``entry_as_written`` / ``entry_reversed``: the record's direction is forward / reverse of its reaction entry.
    ``symmetric``: the entry's two sides are the same species entries. ``not_recorded``: the record states no
    direction, or its entry has no participant.
    """

    entry_as_written = "entry_as_written"
    entry_reversed = "entry_reversed"
    symmetric = "symmetric"
    not_recorded = "not_recorded"


class SideRelation(str, Enum):
    """How two pairs of reaction sides relate."""

    same = "same"
    opposite = "opposite"
    symmetric = "symmetric"
    unrelated = "unrelated"


class EntryOrientation(str, Enum):
    """How a reaction entry is written relative to the two sides a query named.

    ``as_queried``: its reactants are the query's reactants. ``opposite``: its reactants are the query's
    products. ``symmetric``: its two sides are the same species entries, so both hold. ``same_species_different_entries``: its two sides
    are the same species but different species entries (Z-but-2-ene to E-but-2-ene), so a query that names species
    cannot say which way round it is written; a query that names species entries by ref is oriented
    as ``as_queried`` or ``opposite``.
    """

    as_queried = "as_queried"
    opposite = "opposite"
    symmetric = "symmetric"
    same_species_different_entries = "same_species_different_entries"


class ReactionOrientationQuery(str, Enum):
    """Which reaction entries a search with both sides named returns, by how they are written."""

    as_queried = "as_queried"
    opposite = "opposite"
    any = "any"


class KineticsRepresentationRole(str, Enum):
    """What a kinetics record is within the determination it belongs to.

    ``complete``: a fitted representation of the whole determination, usable
    as a total-rate candidate on its own (a multi-Arrhenius or PLOG parent is
    one complete representation however many child rows it has).
    ``additive_component``: one term of a determination that is the sum of
    several records; on its own it is not a total-rate candidate.
    NULL (with no determination) means the record never said: a record
    deposited before determinations existed, or without one.
    """

    complete = "complete"
    additive_component = "additive_component"


class KineticsDeterminationTargetKind(str, Enum):
    """The rate a kinetics determination is declared to describe.

    ``whole_reaction``: the coefficient of the reaction entry as a whole.
    ``resolved_channel``: one named pathway, identified by a validated
    transition state entry or by a network channel locator.
    """

    whole_reaction = "whole_reaction"
    resolved_channel = "resolved_channel"


class StructureDeterminationTargetKind(str, Enum):
    """What a structure determination is a claim about (API energy ordering).

    ``geometry``: one recorded geometry, with no claim that it is a basin or a
    saddle. ``conformer_basin``: the basin one conformer observation is assigned
    to. ``saddle_point``: one transition state entry's saddle geometry. A basin
    belongs to a species entry and a saddle to a transition state entry
    (``ck_structure_determination_target_matches_owner``).
    """

    geometry = "geometry"
    conformer_basin = "conformer_basin"
    saddle_point = "saddle_point"


class StructureDeterminationQuantity(str, Enum):
    """The energy a determination supplies. NULL on the row: an evidence-only determination.

    ``electronic_energy``: an electronic total at the evaluated geometry.
    ``zero_kelvin_energy``: a supplied E0 whose zero-point and correction
    convention the determination states. Neither is ever derived from the other.
    """

    electronic_energy = "electronic_energy"
    zero_kelvin_energy = "zero_kelvin_energy"


class StructureSourceRole(str, Enum):
    """The role one pinned calculation plays in a determination.

    One calculation can fill several roles; each is its own source row.
    """

    energy = "energy"
    geometry_optimization = "geometry_optimization"
    curvature = "curvature"
    correction = "correction"
    connectivity = "connectivity"
    alternative_characterization = "alternative_characterization"


class StatmechModelScopeKind(str, Enum):
    """What a declared statistical model covers: one atom, one basin, an explicit ensemble, or a TS surface."""

    atom = "atom"
    basin = "basin"
    explicit_equilibrium_ensemble = "explicit_equilibrium_ensemble"
    ts_determination = "ts_determination"


class StatmechModelSourceRole(str, Enum):
    """The part of a declared model that a source supports."""

    geometry = "geometry"
    curvature = "curvature"
    absolute_energy = "absolute_energy"
    relative_energy = "relative_energy"
    electronic_levels = "electronic_levels"
    torsional_surface = "torsional_surface"
    scale_factor = "scale_factor"
    parameters = "parameters"


class StructureFindingKind(str, Enum):
    """What a scoped structure-evidence finding records."""

    identity_incompatibility = "identity_incompatibility"
    state_incompatibility = "state_incompatibility"
    path_incompatibility = "path_incompatibility"
    role_invalidation = "role_invalidation"
    contradictory_characterization = "contradictory_characterization"
    adjudication = "adjudication"


class StructureFindingScope(str, Enum):
    """The kind of subject a finding is about: the matching subject column is the one that is set."""

    geometry = "geometry"
    calculation = "calculation"
    determination = "determination"


class StructureFindingVerdict(str, Enum):
    """What the author concludes about the claim the finding names."""

    invalidates = "invalidates"
    does_not_invalidate = "does_not_invalidate"
    unresolved = "unresolved"


class StructureFindingAuthority(str, Enum):
    """Who stands behind a finding: the depositor's own assertion, or an authorized adjudication."""

    producer_assertion = "producer_assertion"
    authorized_adjudication = "authorized_adjudication"


class KineticsDegeneracyConvention(str, Enum):
    """Whether a stored reaction-path degeneracy is already in the rate."""

    already_applied = "already_applied"
    not_applied = "not_applied"
    unknown = "unknown"


class TunnelingModel(str, Enum):
    """Tunneling correction applied to a rate coefficient.

    Machine tokens, per the project enum policy (replaces the former
    free-text ``kinetics.tunneling_model`` column). ``other`` is the
    escape hatch for anything not yet in this set.
    """

    none = "none"
    wigner = "wigner"
    eckart = "eckart"
    sct = "sct"
    other = "other"


class SpinTreatment(str, Enum):
    """The SCF reference the method is built on.

    ``restricted``: RHF/RKS. ``unrestricted``: UHF/UKS. ``restricted_open``: ROHF/ROKS. The correlated method's
    variant on that reference belongs to the method name: Molpro RHF-UCCSD(T) and RHF-RCCSD(T) on an open shell are
    both ``restricted_open``. ``unknown``: stated as unknown, or a reference that is none of the three (the CASSCF
    reference of MRCI or CASPT2); leave the field out when it is not stated. Part of the level-of-theory identity.
    """

    restricted = "restricted"
    unrestricted = "unrestricted"
    restricted_open = "restricted_open"
    unknown = "unknown"


class CompositeAssembly(str, Enum):
    # How a ``composite`` calculation's energy was produced.
    #
    # ``program_run``: one program run printed the final number (a named method:
    # CBS-QB3, G4, W1U, ...). ``assembled``: the energy is arithmetic over other
    # deposited calculations (a user-built scheme).
    #
    # A comment, not a docstring: mirrored by ``tckdb_schemas.enums`` (see
    # ``CalculationType``).
    program_run = "program_run"
    assembled = "assembled"


class CompositeLogOutcome(str, Enum):
    """What comparing a composite calculation's deposited energy with an attached log concluded.

    Recorded once per ``(calculation, output-log digest)`` when the log is
    uploaded (``calc_composite_log_check``), so a read can say whether a program
    run's number was confirmed without parsing a log again. The members are the
    outcomes of :func:`app.services.composite_energy_reconciliation.reconcile_composite_energy`.
    """

    confirmed = "confirmed"
    mismatch = "mismatch"
    method_mismatch = "method_mismatch"
    available = "available"
    unverifiable = "unverifiable"
    absent = "absent"


class CompositeEnergyVerificationState(str, Enum):
    """How far a composite energy has been checked, as a read reports it.

    Derived at read time and never stored; a read-only vocabulary with no
    database type. ``recomputed`` and ``recompute_mismatch`` apply to an
    ``assembled`` composite (arithmetic over stored inputs), ``log_reconciled`` and
    ``program_reported`` to a ``program_run`` one; ``unverifiable`` to either.
    """

    recomputed = "recomputed"
    recompute_mismatch = "recompute_mismatch"
    log_reconciled = "log_reconciled"
    program_reported = "program_reported"
    unverifiable = "unverifiable"


class CompositeTermLinearity(str, Enum):
    """Whether a scheme term is a fixed linear combination of its inputs' energies.

    Read-only vocabulary derived from a term's operation and formula; no database type.
    ``linear``: ``base``, ``value`` and ``difference`` terms and the two-point extrapolations,
    whose per-input coefficients are reported. ``nonlinear``: ``exponential_three_point``,
    whose limit is a ratio of the energies, so it has no fixed coefficients and none are
    invented. ``not_applicable``: an ``empirical`` term, which is not computed from inputs.
    """

    linear = "linear"
    nonlinear = "nonlinear"
    not_applicable = "not_applicable"


class LegacyCompositeShape(str, Enum):
    """A record shape from before the ``composite`` calculation type existed.

    Annotated on reads, never repaired: the derived levels of such a record are
    exactly what they were, so a depositor's data is not silently re-read as
    something it did not claim to be.

    ``composite_role_on_non_composite_calculation``: a calculation of another type
    is linked under the role ``composite``.
    ``named_method_level_on_non_composite_calculation``: an ``opt`` or ``sp`` ran at
    the level of a catalogued named composite method (CBS-QB3, G4, ...).
    """

    composite_role_on_non_composite_calculation = "composite_role_on_non_composite_calculation"
    named_method_level_on_non_composite_calculation = "named_method_level_on_non_composite_calculation"


class CoreTreatment(str, Enum):
    """Which electrons a post-SCF method correlates.

    ``frozen_core``: the chemical core is held uncorrelated. ``all_electron``:
    every electron is correlated. CCSD(T)/cc-pCVTZ frozen-core and all-electron
    are different levels (their difference is the core-valence term of a
    focal-point scheme). Part of the level identity only when stated: a level
    that does not say stays ``NULL`` and keeps the hash it always had.

    ``window``: a partial treatment (a Gaussian ``Window=(m,n)`` orbital range,
    an ORCA ``FC_EWIN`` energy window). It is one value on purpose: the
    specific window has no agreed form across codes and stays on the
    calculation's ``core.frozen`` parameter rows, so two different windows are
    one level of theory.
    """

    frozen_core = "frozen_core"
    all_electron = "all_electron"
    window = "window"


class RelativisticHamiltonian(str, Enum):
    """Scalar-relativistic Hamiltonian a level of theory was run with.

    One vocabulary with the parsed parameter ``relativistic.hamiltonian``
    (``app/services/parameter_closed_values.py``). ``none`` is a stated
    non-relativistic run and is a different level from not stating it.
    Sources: ORCA 6.1 manual Table 2.54 (DKH2/DKH, ZORA, IORA, X2C);
    Gaussian 09 ``Integral`` (DKH/DKH2, DKH0, DKHSO, RESC, NoDKH).
    Part of the level identity only when stated.
    """

    none = "none"
    dkh0 = "dkh0"
    dkh2 = "dkh2"
    dkhso = "dkhso"
    resc = "resc"
    x2c = "x2c"
    zora = "zora"
    iora = "iora"


class PnoTruncation(str, Enum):
    """The DLPNO truncation preset a level of theory was run with.

    Source: ORCA 6.1 manual, DLPNO "Basic Usage": the ``LoosePNO``,
    ``NormalPNO`` and ``TightPNO`` keywords are the recommended way to control
    accuracy. A hand-set numeric threshold is not representable here and stays
    a parameter row. Part of the level identity only when stated.
    """

    loose = "loose"
    normal = "normal"
    tight = "tight"


class RiApproximation(str, Enum):
    """The resolution-of-the-identity approximation of the SCF step.

    One vocabulary with the parsed parameter ``ri.approximation``. ``none`` is
    a stated no-RI run. RI inside a method name (``RI-MP2``) is the method's own
    and is not stated here. Part of the level identity only when stated.
    """

    none = "none"
    rij = "rij"
    rijcosx = "rijcosx"
    rijk = "rijk"
    rijonx = "rijonx"


class CompositeSchemeKind(str, Enum):
    """What sort of recipe a ``composite_scheme`` is.

    ``named_method``: a fixed program recipe addressed by its name (CBS-QB3,
    G4, W1U, ...); the recipe is the method's own, held in the curated
    catalogue, and its terms are descriptive. ``extrapolation``: one
    extrapolation formula over single points at chosen cardinal numbers.
    ``additive``: a base energy plus difference terms (a focal-point scheme).
    The last two are user-declared; no row of either kind is created before
    the phase that accepts them.
    """

    named_method = "named_method"
    extrapolation = "extrapolation"
    additive = "additive"


class CompositeTermOperation(str, Enum):
    """What a ``composite_scheme_term`` does to the running energy.

    ``base``: the starting energy. ``extrapolation``: a basis-set limit from
    several cardinal numbers. ``difference``: a high-minus-low correction.
    ``value``: one single-point energy taken as it is. ``empirical``: a
    recipe's fitted term (a higher-level correction, a spin or empirical
    correction) that the program has already included.
    """

    base = "base"
    extrapolation = "extrapolation"
    difference = "difference"
    value = "value"
    empirical = "empirical"


class EnergyComponentKind(str, Enum):
    """Which part of an electronic energy a value is.

    Named generically because it is shared: a scheme term says which
    component of an input energy it consumes, and a single-point energy
    component says which component it stores. ``total`` is the whole
    electronic energy; ``reference`` the reference-determinant (SCF / HF)
    part; ``correlation`` the correlation part; ``triples`` the perturbative
    triples part; ``dboc`` the diagonal Born-Oppenheimer correction;
    ``scalar_relativistic`` the scalar-relativistic correction;
    ``correlation_excluding_triples`` the correlation energy *without* the
    perturbative triples (the CCSD part), a quantity a scheme term can read but a
    single point never stores: it is derived from the stored ``correlation`` and
    ``triples`` under the row's own convention (``tckdb_schemas.composite_total``). The wire enum
    in ``tckdb_schemas.enums`` carries this exact text, so the OpenAPI schema
    for the two is one schema, not two.
    """

    total = "total"
    reference = "reference"
    correlation = "correlation"
    triples = "triples"
    dboc = "dboc"
    scalar_relativistic = "scalar_relativistic"
    correlation_excluding_triples = "correlation_excluding_triples"


class CompositeExtrapolationFormula(str, Enum):
    """The basis-set extrapolation formula of an extrapolation term.

    Formula, exponent and cardinal numbers are identity: anything that
    changes the number for fixed component energies is part of what the
    level of theory is.
    """

    inverse_power = "inverse_power"
    inverse_power_shifted_half = "inverse_power_shifted_half"
    karton_martin_scf = "karton_martin_scf"
    exponential_three_point = "exponential_three_point"
    exponential_sqrt = "exponential_sqrt"


class CompositeInputSlot(str, Enum):
    """The role of one input to a ``composite_scheme_term``.

    ``value``: the single input of a base or value term. ``high`` / ``low``:
    the two sides of a difference. ``cardinal``: one of the points of an
    extrapolation, told apart by its cardinal number.
    """

    value = "value"
    high = "high"
    low = "low"
    cardinal = "cardinal"


class CompositeBindingSource(str, Enum):
    """Why a level of theory is bound to a composite scheme.

    ``named_method_catalogue``: the level's method is a catalogued named
    composite method, bound by TCKDB. ``declared``: a depositor declared the
    scheme (a later phase).
    """

    named_method_catalogue = "named_method_catalogue"
    declared = "declared"


class PressureContext(str, Enum):
    """What a rate coefficient means with respect to pressure.

    ``high_p_limit``: the high-pressure-limit rate k∞.
    ``apparent_at_pressure``: an apparent rate at a specific pressure
        (requires ``kinetics.pressure_bar``).
    ``pressure_dependent``: a record whose full P-dependence lives in an
        associated model (a network solve, or a falloff/PLOG table).
    NULL (unset) means the pressure context was not specified.
    """

    high_p_limit = "high_p_limit"
    apparent_at_pressure = "apparent_at_pressure"
    pressure_dependent = "pressure_dependent"


class KineticsUncertaintyKind(str, Enum):
    """Interpretation of a kinetics scalar uncertainty.

    ``multiplicative``: factor f, where the true value lies in
    ``[value/f, value*f]`` (must be >= 1). The convention for Arrhenius A.

    ``additive``: same units as the value; symmetric ±delta. Rare for A
    but supported for completeness.
    """

    additive = "additive"
    multiplicative = "multiplicative"


class KineticsCalculationRole(str, Enum):
    reactant_energy = "reactant_energy"
    product_energy = "product_energy"
    ts_energy = "ts_energy"
    freq = "freq"
    irc = "irc"
    master_equation = "master_equation"
    fit_source = "fit_source"
    reaction_path_scan = "reaction_path_scan"
    reaction_path_point = "reaction_path_point"


class NetworkSpeciesRole(str, Enum):
    well = "well"
    reactant = "reactant"
    product = "product"
    bath_gas = "bath_gas"


class LiteratureKind(str, Enum):
    article = "article"
    book = "book"
    thesis = "thesis"
    report = "report"
    dataset = "dataset"
    webpage = "webpage"


class LiteratureTitleSource(str, Enum):
    """Where a ``literature.title`` came from.

    ``NULL`` on the column means "not recorded"; it is never a third value to infer from.
    """

    resolved_metadata = "resolved_metadata"  # fetched from the DOI/ISBN registry
    depositor_supplied = "depositor_supplied"  # typed by the depositor


class AppUserRole(str, Enum):
    user = "user"
    curator = "curator"
    admin = "admin"


class StereoKind(str, Enum):
    unspecified = "unspecified"
    achiral = "achiral"
    enantiomer = "enantiomer"
    diastereomer = "diastereomer"
    ez_isomer = "ez_isomer"


class StereoResolution(str, Enum):
    """How completely a species entry's stereo descriptor is pinned down.

    Derived from ``species_entry.stereo_descriptor`` and never uploaded:
    ``resolved`` when no element is ``?``, ``unresolved`` when every element
    is, ``partial`` otherwise. An entry with no stereo element at all
    (``stereo_descriptor IS NULL``) carries no resolution.
    """

    resolved = "resolved"
    partial = "partial"
    unresolved = "unresolved"


class SpeciesEntryStateKind(str, Enum):
    ground = "ground"
    excited = "excited"


class NetworkStateKind(str, Enum):
    well = "well"
    bimolecular = "bimolecular"
    termolecular = "termolecular"


class NetworkSolveKind(str, Enum):
    """Where a network's phenomenological k(T,P) came from.

    ``network_solve`` is the provenance envelope for one coherent set of
    k(T,P): it carries the T/P range they are valid over and the literature /
    software / workflow-tool triple they are attributed to. This axis says
    what stands behind that attribution. Without it the database can only hold
    rates whose master-equation inputs it also holds, which excludes every
    rate ever read out of a paper's supplementary table.

    ``computed``
        The master equation was solved here and its inputs were deposited
        with it: an energy for every network state, a barrier for every
        saddle-point path, and a collisional energy-transfer model. The rates
        can be re-derived, the fit can be checked, and the network can be
        re-solved at other conditions. This is the preferred form.

    ``reported``
        The rates were transcribed from a publication, which is credited via
        the required ``literature_id``. The master-equation inputs are not in
        this database — usually because the paper never published them — so
        none of the three things above is possible. The numbers are as
        trustworthy as their source; what is missing is the derivation.
    """

    computed = "computed"
    reported = "reported"


class NetworkEnergyTransferScope(str, Enum):
    """What a collisional energy-transfer declaration was specified *over*.

    ⟨ΔE⟩down is physically a property of a (well, collider) pair, but master-
    equation inputs do not always resolve it that far. Arkane, RMG and MESS
    runs routinely declare one single-exponential-down model for the whole
    network. Recording which of the two happened is the difference between
    N independently determined values and one value copied N times; without
    this axis the database cannot tell them apart.

    ``per_well``
        The declaration names one network state and one collider species, and
        applies only to that pair. This is the preferred, more informative
        form: it is what the physics is a property of.

    ``network_wide``
        A single declaration the producer applied to every collisionally
        stabilised well and to the bath gas as a whole. It names no state and
        no collider *by declaration* — not by omission — and the well-resolved
        values it stands in for were never determined.
    """

    per_well = "per_well"
    network_wide = "network_wide"


class NetworkChannelKind(str, Enum):
    """Macroscopic type of a network channel, derived from the states it joins.

    A channel is directed (source to sink). Its kind follows from the kinds of its two states, with
    termolecular treated exactly like bimolecular. A deposit may omit ``kind``; if it supplies one
    it is checked against this rule, and a disagreement is refused as ``network_channel_kind_mismatch``.

    ``isomerization``
        well to well.

    ``association``
        bimolecular or termolecular to well.

    ``dissociation``
        well to bimolecular or termolecular.

    ``exchange``
        bimolecular or termolecular to bimolecular or termolecular, including stereo
        isomerisation of a fragment set.

    The kind comes from the two endpoints whatever the channel's mechanism: a well-skipping channel
    that ends at a well is ``association`` or ``dissociation``, not ``exchange``.
    """
    isomerization = "isomerization"
    association = "association"
    dissociation = "dissociation"
    exchange = "exchange"


class NetworkChannelMechanism(str, Enum):
    """How a phenomenological channel is mechanistically attributed.

    Orthogonal to :class:`NetworkChannelKind`, which classifies the channel's
    *macroscopic* reaction type (association, isomerization, ...). This axis
    says what scientific evidence stands behind the channel.

    ``elementary``
        The channel is one elementary step, or several parallel elementary
        steps, each named on ``network_channel_microreaction``. Every
        saddle-point path carries a barrier.

    ``well_skipping``
        A chemically-activated / well-skipping channel: the reactants form an
        energized intermediate that reacts onward before collisional
        stabilization, so the phenomenological k(T,P) is produced by the
        master equation and there is no single elementary step or saddle point
        to attribute it to. Its backing is the network topology plus the ME
        solve, and it therefore carries **zero**
        ``network_channel_microreaction`` rows *by declaration*, never by
        omission.

    There is deliberately no ``unknown``/``other`` member. An escape hatch here
    would be indistinguishable from "the producer did not supply the paths",
    which is exactly the silent gap this discriminator exists to close.
    """

    elementary = "elementary"
    well_skipping = "well_skipping"


class NetworkKineticsModelKind(str, Enum):
    chebyshev = "chebyshev"
    plog = "plog"
    tabulated = "tabulated"


class NetworkRepresentationRole(str, Enum):
    """What a network kinetics fit is within its determination.

    ``complete``: a whole representation of the determination, a total-rate candidate on its
    own (a PLOG parent is one however many rows it has). ``additive_component``: one term of a
    determination that is a sum of fits. ``overlapping_contribution``: contains part of what
    another fit of the channel contains, so the two are never summed. NULL (with no
    determination) means the record never said; it is not a fourth role.
    """

    complete = "complete"
    additive_component = "additive_component"
    overlapping_contribution = "overlapping_contribution"


class NetworkMasterEquationResolution(str, Enum):
    """What the master equation of a solve was resolved in.

    ``energy``: a one-dimensional master equation in the total energy E. ``energy_angular_momentum``: a
    two-dimensional one in E and the total angular momentum J.
    """

    energy = "energy"
    energy_angular_momentum = "energy_angular_momentum"


class NetworkSolveMethod(str, Enum):
    """How the master equation of a solve was reduced to phenomenological rate coefficients.

    ``other`` is a method outside this list; the solve's note then says which.
    """

    modified_strong_collision = "modified_strong_collision"
    reservoir_state = "reservoir_state"
    chemically_significant_eigenvalues = "chemically_significant_eigenvalues"
    simulation_least_squares = "simulation_least_squares"
    other = "other"


# How the rate of one elementary path was obtained. rrkm and variational_tst are the treatments of a path of a
# network solve; vrc_tst, variational_tst_scan and capture, with phase_space_theory and inverse_laplace_transform,
# are the treatments of a rate with no saddle point. inverse_laplace_transform cites the high-pressure-limit rate it
# starts from.
class RateTreatment(str, Enum):
    rrkm = "rrkm"
    variational_tst = "variational_tst"
    phase_space_theory = "phase_space_theory"
    inverse_laplace_transform = "inverse_laplace_transform"
    vrc_tst = "vrc_tst"
    variational_tst_scan = "variational_tst_scan"
    capture = "capture"


#: The treatments of a rate with no saddle point.
BARRIERLESS_RATE_TREATMENTS: frozenset[RateTreatment] = frozenset(
    {
        RateTreatment.vrc_tst,
        RateTreatment.variational_tst_scan,
        RateTreatment.phase_space_theory,
        RateTreatment.capture,
        RateTreatment.inverse_laplace_transform,
    }
)


# What a file stored on a barrierless kinetics record is. mess_input and vrc_flux back a VRC-TST rate; the other kinds
# are optional attachments that never change what backs it.
class KineticsArtifactKind(str, Enum):
    mess_input = "mess_input"
    vrc_flux = "vrc_flux"
    vrc_sampling_template = "vrc_sampling_template"
    vrc_tst_input = "vrc_tst_input"
    vrc_dividing_surfaces = "vrc_dividing_surfaces"
    vrc_structure_input = "vrc_structure_input"
    vrc_raw_flux = "vrc_raw_flux"
    mess_output = "mess_output"


# The resolution of the number of states of a phase-space-theory rate (MESS ``TSTLevel``: EJ, E, T, J=0).
class PstTstLevel(str, Enum):
    ej = "ej"
    e = "e"
    t = "t"
    j0 = "j0"


# Where the potential prefactor of a phase-space-theory rate came from.
class PstPrefactorSource(str, Enum):
    computed = "computed"
    literature = "literature"
    estimated = "estimated"


# The capture model of a capture rate: langevin needs the polarizability; su_chesnavich and
# average_dipole_orientation need the polarizability and the dipole moment.
class CaptureModel(str, Enum):
    langevin = "langevin"
    su_chesnavich = "su_chesnavich"
    average_dipole_orientation = "average_dipole_orientation"


class NetworkSolveCalculationRole(str, Enum):
    well_energy = "well_energy"
    barrier_energy = "barrier_energy"
    well_freq = "well_freq"
    barrier_freq = "barrier_freq"
    master_equation_run = "master_equation_run"
    fit_source = "fit_source"


# ---------------------------------------------------------------------------
# Scientific conventions
#
# A stored energy is meaningless without the zero it is measured from and the
# corrections folded into it. Free text made these unverifiable (and the repo's
# own producers had already drifted apart), so both axes are machine tokens.
# ``other`` is the single escape hatch and always requires the row's
# ``convention_note`` free-text column to say what was actually done.
# ---------------------------------------------------------------------------


class EnergyZeroConvention(str, Enum):
    # Where the zero of an energy scale sits.
    #
    # A PDep network reports well and barrier energies on *some* scale; without
    # the convention the numbers are unusable, so uploads must state it rather
    # than let the reader guess.
    #
    # - ``lowest_state``: zero at the lowest-energy state of the network.
    # - ``entrance_channel``: zero at the declared entrance (reactant) channel.
    # - ``separated_reactants``: zero at the infinitely separated reactants of
    #   the elementary step in question (not necessarily a network state).
    # - ``absolute``: values are absolute (unshifted) electronic energies.
    # - ``other``: anything else; requires ``convention_note``.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored
    # between ``app.db.models.common`` and ``tckdb_schemas.enums``, and the
    # two JSON schemas merge into one published component only while they are
    # byte-identical (see ``MoleculeKind``). The typed tunneling
    # evidence lives in the wire package, so this enum is reachable from both
    # sides of the OpenAPI document. Kept in lockstep by
    # ``tests/schemas/test_tckdb_schemas_enum_drift.py``.

    lowest_state = "lowest_state"
    entrance_channel = "entrance_channel"
    separated_reactants = "separated_reactants"
    absolute = "absolute"
    other = "other"


class EnergyCorrectionConvention(str, Enum):
    # Which corrections are already folded into a reported energy.
    #
    # Distinct from ``EnergyZeroConvention``: the zero says where the scale
    # starts, this says what has already been added on top of the bare
    # electronic energy.
    #
    # - ``electronic_only``: bare electronic energy, no ZPE, no thermal term.
    # - ``electronic_plus_zpe``: E_elec + ZPE (i.e. an E0).
    # - ``atom_and_bond_corrected``: E0 plus atom/bond additivity corrections.
    # - ``thermal_enthalpy_298k``: enthalpy at 298.15 K.
    # - ``other``: anything else; requires ``convention_note``.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored
    # between ``app.db.models.common`` and ``tckdb_schemas.enums``, and the
    # two JSON schemas merge into one published component only while they are
    # byte-identical (see ``MoleculeKind``). The typed tunneling
    # evidence lives in the wire package, so this enum is reachable from both
    # sides of the OpenAPI document. Kept in lockstep by
    # ``tests/schemas/test_tckdb_schemas_enum_drift.py``.

    electronic_only = "electronic_only"
    electronic_plus_zpe = "electronic_plus_zpe"
    atom_and_bond_corrected = "atom_and_bond_corrected"
    thermal_enthalpy_298k = "thermal_enthalpy_298k"
    other = "other"


class KineticsEnsemblePolicy(str, Enum):
    # How multiple structures of one subject were combined into a partition
    # function used for a rate coefficient.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored as
    # ``tckdb_schemas.enums.KineticsEnsemblePolicy``, and the two JSON schemas
    # merge into one component only while they are byte-identical (see
    # ``MoleculeKind``). Kept in lockstep by
    # ``tests/schemas/test_tckdb_schemas_enum_drift.py``.

    single_structure = "single_structure"
    lowest_energy_conformer = "lowest_energy_conformer"
    boltzmann_weighted_conformers = "boltzmann_weighted_conformers"
    multi_structural_torsional = "multi_structural_torsional"
    other = "other"


class KineticsStandardStateConvention(str, Enum):
    # The standard state the rate's partition functions are referenced to.
    # A comment, not a docstring, for the reason given on
    # ``KineticsEnsemblePolicy``.

    ideal_gas_1_bar = "ideal_gas_1_bar"
    ideal_gas_1_atm = "ideal_gas_1_atm"
    concentration_1_mol_cm3 = "concentration_1_mol_cm3"
    concentration_1_mol_l = "concentration_1_mol_l"
    other = "other"


class KineticsDegeneracyInterpretation(str, Enum):
    # How reaction-path degeneracy/symmetry was handled for this subject.
    #
    # Distinct from ``KineticsDegeneracyConvention``, which records whether
    # the *stored scalar* already includes degeneracy. This records how the
    # subject's own partition function treated symmetry. A comment, not a
    # docstring, for the reason given on ``KineticsEnsemblePolicy``.

    external_symmetry_number = "external_symmetry_number"
    reaction_path_degeneracy = "reaction_path_degeneracy"
    symmetry_number_and_path_degeneracy = "symmetry_number_and_path_degeneracy"
    no_symmetry_treatment = "no_symmetry_treatment"
    other = "other"


class TransportCalculationRole(str, Enum):
    full_transport = "full_transport"
    dipole = "dipole"
    polarizability = "polarizability"
    supporting_geometry = "supporting_geometry"


# ---------------------------------------------------------------------------
# Energy corrections & frequency scale factors
# ---------------------------------------------------------------------------


class EnergyCorrectionSchemeKind(str, Enum):
    atom_energy = "atom_energy"
    atom_hf = "atom_hf"
    atom_thermal = "atom_thermal"
    soc = "soc"
    bac_petersson = "bac_petersson"
    bac_melius = "bac_melius"
    isodesmic = "isodesmic"
    other = "other"


class AtomParamApplication(str, Enum):
    """How a scheme's ``atom_params`` values enter the corrected energy.

    Declared per scheme, because every atom parameter of one scheme is
    applied the same way. ``NULL`` on a scheme means the producer did not
    say; it is never inferred from ``kind``.

    * ``subtracted`` -- the per-element value is multiplied by the atom
      count and subtracted from the energy. Arkane's ``atom_energy`` tables
      are applied like this (the level's own atomic energies are removed so
      energies are referenced to a level-independent basis), and so are its
      ``atom_thermal`` tables.
    * ``added`` -- the per-element value is multiplied by the atom count
      and added. Arkane's ``atom_hf`` tables are applied like this. Arkane
      applies ``+ count * (atom_hf - atom_thermal)`` per atom, so
      ``atom_hf`` is ``added`` and ``atom_thermal`` is ``subtracted``.
    """

    subtracted = "subtracted"
    added = "added"


class MeliusBacComponentKind(str, Enum):
    """Melius-type BAC parameter sub-types (reference layer)."""

    atom_corr = "atom_corr"
    bond_corr_length = "bond_corr_length"
    bond_corr_neighbor = "bond_corr_neighbor"
    mol_corr = "mol_corr"


class FrequencyScaleKind(str, Enum):
    fundamental = "fundamental"
    zpe = "zpe"
    enthalpy = "enthalpy"
    entropy = "entropy"
    heat_capacity = "heat_capacity"


class AppliedCorrectionComponentKind(str, Enum):
    """Broad categories of what correction contribution was applied."""

    atom = "atom"
    bond = "bond"
    molecular = "molecular"
    zpe_scale = "zpe_scale"
    soc = "soc"
    other = "other"


class EnergyCorrectionApplicationRole(str, Enum):
    """Semantic role of an applied energy correction result."""

    zpe = "zpe"
    thermal_correction_energy = "thermal_correction_energy"
    thermal_correction_enthalpy = "thermal_correction_enthalpy"
    thermal_correction_gibbs = "thermal_correction_gibbs"
    entropy_contribution = "entropy_contribution"
    bac_total = "bac_total"
    aec_total = "aec_total"
    soc_total = "soc_total"
    atomization_reference_adjustment = "atomization_reference_adjustment"
    composite_delta = "composite_delta"
    custom = "custom"


class GroupAdditivityComponentKind(str, Enum):
    """Broad category of one group-additivity contribution.

    Benson-style group additivity estimates a property as the sum of
    per-group contributions plus a set of corrections. ``group`` is a
    Benson group-value contribution (e.g. ``C/C/H3``); the remaining
    members are the standard correction families applied on top of the
    bare group sum. ``other`` is an escape hatch for scheme-specific
    corrections not covered here.
    """

    group = "group"
    ring_correction = "ring_correction"
    gauche_correction = "gauche_correction"
    cis_correction = "cis_correction"
    symmetry_correction = "symmetry_correction"
    other = "other"


class CoordinateUnit(str, Enum):
    angstrom = "angstrom"
    degree = "degree"


class PathCoordinateUnit(str, Enum):
    """Unit of the coordinate along a reaction path (path search or IRC).

    - ``angstrom`` / ``bohr``: Cartesian arc length.
    - ``amu_half_bohr`` / ``amu_half_angstrom``: mass-weighted arc length
      (amu^1/2 times bohr or angstrom), as Gaussian reports an IRC.
    - ``fraction``: arc length normalised to 0 at the first point and 1 at
      the last.
    - ``step``: a step or image counter with no physical dimension.
    """

    angstrom = "angstrom"
    bohr = "bohr"
    amu_half_bohr = "amu_half_bohr"
    amu_half_angstrom = "amu_half_angstrom"
    fraction = "fraction"
    step = "step"


class EnergyUnit(str, Enum):
    hartree = "hartree"
    kj_mol = "kj_mol"
    kcal_mol = "kcal_mol"


class PressureUnit(str, Enum):
    bar = "bar"
    atm = "atm"


class TemperatureUnit(str, Enum):
    kelvin = "kelvin"


class UploadJobStatus(str, Enum):
    queued = "queued"
    processing = "processing"
    complete = "complete"
    failed = "failed"


class UploadJobKind(str, Enum):
    computed_reaction = "computed_reaction"
    conformer = "conformer"
    reaction = "reaction"
    kinetics = "kinetics"
    network = "network"
    network_pdep = "network_pdep"
    thermo = "thermo"
    transition_state = "transition_state"
    transport = "transport"


# ---------------------------------------------------------------------------
# Submission moderation
# ---------------------------------------------------------------------------


class SubmissionStatus(str, Enum):
    """Lifecycle state of a user submission in the moderation system."""

    pending = "pending"
    precheck_passed = "precheck_passed"
    auto_flagged = "auto_flagged"
    approved = "approved"
    rejected = "rejected"
    superseded = "superseded"
    # System-set terminal state for an upload event whose ingestion failed
    # (e.g. an async job that exhausted retries, or a synchronous upload that
    # raised during persistence). Distinct from ``rejected``, which is a
    # curator decision and carries reviewer/reason invariants. ``failed`` is
    # never curator-approvable and never public.
    failed = "failed"


class SubmissionActorKind(str, Enum):
    """Category of actor recorded on an audit event.

    Human curator/admin actions must remain distinguishable from automated
    (llm/system) actions — only ``curator`` and ``admin`` events count as
    human approval.
    """

    user = "user"
    curator = "curator"
    admin = "admin"
    llm = "llm"
    system = "system"


class SubmissionAuditEventKind(str, Enum):
    """Kind of moderation/lifecycle event appended to the audit log."""

    submission_created = "submission_created"
    ingestion_succeeded = "ingestion_succeeded"
    ingestion_failed = "ingestion_failed"
    llm_precheck_passed = "llm_precheck_passed"
    llm_precheck_flagged = "llm_precheck_flagged"
    llm_precheck_recorded = "llm_precheck_recorded"
    curator_approved = "curator_approved"
    curator_rejected = "curator_rejected"
    correction_window_opened = "correction_window_opened"
    correction_uploaded = "correction_uploaded"
    submission_superseded = "submission_superseded"
    status_changed = "status_changed"
    public_visibility_changed = "public_visibility_changed"
    observation_identity_attached = "observation_identity_attached"


class RightsBasisKind(str, Enum):
    """On what footing a submission's records may be licensed for release.

    Recorded on ``submission_rights_attestation`` — curation *of a deposit*,
    keyed to the submission and never to a scientific row. The kind says who
    is standing behind the license, which is the question a reader of a
    released dataset is entitled to ask.

    ``depositor_agreement``  the depositor said so at deposit time (the
                             ``rights`` fragment of the upload). Always
                             attested by the submission's creator.
    ``operator_own_data``    the deploying operator owns the deposit outright
                             and licenses it as their own work.
    ``historical_review``    a curator reviewed a deposit that predates
                             rights capture and records the basis after the
                             fact, with an actor, rather than by a default.
    ``source_terms``         the records were taken from a source whose own
                             terms permit the release; ``source_terms`` on
                             the row must then quote or cite those terms.
    """

    depositor_agreement = "depositor_agreement"
    operator_own_data = "operator_own_data"
    historical_review = "historical_review"
    source_terms = "source_terms"


class SubmissionSourceKind(str, Enum):
    """How the submission entered the system."""

    api = "api"
    web = "web"
    bulk_import = "bulk_import"
    system = "system"
    migration = "migration"


class SubmissionKind(str, Enum):
    """Family/category of a submission (thermo, reaction, network, …).

    This is the submission-layer classification of the contribution itself
    — it is *not* provenance-tool identity; see ``workflow_tool`` /
    ``workflow_tool_release`` for that.

    Most values overlap with :class:`UploadJobKind` so the same token may be
    persisted in both places. The overlap is not total: ``computed_species``
    and ``statmech`` are direct-upload kinds that have no async-job counterpart
    (they are not enqueueable via ``/jobs/*``), and ``other`` covers
    submissions that do not map onto any upload pipeline. Adding a value here
    that is also an async kind should keep the two enums aligned.
    """

    computed_reaction = "computed_reaction"
    computed_species = "computed_species"
    conformer = "conformer"
    reaction = "reaction"
    kinetics = "kinetics"
    network = "network"
    network_pdep = "network_pdep"
    statmech = "statmech"
    thermo = "thermo"
    transition_state = "transition_state"
    transport = "transport"
    other = "other"


class SubmissionPrecheckLabel(str, Enum):
    """Result label for an automated LLM/system precheck pass."""

    passed = "passed"
    flagged = "flagged"


class SubmissionRecordType(str, Enum):
    """Domain tables a submission may create records in.

    Kept as a controlled vocabulary so ``submission_record_link`` stays
    lightweight — it is a traceability index, not a substitute for real FKs
    inside the domain model. The same vocabulary is reused by
    ``record_review`` so the two tables share one shape.
    """

    species = "species"
    species_entry = "species_entry"
    conformer_group = "conformer_group"
    conformer_observation = "conformer_observation"
    reaction = "reaction"
    reaction_entry = "reaction_entry"
    transition_state = "transition_state"
    transition_state_entry = "transition_state_entry"
    calculation = "calculation"
    statmech = "statmech"
    thermo = "thermo"
    kinetics = "kinetics"
    transport = "transport"
    network = "network"
    network_solve = "network_solve"
    applied_energy_correction = "applied_energy_correction"
    # Uploaded evidence file attached to a calculation. Linked to a submission
    # for traceability (role="artifact") but never carries a record_review row:
    # artifacts are contribution evidence, not reviewable scientific results.
    artifact = "artifact"
    # An experimental molecular-property observation (e.g. an
    # imported ThermoML/CCCBDB Cp(T) point). Reviewable like other results
    # (may carry a ``record_review`` / ``record_machine_review`` row) but
    # deliberately NOT in ``SELECTABLE_RECORD_TYPES`` -- observations are
    # raw evidence a release cites through the science it supports (e.g. a
    # future thermo cross-check), not a record a release selects on its own
    # terms -- and NOT in ``ck_scientific_record_supersession_supported_type``
    # -- correcting an observation is re-import/re-attachment (see
    # ``attach_observation_identity``, C3), not a supersession edge.
    molecular_property_observation = "molecular_property_observation"


class RecordReviewStatus(str, Enum):
    """Consumer-facing trust/review state of one scientific record.

    Distinct from :class:`SubmissionStatus` (lifecycle of a contribution
    event). One ``record_review`` row per ``(record_type, record_id)``
    holds the current state.
    """

    not_reviewed = "not_reviewed"
    under_review = "under_review"
    approved = "approved"
    rejected = "rejected"
    deprecated = "deprecated"


class RecordReviewEventKind(str, Enum):
    """Kind of append-only event recorded on a ``record_review`` row.

    ``created`` marks the first appearance of a review row (its initial
    status); ``status_change`` records a subsequent transition between two
    :class:`RecordReviewStatus` values; ``basis_change`` records a stored
    :class:`EvidenceBasis` replaced by a different one, with both values in
    ``details_json`` and no status on either side; ``checked`` records a
    curator marking the record checked, with no status on either side.
    """

    created = "created"
    status_change = "status_change"
    basis_change = "basis_change"
    checked = "checked"


class ApprovalSampleRule(str, Enum):
    """Which review rule a submission approval was held to: every record, or the flagged ones and a fixed sample."""

    full_review = "full_review"
    flagged_and_sample = "flagged_and_sample"


class ApprovalSampleReason(str, Enum):
    """Why one record had to be checked before a submission approval."""

    full_review = "full_review"
    flagged = "flagged"
    sampled = "sampled"


class EvidenceBasis(str, Enum):
    """How far deposited calculations back one product record.

    Derived by the server from the record's calculation links and stored on
    its ``record_review`` row. Declared weakest first.

    ``none``
        No qualifying calculation is cited.
    ``partial_calculations``
        Some calculations are cited, but a required role is not met.
    ``calculations``
        Every required role is met; at least one counted calculation has no
        output log.
    ``calculations_with_outputs``
        Every required role is met and every counted calculation has an
        output log.
    """

    none = "none"
    partial_calculations = "partial_calculations"
    calculations = "calculations"
    calculations_with_outputs = "calculations_with_outputs"


class EvidenceGap(str, Enum):
    """A field a product record leaves unstated that approval needs.

    Derived by the server from the record's stored columns and stored on its
    ``record_review`` row beside the evidence basis. A record with a gap is not
    approved until the field is stated.

    ``thermo_target_not_stated``
        A thermo record states no thermodynamic target.
    ``thermo_enthalpy_reference_not_stated``
        A thermo record carries enthalpy values and states no enthalpy reference.
    ``kinetics_barrierless_*``
        A kinetics record with no saddle point leaves out an item its method needs: the MESS input or the flux file
        (``vrc_tst``), the sampling level, the correction level or the correction factor (``vrc_tst``), the path
        (``variational_tst_scan``: the per-point calculations or the coordinate they are along), the model parameters
        (``phase_space_theory``, ``capture``), or the high-pressure-limit rate it starts from
        (``inverse_laplace_transform``): not cited, or cited and not backed.
    """

    thermo_target_not_stated = "thermo_target_not_stated"
    thermo_enthalpy_reference_not_stated = "thermo_enthalpy_reference_not_stated"
    kinetics_barrierless_mess_input_missing = "kinetics_barrierless_mess_input_missing"
    kinetics_barrierless_flux_file_missing = "kinetics_barrierless_flux_file_missing"
    kinetics_barrierless_sampling_level_not_stated = "kinetics_barrierless_sampling_level_not_stated"
    kinetics_barrierless_correction_level_not_stated = "kinetics_barrierless_correction_level_not_stated"
    kinetics_barrierless_correction_factor_not_stated = "kinetics_barrierless_correction_factor_not_stated"
    kinetics_barrierless_path_points_not_linked = "kinetics_barrierless_path_points_not_linked"
    kinetics_barrierless_path_coordinate_not_stated = "kinetics_barrierless_path_coordinate_not_stated"
    kinetics_barrierless_model_parameters_not_stated = "kinetics_barrierless_model_parameters_not_stated"
    kinetics_barrierless_high_pressure_rate_not_cited = "kinetics_barrierless_high_pressure_rate_not_cited"
    kinetics_barrierless_high_pressure_rate_not_backed = "kinetics_barrierless_high_pressure_rate_not_backed"


class ScientificCheckOutcome(str, Enum):
    """What a single-record scientific check concluded, stored on the ``record_machine_review`` row it wrote.

    ``passed``
        The check judged the record and found nothing.
    ``finding``
        The check judged the record and found a disagreement.
    ``not_judged``
        The record is outside what the check judges; this is never agreement.
    ``not_run``
        The check could not run. ``check_code`` names why.
    """

    passed = "passed"
    finding = "finding"
    not_judged = "not_judged"
    not_run = "not_run"


class ReviewQueueOrder(str, Enum):
    """How the review queue orders its subjects."""

    default = "default"
    flagged_first = "flagged_first"


class ReproducibilityGrade(str, Enum):
    """Highest reproducibility claim supported by one assessment snapshot.

    This vocabulary is independent of record-review state and deterministic
    trust badges.  The values form an increasing evidence ladder, but the
    persisted assessment also records its passed, missing, and warning checks
    so consumers do not have to infer evidence from the grade alone.
    """

    insufficient = "insufficient"
    described = "described"
    auditable = "auditable"
    rerunnable = "rerunnable"


class ReproducibilityAssessorKind(str, Enum):
    """Who produced a reproducibility assessment snapshot."""

    system = "system"
    curator = "curator"


class MachineReviewStatus(str, Enum):
    """DB-layer mirror of the advisory machine-review status vocabulary.

    The authoritative vocabulary lives in the service layer as
    :class:`app.services.machine_review.schemas.MachineReviewStatus`. DB
    models must not import service-layer Pydantic schemas (see
    ``.claude/rules/schema-rules.md``), so the token set is mirrored here for
    the persisted *denormalised snapshot* column on
    ``machine_review_curator_task``. The two are kept in lock-step by a
    drift-guard test; this enum is display/ranking metadata only and is never
    authoritative for anything the human-review or evidence layers own.
    """

    not_run = "not_run"
    machine_screened_pass = "machine_screened_pass"
    machine_screened_warning = "machine_screened_warning"
    machine_screened_needs_attention = "machine_screened_needs_attention"
    machine_review_failed = "machine_review_failed"


class MachineReviewSeverity(str, Enum):
    """DB-layer mirror of the machine-review finding severity vocabulary.

    Mirrors :class:`app.services.machine_review.schemas.MachineReviewSeverity`
    for the persisted ``highest_severity`` snapshot column. Kept in lock-step
    with the service-layer twin by a drift-guard test. See
    :class:`MachineReviewStatus` for why the token set is duplicated rather
    than imported.
    """

    info = "info"
    warning = "warning"
    critical = "critical"


class MachineReviewCuratorTaskState(str, Enum):
    """Human triage state over an exact, mapped machine-review finding.

    This is the *fourth* review axis and is intentionally distinct from
    :class:`MachineReviewStatus` (advisory machine output),
    :class:`RecordReviewStatus` (authoritative human review), and
    :class:`SubmissionStatus` (submission lifecycle / moderation). A curator
    task tracks *whether a human has handled a machine finding* — it never
    approves, rejects, certifies, or otherwise mutates a record.

    The first three are **open** states (work outstanding); the last three
    are **terminal/resolved** states (see :meth:`is_terminal`).
    """

    untriaged = "untriaged"
    needs_curator_review = "needs_curator_review"
    in_curator_review = "in_curator_review"
    resolved_no_action = "resolved_no_action"
    resolved_human_reviewed = "resolved_human_reviewed"
    dismissed_machine_finding = "dismissed_machine_finding"

    @classmethod
    def terminal_states(cls) -> "frozenset[MachineReviewCuratorTaskState]":
        """The resolved/terminal states (a human has handled the finding)."""
        return frozenset(
            {
                cls.resolved_no_action,
                cls.resolved_human_reviewed,
                cls.dismissed_machine_finding,
            }
        )

    @property
    def is_terminal(self) -> bool:
        return self in self.terminal_states()


class MachineReviewCuratorTaskStateGroup(str, Enum):
    """Query-side grouping of :class:`MachineReviewCuratorTaskState`.

    Not a column and never stored: ``open`` is every non-terminal state and
    ``terminal`` every terminal one, derived from
    :meth:`MachineReviewCuratorTaskState.terminal_states` so the two cannot
    drift apart.
    """

    open = "open"
    terminal = "terminal"

    def states(self) -> "frozenset[MachineReviewCuratorTaskState]":
        terminal = MachineReviewCuratorTaskState.terminal_states()
        if self is MachineReviewCuratorTaskStateGroup.terminal:
            return terminal
        return frozenset(s for s in MachineReviewCuratorTaskState if s not in terminal)


class MachineReviewProviderKey(str, Enum):
    """Which reviewer backend a machine-review job asks."""

    fake = "fake"
    local = "local"
    cloud = "cloud"
    claude_code = "claude_code"
    codex = "codex"


class MachineReviewAvailability(str, Enum):
    """Whether one reviewer backend may be asked for a review right now; the UI words come from this code.

    Query-side only: never a column.
    """

    ok = "ok"
    mode_off = "mode_off"
    machine_review_disabled = "machine_review_disabled"
    curator_requests_disabled = "curator_requests_disabled"
    not_allowed_for_user = "not_allowed_for_user"
    provider_not_configured = "provider_not_configured"
    remote_runner_unavailable = "remote_runner_unavailable"


class MachineReviewExecutor(str, Enum):
    """Which kind of worker may claim a machine-review job."""

    in_process = "in_process"
    remote_runner = "remote_runner"


class MachineReviewJobStatus(str, Enum):
    """Lifecycle of a machine-review job; never mixed into the review's own status."""

    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"

    @classmethod
    def open_states(cls) -> "frozenset[MachineReviewJobStatus]":
        """States in which a job still occupies its submission's single slot."""
        return frozenset({cls.queued, cls.running})


class MachineReviewJobFailure(str, Enum):
    """Why a machine-review job did not produce a review; the UI words come from this code."""

    provider_unavailable = "provider_unavailable"
    provider_timeout = "provider_timeout"
    budget_exhausted = "budget_exhausted"
    invalid_output = "invalid_output"
    quota_exhausted = "quota_exhausted"
    auth_failed = "auth_failed"
    worker_lost = "worker_lost"
    config_error = "config_error"
    internal_error = "internal_error"
    machine_review_disabled = "machine_review_disabled"


class MachineReviewJobEventKind(str, Enum):
    """Kinds of progress entry a machine-review job appends."""

    claimed = "claimed"
    context_built = "context_built"
    model_turn = "model_turn"
    tool_call = "tool_call"
    tool_result = "tool_result"
    retry = "retry"
    final_output = "final_output"
    parse_failed = "parse_failed"
    finished = "finished"


class MachineReviewCategory(str, Enum):
    """DB-layer mirror of the machine-review finding category vocabulary.

    The authoritative vocabulary lives in the service layer as
    :class:`app.services.machine_review.schemas.MachineReviewCategory`; DB models
    must not import it, so the tokens are mirrored here for
    ``machine_review_lesson.category``. A drift-guard test keeps the two equal.
    """

    provenance = "provenance"
    units = "units"
    geometry = "geometry"
    kinetics = "kinetics"
    thermo = "thermo"
    statmech = "statmech"
    transport = "transport"
    transition_state_validation = "transition_state_validation"
    calculation_parameters = "calculation_parameters"
    consistency = "consistency"
    schema_gap = "schema_gap"


class MachineReviewLessonStatus(str, Enum):
    """Whether a curator-written lesson may reach the machine reviewer; only ``verified`` may."""

    proposed = "proposed"
    verified = "verified"
    retired = "retired"


class MachineReviewLessonSignal(str, Enum):
    """What the curator did that the lesson records."""

    curator_dismissed_finding = "curator_dismissed_finding"
    curator_flagged_missed_issue = "curator_flagged_missed_issue"
    curator_confirmed_finding = "curator_confirmed_finding"


class CuratorTaskInclude(str, Enum):
    """Optional expansions of a curator-task list item (query-side only)."""

    findings = "findings"


class CuratorTaskFindingMatch(str, Enum):
    """How the finding behind a curator task was recovered (response-side only).

    * ``source_audit_event`` -- the fingerprint matched inside the one event the
      task records as its source.
    * ``submission_audit_events`` -- the task records no source event (or its
      event does not hold the finding); the fingerprint matched in other
      machine-review events of the same submission.
    * ``not_found`` -- no stored review of the submission produces this
      fingerprint.
    """

    source_audit_event = "source_audit_event"
    submission_audit_events = "submission_audit_events"
    not_found = "not_found"


# ---------------------------------------------------------------------------
# Curated product / dataset-release semantics
# ---------------------------------------------------------------------------


class ReadProfile(str, Enum):
    """Which contract a scientific read (or a dataset manifest) answers under.

    ``exploratory`` is the **default** on every read surface. That is
    deliberate: on a pre-curation corpus a
    curated default returns an empty result set and reads as a broken
    database. The miscitation risk is mitigated instead by *always* echoing
    the resolved profile (see :class:`ProfileRecommendation`), never by
    silently narrowing what a caller sees.

    ``exploratory``  every visible candidate, with its review/trust state.
                     TCKDB makes **no recommendation** about which candidate
                     is right; the caller is looking at the archive.
    ``curated``      the ``approved`` review floor decides which **records** a
                     list, search, browse, select or export returns (approved
                     only). A detail page serves any record that is not
                     ``rejected`` or ``deprecated``, with its review badge,
                     and the linked evidence of a returned record is shown
                     with its badge too; only ``rejected`` and ``deprecated``
                     evidence is withheld, and a request cannot lift that.
                     The badge is carried
                     where the response carries ``review_status_by_ref``; a
                     legacy ``/api/v1/*`` single-record read carries only the
                     served record's own status, in the
                     ``X-TCKDB-Review-Status`` header.
                     Records are **not** annotated with the release selection
                     that names them — no such per-record annotation exists —
                     so the accompanying
                     :class:`ProfileRecommendation` is ``approved_floor_only``
                     on the general read surface. An attributed selection is
                     served by ``/api/v1/scientific/releases/*``, which is
                     where the endorsement actually lives.

    Values are machine tokens so clients branch on them; the human-readable
    explanation belongs in documentation, never in the token.
    """

    exploratory = "exploratory"
    curated = "curated"


class ProfileRecommendation(str, Enum):
    """Whether the records in a response carry a TCKDB recommendation.

    Echoed alongside :class:`ReadProfile` so a consumer never has to infer
    the epistemic status of a payload from the profile token alone. The three
    values are deliberately distinct claims, and none of them is derivable
    from :class:`ReadProfile` alone.

    ``none``                    the records are candidates. TCKDB is not
                                telling you which one to use.
    ``approved_floor_only``     the ``approved`` review floor was applied to
                                the records a list, search, browse, select or
                                export returned, and **nothing more is
                                claimed**. Those records were accepted by a
                                human reviewer, which is not the same as TCKDB
                                recommending them over their siblings, and no
                                attributed ``release_selection`` stands behind
                                them. A detail page and the linked evidence of
                                a returned record may be unreviewed: they
                                carry their review badge, and the approval
                                above does not apply to them. ``rejected`` and
                                ``deprecated`` records are withheld.
    ``tckdb_curated_release``   these records *are* the ones an attributed,
                                append-only ``release_selection`` names, in a
                                published release. Only the
                                ``/scientific/releases/*`` endpoints emit
                                this, because only they serve records that
                                were resolved *through* a selection.
    """

    none = "none"
    approved_floor_only = "approved_floor_only"
    tckdb_curated_release = "tckdb_curated_release"


class DatasetReleaseStatus(str, Enum):
    """Lifecycle of a citable dataset release.

    ``draft``      being assembled; selections may still be appended and no
                   manifest has been made immutable. Not served under the curated
                   profile and not citable.
    ``published``  the manifest is immutable and checksummed. The release is
                   citable and its bytes are reproducible.
    ``withdrawn``  the release was published and later retracted. The row and
                   its manifest are **kept** (a citation must never dangle);
                   the status tells a consumer not to rely on it.
    """

    draft = "draft"
    published = "published"
    withdrawn = "withdrawn"


class ReleaseSelectionAction(str, Enum):
    """What one append-only ``release_selection`` row asserts.

    Selections are never edited. Changing a curator's mind means appending a
    new row that points at the row it replaces, exactly as
    :class:`app.db.models.scientific_record_supersession.ScientificRecordSupersession`
    does for accepted science.

    ``select``     first attributed selection of a candidate record.
    ``supersede``  replaces an earlier selection with a different candidate.
    ``withdraw``   retires an earlier selection with no replacement (the
                   release then makes no recommendation for that subject).
    """

    select = "select"
    supersede = "supersede"
    withdraw = "withdraw"


class ReleaseArtifactKind(str, Enum):
    """Role of one checksummed file inside a dataset-release manifest.

    A release deliberately ships the selection *and* everything needed to
    disagree with it — the candidates that were not selected and the review
    history behind them. Shipping only ``selected_records`` would reproduce
    the very problem the curated profile exists to solve.
    """

    selected_records = "selected_records"
    candidate_records = "candidate_records"
    review_history = "review_history"
    selection_ledger = "selection_ledger"


class SpeciesNameKind(str, Enum):
    """What sort of name a ``species_name`` row holds."""

    common = "common"
    systematic = "systematic"
    abbreviation = "abbreviation"


class SpeciesNameSourceKind(str, Enum):
    """How a ``species_name`` row came to exist: entered by a curator or loaded from a reviewed offline file."""

    curated = "curated"
    offline_import = "offline_import"


class CatalogueMethodKind(str, Enum):
    """What a ``method_catalogue`` entry names: an electronic-structure method or a dispersion correction."""

    method = "method"
    dispersion_correction = "dispersion_correction"


class BasisSetRole(str, Enum):
    """What a ``basis_set_catalogue`` entry is used for."""

    orbital = "orbital"
    auxiliary_correlation = "auxiliary_correlation"  # RI fitting set for the correlation treatment (/C)
    auxiliary_coulomb = "auxiliary_coulomb"  # RI fitting set for Coulomb or Coulomb-plus-exchange (/J, /JK)
    cabs = "cabs"  # complementary auxiliary basis of an F12 method


class CatalogueReferenceRole(str, Enum):
    """Why a catalogue entry cites an article."""

    original = "original"  # defines the method or basis set
    component = "component"  # defines a part the method or basis set is built from
    implementation = "implementation"  # the program the method is defined by


class RecordSourceTaskState(str, Enum):
    """Whether a curator has handled a withdrawn source of an approved record."""

    open = "open"
    resolved = "resolved"


class RecordSourceTaskOutcome(str, Enum):
    """A curator's verdict on a record whose required source was withdrawn.

    ``stands``: the record is sound despite the source, so the source no longer withdraws it and nothing resting on it
    is withdrawn through it. ``affected``: the source hits the record, which stays withdrawn.
    """

    stands = "stands"
    affected = "affected"


class AccountRequestStatus(str, Enum):
    """Where a request for an account stands."""

    pending = "pending"
    approved = "approved"
    declined = "declined"


class ContributorGroupStatus(str, Enum):
    """Whether a contributor group takes members: ``merged`` forwards to another group, ``retired`` is closed."""

    active = "active"
    merged = "merged"
    retired = "retired"


class AccountRequestGroupOutcome(str, Enum):
    """How a request's group choice was settled when it was approved."""

    requested_existing = "requested_existing"
    proposed_accepted = "proposed_accepted"
    proposed_merged = "proposed_merged"
    proposed_declined = "proposed_declined"


class GroupMembershipEnd(str, Enum):
    """Why a group membership ended."""

    removed = "removed"
    group_merged = "group_merged"


class SelectionOrderingAuthorKind(str, Enum):
    """Who authored a stored selection ordering: the instance (a seeded default) or a user."""

    instance = "instance"
    user = "user"
