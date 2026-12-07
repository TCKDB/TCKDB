"""Curator operations for reproducibility and accepted-record replacement."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.client_version import require_supported_tckdb_client
from app.api.config import settings
from app.api.deps import PaginationParams, get_db, get_write_db, require_curator_or_admin
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.common import StructureFindingScope, SubmissionRecordType
from app.schemas.entities.reproducibility_assessment import ReproducibilityAssessmentRead
from app.schemas.entities.scientific_record_supersession import (
    ScientificRecordSupersessionRead,
    ScientificRecordSupersessionRequest,
)
from app.schemas.entities.species_name import SpeciesNameCreate, SpeciesNameRead
from app.schemas.entities.structure_evidence_finding import (
    StructureEvidenceFindingCreate,
    StructureEvidenceFindingPageRead,
    StructureEvidenceFindingRead,
)
from app.schemas.reads.scientific_release import CuratorSummary
from app.services.record_models import RECORD_MODELS
from app.services.record_refs import REF_BEARING_RECORD_TYPES, resolve_record_public_ref
from app.services.reproducibility_assessment import get_latest_reproducibility_assessment
from app.services.reproducibility_rubric import evaluate_and_append_reproducibility
from app.services.scientific_read.handles import (
    handle_type_mismatch_error,
    parse_handle,
    resolve_path_handle,
)
from app.services.scientific_read.internal_ids import is_internal_id_key
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.species_name_curation import SpeciesNameDuplicate, add_species_name, retire_species_name
from app.services.structure_evidence_finding import (
    append_structure_evidence_finding,
    list_findings_for_subject,
    present_findings,
)

router = APIRouter(route_class=ServerFaultRoute)


_RECORD_HANDLE = Path(
    min_length=1,
    max_length=64,
    description="Public ref of a record of `record_type`, or its row id.",
)


def _record_id_from_handle(session: Session, record_type: SubmissionRecordType, handle: str) -> int:
    """Resolve a record handle; a type with no public ref takes only its row id."""
    if record_type not in REF_BEARING_RECORD_TYPES:
        kind, parsed = parse_handle(handle)
        if kind != "id":
            prefix = handle.split("_", 1)[0]
            raise handle_type_mismatch_error(record_type.value, "(row id only)", prefix, noun="handle")
        return int(parsed)
    return resolve_path_handle(session, RECORD_MODELS[record_type], handle, kind_label=record_type.value)


def _strip_set_ids(value: Any) -> Any:
    """Drop id-named keys that hold a value; a null id stays, since the absence is the finding."""
    if isinstance(value, dict):
        return {
            key: _strip_set_ids(item)
            for key, item in value.items()
            if not (is_internal_id_key(key) and item is not None)
        }
    if isinstance(value, list):
        return [_strip_set_ids(item) for item in value]
    return value


def _key_evidence_by_ref(payload: dict[str, Any]) -> None:
    """Key each calculation snapshot by its public ref instead of its row id."""
    evidence = (payload.get("context_json") or {}).get("calculation_evidence")
    if isinstance(evidence, dict):
        payload["context_json"]["calculation_evidence"] = {
            snapshot["columns"]["public_ref"]: snapshot for snapshot in evidence.values()
        }


def _assessment_response(session: Session, row: Any) -> ReproducibilityAssessmentRead | JSONResponse:
    """The assessment, without integer ids unless the deployment allows them."""
    model = ReproducibilityAssessmentRead.model_validate(row)
    model.record_ref = resolve_record_public_ref(session, record_type=model.record_type, record_id=row.record_id)
    if settings.allow_public_internal_ids:
        return model
    payload = model.model_dump(mode="json")
    _key_evidence_by_ref(payload)
    return JSONResponse(_strip_set_ids(payload))


@router.post(
    "/reproducibility-assessments/{record_type}/{record_handle}/evaluate",
    response_model=ReproducibilityAssessmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def evaluate_reproducibility(
    record_type: SubmissionRecordType,
    record_handle: str = _RECORD_HANDLE,
    session: Session = Depends(get_write_db, scope="function"),
    _actor: AppUser = Depends(require_curator_or_admin),
) -> Any:
    """Derive and append the current system-owned assessment.

    A merged-away species, species entry or reaction is assessed as its survivor; `record_ref` names the record assessed.
    """
    row = evaluate_and_append_reproducibility(
        session,
        record_type=record_type,
        record_id=_record_id_from_handle(session, record_type, record_handle),
    )
    response = _assessment_response(session, row)
    if isinstance(response, JSONResponse):
        response.status_code = status.HTTP_201_CREATED
    return response


@router.get(
    "/reproducibility-assessments/{record_type}/{record_handle}/latest",
    response_model=ReproducibilityAssessmentRead,
)
def read_latest_reproducibility_assessment(
    record_type: SubmissionRecordType,
    record_handle: str = _RECORD_HANDLE,
    session: Session = Depends(get_db),
    _actor: AppUser = Depends(require_curator_or_admin),
) -> Any:
    """Return the latest immutable assessment for one record.

    A merged-away species, species entry or reaction answers with its survivor's; `record_ref` names the record read.
    """
    row = get_latest_reproducibility_assessment(
        session,
        record_type=record_type,
        record_id=_record_id_from_handle(session, record_type, record_handle),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="No reproducibility assessment found for this record.")
    return _assessment_response(session, row)


@router.post(
    "/scientific-record-supersessions",
    response_model=ScientificRecordSupersessionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def create_scientific_record_supersession(
    body: ScientificRecordSupersessionRequest,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> ScientificRecordSupersessionRead:
    """Append a same-subject replacement edge and deprecate the older record."""
    edge = supersede_scientific_record(
        session,
        record_type=body.record_type,
        superseded_record_id=body.superseded_record_id,
        superseding_record_id=body.superseding_record_id,
        actor=actor,
        reason=body.reason,
    )
    return ScientificRecordSupersessionRead.model_validate(edge)


@router.post(
    "/structure-evidence-findings",
    response_model=StructureEvidenceFindingRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def create_structure_evidence_finding(
    body: StructureEvidenceFindingCreate,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> StructureEvidenceFindingRead:
    """Append an authorized adjudication about a geometry, calculation or structure determination.

    Append-only: a finding is never edited or deleted, and a correction is a later adjudication naming the
    earlier finding. The authority is fixed by this route's role gate and the author is the caller.
    """
    finding = append_structure_evidence_finding(
        session,
        actor=actor,
        scope=body.scope,
        subject_ref=body.subject_ref,
        kind=body.kind,
        verdict=body.verdict,
        rationale=body.rationale,
        role=body.role,
        source_calculation_ref=body.source_calculation_ref,
        literature_ref=body.literature_ref,
        supersedes_finding_ref=body.supersedes_finding_ref,
    )
    (row,) = present_findings(session, [finding], body.subject_ref)
    return StructureEvidenceFindingRead.model_validate(row)


@router.get(
    "/structure-evidence-findings",
    response_model=StructureEvidenceFindingPageRead,
)
def list_structure_evidence_findings(
    subject_ref: str = Query(..., min_length=1, max_length=64),
    scope: StructureFindingScope | None = Query(default=None),
    pagination: PaginationParams = Depends(),
    session: Session = Depends(get_db),
    _actor: AppUser = Depends(require_curator_or_admin),
) -> StructureEvidenceFindingPageRead:
    """Curator/admin: every finding about one subject, oldest first, with whether each is still in force."""
    _scope, rows = list_findings_for_subject(
        session, subject_ref=subject_ref, scope=scope, offset=pagination.skip, limit=pagination.limit
    )
    return StructureEvidenceFindingPageRead(
        subject_ref=subject_ref,
        findings=[StructureEvidenceFindingRead.model_validate(r) for r in rows],
        offset=pagination.skip,
        limit=pagination.limit,
    )


def _actor(session: Session, user_id: int | None) -> CuratorSummary | None:
    user = session.get(AppUser, user_id) if user_id is not None else None
    if user is None:
        return None
    return CuratorSummary(
        username=user.username, full_name=user.full_name, orcid=user.orcid, affiliation=user.affiliation
    )


def _name_read(session: Session, row, species) -> SpeciesNameRead:
    return SpeciesNameRead(
        name_ref=row.public_ref,
        species_ref=species.public_ref,
        name=row.name,
        kind=row.kind,
        source_kind=row.source_kind,
        created_at=row.created_at,
        created_by=_actor(session, row.created_by_user_id),
        retired_at=row.retired_at,
        retired_by=_actor(session, row.retired_by_user_id),
    )


@router.post(
    "/species-names",
    response_model=SpeciesNameRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def create_species_name(
    body: SpeciesNameCreate,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> SpeciesNameRead:
    """Give a species a searchable name. The caller is recorded as the author."""
    try:
        row, species = add_species_name(
            session, actor=actor, species_ref=body.species_ref, name=body.name, kind=body.kind
        )
    except SpeciesNameDuplicate as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _name_read(session, row, species)


@router.post(
    "/species-names/{name_ref}/retire",
    response_model=SpeciesNameRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def retire_species_name_route(
    name_ref: str,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> SpeciesNameRead:
    """Retire a name so it is no longer searched. Retiring a retired name changes nothing."""
    row, species = retire_species_name(session, actor=actor, name_ref=name_ref)
    return _name_read(session, row, species)
