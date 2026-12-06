"""Upload-side hook: reconcile and fill a calculation's single-point energy.

Sibling to :mod:`app.services.calculation_parameter_extraction`. That hook
parses *input* artifacts into parameter rows; this one inspects *output-log*
artifacts and reconciles the single-point electronic energy the submitting
tool reported against the value re-derived from the log by
:func:`app.services.sp_energy_reconciliation.reconcile_sp_energy`:

* the tool omitted the energy -> fill ``calc_sp_result`` from the log
* the two disagree            -> return a warning to flag for review
  (the tool's reported value is kept, never overwritten)
* they agree, or the log cannot be re-parsed -> no action

**Where it runs:** every path that persists an output-log artifact — the
dedicated artifacts route (``POST /calculations/{id}/artifacts``) and output
logs attached *inline* through the contribution-bundle workflows
(``computed_species`` / ``computed_reaction``, which producers use for bundle uploads).
The bundle workflows accumulate the returned warnings and their routes merge
them into the upload response, so coverage matches the standalone route.

Best-effort and never raises: artifact upload is canonical and must not be
aborted by a reconciliation failure. Scoped to single-point calculations —
the single-point electronic energy is the relevant result only there.
"""

from __future__ import annotations

import base64
import binascii
import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.calculation import Calculation, CalculationSPResult
from app.db.models.common import ArtifactKind, CalculationType
from app.schemas.fragments.artifact import ArtifactIn
from app.services.best_effort import isolated_best_effort
from app.services.composite_energy_extraction import (
    try_reconcile_composite_energy_from_output_log,
)
from app.services.evidence_basis_recheck import recheck_dependents_of_calculations
from app.services.output_log_coverage import note_output_log_read
from app.services.sp_energy_reconciliation import (
    SpEnergyAction,
    SpEnergyReconciliation,
    reconcile_sp_energy,
)

logger = logging.getLogger(__name__)


def try_reconcile_sp_energy_from_output_upload(
    session: Session,
    calculation: Calculation,
    artifact_in: ArtifactIn,
) -> UploadWarning | None:
    """Reconcile/fill the SP energy from an uploaded output-log artifact.

    Runs immediately after the matching ``CalculationArtifact`` row has
    been persisted, decoding bytes from the in-memory base64 payload so no
    object-storage round-trip is needed.

    Returns an :class:`UploadWarning` when the reconciliation produced one
    (a mismatch flagged for review, or an informational note that the
    energy was filled from the log), otherwise ``None``. Returns ``None``
    for non-output-log artifacts, calculations that are neither single-point nor
    composite (a composite is reconciled by its own hook), and any
    failure — a broad safety net guarantees the canonical artifact upload
    is never aborted by a reconciliation error, matching the sibling
    parameter-extraction hook.

    The safety net is :func:`isolated_best_effort` rather than a bare
    ``try``/``except``. Catching the exception was never enough on its own:

    * The fill path's in-place ``existing.electronic_energy_hartree = energy``
      issues no SQL, so an unstorable value would fail at the caller's
      ``COMMIT`` — outside this guard, after the response was determined.
      The savepoint's flush surfaces it here instead.
    * A database error caught by a bare ``except Exception`` leaves the
      transaction aborted, because nothing rolled back to a savepoint. The
      catch-all then *hides* that until commit. Swallowing without rolling back
      is worse than not swallowing at all.
    """
    # ``artifact_in.kind`` is typed against ``tckdb_schemas.enums.ArtifactKind``
    # while ``ArtifactKind`` here is the parallel ORM enum; both are
    # ``(str, Enum)`` with identical members, so a value comparison works
    # across the boundary (an identity check would always fail).
    if artifact_in.kind != ArtifactKind.output_log:
        return None
    if calculation.type == CalculationType.composite:
        # A composite calculation's log is reconciled against its composite
        # result, not against a single-point energy.
        return try_reconcile_composite_energy_from_output_log(
            session, calculation, artifact_in
        )
    if calculation.type != CalculationType.sp:
        return None

    return isolated_best_effort(
        session,
        lambda: _reconcile_and_fill(session, calculation, artifact_in),
        what=f"sp_energy reconciliation for artifact '{artifact_in.filename}'",
    )


def _reconcile_and_fill(
    session: Session,
    calculation: Calculation,
    artifact_in: ArtifactIn,
) -> UploadWarning | None:
    try:
        content = base64.b64decode(artifact_in.content_base64, validate=True)
    except (binascii.Error, ValueError):
        # Should not happen — pass-1 validation already decoded successfully.
        logger.warning(
            "sp_energy reconciliation skipped: artifact '%s' could not be "
            "base64-decoded",
            artifact_in.filename,
        )
        return None

    text = content.decode("utf-8", errors="replace")

    existing = calculation.sp_result
    payload_energy = (
        existing.electronic_energy_hartree if existing is not None else None
    )

    outcome = reconcile_sp_energy(
        payload_energy_hartree=payload_energy,
        log_text=text,
        declared_method=calculation.lot.method if calculation.lot is not None else None,
    )

    if outcome.log_energy_hartree is not None:
        note_output_log_read(session, calculation.id, "single_point_energy")

    if outcome.unverifiable_reason is not None:
        # The refusal to read a composite job's sub-step energy is deliberate;
        # record why, so a calculation left unverified is not left unexplained.
        logger.info(
            "sp_energy for calculation id=%s left unverified by artifact '%s': %s",
            calculation.id,
            artifact_in.filename,
            outcome.unverifiable_reason,
        )

    if outcome.action is SpEnergyAction.filled:
        return _fill(session, calculation, existing, outcome)
    if outcome.action is SpEnergyAction.mismatch:
        return outcome.warning
    return None


def _fill(
    session: Session,
    calculation: Calculation,
    existing: CalculationSPResult | None,
    outcome: SpEnergyReconciliation,
) -> UploadWarning | None:
    """Persist a log-derived energy where the tool supplied none."""
    energy = outcome.resolved_energy_hartree

    if existing is not None:
        # A ``calc_sp_result`` row already exists but carries a NULL energy
        # (the tool sent ``sp_result`` with no value). Fill it in place —
        # this supplies the missing value, it does not overwrite a reported
        # one, so the "filled" warning is accurate.
        existing.electronic_energy_hartree = energy
        _restamp_dependents(session, calculation)
        return outcome.warning

    # No row yet — insert one inside a SAVEPOINT so a concurrent uploader
    # racing to fill the same energy-less calculation (PK is
    # ``calculation_id``) cannot poison the outer transaction with a
    # duplicate-key violation; the loser simply skips the fill.
    savepoint = session.begin_nested()
    try:
        session.add(
            CalculationSPResult(
                calculation=calculation,
                electronic_energy_hartree=energy,
            )
        )
        session.flush()
    except Exception as exc:
        # The concurrent-duplicate ``IntegrityError`` is the expected case,
        # but the ``except`` is deliberately wider. A savepoint whose failure
        # is not rolled back leaves the transaction aborted, and the hook's
        # outer safety net would then hide that until the caller's COMMIT.
        # Whatever went wrong, undoing the fill is the correct response.
        savepoint.rollback()
        session.expire(calculation, ["sp_result"])
        if not isinstance(exc, IntegrityError):
            logger.warning(
                "sp_energy fill skipped for calculation id=%s (%s)",
                calculation.id,
                type(exc).__name__,
                exc_info=exc,
            )
        return None
    _restamp_dependents(session, calculation)
    return outcome.warning


def _restamp_dependents(session: Session, calculation: Calculation) -> None:
    """A stored energy changes a record's basis: derive it again for the records citing the calculation.

    It can also weaken one (a newly counted energy names another conformer), so an approved record is kept as it
    is rather than refusing the energy.
    """
    recheck_dependents_of_calculations(session, [calculation.id], losses=[])
