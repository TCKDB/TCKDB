"""Reconcile a declared charge / spin multiplicity against the ESS output log.

The uploader declares the charge and spin multiplicity of the species (or
transition state) a calculation belongs to. Where the output log is *also*
uploaded, TCKDB independently re-reads what the electronic-structure run
actually did and reconciles the two:

======================  ==============================================
Situation               Outcome
======================  ==============================================
declared, log agree     ``confirmed``    — no action
declared, log differs   ``mismatch``     — non-blocking warning, flag for review
log un-parseable        ``unverifiable`` — the declaration stands, unchecked
nothing declared        ``absent``       — nothing to do
======================  ==============================================

This is the check that makes ``W_CHARGE_MISMATCH`` / ``W_MULTIPLICITY_MISMATCH``
able to fire at all. The Layer-2 deduction pass in
:mod:`app.services.upload_reconciliation` builds its ``ESSJobMeta`` from the
very payload it then compares against, so its charge/multiplicity comparison
is payload-versus-payload and cannot detect a contradiction by construction.
Here the second opinion comes from the log bytes, which is a genuinely
independent source.

**Absence is not a contradiction.** If the producing program is not one of
the wired parsers, the artifact is missing, the log is truncated, or the
declarations inside a single log disagree with each other, the value is left
*unknown* and no warning is emitted. Emitting a mismatch because parsing
failed would fabricate a contradiction out of ignorance. Only a value genuinely read from the log may contradict a
declaration.

Both findings stay at the :class:`UploadWarning` tier; they do not block.

Pure functions over text and ints; no database dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from tckdb_schemas.upload_warning import UploadWarning

from app.scientific_checks import (
    CheckTier,
    CodeChannel,
    PythonCheck,
    ScientificCheck,
)
from app.services.ess_software_detection import SoftwareName, detect_software_from_text
from app.services.upload_reconciliation import (
    W_ELECTRONIC_STATE_CONTRADICTS_METHOD,
    W_TERM_SYMBOL_CONTRADICTS_MULTIPLICITY,
    W_TERM_SYMBOL_MISMATCH,
    _reconcile_deduction,
    term_symbol_warnings,
)

#: Emitted when the declared charge and the log's charge disagree.
W_CHARGE_MISMATCH = "charge_mismatch"
#: Emitted when the declared multiplicity and the log's multiplicity disagree.
W_MULTIPLICITY_MISMATCH = "multiplicity_mismatch"


class ChargeMultiplicityAction(str, Enum):
    """What the reconciliation concluded about charge / multiplicity."""

    confirmed = "confirmed"
    mismatch = "mismatch"
    unverifiable = "unverifiable"
    absent = "absent"


@dataclass(frozen=True)
class ParsedChargeMultiplicity:
    """Charge / multiplicity as actually stated by an output log.

    Either field may be ``None`` independently: a Molpro deck states the
    spin outright but never declares the charge, so its multiplicity is
    usable while its charge is not.
    """

    charge: int | None
    multiplicity: int | None
    software: SoftwareName


@dataclass(frozen=True)
class ChargeMultiplicityReconciliation:
    """Outcome of comparing declared values against the output log."""

    action: ChargeMultiplicityAction
    declared_charge: int | None
    declared_multiplicity: int | None
    log_charge: int | None
    log_multiplicity: int | None
    software: SoftwareName | None
    warnings: list[UploadWarning]


def _unanimous(values: list[int | None]) -> int | None:
    """Return the single agreed value, or ``None`` if there isn't one.

    A log that declares a quantity more than once with conflicting values
    (Gaussian counterpoise fragments, ORCA compound jobs, multi-state MRCI
    decks) has not told us what the *system's* value is. Reject rather than
    pick one and risk a fabricated mismatch.
    """
    known = [v for v in values if v is not None]
    if not known:
        return None
    first = known[0]
    return first if all(v == first for v in known) else None


def _parse_gaussian(text: str) -> tuple[int | None, int | None]:
    from app.services.gaussian_parameter_parser import parse_all_charge_multiplicity

    found = parse_all_charge_multiplicity(text)
    charges: list[int | None] = [c for c, _ in found]
    mults: list[int | None] = [m for _, m in found]
    return _unanimous(charges), _unanimous(mults)


def _parse_orca(text: str) -> tuple[int | None, int | None]:
    from app.services.orca_parameter_parser import parse_all_charge_multiplicity

    found = parse_all_charge_multiplicity(text)
    charges: list[int | None] = [c for c, _ in found]
    mults: list[int | None] = [m for _, m in found]
    return _unanimous(charges), _unanimous(mults)


def _parse_psi4(text: str) -> tuple[int | None, int | None]:
    """Psi4 declares the pair twice per geometry, in two different shapes.

    Both are collected by the parser, and both must agree. A counterpoise
    or SAPT job activates each fragment as its own molecule and prints a
    header per fragment, so the first pair need not describe the whole
    system — the unanimity check is what stops a fragment's values being
    compared against the entry's.
    """
    from app.services.psi4_parameter_parser import parse_all_charge_multiplicity

    found = parse_all_charge_multiplicity(text)
    charges: list[int | None] = [c for c, _ in found]
    mults: list[int | None] = [m for _, m in found]
    return _unanimous(charges), _unanimous(mults)


def _parse_qchem(text: str) -> tuple[int | None, int | None]:
    """The charge and spin the echoed ``$molecule`` of each job states; jobs that disagree state nothing."""
    from app.services.qchem_parameter_parser import parse_all_charge_multiplicity

    found = parse_all_charge_multiplicity(text)
    charges: list[int | None] = [c for c, _ in found]
    mults: list[int | None] = [m for _, m in found]
    return _unanimous(charges), _unanimous(mults)


def _parse_pyscf(text: str) -> tuple[int | None, int | None]:
    """The charge and spin the ``[INPUT]`` block states; the printed spin is ``2S``, so the multiplicity is one more."""
    from app.services.pyscf_parameter_parser import parse_charge_multiplicity

    pair = parse_charge_multiplicity(text)
    return (pair[0], pair[1]) if pair is not None else (None, None)


def _parse_molpro(text: str) -> tuple[int | None, int | None]:
    """The charge a Molpro deck writes or its programs state, and the spin.

    The charge is an explicitly written ``charge=`` and the programs' own statement (``NUCLEAR CHARGE`` minus the
    printed electron count), which must agree when both are there. A ``charge=`` left out of the keyword form, and
    a charge worked out from the atoms of the echoed geometry, are not statements of the log and are not used. No
    charge when the cards and the programs name more than one electron count. The multiplicity is the one spin the
    deck's cards and the SCF's ``MS2`` all state.
    """
    from app.services.molpro_parameter_parser import (
        electron_counts_disagree,
        parse_all_charge_multiplicity,
        parse_stated_charge_multiplicity,
    )

    stated_charge, stated_multiplicity = parse_stated_charge_multiplicity(text)
    if electron_counts_disagree(text):
        return None, stated_multiplicity
    charges: list[int | None] = [
        entry["charge"] if entry.get("charge_is_declared") else None
        for entry in parse_all_charge_multiplicity(text)
    ]
    return _unanimous([*charges, stated_charge]), stated_multiplicity


def parse_charge_multiplicity_from_log(
    text: str | None,
) -> ParsedChargeMultiplicity | None:
    """Re-read the charge and spin multiplicity stated by an output log.

    Picks the parser by sniffing the program banner in the log's *content*
    (not its filename), the same dispatch the single-point-energy path uses,
    so the two can never disagree about which program produced a given file.
    Gaussian, ORCA, Molpro, Psi4, Q-Chem and PySCF are wired.

    Returns ``None`` when the program is unrecognised or neither quantity
    could be read, so the caller treats the log as *unverifiable* rather
    than guessing. A returned object may still carry ``None`` in one field.
    """
    if not text:
        return None
    software = detect_software_from_text(text)
    if software is None:
        return None

    # Exhaustive on purpose. A program without a wired parser must not fall
    # through to another program's: Gaussian's charge/multiplicity pattern
    # spans newlines and so coincidentally matches Psi4's SCF block, which
    # would look like it worked while missing Psi4's geometry-header form
    # entirely — and would report one confident pair for a log whose two
    # forms disagree, the exact fabricated mismatch this module exists to
    # avoid.
    if software == "molpro":
        charge, multiplicity = _parse_molpro(text)
    elif software == "orca":
        charge, multiplicity = _parse_orca(text)
    elif software == "psi4":
        charge, multiplicity = _parse_psi4(text)
    elif software == "gaussian":
        charge, multiplicity = _parse_gaussian(text)
    elif software == "qchem":
        charge, multiplicity = _parse_qchem(text)
    elif software == "pyscf":
        charge, multiplicity = _parse_pyscf(text)
    else:
        # xtb: recognised, not parsed.
        return None

    # A multiplicity below 1 is unphysical (2S+1 >= 1, mirrored by the
    # ``multiplicity_ge_1`` check constraint on the entry tables): a parse
    # that produced one has misread the log, so discard it rather than
    # compare against it.
    if multiplicity is not None and multiplicity < 1:
        multiplicity = None

    if charge is None and multiplicity is None:
        return None

    return ParsedChargeMultiplicity(
        charge=charge, multiplicity=multiplicity, software=software
    )


def reconcile_charge_multiplicity(
    *,
    declared_charge: int | None,
    declared_multiplicity: int | None,
    log_text: str | None,
    field_prefix: str = "species_entry",
) -> ChargeMultiplicityReconciliation:
    """Reconcile declared charge/multiplicity against the uploaded log.

    :param declared_charge: Charge recorded on the owning entry.
    :param declared_multiplicity: Multiplicity recorded on the owning entry.
    :param log_text: Decoded output-log text, or ``None`` when no output
        artifact accompanies the calculation.
    :param field_prefix: Dot-path prefix for any emitted
        :class:`UploadWarning` (``"species_entry"`` or
        ``"transition_state_entry"``).
    """
    parsed = parse_charge_multiplicity_from_log(log_text)

    if declared_charge is None and declared_multiplicity is None:
        return ChargeMultiplicityReconciliation(
            action=ChargeMultiplicityAction.absent,
            declared_charge=None,
            declared_multiplicity=None,
            log_charge=parsed.charge if parsed else None,
            log_multiplicity=parsed.multiplicity if parsed else None,
            software=parsed.software if parsed else None,
            warnings=[],
        )

    if parsed is None:
        # Unsupported program, absent artifact, truncated or malformed log,
        # or self-contradictory declarations. Nothing was learned, so
        # nothing is contradicted.
        return ChargeMultiplicityReconciliation(
            action=ChargeMultiplicityAction.unverifiable,
            declared_charge=declared_charge,
            declared_multiplicity=declared_multiplicity,
            log_charge=None,
            log_multiplicity=None,
            software=None,
            warnings=[],
        )

    warnings: list[UploadWarning] = []
    compared = False

    if declared_charge is not None and parsed.charge is not None:
        compared = True
        if declared_charge != parsed.charge:
            warnings.append(
                UploadWarning.from_code(
                    field=f"{field_prefix}.charge",
                    code=W_CHARGE_MISMATCH,
                    context={"declared": declared_charge, "logged": parsed.charge, "software": parsed.software},
                )
            )

    if declared_multiplicity is not None and parsed.multiplicity is not None:
        compared = True
        if declared_multiplicity != parsed.multiplicity:
            warnings.append(
                UploadWarning.from_code(
                    field=f"{field_prefix}.multiplicity",
                    code=W_MULTIPLICITY_MISMATCH,
                    context={
                        "declared": declared_multiplicity,
                        "logged": parsed.multiplicity,
                        "software": parsed.software,
                    },
                )
            )

    if not compared:
        # The log yielded only a quantity the caller did not declare.
        action = ChargeMultiplicityAction.unverifiable
    elif warnings:
        action = ChargeMultiplicityAction.mismatch
    else:
        action = ChargeMultiplicityAction.confirmed

    return ChargeMultiplicityReconciliation(
        action=action,
        declared_charge=declared_charge,
        declared_multiplicity=declared_multiplicity,
        log_charge=parsed.charge,
        log_multiplicity=parsed.multiplicity,
        software=parsed.software,
        warnings=warnings,
    )


CHECK_CHARGE_MULTIPLICITY_VS_LOG = ScientificCheck(
    group="A structure against its own label",
    sort_key=5,
    code=(
        W_CHARGE_MISMATCH,
        W_MULTIPLICITY_MISMATCH,
        W_TERM_SYMBOL_MISMATCH,
        W_ELECTRONIC_STATE_CONTRADICTS_METHOD,
        W_TERM_SYMBOL_CONTRADICTS_MULTIPLICITY,
    ),
    asserts=(
        "The charge, spin multiplicity, electronic state and term symbol a depositor declares "
        "agree with the calculation's log and with each other."
    ),
    tier=CheckTier.warn,
    channel=CodeChannel.upload_warning,
    enforced_by=(
        PythonCheck(reconcile_charge_multiplicity),
        PythonCheck(term_symbol_warnings),
        PythonCheck(_reconcile_deduction),
    ),
    escape_hatch=(
        "None; a value the log does not state is treated as unknown and never contradicts a "
        "declaration."
    ),
)
