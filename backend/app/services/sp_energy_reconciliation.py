"""Reconcile a submitting tool's single-point energy against the output log.

TCKDB is software- and workflow-tool agnostic: whichever tool submits a
calculation reports the single-point electronic energy in its payload.
Where the output log is *also* uploaded, TCKDB independently re-derives the
energy from the log bytes and reconciles the two:

===================  ==============================================
Situation            Outcome
===================  ==============================================
payload E, log agree ``confirmed``    — no action
payload E, log differ ``mismatch``    — non-blocking warning, flag for review
payload missing, log ``filled``       — store the log's value
log un-parseable     ``unverifiable`` — payload stands unchanged
neither present      ``absent``       — nothing to do
===================  ==============================================

"Log un-parseable" covers programs whose SP-energy extraction is not yet
wired (ORCA and Gaussian today — their parsers surface parameters, not a
single-point energy) and unsupported Molpro methods (e.g. MRCI-F12). The
reconciliation never blocks an upload, never mutates stored bytes, and on
a mismatch it does **not** overwrite the submitter's value — it keeps what
the tool reported and surfaces the discrepancy for a human reviewer.

Pure functions over text and floats; no database dependencies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from tckdb_schemas.upload_warning import UploadWarning

from app.services.ess_software_detection import detect_software_from_text

# Two single-point energies count as "the same number" within this absolute
# tolerance in Hartree (~6e-4 kcal/mol). A mismatch is a non-blocking
# reviewer flag, not a reject, so the bound is deliberately tight: a wrong
# energy line, a wrong method, or a unit slip diverges by far more, while a
# tool that stores the value at reduced precision stays inside it.
SP_ENERGY_ABS_TOL_HARTREE = 1e-6

#: Emitted when the tool's energy and the log's energy disagree.
W_SP_ENERGY_MISMATCH = "sp_energy_payload_log_mismatch"
#: Emitted (informational) when the tool omitted the energy and TCKDB filled
#: it from the log. Recorded so the fill is auditable in the upload response
#: and the review context rather than happening silently.
W_SP_ENERGY_FILLED_FROM_LOG = "sp_energy_filled_from_log"


class SpEnergyAction(str, Enum):
    """What the reconciliation concluded about the single-point energy."""

    confirmed = "confirmed"
    mismatch = "mismatch"
    filled = "filled"
    unverifiable = "unverifiable"
    absent = "absent"


@dataclass(frozen=True)
class SpEnergyReconciliation:
    """Outcome of comparing a payload energy against the output log.

    ``resolved_energy_hartree`` is the value the caller should persist:
    the payload's energy whenever the payload supplied one (even on a
    mismatch — TCKDB flags, it does not overwrite), the log's energy when
    filling, and ``None`` when there is nothing to store.
    """

    action: SpEnergyAction
    payload_energy_hartree: float | None
    log_energy_hartree: float | None
    resolved_energy_hartree: float | None
    warning: UploadWarning | None = None
    #: Why no single-point energy could be read from the log, when that is known
    #: (``UNVERIFIABLE_GAUSSIAN_COMPOSITE_JOB``); ``None`` otherwise.
    unverifiable_reason: str | None = None


#: The log is a Gaussian composite job (CBS-*, Gn, Wn). Its intermediate
#: ``SCF Done`` / ``EUMP2`` lines are sub-steps, not the method's energy, so no
#: single-point energy is read from it; the method's own energy is the summary
#: block, which ``gaussian_composite_parser`` reads for ``composite`` calculations.
UNVERIFIABLE_GAUSSIAN_COMPOSITE_JOB = "gaussian_composite_job"


def sp_energy_unverifiable_reason(text: str | None) -> str | None:
    """Why ``text`` yields no single-point energy, where that is a known refusal."""
    if not text or detect_software_from_text(text) != "gaussian":
        return None
    from app.services.gaussian_parameter_parser import is_composite_gaussian_log

    return UNVERIFIABLE_GAUSSIAN_COMPOSITE_JOB if is_composite_gaussian_log(text) else None


def parse_sp_energy_from_log(text: str | None, declared_method: str | None = None) -> float | None:
    """Re-derive the single-point electronic energy (Hartree) from log text.

    ``declared_method`` is the calculation's declared method. A Molpro log prints more than one energy for some
    methods and the declared name says which one the deposit holds; the other programs do not use it.

    Picks the right parser for the uploaded log by sniffing the program
    banner in its *content* (not the filename): Gaussian, ORCA, Molpro and
    Q-Chem are wired. Any other program, or a log with no recognised single-point
    energy (e.g. an unsupported Molpro MRCI-F12 or a Gaussian composite
    method), returns ``None`` so the caller treats it as *unverifiable*
    rather than guessing.

    Psi4 is recognised by the sniffer but deliberately declines here. Its
    logs carry many ``Total Energy`` lines and which one is the job's answer
    is method-dependent, so there is no safe rule to apply; returning
    ``None`` records nothing rather than risking a wrong number in
    ``calc_sp_result``.
    """
    if not text:
        return None
    software = detect_software_from_text(text)
    if software is None:
        return None

    # Local imports keep this module's own import surface to the dataclasses;
    # each parser is pure-text and free of DB dependencies.
    #
    # Dispatch is exhaustive on purpose: a program without a wired
    # single-point parser must return ``None`` here, never fall through to
    # another program's parser.
    if software == "molpro":
        from app.services.molpro_parameter_parser import parse_sp_energy as parse_molpro_sp_energy
        from app.services.parameter_reconciliation import declared_method_keys

        energy = parse_molpro_sp_energy(text, declared_method_keys(declared_method) if declared_method else None)
        return energy if energy is not None and math.isfinite(energy) else None
    if software == "orca":
        from app.services.orca_parameter_parser import parse_sp_energy
    elif software == "gaussian":
        from app.services.gaussian_parameter_parser import parse_sp_energy
    elif software == "qchem":
        from app.services.qchem_parameter_parser import parse_sp_energy
    elif software == "pyscf":
        from app.services.pyscf_parameter_parser import parse_sp_energy
    else:  # psi4 — no single-point energy extraction (see docstring)
        return None

    energy = parse_sp_energy(text)
    # A non-finite parse (NaN/inf from a garbage or overflowed energy line)
    # is not a usable value — treat it as "no energy" so it can never be
    # filled into calc_sp_result or fed to the tolerance comparison.
    if energy is None or not math.isfinite(energy):
        return None
    return energy


def reconcile_sp_energy(
    *,
    payload_energy_hartree: float | None,
    log_text: str | None,
    field: str = "sp_result.electronic_energy_hartree",
    declared_method: str | None = None,
) -> SpEnergyReconciliation:
    """Reconcile the tool-reported SP energy against the uploaded log.

    :param payload_energy_hartree: The energy the submitting tool reported
        (``None`` if it omitted one).
    :param log_text: Decoded output-log text, or ``None`` when no output
        artifact accompanies the calculation.
    :param field: Dot-path used in any emitted :class:`UploadWarning`.
    :param declared_method: The calculation's declared method (see :func:`parse_sp_energy_from_log`).
    """
    log_energy = parse_sp_energy_from_log(log_text, declared_method)

    if payload_energy_hartree is not None and log_energy is not None:
        if math.isclose(
            payload_energy_hartree,
            log_energy,
            rel_tol=0.0,
            abs_tol=SP_ENERGY_ABS_TOL_HARTREE,
        ):
            return SpEnergyReconciliation(
                action=SpEnergyAction.confirmed,
                payload_energy_hartree=payload_energy_hartree,
                log_energy_hartree=log_energy,
                resolved_energy_hartree=payload_energy_hartree,
            )
        delta = payload_energy_hartree - log_energy
        return SpEnergyReconciliation(
            action=SpEnergyAction.mismatch,
            payload_energy_hartree=payload_energy_hartree,
            log_energy_hartree=log_energy,
            # Keep the tool's value; flag the discrepancy for a reviewer.
            resolved_energy_hartree=payload_energy_hartree,
            warning=UploadWarning.from_code(
                field=field,
                code=W_SP_ENERGY_MISMATCH,
                context={
                    "recorded_hartree": payload_energy_hartree,
                    "log_hartree": log_energy,
                    "delta_hartree": delta,
                },
            ),
        )

    if payload_energy_hartree is None and log_energy is not None:
        return SpEnergyReconciliation(
            action=SpEnergyAction.filled,
            payload_energy_hartree=None,
            log_energy_hartree=log_energy,
            resolved_energy_hartree=log_energy,
            warning=UploadWarning.from_code(
                field=field,
                code=W_SP_ENERGY_FILLED_FROM_LOG,
                context={"log_hartree": log_energy},
            ),
        )

    if payload_energy_hartree is not None and log_energy is None:
        # A value was reported but the log could not be re-parsed (program
        # not yet wired, unsupported method, or no SP energy). Trust the
        # tool; we simply cannot cross-check.
        return SpEnergyReconciliation(
            action=SpEnergyAction.unverifiable,
            payload_energy_hartree=payload_energy_hartree,
            log_energy_hartree=None,
            resolved_energy_hartree=payload_energy_hartree,
            unverifiable_reason=sp_energy_unverifiable_reason(log_text),
        )

    return SpEnergyReconciliation(
        action=SpEnergyAction.absent,
        payload_energy_hartree=None,
        log_energy_hartree=None,
        resolved_energy_hartree=None,
        unverifiable_reason=sp_energy_unverifiable_reason(log_text),
    )
