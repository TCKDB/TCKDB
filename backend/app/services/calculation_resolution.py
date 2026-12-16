from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Iterable

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session
from sqlalchemy.sql import ColumnElement
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.enums import StationaryPointKind
from tckdb_schemas.fragments.calculation import (
    CALCULATION_SOFTWARE_RELEASE_REQUIRED,
    assert_assembled_not_primary,
    assert_composite_calculation_shape,
    assert_composite_result_matches_type,
)
from tckdb_schemas.fragments.version import ParserStamp
from tckdb_schemas.sp_energy_components import check_sp_energy_components
from tckdb_schemas.stationary_point import (
    W_MINIMUM_IMAGINARY_MODES_BELOW_TAU,
    has_structural_flag,
)
from tckdb_schemas.structure_declarations import (
    W_STRUCTURE_DECLARATION_INVALID,
    ActualProtocolDeclaration,
)

from app.api.error_contract import CodedValueError
from app.chemistry.basis_set_names import basis_identity_key
from app.chemistry.dispersion_names import level_identity_keys
from app.chemistry.lot_component_names import component_identity_key
from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationConstraint,
    CalculationDependency,
    CalculationFreqMode,
    CalculationFreqResult,
    CalculationHessian,
    CalculationInputGeometry,
    CalculationIRCPoint,
    CalculationIRCResult,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationParameter,
    CalculationParameterVocab,
    CalculationPathSearchPoint,
    CalculationPathSearchResult,
    CalculationSCFStability,
    CalculationSPEnergyComponent,
    CalculationSpinDiagnostic,
    CalculationSPResult,
    CalculationWavefunctionDiagnostic,
)
from app.db.models.common import (
    ArtifactKind,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationRecordKind,
    CalculationType,
    CompositeAssembly,
    IRCDirection,
    ParameterSource,
    ParameterStatementKind,
    SoftwareReconciliationStatus,
    SubmissionRecordType,
)
from app.db.models.execution_environment import ExecutionEnvironmentManifest
from app.db.models.geometry import Geometry
from app.db.models.level_of_theory import LevelOfTheory, LevelOfTheoryMerge
from app.db.models.software import SoftwareRelease
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.entities.calculation import CalculationCreateResolved
from app.schemas.fragments.calculation import (
    CalculationCreateRequest,
    CalculationParameterObservation,
    CalculationWithResultsPayload,
    IRCResultPayload,
    OutputGeometryEntry,
    PathSearchResultPayload,
)
from app.schemas.fragments.execution_environment import ExecutionEnvironmentManifestPayload
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.refs import (
    LevelOfTheoryRef,
    SoftwareReleaseRef,
    WorkflowToolReleaseRef,
)
from app.schemas.upload_warning import UploadWarning
from app.services.calc_isotopes import assert_isotopes
from app.services.calculation_geometry_composition import (
    assert_calculation_geometry_composition,
)
from app.services.calculation_levels import geometries_are_one_structure
from app.services.calculation_scan_resolution import persist_calculation_scan
from app.services.composite_result_resolution import persist_composite_result
from app.services.composite_scheme_resolution import ensure_named_method_binding, resolve_declared_scheme_level
from app.services.deposit_warnings import note_warning_subject
from app.services.execution_environment_integrity import manifest_integrity_evidence
from app.services.geometry_resolution import resolve_geometry_payload
from app.services.literature_resolution import resolve_or_create_literature
from app.services.public_refs import workflow_tool_public_ref
from app.services.software_reconciliation import (
    SoftwareReconciliationResult,
    parsed_dict_to_ref,
    reconcile_software_provenance,
)
from app.services.software_resolution import (
    resolve_software_release_ref,
    workflow_tool_named_as_ess,
)


class ExecutionEnvironmentManifestIntegrityError(ValueError):
    """A stored manifest does not faithfully represent its content digest."""


def _validate_execution_environment_manifest(
    manifest: ExecutionEnvironmentManifest,
    *,
    payload: ExecutionEnvironmentManifestPayload,
    digest: str,
    software_release_id: int,
    workflow_tool_release_id: int | None,
) -> ExecutionEnvironmentManifest:
    """Fail closed unless every stored projection matches the typed payload."""
    valid, _ = manifest_integrity_evidence(
        manifest,
        expected_payload=payload,
        expected_software_release_id=software_release_id,
        expected_workflow_tool_release_id=workflow_tool_release_id,
    )
    if not valid or manifest.content_digest != digest:
        raise ExecutionEnvironmentManifestIntegrityError(
            "stored execution-environment manifest does not match its canonical content digest"
        )
    return manifest


def _null_safe_equals(column: ColumnElement, value: str | None) -> ColumnElement[bool]:
    """Build a nullable equality predicate for dedupe lookups.

    :param column: SQLAlchemy column expression to compare.
    :param value: Candidate value, possibly ``None``.
    :returns: ``column IS NULL`` when ``value`` is ``None``, otherwise ``column = value``.
    """

    return column.is_(None) if value is None else column == value


def _level_of_theory_hash(ref: LevelOfTheoryRef) -> str:
    """Compute the canonical level-of-theory hash used for dedupe.

    Basis-set names enter the hash through
    :func:`~app.chemistry.basis_set_names.basis_identity_key`,
    so ``def2-tzvp`` and ``Def2TZVP`` are one level of theory, and the method
    through :func:`~app.chemistry.method_names.method_identity_key` (with its
    curated aliases), so ``CCSD(T)-F12`` and
    ``ccsd(t)-f12`` are too, and so are ``wb97x-d`` and ``wb97xd``. Dispersion,
    solvent and solvent-model names go through
    :func:`~app.chemistry.lot_component_names.component_identity_key`, so ``D3BJ`` and ``d3bj`` are one. The
    dispersion column has its own
    curated aliases (``gd3bj``, ``EmpiricalDispersion=GD3BJ``), and a
    recognised dispersion folded into the method (``b3lyp-d3bj``) moves into
    the dispersion key (:func:`~app.chemistry.dispersion_names.level_identity_keys`).
    The row still stores every name verbatim. There is no free-text ``keywords`` in the identity: the four method
    qualifiers (core treatment, relativistic Hamiltonian, PNO truncation, RI approximation) join it only when stated.

    A user-built composite scheme has no hash here: its hash is over the
    scheme's definition, which needs the input levels resolved
    (:func:`~app.services.composite_scheme_resolution.declared_scheme_lot_hash`).
    Its payload is ``{"composite_scheme": <hash>}``, which can never equal this
    function's payload because this one always has a ``"method"`` key.

    :param ref: Upload-facing level-of-theory reference.
    :returns: SHA-256 hash of the canonicalized level-of-theory payload.
    :raises ValueError: when ``ref`` names a ``composite_scheme`` instead of a method.
    """

    payload = _level_of_theory_payload(ref)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


#: Typed method qualifiers that join the hash only when stated (``core_treatment`` is handled beside them).
_METHOD_QUALIFIERS = ("relativistic_hamiltonian", "pno_truncation", "ri_approximation")


def _level_of_theory_payload(ref: LevelOfTheoryRef) -> dict[str, object]:
    """The canonical payload :func:`_level_of_theory_hash` hashes.

    Split out so a test can state, of every payload this function builds, that it
    has a ``"method"`` key -- the property that keeps a declared composite scheme's
    ``{"composite_scheme": ...}`` payload from ever colliding with it.
    """

    if getattr(ref, "composite_scheme", None) is not None or ref.method is None:
        raise ValueError(
            "a level of theory that names a composite_scheme has no method hash; resolve it with "
            "resolve_level_of_theory_ref, which hashes the scheme's definition"
        )
    method_key, dispersion_key = level_identity_keys(ref.method, ref.dispersion)
    payload = {
        "method": method_key,
        "basis": basis_identity_key(ref.basis),
        "aux_basis": basis_identity_key(ref.aux_basis),
        "cabs_basis": basis_identity_key(ref.cabs_basis),
        "dispersion": dispersion_key,
        "solvent": component_identity_key(ref.solvent),
        "solvent_model": component_identity_key(ref.solvent_model),
        # Spin treatment is part of LOT identity. NULL folds to
        # "unknown" in the hash so a row that omits it and a row that says
        # "unknown" are the same level of theory.
        "spin_treatment": (
            getattr(ref.spin_treatment, "value", ref.spin_treatment)
            or "unknown"
        ),
    }
    # Core treatment (frozen-core vs all-electron) is identity only
    # when stated. A NULL adds no key, so a level that does not state it keeps
    # its hash. Do not fold NULL to a placeholder the way
    # spin_treatment does: that would re-key every row.
    core_treatment = getattr(ref.core_treatment, "value", ref.core_treatment)
    if core_treatment is not None:
        payload["core_treatment"] = core_treatment
    # The other method qualifiers follow the same rule: a stated value is identity, NULL adds no key.
    for name in _METHOD_QUALIFIERS:
        value = getattr(getattr(ref, name), "value", getattr(ref, name))
        if value is not None:
            payload[name] = value
    return payload


def spin_agnostic_level_key(ref: LevelOfTheoryRef | LevelOfTheory) -> dict[str, object]:
    """The level-of-theory identity payload without ``spin_treatment``.

    Derived from :func:`_level_of_theory_payload`, so a field added to the hash is compared
    automatically. Used to compare a kinetics record's declared energy level with its linked
    energies, where the spin treatment is per species.
    """

    payload = _level_of_theory_payload(ref)
    payload.pop("spin_treatment")
    return payload


def find_workflow_tool_by_name(session: Session, name: str) -> WorkflowTool | None:
    """Return the workflow tool whose public ref equals the one *name* would be given."""

    return session.scalar(select(WorkflowTool).where(WorkflowTool.public_ref == workflow_tool_public_ref(name)))


def resolve_workflow_tool_release_ref(
    session: Session,
    ref: WorkflowToolReleaseRef | None,
) -> WorkflowToolRelease | None:
    """Resolve or create a workflow-tool release row.

    :param session: Active SQLAlchemy session.
    :param ref: Optional upload-facing workflow-tool release reference.
    :returns: Existing/new ``WorkflowToolRelease`` row, or ``None`` when omitted.
    """

    if ref is None:
        return None

    workflow_tool = find_workflow_tool_by_name(session, ref.name)
    if workflow_tool is None:
        try:
            with session.begin_nested():
                workflow_tool = WorkflowTool(name=ref.name)
                session.add(workflow_tool)
                session.flush()
        except IntegrityError as exc:
            workflow_tool = find_workflow_tool_by_name(session, ref.name)
            if workflow_tool is None:
                raise RuntimeError(
                    f"workflow tool {ref.name!r} violated a uniqueness constraint on insert but no matching row was found"
                ) from exc

    release = session.scalar(
        select(WorkflowToolRelease).where(
            WorkflowToolRelease.workflow_tool_id == workflow_tool.id,
            _null_safe_equals(WorkflowToolRelease.version, ref.version),
            _null_safe_equals(WorkflowToolRelease.git_commit, ref.git_commit),
        )
    )
    if release is None:
        try:
            with session.begin_nested():
                release = WorkflowToolRelease(
                    workflow_tool_id=workflow_tool.id,
                    version=ref.version,
                    git_commit=ref.git_commit,
                    release_date=ref.release_date,
                    notes=ref.notes,
                )
                session.add(release)
                session.flush()
        except IntegrityError:
            release = session.scalar(
                select(WorkflowToolRelease).where(
                    WorkflowToolRelease.workflow_tool_id == workflow_tool.id,
                    _null_safe_equals(WorkflowToolRelease.version, ref.version),
                    _null_safe_equals(WorkflowToolRelease.git_commit, ref.git_commit),
                )
            )

    return release


def resolve_level_of_theory_ref(
    session: Session,
    ref: LevelOfTheoryRef,
) -> LevelOfTheory:
    """Resolve or create a level-of-theory row.

    :param session: Active SQLAlchemy session.
    A ref that carries a ``composite_scheme`` is a user-built recipe: it goes
    through :func:`~app.services.composite_scheme_resolution.resolve_declared_scheme_level`,
    which hashes the scheme's definition and binds the level to it.

    :param ref: Upload-facing level-of-theory reference.
    :returns: Existing or newly created ``LevelOfTheory`` row.
    """

    if getattr(ref, "composite_scheme", None) is not None:
        return resolve_declared_scheme_level(session, ref)
    lot_hash = _level_of_theory_hash(ref)
    # ``_level_of_theory_hash`` refused a ref with no method just above.
    assert ref.method is not None
    level_of_theory = session.scalar(
        select(LevelOfTheory).where(LevelOfTheory.lot_hash == lot_hash)
    )
    if level_of_theory is None:
        try:
            with session.begin_nested():
                level_of_theory = LevelOfTheory(
                    method=ref.method,
                    basis=ref.basis,
                    aux_basis=ref.aux_basis,
                    cabs_basis=ref.cabs_basis,
                    dispersion=ref.dispersion,
                    solvent=ref.solvent,
                    solvent_model=ref.solvent_model,
                    spin_treatment=ref.spin_treatment,
                    core_treatment=ref.core_treatment,
                    relativistic_hamiltonian=ref.relativistic_hamiltonian,
                    pno_truncation=ref.pno_truncation,
                    ri_approximation=ref.ri_approximation,
                    lot_hash=lot_hash,
                )
                session.add(level_of_theory)
                session.flush()
        except IntegrityError:
            level_of_theory = session.scalar(
                select(LevelOfTheory).where(LevelOfTheory.lot_hash == lot_hash)
            )

    # A merged row keeps its old hash so its ref still resolves. If a
    # spelling ever hashes to one, the calculation belongs on the row it was
    # merged into: the database refuses a calculation on a merged row.
    kept_id = session.scalar(
        select(LevelOfTheoryMerge.into_lot_id).where(
            LevelOfTheoryMerge.merged_lot_id == level_of_theory.id
        )
    )
    if kept_id is not None:
        level_of_theory = session.get(LevelOfTheory, kept_id)

    # A catalogued named composite method (CBS-QB3, G4, ...) is bound to its
    # recipe here, on the row resolution landed on. The hash is not touched.
    # Plain methods return without a query.
    ensure_named_method_binding(session, level_of_theory)

    return level_of_theory


def resolve_execution_environment_manifest(
    session: Session, payload: ExecutionEnvironmentManifestPayload | None
) -> ExecutionEnvironmentManifest | None:
    """Resolve one typed, canonical environment closure by its content digest."""
    if payload is None:
        return None
    software_release = resolve_software_release_ref(session, SoftwareReleaseRef(**payload.software_release.model_dump()))
    workflow_tool_release = resolve_workflow_tool_release_ref(
        session,
        WorkflowToolReleaseRef(**payload.workflow_tool_release.model_dump()) if payload.workflow_tool_release else None,
    )
    software_release_id = software_release.id
    workflow_tool_release_id = workflow_tool_release.id if workflow_tool_release else None
    canonical = payload.canonical_payload()
    digest = payload.content_digest()
    manifest = session.scalar(
        select(ExecutionEnvironmentManifest).where(ExecutionEnvironmentManifest.content_digest == digest)
    )
    if manifest is not None:
        return _validate_execution_environment_manifest(
            manifest,
            payload=payload,
            digest=digest,
            software_release_id=software_release_id, workflow_tool_release_id=workflow_tool_release_id,
        )
    # Entering a savepoint can flush unrelated caller state.  Deliberately do
    # not catch that operation: only the explicit manifest INSERT below is a
    # digest-race candidate.
    insert_error: IntegrityError | None = None
    with session.begin_nested():
        manifest = ExecutionEnvironmentManifest(
            schema_name=payload.schema_name, schema_version=payload.schema_version, content_digest=digest,
            runtime_kind=payload.runtime_kind, runtime_locator=payload.runtime_locator,
            executable_locator=payload.executable_locator, closure_json=canonical["closure"],
            software_release_id=software_release_id, workflow_tool_release_id=workflow_tool_release_id,
            canonical_json=canonical,
        )
        session.add(manifest)
        try:
            session.flush()
        except IntegrityError as exc:
            insert_error = exc
    if insert_error is None:
        return _validate_execution_environment_manifest(
            manifest,
            payload=payload,
            digest=digest,
            software_release_id=software_release_id, workflow_tool_release_id=workflow_tool_release_id,
        )
    original = insert_error.orig
    if not (
        getattr(original, "sqlstate", None) == "23505"
        and getattr(getattr(original, "diag", None), "constraint_name", None)
        == "uq_execution_environment_manifest_content_digest"
    ):
        raise insert_error
    winner = session.scalar(select(ExecutionEnvironmentManifest).where(ExecutionEnvironmentManifest.content_digest == digest))
    if winner is None:
        raise insert_error
    return _validate_execution_environment_manifest(
        winner,
        payload=payload,
        digest=digest,
        software_release_id=software_release_id, workflow_tool_release_id=workflow_tool_release_id,
    )


#: A calculation's ``software_release`` named a workflow tool.
E_CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL = "calculation_software_is_workflow_tool"


def refuse_workflow_tool_as_calculation_software(
    software_release: SoftwareReleaseRef | None,
) -> None:
    """Refuse a calculation whose declared software is a workflow tool.

    A calculation is one electronic-structure job, and its
    ``software_release`` names the program that ran it. Arkane runs no such
    job -- it reads the output of one -- so ``software_release.name=
    "Arkane"`` on a calculation is a category error this database cannot
    repair: the program that actually ran is simply absent. Workflow tools such as ARC (which
    orchestrates the jobs) and RMG (which generates mechanisms) are refused
    for the same reason (see ``software_resolution.WORKFLOW_TOOLS_NOT_ESS``).

    Refused rather than routed. Moving it to the calculation's
    ``workflow_tool_release`` would still leave the calculation naming no
    electronic-structure program, and silently rewriting a declared value is
    what software reconciliation exists to prevent. The refusal names both fixes so the
    depositor can make the one that is true.

    :param software_release: The declared software ref, or ``None``.
    :raises CodedValueError: when the name is a known workflow tool.
    """

    if software_release is None:
        return
    tool = workflow_tool_named_as_ess(software_release.name)
    if tool is None:
        return
    raise CodedValueError(
        E_CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL,
        f"software_release.name={software_release.name!r} names {tool}, a "
        "workflow tool, not the electronic-structure program that ran this "
        "calculation. Declare the program that produced the output (e.g. "
        f"Gaussian, ORCA, Molpro) as software_release, and put {tool} in "
        "workflow_tool_release if it orchestrated the job.",
        context={
            "field": "software_release.name",
            "declared_name": software_release.name,
            "workflow_tool": tool,
        },
    )


def stored_actual_protocol_declaration(declaration: ActualProtocolDeclaration | None) -> dict | None:
    """The form of a declared actual protocol that is stored on ``calculation``: JSON, ``None`` fields left out.

    ``None`` stays ``None`` (SQL NULL, "not stated"). A declaration that reached this seam without passing
    request validation (built with ``model_construct`` or ``model_copy``) is validated again here, so the stored
    form is always a readable version-1 declaration, and an unreadable one is refused with a code rather than
    stored.
    """
    if declaration is None:
        return None
    try:
        checked = ActualProtocolDeclaration.model_validate(declaration.model_dump(mode="json"))
    except ValueError as exc:
        raise CodedValueError(
            W_STRUCTURE_DECLARATION_INVALID,
            "actual_protocol_declaration is not a valid version-1 declaration; "
            "state at least one fact and a supported version.",
            context={"block": "actual_protocol_declaration"},
            message_prefix=False,
        ) from exc
    return checked.model_dump(mode="json", exclude_none=True)


def resolve_calculation_create_request(
    session: Session,
    request: CalculationCreateRequest,
) -> CalculationCreateResolved:
    """Resolve upload-facing calculation provenance into foreign-key ids.

    :param session: Active SQLAlchemy session.
    :param request: Upload-facing calculation create request.
    :returns: Internal resolved calculation payload with database ids.
    :raises CodedValueError: ``calculation_software_is_workflow_tool`` when
        ``software_release`` names a workflow tool (see
        :func:`refuse_workflow_tool_as_calculation_software`).
    """

    refuse_workflow_tool_as_calculation_software(request.software_release)
    if request.software_release is None and not request.software_optional:
        raise CodedValueError(
            CALCULATION_SOFTWARE_RELEASE_REQUIRED,
            "software_release is required: it names the program that produced this calculation's "
            "numbers. Only an assembled composite may omit it.",
            context={"field": "software_release", "calculation_type": request.type.value},
            message_prefix=False,
        )
    software_release = (
        None if request.software_release is None else resolve_software_release_ref(session, request.software_release)
    )
    workflow_tool_release = resolve_workflow_tool_release_ref(
        session, request.workflow_tool_release
    )
    level_of_theory = resolve_level_of_theory_ref(session, request.level_of_theory)
    environment = resolve_execution_environment_manifest(session, request.execution_environment)
    if environment is not None and (
        environment.software_release_id != (software_release.id if software_release else None)
        or environment.workflow_tool_release_id != (workflow_tool_release.id if workflow_tool_release else None)
    ):
        raise ExecutionEnvironmentManifestIntegrityError(
            "execution-environment manifest release bindings do not match calculation provenance"
        )

    return CalculationCreateResolved(
        type=request.type,
        species_entry_id=request.species_entry_id,
        transition_state_entry_id=request.transition_state_entry_id,
        software_release_id=software_release.id if software_release else None,
        workflow_tool_release_id=(
            workflow_tool_release.id if workflow_tool_release else None
        ),
        lot_id=level_of_theory.id,
        literature_id=request.literature_id,
        execution_environment_manifest_id=environment.id if environment else None,
        actual_protocol_declaration=stored_actual_protocol_declaration(request.actual_protocol_declaration),
        output_log_absence=request.output_log_absence,
    )


def persist_calculation(
    session: Session,
    resolved: CalculationCreateResolved,
    *,
    created_by: int | None = None,
) -> Calculation:
    """Persist a resolved calculation payload.

    :param session: Active SQLAlchemy session.
    :param resolved: Internal resolved calculation payload.
    :param created_by: Optional application user id for the created row.
    :returns: Newly created ``Calculation`` row.
    """

    calculation = Calculation(
        type=resolved.type,
        species_entry_id=resolved.species_entry_id,
        transition_state_entry_id=resolved.transition_state_entry_id,
        software_release_id=resolved.software_release_id,
        workflow_tool_release_id=resolved.workflow_tool_release_id,
        lot_id=resolved.lot_id,
        literature_id=resolved.literature_id,
        execution_environment_manifest_id=resolved.execution_environment_manifest_id,
        actual_protocol_declaration=resolved.actual_protocol_declaration,
        output_log_absence=resolved.output_log_absence,
        created_by=created_by,
    )
    session.add(calculation)
    session.flush()
    return calculation


# ---------------------------------------------------------------------------
# Software provenance reconciliation
# ---------------------------------------------------------------------------


def software_release_to_declared_ref(
    release: SoftwareRelease | None,
) -> SoftwareReleaseRef | None:
    """Reconstruct an upload-facing declared ref from a persisted release.

    Used by the parser seam, which only has the resolved
    ``calculation.software_release`` row rather than the original upload
    payload. Returns ``None`` when there is no release or no software name
    to compare against.

    :param release: Persisted ``SoftwareRelease`` row (may be ``None``).
    :returns: Equivalent ``SoftwareReleaseRef`` or ``None``.
    """

    if release is None:
        return None
    name = release.software.name if release.software is not None else None
    if not name:
        return None
    return SoftwareReleaseRef(
        name=name,
        version=release.version,
        revision=release.revision,
        build=release.build,
    )


def format_observed_banner(parsed_software: dict | None) -> str | None:
    """Render the parser-observed software dict into a compact banner string.

    Joins the meaningful non-empty fields (name, version, build,
    release date) into a single human-readable/queryable token. Returns
    ``None`` when the parser reported no software banner.
    """

    if not parsed_software:
        return None
    tokens = [
        str(parsed_software[key])
        for key in ("name", "version", "build", "release_date_raw")
        if parsed_software.get(key)
    ]
    banner = " ".join(tokens)
    return banner or None


def _format_declared_banner(declared_ref: SoftwareReleaseRef | None) -> str | None:
    """Render a declared ref into the same compact shape as the observed
    banner, for symmetric provenance. Only ever called on the correction
    path (see :func:`record_software_reconciliation`), so it is the one
    place ``calculation.declared_software_banner`` is written.
    """

    if declared_ref is None:
        return None
    tokens = [
        v
        for v in (declared_ref.name, declared_ref.version, declared_ref.build)
        if v
    ]
    banner = " ".join(tokens)
    return banner or None


#: Fires only on the correction path inside :func:`record_software_reconciliation`
#: -- a parsed artifact banner positively naming a different program than the
#: declared one. Distinct from the schema-level
#: ``software_release_name_looks_wrong`` warning (which fires with no
#: artifact evidence, at upload time, and never touches the row): this one
#: fires once an artifact actually settled the question and the row was
#: corrected, so the message reports what was *done*, not just what looks
#: suspicious.
W_SOFTWARE_IDENTITY_CORRECTED_FROM_ARTIFACT = (
    "software_release_identity_corrected_from_artifact"
)


def software_reconciliation_warning(
    result: SoftwareReconciliationResult | None,
) -> UploadWarning | None:
    """Build the depositor-facing warning for a software-identity correction.

    Pure function over :func:`record_software_reconciliation`'s return
    value: produces a warning exactly when that call took the correction
    branch (a *name* mismatch — not a version/revision/build-only
    mismatch, which stays silent here; the ordinary, much larger
    warning-free case). Kept separate from ``record_software_reconciliation``
    itself so callers that do not track an ``UploadWarning`` list (the
    calculation-creation seam, which calls it with ``parsed_software=None``
    and can never hit this branch) pay nothing for it.
    """

    if result is None or result.match_status != "mismatch":
        return None
    if "name" not in result.mismatches:
        return None
    declared_name, observed_name = result.mismatches["name"]
    return UploadWarning.from_code(
        field="software_release",
        code=W_SOFTWARE_IDENTITY_CORRECTED_FROM_ARTIFACT,
        context={
            "observed_software": observed_name,
            "depositor_supplied": {"declared_software": declared_name},
        },
    )


def record_software_reconciliation(
    session: Session,
    calculation: Calculation,
    *,
    declared_ref: SoftwareReleaseRef | None = None,
    parsed_software: dict | None = None,
) -> SoftwareReconciliationResult | None:
    """Reconcile declared vs observed software provenance onto a calculation.

    Runs :func:`reconcile_software_provenance` and persists the outcome on
    the ``calculation`` row (``software_reconciliation_status`` and, when a
    banner was observed, ``observed_software_banner``).

    This is **non-blocking provenance**, not a trust gate: nothing is ever
    rejected. Where a *declared field* is disagreed with (``version``,
    ``revision``, ``build``), the declared value still wins on
    ``software_release_id`` — the parser may have mis-read a banner and
    there is nothing else here to check it against.

    **Software identity:** when the parsed banner names a *different program*
    than the declared ``name``, the observed program is what actually
    ran — an artifact is real evidence; a producer can carry a stale
    or inherited software name (from a per-job-type version map, for example)
    into an unrelated job's release, which is not this database's business to
    fix. In that case
    ``software_release_id`` is repointed at the observed release and the
    declared string is preserved on ``calculation.declared_software_banner``
    rather than discarded. Use :func:`software_reconciliation_warning` to
    turn this into a depositor-facing warning.

    **A missing version is filled by re-pointing:** when the banner names the same program and supplies a
    version the declared release left NULL (:func:`banner_supplies_missing_
    version`), the calculation is re-pointed at the release the banner
    describes, resolved (get-or-create) from the exact version/revision/build
    tuple. The version-less row itself is never modified. Skipped for a
    calculation bound to an execution-environment manifest, which fixes its
    release. Every caller runs at ingest or on an unapproved calculation
    (the curator fill tool filters approved ones out first); the
    accepted-science trigger would refuse the UPDATE otherwise.

    A call with no banner after an earlier one recorded an observation
    changes nothing and returns ``None``.

    When ``declared_ref`` is omitted the declared side is reconstructed
    from ``calculation.software_release``, so the parser seam can call
    this with only ``parsed_software``.

    :param session: Active SQLAlchemy session, needed to resolve the
        corrected release on the identity-mismatch path.
    :param calculation: The calculation row to annotate (already persisted).
    :param declared_ref: User-declared software ref; reconstructed from the
        persisted release when omitted.
    :param parsed_software: Parser-observed software dict (the ``software``
        entry emitted by the ESS parsers), or ``None`` when no banner was
        parsed.
    :returns: The reconciliation result, or ``None`` when neither a declared
        ref nor a parsed banner is available (nothing recorded — the row is
        left NULL rather than fabricating a status), or when a banner-less
        call would overwrite a recorded observation.
    """

    if not parsed_software and calculation.observed_software_banner is not None:
        # A banner-less artifact is no evidence. It must not erase an
        # observation an earlier artifact recorded (an output log processed
        # before the input deck in the same upload would otherwise have its
        # ``enriched`` downgraded to ``declared_only``).
        return None

    if declared_ref is None:
        declared_ref = software_release_to_declared_ref(calculation.software_release)

    if declared_ref is None and not parsed_software:
        return None

    result = reconcile_software_provenance(
        declared=declared_ref, parsed=parsed_software
    )
    calculation.software_reconciliation_status = SoftwareReconciliationStatus(
        result.match_status
    )
    banner = format_observed_banner(parsed_software)
    if banner is not None:
        calculation.observed_software_banner = banner

    if result.match_status == "mismatch" and "name" in result.mismatches:
        parsed_ref = parsed_dict_to_ref(parsed_software)
        corrected_release = resolve_software_release_ref(session, parsed_ref)
        calculation.declared_software_banner = _format_declared_banner(declared_ref)
        calculation.software_release_id = corrected_release.id
        calculation.software_release = corrected_release
    elif (
        banner_supplies_missing_version(result)
        and calculation.execution_environment_manifest_id is None
    ):
        # The same program, a version the
        # declaration lacked -> cite the release the banner describes.
        # ``enriched`` means every differing field was NULL on the declared
        # side, so a declared version is never overwritten. A calculation
        # bound to an (immutable, content-addressed) execution-environment
        # manifest keeps its declared release: the manifest names it, and
        # trg_calculation_execution_environment_binding requires the two to
        # agree. Its banner and status are still recorded above.
        filled_release = resolve_software_release_ref(session, result.resolved_ref)
        calculation.software_release_id = filled_release.id
        calculation.software_release = filled_release

    return result


def banner_supplies_missing_version(
    result: SoftwareReconciliationResult | None,
) -> bool:
    """True when a banner fills a version the declared release left NULL.

    The ``enriched`` outcome (the same program; every field that
    differs was NULL on the declared side) with ``version`` among the filled
    fields. The one rule deciding a version fill, shared by ingest
    (:func:`record_software_reconciliation`) and the curator fill tool
    (``software_release_version_fill``). The target release is
    ``result.resolved_ref``: exact version, revision and build tuple.
    """

    return (
        result is not None
        and result.match_status == "enriched"
        and "version" in result.mismatches
    )


# ---------------------------------------------------------------------------
# Converged-optimisation energy guard
# ---------------------------------------------------------------------------
#
# Convergence is a statement about successive energies -- an optimiser
# declares it when the energy change between steps falls below a
# threshold. A ``calc_opt_result`` row claiming ``converged = true`` while
# reporting no usable energy anywhere is claiming a result was reached
# without reporting it: ``converged = true``,
# ``final_energy_hartree`` NULL, ``n_steps`` NULL, no artifact. The energy
# may still be recoverable from a real ``sp`` calculation for the same
# owner, just not from this row.
#
# The rule is a disjunction, checked in
# this order:
#
#   (a) a single-point calculation exists for the same owner (species_entry
#       or transition_state_entry -- whichever this opt actually has) --
#       *any* level of theory qualifies, because "optimise cheap,
#       single-point expensive" is the normal workflow and a same-level
#       requirement would refuse good science. The energy is obtainable
#       from that ``sp``; this ``opt`` need not carry one.
#   (b) no such single point exists -- then this ``opt`` must carry both
#       its own ``final_energy_hartree`` *and* an artifact, and the
#       deposit is accepting that the optimisation's own level of theory
#       stands as the single-point level. Both are required here (and
#       *only* here -- artifacts stay optional everywhere else in this
#       database): an unevidenced number is exactly the "bare metadata"
#       shape that produced the 52 historical rows in the first place.
#
# This is a WARNING, never a refusal -- see the docstring on
# :func:`collect_converged_opt_energy_warnings` for why.

#: Emitted when a converged optimisation has no path to a usable energy:
#: no single-point calculation on the same owner (any level of theory),
#: and the optimisation itself is missing its own energy, its own
#: artifact, or both.
W_CONVERGED_OPT_NO_USABLE_ENERGY = "converged_opt_no_usable_energy"

#: Emitted when an additional calculation is stored but the server did not
#: link it to the primary calculation, because the role that link would
#: carry needs a parent of a different type (e.g. ``single_point_on`` needs
#: an ``opt`` parent and the primary is an ``sp``). An absence warning: the
#: calculation and its observation anchor are kept, only the inferred edge
#: is missing. Never a refusal -- the depositor did not declare the edge.
W_DEPENDENCY_EDGE_NOT_INFERRED = "dependency_edge_not_inferred"


def _load_sp_owner_ids(
    session: Session,
    owner_ids_by_kind: dict[CalculationRecordKind, set[int]],
) -> dict[CalculationRecordKind, set[int]]:
    """Which owners (species_entry_id / transition_state_entry_id) carry a
    real ``sp`` calculation, at any level of theory.

    Same owner-matching shape as
    :func:`app.services.scientific_read.species_calculations_search._load_sp_lot_pairs`
    -- "match on whichever owner column this calculation actually has" --
    but scoped one level coarser. That function keys on
    ``conformer_observation_id`` because its derivation (offering an opt's
    own energy as a single-point-equivalent) is scoped to one conformer
    basin. This guard's question is simpler and is answered by the rule
    text itself: "a single-point calculation is deposited for the same
    owner", where owner is the FK a ``calculation`` row actually carries
    (``species_entry_id`` xor ``transition_state_entry_id`` -- the
    ``one_owner`` check constraint), not the finer conformer-basin anchor,
    and level of theory is explicitly unconstrained. Matching on the
    owner-appropriate column keeps the two owner kinds from leaking into
    each other's answer -- a foreign ``sp`` on a different species_entry
    or a different transition_state_entry must never satisfy this.

    Review status is not checked, matching
    ``_load_sp_lot_pairs``: the question is "was an independent sp
    actually run for this owner", not "was it a good one".
    """
    species_ids = owner_ids_by_kind.get(CalculationRecordKind.species) or set()
    ts_ids = (
        owner_ids_by_kind.get(CalculationRecordKind.transition_state) or set()
    )
    if not species_ids and not ts_ids:
        return {}
    owner_conditions = []
    if species_ids:
        owner_conditions.append(Calculation.species_entry_id.in_(species_ids))
    if ts_ids:
        owner_conditions.append(
            Calculation.transition_state_entry_id.in_(ts_ids)
        )
    rows = session.execute(
        select(
            Calculation.species_entry_id,
            Calculation.transition_state_entry_id,
        )
        .where(
            Calculation.type == CalculationType.sp,
            or_(*owner_conditions),
        )
        .distinct()
    ).all()
    out: dict[CalculationRecordKind, set[int]] = {
        CalculationRecordKind.species: set(),
        CalculationRecordKind.transition_state: set(),
    }
    for species_entry_id, ts_entry_id in rows:
        if species_entry_id is not None:
            out[CalculationRecordKind.species].add(species_entry_id)
        if ts_entry_id is not None:
            out[CalculationRecordKind.transition_state].add(ts_entry_id)
    return out


def _load_calc_ids_with_artifacts(
    session: Session, calc_ids: list[int]
) -> set[int]:
    """Which of ``calc_ids`` have at least one ``calculation_artifact`` row."""
    if not calc_ids:
        return set()
    rows = session.execute(
        select(CalculationArtifact.calculation_id)
        .where(CalculationArtifact.calculation_id.in_(calc_ids))
        .distinct()
    ).all()
    return {row[0] for row in rows}


def collect_converged_opt_energy_warnings(
    session: Session,
    calculation_ids: Iterable[int],
) -> list[UploadWarning]:
    """Warn on any converged ``opt`` among ``calculation_ids`` that has no
    usable energy -- see the module-level note above for the rule.

    Intended to run once a request's calculations (and, for bundle
    uploads, its inline artifacts) are all flushed -- callers pass every
    calculation id the request touched, ``opt`` or not; non-``opt`` and
    non-converged rows are filtered out here. Evaluates against session
    state, so a single-point calculation or artifact deposited earlier in
    the *same* request already counts.

    **Never refuses.** A bare, unevidenced number is not proof that the energy is
    unusable, so this guard only warns; a blocking check on this shape would
    refuse real producer deposits. All
    52 historical rows this guard was written for satisfy branch (a) --
    this bites only a future deposit with neither an sp nor an evidenced
    opt energy, which is the genuinely unusable case.

    :param session: Active SQLAlchemy session.
    :param calculation_ids: Every calculation id the current request
        persisted (or reused); non-``opt`` ids are simply filtered out.
    :returns: One :class:`UploadWarning` per converged, energy-less
        ``opt`` calculation with no qualifying single point.
    """
    calc_ids = list(dict.fromkeys(calculation_ids))
    if not calc_ids:
        return []
    rows = session.execute(
        select(
            Calculation.id,
            Calculation.species_entry_id,
            Calculation.transition_state_entry_id,
            CalculationOptResult.final_energy_hartree,
        )
        .join(
            CalculationOptResult,
            CalculationOptResult.calculation_id == Calculation.id,
        )
        .where(
            Calculation.id.in_(calc_ids),
            Calculation.type == CalculationType.opt,
            CalculationOptResult.converged.is_(True),
        )
    ).all()
    if not rows:
        return []

    species_ids = {r.species_entry_id for r in rows if r.species_entry_id is not None}
    ts_ids = {
        r.transition_state_entry_id
        for r in rows
        if r.transition_state_entry_id is not None
    }
    sp_owner_ids = _load_sp_owner_ids(
        session,
        {
            CalculationRecordKind.species: species_ids,
            CalculationRecordKind.transition_state: ts_ids,
        },
    )
    # Looked up for every row so the warning's ``has_artifact`` is accurate.
    artifact_calc_ids = _load_calc_ids_with_artifacts(session, [r.id for r in rows])

    warnings: list[UploadWarning] = []
    for r in rows:
        if r.species_entry_id is not None:
            record_kind = CalculationRecordKind.species
            owner_id = r.species_entry_id
        else:
            record_kind = CalculationRecordKind.transition_state
            owner_id = r.transition_state_entry_id
        if owner_id in sp_owner_ids.get(record_kind, set()):
            continue  # (a): a same-owner sp makes the energy obtainable.
        has_energy = r.final_energy_hartree is not None
        has_artifact = r.id in artifact_calc_ids
        if has_energy and has_artifact:
            continue  # (b): evidenced own energy stands in for an sp.
        warning = UploadWarning.from_code(
            field="opt_result",
            code=W_CONVERGED_OPT_NO_USABLE_ENERGY,
            context={"has_energy": has_energy, "has_artifact": has_artifact},
        )
        note_warning_subject(session, warning, SubmissionRecordType.calculation, r.id)
        warnings.append(warning)
    return warnings


# ---------------------------------------------------------------------------
# Generic "calculation + typed results + dependency edges" helpers
# ---------------------------------------------------------------------------


_IRC_POINT_DIRECTION_TO_ROLE: dict[IRCDirection, CalculationGeometryRole] = {
    IRCDirection.forward: CalculationGeometryRole.irc_forward,
    IRCDirection.reverse: CalculationGeometryRole.irc_reverse,
}


def _pending_output_geometry_ids(
    session: Session, calculation_id: int
) -> set[int]:
    """Collect geometry ids already linked to a calculation in this session.

    Inspects both newly-added pending rows and any persisted rows for the
    calculation so callers can skip rows that would violate the
    ``(calculation_id, geometry_id)`` uniqueness constraint.

    :param session: Active SQLAlchemy session.
    :param calculation_id: The calculation being inspected.
    :returns: Set of geometry ids already linked (pending or persisted).
    """

    linked: set[int] = set()
    for obj in session.new:
        if (
            isinstance(obj, CalculationOutputGeometry)
            and obj.calculation_id == calculation_id
            and obj.geometry_id is not None
        ):
            linked.add(obj.geometry_id)

    persisted = session.scalars(
        select(CalculationOutputGeometry.geometry_id).where(
            CalculationOutputGeometry.calculation_id == calculation_id
        )
    ).all()
    linked.update(persisted)
    return linked


def _persist_irc_result(
    session: Session,
    calculation: Calculation,
    payload: IRCResultPayload,
) -> None:
    """Persist an IRC result bundle and its sampled points.

    Resolves optional inline point geometries via the shared geometry
    resolution service. Forward- and reverse-direction points additionally
    produce a ``CalculationOutputGeometry`` row with the matching role;
    the TS-marker point is intentionally not linked through
    ``calculation_output_geometry`` since there is no clean role mapping
    (the geometry is still preserved on ``calc_irc_point.geometry_id``).

    :param session: Active SQLAlchemy session.
    :param calculation: The owning IRC calculation row.
    :param payload: Upload-facing IRC result bundle.
    """

    session.add(
        CalculationIRCResult(
            calculation_id=calculation.id,
            direction=payload.direction,
            has_forward=payload.has_forward,
            has_reverse=payload.has_reverse,
            ts_point_index=payload.ts_point_index,
            point_count=(
                payload.point_count
                if payload.point_count is not None
                else (len(payload.points) if payload.points else None)
            ),
            zero_energy_reference_hartree=payload.zero_energy_reference_hartree,
            reaction_coordinate_unit=payload.reaction_coordinate_unit,
            note=payload.note,
        )
    )

    linked_geometry_ids = _pending_output_geometry_ids(session, calculation.id)

    for point in sorted(payload.points, key=lambda p: p.point_index):
        geometry_id: int | None = None
        if point.geometry is not None:
            geometry_id = resolve_geometry_payload(session, point.geometry).id

        # Every point geometry is judged, whatever its direction, including
        # the TS-marker point (direction None) and ``both``, which are stored
        # on ``calc_irc_point.geometry_id``. A geometry already
        # linked as an output geometry was checked when it was linked.
        if geometry_id is not None and geometry_id not in linked_geometry_ids:
            assert_calculation_geometry_composition(
                session,
                calc=calculation,
                geometry_id=geometry_id,
                field=f"irc_result.points[{point.point_index}].geometry",
            )
            assert_isotopes(
                session,
                calc=calculation,
                geometry_id=geometry_id,
                field=f"irc_result.points[{point.point_index}].geometry",
            )

        session.add(
            CalculationIRCPoint(
                calculation_id=calculation.id,
                point_index=point.point_index,
                direction=point.direction,
                is_ts=point.is_ts,
                reaction_coordinate=point.reaction_coordinate,
                electronic_energy_hartree=point.electronic_energy_hartree,
                relative_energy_kj_mol=point.relative_energy_kj_mol,
                max_gradient=point.max_gradient,
                rms_gradient=point.rms_gradient,
                geometry_id=geometry_id,
                note=point.note,
            )
        )

        role = _IRC_POINT_DIRECTION_TO_ROLE.get(point.direction) if point.direction else None
        if (
            geometry_id is not None
            and role is not None
            and geometry_id not in linked_geometry_ids
        ):
            session.add(
                CalculationOutputGeometry(
                    calculation_id=calculation.id,
                    geometry_id=geometry_id,
                    output_order=point.point_index + 2,
                    role=role,
                )
            )
            linked_geometry_ids.add(geometry_id)


def _persist_path_search_result(
    session: Session,
    calculation: Calculation,
    payload: PathSearchResultPayload,
) -> None:
    """Persist a path-search result bundle and its per-point rows.

    Generalizes NEB / GSM / string-method TS-search outputs. Resolves
    optional inline point geometries via the shared geometry resolution
    service and links each resolved geometry through
    ``calculation_output_geometry`` with role ``path_search_point``.
    Duplicate ``(calculation_id, geometry_id)`` pairs are silently
    collapsed to a single link to honour the table uniqueness constraint.

    :param session: Active SQLAlchemy session.
    :param calculation: The owning path-search calculation row.
    :param payload: Upload-facing path-search result bundle.
    """

    session.add(
        CalculationPathSearchResult(
            calculation_id=calculation.id,
            method=payload.method,
            is_double_ended=payload.is_double_ended,
            converged=payload.converged,
            n_points=payload.n_points,
            selected_ts_point_index=payload.selected_ts_point_index,
            climbing_image_index=payload.climbing_image_index,
            source_endpoint_count=payload.source_endpoint_count,
            zero_energy_reference_hartree=payload.zero_energy_reference_hartree,
            path_coordinate_unit=payload.path_coordinate_unit,
            note=payload.note,
        )
    )

    linked_geometry_ids = _pending_output_geometry_ids(session, calculation.id)

    for point in sorted(payload.points, key=lambda p: p.point_index):
        geometry_id: int | None = None
        if point.geometry is not None:
            geometry_id = resolve_geometry_payload(session, point.geometry).id

        if geometry_id is not None and geometry_id not in linked_geometry_ids:
            assert_calculation_geometry_composition(
                session,
                calc=calculation,
                geometry_id=geometry_id,
                field=f"path_search_result.points[{point.point_index}].geometry",
            )
            assert_isotopes(
                session,
                calc=calculation,
                geometry_id=geometry_id,
                field=f"path_search_result.points[{point.point_index}].geometry",
            )

        session.add(
            CalculationPathSearchPoint(
                calculation_id=calculation.id,
                point_index=point.point_index,
                electronic_energy_hartree=point.electronic_energy_hartree,
                relative_energy_kj_mol=point.relative_energy_kj_mol,
                path_coordinate=point.path_coordinate,
                max_force=point.max_force,
                rms_force=point.rms_force,
                max_gradient=point.max_gradient,
                rms_gradient=point.rms_gradient,
                is_ts_guess=point.is_ts_guess,
                is_climbing_image=point.is_climbing_image,
                geometry_id=geometry_id,
                note=point.note,
            )
        )

        if geometry_id is not None and geometry_id not in linked_geometry_ids:
            session.add(
                CalculationOutputGeometry(
                    calculation_id=calculation.id,
                    geometry_id=geometry_id,
                    output_order=point.point_index + 2,
                    role=CalculationGeometryRole.path_search_point,
                )
            )
            linked_geometry_ids.add(geometry_id)


def persist_calculation_result(
    session: Session,
    calculation: Calculation,
    calc_upload: CalculationWithResultsPayload,
    *,
    minimum_rule_applies: bool = True,
) -> None:
    """Persist an optional typed result block for a calculation.

    :param session: Active SQLAlchemy session.
    :param calculation: The owning calculation row.
    :param calc_upload: Upload payload (may have one result block set).
    :param minimum_rule_applies: ``False`` for a frequency whose conformer's primary optimisation states
        constraints. That conformer sits at a constrained point, so the species-minimum rule does not judge the
        frequency: the structural flag stays NULL (never judged) instead of being stored as "judged under the
        minimum rule and not flagged". The imaginary count and modes are stored either way.
    :raises ValueError: If a result block's type does not match the
        calculation's ``type`` — a defensive check that mirrors the
        schema-layer validator.
    """

    if calc_upload.scan_result is not None:
        # The wire validator already refused a scan result on any other type.
        persist_calculation_scan(session, calculation.id, calc_upload.scan_result)

    if calc_upload.opt_result is not None:
        session.add(
            CalculationOptResult(
                calculation_id=calculation.id,
                converged=calc_upload.opt_result.converged,
                n_steps=calc_upload.opt_result.n_steps,
                final_energy_hartree=calc_upload.opt_result.final_energy_hartree,
            )
        )

    if calc_upload.freq_result is not None:
        # Tau and the structural flag are *recorded*, not
        # recomputed later. tau is read from this calculation's own
        # execution provenance, so a future parser improvement would
        # otherwise silently re-decide every historical record; and the
        # read-time trust rubric cites what was stored here rather than
        # re-deriving the judgement from n_imag and disagreeing with it.
        #
        # The findings come from the same single owner the upload
        # validator used, called once more with the same inputs — so
        # what is stored is what was judged, not a second opinion. Only
        # the warn tier can reach this point: a blocking finding refused
        # the payload long before persistence.
        tau = calc_upload.tau_resolution()

        # `tau_resolution()` is the one resolution validation judged
        # with: a recorded `freq.hessian_method` first, then the
        # assumed program default from the payload's own
        # software and level-of-theory method (applied at validation, not
        # after it), then `protocol_not_recorded`. So the tau and basis stored here are
        # exactly the ones that decided acceptance and the structural
        # flag; nothing is swapped in afterwards.

        designated = calc_upload.freq_result.reaction_coordinate_mode_index

        # The flag is judged only where there is a reaction coordinate to
        # judge extras against — which is exactly where a designation
        # exists. A minimum's freq result, and a plain first-order saddle
        # with nothing to disambiguate, store NULL: "never judged", which is a
        # different fact from "judged and not
        # flagged" and must not be collapsed into `false`.
        structural_flag: bool | None = None
        if designated is not None:
            structural_flag = has_structural_flag(
                calc_upload.transition_state_frequency_findings(
                    location="freq_result"
                )
            )

        # A species entry declared a minimum whose imaginary modes were
        # all below tau was accepted on the strength of that tau, which
        # is the tau stored above. The flag is stored as false: judged
        # under the minimum rule and not flagged, which is a different
        # fact from NULL (never judged). A minimum with no imaginary
        # mode, or a van der Waals complex (which has its own warning
        # path), keeps NULL.
        entry = calculation.species_entry
        if (
            minimum_rule_applies
            and designated is None
            and entry is not None
            and entry.kind.value == StationaryPointKind.minimum.value
            and any(
                finding.code == W_MINIMUM_IMAGINARY_MODES_BELOW_TAU
                for finding in calc_upload.species_entry_frequency_findings(
                    StationaryPointKind.minimum, location="freq_result"
                )
            )
        ):
            structural_flag = False

        session.add(
            CalculationFreqResult(
                calculation_id=calculation.id,
                n_imag=calc_upload.freq_result.n_imag,
                imag_freq_cm1=calc_upload.freq_result.imag_freq_cm1,
                zpe_hartree=calc_upload.freq_result.zpe_hartree,
                reaction_coordinate_mode_index=designated,
                imaginary_mode_tau_cm1=tau.tau_cm1,
                imaginary_mode_tau_basis=tau.basis.value,
                imaginary_mode_structural_flag=structural_flag,
            )
        )
        if calc_upload.freq_result.modes:
            for mode in calc_upload.freq_result.modes:
                session.add(
                    CalculationFreqMode(
                        calculation_id=calculation.id,
                        mode_index=mode.mode_index,
                        frequency_cm1=mode.frequency_cm1,
                        is_imaginary=mode.is_imaginary,
                        reduced_mass_amu=mode.reduced_mass_amu,
                        force_constant_mdyne_angstrom=mode.force_constant_mdyne_angstrom,
                        ir_intensity_km_mol=mode.ir_intensity_km_mol,
                        raman_activity=mode.raman_activity,
                        symmetry_label=mode.symmetry_label,
                        imaginary_disposition=mode.imaginary_disposition,
                        note=mode.note,
                    )
                )

    if calc_upload.sp_result is not None:
        session.add(
            CalculationSPResult(
                calculation_id=calculation.id,
                electronic_energy_hartree=calc_upload.sp_result.electronic_energy_hartree,
            )
        )

    # The wire validators refuse a mismatch first. A payload built with
    # ``model_copy`` skips them, and without this a ``composite`` calculation
    # with no result would be stored with no binding, software or assembly
    # check, and a result on another type would be dropped silently.
    assert_composite_result_matches_type(calculation.type, calc_upload.composite_result)
    if calc_upload.composite_result is not None:
        persist_composite_result(
            session,
            calculation,
            calc_upload.composite_result,
            level_of_theory=calc_upload.level_of_theory,
        )

    if calc_upload.sp_energy_components:
        # The wire models refuse these on a non-sp and on a contradictory set
        # before they reach here (``check_sp_energy_components``). This is the
        # same rule re-run at the write, so a caller that builds a payload
        # without validation cannot store one. Values are stored as
        # deposited; nothing is derived.
        check_sp_energy_components(
            [(c.component, c.value_hartree) for c in calc_upload.sp_energy_components],
            calculation_type=calculation.type,
            electronic_energy_hartree=(
                calc_upload.sp_result.electronic_energy_hartree
                if calc_upload.sp_result is not None
                else None
            ),
        )
        for component in calc_upload.sp_energy_components:
            session.add(
                CalculationSPEnergyComponent(
                    calculation_id=calculation.id,
                    component=component.component,
                    value_hartree=component.value_hartree,
                )
            )

    if calc_upload.irc_result is not None:
        if calculation.type != CalculationType.irc:
            raise ValueError(
                f"irc_result is only allowed on irc calculations "
                f"(got type '{calculation.type.value}')."
            )
        _persist_irc_result(session, calculation, calc_upload.irc_result)

    if calc_upload.path_search_result is not None:
        if calculation.type != CalculationType.path_search:
            raise ValueError(
                f"path_search_result is only allowed on path_search "
                f"calculations (got type '{calculation.type.value}')."
            )
        _persist_path_search_result(
            session, calculation, calc_upload.path_search_result
        )

    if calc_upload.scf_stability is not None:
        scf = calc_upload.scf_stability
        session.add(
            CalculationSCFStability(
                calculation_id=calculation.id,
                status=scf.status,
                lowest_eigenvalue=scf.lowest_eigenvalue,
                instability_count=scf.instability_count,
                instability_type=scf.instability_type,
                reoptimized_wavefunction=scf.reoptimized_wavefunction,
                source_calculation_id=scf.source_calculation_id,
                source_artifact_id=scf.source_artifact_id,
                note=scf.note,
            )
        )

    if calc_upload.wavefunction_diagnostic is not None:
        wfn = calc_upload.wavefunction_diagnostic
        session.add(
            CalculationWavefunctionDiagnostic(
                calculation_id=calculation.id,
                t1_diagnostic=wfn.t1_diagnostic,
                d1_diagnostic=wfn.d1_diagnostic,
                t1_norm=wfn.t1_norm,
                largest_t2_amplitude=wfn.largest_t2_amplitude,
                note=wfn.note,
            )
        )

    if calc_upload.spin_diagnostic is not None:
        spin = calc_upload.spin_diagnostic
        session.add(
            CalculationSpinDiagnostic(
                calculation_id=calculation.id,
                s_squared=spin.s_squared,
                s_squared_expected=spin.s_squared_expected,
                s_squared_annihilated=spin.s_squared_annihilated,
                note=spin.note,
            )
        )

    if calc_upload.hessian is not None:
        hess = calc_upload.hessian
        # Bind the Hessian to the exact geometry it was computed at. The
        # content-addressed geometry seam dedupes by XYZ hash, so this
        # normally resolves to the same row as the calc's input geometry.
        hess_geom = resolve_geometry_payload(session, hess.geometry)
        # A Hessian is read back with masses taken from this geometry
        # (``hessian_reanalysis``), so a wrong element or isotope here would
        # yield wrong frequencies with no refusal.
        assert_calculation_geometry_composition(
            session,
            calc=calculation,
            geometry_id=hess_geom.id,
            field="hessian.geometry",
        )
        assert_isotopes(
            session,
            calc=calculation,
            geometry_id=hess_geom.id,
            field="hessian.geometry",
        )
        session.add(
            CalculationHessian(
                calculation_id=calculation.id,
                geometry_id=hess_geom.id,
                natoms=hess_geom.natoms,
                lower_triangle_hartree_bohr2=hess.lower_triangle_hartree_bohr2,
                source=hess.source,
                parser_name=hess.parser.name if hess.parser is not None else None,
                parser_version=hess.parser.version if hess.parser is not None else None,
                note=hess.note,
            )
        )

    for constraint in calc_upload.constraints:
        session.add(
            CalculationConstraint(
                calculation_id=calculation.id,
                constraint_index=constraint.constraint_index,
                constraint_kind=constraint.constraint_kind,
                atom1_index=constraint.atom1_index,
                atom2_index=constraint.atom2_index,
                atom3_index=constraint.atom3_index,
                atom4_index=constraint.atom4_index,
                target_value=constraint.target_value,
            )
        )


def _resolve_canonical_keys(
    session: Session, candidate_keys: set[str]
) -> set[str]:
    """Return the subset of candidate canonical keys present in the vocab.

    Used to decide whether a parsed parameter's ``canonical_key`` can be
    written through the FK or must be demoted to ``NULL``. The vocab is
    intentionally not auto-populated: missing keys yield ``NULL`` so the
    raw observation still persists.

    :param session: Active SQLAlchemy session.
    :param candidate_keys: Canonical-key strings emitted by the parser.
    :returns: Subset of ``candidate_keys`` that already exist in vocab.
    """

    if not candidate_keys:
        return set()

    return set(
        session.scalars(
            select(CalculationParameterVocab.canonical_key).where(
                CalculationParameterVocab.canonical_key.in_(candidate_keys)
            )
        ).all()
    )


def persist_calculation_parameters(
    session: Session,
    calculation: Calculation,
    observations: Iterable[CalculationParameterObservation] | None,
    *,
    parameters_json: dict | None = None,
    parameters_parser: ParserStamp | None = None,
    parameters_extracted_at: datetime | None = None,
    source: ParameterSource = ParameterSource.upload,
    parser: ParserStamp | None = None,
    artifact_kind: ArtifactKind = ArtifactKind.input,
    replace: bool = True,
) -> list[CalculationParameter]:
    """Persist parsed execution-control parameters for a calculation.

    Writes one ``CalculationParameter`` row per supplied observation and,
    when provided, mirrors the parser snapshot/version/extracted-at fields
    onto the ``Calculation`` row. Canonical keys not present in
    ``calculation_parameter_vocab`` are silently demoted to ``NULL`` so the
    upload never fails on unmapped parameters; the raw key/value pair is
    always preserved.

    When ``source`` is :data:`ParameterSource.parser` the call performs
    true replace-all by deleting every existing row on this calculation
    that has ``source='parser'`` *before* inserting the new batch.
    Upload-supplied and curated rows are never touched. The deletion is
    intentionally not scoped by ``parser_version``: the table represents
    the current parsed snapshot, not parser history, so a new parse
    fully supersedes whatever the previous parser version wrote.

    :param session: Active SQLAlchemy session.
    :param calculation: The owning calculation row.
    :param observations: Parameter observations (may be ``None`` or empty).
        With ``source=parser``, an empty/None batch still triggers the
        replace-all delete so re-parsing a file that yields no recognised
        parameters clears any stale parser rows.
    :param parameters_json: Optional JSON snapshot from the parser to mirror
        onto ``calculation.parameters_json``.
    :param parameters_parser: Optional parser stamp mirrored
        onto ``calculation.parameters_parser_name`` / ``parameters_parser_version``. Distinct from
        ``parser`` (per-row) so callers can record both, but most
        callers will pass the same string for both.
    :param parameters_extracted_at: Optional extraction timestamp.
    :param source: Provenance applied to every newly inserted row.
    :param parser: Per-row parser stamp, used only when
        ``source=parser``.
    :param artifact_kind: With ``source=parser``, the kind of artifact the rows were read from (``input`` or
        ``output_log``). Replace-all is scoped to it, so an input deck and an output log never erase each
        other's rows. Ignored for ``upload`` and ``curated`` rows, which carry no artifact kind.
    :param replace: With ``source=parser``, replace the calculation's rows of this ``artifact_kind`` (the default).
        An output log is appended instead (``False``): the first statement of a setting stands.
    :returns: Newly created parameter rows in the order they were supplied.
    """

    if parameters_json is not None:
        calculation.parameters_json = parameters_json
    if parameters_parser is not None:
        calculation.parameters_parser_name = parameters_parser.name
        calculation.parameters_parser_version = parameters_parser.version
    if parameters_extracted_at is not None:
        calculation.parameters_extracted_at = parameters_extracted_at

    # Replace-all is bound to source=parser. Run the delete before the
    # early-return guard so an empty re-parse still clears stale rows.
    if source is ParameterSource.parser and replace:
        _delete_parser_parameter_rows(session, calculation.id, artifact_kind)

    if not observations:
        return []

    obs_list = list(observations)
    candidate_keys = {
        obs.canonical_key for obs in obs_list if obs.canonical_key is not None
    }
    known_keys = _resolve_canonical_keys(session, candidate_keys)

    row_parser = parser if source is ParameterSource.parser else None

    rows: list[CalculationParameter] = []
    for obs in obs_list:
        canonical_key = (
            obs.canonical_key
            if obs.canonical_key is not None and obs.canonical_key in known_keys
            else None
        )
        canonical_value = obs.canonical_value if canonical_key is not None else None

        row = CalculationParameter(
            calculation_id=calculation.id,
            raw_key=obs.raw_key,
            raw_value=obs.raw_value,
            canonical_key=canonical_key,
            canonical_value=canonical_value,
            section=obs.section,
            value_type=obs.value_type,
            unit=obs.unit,
            parameter_index=obs.parameter_index,
            source=source,
            parser_name=row_parser.name if row_parser is not None else None,
            parser_version=row_parser.version if row_parser is not None else None,
            artifact_kind=artifact_kind if source is ParameterSource.parser else None,
            statement_kind=(
                getattr(obs, "statement_kind", None) or ParameterStatementKind.requested
                if source is ParameterSource.parser
                else None
            ),
        )
        session.add(row)
        rows.append(row)

    return rows


def _delete_parser_parameter_rows(
    session: Session, calculation_id: int, artifact_kind: ArtifactKind = ArtifactKind.input
) -> None:
    """Drop the parser-derived parameter rows of one artifact kind on this calculation.

    Scoped to ``artifact_kind`` so that re-reading the input deck leaves the rows read from the output log
    alone, and the other way round.

    Pending in-session parser rows on this same calc are also expunged so
    a caller that re-parses twice in one transaction does not get a flush
    ordering surprise where the delete races the previous insert.
    """

    for obj in list(session.new):
        if (
            isinstance(obj, CalculationParameter)
            and obj.calculation_id == calculation_id
            and obj.source is ParameterSource.parser
            and obj.artifact_kind == artifact_kind
        ):
            session.expunge(obj)

    session.query(CalculationParameter).filter(
        CalculationParameter.calculation_id == calculation_id,
        CalculationParameter.source == ParameterSource.parser,
        CalculationParameter.artifact_kind == artifact_kind,
    ).delete(synchronize_session=False)


# Mapping from calculation type to the dependency role when the child
# depends on the primary calculation.
#
# Path-search calculations are intentionally not in this table — the edge
# direction is inverted (path-search TS guess is the *parent* of the TS
# optimization, via ``optimized_from``). See ``_INVERTED_DEPENDENCY_ROLE_FOR_TYPE``.
_DEPENDENCY_ROLE_FOR_TYPE: dict[CalculationType, CalculationDependencyRole] = {
    CalculationType.freq: CalculationDependencyRole.freq_on,
    CalculationType.sp: CalculationDependencyRole.single_point_on,
    CalculationType.irc: CalculationDependencyRole.irc_start,
}


# Mapping from calculation type to the dependency role when the additional
# calculation is a *parent* of the primary calculation (edge inverted vs.
# ``_DEPENDENCY_ROLE_FOR_TYPE``). Path-search TS-guess generators (NEB,
# GSM, ...) live here: the path search runs first, produces the TS guess,
# and the primary opt is then ``optimized_from`` that guess.
_INVERTED_DEPENDENCY_ROLE_FOR_TYPE: dict[
    CalculationType, CalculationDependencyRole
] = {
    CalculationType.path_search: CalculationDependencyRole.optimized_from,
}


# Mapping from dependency role to the parent calculation's required type.
# Mirrors the compatibility table for the parent-side
# check on ``calculation_dependency`` rows. Roles not in the table (e.g.
# ``arkane_source``) are scientific metadata that does not pin a specific
# parent ``CalculationType`` and pass unconditionally.
_DEPENDENCY_ROLE_TO_PARENT_TYPE: dict[
    CalculationDependencyRole, CalculationType
] = {
    CalculationDependencyRole.freq_on: CalculationType.opt,
    CalculationDependencyRole.single_point_on: CalculationType.opt,
    CalculationDependencyRole.irc_start: CalculationType.opt,
    CalculationDependencyRole.scan_parent: CalculationType.opt,
    CalculationDependencyRole.irc_followup: CalculationType.irc,
}
# Roles whose parent may also be a ``composite`` calculation that has an output
# geometry of its own. A program-run named composite (CBS-QB3, G4, ...)
# optimises the geometry as the first step of its recipe, so for a conformer
# whose geometry came from one, the frequency, single-point or scan that ran on
# that geometry hangs off the composite exactly as it would off an ``opt``. A
# composite with no output geometry produced no geometry for anything to run on,
# so it is still refused as a parent. ``irc_start`` is deliberately not here: an
# IRC starts from a saddle point an ``opt`` found.
_COMPOSITE_PARENT_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {
        CalculationDependencyRole.freq_on,
        CalculationDependencyRole.single_point_on,
        CalculationDependencyRole.scan_parent,
    }
)
# Note: ``optimized_from`` is intentionally *not* pinned to a single
# parent type. Its parent may be either ``opt`` (a previous geometry
# optimisation that the next opt restarts from) or ``path_search`` (a
# NEB/GSM TS-guess that feeds a TS optimisation). Validation is policy
# below at call sites instead of in this static table.


# Roles that enforce one-parent-per-child via partial unique indexes
# on ``calculation_dependency`` (see ``app/db/models/calculation.py``).
# A second edge with the same ``(child, role)`` from a different parent
# would be rejected by the DB at flush — callers surface it as a clean 422
# instead of letting the constraint raise ``IntegrityError``.
_ONE_PARENT_PER_CHILD_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {
        CalculationDependencyRole.optimized_from,
        CalculationDependencyRole.freq_on,
        CalculationDependencyRole.single_point_on,
        CalculationDependencyRole.scan_parent,
    }
)


_OPTIMIZED_FROM_PARENT_TYPES: frozenset[CalculationType] = frozenset(
    {CalculationType.opt, CalculationType.path_search}
)

#: Types a ``composite_input`` edge's parent may have: a single point, or an
#: optimisation whose final energy is the single-point value at its own level
#: (the same exception ``role='sp'`` makes for thermo and statmech: an
#: optimisation's energy *is* a single-point energy, and a depositor who never
#: ran a separate single point has not lost the number). Anything else
#: (freq, irc, scan, a nested composite) produced no energy a scheme term reads.
COMPOSITE_INPUT_PARENT_TYPES: frozenset[CalculationType] = frozenset(
    {CalculationType.sp, CalculationType.opt}
)


def dependency_role_type_compatible(
    parent_calc: Calculation,
    role: CalculationDependencyRole,
) -> bool:
    """Say whether ``parent_calc``'s type is allowed as the parent of ``role``.

    The predicate behind :func:`assert_dependency_role_type_compatible`, for
    writers whose edge is inferred by the server rather than declared by the
    depositor. Those skip a forbidden edge instead of refusing the upload.
    """
    # Use ``==`` rather than ``is`` so wire-enum role values from
    # ``tckdb_schemas.enums`` (passed in via bundle workflows) compare
    # equal to the backend DB enum member. Two mirrored enum classes
    # share ``.value`` and ``__hash__`` but are distinct Python objects,
    # so ``is`` silently returned False here and skipped the
    # opt/path_search parent-type check for ``optimized_from`` edges.
    if role == CalculationDependencyRole.optimized_from:
        return parent_calc.type in _OPTIMIZED_FROM_PARENT_TYPES
    if role == CalculationDependencyRole.composite_input:
        return parent_calc.type in COMPOSITE_INPUT_PARENT_TYPES
    expected = _DEPENDENCY_ROLE_TO_PARENT_TYPE.get(role)
    if expected is None:
        return True
    if parent_calc.type == expected:
        return True
    return (
        role in _COMPOSITE_PARENT_ROLES
        and parent_calc.type == CalculationType.composite
        and _has_output_geometry(parent_calc)
    )


def _has_output_geometry(calc: Calculation) -> bool:
    """Whether ``calc`` has an output geometry, linked yet or still pending.

    The link is written with ``session.add`` and may not be on the loaded
    ``output_geometries`` collection yet, so this asks the session the same way
    :func:`attach_calculation_output_geometries` does when it checks for a
    duplicate.
    """
    session = object_session(calc)
    if session is None or calc.id is None:
        return bool(calc.output_geometries)
    return bool(_pending_output_geometry_ids(session, calc.id))


def assert_dependency_role_type_compatible(
    parent_calc: Calculation,
    role: CalculationDependencyRole,
    *,
    context: str,
) -> None:
    """Verify the parent calculation's type is compatible with ``role``.

    Roles not present in ``_DEPENDENCY_ROLE_TO_PARENT_TYPE`` (e.g.
    ``arkane_source``) are scientific metadata that does not pin a specific
    parent ``CalculationType``; those are accepted unconditionally.
    ``optimized_from`` accepts a parent of either ``opt`` (restart-from)
    or ``path_search`` (TS-guess generator). Bundle workflows surface
    incompatibilities as 422.
    """
    if dependency_role_type_compatible(parent_calc, role):
        return
    if role == CalculationDependencyRole.optimized_from:
        raise ValueError(
            f"{context}: role='optimized_from' requires a parent of "
            f"type 'opt' or 'path_search', got "
            f"'{parent_calc.type.value}'."
        )
    if role == CalculationDependencyRole.composite_input:
        raise ValueError(
            f"{context}: role='composite_input' requires a parent of type 'sp' or 'opt', got "
            f"'{parent_calc.type.value}'."
        )
    if role in _COMPOSITE_PARENT_ROLES and parent_calc.type == CalculationType.composite:
        raise ValueError(
            f"{context}: role='{role.value}' accepts a parent of type 'opt', or "
            f"a 'composite' that has an output geometry; this 'composite' declares "
            f"none, so nothing ran on a geometry it produced."
        )
    raise ValueError(
        f"{context}: role='{role.value}' is incompatible with the "
        f"resolved parent calculation type."
    )


#: A ``composite_input`` edge was declared (``depends_on``) rather than written from
#: an assembled composite's ``composite_result.inputs``. Same literal as the wire
#: refusal; this is its re-run at the seam every edge goes through.
COMPOSITE_INPUT_EDGE_IS_DERIVED = "composite_input_edge_is_derived"


def add_dependency_edge_idempotent(
    session: Session,
    *,
    parent_calculation_id: int,
    child_calculation_id: int,
    dependency_role: CalculationDependencyRole,
    context: str,
    derived: bool = False,
) -> CalculationDependency:
    """Insert a ``CalculationDependency`` edge idempotently.

    Two distinct constraints are checked before the row is added — both
    in pending-in-session state and against already-persisted rows —
    so the helper never relies on the database to raise:

    1. **Composite PK** ``(parent_calculation_id, child_calculation_id)``:
       * same role → no-op, return the existing row.
       * different role → ``ValueError``.

    2. **Per-role child uniqueness** for the roles in
       ``_ONE_PARENT_PER_CHILD_ROLES``:
       * same parent (caught above as the PK case) → no-op.
       * different parent → ``ValueError``.

    Self-edges (``parent == child``) are rejected with ``ValueError`` — the
    DB also rejects them via a CHECK constraint, but this gives a clean 422.

    ``no_autoflush`` is used around the DB lookups so unrelated pending
    edges are not flushed mid-check and racing the duplicate-insert
    this helper exists to prevent.
    """
    if dependency_role == CalculationDependencyRole.composite_input and not derived:
        # The slot a composite_input edge stands for lives in calc_composite_input; an edge
        # declared by a producer would be evidence with no slot behind it. Only
        # ``finalize_composite_inputs`` (derived=True) writes one.
        raise CodedValueError(
            COMPOSITE_INPUT_EDGE_IS_DERIVED,
            f"{context}: role 'composite_input' cannot be declared. The server writes that edge from the "
            "assembled composite's composite_result.inputs, one per slot. Name the calculation there instead.",
            context={"field": "depends_on", "role": dependency_role.value},
            message_prefix=False,
        )
    if parent_calculation_id == child_calculation_id:
        raise ValueError(
            f"{context}: a calculation cannot depend on itself."
        )

    for obj in session.new:
        if not isinstance(obj, CalculationDependency):
            continue
        if (
            obj.parent_calculation_id == parent_calculation_id
            and obj.child_calculation_id == child_calculation_id
        ):
            if obj.dependency_role == dependency_role:
                return obj
            raise ValueError(
                f"{context}: a dependency edge between the same parent "
                f"and child is already pending in this transaction with "
                f"a different role='{obj.dependency_role.value}' "
                f"(requested role='{dependency_role.value}')."
            )
        if (
            dependency_role in _ONE_PARENT_PER_CHILD_ROLES
            and obj.dependency_role == dependency_role
            and obj.child_calculation_id == child_calculation_id
        ):
            raise ValueError(
                f"{context}: another dependency edge with role="
                f"'{dependency_role.value}' targeting the same child "
                f"calculation is already pending in this transaction "
                f"from a different parent. The schema permits at most "
                f"one '{dependency_role.value}' parent per child."
            )

    with session.no_autoflush:
        existing_pair = session.get(
            CalculationDependency,
            {
                "parent_calculation_id": parent_calculation_id,
                "child_calculation_id": child_calculation_id,
            },
        )
        existing_other_parent: CalculationDependency | None = None
        if (
            existing_pair is None
            and dependency_role in _ONE_PARENT_PER_CHILD_ROLES
        ):
            existing_other_parent = session.scalar(
                select(CalculationDependency).where(
                    CalculationDependency.child_calculation_id
                    == child_calculation_id,
                    CalculationDependency.dependency_role == dependency_role,
                )
            )

    if existing_pair is not None:
        if existing_pair.dependency_role == dependency_role:
            return existing_pair
        raise ValueError(
            f"{context}: a dependency edge between the same parent and "
            f"child already exists with a different role="
            f"'{existing_pair.dependency_role.value}' "
            f"(requested role='{dependency_role.value}')."
        )

    if existing_other_parent is not None:
        raise ValueError(
            f"{context}: another dependency edge with role="
            f"'{dependency_role.value}' targeting the same child "
            f"calculation already exists from a different parent. The "
            f"schema permits at most one '{dependency_role.value}' "
            f"parent per child."
        )

    edge = CalculationDependency(
        parent_calculation_id=parent_calculation_id,
        child_calculation_id=child_calculation_id,
        dependency_role=dependency_role,
    )
    session.add(edge)
    return edge

# Calculation types whose input geometry equals the conformer's optimized
# geometry (i.e. the geometry the calc actually ran on). For ``opt``, the
# true input is the pre-opt xyz (RDKit guess, restart-from, etc.), which
# the producer does not currently surface; populating opt's input row with
# the conformer geometry would be wrong (that's opt's output). Skipped here
# until the producer exposes the pre-opt geometry.
_INPUT_GEOMETRY_TYPES: frozenset[CalculationType] = frozenset(
    {CalculationType.freq, CalculationType.sp}
)

# Calculation types whose converged output IS the conformer geometry. Only
# ``opt`` qualifies: by construction the conformer geometry is opt's
# ``final`` output, so when a producer omits ``output_geometries`` we can
# safely synthesize that single row. Freq, sp, scan, irc, path_search and
# conf do NOT have a producer-agnostic universal mapping from calc type to
# a specific output geometry/role — the producer must declare explicitly.
_OUTPUT_GEOMETRY_TYPES: frozenset[CalculationType] = frozenset(
    {CalculationType.opt}
)


#: A freq or sp states the geometry it ran on (``geometry_key``, or the geometry of
#: the conformer it belongs to) and also declares explicit ``input_geometries``
#: that do not include it. The two describe different structures; neither wins.
W_CALCULATION_INPUT_GEOMETRY_MISMATCH = "calculation_input_geometry_mismatch"


def _states_one_of(
    session: Session, stated_geometry_id: int, explicit: list[Geometry]
) -> bool:
    """Whether any explicit input geometry is the same structure as the stated one.

    Uses :func:`app.services.calculation_levels.geometries_are_one_structure`,
    the repository's single definition of "the same geometry" (a moved copy of
    an atom, or a rigidly moved polyatomic structure, is the same).
    """
    stated = session.get(Geometry, stated_geometry_id)
    if stated is None:
        return True
    return any(geometries_are_one_structure(stated, geom) for geom in explicit)


def attach_calculation_input_geometries(
    session: Session,
    *,
    calc: Calculation,
    explicit_input_geometries: list[GeometryPayload],
    fallback_geometry_id: int | None,
    context: str,
    stated_geometry_id: int | None = None,
    stated_geometry_label: str = "geometry_key",
) -> None:
    """Attach ``calculation_input_geometry`` rows for one calc.

    Producer-explicit path: when ``explicit_input_geometries`` is
    non-empty, each payload is resolved and linked at
    ``input_order = 1, 2, 3, ...`` in list order. Two payloads that
    canonicalize to the same Geometry row would violate the table's
    ``UNIQUE (calculation_id, geometry_id)`` constraint; we surface
    that as a 422 (``ValueError``) before the insert rather than
    letting it bubble out as a generic ``IntegrityError``.

    Fallback path: when the list is empty, ``calc.type`` is in
    ``_INPUT_GEOMETRY_TYPES``, and ``fallback_geometry_id`` is provided,
    one row is added at ``input_order = 1`` pointing at that geometry
    (preserves the prior PR's freq+sp default).

    The two paths are mutually exclusive — declaring even one explicit
    geometry suppresses the fallback for that calc.

    :param stated_geometry_id: The geometry the calculation states it ran on
        (its ``geometry_key``, or its conformer's geometry), when it states
        one. For a freq or sp that also declares explicit ``input_geometries``,
        that geometry must be one of them (the same structure, by
        :func:`app.services.calculation_levels.geometries_are_one_structure`);
        otherwise the calculation
        contradicts itself and is refused with
        ``calculation_input_geometry_mismatch``. An ``opt`` is exempt: its
        explicit input is legitimately a starting guess.
    """
    if explicit_input_geometries:
        explicit_geometries = [
            resolve_geometry_payload(session, payload)
            for payload in explicit_input_geometries
        ]
        seen_geometry_ids: set[int] = set()
        for input_order, geom_payload in enumerate(
            explicit_input_geometries, start=1
        ):
            geom = resolve_geometry_payload(session, geom_payload)
            if geom.id in seen_geometry_ids:
                raise ValueError(
                    f"{context}: input_geometries declares the same "
                    f"geometry more than once. The "
                    f"calculation_input_geometry table requires unique "
                    f"(calculation_id, geometry_id) pairs; declare each "
                    f"geometry at most once per calculation."
                )
            seen_geometry_ids.add(geom.id)
            assert_calculation_geometry_composition(
                session,
                calc=calc,
                geometry_id=geom.id,
                field=f"{context}: input_geometries[{input_order - 1}]",
            )
            assert_isotopes(
                session,
                calc=calc,
                geometry_id=geom.id,
                field=f"{context}: input_geometries[{input_order - 1}]",
            )
            session.add(
                CalculationInputGeometry(
                    calculation_id=calc.id,
                    geometry_id=geom.id,
                    input_order=input_order,
                )
            )
        # Last, so the per-geometry composition and isotope guards above speak first:
        # a geometry of the wrong atoms is that rule's refusal, not this one's.
        if (
            stated_geometry_id is not None
            and calc.type in _INPUT_GEOMETRY_TYPES
            and not _states_one_of(session, stated_geometry_id, explicit_geometries)
        ):
            raise CodedValueError(
                W_CALCULATION_INPUT_GEOMETRY_MISMATCH,
                f"{context}: input_geometries does not include the geometry this "
                f"calculation states it ran on ({stated_geometry_label}). A freq or sp "
                f"runs on one structure, so the stated geometry must be one of its "
                f"input_geometries; neither overrides the other.",
                context={"field": context, "stated_by": stated_geometry_label},
                message_prefix=False,
            )
        return

    if fallback_geometry_id is not None and calc.type in _INPUT_GEOMETRY_TYPES:
        assert_calculation_geometry_composition(
            session,
            calc=calc,
            geometry_id=fallback_geometry_id,
            field=f"{context}: geometry_key",
        )
        assert_isotopes(
            session,
            calc=calc,
            geometry_id=fallback_geometry_id,
            field=f"{context}: geometry_key",
        )
        session.add(
            CalculationInputGeometry(
                calculation_id=calc.id,
                geometry_id=fallback_geometry_id,
                input_order=1,
            )
        )


def attach_calculation_output_geometries(
    session: Session,
    *,
    calc: Calculation,
    explicit_output_geometries: list[OutputGeometryEntry],
    fallback_geometry_id: int | None,
    context: str,
    is_single_atom_primary: bool = False,
    is_conformer_primary: bool = False,
) -> None:
    """Attach ``calculation_output_geometry`` rows for one calc.

    Producer-explicit path: when ``explicit_output_geometries`` is
    non-empty, each entry is resolved and linked at
    ``output_order = 1, 2, 3, ...`` in list order with the
    producer-declared role. Two payloads that canonicalize to the same
    Geometry row would violate the table's
    ``UNIQUE (calculation_id, geometry_id)`` constraint; we surface that
    as a 422 (``ValueError``) before the insert rather than letting it
    bubble out as a generic ``IntegrityError``. Geometries already linked
    in the same session (e.g. by ``_persist_irc_result`` or
    ``_persist_path_search_result``) are also rejected with the same error.

    Fallback path: when the list is empty, ``calc.type`` is in
    ``_OUTPUT_GEOMETRY_TYPES``, and ``fallback_geometry_id`` is provided,
    one row is added at ``output_order = 1`` with role ``final``. Only
    ``opt`` qualifies — the conformer geometry IS opt's converged output
    by construction; any other type's output role would be a guess.

    One exception, for a bundle's conformer primary when the conformer's
    geometry is a single atom (``is_single_atom_primary``): an atom
    has no geometry to optimise, so its honest primary is an ``sp``, and
    that ``sp`` is the only calculation that could carry the conformer's
    geometry. Without the link the conformer reads back with no geometry at
    all (``geometry_count`` 0, ``has_geometries`` false). Only an ``sp`` qualifies,
    and only the primary of a one-atom conformer: any other calculation
    still gets no invented output.

    A second exception, for a conformer's primary calculation when it is a
    ``composite`` (``is_conformer_primary``). A named composite
    method (CBS-QB3, G4, ...) optimises the geometry as the first step of its
    own recipe, so the one program run that produced the conformer's geometry
    is the composite, exactly as an ``opt`` primary's is. Only the primary
    qualifies: a composite deposited as an additional calculation still gets
    no invented output, because nothing says it produced *this* geometry.

    The two paths are mutually exclusive — declaring even one explicit
    output geometry suppresses the fallback for that calc.
    """
    if explicit_output_geometries:
        already_linked = _pending_output_geometry_ids(session, calc.id)
        seen_geometry_ids: set[int] = set()
        for output_order, entry in enumerate(
            explicit_output_geometries, start=1
        ):
            geom = resolve_geometry_payload(session, entry.geometry)
            if geom.id in seen_geometry_ids or geom.id in already_linked:
                raise ValueError(
                    f"{context}: output_geometries declares the same "
                    f"geometry more than once. The "
                    f"calculation_output_geometry table requires unique "
                    f"(calculation_id, geometry_id) pairs; declare each "
                    f"geometry at most once per calculation."
                )
            seen_geometry_ids.add(geom.id)
            assert_calculation_geometry_composition(
                session,
                calc=calc,
                geometry_id=geom.id,
                field=f"{context}: output_geometries[{output_order - 1}].geometry",
            )
            assert_isotopes(
                session,
                calc=calc,
                geometry_id=geom.id,
                field=f"{context}: output_geometries[{output_order - 1}].geometry",
            )
            session.add(
                CalculationOutputGeometry(
                    calculation_id=calc.id,
                    geometry_id=geom.id,
                    output_order=output_order,
                    role=entry.role,
                )
            )
        return

    fallback_applies = (
        calc.type in _OUTPUT_GEOMETRY_TYPES
        or (is_single_atom_primary and calc.type is CalculationType.sp)
        or (is_conformer_primary and calc.type is CalculationType.composite)
    )
    if fallback_geometry_id is not None and fallback_applies:
        if fallback_geometry_id not in _pending_output_geometry_ids(
            session, calc.id
        ):
            assert_calculation_geometry_composition(
                session,
                calc=calc,
                geometry_id=fallback_geometry_id,
                field=f"{context}: geometry_key",
            )
            assert_isotopes(
                session,
                calc=calc,
                geometry_id=fallback_geometry_id,
                field=f"{context}: geometry_key",
            )
            session.add(
                CalculationOutputGeometry(
                    calculation_id=calc.id,
                    geometry_id=fallback_geometry_id,
                    output_order=1,
                    role=CalculationGeometryRole.final,
                )
            )


def resolve_and_persist_calculation_with_results(
    session: Session,
    calc_upload: CalculationWithResultsPayload,
    *,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    created_by: int | None = None,
    as_primary: bool = False,
    minimum_rule_applies: bool = True,
) -> Calculation:
    """Resolve provenance, persist a calculation, and attach typed results.

    :param session: Active SQLAlchemy session.
    :param calc_upload: Upload-facing calculation block with optional results.
    :param species_entry_id: Owner species-entry id (mutually exclusive with TS).
    :param transition_state_entry_id: Owner TS-entry id.
    :param created_by: Optional application user id.
    :param as_primary: ``True`` for a conformer's or transition state's primary
        calculation, the run that produced its geometry. An assembled composite
        produced none and is refused there
        (``composite_assembled_cannot_be_primary``).
    :param minimum_rule_applies: ``False`` when the calculation belongs to a conformer whose primary optimisation
        states constraints (see :func:`persist_calculation_result`).
    :returns: Persisted ``Calculation`` row.
    """
    if as_primary:
        try:
            assert_assembled_not_primary(calc_upload.composite_result, subject="primary calculation")
        except CodedValidationError as exc:
            raise CodedValueError(exc.code, exc.detail, context=exc.context, message_prefix=False) from exc

    # Every wire rule that ties the block, the level and the software together:
    # software required unless an assembled composite, and an assembled
    # composite's scheme inline with its inputs filling every slot. The models
    # run it on parse; a payload built with ``model_copy`` skips it, and this is
    # the one seam every calculation passes through.
    assert_composite_calculation_shape(
        calc_upload.type,
        calc_upload.composite_result,
        level_of_theory=calc_upload.level_of_theory,
        software_release=calc_upload.software_release,
        output_log_absence=calc_upload.output_log_absence,
    )
    # The citation arrives as an inline fragment, never as a row id: a
    # depositor knows their paper's DOI, not our ``literature.id`` (the
    # schema rules). This is the single place it is
    # resolved — every upload root that persists a calculation comes
    # through here, so putting the resolution at any earlier seam would
    # mean doing it once per caller and getting it wrong in one of them,
    # which is how the raw id survived on five routes in the first place.
    literature_id = (
        resolve_or_create_literature(session, calc_upload.literature).id
        if calc_upload.literature is not None
        else None
    )
    request = CalculationCreateRequest(
        type=calc_upload.type,
        species_entry_id=species_entry_id,
        transition_state_entry_id=transition_state_entry_id,
        software_release=calc_upload.software_release,
        software_optional=(
            calc_upload.composite_result is not None
            and calc_upload.composite_result.assembly == CompositeAssembly.assembled
        ),
        workflow_tool_release=calc_upload.workflow_tool_release,
        level_of_theory=calc_upload.level_of_theory,
        literature_id=literature_id,
        execution_environment=calc_upload.execution_environment,
        actual_protocol_declaration=calc_upload.actual_protocol_declaration,
        output_log_absence=calc_upload.output_log_absence,
    )
    resolved = resolve_calculation_create_request(session, request)
    calculation = persist_calculation(session, resolved, created_by=created_by)
    # Record declared software provenance at ingest. No parser
    # banner reaches this seam (the upload payload carries only the declared
    # ref), so this resolves to ``declared_only``; the parser seam
    # (extract_and_store_calculation_parameters) later upgrades the status
    # to matched/enriched/mismatch/parsed_only when a banner is observed.
    record_software_reconciliation(
        session,
        calculation,
        declared_ref=calc_upload.software_release,
        parsed_software=None,
    )
    persist_calculation_result(session, calculation, calc_upload, minimum_rule_applies=minimum_rule_applies)
    persist_calculation_parameters(
        session,
        calculation,
        calc_upload.parameters,
        parameters_json=calc_upload.parameters_json,
        parameters_parser=calc_upload.parameters_parser,
        parameters_extracted_at=calc_upload.parameters_extracted_at,
    )
    return calculation


def persist_additional_calculations(
    session: Session,
    *,
    primary_calc: Calculation,
    additional_uploads: list[CalculationWithResultsPayload],
    geometry_id: int,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    created_by: int | None = None,
    warnings: list[UploadWarning] | None = None,
    stated_geometry_label: str = "the geometry of the conformer it belongs to",
) -> list[Calculation]:
    """Persist additional calculations with dependency edges to a primary.

    Creates each additional calculation, links it to the shared output
    geometry, attaches typed results, and wires a ``CalculationDependency``
    edge back to the primary calculation.

    :param session: Active SQLAlchemy session.
    :param primary_calc: The primary calculation row (parent for deps).
    :param additional_uploads: Additional calculation uploads.
    :param geometry_id: Shared output geometry id.
    :param species_entry_id: Owner species-entry id (mutually exclusive with TS).
    :param transition_state_entry_id: Owner TS-entry id.
    :param created_by: Optional application user id.
    :param stated_geometry_label: How a refusal names the geometry every
        additional freq/sp is taken to have run on (``geometry_id``): a freq or
        sp whose explicit ``input_geometries`` omit it is refused
        (``calculation_input_geometry_mismatch``).
    :param warnings: Optional out-list; an :class:`UploadWarning` with code
        ``W_DEPENDENCY_EDGE_NOT_INFERRED`` is appended for each inferred
        edge that was skipped because the primary's type does not fit the
        edge's role.
    :returns: List of newly created ``Calculation`` rows.
    """

    results: list[Calculation] = []
    primary_is_constrained = primary_calc.type.value == "opt" and bool(
        session.scalar(
            select(exists().where(CalculationConstraint.calculation_id == primary_calc.id))
        )
    )
    for position, calc_upload in enumerate(additional_uploads):
        # The label names the calculation's position in the payload the
        # caller sent, not its row id. A primary key is an internal handle
        # the caller cannot use, cannot verify, and did not ask for; the
        # index is the only identifier that means anything on their side of
        # the request.
        upload_label = (
            f"additional_calculations[{position}] (type='{calc_upload.type.value}')"
        )
        child_calc = resolve_and_persist_calculation_with_results(
            session,
            calc_upload,
            species_entry_id=species_entry_id,
            transition_state_entry_id=transition_state_entry_id,
            created_by=created_by,
            # a frequency on a conformer whose primary optimisation states constraints is not at a minimum
            minimum_rule_applies=not primary_is_constrained,
        )

        # Producer-explicit output_geometries take precedence. Otherwise
        # the narrowed fallback only fires for opt (the one calc type
        # whose converged output IS the conformer geometry); freq, sp,
        # and all other types now produce zero output_geometry rows
        # unless the producer declares them explicitly.
        attach_calculation_output_geometries(
            session,
            calc=child_calc,
            explicit_output_geometries=calc_upload.output_geometries,
            fallback_geometry_id=geometry_id,
            context=upload_label,
        )

        attach_calculation_input_geometries(
            session,
            calc=child_calc,
            explicit_input_geometries=calc_upload.input_geometries,
            fallback_geometry_id=geometry_id,
            context=upload_label,
            stated_geometry_id=geometry_id,
            stated_geometry_label=stated_geometry_label,
        )

        # These edges are inferred by the server, not declared by the
        # depositor, so one the dependency-role table
        # (``_DEPENDENCY_ROLE_TO_PARENT_TYPE``) forbids (e.g.
        # ``single_point_on`` under a primary that is not an ``opt``) is
        # skipped, not refused: DAG edges are opportunistic enrichment, and
        # the calculation stays stored and anchored to the observation. The
        # skip is disclosed as a warning so it is not silent.
        dep_role = _DEPENDENCY_ROLE_FOR_TYPE.get(calc_upload.type)
        if dep_role is not None:
            if dependency_role_type_compatible(primary_calc, dep_role):
                session.add(
                    CalculationDependency(
                        parent_calculation_id=primary_calc.id,
                        child_calculation_id=child_calc.id,
                        dependency_role=dep_role,
                    )
                )
            elif warnings is not None:
                expected = _DEPENDENCY_ROLE_TO_PARENT_TYPE[dep_role]
                edge_warning = UploadWarning.from_code(
                    field=f"additional_calculations[{position}]",
                    code=W_DEPENDENCY_EDGE_NOT_INFERRED,
                    context={
                        "dependency_role": dep_role.value,
                        "expected_parent_type": expected.value,
                        "primary_type": primary_calc.type.value,
                        "calculation_type": calc_upload.type.value,
                    },
                )
                note_warning_subject(session, edge_warning, SubmissionRecordType.calculation, child_calc.id)
                warnings.append(edge_warning)

        # Inverted-edge case: path_search is a TS-guess generator, so the
        # primary opt is ``optimized_from`` the path search rather than the
        # other way around.
        inverted_role = _INVERTED_DEPENDENCY_ROLE_FOR_TYPE.get(calc_upload.type)
        # Guard cannot fire today: the child is always ``path_search``,
        # which ``optimized_from`` always accepts. Kept so a new inverted
        # mapping is checked too.
        if inverted_role is not None and dependency_role_type_compatible(
            child_calc, inverted_role
        ):
            session.add(
                CalculationDependency(
                    parent_calculation_id=child_calc.id,
                    child_calculation_id=primary_calc.id,
                    dependency_role=inverted_role,
                )
            )

        results.append(child_calc)

    session.flush()
    return results
