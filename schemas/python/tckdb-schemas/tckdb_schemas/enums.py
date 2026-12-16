"""Wire-contract enum mirror for TCKDB upload payloads.

These enums mirror the backend DB enums in ``app.db.models.common``.
The package boundary forbids importing the backend, so the wire enums
live here as an independent module. A backend drift test
(``backend/tests/schemas/test_tckdb_schemas_enum_drift.py``) keeps the
``.value`` sets in lockstep with the backend; do not edit one side
without updating the other.

Only upload-facing enums are mirrored. Moderation, auth, submission,
upload-job, and read-only enums stay backend-side.
"""

from __future__ import annotations

from enum import Enum


class MoleculeKind(str, Enum):
    # What sort of thing a reaction participant is.
    #
    # ``molecule`` is an atom-resolved structure with a SMILES, which is nearly
    # everything. ``pseudo`` is a lumped or phenomenological construct whose
    # composition and charge are not atom-resolved facts, so the conservation
    # laws are not applied to a reaction containing one.
    #
    # ``electron`` is neither. A free electron has no SMILES and no atoms, but
    # it is not *unknown* the way a pseudo-species is — it is exactly known:
    # zero atoms, charge -1. It exists so that associative detachment
    # (``OH- + H -> H2O + e-``), dissociative attachment, photoionization and
    # photodetachment can be deposited as the balanced reactions they are.
    # Declaring one therefore does **not** exempt a reaction from elemental
    # balance or charge conservation; it contributes 0 to every element count
    # and -1 to the charge sum, and both checks stay live. How to declare one
    # is documented on ``SpeciesIdentityPayload``, which is where a depositor
    # will be reading.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored by
    # the backend's ``app.db.models.common.MoleculeKind``, and the two JSON
    # schemas merge into one ``MoleculeKind`` component only while they are
    # byte-identical. A docstring on one side alone renames the published
    # component.

    molecule = "molecule"
    pseudo = "pseudo"
    electron = "electron"


class OutputLogAbsence(str, Enum):
    # Why a calculation has no ``output_log`` artifact, when the depositor says so.
    #
    # ``not_produced``: the program wrote no native output log (for example a run at a verbosity that writes
    # none). That is a different statement from "a log exists but was not attached", which is the absence of
    # any statement. A provenance statement only: it changes no trust tier, check, gate or selection.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored by
    # the backend's ``app.db.models.common.OutputLogAbsence``, and the two JSON schemas merge into one component only while
    # they are byte-identical.

    not_produced = "not_produced"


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
    # reason as ``MoleculeKind`` above: the backend mirrors this enum and
    # the two JSON schemas merge into one published component only while
    # they are byte-identical.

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

    analytic = "analytic"
    finite_difference_gradient = "finite_difference_gradient"
    finite_difference_energy = "finite_difference_energy"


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


class CalculationType(str, Enum):
    # A comment, not a docstring: mirrored by the backend's
    # ``app.db.models.common.CalculationType`` (see ``MoleculeKind``).
    #
    # ``composite`` is one composite energy at a scheme-bound level
    # of theory, deposited with a ``composite_result`` block.
    opt = "opt"
    freq = "freq"
    sp = "sp"
    irc = "irc"
    scan = "scan"
    path_search = "path_search"
    conf = "conf"
    composite = "composite"


class CompositeAssembly(str, Enum):
    # How a ``composite`` calculation's energy was produced.
    # ``program_run``: one program run printed the final number (a named method).
    # ``assembled``: arithmetic over other deposited calculations (a
    # user-built scheme). A comment, not a
    # docstring, for the reason given on ``CalculationType``.
    program_run = "program_run"
    assembled = "assembled"


class CompositeSchemeKind(str, Enum):
    # What sort of recipe a composite scheme is. A producer sends
    # ``extrapolation`` or ``additive``; ``named_method`` is the server's own
    # kind for a catalogued program recipe (CBS-QB3, G4, ...) and is refused on
    # the wire. A comment, not a docstring, for the reason given on
    # ``CalculationType``.
    named_method = "named_method"
    extrapolation = "extrapolation"
    additive = "additive"


class CompositeTermOperation(str, Enum):
    # What a scheme term does. ``base`` / ``value``: one input taken
    # as it is; ``extrapolation``: a basis-set limit from several cardinal
    # numbers; ``difference``: high minus low; ``empirical``: a fitted term of a
    # named method, which a producer cannot define (there is nothing to
    # recompute it from).
    base = "base"
    extrapolation = "extrapolation"
    difference = "difference"
    value = "value"
    empirical = "empirical"


class CompositeExtrapolationFormula(str, Enum):
    # The extrapolation formula of an extrapolation term. The
    # arithmetic is in ``tckdb_schemas.composite_formulas``.
    inverse_power = "inverse_power"
    inverse_power_shifted_half = "inverse_power_shifted_half"
    karton_martin_scf = "karton_martin_scf"
    exponential_three_point = "exponential_three_point"
    # ORCA's SCF form ``E_SCF(X) = E_CBS + A exp(-alpha sqrt(X))``; the term's
    # ``exponent`` carries alpha.
    exponential_sqrt = "exponential_sqrt"


class CompositeInputSlot(str, Enum):
    # The role of one input of a scheme term. ``value``: the single
    # input of a base or value term; ``high`` / ``low``: the two sides of a
    # difference; ``cardinal``: one point of an extrapolation, told apart by
    # its cardinal number.
    value = "value"
    high = "high"
    low = "low"
    cardinal = "cardinal"


class PathSearchMethod(str, Enum):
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
    optimized_from = "optimized_from"
    freq_on = "freq_on"
    single_point_on = "single_point_on"
    arkane_source = "arkane_source"
    irc_start = "irc_start"
    irc_followup = "irc_followup"
    scan_parent = "scan_parent"
    # ``composite_input``: parent is an ``sp`` (or an ``opt``
    # whose final energy is the single-point value) that an assembled
    # ``composite`` calculation consumed; child is that composite. Written by
    # the server from ``composite_result.inputs``; never declared in
    # ``depends_on``.
    composite_input = "composite_input"


class IRCDirection(str, Enum):
    forward = "forward"
    reverse = "reverse"
    both = "both"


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


class HessianSource(str, Enum):
    """Where a stored Cartesian Hessian matrix was obtained from."""

    parsed_fchk = "parsed_fchk"
    parsed_hess = "parsed_hess"
    parsed_log = "parsed_log"
    parsed_log_archive = "parsed_log_archive"
    uploaded = "uploaded"
    derived = "derived"


class SCFStabilityStatus(str, Enum):
    stable = "stable"
    unstable = "unstable"
    stabilized = "stabilized"
    inconclusive = "inconclusive"


class ThermoCalculationRole(str, Enum):
    opt = "opt"
    freq = "freq"
    sp = "sp"
    composite = "composite"
    imported = "imported"


class TransportCalculationRole(str, Enum):
    full_transport = "full_transport"
    dipole = "dipole"
    polarizability = "polarizability"
    supporting_geometry = "supporting_geometry"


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
    multi_arrhenius = "multi_arrhenius"
    multi_plog = "multi_plog"
    lindemann = "lindemann"
    troe = "troe"
    sri = "sri"
    plog = "plog"
    chebyshev = "chebyshev"


class KineticsDirection(str, Enum):
    """Direction a reaction-level kinetics fit describes."""

    forward = "forward"
    reverse = "reverse"


class KineticsRepresentationRole(str, Enum):
    """What a kinetics record is within its determination (kinetics selection)."""

    complete = "complete"
    additive_component = "additive_component"


class StructureDeterminationTargetKind(str, Enum):
    """What a structure determination is a claim about (API energy ordering)."""

    geometry = "geometry"
    conformer_basin = "conformer_basin"
    saddle_point = "saddle_point"


class StructureDeterminationQuantity(str, Enum):
    """The energy a structure determination supplies."""

    electronic_energy = "electronic_energy"
    zero_kelvin_energy = "zero_kelvin_energy"


class StructureSourceRole(str, Enum):
    """The role one pinned calculation plays in a structure determination."""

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


class KineticsDeterminationTargetKind(str, Enum):
    """The rate a kinetics determination is declared to describe."""

    whole_reaction = "whole_reaction"
    resolved_channel = "resolved_channel"


class KineticsDegeneracyConvention(str, Enum):
    """Whether a stored reaction-path degeneracy is already in the rate."""

    already_applied = "already_applied"
    not_applied = "not_applied"
    unknown = "unknown"


class TunnelingModel(str, Enum):
    """Tunneling correction applied to a rate coefficient."""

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


class PressureContext(str, Enum):
    """What a rate coefficient means w.r.t. pressure.

    ``high_p_limit`` = k∞; ``apparent_at_pressure`` requires a
    ``pressure_bar``; ``pressure_dependent`` defers to an associated model.
    """

    high_p_limit = "high_p_limit"
    apparent_at_pressure = "apparent_at_pressure"
    pressure_dependent = "pressure_dependent"


class KineticsUncertaintyKind(str, Enum):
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


# What a file stored on a barrierless kinetics record is.
# mess_input and vrc_flux back a VRC-TST rate; the other kinds are optional attachments that never change what backs it.
class KineticsArtifactKind(str, Enum):
    mess_input = "mess_input"
    vrc_flux = "vrc_flux"
    vrc_sampling_template = "vrc_sampling_template"
    vrc_tst_input = "vrc_tst_input"
    vrc_dividing_surfaces = "vrc_dividing_surfaces"
    vrc_structure_input = "vrc_structure_input"
    vrc_raw_flux = "vrc_raw_flux"
    mess_output = "mess_output"


# The resolution of the number of states of a phase-space-theory rate (MESS ``TSTLevel``: ``EJ``, ``E``, ``T``, ``J=0``).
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


class LiteratureKind(str, Enum):
    article = "article"
    book = "book"
    thesis = "thesis"
    report = "report"
    dataset = "dataset"
    webpage = "webpage"


class StereoKind(str, Enum):
    unspecified = "unspecified"
    achiral = "achiral"
    enantiomer = "enantiomer"
    diastereomer = "diastereomer"
    ez_isomer = "ez_isomer"


class SpeciesEntryStateKind(str, Enum):
    ground = "ground"
    excited = "excited"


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


class NetworkSolveCalculationRole(str, Enum):
    well_energy = "well_energy"
    barrier_energy = "barrier_energy"
    well_freq = "well_freq"
    barrier_freq = "barrier_freq"
    master_equation_run = "master_equation_run"
    fit_source = "fit_source"


class NetworkKineticsModelKind(str, Enum):
    chebyshev = "chebyshev"
    plog = "plog"
    tabulated = "tabulated"


class NetworkRepresentationRole(str, Enum):
    """What a network kinetics fit is within its determination."""

    complete = "complete"
    additive_component = "additive_component"
    overlapping_contribution = "overlapping_contribution"


class NetworkMasterEquationResolution(str, Enum):
    """What the master equation of a solve was resolved in: the energy E, or E and the angular momentum J."""

    energy = "energy"
    energy_angular_momentum = "energy_angular_momentum"


class NetworkSolveMethod(str, Enum):
    """How the master equation of a solve was reduced to rate coefficients; ``other`` needs the solve's note."""

    modified_strong_collision = "modified_strong_collision"
    reservoir_state = "reservoir_state"
    chemically_significant_eigenvalues = "chemically_significant_eigenvalues"
    simulation_least_squares = "simulation_least_squares"
    other = "other"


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
    atom = "atom"
    bond = "bond"
    molecular = "molecular"
    zpe_scale = "zpe_scale"
    soc = "soc"
    other = "other"


class EnergyCorrectionApplicationRole(str, Enum):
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


class CoordinateUnit(str, Enum):
    angstrom = "angstrom"
    degree = "degree"


class PathCoordinateUnit(str, Enum):
    # Unit of the coordinate along a reaction path (path search or IRC).
    # ``angstrom`` / ``bohr``: Cartesian arc length. ``amu_half_bohr`` /
    # ``amu_half_angstrom``: mass-weighted arc length (amu^1/2 times bohr or
    # angstrom), as Gaussian reports an IRC. ``fraction``: arc length
    # normalised to 0 at the first point and 1 at the last. ``step``: a step
    # or image counter with no physical dimension.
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


class TemperatureUnit(str, Enum):
    kelvin = "kelvin"


class PressureUnit(str, Enum):
    bar = "bar"
    atm = "atm"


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


class ReactionRole(str, Enum):
    reactant = "reactant"
    product = "product"


class AtomMapSource(str, Enum):
    """How a reaction atom map was obtained.

    ``declared``
        The depositor stated the correspondence.
    ``inferred``
        An algorithm produced it. It is recorded and read back as inferred,
        never as though a human asserted it.

    There is no default member. A map that cannot say how it was obtained is
    not a map this database accepts.
    """

    declared = "declared"
    inferred = "inferred"


class KineticsEnsemblePolicy(str, Enum):
    # How multiple structures of one subject were combined into a partition
    # function used for a rate coefficient.
    #
    # Deliberately a comment rather than a docstring: this enum is mirrored by
    # the backend's ``app.db.models.common.KineticsEnsemblePolicy``, and the
    # two JSON schemas merge into one component only while they are
    # byte-identical (see ``MoleculeKind``).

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


__all__ = (
    "ActivationEnergyUnits",
    "AppliedCorrectionComponentKind",
    "ArrheniusAUnits",
    "ArtifactKind",
    "BARRIERLESS_RATE_TREATMENTS",
    "AtomMapSource",
    "AtomParamApplication",
    "CalculationDependencyRole",
    "CalculationGeometryRole",
    "CalculationType",
    "CaptureModel",
    "CompositeAssembly",
    "CompositeExtrapolationFormula",
    "CompositeInputSlot",
    "CompositeSchemeKind",
    "CompositeTermOperation",
    "ConstraintKind",
    "CoordinateUnit",
    "PathCoordinateUnit",
    "CoreTreatment",
    "PnoTruncation",
    "PstPrefactorSource",
    "PstTstLevel",
    "RateTreatment",
    "RelativisticHamiltonian",
    "RiApproximation",
    "EnergyComponentKind",
    "EnergyCorrectionApplicationRole",
    "EnergyCorrectionConvention",
    "EnergyCorrectionSchemeKind",
    "EnergyUnit",
    "EnergyZeroConvention",
    "FrequencyScaleKind",
    "HessianMethod",
    "IRCDirection",
    "ImaginaryModeDisposition",
    "KineticsArtifactKind",
    "KineticsCalculationRole",
    "KineticsDegeneracyConvention",
    "KineticsDegeneracyInterpretation",
    "KineticsDirection",
    "KineticsEnsemblePolicy",
    "KineticsModelKind",
    "KineticsStandardStateConvention",
    "KineticsUncertaintyKind",
    "LiteratureKind",
    "MeliusBacComponentKind",
    "MoleculeKind",
    "NetworkChannelKind",
    "NetworkKineticsModelKind",
    "OutputLogAbsence",
    "NetworkMasterEquationResolution",
    "NetworkRepresentationRole",
    "NetworkSolveCalculationRole",
    "NetworkSolveMethod",
    "PathSearchMethod",
    "PressureUnit",
    "ReactionRole",
    "RigidRotorKind",
    "SCFStabilityStatus",
    "ScientificOriginKind",
    "PhaseKind",
    "SpeciesEntryStateKind",
    "StatmechCalculationRole",
    "StatmechTreatmentKind",
    "StationaryPointKind",
    "StereoKind",
    "StatmechModelScopeKind",
    "StatmechModelSourceRole",
    "StructureDeterminationQuantity",
    "StructureDeterminationTargetKind",
    "StructureSourceRole",
    "TemperatureUnit",
    "ThermoCalculationRole",
    "TorsionTreatmentKind",
    "TransportCalculationRole",
)
