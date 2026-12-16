"""Bulk-export endpoints.

Five curator-gated, streaming exports over the scientific surface. None of them picks a record on its own: the
many-record formats export every qualifying record, and the mechanism formats (CHEMKIN and Cantera YAML, one record per
species/reaction) take the records the request names or refuse (``export_selection_ambiguous``). A mechanism request may
also name a stored ordering (``ordering``), which orders the thermo of a species that has several candidates; kinetics
and transport are only ever named.

* ``GET  /scientific/export/ndjson``  — a selected TCKDB scientific
  projection, streamed one record per line via a server-side generator
  (never materializes the whole mechanism). It is not a backup or a
  re-ingestible lossless archive; its manifest states the omissions.
* ``POST /scientific/export/chemkin`` — a zip of ``chem.inp`` / ``therm.dat``
  / ``tran.dat`` + ``manifest.json``, ready for Cantera/CHEMKIN. POST
  because it carries options (units, transport, naming policy).
* ``POST /scientific/export/cantera`` — a zip of ``mechanism.yaml`` +
  ``manifest.json``: the same request, selection, refusals and manifest as
  the CHEMKIN export, written as a native Cantera YAML input file.
* ``GET  /scientific/export/ml/species.ndjson`` — ML dataset, one record
  per ``(species_entry, geometry)``: identity, Cartesian coordinates,
  LOT-labelled electronic energies, every frequency result and (optionally)
  every Hessian keyed by calculation and level, and every thermo summary.
* ``GET  /scientific/export/ml/reactions.ndjson`` — ML dataset, one record
  per ``reaction_entry``, RDB7-compatible in spirit: reactant/product
  SMILES, Arrhenius kinetics, every transition-state entry with its energy
  and geometry per level, and one electronic forward barrier per entry and
  level.

A reference-tier record (values not backed by calculations with output files) is never exported by default: every
export leaves them out and counts them under ``reference_tier``. Only a CHEMKIN or Cantera export can include one, and
only one it is told to by name.

All are above the normal read cap, so they are gated on the curator/admin
role. Thin handlers over
``app.services.scientific_read.{export,chemkin_serialize,cantera_serialize,ml_dataset}``.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from tckdb_schemas.coded_error import CodedValidationError

from app.api.deps import get_db, require_curator_or_admin
from app.api.error_contract import CodedValueError
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.app_user import AppUser
from app.db.models.common import EnthalpyReferenceKind, RecordReviewStatus, SubmissionRecordType, ThermoTargetKind
from app.db.models.record_review import RecordReview
from app.db.models.thermo import Thermo
from app.schemas.reads.removed_parameters import RemovedParameters
from app.services.scientific_read import ref_guard
from app.services.scientific_read.cantera_serialize import (
    CanteraOptions,
    serialize_cantera,
    thermo_cantera_incompatibilities,
)
from app.services.scientific_read.chemkin_serialize import (
    ChemkinOptions,
    chemkin_thermo_incompatibilities,
    refuse_export_without_reaction_line,
    serialize_chemkin,
)
from app.services.scientific_read.export import (
    ExportRecordSet,
    SeedSelection,
    SelectedThermo,
    build_export_record_set,
    iter_export_ndjson,
    mark_reference_records,
    named_reference_records,
    reference_record_entries,
    resolve_single_records,
)
from app.services.scientific_read.export_thermo_ordering import decide_unnamed_thermo
from app.services.scientific_read.mechanism_plan import (
    MechanismExport,
    canonical_energy_unit,
    leave_out_thermo_outside_mechanism,
    refuse_export_without_species,
)
from app.services.scientific_read.ml_dataset import (
    MLFilters,
    iter_ml_reactions_ndjson,
    iter_ml_species_ndjson,
)
from app.services.scientific_read.profile import current_read_profile
from app.services.scientific_read.reference_tier import INCLUDE_WITH, count_statuses, scientific_basis_clause
from app.services.selection_orderings import ordering_row, spec_of

router = APIRouter(route_class=ServerFaultRoute, prefix="/export")

CODE_EXPORT_REF_REFERENCE_TIER = "export_ref_reference_tier"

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


#: Reaction lines written to the mechanism, and reactions left out because their rate states no one-way direction.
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


#: The OpenAPI declaration of the two count headers of a Cantera export.
CANTERA_EXPORT_HEADERS = {
    REACTION_LINES_HEADER: {
        "description": (
            "Reaction entries written to mechanism.yaml, the same number as counts.reaction_lines in manifest.json. "
            "A multi-term record writes one entry per term."
        ),
        "schema": {"type": "integer"},
    },
    DIRECTION_GAPS_HEADER: {
        "description": (
            "Kinetics records written as no entry because they state no forward or reverse direction, the same "
            "number as counts.gaps_by_kind.kinetics_direction in manifest.json."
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
    #: CHEMKIN holds one thermo / transport / kinetics record per species or reaction and the exporter never picks on
    #: its own. A species or reaction with several candidates needs the record named here (refs typically come from the
    #: select endpoints); otherwise the export is refused with ``export_selection_ambiguous``. Thermo alone may
    #: instead be ordered by a stored ordering the request names in ``ordering``.
    thermo_refs: list[str] = Field(default_factory=list)
    transport_refs: list[str] = Field(default_factory=list)
    kinetics_refs: list[str] = Field(default_factory=list)
    ordering: str | None = Field(
        None,
        max_length=64,
        description=(
            "Public ref (ord_...) of a stored ordering, from GET /scientific/selection-orderings. Optional and "
            "thermo only: a species whose thermo has several candidates and none named in thermo_refs takes the one "
            "this ordering ranks first, and is refused if the first tier is a tie. The candidates ranked are the "
            "ones the format can write, after the select endpoint's record-level eligibility exclusions (a "
            "hard-failed evidence evaluation, a confirmed finding about a source calculation), ordered with the "
            "select endpoint's ordering kernel; its H298-specific rules are not applied. Absent: the exporter picks "
            "nothing. Kinetics and transport are never ordered."
        ),
    )
    energy_units: str = Field(
        "cal/mol",
        description=(
            "REACTIONS energy unit: cal/mol|kcal/mol|j/mol|kj/mol|k, or the CHEMKIN word for one "
            "(cal/mole, kcal/mole, joules/mole, kjoules/mole, kelvins). Any other value is refused."
        ),
    )
    include_transport: bool = True
    naming_policy: str = Field("formula", description="formula | public_ref")

    @model_validator(mode="before")
    @classmethod
    def _refuse_picking_parameters(cls, data):
        if isinstance(data, dict) and "include_reference" in data:
            raise CodedValidationError(
                "parameter_renamed",
                "include_reference is not a body field: it is the include_reference query parameter every "
                f"scientific operation takes. Send ?{INCLUDE_WITH} with the request.",
                context={"parameter": "include_reference", "replacement": f"?{INCLUDE_WITH}"},
            )
        return _NO_PICKING.guard_body(data)


class CanteraExportRequest(ChemkinExportRequest):
    """POST body for the Cantera YAML export: the CHEMKIN export's body."""

    energy_units: str = Field(
        "cal/mol",
        description=(
            "activation-energy unit of the units block: cal/mol|kcal/mol|j/mol|kj/mol|k, or the CHEMKIN word for "
            "one (cal/mole, kcal/mole, joules/mole, kjoules/mole, kelvins). Any other value is refused."
        ),
    )


def _mechanism_package(
    body: ChemkinExportRequest,
    session: Session,
    *,
    options_type: type,
    serialize: Callable[..., MechanismExport],
    thermo_writable_reasons: Callable[[SelectedThermo], list[str]],
    transport_key: str,
    filename: str,
) -> StreamingResponse:
    """Select the records of a mechanism export, write them with ``serialize`` and zip them with the manifest.

    Everything but the writer is the same for every mechanism format: the seed, the review floor, the named
    records, the refusals, the manifest and the two count headers.
    """
    record_set, result = mechanism_export(
        body,
        session,
        options_type=options_type,
        serialize=serialize,
        thermo_writable_reasons=thermo_writable_reasons,
        include_reference=current_read_profile().include_reference,
    )

    manifest = record_set.manifest()
    manifest["gaps"] = [g.to_dict() for g in result.gaps]
    # The reference-tier records the caller named and the files hold; empty unless one was named with the switch.
    manifest["reference_records"] = reference_record_entries(record_set, result.licenses)
    manifest["counts"].update(result.counts())
    # What the files hold, not every record of the set the files were written from.
    manifest["license_counts"] = result.license_counts
    manifest["license_notices"] = result.license_notices
    manifest["licenses"] = result.licenses
    manifest[transport_key] = result.transport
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
        for member, content in result.files.items():
            zf.writestr(member, content)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    buffer.seek(0)

    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
            REACTION_LINES_HEADER: str(result.reaction_lines),
            DIRECTION_GAPS_HEADER: str(result.direction_gaps),
        },
    )


def mechanism_export(
    body: ChemkinExportRequest,
    session: Session,
    *,
    options_type: type,
    serialize: Callable[..., MechanismExport],
    thermo_writable_reasons: Callable[[SelectedThermo], list[str]] | None = None,
    include_reference: bool = False,
) -> tuple[ExportRecordSet, MechanismExport]:
    """The record set of a mechanism request and the files ``serialize`` writes from it, or the request's refusal.

    A reference-tier record is left out and counted, whatever the request's profile. ``include_reference`` (the
    ``?include_reference`` switch) lets the request include the ones it names in ``*_refs``; without it, naming one is
    refused. The review floor applies to a named record like any other.

    Thermo that is not the equilibrium ensemble with a stated enthalpy reference is left out and listed as a gap
    before the one-record-per-species choice, so that choice is among the records the file can hold.

    A request that names an ``ordering`` has it resolved first, before the record set is built, and without the
    instance-default fallback the selection endpoint applies when it names none. Thermo of a species with several
    candidates, none named in ``thermo_refs``, is then ordered by it; a first-tier tie stays ambiguous.

    :raises NotFoundError: 404 ``handle_not_found`` when ``ordering`` names no stored ordering.
    :raises CodedValueError: 422 ``handle_type_mismatch`` when ``ordering`` is another kind of ref, ``invalid_handle``
        when it is not a ref at all, ``export_energy_unit_unknown``, ``export_ref_reference_tier``,
        ``export_selection_ambiguous``, ``export_ref_unmatched``, ``export_no_reaction_direction``,
        ``export_no_species_entry``, and for CHEMKIN ``export_chemkin_naming_policy_unsupported`` or
        ``export_chemkin_species_name_too_long``.
    """
    canonical_energy_unit(body.energy_units)
    if body.ordering is not None and thermo_writable_reasons is None:
        raise ValueError("an export that names an ordering must say what its format can write (thermo_writable_reasons)")
    ordering = spec_of(ordering_row(session, body.ordering)) if body.ordering is not None else None
    named = named_reference_records(
        session,
        thermo_refs=body.thermo_refs,
        transport_refs=body.transport_refs,
        kinetics_refs=body.kinetics_refs,
        include_transport=body.include_transport,
    )
    if named and not include_reference:
        floor = body.min_review_status
        raise CodedValueError(
            CODE_EXPORT_REF_REFERENCE_TIER,
            f"{len(named.refs)} named record(s) are reference tier: values not backed by calculations with output "
            "files, which an export leaves out. To include them, name them and send the request with "
            f"{INCLUDE_WITH}; the review floor still applies to them, and a reference-tier record is never approved.",
            context={
                "reference_refs": named.refs,
                "include_with": INCLUDE_WITH,
                "min_review_status": floor.value if floor is not None else None,
            },
            message_prefix=False,
        )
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
        admit_reference=named.ids,
    )
    if not body.include_transport:
        record_set.reference_tally.discard_type(SubmissionRecordType.transport)  # the file writes none
    left_out = leave_out_thermo_outside_mechanism(record_set)
    record_set.thermo_ordering = ordering
    resolve_single_records(
        record_set,
        thermo_refs=body.thermo_refs,
        transport_refs=body.transport_refs,
        kinetics_refs=body.kinetics_refs,
        include_transport=body.include_transport,
        left_out_thermo_refs=left_out.thermo_refs,
        reference_subjects=named.subjects,
        thermo_decisions=(
            decide_unnamed_thermo(
                session, record_set, ordering, body.thermo_refs, writable_reasons=thermo_writable_reasons
            )
            if ordering is not None
            else None
        ),
    )
    if named:
        mark_reference_records(session, record_set)
    options = caller_input(
        options_type,
        energy_units=body.energy_units,
        include_transport=body.include_transport,
        naming_policy=body.naming_policy,
    )
    result = serialize(record_set, options=options)
    refuse_export_without_reaction_line(result)

    floor = body.min_review_status
    holdable: dict[bool, set[int]] = {}

    def species_with_holdable_thermo(*, scientific: bool) -> set[int]:
        """Selected species with no thermo in the set that have a record the file could hold, whatever the floor.

        ``scientific`` picks records with a scientific basis; otherwise the reference-tier ones (a missing review row
        included), left at the statuses a count keeps: not the rejected or deprecated ones.
        """
        if scientific not in holdable:
            without = [r.species_entry.id for r in record_set.species_records if not r.thermos]
            basis = scientific_basis_clause(RecordReview)
            kept = count_statuses(include_rejected=False, include_deprecated=False)
            holdable[scientific] = (
                set(
                    session.scalars(
                        select(Thermo.species_entry_id)
                        .outerjoin(
                            RecordReview,
                            (RecordReview.record_type == SubmissionRecordType.thermo) & (RecordReview.record_id == Thermo.id),
                        )
                        .where(
                            basis
                            if scientific
                            else (
                                or_(RecordReview.evidence_basis.is_(None), ~basis)
                                & or_(RecordReview.status.is_(None), RecordReview.status.in_(kept))
                            ),
                            Thermo.species_entry_id.in_(without),
                            Thermo.thermodynamic_target_kind == ThermoTargetKind.equilibrium_ensemble,
                            Thermo.enthalpy_reference_kind == EnthalpyReferenceKind.formation_298k,
                        )
                        .distinct()
                    )
                )
                if without
                else set()
            )
        return holdable[scientific]

    def below_floor() -> int:
        """Selected species with a record the file could hold, none of it at or above the floor."""
        return len(species_with_holdable_thermo(scientific=True))

    def not_exportable() -> int:
        """Selected species whose thermo records the file cannot hold, and that no lower floor would give one."""
        emptied = left_out.emptied_species_entry_ids
        return len(emptied - species_with_holdable_thermo(scientific=True)) if floor is not None else len(emptied)

    def only_reference() -> int:
        """Selected species whose every thermo record the file could hold is reference tier, whatever the floor."""
        return len(species_with_holdable_thermo(scientific=False) - species_with_holdable_thermo(scientific=True))

    refuse_export_without_species(
        result,
        floor=floor.value if floor is not None else None,
        below_floor=below_floor,
        not_exportable=not_exportable,
        only_reference=only_reference,
    )
    return record_set, result


@router.post("/chemkin", responses={200: {"headers": CHEMKIN_EXPORT_HEADERS}})
def export_chemkin(
    body: ChemkinExportRequest,
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
) -> StreamingResponse:
    """Export a CHEMKIN mechanism zip (chem.inp, therm.dat, optional tran.dat, and a manifest).

    ``tran.dat`` is written only when a transport line can be written for
    every species of the mechanism; otherwise ``manifest.json`` says so under
    ``transport_file`` with a ``reason_code``.

    A species name is limited to 18 characters, the name field of a NASA-7
    card. ``naming_policy`` ``public_ref`` is refused with 422
    ``export_chemkin_naming_policy_unsupported``, and a species whose name is
    longer with 422 ``export_chemkin_species_name_too_long``; the Cantera YAML
    export has no such limit.

    CHEMKIN holds exactly one thermo, transport and kinetics record per
    species or reaction, and the exporter never picks one on its own. Where a
    species or reaction has more than one candidate, name the record in
    ``thermo_refs`` / ``transport_refs`` / ``kinetics_refs``; otherwise the
    request is refused with 422 ``export_selection_ambiguous``, which lists
    every ambiguous species/reaction with its candidate refs. Curator/admin only.

    A request may name a stored ordering (``ordering``, an ``ord_...`` ref from
    ``GET /scientific/selection-orderings``) for thermo only. A species whose
    thermo has several candidates and none named in ``thermo_refs`` then takes
    the candidate that ordering ranks first; ``manifest.thermo_ordering`` cites
    the ordering and, per species, the rule that decided and the candidates it
    did not rank. The candidates ranked are those the format can write, after
    the record-level eligibility exclusions of ``POST .../thermo/select``
    (a hard-failed evidence evaluation, a confirmed finding about a source
    calculation), and they are ordered with the select endpoint's ordering
    kernel. The select endpoint's H298 rules (whether a record can answer H298
    for a target) are not applied: the export writes a whole polynomial record,
    not the H298 scalar. A species with one such candidate left takes it; one
    with none is refused or gapped as without an ordering. A tie in the first tier
    is still refused with 422 ``export_selection_ambiguous``, whose
    ``context.ambiguous[]`` entry then carries ``tied_refs`` and ``ordering``.
    A record named in ``thermo_refs`` always wins, and kinetics and transport
    are never ordered. The ordering is resolved before anything else is read:
    404 ``handle_not_found`` for an unknown ``ord_...`` ref, 422
    ``handle_type_mismatch`` for another kind of ref, 422 ``invalid_handle``
    for a string that is not a ref.

    A reference-tier record is never a candidate: it is left out, counted in
    ``manifest.reference_tier.not_shown``, and a species or reaction with only such
    records is a gap with ``reason_code`` ``only_reference_tier``. Naming one in
    ``*_refs`` is refused with 422 ``export_ref_reference_tier`` unless the request
    carries the ``include_reference=true`` query parameter (it is not a body field).
    With it, the named record is written, marked ``tier=reference`` on its comment
    line, and listed under ``manifest.reference_records`` with its literature. The
    review floor applies to it like any record, and a reference-tier record is
    never approved, so including one needs ``min_review_status`` lowered.

    A reaction line is a rate in one direction. A kinetics record that states
    no direction is written as no line and listed as a
    ``kinetics_direction`` gap; ``manifest.json`` counts the lines written
    (``counts.reaction_lines``) and the gaps by kind, and the response headers
    ``X-TCKDB-Reaction-Lines`` and ``X-TCKDB-Direction-Gaps`` repeat the two
    counts. When no kinetics record in the export states a direction the
    request is refused with 422 ``export_no_reaction_direction``.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the export cap.
    """
    return _mechanism_package(
        body,
        session,
        options_type=ChemkinOptions,
        serialize=serialize_chemkin,
        thermo_writable_reasons=chemkin_thermo_incompatibilities,
        transport_key="transport_file",
        filename="tckdb_chemkin_export.zip",
    )


@router.post("/cantera", responses={200: {"headers": CANTERA_EXPORT_HEADERS}})
def export_cantera(
    body: CanteraExportRequest,
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
) -> StreamingResponse:
    """Export a Cantera YAML mechanism zip (mechanism.yaml and a manifest).

    The request, the selection and the refusals are those of the CHEMKIN
    export: one thermo, transport and kinetics record per species or reaction,
    never picked. Name a record in ``thermo_refs`` / ``transport_refs`` /
    ``kinetics_refs`` where there is more than one candidate, or the request is
    refused with 422 ``export_selection_ambiguous``. Curator/admin only.

    The request may name a stored ordering (``ordering``) for thermo only, with
    the effect, the refusals (404 ``handle_not_found``, 422
    ``handle_type_mismatch``, 422 ``invalid_handle``) and the
    ``manifest.thermo_ordering`` block described for the CHEMKIN export.

    ``mechanism.yaml`` is one ideal-gas phase with NASA-7 or NASA-9 species
    thermo, Lennard-Jones gas transport, and elementary, three-body, falloff,
    pressure-dependent-Arrhenius and Chebyshev reactions. A species with no
    writable thermo has no entry, and neither has a reaction that names it;
    each is a gap in ``manifest.json``, as is every rate the format cannot
    hold. A value written as mol, cm, s because its record stores no unit is
    a ``kinetics_units_assumed`` gap and is marked in the reaction's note.
    The phase names a transport model only when every species has
    transport data; ``manifest.json`` says which under ``transport``.
    A file that would hold no species is refused with 422
    ``export_no_species_entry``.

    A reaction entry is a rate in one direction. A kinetics record that states
    no direction is written as no entry and listed as a
    ``kinetics_direction`` gap; ``manifest.json`` counts the entries written
    (``counts.reaction_lines``) and the gaps by kind, and the response headers
    ``X-TCKDB-Reaction-Lines`` and ``X-TCKDB-Direction-Gaps`` repeat the two
    counts. When no kinetics record in the export states a direction the
    request is refused with 422 ``export_no_reaction_direction``.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the export cap.
    """
    return _mechanism_package(
        body,
        session,
        options_type=CanteraOptions,
        serialize=serialize_cantera,
        thermo_writable_reasons=thermo_cantera_incompatibilities,
        transport_key="transport",
        filename="tckdb_cantera_export.zip",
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

    A reference-tier thermo is never exported and ``export_summary.reference_tier`` counts the
    distinct ones left out of the lines written.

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
    different levels are never compared. A reference-tier kinetics or thermo record is never exported
    (``export_summary.reference_tier`` counts the distinct ones left out); ``delta_h298`` is summed from
    the scientific thermo. An additive kinetics component, one term of a summed rate, is not written as a rate:
    ``export_summary.counts.kinetics_additive_components_left_out`` counts it, and each written kinetics record states its
    ``representation_role``. The RDB7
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
