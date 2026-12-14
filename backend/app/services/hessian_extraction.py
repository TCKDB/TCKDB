"""Upload-side hook: extract and store a calculation's Cartesian Hessian.

Sibling of :mod:`app.services.sp_energy_extraction`. That hook reconciles a
scalar single-point energy from an output log; this one recovers the full
symmetric ``3N×3N`` Cartesian force-constant matrix and stores its packed
lower triangle on :class:`~app.db.models.calculation.CalculationHessian`, in
native hartree/bohr² units (no SI conversion — see
:mod:`app.services.hessian_parsing`).

**Fill-when-absent only.** If the calculation already has a ``calc_hessian``
row, the hook does nothing. There is no full-matrix verify/mismatch path in
v1 (deferred).

**Where it runs:** every path that persists a Hessian-bearing artifact — the
dedicated artifacts route (``POST /calculations/{id}/artifacts``) and
artifacts attached *inline* through the contribution-bundle workflows
(``computed_species`` / ``computed_reaction``). Gaussian, Molpro and Q-Chem output
logs (``kind='output_log'``, matrix in the log) and ORCA ``.hess`` files
(``kind='hessian'``, no program banner) are handled; the ORCA path is
dispatched by artifact *kind* because a ``.hess`` cannot be sniffed by
content.

**Geometry binding (the crux).** A Hessian is meaningless without the exact
geometry, atom ordering, and orientation it was computed at, so
``geometry_id`` is mandatory. The hook binds it to the calculation's single
resolved *input* geometry and refuses to store when that binding is
ambiguous: it requires exactly one input geometry and that the geometry's
atom count matches the parsed matrix dimension. Zero or several input
geometries, a missing geometry, or a ``natoms`` mismatch all mean *skip*
rather than risk binding a Hessian to the wrong geometry.

When the artifact records its own atomic frame (ORCA ``.hess`` ``$atoms``, a Gaussian archive block, a Q-Chem log), a
frame that matches the bound geometry in the lab frame is bound as it is. One that differs on coordinates alone is
centred and fitted by a proper rotation (a reflection is never applied); if every atom then lies within
:data:`_RIGID_ALIGNMENT_ATOL_ANGSTROM` of the bound geometry, the matrix is rotated into the bound frame and stored,
and the depositor is told with ``hessian_frame_aligned_to_input_geometry``. Anything else is refused as before.

**Composition and isotopes.** The bound geometry is also held to the
calculation's subject: the same two checks every geometry link gets run before
the row is written, because ``hessian_reanalysis`` takes its masses from this
geometry. A refusal is not an upload failure -- it takes this hook's ordinary
failure path (savepoint rolled back, warning logged, no ``calc_hessian`` row),
so the artifact is stored and the Hessian is simply not.

**Best-effort and never raises.** Artifact upload is canonical and must not
be aborted by an extraction failure — the whole body is wrapped so any
error is logged and swallowed, matching the sibling energy hook.

**Telling the depositor.** When the hook located a Hessian (or was handed
a file whose whole purpose is to be one) and still stored nothing, it returns a
warn-tier :class:`UploadWarning` naming why, as the sibling hooks do. These are
their own codes (``hessian_not_stored_*``), not the geometry-link block codes
reused as warnings, so the refuse-versus-warn split stays clean. A log whose
frequency job prints no readable matrix warns ``hessian_not_stored_unparseable``
with ``log_prints_no_hessian`` (Q-Chem by its job type, Gaussian by its route,
Molpro by its deck; a composite route without ``freq`` states no frequency job).
An ORCA output log, which never holds the matrix, a log with no frequency job and
a log of an unrecognised program say nothing, and neither does losing a race to
a concurrent uploader that stored the same Hessian.

Three more cases are named: a ``kind='hessian'`` file sent to a
calculation that is not a ``freq`` (it exists to carry a matrix, and the
calculation-type gate needs no parse to say so); a log that carries the
program's force-constant marker but yields no matrix (a truncated block, or
the Gaussian ``opt`` + large molecule case the parser skips on purpose); and
an artifact whose bound geometry the composition or isotope guards refuse.
One case stays silent on purpose: an ``output_log`` sent to an ``opt`` or
``sp``. The usual producer sends one combined ``opt freq`` log for both
calculations, so the Hessian is stored from the ``freq`` copy and a warning on
the ``opt`` copy would only be noise.

**Channel.** Everywhere else the composition and isotope guards *refuse* the
request with the block code (HTTP 422). Here they surface as the warning
``hessian_not_stored_geometry_mismatch`` and the block code is carried as
``context.refusal_code`` (and named in the sentence), because this hook is
best-effort and must never fail the upload.
That divergence is recorded in the scientific check register (entry 10).
"""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.api.error_contract import CodedValueError
from app.chemistry.rigid_frame_alignment import FrameAlignment, align_frame, rotate_cartesian_hessian
from app.db.models.calculation import (
    Calculation,
    CalculationHessian,
    CalculationInputGeometry,
)
from app.db.models.common import ArtifactKind, CalculationType
from app.db.models.geometry import Geometry, GeometryAtom
from app.schemas.fragments.artifact import ArtifactIn
from app.services.best_effort import isolated_best_effort
from app.services.calc_isotopes import assert_isotopes
from app.services.calculation_geometry_composition import (
    assert_calculation_geometry_composition,
)
from app.services.ess_software_detection import detect_software_from_text
from app.services.gaussian_archive_hessian import read_gaussian_archive_hessian
from app.services.hessian_parsing import (
    GAUSSIAN_HESSIAN_MARKER,
    MOLPRO_HESSIAN_MARKER,
    REASON_BLOCK_UNREADABLE,
    REASON_NO_HESSIAN,
    ParsedHessian,
    parse_hessian_from_artifact,
)
from app.services.output_log_coverage import note_output_log_reported

logger = logging.getLogger(__name__)

#: Warn-tier codes for a Hessian the hook found but did not store.
W_HESSIAN_NOT_STORED_GEOMETRY_MISMATCH = "hessian_not_stored_geometry_mismatch"
W_HESSIAN_NOT_STORED_NO_UNIQUE_INPUT_GEOMETRY = "hessian_not_stored_no_unique_input_geometry"
W_HESSIAN_NOT_STORED_UNPARSEABLE = "hessian_not_stored_unparseable"
W_HESSIAN_NOT_STORED_FAILED = "hessian_not_stored_failed"
W_HESSIAN_NOT_STORED_NOT_FREQUENCY = "hessian_not_stored_not_frequency_calculation"
#: Info-tier code for a stored Hessian that was rotated into the bound geometry's frame. Not ``hessian_not_stored_*``:
#: that prefix selects the refusals and the warnings retired when a Hessian is stored.
W_HESSIAN_FRAME_ALIGNED = "hessian_frame_aligned_to_input_geometry"

_FIELD = "artifacts"
#: SQLSTATE of a unique-key violation: losing the race to store the same calculation's Hessian.
_UNIQUE_VIOLATION = "23505"


def _not_stored(code: str, filename: str, reason: str, field: str = _FIELD, **facts: object) -> UploadWarning:
    """The warning for a Hessian that was not stored, with a ``reason`` token and the facts it rests on.

    ``field`` locates the artifact: ``artifacts`` on the standalone route, and
    ``calculations['<key>'].artifacts`` inside a bundle, where a bare
    ``artifacts`` would not say which calculation.
    """
    return UploadWarning.from_code(
        field=field,
        code=code,
        context={"reason": reason, **facts, "depositor_supplied": {"artifact_filename": filename}},
    )


@dataclass(frozen=True)
class _Outcome:
    """What a completed extraction attempt concluded.

    Always returned by the work function, so the isolating wrapper's ``None``
    can only mean the attempt itself failed.
    """

    warning: UploadWarning | None = None

#: Artifact kinds that can carry a Cartesian Hessian: Gaussian, Molpro and Q-Chem output
#: logs, and the ORCA ``.hess`` file.
_HESSIAN_ARTIFACT_KINDS = (ArtifactKind.output_log, ArtifactKind.hessian)

#: Calculation types a Hessian legitimately comes from. Restricted to
#: ``freq`` on purpose: a ``freq`` calc's input geometry IS the frame the
#: force-constant matrix was evaluated at, so the binding is sound. ``opt`` is
#: deliberately excluded — an opt calc's input geometry is the *pre*-opt
#: guess, but the FC matrix in an ``opt freq`` log is printed at the
#: *converged* geometry. The atom count would match trivially, so admitting
#: ``opt`` is exactly the case that would bind a Hessian to the wrong
#: geometry. (A pure ``opt`` with no freq has no matrix and no input-geometry
#: link anyway, so nothing useful is lost.)
_HESSIAN_CALC_TYPES = (CalculationType.freq,)

#: Absolute per-component tolerance (Angstrom) for the lab-frame cross-check of an artifact's own frame (ORCA, Gaussian,
#: Q-Chem). Only loose enough to absorb coordinate rounding.
_COORD_ATOL_ANGSTROM = 1e-2

#: Largest per-atom distance (Angstrom) between the aligned artifact frame and the bound geometry for the two to count
#: as one structure in two orientations. Far below the lab-frame tolerance, so a real geometry difference is not a rotation.
_RIGID_ALIGNMENT_ATOL_ANGSTROM = 1e-3


def try_extract_hessian_from_artifact_upload(
    session: Session,
    calculation: Calculation,
    artifact_in: ArtifactIn,
    *,
    field: str = _FIELD,
    written_by: int | None = None,
    takes_input_geometry: bool = True,
) -> UploadWarning | None:
    """Extract and store a Cartesian Hessian from an uploaded artifact.

    Runs immediately after the matching ``CalculationArtifact`` row has been
    persisted, decoding bytes from the in-memory base64 payload so no
    object-storage round-trip is needed. Returns an :class:`UploadWarning`
    when a Hessian was found but not stored (see the module docstring), or
    ``hessian_frame_aligned_to_input_geometry`` when the matrix was stored after
    being rotated into the bound frame, else ``None``; it never raises.

    ``takes_input_geometry`` is ``False`` on a route whose calculations cannot carry an input geometry: a Hessian
    it cannot bind is then refused with a reason that says so, not one the depositor could act on.

    ``kind`` is compared by value across the ``tckdb_schemas`` / ORM enum
    boundary (both are ``(str, Enum)`` with identical members), matching the
    sibling energy hook.

    Isolation is via :func:`isolated_best_effort`, not a bare catch-all. A
    database error swallowed without a ``ROLLBACK TO SAVEPOINT`` leaves the
    transaction aborted, so the previous ``except Exception`` converted a
    loud, immediate failure into a silent one that resurfaced at the caller's
    ``COMMIT`` — where it takes the artifact upload with it.
    """
    if artifact_in.kind not in _HESSIAN_ARTIFACT_KINDS:
        return None
    if calculation.type not in _HESSIAN_CALC_TYPES:
        if artifact_in.kind == ArtifactKind.hessian:
            # A file sent as a Hessian exists to carry a matrix; no parse is needed to say it was not stored.
            return _not_stored(
                W_HESSIAN_NOT_STORED_NOT_FREQUENCY,
                artifact_in.filename,
                "not_frequency_calculation",
                field,
                calculation_type=calculation.type.value,
            )
        return None

    outcome = isolated_best_effort(
        session,
        lambda: _extract_and_store(session, calculation, artifact_in, field, written_by, takes_input_geometry),
        what=f"hessian extraction for artifact '{artifact_in.filename}'",
    )
    if outcome is None or (outcome.warning is not None and outcome.warning.code != W_HESSIAN_FRAME_ALIGNED):
        note_output_log_reported(session, calculation.id, "hessian")
    if outcome is None:
        # The attempt itself failed and was rolled back (logged by the wrapper).
        return _not_stored(W_HESSIAN_NOT_STORED_FAILED, artifact_in.filename, "read_failed", field)
    return outcome.warning


def _extract_and_store(
    session: Session,
    calculation: Calculation,
    artifact_in: ArtifactIn,
    field: str = _FIELD,
    written_by: int | None = None,
    takes_input_geometry: bool = True,
) -> _Outcome:
    # Fill-when-absent: never overwrite an existing Hessian.
    if calculation.hessian is not None:
        return _Outcome()

    try:
        content = base64.b64decode(artifact_in.content_base64, validate=True)
    except (binascii.Error, ValueError):
        # Should not happen — pass-1 validation already decoded successfully.
        logger.warning(
            "hessian extraction skipped: artifact '%s' could not be "
            "base64-decoded",
            artifact_in.filename,
        )
        return _Outcome()

    text = content.decode("utf-8", errors="replace")

    from_hess_file = artifact_in.kind == ArtifactKind.hessian
    parsed = parse_hessian_from_artifact(text, from_hess_file=from_hess_file)
    if parsed is None:
        if from_hess_file:
            # A ``.hess`` exists to carry a matrix; an output log usually does not.
            return _Outcome(
                _not_stored(W_HESSIAN_NOT_STORED_UNPARSEABLE, artifact_in.filename, "sent_as_hessian", field)
            )
        reason = _log_without_matrix_reason(text)
        if reason is not None:
            return _Outcome(_not_stored(W_HESSIAN_NOT_STORED_UNPARSEABLE, artifact_in.filename, reason, field))
        return _Outcome()

    geometry_id, refusal, alignment = _resolve_input_geometry_id(
        session, calculation, parsed, artifact_in.filename, field, takes_input_geometry
    )
    if geometry_id is None:
        return _Outcome(refusal)

    if alignment is not None:
        parsed = replace(
            parsed,
            lower_triangle_hartree_bohr2=rotate_cartesian_hessian(
                parsed.lower_triangle_hartree_bohr2, parsed.natoms, alignment.rotation
            ),
        )
    stored, warning = _insert(session, calculation, geometry_id, parsed, artifact_in.filename, field, written_by)
    if stored and alignment is not None:
        warning = _aligned_warning(alignment, artifact_in.filename, field)
    return _Outcome(warning)


def _log_without_matrix_reason(text: str) -> str | None:
    """Why an output log that yielded no matrix says so, or ``None`` when it has nothing to say.

    A printed force-constant block that gave no complete matrix is a truncated or declined block. A log with no block
    answers only when its frequency job is stated: Gaussian by its route, Molpro by its deck, Q-Chem by its job type.
    ORCA keeps the matrix in the ``.hess``, so its log, and any log with no frequency job, says nothing.
    """
    if GAUSSIAN_HESSIAN_MARKER in text or MOLPRO_HESSIAN_MARKER in text:
        return REASON_BLOCK_UNREADABLE
    software = detect_software_from_text(text)
    if software == "qchem":
        from app.services.qchem_parameter_parser import read_hessian

        return read_hessian(text).reason
    if software == "gaussian":
        archive = read_gaussian_archive_hessian(text).reason
        if archive is not None:
            return archive
        return REASON_NO_HESSIAN if _gaussian_states_frequency_job(text) else None
    if software == "molpro":
        from app.services.molpro_parameter_parser import deck_runs_frequencies

        return REASON_NO_HESSIAN if deck_runs_frequencies(text) else None
    return None


def _gaussian_states_frequency_job(text: str) -> bool:
    from app.services.gaussian_parameter_parser import all_route_texts
    from app.services.parameter_reconciliation import _route_job_keywords

    return any("freq" in _route_job_keywords(route) for route in all_route_texts(text))


def _resolve_input_geometry_id(
    session: Session,
    calculation: Calculation,
    parsed: ParsedHessian,
    filename: str,
    field: str = _FIELD,
    takes_input_geometry: bool = True,
) -> tuple[int | None, UploadWarning | None, FrameAlignment | None]:
    """Return ``(geometry_id, None, alignment)`` to bind, or ``(None, warning, None)`` if binding is unsafe.

    ``alignment`` is ``None`` when the artifact's frame is the bound geometry's, else the rotation that carries the
    matrix into it.

    Conservative: requires exactly one input geometry for the calculation and
    that its atom count matches the parsed matrix dimension. Queries the rows
    directly (after a flush) rather than trusting the ORM relationship cache,
    so it is correct on the bundle workflows too — there input geometries are
    attached to the pending session just before this hook runs.
    """
    session.flush()
    input_geometry_ids = session.scalars(
        select(CalculationInputGeometry.geometry_id).where(
            CalculationInputGeometry.calculation_id == calculation.id
        )
    ).all()

    if len(input_geometry_ids) != 1:
        logger.info(
            "hessian extraction skipped: calculation has %d input "
            "geometries (need exactly one to bind unambiguously)",
            len(input_geometry_ids),
        )
        if not takes_input_geometry:
            return None, _not_stored(
                W_HESSIAN_NOT_STORED_NO_UNIQUE_INPUT_GEOMETRY, filename, "route_takes_no_input_geometry", field
            ), None
        return None, _not_stored(
            W_HESSIAN_NOT_STORED_NO_UNIQUE_INPUT_GEOMETRY,
            filename,
            "input_geometry_count",
            field,
            input_geometries=len(input_geometry_ids),
        ), None

    geometry_id = input_geometry_ids[0]
    geometry = session.get(Geometry, geometry_id)
    if geometry is None:
        logger.info("hessian extraction skipped: input geometry not found")
        return None, _not_stored(W_HESSIAN_NOT_STORED_NO_UNIQUE_INPUT_GEOMETRY, filename, "geometry_not_found", field), None

    if geometry.natoms != parsed.natoms:
        logger.info(
            "hessian extraction skipped: input geometry has %d atoms but the "
            "parsed matrix implies %d -- refusing to bind a mismatched Hessian",
            geometry.natoms,
            parsed.natoms,
        )
        return None, _not_stored(
            W_HESSIAN_NOT_STORED_GEOMETRY_MISMATCH,
            filename,
            "atom_count",
            field,
            matrix_atoms=parsed.natoms,
            geometry_atoms=geometry.natoms,
        ), None

    # Decisive orientation check: when the artifact records its own atomic frame, the matrix is only valid for that
    # frame. An atom-count match against a different molecule or orientation is otherwise undetectable.
    alignment = None
    if parsed.reference_coords_angstrom is not None:
        atoms = session.scalars(
            select(GeometryAtom).where(GeometryAtom.geometry_id == geometry_id).order_by(GeometryAtom.atom_index)
        ).all()
        if not _frame_matches(atoms, parsed.reference_coords_angstrom):
            alignment, facts = _align_frames(atoms, parsed.reference_coords_angstrom)
            if alignment is None:
                logger.info(
                    "hessian extraction skipped: the artifact's atomic frame does not match the bound input "
                    "geometry -- refusing to bind a Hessian computed at a different geometry"
                )
                return None, _not_stored(W_HESSIAN_NOT_STORED_GEOMETRY_MISMATCH, filename, "frame", field, **facts), None

    return geometry_id, None, alignment


def _same_atoms(atoms: Sequence[GeometryAtom], reference: Sequence[tuple[str, float, float, float]]) -> bool:
    """True if the bound geometry lists the artifact frame's elements in the same order."""
    return len(atoms) == len(reference) and all(
        atom.element.strip().lower() == element.strip().lower()
        for atom, (element, _x, _y, _z) in zip(atoms, reference, strict=True)
    )


def _frame_matches(atoms: Sequence[GeometryAtom], reference: Sequence[tuple[str, float, float, float]]) -> bool:
    """True if the bound geometry's atoms match the artifact's frame as it is.

    Compares element (case-insensitive) and Cartesian coordinates in atom order within :data:`_COORD_ATOL_ANGSTROM`.
    Order matters: the artifact's atom ordering is the calculation's, which is preserved into the stored geometry.
    """
    if not _same_atoms(atoms, reference):
        return False
    return all(
        abs(atom.x - x) <= _COORD_ATOL_ANGSTROM
        and abs(atom.y - y) <= _COORD_ATOL_ANGSTROM
        and abs(atom.z - z) <= _COORD_ATOL_ANGSTROM
        for atom, (_element, x, y, z) in zip(atoms, reference, strict=True)
    )


def _align_frames(
    atoms: Sequence[GeometryAtom], reference: Sequence[tuple[str, float, float, float]]
) -> tuple[FrameAlignment | None, dict[str, object]]:
    """Fit the artifact frame onto the bound geometry by a proper rotation.

    Returns ``(alignment, {})`` when every atom lies within :data:`_RIGID_ALIGNMENT_ATOL_ANGSTROM`, else
    ``(None, facts)`` with the residual and whether a mirror image would have fitted, for the refusal. Elements and
    order must already agree; when they do not, only the tolerance is given.
    """
    if not _same_atoms(atoms, reference):
        return None, {"tolerance_angstrom": _RIGID_ALIGNMENT_ATOL_ANGSTROM}
    bound = np.array([[atom.x, atom.y, atom.z] for atom in atoms], dtype=float)
    artifact = np.array([[x, y, z] for _element, x, y, z in reference], dtype=float)
    fit = align_frame(artifact, bound, atol=_RIGID_ALIGNMENT_ATOL_ANGSTROM)
    if fit.max_deviation_angstrom <= _RIGID_ALIGNMENT_ATOL_ANGSTROM:
        return fit, {}
    return None, {
        "aligned_max_deviation_angstrom": _sig3(fit.max_deviation_angstrom),
        "tolerance_angstrom": _RIGID_ALIGNMENT_ATOL_ANGSTROM,
        "reflection": fit.mirror_fits,
    }


def _sig3(value: float) -> float:
    return float(f"{value:.3g}")


def _aligned_warning(alignment: FrameAlignment, filename: str, field: str) -> UploadWarning:
    """The warning for a Hessian stored after its matrix was rotated into the bound geometry's frame."""
    return UploadWarning.from_code(
        field=field,
        code=W_HESSIAN_FRAME_ALIGNED,
        context={
            "rotation_angle_deg": round(alignment.angle_deg, 4),
            "max_deviation_angstrom": _sig3(alignment.max_deviation_angstrom),
            "rms_deviation_angstrom": _sig3(alignment.rms_deviation_angstrom),
            "tolerance_angstrom": _RIGID_ALIGNMENT_ATOL_ANGSTROM,
            "depositor_supplied": {"artifact_filename": filename},
        },
    )


def _insert(
    session: Session,
    calculation: Calculation,
    geometry_id: int,
    parsed: ParsedHessian,
    filename: str,
    field: str = _FIELD,
    written_by: int | None = None,
) -> tuple[bool, UploadWarning | None]:
    """Insert the ``calc_hessian`` row inside a SAVEPOINT; return ``(stored, warning)``.

    ``warning`` is set when the insert was refused; ``stored`` is false when it was refused or lost the race.

    A concurrent uploader racing to fill the same calculation (PK is
    ``calculation_id``) cannot poison the outer transaction with a
    duplicate-key violation; the loser simply skips.
    """
    savepoint = session.begin_nested()
    try:
        # Same composition and isotope claims as every other geometry link.
        # Inside the savepoint on purpose: a refusal takes the
        # existing path below -- roll back, log a warning, store nothing -- and
        # never fails the artifact upload. The geometry is normally the
        # calculation's own, already-checked input geometry, so this is a
        # backstop that also keeps the structural guard honest.
        assert_calculation_geometry_composition(
            session,
            calc=calculation,
            geometry_id=geometry_id,
            field="hessian_extraction",
        )
        assert_isotopes(
            session,
            calc=calculation,
            geometry_id=geometry_id,
            field="hessian_extraction",
        )
        session.add(
            CalculationHessian(
                calculation=calculation,
                geometry_id=geometry_id,
                natoms=parsed.natoms,
                lower_triangle_hartree_bohr2=parsed.lower_triangle_hartree_bohr2,
                source=parsed.source,
                parser_name=parsed.parser.name,
                parser_version=str(parsed.parser.version),
            )
        )
        session.flush()
    except Exception as exc:
        # Wider than the concurrent-duplicate ``IntegrityError`` this was
        # written for: a savepoint whose failure is not rolled back leaves the
        # transaction aborted, and the caller's safety net would then hide
        # that until COMMIT. Undoing the insert is right regardless of cause.
        savepoint.rollback()
        session.expire(calculation, ["hessian"])
        if isinstance(exc, IntegrityError) and getattr(exc.orig, "sqlstate", None) == _UNIQUE_VIOLATION:
            # A concurrent uploader stored this calculation's Hessian first. Any other integrity error
            # (a check constraint, say) is a failure to store and falls through to the warning below.
            return False, None
        logger.warning(
            "hessian insert skipped for calculation id=%s (%s)",
            calculation.id,
            type(exc).__name__,
            exc_info=exc,
        )
        if isinstance(exc, CodedValueError):
            return False, _not_stored(
                W_HESSIAN_NOT_STORED_GEOMETRY_MISMATCH,
                filename,
                "species_contradiction",
                field,
                refusal_code=exc.code,
            )
        return False, _not_stored(W_HESSIAN_NOT_STORED_FAILED, filename, "store_failed", field)
    else:
        # Outside the guarded block: a failure here fails the request.
        from app.services.artifact_warning_recheck import retire_hessian_not_stored_warnings

        retire_hessian_not_stored_warnings(session, calculation.id, written_by=written_by)
        return True, None
