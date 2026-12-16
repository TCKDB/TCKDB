"""Reconcile user-provided upload fields against available evidence.

Compares what the user claimed (e.g. ``species_entry_kind=minimum``)
against what the uploaded data shows (e.g. ``freq_result.n_imag=1``,
method keywords, multiplicity) and produces non-blocking warnings
for contradictions.

No database dependencies — pure functions only.
"""

from __future__ import annotations

from collections.abc import Sequence

from tckdb_schemas.bundle_source_rules import is_constrained_primary
from tckdb_schemas.deposit_warning_messages import EXCITED_STATE_METHODS
from tckdb_schemas.electronic_state import canonical_term_symbol, is_valid_term_symbol
from tckdb_schemas.stationary_point import (
    TS_IMAGINARY_FREQUENCY_MIN_CM1,
    W_N_IMAG_CONTRADICTS_MINIMUM,
    W_N_IMAG_HIGHER_ORDER_SADDLE,
    W_N_IMAG_SUGGESTS_TS,
    W_TS_EXTRA_IMAGINARY_MODE_ABOVE_TAU,
    W_TS_EXTRA_IMAGINARY_MODES_BELOW_TAU,
    W_TS_EXTRA_IMAGINARY_MODES_NOT_ASSESSABLE,
    W_TS_IMAG_FREQ_TOO_SMALL,
    StationaryPointFinding,
    evaluate_species_entry_frequency,
    tau_provenance_findings,
    warning_findings,
)

from app.api.error_contract import CodedValueError
from app.chemistry.atomic_ground_terms import (
    declared_term_multiplicity,
    ground_term_for,
    parse_atomic_term,
)
from app.chemistry.species import has_structure
from app.db.models.common import SpeciesEntryStateKind, StationaryPointKind
from app.schemas.fragments.calculation import (
    CalculationWithResultsPayload,
    FreqResultPayload,
)
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.conformer_upload import ConformerUploadStatmechPayload
from app.services.ess_result import (
    ESSFreqResult,
    ESSJobMeta,
    ESSResult,
    ESSSymmetry,
)
from app.services.ess_species_deduction import Deduction, deduce_all
from app.services.frequency_geometry_linearity import (
    calculation_linearity_warnings,
)
from app.services.monatomic import single_atom_element

# ---------------------------------------------------------------------------
# Warning codes
# ---------------------------------------------------------------------------

# Layer 1: freq-based.
#
# The physics, the tier assignment, and the code strings are all owned by
# :mod:`tckdb_schemas.stationary_point`. They are re-exported
# here so the warning tier and the blocking tier speak one vocabulary
# rather than two drifting copies.
#
# Which of these can actually reach *this* module depends on the declared
# kind, because the four rules split by kind:
#
# * ``minimum`` with an imaginary mode at or above tau is refused at the
#   schema tier, so ``W_N_IMAG_CONTRADICTS_MINIMUM`` never arrives here
#   for a minimum; one whose modes are all below tau is accepted and
#   arrives as ``W_MINIMUM_IMAGINARY_MODES_BELOW_TAU``.
# * ``vdw_complex`` is formally a minimum too, but its intermolecular
#   modes sit low enough that a small imaginary mode is usually Hessian
#   grid noise rather than evidence. Refusing it would force an expensive
#   re-run for a physically meaningless mode, so it is recorded and
#   flagged — that is the only kind that reaches this module with an
#   imaginary mode, carrying ``W_N_IMAG_CONTRADICTS_MINIMUM`` (one mode)
#   or ``W_N_IMAG_HIGHER_ORDER_SADDLE`` (two or more).
# * ``W_N_IMAG_SUGGESTS_TS`` is narrowed to the van der Waals case where
#   the mode is too stiff to be noise — see its docstring in the owning
#   module.
# * The transition-state codes are re-exported only; transition states
#   are not species entries and never pass through
#   ``reconcile_species_entry``. They include the extra
#   imaginary-mode findings, which are the warn-tier half of the
#   imaginary-mode rule.
#
# See ``__all__`` at the foot of this module for the re-exported set.

# Layer 1b: parser fidelity. A freq calculation that declares a parser
# (``parameters_parser`` is set) but provides no per-mode
# frequencies is suspicious — either the parser didn't run a freq job
# or the producer dropped the mode list. Surface as a warning, not a
# blocker, since manual uploads without a parser version remain valid.
W_FREQ_PARSED_NO_MODES = "freq_parser_extracted_but_modes_missing"

# Layer 2: deduction-based
W_ELECTRONIC_STATE_CONTRADICTS_METHOD = "electronic_state_contradicts_method"
W_TERM_SYMBOL_MISMATCH = "term_symbol_mismatch"
# A term symbol states its own spin multiplicity (the leading 2S+1), and the
# same payload states one too. Not the same finding as W_TERM_SYMBOL_MISMATCH,
# which compares the declared symbol against one *derived* from point group:
# this is an internal contradiction, needs no evidence beyond the payload, and
# is filtered by a reviewer separately. Also carries the single-atom check
# against the NIST ground term.
W_TERM_SYMBOL_CONTRADICTS_MULTIPLICITY = "term_symbol_contradicts_multiplicity"

# A single-atom entry's declared term (its L, or its J) is not the NIST ground
# term of the element, whatever the multiplicity says. Distinct from the code
# above, which names only the 2S+1 disagreement and so would misdescribe a
# wrong J (O 3P0) or a wrong L at the right multiplicity.
W_TERM_SYMBOL_CONTRADICTS_GROUND_TERM = "term_symbol_contradicts_ground_term"

# Charge / multiplicity contradictions are detected against the *output log*
# by :mod:`app.services.charge_multiplicity_reconciliation`, which is their
# sole owner (``W_CHARGE_MISMATCH`` / ``W_MULTIPLICITY_MISMATCH``).
#
# The Layer-2 deduction pass deliberately does not touch them:
# ``build_ess_result_from_upload`` populates ``ESSJobMeta.charge`` and
# ``.multiplicity`` from the same payload ``_reconcile_deduction`` would
# compare them against, so the comparison would be payload-versus-payload and
# always equal by construction. The meta fields are kept because
# ``deduce_term_symbol`` genuinely needs the multiplicity.


# ---------------------------------------------------------------------------
# Freq extraction
# ---------------------------------------------------------------------------


def extract_freq_result(
    primary: CalculationWithResultsPayload,
    additional: list[CalculationWithResultsPayload],
) -> FreqResultPayload | None:
    """Return the first freq result that actually reports ``n_imag``.

    Both the imaginary-mode count and its magnitude are read off the same
    result block, so they are extracted together — reading them from two
    separate scans could pair a count from one calculation with a
    magnitude from another.
    """
    if primary.freq_result is not None and primary.freq_result.n_imag is not None:
        return primary.freq_result
    for calc in additional:
        if calc.freq_result is not None and calc.freq_result.n_imag is not None:
            return calc.freq_result
    return None


def extract_freq_n_imag(
    primary: CalculationWithResultsPayload,
    additional: list[CalculationWithResultsPayload],
) -> int | None:
    """Extract ``n_imag`` from the primary or additional calculations.

    Returns the first non-None ``n_imag`` found, or ``None`` if no
    frequency result is present in any calculation.
    """
    freq_result = extract_freq_result(primary, additional)
    return None if freq_result is None else freq_result.n_imag


# ---------------------------------------------------------------------------
# ESSResult builder from upload payload
# ---------------------------------------------------------------------------


def build_ess_result_from_upload(
    payload: SpeciesEntryIdentityPayload,
    *,
    primary_calc: CalculationWithResultsPayload | None = None,
    additional_calcs: list[CalculationWithResultsPayload] | None = None,
    statmech: ConformerUploadStatmechPayload | None = None,
) -> ESSResult | None:
    """Build an ``ESSResult`` from structured upload payload fields.

    Returns ``None`` if there is not enough data to build a meaningful
    result (e.g. no calculation provided).
    """
    if primary_calc is None:
        return None

    calcs = [primary_calc] + (additional_calcs or [])

    # Job types from all calculations
    job_types = [c.type.value for c in calcs]

    # Freq result from primary or additional
    freq = None
    freq_n_imag = extract_freq_n_imag(primary_calc, additional_calcs or [])
    if freq_n_imag is not None:
        freq_payload = None
        for c in calcs:
            if c.freq_result is not None and c.freq_result.n_imag is not None:
                freq_payload = c.freq_result
                break
        if freq_payload is not None:
            frequencies_cm1: list[float] = []
            if freq_payload.modes:
                frequencies_cm1 = [m.frequency_cm1 for m in freq_payload.modes]
            freq = ESSFreqResult(
                frequencies_cm1=frequencies_cm1,
                n_imag=freq_payload.n_imag or 0,
                imag_freq_cm1=freq_payload.imag_freq_cm1,
                zpe_hartree=freq_payload.zpe_hartree,
            )

    # Symmetry from statmech payload
    symmetry = None
    if statmech is not None and (
        statmech.point_group is not None or statmech.is_linear is not None
    ):
        symmetry = ESSSymmetry(
            point_group=statmech.point_group,
            is_linear=statmech.is_linear,
        )

    meta = ESSJobMeta(
        software_name=primary_calc.software_release.name.lower(),
        software_version=primary_calc.software_release.version,
        software_build=primary_calc.software_release.build,
        charge=payload.charge,
        multiplicity=payload.multiplicity,
        method=primary_calc.level_of_theory.method,
        basis=primary_calc.level_of_theory.basis,
        aux_basis=primary_calc.level_of_theory.aux_basis,
        job_types=job_types,
    )

    return ESSResult(
        meta=meta,
        freq=freq,
        symmetry=symmetry,
    )


# ---------------------------------------------------------------------------
# Deduction → payload field mapping
# ---------------------------------------------------------------------------

# Maps Deduction.field → (payload attribute name, value accessor).
# ``stationary_point_kind`` is deliberately absent: Layer 1's n_imag warnings own that fact (see the
# skip in ``reconcile_species_entry_full``), so a deduction of it is never compared here.
_DEDUCTION_FIELD_MAP: dict[str, tuple[str, str]] = {
    "electronic_state_kind": ("electronic_state_kind", "value"),
    "term_symbol": ("term_symbol", None),
}

# Maps Deduction.field → warning code for contradictions
_DEDUCTION_WARNING_CODES: dict[str, str] = {
    "electronic_state_kind": W_ELECTRONIC_STATE_CONTRADICTS_METHOD,
    "term_symbol": W_TERM_SYMBOL_MISMATCH,
}


def _get_payload_value(
    payload: SpeciesEntryIdentityPayload,
    field: str,
) -> object:
    """Get the comparable value from the payload for a deduction field."""
    mapping = _DEDUCTION_FIELD_MAP.get(field)
    if mapping is None:
        return None
    attr_name, value_accessor = mapping
    val = getattr(payload, attr_name, None)
    if val is None:
        return None
    if value_accessor == "value":
        return val.value if hasattr(val, "value") else val
    return val


# ---------------------------------------------------------------------------
# Layer 1: direct n_imag checks (structural warnings)
# ---------------------------------------------------------------------------
#
# The two kinds ``minimum`` and ``vdw_complex`` differ in
# tier, and that split is expressed by dispatching on the kind in
# :mod:`tckdb_schemas.stationary_point` rather than by a set that cannot
# tell them apart.


def check_freq_parser_fidelity(
    calcs: list[CalculationWithResultsPayload],
) -> list[UploadWarning]:
    """Warn when a parsed freq calc has no per-mode frequencies.

    A calculation that declares ``parameters_parser`` (the marker
    that an automated ESS parser produced this payload) but ships a
    freq result without ``modes`` likely lost the mode list somewhere
    in the pipeline. Manual uploads with no parser version are left
    alone — they have always been allowed to omit modes.

    The check fires once per offending calculation; the warning's
    ``field`` carries enough context for the producer to locate it.
    """
    warnings: list[UploadWarning] = []
    for index, calc in enumerate(calcs):
        if calc.freq_result is None:
            continue
        if calc.parameters_parser is None:
            continue
        if calc.freq_result.modes:
            continue
        warnings.append(
            UploadWarning.from_code(
                field=f"calculations[{index}].freq_result.modes",
                code=W_FREQ_PARSED_NO_MODES,
                context={"depositor_supplied": {"parameters_parser": f"{calc.parameters_parser.name} {calc.parameters_parser.version}"}},
            )
        )
    return warnings


def stationary_point_warnings(
    findings: list[StationaryPointFinding],
) -> list[UploadWarning]:
    """Convert stationary-point findings into upload warnings.

    Only the warning tier survives the conversion. Blocking findings are
    dropped rather than reported twice: the blocking tier
    solely owns a fact it refuses, and the upload schemas already
    turned those into a 422 before any route body ran. A blocking finding
    reaching here would mean a payload got past its own validator, which
    is a bug in the seam wiring, not something to annotate.
    """
    return [
        UploadWarning.from_code(field=f.location, code=f.code, context=f.context)
        for f in warning_findings(findings)
    ]


def _check_n_imag(
    kind: StationaryPointKind,
    n_imag: int,
    imag_freq_cm1: float | None = None,
) -> list[UploadWarning]:
    """Warn where the declared kind and ``n_imag`` disagree non-fatally.

    Delegates the physics and the tier split to
    :mod:`tckdb_schemas.stationary_point` so this path and the schema
    tier cannot disagree about the same record. In practice that means
    only ``vdw_complex`` produces anything here with a bare ``n_imag``:
    a declared ``minimum`` with an imaginary mode at or above tau was
    already refused, and one below tau needs the calculation's recorded
    protocol, which :func:`reconcile_species_entry_full` supplies.

    ``field`` stays ``species_entry_kind`` because this entry point is
    reached from routes that hand over a bare identity payload with no
    per-calculation path to point at.
    """
    findings = evaluate_species_entry_frequency(
        kind, n_imag, imag_freq_cm1, location="species_entry_kind"
    )
    return stationary_point_warnings(findings)


# ---------------------------------------------------------------------------
# Layer 2: deduction-based reconciliation
# ---------------------------------------------------------------------------


def _evidence_category(source: str) -> str:
    """The kind of evidence a deduction rests on, as a TCKDB token (the raw source can name a method or a symmetry)."""
    if source.startswith("freq.n_imag"):
        return "frequency_analysis"
    if source == "job_type.td":
        return "excited_state_job_type"
    if source == "method.default":
        return "method_default"
    if source.startswith("method."):
        return "excited_state_method"
    return "multiplicity"


def _evidence_method(source: str) -> dict[str, str]:
    """The exact excited-state method a deduction names, when it is one of the methods the deduction table knows."""
    method = source.removeprefix("method.") if source.startswith("method.") else None
    return {"evidence_method": method} if method in EXCITED_STATE_METHODS else {}


def _reconcile_deduction(
    deduction: Deduction,
    payload: SpeciesEntryIdentityPayload,
) -> UploadWarning | None:
    """Compare a single deduction against the payload and return a warning if mismatched."""
    payload_value = _get_payload_value(payload, deduction.field)

    # Skip fields we can't map or where the payload has no value to compare
    if deduction.field not in _DEDUCTION_FIELD_MAP:
        return None

    # For nullable fields (term_symbol): if user didn't provide one, no contradiction
    if payload_value is None:
        return None

    # Compare. A term symbol is stored in its canonical spelling (tckdb_schemas.electronic_state),
    # while the deduction is spelled the way ``derive_term_symbol`` writes it (``1A1``).
    deduced_value = str(deduction.value)
    if deduction.field == "term_symbol" and is_valid_term_symbol(deduced_value):
        deduced_value = canonical_term_symbol(deduced_value)
    if str(payload_value) == deduced_value:
        return None

    code = _DEDUCTION_WARNING_CODES[deduction.field]
    attr_name = _DEDUCTION_FIELD_MAP[deduction.field][0]

    return UploadWarning.from_code(
        field=attr_name,
        code=code,
        context={
            "deduced": str(deduction.value),
            "evidence": _evidence_category(deduction.source),
            **_evidence_method(deduction.source),
            "confidence": deduction.confidence,
            "depositor_supplied": {attr_name: str(payload_value)},
        },
    )


# ---------------------------------------------------------------------------
# Term symbol against the payload's own multiplicity (and, for atoms, NIST)
# ---------------------------------------------------------------------------


def term_symbol_warnings(payload: SpeciesEntryIdentityPayload) -> list[UploadWarning]:
    """Check a declared ``term_symbol`` against the multiplicity beside it.

    Tier: warning. The leading digit of a term symbol *is* 2S+1,
    so ``3P`` beside ``multiplicity=2`` is a contradiction no correct deposit
    can contain, which the ADR would put at the blocking tier. It is a warning
    here because the ADR's own audit ("promote the contradiction warnings")
    is deliberately not performed yet, ``term_symbol`` is already a warning
    tier field (``term_symbol_mismatch``), and a species-entry payload is
    shared by every upload route; refusing on it is a migration with its own
    evidence requirements. Only symbols that *start* with the multiplicity
    digit are read; ``X2Pi`` or ``A1`` are ambiguous and stay silent.

    For a neutral one-atom species in the NIST table, a declared term whose
    multiplicity or L differs from the ground term is also flagged (ground
    state only).
    """
    term = payload.term_symbol
    if not term:
        return []
    warnings: list[UploadWarning] = []
    stated = declared_term_multiplicity(term)
    if stated is not None and stated != payload.multiplicity:
        warnings.append(
            UploadWarning.from_code(
                field="species_entry.term_symbol",
                code=W_TERM_SYMBOL_CONTRADICTS_MULTIPLICITY,
                context={"term_multiplicity": stated, "declared_multiplicity": payload.multiplicity},
            )
        )
        return warnings
    atomic = parse_atomic_term(term)
    element = single_atom_element(smiles=payload.smiles if has_structure(payload) else None)
    if (
        atomic is not None
        and element is not None
        and payload.charge == 0
        and payload.electronic_state_kind == SpeciesEntryStateKind.ground
    ):
        ground = ground_term_for(element)
        if ground is not None and (
            atomic.multiplicity != ground.multiplicity
            or atomic.l != ground.l
            or (atomic.two_j is not None and atomic.two_j != ground.levels[0][0])
        ):
            warnings.append(
                UploadWarning.from_code(
                    field="species_entry.term_symbol",
                    code=W_TERM_SYMBOL_CONTRADICTS_GROUND_TERM,
                    context={
                        "element": element,
                        "ground_term": ground.term_symbol,
                        "ground_j": ground.levels[0][0] / 2,
                    },
                )
            )
    return warnings


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def stereo_unresolved_warnings(
    payload: SpeciesEntryIdentityPayload,
    geometries: Sequence[GeometryPayload] = (),
) -> list[UploadWarning]:
    """``species_entry_stereo_unresolved`` for the entry this request would store, if any element stays unknown.

    Derived from the request alone and by the same resolution submit runs
    (:func:`app.services.species_resolution.resolve_entry_stereo`), so the warning predicts exactly what is stored.
    A request submit would refuse earns no warning here; the refusal says why.
    """
    from app.services.species_resolution import resolve_entry_stereo, stereo_unresolved_warning

    try:
        resolved = resolve_entry_stereo(payload, geometries)
    except (CodedValueError, ValueError):
        return []
    warning = stereo_unresolved_warning(resolved)
    return [] if warning is None else [warning]


def species_identity_warnings(
    payload: SpeciesEntryIdentityPayload,
    geometries: Sequence[GeometryPayload] = (),
) -> list[UploadWarning]:
    """Warnings about how the entry's identity was read: unresolved stereo, and a sigma radical stored as another form."""
    from app.services.species_resolution import sigma_radical_warning

    warnings = stereo_unresolved_warnings(payload, geometries)
    sigma = sigma_radical_warning(payload)
    if sigma is not None:
        warnings.append(sigma)
    return warnings


def reconcile_species_entry(
    payload: SpeciesEntryIdentityPayload,
    *,
    freq_n_imag: int | None = None,
    freq_imag_freq_cm1: float | None = None,
    geometries: Sequence[GeometryPayload] = (),
) -> list[UploadWarning]:
    """Layer 1: reconcile using only freq n_imag (no calculation context).

    Use :func:`reconcile_species_entry_full` when calculation and
    statmech data are available for richer deduction-based checks.

    :param freq_imag_freq_cm1: Magnitude of the imaginary mode in cm⁻¹,
        when the evidence reports one. For ``vdw_complex``, it tells a
        soft intermolecular artifact from a mode too stiff to be anything
        but a reaction coordinate; for ``minimum`` it is judged against
        tau, with no recorded protocol on this path.
    """
    warnings: list[UploadWarning] = list(term_symbol_warnings(payload))
    warnings.extend(species_identity_warnings(payload, geometries))
    if freq_n_imag is not None:
        warnings.extend(
            _check_n_imag(
                payload.species_entry_kind, freq_n_imag, freq_imag_freq_cm1
            )
        )
    return warnings


def reconcile_species_entry_full(
    payload: SpeciesEntryIdentityPayload,
    *,
    primary_calc: CalculationWithResultsPayload | None = None,
    additional_calcs: list[CalculationWithResultsPayload] | None = None,
    statmech: ConformerUploadStatmechPayload | None = None,
    reference_xyz_text: str | None = None,
) -> list[UploadWarning]:
    """Layer 2: reconcile using full deduction pipeline.

    Builds an ``ESSResult`` from the upload payload, runs all deduction
    functions, and compares each deduction against the user-provided
    values.  Includes Layer 1 n_imag structural warnings.

    :param payload: The user-provided species-entry identity.
    :param primary_calc: Primary calculation payload (opt/freq/sp).
    :param additional_calcs: Additional calculations (freq, sp, etc.).
    :param statmech: Optional statmech payload with symmetry info.
    :param reference_xyz_text: The enclosing conformer's geometry, when
        the caller has one. Needed by the frequency-completeness check
        below, which asks whether a deposited frequency list is the
        whole spectrum and cannot answer that without knowing how many
        atoms the frequency job ran on. Callers with no geometry leave
        it ``None`` and the check stays silent.
    :returns: List of warnings (may be empty).
    """
    warnings: list[UploadWarning] = list(term_symbol_warnings(payload))
    warnings.extend(
        species_identity_warnings(
            payload, [GeometryPayload(xyz_text=reference_xyz_text)] if reference_xyz_text else ()
        )
    )
    additional = additional_calcs or []

    # Layer 1: structural n_imag checks
    # The calculation that owns the evidence is needed, not just its
    # result block: tau is resolved from that calculation's own recorded
    # parameters, so a declared minimum is judged against the protocol
    # that produced it.
    #
    # Every frequency calculation is judged, each under its own location:
    # a soft mode on a second frequency job must not be accepted unseen
    # because an earlier one reported none.
    #
    # A conformer whose primary optimisation states constraints sits at a constrained point, not at a stationary
    # point of the molecule, so the minimum rule does not judge any of its frequencies. The note on how tau was
    # resolved is still kept: it is provenance of the stored basis, not a verdict on the modes.
    if primary_calc is not None:
        constrained = is_constrained_primary(primary_calc, additional)
        for index, calc in enumerate((primary_calc, *additional)):
            if calc.freq_result is not None and calc.freq_result.n_imag is not None:
                frequency_findings = calc.species_entry_frequency_findings(
                    payload.species_entry_kind,
                    location=f"calculations[{index}].freq_result",
                )
                warnings.extend(
                    stationary_point_warnings(tau_provenance_findings(frequency_findings) if constrained else frequency_findings)
                )

    # Layer 1b: parser-fidelity check across all freq-bearing calcs.
    if primary_calc is not None:
        warnings.extend(check_freq_parser_fidelity([primary_calc, *additional]))

    # Layer 1c: is the deposited frequency list the whole spectrum?
    #
    # This runs here rather than from the route's
    # ``stationary_point_findings()`` call because the conformer route
    # deliberately does not make that call — the Layer-1 pass above
    # already owns the ``n_imag`` findings and calling both would report
    # each one twice under two different ``field`` paths. Nothing else
    # computes the completeness findings, so there is no such duplication
    # to avoid for them, and routing them through here is what puts them
    # on the one upload path that skips the schema-side collection.
    #
    # Layer 1d, immediately below, is the sharper half of the same
    # question and runs on the same list for the same reason. The two
    # never both fire on one frequency list: the completeness floor
    # speaks only below ``3N - 6`` and the linearity check only at
    # exactly ``3N - 5``.
    if primary_calc is not None:
        for index, calc in enumerate([primary_calc, *additional]):
            location = f"calculations[{index}].freq_result.modes"
            warnings.extend(
                stationary_point_warnings(
                    calc.frequency_completeness_findings(
                        location=location,
                        fallback_xyz_text=reference_xyz_text,
                    )
                )
            )
            # Layer 1d: does the *count* say linear while the *shape*
            # says bent? Needs coordinates and a collinearity tolerance,
            # so it cannot live where Layer 1c's rule does.
            warnings.extend(
                calculation_linearity_warnings(
                    calc,
                    location=location,
                    fallback_xyz_text=reference_xyz_text,
                )
            )

    # Layer 2: deduction-based checks
    ess_result = build_ess_result_from_upload(
        payload,
        primary_calc=primary_calc,
        additional_calcs=additional,
        statmech=statmech,
    )
    if ess_result is None:
        return warnings

    deductions = deduce_all(ess_result)
    for d in deductions:
        # Skip stationary_point_kind — already handled by Layer 1's
        # more specific n_imag warnings
        if d.field == "stationary_point_kind":
            continue
        w = _reconcile_deduction(d, payload)
        if w is not None:
            warnings.append(w)

    return warnings


# ``W_CHARGE_MISMATCH`` / ``W_MULTIPLICITY_MISMATCH`` are deliberately
# absent: ``charge_multiplicity_reconciliation`` is their sole owner and
# this module no longer imports them.
__all__ = [
    "TS_IMAGINARY_FREQUENCY_MIN_CM1",
    "W_ELECTRONIC_STATE_CONTRADICTS_METHOD",
    "W_FREQ_PARSED_NO_MODES",
    "W_N_IMAG_CONTRADICTS_MINIMUM",
    "W_N_IMAG_HIGHER_ORDER_SADDLE",
    "W_N_IMAG_SUGGESTS_TS",
    "W_TERM_SYMBOL_CONTRADICTS_GROUND_TERM",
    "W_TERM_SYMBOL_CONTRADICTS_MULTIPLICITY",
    "W_TERM_SYMBOL_MISMATCH",
    "W_TS_EXTRA_IMAGINARY_MODES_BELOW_TAU",
    "W_TS_EXTRA_IMAGINARY_MODES_NOT_ASSESSABLE",
    "W_TS_EXTRA_IMAGINARY_MODE_ABOVE_TAU",
    "W_TS_IMAG_FREQ_TOO_SMALL",
    "build_ess_result_from_upload",
    "check_freq_parser_fidelity",
    "extract_freq_n_imag",
    "extract_freq_result",
    "reconcile_species_entry",
    "reconcile_species_entry_full",
    "species_identity_warnings",
    "stationary_point_warnings",
    "stereo_unresolved_warnings",
    "term_symbol_warnings",
]
