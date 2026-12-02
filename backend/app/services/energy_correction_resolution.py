"""Resolution service for energy correction upload payloads.

Handles dedup-or-create for correction schemes and frequency scale factors,
and creates applied correction rows with resolved FK IDs.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tckdb_schemas.enums import (
    AppliedCorrectionComponentKind,
    EnergyCorrectionApplicationRole,
    EnergyCorrectionSchemeKind,
)
from tckdb_schemas.local_key_codes import (
    W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED as _W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
)

from app.api.error_contract import CodedValueError
from app.chemistry.species import species_smiles_has_any_bonds
from app.chemistry.units import convert_energy_to_hartree
from app.db.models.common import (
    AtomParamApplication,
    EnergyUnit,
    MoleculeKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.energy_correction import (
    AppliedEnergyCorrection,
    AppliedEnergyCorrectionComponent,
    EnergyCorrectionScheme,
    EnergyCorrectionSchemeAtomParam,
    EnergyCorrectionSchemeBondParam,
    EnergyCorrectionSchemeComponentParam,
    FrequencyScaleFactor,
)
from app.db.models.reaction import ReactionEntry
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionStateEntry
from app.schemas.fragments.refs import FreqScaleFactorRef
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.energy_correction_upload import (
    AppliedEnergyCorrectionUploadPayload,
    EnergyCorrectionSchemeRef,
)
from app.services.calculation_resolution import (
    resolve_level_of_theory_ref,
    resolve_workflow_tool_release_ref,
)
from app.services.literature_resolution import resolve_or_create_literature
from app.services.local_key_resolution import resolve_declared_key
from app.services.provenance_warnings import (
    collect_composite_delta_warnings,
    collect_energy_correction_scheme_provenance_warnings,
)
from app.services.public_refs import energy_correction_scheme_public_ref
from app.services.record_review import get_record_review
from app.services.software_resolution import resolve_software_release_ref

#: An applied correction names a source the enclosing upload never declared.
#:
#: Re-exported; *defined* in :mod:`tckdb_schemas.local_key_codes`, because
#: four request schemas refuse the same mistake one layer earlier and may
#: not import ``app``.
W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED = (
    _W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED
)

T = TypeVar("T")


# ---------------------------------------------------------------------------
# Local key resolution
# ---------------------------------------------------------------------------


def resolve_applied_correction_source_key(
    key: str | None,
    declared: Mapping[str, T],
    *,
    field: str,
    declares: str,
) -> T | None:
    """Turn one applied-correction source key into the row it names.

    Blocking, because this asserts a *contract*
    rather than an expectation: a local key is a promise that the same
    upload declared something under that name, and if it did not, no
    correct payload can make the link mean what it says. The alternative
    is worse than silence -- a key that resolves to whatever happens to be
    at hand attaches a correction to a calculation the depositor never
    chose, and they have no way to notice.

    ``declared`` is the namespace the enclosing request built from its own
    payload, so its keys are strings the depositor wrote. They are echoed
    into the message on purpose: naming what *is* declared is what turns
    the refusal into something fixable. Row ids never appear -- they are
    values of this map, not part of any message.

    The lookup itself moved to
    :func:`app.services.local_key_resolution.resolve_declared_key` when
    nineteen raw subscripts in the bundle workflows were routed through
    the same seam; what stays here is this field's *code* and its closing
    sentence. The code stays because it was published before that seam
    existed and is pinned on ``/uploads/conformers``, and because a
    correction's source is one repair whether the key names a conformer
    or a calculation -- splitting it by which kind of name the depositor
    used would answer the same question two ways on two routes.

    Generic in the value type: ``computed_species`` hands this a map of
    ``Calculation`` rows because its next move is an ownership check that
    needs one, while the other callers hand it ids.

    :param key: The key the payload wrote, or ``None`` for no link.
    :param declared: Declared local name -> the row or id it names.
    :param field: Field path naming the offending key, echoed verbatim.
    :param declares: How a depositor declares a name in this namespace,
        phrased as the remedy sentence's object.
    :returns: What ``declared`` holds for ``key``, or ``None`` when
        ``key`` is ``None``.
    :raises CodedValueError: if ``key`` is set but names nothing declared.
    """
    if key is None:
        return None
    return resolve_declared_key(
        key,
        declared,
        field=field,
        code=W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
        subject="anything",
        remedy=(
            f"{declares} An energy correction whose source cannot be "
            f"named is a correction nobody can trace back to what it "
            f"corrected."
        ),
    )


# ---------------------------------------------------------------------------
# Scheme resolution
# ---------------------------------------------------------------------------


def resolve_or_create_scheme(
    session: Session,
    ref: EnergyCorrectionSchemeRef,
    *,
    created_by: int | None = None,
    warnings_out: list[UploadWarning] | None = None,
) -> EnergyCorrectionScheme:
    """Resolve or create an energy correction scheme.

    Dedup key, in two forms selected by ``ref.data_revision``, each also carrying ``frequency_level_of_theory_id``
    (NULL is a value, matched with ``IS NULL``, so
    a deposit with no frequency level matches only a row with none):

    * **No data revision**: ``(kind, name, level_of_theory_id,
      source_literature_id, software_release_id, workflow_tool_release_id)``
      over rows whose own ``data_revision`` is NULL -- matches
      ``uq_energy_correction_scheme_identity``, so a deposit that does not
      state a revision resolves on that identity alone.
    * **A data revision**: ``(kind, name, level_of_theory_id,
      source_literature_id, software_release_id, data_revision)`` over rows
      that carry one -- matches ``uq_energy_correction_scheme_identity_
      revised``. The workflow tool build is deliberately absent: it is
      provenance, recorded from the first deposit, so two builds that read
      the same revision's tables are one scheme. A deposit that states a
      revision never matches a row that states none, and vice versa.

    ``ref.software`` is a ``SoftwareReleaseRef`` (name,
    optionally version/revision/build): a depositor who names only the
    program resolves to the version-less release row for it (§3.2 --
    "program known, build not stated" is a first-class, complete value,
    not a degraded one), and reusing that same program name reuses that
    same row. A supplied citation, software release, or unit that differs
    from an existing same-``(kind, name, lot, version)`` row is never
    dropped: it is scientifically distinct identity, so it resolves to
    (or creates) a *different* row rather than silently overwriting or
    ignoring what the depositor sent. Two rows that agree on every field
    including these still collapse into one, exactly as before this
    widening — that residual ambiguity (same kind/LOT/release/units, both
    uncited) is real and is reported, not resolved, via ``warnings_out``.

    :param session: Active SQLAlchemy session.
    :param ref: Upload-facing scheme reference.
    :param created_by: Optional application user id.
    :param warnings_out: Optional sink for non-blocking provenance
        warnings (missing citation, missing software for a
        software-scoped kind, an ambiguous uncited sibling). Only
        populated when a *new* row is created — reusing an existing row
        already produced whatever warning applied when it was first
        created. ``None`` (the default) means "caller does not want
        these," matching every existing call site.
    :returns: Existing or newly created scheme row.
    """
    lot = (
        resolve_level_of_theory_ref(session, ref.level_of_theory)
        if ref.level_of_theory is not None
        else None
    )
    lot_id = lot.id if lot else None

    # The frequency half of an ``energy//frequency`` key is resolved exactly
    # like the energy half (``resolve_level_of_theory_ref`` follows
    # ``level_of_theory_merge``), so a merged duplicate lands on its holder.
    freq_lot = (
        resolve_level_of_theory_ref(session, ref.frequency_level_of_theory)
        if ref.frequency_level_of_theory is not None
        else None
    )
    freq_lot_id = freq_lot.id if freq_lot else None
    if freq_lot_id is not None and freq_lot_id == lot_id:
        # ``energy//energy`` is a table keyed on one level, which is what an
        # absent frequency level already says. Compared after resolution, so
        # two spellings or a merged duplicate of one level count as equal.
        # Storing it would make one table two schemes by how it was spelled.
        freq_lot_id = None

    literature = (
        resolve_or_create_literature(
            session,
            ref.source_literature,
            warnings_out=warnings_out,
            field_prefix="source_literature.",
        )
        if ref.source_literature is not None
        else None
    )
    lit_id = literature.id if literature else None

    software_release_id = None
    if ref.software is not None:
        release = resolve_software_release_ref(session, ref.software)
        software_release_id = release.id

    wtr_id = None
    if ref.workflow_tool_release is not None:
        wtr = resolve_workflow_tool_release_ref(session, ref.workflow_tool_release)
        wtr_id = wtr.id if wtr is not None else None

    def _match(col, val):
        return col == val if val is not None else col.is_(None)

    # Neither `version` (dropped) nor `units` is matched on: this chain must
    # mirror the two identity indexes exactly,
    # or the indexes and the resolver disagree about what a duplicate is. A
    # deposit in a second unit is meant to land on the existing row; the
    # parameter comparison converts before it compares.
    identity = [
        EnergyCorrectionScheme.kind == ref.kind,
        EnergyCorrectionScheme.name == ref.name,
        _match(EnergyCorrectionScheme.level_of_theory_id, lot_id),
        _match(EnergyCorrectionScheme.frequency_level_of_theory_id, freq_lot_id),
        _match(EnergyCorrectionScheme.source_literature_id, lit_id),
        _match(EnergyCorrectionScheme.software_release_id, software_release_id),
    ]
    if ref.data_revision is None:
        identity += [
            EnergyCorrectionScheme.data_revision.is_(None),
            _match(EnergyCorrectionScheme.workflow_tool_release_id, wtr_id),
        ]
    else:
        # The tool build is provenance here, not identity.
        identity.append(EnergyCorrectionScheme.data_revision == ref.data_revision)
    # The public ref folds the name (trimmed, case-folded), so a case variant of
    # a stored name is the same scheme. The exact-column match covers a row
    # whose ref was minted under an earlier form of the canonical string.
    public_ref = energy_correction_scheme_public_ref(
        kind=ref.kind,
        name=ref.name,
        level_of_theory_id=lot_id,
        frequency_level_of_theory_id=freq_lot_id,
        source_literature_id=lit_id,
        software_release_id=software_release_id,
        workflow_tool_release_id=wtr_id,
        data_revision=ref.data_revision,
    )

    def _find_existing() -> EnergyCorrectionScheme | None:
        return session.scalar(
            select(EnergyCorrectionScheme).where(EnergyCorrectionScheme.public_ref == public_ref)
        ) or session.scalar(select(EnergyCorrectionScheme).where(*identity))

    existing = _find_existing()
    created = existing is None
    if existing is not None:
        scheme = existing
    else:
        scheme = EnergyCorrectionScheme(
            kind=ref.kind,
            name=ref.name,
            level_of_theory_id=lot_id,
            frequency_level_of_theory_id=freq_lot_id,
            source_literature_id=lit_id,
            software_release_id=software_release_id,
            workflow_tool_release_id=wtr_id,
            data_revision=ref.data_revision,
            atom_params_applied_as=(
                AtomParamApplication(ref.atom_params_applied_as.value)
                if ref.atom_params_applied_as is not None
                else None
            ),
            units=ref.units,
            note=ref.note,
            created_by=created_by,
        )
        try:
            with session.begin_nested():
                session.add(scheme)
                session.flush()
        except IntegrityError as exc:
            existing = _find_existing()
            if existing is None:
                raise RuntimeError(
                    f"energy correction scheme {ref.name!r} violated a uniqueness constraint on insert "
                    "but no matching row was found"
                ) from exc
            scheme = existing
            created = False
    _reconcile_atom_params_applied_as(scheme, ref)

    _merge_scheme_params(session, scheme, ref)

    if warnings_out is not None and created:
        warnings_out.extend(
            collect_energy_correction_scheme_provenance_warnings(
                session, scheme=scheme
            )
        )

    return scheme


def _reconcile_atom_params_applied_as(
    scheme: EnergyCorrectionScheme, ref: EnergyCorrectionSchemeRef
) -> None:
    """Fill a stated ``atom_params_applied_as`` the row lacks; refuse a different one.

    An omitted value says nothing, so it neither fills nor conflicts. A
    value sent for a row that has none only adds a fact no one had stated,
    so it is stored (as a missing parameter key is). A value that differs
    from the stored one is a disagreement about what the same library
    means, refused like a differing parameter value.
    """
    if ref.atom_params_applied_as is None:
        return
    supplied = AtomParamApplication(ref.atom_params_applied_as.value)
    if scheme.atom_params_applied_as is None:
        scheme.atom_params_applied_as = supplied
    elif scheme.atom_params_applied_as != supplied:
        raise ValueError(
            "Conflicting atom_params_applied_as for this correction "
            f"scheme: existing={scheme.atom_params_applied_as.value!r}, "
            f"supplied={supplied.value!r}. These are the same correction "
            "library by identity, so they have to agree on whether the "
            "atom parameters are subtracted or added."
        )


# Absolute tolerance for comparing scheme parameter values. Scheme params
# are stored reference constants; a relative tolerance would be too
# forgiving for large Hartree-valued AEC params. A producer that sends a
# value differing by more than serialization noise should either match
# the existing scheme or use a distinct scheme identity / version.
_PARAM_VALUE_ABS_TOL = 1e-10


def _assert_param_value_compatible(
    *,
    table_name: str,
    key: str,
    existing_value: float,
    supplied_value: float,
    existing_units: EnergyUnit | None = None,
    supplied_units: EnergyUnit | None = None,
) -> None:
    """Raise if an existing scheme parameter conflicts with a supplied value.

    Energy-correction scheme parameters are reference-library values.
    Reusing a scheme identity with a different value for the same
    parameter key would make the scheme row scientifically ambiguous, so
    conflicts are rejected instead of silently overwriting or ignoring
    the new value.

    **Both sides are converted to hartree before comparing** when their
    units are known. Without that, this function was unit-blind: a
    depositor re-sending the same library in kcal/mol was told its
    numbers conflicted (``existing=-0.42, supplied=-0.00067``) when they
    are the same physical value, and told to "use a distinct identity",
    which was not something they could do. ``units`` is not part of
    the identity precisely so that deposit lands here, on
    the existing row -- which makes converting here the thing that has to
    work.

    When either unit is unknown, or is one ``convert_energy_to_hartree``
    has no factor for, the raw values are compared as before and the
    error says so. That is the honest fallback: refusing to compare would
    reject a deposit this function cannot prove is wrong, and comparing
    converted-against-raw would invent a conflict.
    """
    existing_cmp = existing_value
    supplied_cmp = supplied_value
    converted = False

    if existing_units is not None and supplied_units is not None:
        existing_h = convert_energy_to_hartree(existing_value, existing_units)
        supplied_h = convert_energy_to_hartree(supplied_value, supplied_units)
        if existing_h is not None and supplied_h is not None:
            existing_cmp, supplied_cmp = existing_h, supplied_h
            converted = True

    if abs(existing_cmp - supplied_cmp) <= _PARAM_VALUE_ABS_TOL:
        return

    if converted:
        detail = (
            f"existing={existing_value!r} {existing_units.value}, "
            f"supplied={supplied_value!r} {supplied_units.value} "
            "(compared in hartree)"
        )
    else:
        detail = (
            f"existing={existing_value!r}, supplied={supplied_value!r} "
            "(compared as deposited: the unit of one or both is not "
            "recorded, so neither could be converted)"
        )

    raise ValueError(
        f"Conflicting {table_name} value for key='{key}': {detail}. "
        "These are the same correction library by identity, so the "
        "values have to agree. If they represent a different library, "
        "give it a different citation, software release or data_revision "
        "-- those are what distinguish one library from another."
    )


def _merge_scheme_params(
    session: Session,
    scheme: EnergyCorrectionScheme,
    ref: EnergyCorrectionSchemeRef,
) -> None:
    """Idempotently persist scheme parameter rows from an upload ref.

    For each param in ``ref``:

    * if no row exists for the param's key, insert one;
    * if a row exists with the same value (within float tolerance), no-op;
    * if a row exists with a different value, raise ``ValueError`` so the
      API surfaces a 422 rather than silently overwriting reference data.
    """
    added = False

    if ref.atom_params:
        existing_atoms = {
            row.element: row
            for row in session.scalars(
                select(EnergyCorrectionSchemeAtomParam).where(
                    EnergyCorrectionSchemeAtomParam.scheme_id == scheme.id
                )
            ).all()
        }
        for p in ref.atom_params:
            cur = existing_atoms.get(p.element)
            if cur is None:
                session.add(
                    EnergyCorrectionSchemeAtomParam(
                        scheme_id=scheme.id, element=p.element, value=p.value
                    )
                )
                added = True
            else:
                _assert_param_value_compatible(
                    table_name="energy_correction_scheme_atom_param",
                    key=p.element,
                    existing_value=cur.value,
                    supplied_value=p.value,
                    existing_units=scheme.units,
                    supplied_units=ref.units,
                )

    if ref.bond_params:
        existing_bonds = {
            row.bond_key: row
            for row in session.scalars(
                select(EnergyCorrectionSchemeBondParam).where(
                    EnergyCorrectionSchemeBondParam.scheme_id == scheme.id
                )
            ).all()
        }
        for p in ref.bond_params:
            cur = existing_bonds.get(p.bond_key)
            if cur is None:
                session.add(
                    EnergyCorrectionSchemeBondParam(
                        scheme_id=scheme.id, bond_key=p.bond_key, value=p.value
                    )
                )
                added = True
            else:
                _assert_param_value_compatible(
                    table_name="energy_correction_scheme_bond_param",
                    key=p.bond_key,
                    existing_value=cur.value,
                    supplied_value=p.value,
                    existing_units=scheme.units,
                    supplied_units=ref.units,
                )

    if ref.component_params:
        existing_components = {
            (row.component_kind, row.key): row
            for row in session.scalars(
                select(EnergyCorrectionSchemeComponentParam).where(
                    EnergyCorrectionSchemeComponentParam.scheme_id == scheme.id
                )
            ).all()
        }
        for p in ref.component_params:
            cur = existing_components.get((p.component_kind, p.key))
            if cur is None:
                session.add(
                    EnergyCorrectionSchemeComponentParam(
                        scheme_id=scheme.id,
                        component_kind=p.component_kind,
                        key=p.key,
                        value=p.value,
                    )
                )
                added = True
            else:
                _assert_param_value_compatible(
                    table_name="energy_correction_scheme_component_param",
                    key=f"{p.component_kind.value}:{p.key}",
                    existing_value=cur.value,
                    supplied_value=p.value,
                    existing_units=scheme.units,
                    supplied_units=ref.units,
                )

    if added:
        session.flush()


# ---------------------------------------------------------------------------
# Frequency scale factor resolution
# ---------------------------------------------------------------------------


def resolve_or_create_freq_scale_factor_ref(
    session: Session,
    ref: FreqScaleFactorRef,
    *,
    created_by: int | None = None,
    warnings_out: list[UploadWarning] | None = None,
) -> FrequencyScaleFactor:
    """Resolve or create a frequency scale factor from the unified FSF ref.

    Dedup key: the full DB identity tuple ``(level_of_theory,
    software_release, scale_kind, value, source_literature,
    workflow_tool_release)`` — matches
    ``uq_frequency_scale_factor_identity``. ``ref.software`` is a ``SoftwareReleaseRef`` (name,
    optionally version/revision/build): a depositor who names only the
    program resolves to the version-less release row for it, mirroring
    ``resolve_or_create_scheme``. ``note`` is descriptive and never used
    for matching — when the identity collides with an existing row, the
    row is reused and the incoming ``note`` is ignored.

    :param session: Active SQLAlchemy session.
    :param ref: Unified upload-facing frequency scale factor reference.
    :param created_by: Optional application user id for newly created rows.
    :returns: Existing or newly created ``FrequencyScaleFactor`` row.
    """
    lot = resolve_level_of_theory_ref(session, ref.level_of_theory)

    software_release_id = None
    if ref.software is not None:
        release = resolve_software_release_ref(session, ref.software)
        software_release_id = release.id

    literature = (
        resolve_or_create_literature(
            session,
            ref.source_literature,
            warnings_out=warnings_out,
            field_prefix="source_literature.",
        )
        if ref.source_literature is not None
        else None
    )
    lit_id = literature.id if literature else None

    wtr_id = None
    if ref.workflow_tool_release is not None:
        wtr = resolve_workflow_tool_release_ref(session, ref.workflow_tool_release)
        wtr_id = wtr.id

    return _resolve_or_create_fsf_row(
        session,
        level_of_theory_id=lot.id,
        software_release_id=software_release_id,
        scale_kind=ref.scale_kind,
        value=ref.value,
        source_literature_id=lit_id,
        workflow_tool_release_id=wtr_id,
        note=ref.note,
        created_by=created_by,
    )


def _resolve_or_create_fsf_row(
    session: Session,
    *,
    level_of_theory_id: int,
    software_release_id: int | None,
    scale_kind,
    value: float,
    source_literature_id: int | None,
    workflow_tool_release_id: int | None,
    note: str | None,
    created_by: int | None,
) -> FrequencyScaleFactor:
    """Core dedup-or-create logic for FrequencyScaleFactor rows.

    Uniqueness is on the full identity of the definition (all fields).
    """
    from sqlalchemy.exc import IntegrityError

    def _match(col, val):
        return col == val if val is not None else col.is_(None)

    existing = session.scalar(
        select(FrequencyScaleFactor).where(
            FrequencyScaleFactor.level_of_theory_id == level_of_theory_id,
            _match(FrequencyScaleFactor.software_release_id, software_release_id),
            FrequencyScaleFactor.scale_kind == scale_kind,
            FrequencyScaleFactor.value == value,
            _match(FrequencyScaleFactor.source_literature_id, source_literature_id),
            _match(FrequencyScaleFactor.workflow_tool_release_id, workflow_tool_release_id),
        )
    )
    if existing is not None:
        return existing

    try:
        with session.begin_nested():
            fsf = FrequencyScaleFactor(
                level_of_theory_id=level_of_theory_id,
                software_release_id=software_release_id,
                scale_kind=scale_kind,
                value=value,
                source_literature_id=source_literature_id,
                workflow_tool_release_id=workflow_tool_release_id,
                note=note,
                created_by=created_by,
            )
            session.add(fsf)
            session.flush()
    except IntegrityError:
        fsf = session.scalar(
            select(FrequencyScaleFactor).where(
                FrequencyScaleFactor.level_of_theory_id == level_of_theory_id,
                _match(FrequencyScaleFactor.software_release_id, software_release_id),
                FrequencyScaleFactor.scale_kind == scale_kind,
                FrequencyScaleFactor.value == value,
                _match(FrequencyScaleFactor.source_literature_id, source_literature_id),
                _match(
                    FrequencyScaleFactor.workflow_tool_release_id,
                    workflow_tool_release_id,
                ),
            )
        )
    return fsf


# ---------------------------------------------------------------------------
# bac_total component contract
# ---------------------------------------------------------------------------

#: A ``bac_petersson`` ``bac_total`` correction with no *bond* component,
#: targeting a subject where "no bonds were summed" can never be
#: established.
#:
#: A component of any other kind does not satisfy this: a single
#: ``{"component_kind": "other", ...}`` placeholder re-admits the exact
#: false shape this check exists to refuse, with the contract's blessing.
#: Nothing here checks that a bond component names a bond that exists on
#: the target, or that contributions sum to ``value`` -- both are real
#: gaps, left for a follow-up; this closes the gap actually measured.
#:
#: A bond-additivity correction is definitionally a sum over bonds. A
#: transition state carries no bond assignment at all: Arkane's own
#: Petersson-BAC routine sums whatever bond dictionary it is handed, and
#: a saddle point has no bond dictionary to hand it, so a componentless total there
#: can never be told apart from "nothing was actually summed" (17 measured rows are exactly
#: that shape). A species entry is
#: different: its identity SMILES states its bonds, so a monatomic
#: species has an honest zero total with nothing to decompose (2 other measured
#: rows, on ``[H]`` and ``[O]``).
#:
#: Scoped to ``bac_petersson``. A ``bac_melius`` total does not decompose
#: into a stable per-component breakdown even for a bonded species -- see
#: ``test_bac_melius_no_components_persists`` -- so a componentless
#: Melius total proves nothing about whether bonds were summed, on either
#: kind of target, and is left alone.
W_BAC_TOTAL_REQUIRES_COMPONENTS = "bac_total_requires_components"


def assert_bac_total_has_required_components(
    session: Session,
    payload: AppliedEnergyCorrectionUploadPayload,
    *,
    field: str,
    target_species_entry_id: int | None = None,
    target_transition_state_entry_id: int | None = None,
) -> None:
    """Refuse a componentless ``bac_total`` unless the target has no bonds.

    Every workflow that is about to hand *payload* to
    :func:`create_applied_energy_correction` calls this first. Storage
    stores exactly what it is given -- see that function's own
    docstring -- so the shape has to be settled before it gets there,
    not inside it.

    :param session: Active session, used to look up the target species
        entry's identity SMILES when the target is a species entry.
    :param payload: The upload-facing correction about to be persisted.
    :param field: Field path naming this correction (not a sub-field of
        it), echoed verbatim in the refusal.
    :param target_species_entry_id: Resolved target species entry id, or
        ``None`` when the target is not a species entry.
    :param target_transition_state_entry_id: Resolved target transition
        state entry id, or ``None`` when the target is not one.
    :raises CodedValueError: if the shape cannot be shown to be honest.
    """
    if payload.application_role != EnergyCorrectionApplicationRole.bac_total:
        return
    # ``bac_total`` always carries a scheme, of one of these two kinds
    # (``AppliedEnergyCorrectionUploadPayload.validate_role_source_compatibility``
    # and ``validate_role_scheme_kind_compatibility``, both schema-level).
    # The ``is not None`` check is defensive, not load-bearing.
    if (
        payload.scheme is not None
        and payload.scheme.kind == EnergyCorrectionSchemeKind.bac_melius
    ):
        return

    # A component of *any* kind would satisfy this check, and let a
    # single placeholder -- ``{"component_kind": "other", "key":
    # "unspecified", ...}`` -- re-admit the exact false shape this
    # function exists to refuse: a total with nothing behind it, now
    # bearing the contract's blessing. A Petersson BAC is definitionally
    # a sum over *bonds*, so the honest floor is a real bond component,
    # not merely a nonempty list.
    has_bond_component = any(
        component.component_kind == AppliedCorrectionComponentKind.bond
        for component in payload.components
    )
    if has_bond_component:
        return

    remedy = (
        "Supply at least one component of kind 'bond', naming a bond that "
        "was actually summed, or omit this correction entirely: a "
        "correction that was not applied is expressed by leaving the row "
        "out, not by depositing a zero."
    )

    if target_transition_state_entry_id is not None:
        raise CodedValueError(
            W_BAC_TOTAL_REQUIRES_COMPONENTS,
            f"{field}: application_role='bac_total' with no bond "
            f"component cannot target a transition state. A transition "
            f"state carries no bond assignment, so a total with nothing "
            f"behind it can never be shown to be a real bond additivity "
            f"correction rather than an empty sum. {remedy}",
            context={"field": field, "target_kind": "transition_state_entry"},
            message_prefix=False,
        )

    if target_species_entry_id is not None:
        species_entry = session.get(SpeciesEntry, target_species_entry_id)
        species = (
            session.get(Species, species_entry.species_id)
            if species_entry is not None
            else None
        )
        # A pseudo-species has no bond list, and its smiles is a label that is never parsed.
        if species is not None and (
            species.kind == MoleculeKind.pseudo or species_smiles_has_any_bonds(species.smiles)
        ):
            raise CodedValueError(
                W_BAC_TOTAL_REQUIRES_COMPONENTS,
                f"{field}: application_role='bac_total' with no bond "
                f"component targets a species with at least one bond "
                f"(or with no bond list at all, as a pseudo-species), so "
                f"a total with nothing behind it can never be shown to be "
                f"a real bond additivity correction rather than an empty "
                f"sum. {remedy}",
                context={"field": field, "target_kind": "species_entry"},
                message_prefix=False,
            )


# ---------------------------------------------------------------------------
# Applied energy correction creation
# ---------------------------------------------------------------------------

#: An applied correction with this dedup key is already stored with a different total or breakdown.
W_APPLIED_CORRECTION_VALUE_CONFLICT = "applied_energy_correction_value_conflict"

#: A reused correction already carries a different note; the incoming note was not stored.
W_APPLIED_CORRECTION_NOTE_NOT_STORED = "applied_energy_correction_note_not_stored"

#: The correction a deposit was linked to is rejected or deprecated, so reads hide it by default.
W_APPLIED_CORRECTION_REUSED_HIDDEN = "applied_energy_correction_reused_hidden"


def _find_applied_correction(
    session: Session, key: Mapping[str, object]
) -> AppliedEnergyCorrection | None:
    """The applied correction with exactly this dedup key, or ``None``."""
    return session.scalar(
        select(AppliedEnergyCorrection).where(
            *(
                getattr(AppliedEnergyCorrection, column) == value
                if value is not None
                else getattr(AppliedEnergyCorrection, column).is_(None)
                for column, value in key.items()
            )
        )
    )


def _add_components(
    session: Session,
    applied: AppliedEnergyCorrection,
    payload: AppliedEnergyCorrectionUploadPayload,
) -> None:
    """Write the payload's per-component rows under ``applied``."""
    for comp in payload.components:
        session.add(
            AppliedEnergyCorrectionComponent(
                applied_correction_id=applied.id,
                component_kind=comp.component_kind,
                key=comp.key,
                multiplicity=comp.multiplicity,
                parameter_value=comp.parameter_value,
                contribution_value=comp.contribution_value,
            )
        )
    if payload.components:
        session.flush()


def _public_ref(session: Session, model: type, row_id: int) -> str | None:
    """The public ref of one row, or ``None`` if it is gone."""
    row = session.get(model, row_id)
    return getattr(row, "public_ref", None)


def _hartree(value: float, unit) -> float | None:
    return convert_energy_to_hartree(value, EnergyUnit(unit.value))


def _close(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= _PARAM_VALUE_ABS_TOL


def _same_total(
    stored: AppliedEnergyCorrection, payload: AppliedEnergyCorrectionUploadPayload
) -> bool:
    """Whether both totals, in hartree, agree within ``_PARAM_VALUE_ABS_TOL``."""
    return _close(
        _hartree(stored.value, stored.value_unit), _hartree(payload.value, payload.value_unit)
    )


def _same_components(
    session: Session,
    stored: AppliedEnergyCorrection,
    payload: AppliedEnergyCorrectionUploadPayload,
) -> bool:
    """Whether the component sets match.

    Kind, key and multiplicity are exact. The parameter value is compared
    within ``_PARAM_VALUE_ABS_TOL``, and the contribution in hartree within the
    same tolerance.
    """
    rows = sorted(
        session.scalars(
            select(AppliedEnergyCorrectionComponent).where(
                AppliedEnergyCorrectionComponent.applied_correction_id == stored.id
            )
        ),
        key=lambda c: (c.component_kind.value, c.key, c.multiplicity, c.contribution_value),
    )
    supplied = sorted(
        payload.components,
        key=lambda c: (c.component_kind.value, c.key, c.multiplicity, c.contribution_value),
    )
    if len(rows) != len(supplied):
        return False
    return all(
        (r.component_kind.value, r.key, r.multiplicity) == (c.component_kind.value, c.key, c.multiplicity)
        and _close(r.parameter_value, c.parameter_value)
        and _close(
            _hartree(r.contribution_value, stored.value_unit),
            _hartree(c.contribution_value, payload.value_unit),
        )
        for r, c in zip(rows, supplied, strict=True)
    )


def _conflict_parts(
    stored: AppliedEnergyCorrection,
    payload: AppliedEnergyCorrectionUploadPayload,
    *,
    same_total: bool,
    standalone_transition_state: bool,
) -> tuple[str, str]:
    """What differs and the route's remedy, as the two clauses of the refusal sentence."""
    if same_total:
        differs = "its component breakdown differs from the one sent."
    else:
        differs = (
            f"its total differs from the one sent (stored {stored.value!r} {stored.value_unit.value}, "
            f"sent {payload.value!r} {payload.value_unit.value})."
        )
    if not standalone_transition_state:
        remedy = (
            "If the value depends on this deposit's geometry or calculation, name the source "
            "calculation (source_calculation_key) so each deposit's correction is recorded separately."
        )
    else:
        remedy = "The values for one scheme and role on one transition state must agree."
    return differs, remedy


def _reconcile_reused_correction(
    session: Session,
    stored: AppliedEnergyCorrection,
    payload: AppliedEnergyCorrectionUploadPayload,
    *,
    field: str | None,
    warnings_out: list[UploadWarning] | None,
    standalone_transition_state: bool = False,
) -> None:
    """Refuse a payload whose total or components differ from the stored row.

    A matching payload is reused; the warnings for a dropped note and for a
    rejected or deprecated stored row are added to ``warnings_out``.
    """
    same_total = _same_total(stored, payload)
    same_components = _same_components(session, stored, payload)
    if same_total and same_components:
        _warn_on_reuse(session, stored, payload, field=field, warnings_out=warnings_out)
        return

    context: dict[str, object] = {
        "record_kind": "applied_energy_correction",
        "application_role": payload.application_role.value,
    }
    if field is not None:
        context["field"] = field
    for column, model, label in (
        ("target_species_entry_id", SpeciesEntry, "species_entry_ref"),
        ("target_reaction_entry_id", ReactionEntry, "reaction_entry_ref"),
        ("target_transition_state_entry_id", TransitionStateEntry, "transition_state_entry_ref"),
    ):
        target_id = getattr(stored, column)
        if target_id is not None:
            context[label] = _public_ref(session, model, target_id)
    if stored.scheme_id is not None:
        context["scheme_ref"] = _public_ref(session, EnergyCorrectionScheme, stored.scheme_id)
    if stored.frequency_scale_factor_id is not None:
        context["frequency_scale_factor_ref"] = _public_ref(
            session, FrequencyScaleFactor, stored.frequency_scale_factor_id
        )
    context.update(
        stored_value=stored.value,
        stored_unit=stored.value_unit.value,
        supplied_value=payload.value,
        supplied_unit=payload.value_unit.value,
        differs=[
            name
            for name, differs in (("value", not same_total), ("components", not same_components))
            if differs
        ],
    )
    differs, remedy = _conflict_parts(
        stored, payload, same_total=same_total, standalone_transition_state=standalone_transition_state
    )
    raise CodedValueError(
        W_APPLIED_CORRECTION_VALUE_CONFLICT,
        "A correction for this entry, scheme and role is already recorded in the database or "
        f"earlier in this upload, and {differs} {remedy}",
        context=context,
        message_prefix=False,
    )


def _warn_on_reuse(
    session: Session,
    stored: AppliedEnergyCorrection,
    payload: AppliedEnergyCorrectionUploadPayload,
    *,
    field: str | None,
    warnings_out: list[UploadWarning] | None,
) -> None:
    """Warn when a reused row dropped the incoming note or is rejected or deprecated."""
    if warnings_out is None:
        return
    where = field or "applied_energy_correction"
    if payload.note is not None and payload.note != stored.note:
        warnings_out.append(
            UploadWarning.from_code(field=where, code=W_APPLIED_CORRECTION_NOTE_NOT_STORED)
        )
    review = get_record_review(
        session,
        record_type=SubmissionRecordType.applied_energy_correction,
        record_id=stored.id,
    )
    if review is not None and review.status in (
        RecordReviewStatus.rejected,
        RecordReviewStatus.deprecated,
    ):
        warnings_out.append(
            UploadWarning.from_code(
                field=where,
                code=W_APPLIED_CORRECTION_REUSED_HIDDEN,
                context={"review_status": review.status.value},
            )
        )


def create_applied_energy_correction(
    session: Session,
    payload: AppliedEnergyCorrectionUploadPayload,
    *,
    target_species_entry_id: int | None = None,
    target_reaction_entry_id: int | None = None,
    target_transition_state_entry_id: int | None = None,
    source_conformer_observation_id: int | None = None,
    source_calculation_id: int | None = None,
    created_by: int | None = None,
    field: str | None = None,
    warnings_out: list[UploadWarning] | None = None,
    standalone_transition_state: bool = False,
) -> AppliedEnergyCorrection:
    """Resolve provenance refs and create or reuse an applied energy correction.

    A row with the same dedup key (target, sources, scheme or scale factor,
    role, temperature) is reused when its total and components match the
    payload, and refused with ``applied_energy_correction_value_conflict`` when they
    differ. A concurrent insert of the same key is reselected and compared
    the same way.

    The workflow orchestrator is responsible for resolving local string keys
    (``source_conformer_key``, ``source_calculation_key``) to integer IDs
    before calling this function.

    :param session: Active SQLAlchemy session.
    :param payload: Upload-facing applied correction payload.
    :param target_species_entry_id: Resolved target species entry id.
    :param target_reaction_entry_id: Resolved target reaction entry id.
    :param target_transition_state_entry_id: Resolved target transition-state
        entry id. Exactly one of the three target ids must be set; this is
        enforced by the table's CHECK constraint.
    :param source_conformer_observation_id: Resolved source conformer id.
    :param source_calculation_id: Resolved source calculation id.
    :param created_by: Optional application user id.
    :param field: The payload path of this correction in the deposit (``species['k'].applied_energy_corrections[0]``).
        It prefixes the warning about how the correction was applied, so the warning names the species it is about.
    :param warnings_out: Optional sink for the scheme's non-blocking
        provenance warnings (see :func:`resolve_or_create_scheme`).
        ``None`` (the default) is a no-op, matching every existing caller.
    :param standalone_transition_state: Whether the call comes from the standalone transition-state route, which
        cannot name a source calculation; it selects the remedy in the value-conflict refusal.
    :returns: The new or reused ``AppliedEnergyCorrection`` row.
    """
    scheme_id = None
    fsf_id = None

    if payload.scheme is not None:
        scheme = resolve_or_create_scheme(
            session, payload.scheme, created_by=created_by, warnings_out=warnings_out
        )
        scheme_id = scheme.id

    if payload.frequency_scale_factor is not None:
        fsf = resolve_or_create_freq_scale_factor_ref(
            session,
            payload.frequency_scale_factor,
            created_by=created_by,
            warnings_out=warnings_out,
        )
        fsf_id = fsf.id

    key: dict[str, object] = {
        "target_species_entry_id": target_species_entry_id,
        "target_reaction_entry_id": target_reaction_entry_id,
        "target_transition_state_entry_id": target_transition_state_entry_id,
        "source_conformer_observation_id": source_conformer_observation_id,
        "source_calculation_id": source_calculation_id,
        "scheme_id": scheme_id,
        "frequency_scale_factor_id": fsf_id,
        "application_role": payload.application_role,
        "temperature_k": payload.temperature_k,
    }
    applied = _find_applied_correction(session, key)
    if applied is None:
        try:
            with session.begin_nested():
                applied = AppliedEnergyCorrection(
                    **key,
                    value=payload.value,
                    value_unit=payload.value_unit,
                    note=payload.note,
                    created_by=created_by,
                )
                session.add(applied)
                session.flush()
                _add_components(session, applied, payload)
        except IntegrityError:
            applied = _find_applied_correction(session, key)
            if applied is None:
                raise
            _reconcile_reused_correction(
                session,
                applied,
                payload,
                field=field,
                warnings_out=warnings_out,
                standalone_transition_state=standalone_transition_state,
            )
    else:
        _reconcile_reused_correction(
            session,
            applied,
            payload,
            field=field,
            warnings_out=warnings_out,
            standalone_transition_state=standalone_transition_state,
        )

    if warnings_out is not None:
        warnings_out.extend(
            collect_composite_delta_warnings(
                payload.application_role,
                field=f"{field}.application_role" if field else "application_role",
            )
        )

    return applied
