"""Scientific artifact metadata search and gated byte download.

Search is metadata-only. A separate content-addressed download route
serves stored bytes to any authenticated caller and re-verifies the
persisted digest and size before returning content.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from mimetypes import guess_type
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_curator_or_admin
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS
from app.api.routes.scientific._response import (
    ARTIFACT_RECORD_SECTIONS,
    SEARCH_SCOPE,
    omit_unrequested_sections,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import (
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    ArtifactStorageEncoding,
    CalculationType,
    RecordReviewStatus,
)
from app.schemas.reads.scientific_artifact_integrity import (
    ScientificArtifactIntegrityHistoryResponse,
    ScientificArtifactIntegrityResponse,
)
from app.schemas.reads.scientific_artifact_search import (
    ScientificArtifactSearchRequest,
    ScientificArtifactSearchResponse,
)
from app.services.artifact_integrity import (
    record_from_error,
    record_integrity_observation,
)
from app.services.artifact_storage import (
    ArtifactIntegrityError,
    ArtifactStorageUnavailable,
    load_artifact_bytes,
)
from app.services.scientific_read.artifact_download import (
    recorded_masking,
    resolve_downloadable_artifact_by_sha256,
)
from app.services.scientific_read.artifact_integrity_reads import (
    artifact_integrity_history,
    search_artifact_integrity,
)
from app.services.scientific_read.artifacts_search import search_artifacts
from app.services.scientific_read.internal_ids import (
    apply_internal_ids_visibility,
)
from app.services.scientific_read.profile import current_read_profile

router = APIRouter(route_class=ServerFaultRoute, prefix="/artifacts")
#: No call sites at present. Exceptions raised by the download route are
#: logged by the handlers in ``app.api.errors``, so one event has one
#: journal entry; this logger is for anything that is not such an exception.
logger = logging.getLogger(__name__)

# Query-string keys allowed alongside POST. None in v0 — POST search
# requires every filter/include/pagination knob to live in the JSON body
# (same convention as the other scientific search endpoints).
# The router-level ``?profile=`` dependency puts these two keys on every
# scientific operation, POSTs included, so they must be allowed through the
# "search fields belong in the body" guard. Everything else is still
# rejected rather than silently ignored.
_POST_ALLOWED_QS_KEYS: set[str] = set(PROFILE_QUERY_KEYS)


@router.get("/search", response_model=ScientificArtifactSearchResponse)
def artifacts_search_get(
    session: Session = Depends(get_db),
    # artifact filters
    artifact_kind: ArtifactKind | None = Query(None),
    filename: str | None = Query(None),
    filename_contains: str | None = Query(None),
    sha256: str | None = Query(None),
    has_sha256: bool | None = Query(None),
    has_bytes: bool | None = Query(None),
    bytes_min: int | None = Query(None, ge=0),
    bytes_max: int | None = Query(None, ge=0),
    # calculation filters
    calculation_ref: str | None = Query(None),
    calculation_type: CalculationType | None = Query(None),
    method: str | None = Query(None),
    basis: str | None = Query(None),
    software: str | None = Query(None),
    software_version: str | None = Query(None),
    workflow_tool: str | None = Query(None),
    workflow_tool_version: str | None = Query(None),
    # owner filters
    species_entry_ref: str | None = Query(None),
    transition_state_entry_ref: str | None = Query(None),
    conformer_observation_ref: str | None = Query(None),
    # time filters
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    # review/trust filters
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    # sort / include / pagination
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
) -> ScientificArtifactSearchResponse:
    """Standalone artifact-metadata search.

    At least one meaningful filter is required (422 ``missing_filter``
    otherwise). Filters AND-combine. Sort vocabulary is v0-frozen —
    supplying ``sort=`` yields 422 ``client_sort_not_supported``.

    Returns artifact metadata only; never bodies, never download URLs.
    """
    request = caller_input(
        ScientificArtifactSearchRequest,
        artifact_kind=artifact_kind,
        filename=filename,
        filename_contains=filename_contains,
        sha256=sha256,
        has_sha256=has_sha256,
        has_bytes=has_bytes,
        bytes_min=bytes_min,
        bytes_max=bytes_max,
        calculation_ref=calculation_ref,
        calculation_type=calculation_type,
        method=method,
        basis=basis,
        software=software,
        software_version=software_version,
        workflow_tool=workflow_tool,
        workflow_tool_version=workflow_tool_version,
        species_entry_ref=species_entry_ref,
        transition_state_entry_ref=transition_state_entry_ref,
        conformer_observation_ref=conformer_observation_ref,
        created_after=created_after,
        created_before=created_before,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    payload = search_artifacts(session, request)
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=ARTIFACT_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.post("/search", response_model=ScientificArtifactSearchResponse)
def artifacts_search_post(
    request: Request,
    body: ScientificArtifactSearchRequest,
    session: Session = Depends(get_db),
) -> ScientificArtifactSearchResponse:
    """JSON-body variant for structured artifact search.

    All filters / include / pagination knobs live in the body. Any
    query-string keys are rejected with 422
    ``post_search_fields_must_be_in_body`` (same convention as the
    other scientific search endpoints). ``sort`` in the body is rejected
    by the service layer.
    """
    forbidden = set(request.query_params.keys()) - _POST_ALLOWED_QS_KEYS
    if forbidden:
        raise HTTPException(
            status_code=422,
            detail=(
                "post_search_fields_must_be_in_body: query-string keys "
                f"{sorted(forbidden)!r} are not accepted on POST; supply "
                "all search fields in the JSON body."
            ),
        )
    payload = search_artifacts(session, body)
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=ARTIFACT_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.get("/integrity", response_model=ScientificArtifactIntegrityResponse)
def artifact_integrity_search(
    _user: AppUser = Depends(require_curator_or_admin),
    session: Session = Depends(get_db),
    sha256: str | None = Query(None, pattern=r"^[0-9a-f]{64}$"),
    calculation_ref: str | None = Query(None),
    only_currently_broken: bool = Query(False),
    sort: str | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
) -> ScientificArtifactIntegrityResponse:
    """What TCKDB has observed about custody of its own stored objects.

    ``hard_fail_reason`` already tells a client that a calculation's
    evidence cannot be produced. This is where a curator finds out
    *what happened* -- expected against observed digest and size, the
    store's own metadata at the moment of detection, which read found it,
    when it started and whether it has recurred.

    One record per digest, not one per observation: repeat detections are
    appended forever by design (persistence is evidence), so a raw listing
    would bury one incident under its own retries. The full sequence is at
    ``/{sha256}/integrity``.

    Curator or admin only. The rows carry verifier prose and the object
    store's own ``ETag`` and paths, which is operational detail about a
    deployment rather than science about a record -- the same reasoning
    that gates raw artifact bytes.
    """
    # No ``except ValueError -> HTTPException(422)`` here, deliberately.
    # The service raises the same coded refusals every other scientific read
    # raises (``client_sort_not_supported``, ``offset_too_large``), and the
    # ValueError handler in app.api.errors answers 422 with the code and its
    # context. Wrapping them re-answered 422 with ``code="http_422"``: the
    # same refusal, named on ``/search`` and anonymous here.
    payload = search_artifact_integrity(
        session,
        sha256=sha256,
        calculation_ref=calculation_ref,
        only_currently_broken=only_currently_broken,
        sort=sort,
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    return apply_internal_ids_visibility(payload)


@router.get(
    "/{sha256}/integrity",
    response_model=ScientificArtifactIntegrityHistoryResponse,
)
def artifact_integrity_detail(
    sha256: str = Path(pattern=r"^[0-9a-f]{64}$"),
    _user: AppUser = Depends(require_curator_or_admin),
    session: Session = Depends(get_db),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
) -> ScientificArtifactIntegrityHistoryResponse:
    """Every observation recorded for one object, oldest first.

    Not flattened to current state. A break followed by a ``verified``
    observation followed by another break is a claim about the storage
    layer that no summary can express, and it is the claim an operator
    deciding whether to trust a bucket needs. The summary block carries
    the current verdict so a caller that only wants that does not have to
    reconstruct it.

    An unknown or never-observed digest returns an empty history rather
    than a 404: "nothing has ever been recorded about this object" is a
    true and useful answer, and it is emphatically *not* a verification
    claim -- an artifact nobody has read has been checked by nothing.
    """
    return apply_internal_ids_visibility(
        artifact_integrity_history(
            session, sha256=sha256, offset=offset, limit=limit, cursor=cursor
        )
    )


_UNSAFE_HEADER_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def content_disposition_for(filename: str) -> str:
    """The complete ``Content-Disposition`` value for one stored file.

    Returns the whole header rather than its pieces, so the composition
    of the ASCII and encoded filename forms is testable here.

    RFC 6266 wants both: ``filename=`` for clients that only parse the
    original form, and ``filename*=`` carrying the real, possibly
    non-ASCII name. Serving only the second is what made curl save every
    artifact as ``download``.

    The ASCII half is built by REPLACEMENT, never by escaping. A filename
    is stored data that reaches this function unvalidated, and a header
    value is a line in the response: a quote would end the parameter
    early, and a CR or LF would split the header or inject another one.
    Collapsing everything outside ``[A-Za-z0-9._-]`` to ``_`` makes that
    structurally impossible rather than correctly escaped, and costs only
    fidelity in the fallback -- the exact name still travels intact in
    ``filename*``.

    An empty result (a name that was entirely unsafe characters) falls
    back to ``download``, because a header with ``filename=""`` is worse
    than one naming nothing useful.
    """
    safe = _UNSAFE_HEADER_CHARS.sub("_", filename).strip("._") or "download"
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{safe}\"; filename*=UTF-8''{encoded}"


@router.get(
    "/{sha256}/download",
    summary="Download Artifact",
    response_class=Response,
    responses={
        200: {
            "content": {"application/octet-stream": {}},
            "headers": {
                "X-TCKDB-Artifact-SHA256": {
                    "description": "SHA-256 of the stored bytes: the record identity and the digest in the URL.",
                    "schema": {"type": "string"},
                },
                "X-TCKDB-Served-SHA256": {
                    "description": "SHA-256 of the bytes in this response body; the same digest, and `ETag` carries it.",
                    "schema": {"type": "string"},
                },
                "X-TCKDB-Original-SHA256": {
                    "description": (
                        "`none`, or the SHA-256 of each file as uploaded that masking changed into these bytes, "
                        "comma-separated."
                    ),
                    "schema": {"type": "string"},
                },
                "X-TCKDB-Masking": {
                    "description": (
                        "`none`, or `<rule>; version=<n>` recorded when the file was uploaded and values were "
                        "replaced with a fixed placeholder (a Gaussian output log has its timing values masked)."
                    ),
                    "schema": {"type": "string"},
                },
            },
        },
        401: {"description": "Authentication required."},
        404: {
            "description": "No artifact with this digest is in the archive."
        },
        502: {
            "description": (
                "A recorded break in custody, and retrying will not clear "
                "either: `artifact_integrity_failed` when stored bytes "
                "failed verification, `artifact_object_missing` when the "
                "store answered and the object is not at its key."
            )
        },
        503: {
            "description": (
                "`artifact_storage_unavailable` — the object store did "
                "not answer. Transient; retry."
            )
        },
    },
)
def download_approved_artifact(
    sha256: str = Path(pattern=r"^[0-9a-f]{64}$"),
    user: AppUser = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> Response:
    """Download stored artifact bytes by content digest.

    Unlike the metadata search endpoints, which are part of the public
    read surface, raw-artifact bytes are served only to authenticated
    callers (any valid API key or session): unredacted logs may embed
    producer-side scratch paths, usernames, and cluster hostnames that
    must never reach anonymous clients. This gate is unconditional (no
    opt-out flag) so no deployment can accidentally re-expose the bytes.
    Any authenticated caller may fetch any stored artifact; review status
    and ownership do not narrow the result. Anonymous callers get 401.

    The digest is re-verified against the stored bytes below, on every
    request, because integrity is a claim about the store, not about who
    is asking.

    The body is the stored bytes, unchanged. A Gaussian output log had its
    timing values replaced with a fixed placeholder when it was uploaded, so
    the stored file is the masked one. ``X-TCKDB-Artifact-SHA256``,
    ``X-TCKDB-Served-SHA256`` and ``ETag`` are the digest of the body.
    ``X-TCKDB-Original-SHA256`` lists the digest of each file as uploaded and
    ``X-TCKDB-Masking`` names the rule, both ``none`` when nothing was masked.
    Both cover every row that points at this object, whoever uploaded it, as
    the bytes themselves are served to any authenticated caller.

    When that verification fails, this route does more than answer: it
    writes an ``artifact_integrity_event``, which hard-fails the owning
    calculation at read time for every subsequent reader. A 502 here is
    therefore not a private incident between one caller and the store —
    it is a recorded break in TCKDB's custody of the evidence.

    An unknown digest is 404.
    """

    artifact = resolve_downloadable_artifact_by_sha256(session, sha256, user)
    if artifact is None:
        # Authentication is the whole gate, so "not found" means there is no
        # such digest and a signed-in caller can take it literally.
        raise HTTPException(status_code=404, detail="No artifact with this digest is in the archive.")

    # A kinetics file is stored as uploaded and has no integrity-event row to point at.
    calculation_artifact = artifact if isinstance(artifact, CalculationArtifact) else None
    try:
        content = load_artifact_bytes(
            sha256,
            encoding=(
                artifact.storage_encoding
                if calculation_artifact is not None
                else ArtifactStorageEncoding.identity
            ),
            expected_bytes=artifact.bytes,
        )
    # Both are caught for their side effect and then **re-raised typed**, so
    # the handlers in app.api.errors still mint the code and still log with
    # the request's method and path. Raising a bare ``HTTPException`` would
    # make this route answer ``code="http_502"`` where the upload path answers
    # ``artifact_integrity_failed`` for the identical condition — one break,
    # two contracts, decided by which route noticed it. A caught exception
    # that must keep its meaning has to leave the handler as itself.
    except ArtifactIntegrityError as exc:
        # A log is not a record. This reader gets a 502 either way; the
        # row is what makes the break visible to the *next* reader, and
        # to the trust evaluator, without anyone having to grep. Written
        # in its own transaction and best-effort, so it cannot turn a
        # 502 into a 500. Recorded *before* the re-raise:
        # nothing after this line can skip it.
        record_from_error(
            exc,
            detected_during=ArtifactIntegrityDetectionContext.download,
            artifact=calculation_artifact,
            detected_by=user.id,
        )
        raise
    except ArtifactStorageUnavailable as exc:
        # An unreachable store says nothing about the object and must not
        # be recorded as a custody break — but a store that answered and
        # said the object is *not there*, for a digest a row still
        # references, has told us something durable.
        #
        # The same discriminator decides the answer: the handler in
        # app.api.errors reads ``exc.missing`` and mints
        # ``artifact_object_missing`` (502) instead of
        # ``artifact_storage_unavailable`` (503), because the two need
        # opposite retry advice. Recorded here, before the re-raise, which
        # is what makes the response's "this has been recorded" true.
        if getattr(exc, "missing", False):
            record_integrity_observation(
                sha256=sha256,
                finding=ArtifactIntegrityFinding.object_missing,
                detected_during=ArtifactIntegrityDetectionContext.download,
                expected_bytes=artifact.bytes,
                artifact_id=calculation_artifact.id if calculation_artifact is not None else None,
                artifact_recorded_at=calculation_artifact.created_at if calculation_artifact is not None else None,
                detected_by=user.id,
                detail=str(exc),
            )
        raise

    media_type = guess_type(artifact.filename)[0] or "application/octet-stream"
    content_disposition = content_disposition_for(artifact.filename)
    masking = recorded_masking(session, sha256)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            # Authenticated, potentially PII-bearing bytes: forbid shared
            # caches from retaining them. ``public`` would let a CDN serve
            # one user's raw log to a later anonymous request for the same
            # URL, defeating the auth gate.
            "Cache-Control": "private, no-store",
            # BOTH forms, per RFC 6266. `filename*` alone was a real
            # defect: curl's -J reads only the plain `filename=` parameter
            # and ignores the RFC 5987 extended form entirely, so with no
            # plain form it fell back to the URL's last segment and saved
            # every artifact as a file literally called "download".
            # (wget's --content-disposition does understand `filename*`,
            # so the two clients disagreed -- which is what made it look
            # like a curl quirk rather than a missing half of the header.)
            "Content-Disposition": content_disposition,
            "ETag": f'"{sha256}"',
            "X-TCKDB-Artifact-SHA256": sha256,
            "X-TCKDB-Served-SHA256": sha256,
            "X-TCKDB-Original-SHA256": ",".join(masking.originals) or "none",
            "X-TCKDB-Masking": ", ".join(masking.rules) or "none",
            "X-Content-Type-Options": "nosniff",
            # Raw bytes carry no JSON envelope, so the resolved read
            # profile is echoed as a header rather than being silently
            # dropped on the one scientific endpoint that returns binary.
            "X-TCKDB-Read-Profile": current_read_profile().profile.value,
        },
    )
