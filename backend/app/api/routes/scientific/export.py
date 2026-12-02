"""Bulk-export endpoints.

Four curator-gated, streaming exports over the scientific surface. None of them picks a record: the many-record
formats export every qualifying record, and CHEMKIN (one record per species/reaction) takes the records the request
names or refuses (``export_selection_ambiguous``).

* ``GET  /scientific/export/ndjson``  — a selected TCKDB scientific
  projection, streamed one record per line via a server-side generator
  (never materializes the whole mechanism). It is not a backup or a
  re-ingestible lossless archive; its manifest states the omissions.
* ``POST /scientific/export/chemkin`` — a zip of ``chem.inp`` / ``therm.dat``
  / ``tran.dat`` + ``manifest.json``, ready for Cantera/CHEMKIN. POST
  because it carries options (units, transport, naming policy).
* ``GET  /scientific/export/ml/species.ndjson`` — ML dataset, one record
  per ``(species_entry, geometry)``: identity, Cartesian coordinates,
  LOT-labelled electronic energies, every frequency result and (optionally)
  every Hessian keyed by calculation and level, and every thermo summary.
* ``GET  /scientific/export/ml/reactions.ndjson`` — ML dataset, one record
  per ``reaction_entry``, RDB7-compatible in spirit: reactant/product
  SMILES, Arrhenius kinetics, every transition-state entry with its energy
  and geometry per level, and one electronic forward barrier per entry and
  level.

All are above the normal read cap, so they are gated on the curator/admin
role. Thin handlers over
``app.services.scientific_read.{export,chemkin_serialize,ml_dataset}``.
"""

from __future__ import annotations

import io
import json
import zipfile

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_curator_or_admin
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.app_user import AppUser
from app.db.models.common import RecordReviewStatus
from app.schemas.reads.removed_parameters import RemovedParameters
from app.services.scientific_read import ref_guard
from app.services.scientific_read.chemkin_serialize import (
    ChemkinOptions,
    refuse_export_without_reaction_line,
    serialize_chemkin,
)
from app.services.scientific_read.export import (
    SeedSelection,
    build_export_record_set,
    iter_export_ndjson,
    resolve_single_records,
)
from app.services.scientific_read.ml_dataset import (
    MLFilters,
    iter_ml_reactions_ndjson,
    iter_ml_species_ndjson,
)

router = APIRouter(route_class=ServerFaultRoute, prefix="/export")

#: An export never picks a record. ``collapse`` / ``selection_policy`` asked it to; both are refused by name.
_NO_PICKING = RemovedParameters(
    select_endpoint=None,
    pointer=(
        "An export contains every qualifying record. For a one-record-per-subject format (CHEMKIN), name the records "
        "in thermo_refs / transport_refs / kinetics_refs, typically taken from the select endpoints."
    ),
)


@router.get("/ndjson")
def export_ndjson(
    http_request: Request,
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
    reaction_ref: list[str] | None = Query(
        None, description="reaction_entry or chem_reaction public refs"
    ),
    species_ref: list[str] | None = Query(
        None, description="species_entry public refs (species-only export)"
    ),
    reaction_family: str | None = Query(None),
    all: bool = Query(False, description="export all reactions (capped, logged)"),
    min_review_status: RecordReviewStatus | None = Query(
        RecordReviewStatus.approved
    ),
) -> StreamingResponse:
    """Stream a selected scientific NDJSON projection for the seed.

    Every qualifying thermo, transport and kinetics record of each species and
    reaction is exported, in display order; nothing is picked. ``collapse`` and
    ``selection_policy`` are refused (422).

    Emits a header ``manifest`` line, then one ``species`` / ``reaction``
    line per record (computed lazily), then a trailing ``export_summary``
    line with the gap list. The manifest explicitly marks the format as
    non-lossless and non-reingestible. Curator/admin only.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the export cap.
    """
    _NO_PICKING.check(http_request.query_params.keys())
    seed = SeedSelection(
        reaction_refs=reaction_ref,
        species_refs=species_ref,
        reaction_family=reaction_family,
        all_reactions=all,
    )

    # Resolve the seed eagerly so an empty/unresolvable seed raises 422
    # *before* the streaming response starts (a ValueError surfaced from
    # inside the generator would arrive after the headers were sent).
    line_iter = iter_export_ndjson(
        session,
        seed=seed,
        min_review_status=min_review_status,
    )
    return StreamingResponse(line_iter, media_type="application/x-ndjson")


#: Reaction lines written to ``chem.inp``, and reactions left out because their rate states no one-way direction.
REACTION_LINES_HEADER = "X-TCKDB-Reaction-Lines"
DIRECTION_GAPS_HEADER = "X-TCKDB-Direction-Gaps"

#: The OpenAPI declaration of the two count headers of a CHEMKIN export.
CHEMKIN_EXPORT_HEADERS = {
    REACTION_LINES_HEADER: {
        "description": (
            "Reaction lines written to chem.inp, the same number as counts.reaction_lines in manifest.json. "
            "A multi-term record writes one line per term."
        ),
        "schema": {"type": "integer"},
    },
    DIRECTION_GAPS_HEADER: {
        "description": (
            "Kinetics records written as no line because they state no forward or reverse direction, the same number "
            "as counts.gaps_by_kind.kinetics_direction in manifest.json."
        ),
        "schema": {"type": "integer"},
    },
}


class _SeedBody(BaseModel):
    reaction_refs: list[str] | None = None
    species_refs: list[str] | None = None
    reaction_family: str | None = None
    all_reactions: bool = False


class ChemkinExportRequest(BaseModel):
    """POST body for the CHEMKIN export."""

    seed: _SeedBody
    min_review_status: RecordReviewStatus | None = RecordReviewStatus.approved
    #: CHEMKIN holds one thermo / transport / kinetics record per species or reaction and the exporter never picks.
    #: A species or reaction with several candidates needs the record named here (refs typically come from the
    #: select endpoints); otherwise the export is refused with ``export_selection_ambiguous``.
    thermo_refs: list[str] = Field(default_factory=list)
    transport_refs: list[str] = Field(default_factory=list)
    kinetics_refs: list[str] = Field(default_factory=list)
    energy_units: str = Field(
        "cal/mol",
        description="REACTIONS energy unit: cal/mol|kcal/mol|j/mol|kj/mol|k",
    )
    include_transport: bool = True
    naming_policy: str = Field("formula", description="formula | public_ref")

    @model_validator(mode="before")
    @classmethod
    def _refuse_picking_parameters(cls, data):
        return _NO_PICKING.guard_body(data)


@router.post("/chemkin", responses={200: {"headers": CHEMKIN_EXPORT_HEADERS}})
def export_chemkin(
    body: ChemkinExportRequest,
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
) -> StreamingResponse:
    """Export a CHEMKIN mechanism zip (chem.inp, therm.dat, optional tran.dat, and a manifest).

    ``tran.dat`` is written only when at least one transport line can be
    written; otherwise ``manifest.json`` says so under ``transport_file`` with a
    ``reason_code``.

    CHEMKIN holds exactly one thermo, transport and kinetics record per
    species or reaction, and the exporter never picks one. Where a species or
    reaction has more than one candidate, name the record in ``thermo_refs`` /
    ``transport_refs`` / ``kinetics_refs``; otherwise the request is refused
    with 422 ``export_selection_ambiguous``, which lists every ambiguous
    species/reaction with its candidate refs. Curator/admin only.

    A reaction line is a rate in one direction. A kinetics record that states
    no direction, or ``net``, is written as no line and listed as a
    ``kinetics_direction`` gap; ``manifest.json`` counts the lines written
    (``counts.reaction_lines``) and the gaps by kind, and the response headers
    ``X-TCKDB-Reaction-Lines`` and ``X-TCKDB-Direction-Gaps`` repeat the two
    counts. When no kinetics record in the export states a direction the
    request is refused with 422 ``export_no_reaction_direction``.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the export cap.
    """
    seed = SeedSelection(
        reaction_refs=body.seed.reaction_refs,
        species_refs=body.seed.species_refs,
        reaction_family=body.seed.reaction_family,
        all_reactions=body.seed.all_reactions,
    )
    record_set = build_export_record_set(
        session,
        seed=seed,
        min_review_status=body.min_review_status,
    )
    resolve_single_records(
        record_set,
        thermo_refs=body.thermo_refs,
        transport_refs=body.transport_refs,
        kinetics_refs=body.kinetics_refs,
        include_transport=body.include_transport,
    )
    options = caller_input(
        ChemkinOptions,
        energy_units=body.energy_units,
        include_transport=body.include_transport,
        naming_policy=body.naming_policy,
    )
    result = serialize_chemkin(record_set, options=options)
    refuse_export_without_reaction_line(result)

    manifest = record_set.manifest()
    manifest["gaps"] = [g.to_dict() for g in result.gaps]
    manifest["counts"].update(result.counts())
    manifest["transport_file"] = result.transport
    # ``record_set.manifest()`` already carries the resolved read-profile echo,
    # so the zipped manifest.json states its contract exactly like every other
    # TCKDB manifest and response.

    # Curated guard. The sources are filtered where the record set is
    # built (a hidden record is never a linearity witness); these two calls are
    # the net under that. The manifest goes through the document withhold, and
    # the generated text is refused outright if it names a hidden record, since
    # text has nothing to blank. ``record_set.read_profile`` was captured at
    # build time. Both do nothing under the exploratory profile.
    profile = record_set.read_profile
    if profile is not None:
        withheld = ref_guard.withhold_in_document(session, [manifest], profile=profile, mode="null").facts
        assert withheld is not None
        manifest = withheld[0]
        ref_guard.refuse_hidden_refs_in_text(session, result.files, profile=profile)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, content in result.files.items():
            zf.writestr(filename, content)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    buffer.seek(0)

    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="application/zip",
        headers={
            "Content-Disposition": "attachment; filename=tckdb_chemkin_export.zip",
            REACTION_LINES_HEADER: str(result.reaction_lines),
            DIRECTION_GAPS_HEADER: str(result.direction_gaps),
        },
    )


# ---------------------------------------------------------------------------
# ML-dataset exports (the "living RDB7" surface)
# ---------------------------------------------------------------------------


@router.get("/ml/species.ndjson")
def export_ml_species(
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
    species_ref: list[str] | None = Query(
        None, description="species_entry public refs to export"
    ),
    all: bool = Query(
        False, description="export all species entries (capped, curator-gated)"
    ),
    min_review_status: RecordReviewStatus | None = Query(
        RecordReviewStatus.approved,
        description="identity trust floor; species_entry below it are skipped",
    ),
    lot_ref: str | None = Query(
        None,
        description="restrict energies to one level_of_theory public ref",
    ),
    element: list[str] | None = Query(
        None,
        description="element allow-list; only geometries whose atoms are a "
        "subset are emitted (e.g. element=C&element=H&element=O)",
    ),
    include_hessian: bool = Query(
        False, description="include the Cartesian Hessian block when present"
    ),
    limit: int | None = Query(None, ge=1),
    offset: int = Query(0, ge=0),
) -> StreamingResponse:
    """Stream a species/conformer-centric ML dataset as NDJSON (JSONL).

    One record per ``(species_entry, geometry)`` carrying species identity,
    Cartesian geometry, LOT-labelled electronic energies, ``frequency_results``
    and ``hessians`` (lists: one per calculation, each naming its level), and
    ``thermos`` (a list). Nothing is picked among them. Curator/admin only.

    ``min_review_status`` defaults to ``approved``; on a pre-curation
    corpus (nothing approved yet) that exports zero records — pass
    ``min_review_status=not_reviewed`` (the lowest rank) to export
    uncurated data. ``under_review`` is *not* low enough: a deposited record sits at
    ``not_reviewed`` until a curator picks it up, so ``under_review`` selects only records someone
    is genuinely working on.

    :raises ValueError: 422 for an empty/unresolvable seed, an unknown
        ``lot_ref``, or an ``all`` request over the export cap.
    """
    filters = caller_input(
        MLFilters,
        min_review_status=min_review_status,
        lot_ref=lot_ref,
        elements=(
            frozenset(e.strip() for e in element if e.strip()) if element else None
        ),
        include_hessian=include_hessian,
        limit=limit,
        offset=offset,
    )
    # Resolve the seed eagerly so a bad request 422s before the stream starts.
    line_iter = iter_ml_species_ndjson(
        session,
        species_refs=species_ref,
        all_species=all,
        filters=filters,
    )
    return StreamingResponse(line_iter, media_type="application/x-ndjson")


@router.get("/ml/reactions.ndjson")
def export_ml_reactions(
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
    reaction_ref: list[str] | None = Query(
        None, description="reaction_entry or chem_reaction public refs"
    ),
    reaction_family: str | None = Query(None),
    all: bool = Query(
        False, description="export all reactions (capped, curator-gated)"
    ),
    min_review_status: RecordReviewStatus | None = Query(
        RecordReviewStatus.approved,
        description="identity trust floor; reaction_entry below it are skipped",
    ),
    limit: int | None = Query(None, ge=1),
    offset: int = Query(0, ge=0),
) -> StreamingResponse:
    """Stream a reaction-centric, RDB7-compatible ML dataset as NDJSON.

    One record per ``reaction_entry`` carrying reactant/product SMILES,
    Arrhenius kinetics with LOT labels, every transition-state entry
    (``transition_states``: energy and geometry per calculation and level), one
    electronic forward barrier per entry and per level at which the TS and all
    reactants have an energy (``barriers``; ``barriers_unavailable`` names each
    entry with none, with the reason), and a reaction enthalpy. No transition
    state, level or frequency result is chosen, and absolute energies at
    different levels are never compared. The RDB7
    column mapping is documented on
    ``app.services.scientific_read.ml_dataset.MLReactionRecord``.
    Curator/admin only.

    ``min_review_status`` defaults to ``approved``; on a pre-curation
    corpus (nothing approved yet) that exports zero records — pass
    ``min_review_status=not_reviewed`` (the lowest rank) to export
    uncurated data. ``under_review`` is *not* low enough: a deposited record sits at
    ``not_reviewed`` until a curator picks it up, so ``under_review`` selects only records someone
    is genuinely working on.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the export cap.
    """
    filters = caller_input(
        MLFilters,
        min_review_status=min_review_status,
        limit=limit,
        offset=offset,
    )
    line_iter = iter_ml_reactions_ndjson(
        session,
        reaction_refs=reaction_ref,
        reaction_family=reaction_family,
        all_reactions=all,
        filters=filters,
    )
    return StreamingResponse(line_iter, media_type="application/x-ndjson")


__all__ = ["router"]
