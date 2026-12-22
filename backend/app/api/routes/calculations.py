"""Calculation read endpoints, plus the calculation-targeted artifact upload endpoint."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload
from tckdb_schemas.output_log_absence import check_output_log_absence

from app.api.client_version import require_supported_tckdb_client
from app.api.deps import (
    PaginationParams,
    can_modify_calculation_artifacts,
    get_current_user,
    get_db,
    get_write_db,
)
from app.api.errors import NotFoundError, not_found
from app.api.idempotency import IdempotencyContext, idempotency_dependency
from app.api.routes._legacy_reads import (
    EntityListResponse,
    Gate,
    LegacyVisibility,
    entity_page,
    legacy_route_class,
)
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationConstraint,
    CalculationDependency,
    CalculationFreqResult,
    CalculationGeometryValidation,
    CalculationHessian,
    CalculationInputGeometry,
    CalculationIRCPoint,
    CalculationIRCResult,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationParameter,
    CalculationPathSearchPoint,
    CalculationPathSearchResult,
    CalculationScanCoordinate,
    CalculationScanPoint,
    CalculationScanResult,
    CalculationSCFStability,
    CalculationSPResult,
    CalculationWavefunctionDiagnostic,
)
from app.db.models.common import (
    CalculationType,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.geometry import Geometry
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.software import Software, SoftwareRelease
from app.schemas.entities.calculation import (
    CalculationArtifactRead,
    CalculationConstraintRead,
    CalculationDependencyDirectionalRead,
    CalculationFreqResultRead,
    CalculationGeometryValidationRead,
    CalculationHessianRead,
    CalculationInputGeometryDetailRead,
    CalculationIRCPointRead,
    CalculationIRCResultRead,
    CalculationOptResultRead,
    CalculationOutputGeometryDetailRead,
    CalculationParameterRead,
    CalculationPathSearchPointRead,
    CalculationPathSearchResultRead,
    CalculationRead,
    CalculationScanCoordinateRead,
    CalculationScanPointRead,
    CalculationScanResultRead,
    CalculationSCFStabilityRead,
    CalculationSPResultRead,
    CalculationWavefunctionDiagnosticRead,
)
from app.schemas.fragments.artifact import ArtifactCarryingRequest, ArtifactIn
from app.schemas.upload_warning import UploadWarning
from app.services.artifact_persistence import (
    link_artifacts_to_deposit_submission,
    persist_artifact_batch,
)
from app.services.artifact_warning_recheck import (
    recheck_calculation_warnings,
    recheck_output_log_coverage,
    retire_output_log_ending_warnings,
    statmech_external_symmetry_findings,
    store_statmech_external_symmetry,
)
from app.services.calculation_parameter_extraction import (
    inputs_first,
    try_extract_parameters_from_artifact_upload,
)
from app.services.charge_multiplicity_extraction import (
    try_reconcile_charge_multiplicity_from_output_upload,
)
from app.services.deposit_warnings import store_deposit_warnings
from app.services.hessian_extraction import (
    try_extract_hessian_from_artifact_upload,
)
from app.services.hessian_method_deck_check import try_hessian_method_disagreement_from_input_upload
from app.services.input_geometry_extraction import (
    try_extract_input_geometry_from_artifact_upload,
)
from app.services.output_log_coverage import try_earlier_output_logs
from app.services.output_log_ending import judge_output_logs, output_log_ending_warnings
from app.services.point_group_extraction import try_note_point_group_from_output_upload
from app.services.public_refs import PREFIXES
from app.services.record_review import RecordRef
from app.services.scientific_read.handles import (
    canonical_level_of_theory_id,
    handle_type_mismatch_error,
    is_ref_handle,
)
from app.services.scientific_read.lot_identity_filters import basis_matches, method_matches
from app.services.software_banner_extraction import (
    try_reconcile_software_from_output_uploads,
)
from app.services.software_resolution import software_name_clause
from app.services.sp_energy_extraction import (
    try_reconcile_sp_energy_from_output_upload,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    route_class=legacy_route_class(
        {
            "calculation_id": Gate(SubmissionRecordType.calculation, "Calculation"),
        }
    )
)

#: The write routes of the calculations path: no read profile applies to them.
write_router = APIRouter(route_class=ServerFaultRoute)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _calculation_for_ref(session: Session, ref: str) -> Calculation:
    """The calculation a path names by its ``calc_`` ref, or 404.

    Resolves only. The artifact route applies its approval-freeze and
    ownership checks to the returned row. A plain ``public_ref`` lookup (no
    read-profile floor: this is a write route). A row id is refused, 422
    ``invalid_handle``; an unknown ref is 404 ``handle_not_found``.
    """
    if not is_ref_handle(ref):
        raise ValueError(f"invalid_handle: {ref!r} is not a <prefix>_<body> public ref")
    expected = PREFIXES["Calculation"]
    prefix = ref.split("_", 1)[0]
    if prefix != expected:
        raise handle_type_mismatch_error("calculation", expected, prefix, noun="handle")
    calculation = session.scalars(
        select(Calculation).where(Calculation.public_ref == ref)
    ).first()
    if calculation is None:
        raise not_found("calculation", ref=ref, code="handle_not_found")
    return calculation


def _get_calculation_or_404(
    calculation_id: int, session: Session
) -> Calculation:
    calc = session.get(Calculation, calculation_id)
    if calc is None:
        raise NotFoundError("Calculation not found")
    return calc


# ---------------------------------------------------------------------------
# Parent resource
# ---------------------------------------------------------------------------


@router.get("", response_model=EntityListResponse[CalculationRead])
def list_calculations(
    session: Session = Depends(get_db),
    pagination: PaginationParams = Depends(),
    visibility: LegacyVisibility = Depends(),
    # MVP filters (parent-table columns)
    type: CalculationType | None = Query(None),
    species_entry_id: int | None = Query(None),
    transition_state_entry_id: int | None = Query(None),
    conformer_observation_id: int | None = Query(None),
    lot_id: int | None = Query(None),
    software_release_id: int | None = Query(None),
    workflow_tool_release_id: int | None = Query(None),
    literature_id: int | None = Query(None),
    # Optional joined filters
    method: str | None = Query(None),
    basis: str | None = Query(None),
    software_name: str | None = Query(None),
):
    needs_join = method is not None or basis is not None or software_name is not None

    # Build base filter on parent-table columns.
    base = select(Calculation.id)
    if type is not None:
        base = base.where(Calculation.type == type)
    if species_entry_id is not None:
        base = base.where(Calculation.species_entry_id == species_entry_id)
    if transition_state_entry_id is not None:
        base = base.where(
            Calculation.transition_state_entry_id == transition_state_entry_id
        )
    if conformer_observation_id is not None:
        base = base.where(
            Calculation.conformer_observation_id == conformer_observation_id
        )
    if lot_id is not None:
        # A merged row's id names the row it was merged into.
        base = base.where(
            Calculation.lot_id == canonical_level_of_theory_id(session, lot_id)
        )
    if software_release_id is not None:
        base = base.where(Calculation.software_release_id == software_release_id)
    if workflow_tool_release_id is not None:
        base = base.where(
            Calculation.workflow_tool_release_id == workflow_tool_release_id
        )
    if literature_id is not None:
        base = base.where(Calculation.literature_id == literature_id)

    # Joined filters: LOT method/basis, software name.
    if method is not None or basis is not None:
        base = base.join(LevelOfTheory, Calculation.lot_id == LevelOfTheory.id)
        if method is not None:
            base = base.where(method_matches(method))
        if basis is not None:
            base = base.where(basis_matches(basis))
    if software_name is not None:
        base = base.join(
            SoftwareRelease,
            Calculation.software_release_id == SoftwareRelease.id,
        ).join(Software, SoftwareRelease.software_id == Software.id)
        base = base.where(software_name_clause(software_name))

    hidden = visibility.hidden(session, SubmissionRecordType.calculation, base)
    base = visibility.restrict(base, Calculation.id, SubmissionRecordType.calculation)

    if needs_join:
        # Two-query pattern: count distinct parent IDs, then fetch.
        id_subquery = base.distinct().subquery()
        total = session.scalar(
            select(func.count()).select_from(id_subquery)
        ) or 0
        rows = session.scalars(
            select(Calculation)
            .where(Calculation.id.in_(select(id_subquery.c.id)))
            .order_by(Calculation.id)
            .offset(pagination.skip)
            .limit(pagination.limit)
        ).all()
    else:
        total = session.scalar(
            select(func.count()).select_from(base.subquery())
        ) or 0
        rows = session.scalars(
            select(Calculation)
            .where(Calculation.id.in_(base))
            .order_by(Calculation.id)
            .offset(pagination.skip)
            .limit(pagination.limit)
        ).all()

    return entity_page(
        [CalculationRead.model_validate(r) for r in rows],
        total=total,
        skip=pagination.skip,
        limit=pagination.limit,
        hidden=hidden,
    )


@router.get("/{calculation_id}", response_model=CalculationRead)
def get_calculation(calculation_id: int, session: Session = Depends(get_db)):
    calc = _get_calculation_or_404(calculation_id, session)
    return CalculationRead.model_validate(calc)


# ---------------------------------------------------------------------------
# SP / opt / freq results (one-to-one → 404 when absent)
# ---------------------------------------------------------------------------


@router.get("/{calculation_id}/sp-result", response_model=CalculationSPResultRead)
def get_sp_result(calculation_id: int, session: Session = Depends(get_db)):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationSPResult).where(
            CalculationSPResult.calculation_id == calculation_id
        )
    )
    if row is None:
        raise NotFoundError(
            "SP result not found for the calculation"
        )
    return CalculationSPResultRead.model_validate(row)


@router.get("/{calculation_id}/opt-result", response_model=CalculationOptResultRead)
def get_opt_result(calculation_id: int, session: Session = Depends(get_db)):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationOptResult).where(
            CalculationOptResult.calculation_id == calculation_id
        )
    )
    if row is None:
        raise NotFoundError(
            "Optimization result not found for the calculation"
        )
    return CalculationOptResultRead.model_validate(row)


@router.get("/{calculation_id}/freq-result", response_model=CalculationFreqResultRead)
def get_freq_result(calculation_id: int, session: Session = Depends(get_db)):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationFreqResult)
        .where(CalculationFreqResult.calculation_id == calculation_id)
        .options(selectinload(CalculationFreqResult.modes))
    )
    if row is None:
        raise NotFoundError(
            "Frequency result not found for the calculation"
        )
    return CalculationFreqResultRead.model_validate(row)


@router.get("/{calculation_id}/hessian", response_model=CalculationHessianRead)
def get_hessian(calculation_id: int, session: Session = Depends(get_db)):
    """The calculation's stored Cartesian Hessian (``calc_hessian``), if any.

    Returns the packed lower triangle exactly as stored — no re-derivation,
    no unit conversion (native hartree/bohr²). 404 ``hessian_not_found``
    when the calculation carries no stored matrix (most calculations: this
    is a one-row-per-calculation side table, absent by default, same as
    :class:`~app.db.models.calculation.CalculationSCFStability`). Same
    auth/visibility as the parent calculation resource — none beyond
    calculation existence, matching the other one-to-one result reads on this router.
    """
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationHessian).where(
            CalculationHessian.calculation_id == calculation_id
        )
    )
    if row is None:
        raise NotFoundError(
            "Hessian not found for the calculation", code="hessian_not_found"
        )
    return CalculationHessianRead.model_validate(row)


# ---------------------------------------------------------------------------
# Input / output geometries (one-to-many → [] when empty)
# ---------------------------------------------------------------------------


@router.get(
    "/{calculation_id}/input-geometries",
    response_model=list[CalculationInputGeometryDetailRead],
)
def list_input_geometries(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationInputGeometry)
        .where(CalculationInputGeometry.calculation_id == calculation_id)
        .options(joinedload(CalculationInputGeometry.geometry).selectinload(Geometry.atoms))
        .order_by(CalculationInputGeometry.input_order)
    ).unique().all()
    return [CalculationInputGeometryDetailRead.model_validate(r) for r in rows]


@router.get(
    "/{calculation_id}/output-geometries",
    response_model=list[CalculationOutputGeometryDetailRead],
)
def list_output_geometries(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationOutputGeometry)
        .where(CalculationOutputGeometry.calculation_id == calculation_id)
        .options(joinedload(CalculationOutputGeometry.geometry).selectinload(Geometry.atoms))
        .order_by(CalculationOutputGeometry.output_order)
    ).unique().all()
    return [CalculationOutputGeometryDetailRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Dependencies (one-to-many → [] when empty)
# ---------------------------------------------------------------------------


@router.get(
    "/{calculation_id}/dependencies",
    response_model=list[CalculationDependencyDirectionalRead],
)
def list_dependencies(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    # Return both outgoing and incoming edges, annotated with direction.
    rows = session.scalars(
        select(CalculationDependency)
        .where(
            (CalculationDependency.parent_calculation_id == calculation_id)
            | (CalculationDependency.child_calculation_id == calculation_id)
        )
        .order_by(
            CalculationDependency.dependency_role.asc(),
            CalculationDependency.parent_calculation_id.asc(),
            CalculationDependency.child_calculation_id.asc(),
        )
    ).all()
    result = []
    for row in rows:
        direction = (
            "outgoing" if row.parent_calculation_id == calculation_id else "incoming"
        )
        result.append(
            CalculationDependencyDirectionalRead(
                parent_calculation_id=row.parent_calculation_id,
                child_calculation_id=row.child_calculation_id,
                dependency_role=row.dependency_role,
                direction=direction,
            )
        )
    return result


# ---------------------------------------------------------------------------
# Constraints (one-to-many → [] when empty)
# ---------------------------------------------------------------------------


@router.get(
    "/{calculation_id}/constraints",
    response_model=list[CalculationConstraintRead],
)
def list_constraints(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationConstraint)
        .where(CalculationConstraint.calculation_id == calculation_id)
        .order_by(CalculationConstraint.constraint_index)
    ).all()
    return [CalculationConstraintRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Scan sub-resources
# ---------------------------------------------------------------------------


@router.get("/{calculation_id}/scan-result", response_model=CalculationScanResultRead)
def get_scan_result(calculation_id: int, session: Session = Depends(get_db)):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationScanResult)
        .where(CalculationScanResult.calculation_id == calculation_id)
        .options(
            selectinload(CalculationScanResult.coordinates),
            selectinload(CalculationScanResult.constraints),
            selectinload(CalculationScanResult.points).selectinload(
                CalculationScanPoint.coordinate_values
            ),
        )
    )
    if row is None:
        raise NotFoundError(
            "Scan result not found for the calculation"
        )
    return CalculationScanResultRead.model_validate(row)


@router.get(
    "/{calculation_id}/scan-coordinates",
    response_model=list[CalculationScanCoordinateRead],
)
def list_scan_coordinates(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationScanCoordinate)
        .where(CalculationScanCoordinate.calculation_id == calculation_id)
        .order_by(CalculationScanCoordinate.coordinate_index.asc())
    ).all()
    return [CalculationScanCoordinateRead.model_validate(r) for r in rows]


@router.get(
    "/{calculation_id}/scan-points",
    response_model=list[CalculationScanPointRead],
)
def list_scan_points(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationScanPoint)
        .where(CalculationScanPoint.calculation_id == calculation_id)
        .options(selectinload(CalculationScanPoint.coordinate_values))
        .order_by(CalculationScanPoint.point_index.asc())
    ).all()
    return [CalculationScanPointRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# IRC sub-resources
# ---------------------------------------------------------------------------


@router.get("/{calculation_id}/irc-result", response_model=CalculationIRCResultRead)
def get_irc_result(calculation_id: int, session: Session = Depends(get_db)):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationIRCResult)
        .where(CalculationIRCResult.calculation_id == calculation_id)
        .options(selectinload(CalculationIRCResult.points))
    )
    if row is None:
        raise NotFoundError(
            "IRC result not found for the calculation"
        )
    return CalculationIRCResultRead.model_validate(row)


@router.get(
    "/{calculation_id}/irc-points",
    response_model=list[CalculationIRCPointRead],
)
def list_irc_points(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationIRCPoint)
        .where(CalculationIRCPoint.calculation_id == calculation_id)
        .order_by(CalculationIRCPoint.point_index.asc())
    ).all()
    return [CalculationIRCPointRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Path-search sub-resources (NEB / GSM / string methods)
# ---------------------------------------------------------------------------


@router.get(
    "/{calculation_id}/path-search-result",
    response_model=CalculationPathSearchResultRead,
)
def get_path_search_result(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationPathSearchResult)
        .where(CalculationPathSearchResult.calculation_id == calculation_id)
        .options(selectinload(CalculationPathSearchResult.points))
    )
    if row is None:
        raise NotFoundError(
            "Path-search result not found for the calculation"
        )
    return CalculationPathSearchResultRead.model_validate(row)


@router.get(
    "/{calculation_id}/path-search-points",
    response_model=list[CalculationPathSearchPointRead],
)
def list_path_search_points(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationPathSearchPoint)
        .where(CalculationPathSearchPoint.calculation_id == calculation_id)
        .order_by(CalculationPathSearchPoint.point_index.asc())
    ).all()
    return [CalculationPathSearchPointRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Parameters, artifacts, geometry validation
# ---------------------------------------------------------------------------


@router.get(
    "/{calculation_id}/parameters",
    response_model=list[CalculationParameterRead],
)
def list_parameters(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationParameter)
        .where(CalculationParameter.calculation_id == calculation_id)
        .order_by(
            CalculationParameter.parameter_index.asc().nullslast(),
            CalculationParameter.id.asc(),
        )
    ).all()
    return [CalculationParameterRead.model_validate(r) for r in rows]


@router.get(
    "/{calculation_id}/artifacts",
    response_model=list[CalculationArtifactRead],
)
def list_artifacts(
    calculation_id: int, session: Session = Depends(get_db)
):
    _get_calculation_or_404(calculation_id, session)
    rows = session.scalars(
        select(CalculationArtifact)
        .where(CalculationArtifact.calculation_id == calculation_id)
        .order_by(CalculationArtifact.id.asc())
    ).all()
    return [CalculationArtifactRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Artifact upload — POST /calculations/{calculation_ref}/artifacts
# ---------------------------------------------------------------------------


class ArtifactsUploadRequest(ArtifactCarryingRequest):
    """Inline batch artifact upload payload.

    All artifacts in the batch are validated end-to-end before any
    storage write fires. A single per-artifact failure rejects the
    whole batch with no DB rows and no S3 writes.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "x-tckdb-example-requires": (
                "a calculation the caller deposited (or owns through a live submission), "
                "named by the calculation_ref in the path; a conformer upload returns one"
            ),
            "examples": [
                {
                    "artifacts": [
                        {
                            "kind": "output_log",
                            "filename": "opt.log",
                            "content_base64": "IEVudGVyaW5nIEdhdXNzaWFuIFN5c3RlbSwgTGluayAwPWcxNgogTm9ybWFsIHRlcm1pbmF0aW9uIG9mIEdhdXNzaWFuIDE2Lgo="
                        }
                    ]
                }
            ]
        },
    )

    artifacts: list[ArtifactIn] = Field(min_length=1)


class ArtifactsUploadResult(BaseModel):
    calculation_id: int
    #: The ``calc_`` ref of the same calculation.
    calculation_ref: str | None = None
    artifacts: list[CalculationArtifactRead]
    warnings: list[UploadWarning] = []


@write_router.post(
    "/{calculation_ref}/artifacts",
    response_model=ArtifactsUploadResult,
    status_code=201,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def upload_calculation_artifacts(
    calculation_ref: Annotated[
        str,
        Path(
            description=(
                "The calculation, by its ``calc_`` ref (upload responses "
                "return it as ``calculation_ref``). A row id is refused: 422 "
                "``invalid_handle``."
            ),
        ),
    ],
    request: ArtifactsUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    """Attach one or more artifacts (logs, inputs, checkpoints) to a
    calculation.

    Second-phase upload: the calculation must already exist (typically
    created via ``POST /uploads/conformers`` or a contribution bundle).
    The upload is batch-atomic — any per-artifact validation failure in
    the request rejects the entire batch with 422 and no DB rows or S3
    writes are produced. If a storage write fails partway through pass-2,
    pending rows roll back and content-addressed objects are retained for
    reference-aware garbage collection; deleting a digest key eagerly could
    remove bytes shared with an existing record.

    A storage failure returns 503 (`artifact_storage_unavailable`) when the
    object store did not answer, and **507** (`artifact_storage_full`) when
    it answered and refused the write for want of room. The second is not
    transient from a depositor's side: an operator must free space or raise
    the store's quota, so retrying is futile until they do.

    Authorization (any one of):

    - the caller created the calculation (``calculation.created_by ==
      current_user.id``);
    - the caller owns a live submission linked to this calculation
      through ``submission_record_link`` (rejected/superseded
      submissions do not qualify);
    - the caller has the ``curator`` or ``admin`` role.

    Notes for future maintainers:

    - This endpoint assumes calculations are non-deletable. There is no
      ``DELETE /calculations/{id}`` route today; if one is added later
      it must hold a row lock on the calculation before deletion to
      avoid a TOCTOU race against in-flight artifact uploads.
    - ``CalculationArtifact`` rows are append-only artifact-metadata
      records. They intentionally do not deduplicate rows by content
      hash; same-bytes uploads from different events produce two rows
      pointing at one content-addressed object. Each row records
      ``filename`` and ``created_by`` so the audit trail is meaningful
      even when the bytes are opaque (e.g. binary checkpoints).
    """
    if (replay := idem.maybe_replay()) is not None:
        return replay

    calculation = _calculation_for_ref(session, calculation_ref)
    calc_pk = calculation.id

    # Approval publishes the exact evidence set attached at review time.
    # Once a calculation has ever been approved, appending an artifact would
    # make unreviewed bytes immediately eligible for public download. Curators
    # must publish a corrected calculation instead of mutating accepted
    # evidence.
    was_approved = session.scalar(
        select(RecordReview.id)
        .outerjoin(
            RecordReviewEvent,
            RecordReviewEvent.record_review_id == RecordReview.id,
        )
        .where(
            RecordReview.record_type == SubmissionRecordType.calculation,
            RecordReview.record_id == calc_pk,
            (
                (RecordReview.status == RecordReviewStatus.approved)
                | (RecordReviewEvent.to_status == RecordReviewStatus.approved)
            ),
        )
        .limit(1)
    )
    if was_approved is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Artifacts are immutable after calculation approval; publish a "
                "corrected calculation instead of changing accepted evidence."
            ),
        )

    if not can_modify_calculation_artifacts(session, calculation, current_user):
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to attach artifacts to this calculation.",
        )

    # A calculation that states its program wrote no output log cannot be given one. Checked here, against the stored
    # statement, because the single-calculation upload shapes carry no artifacts and the log arrives in a second
    # request. After the approval and authorization checks, so a caller who may not attach learns nothing about the
    # calculation; before any write, so a refusal stores nothing.
    check_output_log_absence(
        calculation.output_log_absence,
        [artifact.kind for artifact in request.artifacts],
        location="artifacts",
        context={"calculation_ref": calculation.public_ref},
    )

    # persist_artifact_batch flushes internally so SQL-layer errors are
    # caught by its rollback block. If it returns, rows are flushed; if it
    # raises, SQL rows roll back and newly written CAS bytes remain as safe,
    # reclaimable orphans.
    rows = persist_artifact_batch(
        session,
        calculation_id=calc_pk,
        artifacts=request.artifacts,
        created_by=current_user.id,
    )

    # Evidence added after the fact still joins the deposit's submission, so
    # it has the same submission trail as artifacts uploaded with the
    # calculation.
    deposit_submission = link_artifacts_to_deposit_submission(
        session,
        calculation_id=calc_pk,
        artifacts=rows,
        user=current_user,
    )

    # Opportunistic per-artifact extraction, both best-effort (never abort
    # the upload): input artifacts yield calculation_parameter rows; output
    # logs reconcile the single-point energy against what the tool reported,
    # filling it when absent and flagging a mismatch for review.
    warnings: list[UploadWarning] = []
    earlier_logs = try_earlier_output_logs(session, calculation, request.artifacts)
    for art_in in inputs_first(request.artifacts):
        try_extract_parameters_from_artifact_upload(
            session, calculation, art_in, warnings=warnings
        )
        sp_warning = try_reconcile_sp_energy_from_output_upload(
            session, calculation, art_in
        )
        if sp_warning is not None:
            warnings.append(sp_warning)
        # A deck attached after the deposit was judged may state a Hessian
        # method the stored tolerance does not rest on: flag, never relabel.
        deck_warning = try_hessian_method_disagreement_from_input_upload(session, calculation, art_in)
        if deck_warning is not None:
            warnings.append(deck_warning)
        # Output logs also state the charge and spin multiplicity the run
        # actually used; contradicting the declared identity is flagged.
        warnings.extend(
            try_reconcile_charge_multiplicity_from_output_upload(
                calculation, art_in
            )
        )
        # Fill-when-absent: a freq log / ORCA .hess yields the Cartesian
        # force-constant matrix, bound to the calc's input geometry.
        hessian_warning = try_extract_hessian_from_artifact_upload(
            session, calculation, art_in, written_by=current_user.id
        )
        if hessian_warning is not None:
            warnings.append(hessian_warning)
        # Fill-when-absent-or-degenerate: an opt calc's own input deck / log
        # yields its true starting geometry, when none is on file yet or the
        # one on file only duplicates the output (see the module docstring).
        try_extract_input_geometry_from_artifact_upload(session, calculation, art_in)
        # The full point group a log prints is kept for the statmech records that cite this calculation.
        try_note_point_group_from_output_upload(session, calculation, art_in)

    # Each output log is judged by how it ends; a failed or cut-off log is stored and named, never refused.
    judged_logs = judge_output_logs(session, request.artifacts, rows)
    warnings.extend(output_log_ending_warnings(judged_logs))

    # Output logs also carry the program's version banner; a version the
    # declared release lacked re-points the calculation. Once per
    # batch, so every log is compared with the declared release.
    software_warning = try_reconcile_software_from_output_uploads(
        session, calculation, request.artifacts
    )
    if software_warning is not None:
        warnings.append(software_warning)

    # Statmech records that cite this calculation are checked against the point group the new log printed. Found
    # here, before the calculation's own warnings are stored (that store forgets the session's notes), and stored on
    # the statmech records after it, so they are never placed on the calculation.
    statmech_findings = statmech_external_symmetry_findings(session, calc_pk)

    # Stored beside the calculation, under the submission it joined when it joined one; with no live submission to join
    # the rows name the calculation alone, so a warning is never dropped. No marker row: this is not a re-check of the
    # deposit, only what the new evidence earned.
    if warnings:
        store_deposit_warnings(
            session,
            deposit_submission.id if deposit_submission is not None else None,
            warnings,
            targets=[RecordRef(SubmissionRecordType.calculation, calc_pk)],
            mark_checked=False,
            written_by=current_user.id,
        )

    warnings.extend(store_statmech_external_symmetry(session, statmech_findings, written_by=current_user.id))

    # Re-run the file-dependent checks; retirements commit or roll back with the attach.
    warnings.extend(
        recheck_calculation_warnings(
            session,
            calc_pk,
            cause="artifact_attached",
            submission_id=deposit_submission.id if deposit_submission is not None else None,
            written_by=current_user.id,
        )
    )

    retire_output_log_ending_warnings(session, calc_pk, judged_logs, written_by=current_user.id)

    # At most one current warning for what the calculation's output logs leave unread.
    warnings.extend(
        recheck_output_log_coverage(
            session,
            calculation,
            request.artifacts,
            earlier=earlier_logs,
            submission_id=deposit_submission.id if deposit_submission is not None else None,
            written_by=current_user.id,
        )
    )

    result = ArtifactsUploadResult(
        calculation_id=calc_pk,
        calculation_ref=calculation.public_ref,
        artifacts=[CalculationArtifactRead.model_validate(r) for r in rows],
        warnings=warnings,
    )
    idem.record(session, status_code=201, body=result.model_dump(mode="json"))
    return result


@router.get(
    "/{calculation_id}/geometry-validation",
    response_model=CalculationGeometryValidationRead,
)
def get_geometry_validation(
    calculation_id: int, session: Session = Depends(get_db)
):
    """Return geometry-identity validation evidence for a calculation.

    Reports whether the calculation's output geometry preserves the declared
    molecular identity (graph isomorphism vs. species SMILES, optional
    Kabsch RMSD against the input geometry).

    This is **not** SCF/wavefunction stability — see
    ``GET /calculations/{id}/scf-stability`` for that — and it is not
    frequency/stationary-point validation.

    Unlike the SCF-stability endpoint, missing rows return 404 rather than
    a projected ``not_checked`` payload: geometry validation is not yet
    populated by the standard upload workflow, so most calculations
    legitimately have no record here today.
    """
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationGeometryValidation).where(
            CalculationGeometryValidation.calculation_id == calculation_id
        )
    )
    if row is None:
        raise NotFoundError(
            "Geometry validation not found for the calculation"
        )
    return CalculationGeometryValidationRead.model_validate(row)


@router.get(
    "/{calculation_id}/scf-stability",
    response_model=CalculationSCFStabilityRead,
)
def get_scf_stability(
    calculation_id: int, session: Session = Depends(get_db)
):
    """Return SCF wavefunction stability evidence for a calculation.

    Unlike sibling result endpoints, this endpoint never 404s on a
    missing row: absence of a ``calc_scf_stability`` row is the
    canonical encoding of "not checked", and the response projects
    ``status = "not_checked"`` with all evidence fields ``null``.
    """
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationSCFStability).where(
            CalculationSCFStability.calculation_id == calculation_id
        )
    )
    if row is None:
        return CalculationSCFStabilityRead(
            calculation_id=calculation_id,
            status="not_checked",
        )
    return CalculationSCFStabilityRead.model_validate(row)


@router.get(
    "/{calculation_id}/wavefunction-diagnostic",
    response_model=CalculationWavefunctionDiagnosticRead,
)
def get_wavefunction_diagnostic(
    calculation_id: int, session: Session = Depends(get_db)
):
    """Return parsed wavefunction diagnostics for a calculation.

    Reports coupled-cluster / multireference scalar diagnostics
    (T1, D1, T1 norm, largest T2 amplitude) parsed from the calculation
    output. This is electronic-structure trustworthiness evidence, not
    SCF stability and not species identity.

    Missing rows return 404: absence means "not parsed / not applicable
    / not reported" rather than the SCF-stability-style ``not_checked``
    projection, because most calculations legitimately have no row here.
    """
    _get_calculation_or_404(calculation_id, session)
    row = session.scalar(
        select(CalculationWavefunctionDiagnostic).where(
            CalculationWavefunctionDiagnostic.calculation_id == calculation_id
        )
    )
    if row is None:
        raise NotFoundError(
            "Wavefunction diagnostic not found for the calculation"
        )
    return CalculationWavefunctionDiagnosticRead.model_validate(row)
