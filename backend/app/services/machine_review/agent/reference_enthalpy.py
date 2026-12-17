"""Compare the thermo records of one species entry with a reference enthalpy, with every difference computed here.

The input is the pair the reviewer names (a thermo record or a species entry) and one parsed reference table
(:mod:`app.services.machine_review.agent.reference_table`). The result holds a single reference value, cited under the
configured source label, and one line per thermo record of the species entry: the record's own H298, its difference from
the reference in kJ/mol and in units of the reference's stated uncertainty ``u``. A record that cannot be compared is
listed with the reason. The model reads these numbers; it never computes them.

Which reference rows are compared: only a neutral species, since a table of ion enthalpies states an electron
convention (the two conventions differ by 5/2 RT per unit charge) that a TCKDB record does not; and only a row without
a stereo qualifier or an ortho/para nuclear-spin marker, for an entry that states no stereo. A row or entry that
carries stereo is not compared, because the species identity does not distinguish stereoisomers and the table's stereo
is not checked against the entry's. The reference object names how the row's multiplicity was set
(``row_multiplicity_source``).

A record is compared only like with like: a recorded gas phase, a declared formation enthalpy at 298.15 K, and a value
:func:`app.services.thermo_selection.assessment.evaluate_representations` reads at exactly 298.15 K (the stored
scalar, an enthalpy point, or a NASA fit; never interpolated).

Which records are shown follows the scientific read default
(:func:`app.services.thermo_selection.loader.scan_population`): rejected and deprecated rows, reference-tier rows and
rows withdrawn under the profile are left out entirely, with no reference and no count. A worker reads under the
exploratory profile, which has no review floor, so the withdrawn filter changes nothing there. The record under review
is always listed first. A record other than the reviewed one is named only by its ``public_ref``; it carries
``record_type`` and ``record_ref`` only when that pair was offered to the review.

The uncertainty ``u`` is the one the table's source states. The operator may name its kind in
``REFERENCE_ENTHALPY_UNCERTAINTY_KIND`` (ATcT states 95% confidence limits), and the reference object then carries it
as ``uncertainty_kind``; ``difference_in_u`` is a difference in units of that interval, not in standard deviations.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models.common import EnthalpyReferenceKind, MoleculeKind, SpeciesEntryStateKind, SubmissionRecordType
from app.db.models.species import Species, SpeciesEntry
from app.db.models.thermo import Thermo
from app.services.consistency import engine
from app.services.machine_review.agent.reference_table import (
    REASON_NOT_CONFIGURED,
    ReferenceRow,
    ReferenceTable,
    load_reference_table,
)
from app.services.scientific_read.common import fetch_review_badges, visible_statuses, withdrawn_under_profile
from app.services.scientific_read.reference_tier import split_reference
from app.services.thermo_selection.assessment import REPRESENTATION_ORDER, evaluate_representations
from app.services.thermo_selection.models import REFERENCE_TEMPERATURE_K

STATUS_OK = "ok"
STATUS_NOT_AVAILABLE = "not_available"

#: Most sibling records listed besides the reviewed one.
MAX_SIBLINGS = 20

_DIGITS = 6


def _unavailable(reason: str, **extra: Any) -> tuple[str, dict[str, Any]]:
    return STATUS_NOT_AVAILABLE, {"error": STATUS_NOT_AVAILABLE, "reason": reason, **extra}


def _resolve(session: Session, record_type: str, record_id: int) -> tuple[SpeciesEntry | None, Thermo | None]:
    """The species entry of the named record and, for a thermo pair, the reviewed thermo row."""
    if record_type == "thermo":
        thermo = session.get(Thermo, record_id)
        return (thermo.species_entry, thermo) if thermo is not None else (None, None)
    if record_type == "species_entry":
        return session.get(SpeciesEntry, record_id), None
    return None, None


def _visible_sibling_ids(session: Session, entry_id: int, *, exclude: int | None) -> list[int]:
    """Ids of the entry's thermo rows a default scientific read shows, in id order."""
    ids = list(session.scalars(select(Thermo.id).where(Thermo.species_entry_id == entry_id).order_by(Thermo.id)))
    badges = fetch_review_badges(session, record_type=SubmissionRecordType.thermo, record_ids=ids)
    scientific, _reference = split_reference(badges, ids)
    shown = visible_statuses(min_review_status=None, include_rejected=False, include_deprecated=False)
    scientific = [i for i in scientific if badges[i].status in shown]
    withdrawn = withdrawn_under_profile(session, SubmissionRecordType.thermo, scientific)
    return [i for i in scientific if i not in withdrawn and i != exclude]


def _load(session: Session, ids: list[int]) -> dict[int, Thermo]:
    rows = session.scalars(
        select(Thermo)
        .where(Thermo.id.in_(ids))
        .options(
            selectinload(Thermo.points),
            selectinload(Thermo.nasa),
            selectinload(Thermo.nasa9_intervals),
            selectinload(Thermo.wilhoit),
        )
    )
    return {row.id: row for row in rows}


def _representations(thermo: Thermo) -> list[dict[str, Any]] | None:
    """Every representation read at 298.15 K, or ``None`` when the engine is missing and nothing else answers."""
    try:
        return evaluate_representations(thermo)
    except engine.ConfigurationError:
        if thermo.h298_kj_mol is None:
            return None
        value, reason = engine.evaluate(thermo, "h298", REFERENCE_TEMPERATURE_K, "h")
        return [{"representation": "h298", "value_kj_mol": value, "reason": reason}]


def _states_stereo(entry: SpeciesEntry) -> bool:
    """Whether the entry names at least one stereo element's configuration (a token other than ``?`` and ``-``)."""
    descriptor = entry.stereo_descriptor
    return descriptor is not None and any(token not in ("?", "-") for token in descriptor.split(","))


def _not_comparable(public_ref: str, reason: str) -> dict[str, Any]:
    return {"public_ref": public_ref, "comparable": False, "reason": reason}


def _compare(thermo: Thermo, reference: ReferenceRow) -> dict[str, Any]:
    """One record's line: its H298 and the differences from ``reference``, or why it cannot be compared."""
    ref = thermo.public_ref
    phase_reason = engine.gas_state_reason(thermo, quantity="h")
    if phase_reason is not None:
        return _not_comparable(ref, phase_reason)
    if thermo.enthalpy_reference_kind is None:
        return _not_comparable(ref, "enthalpy_reference_not_stated")
    if thermo.enthalpy_reference_kind is not EnthalpyReferenceKind.formation_298k:
        return _not_comparable(ref, "enthalpy_reference_not_formation_298k")
    representations = _representations(thermo)
    if representations is None:
        return _not_comparable(ref, "engine_unavailable")
    answering = {r["representation"]: r["value_kj_mol"] for r in representations if r["value_kj_mol"] is not None}
    chosen = next((name for name in REPRESENTATION_ORDER if name in answering), None)
    if chosen is None:
        reason = next((r["reason"] for r in representations if r["reason"]), "no_h298_representation")
        return _not_comparable(ref, reason)
    value = float(answering[chosen])
    difference = value - reference.dfh_298k_kj_mol
    line: dict[str, Any] = {
        "public_ref": ref,
        "comparable": True,
        "representation": chosen,
        "h298_kj_mol": value,
        "scientific_origin": thermo.scientific_origin.value,
        "thermodynamic_target_kind": (
            thermo.thermodynamic_target_kind.value if thermo.thermodynamic_target_kind else None
        ),
        "difference_kj_mol": round(difference, _DIGITS),
    }
    if chosen == "h298" and thermo.h298_uncertainty_kj_mol is not None:
        line["uncertainty_kj_mol"] = thermo.h298_uncertainty_kj_mol
    u = reference.uncertainty_kj_mol
    if u is not None and u > 0:
        line["difference_in_u"] = round(difference / u, _DIGITS)
    else:
        line["difference_in_u"] = None
        line["u_reason"] = "reference_uncertainty_exact"
    return line


def _reference_object(row: ReferenceRow, uncertainty_kind: str | None) -> dict[str, Any]:
    reference: dict[str, Any] = {
        "dfh_298k_kj_mol": row.dfh_298k_kj_mol,
        "uncertainty_kj_mol": row.uncertainty_kj_mol,
        "uncertainty_exact": row.uncertainty_kj_mol is None,
        "temperature_k": REFERENCE_TEMPERATURE_K,
        "phase": "gas",
        "row_multiplicity_source": row.multiplicity_source,
    }
    if row.qualifier:
        reference["row_qualifier"] = row.qualifier
    if uncertainty_kind:
        reference["uncertainty_kind"] = uncertainty_kind
    return reference


def reference_enthalpy_payload(
    session: Session,
    *,
    record_type: str,
    record_id: int,
    offered: frozenset[tuple[str, str]],
    table: ReferenceTable,
    source_label: str,
    uncertainty_kind: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """``(status, payload)`` for the species entry of the named record.

    ``status`` is ``ok`` or ``not_available``; a ``not_available`` payload is ``{"error", "reason"}``. The payload of an
    ``ok`` result is ``source``, ``reference`` and ``records`` (and ``truncated`` with ``records_omitted`` when the
    sibling list was cut to its size limit).
    """
    entry, reviewed = _resolve(session, record_type, record_id)
    if entry is None:
        return _unavailable("record_not_found")
    species: Species = entry.species
    if species.kind is not MoleculeKind.molecule:
        return _unavailable("species_not_comparable")
    if entry.electronic_state_kind is not SpeciesEntryStateKind.ground:
        return _unavailable("excited_state_not_compared")
    if species.charge != 0:
        return _unavailable("charged_species_convention_not_stated")
    rows = table.lookup((species.identity_inchi_fixedh, species.charge, species.multiplicity, entry.isotope_key))
    if not rows:
        return _unavailable("no_reference_row")
    plain = [row for row in rows if not row.stereo and not row.nuclear_spin]
    if _states_stereo(entry):
        return _unavailable("stereo_not_compared")
    if not plain:
        stereo = any(row.stereo for row in rows)
        return _unavailable("stereo_not_compared" if stereo else "nuclear_spin_row_not_compared")
    if len(plain) > 1:
        return _unavailable("ambiguous_reference_rows", row_count=len(plain))
    reference = plain[0]

    shown = _visible_sibling_ids(session, entry.id, exclude=reviewed.id if reviewed is not None else None)
    kept, omitted = shown[:MAX_SIBLINGS], max(0, len(shown) - MAX_SIBLINGS)
    loaded = _load(session, kept)
    ordered = ([reviewed] if reviewed is not None else []) + [loaded[i] for i in kept if i in loaded]
    records = []
    for index, thermo in enumerate(ordered):
        line = _compare(thermo, reference)
        if reviewed is not None and index == 0:
            line["reviewed"] = True
        pair = ("thermo", str(thermo.id))
        if pair in offered:
            line["record_type"], line["record_ref"] = pair
        records.append(line)
    payload: dict[str, Any] = {
        "source": source_label,
        "reference": _reference_object(reference, uncertainty_kind),
        "records": records,
    }
    if omitted:
        payload["truncated"] = True
        payload["records_omitted"] = omitted
    return STATUS_OK, payload


def _is_id(ref: str) -> bool:
    """Whether ``ref`` is a plain integer id that fits a bigint column."""
    return ref.isascii() and ref.isdecimal() and len(ref) <= 18


def reference_enthalpy_targets(session: Session, offered: frozenset[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """One pair per species entry the review offers a thermo record or the species entry itself for.

    The result is the lookups TCKDB makes for the reviewer, one per species entry, since one lookup lists every thermo
    record of the entry. An entry with offered thermo records is named by its lowest offered thermo id; an offered
    species entry is named itself only when no offered thermo record belongs to it. Entries with a thermo pair come
    first, by entry id, then bare species entries by id. A ref that is not an integer, or that names no row, is skipped.
    """
    thermo_ids = sorted({int(ref) for kind, ref in offered if kind == "thermo" and _is_id(ref)})
    entry_ids = {int(ref) for kind, ref in offered if kind == "species_entry" and _is_id(ref)}
    lowest: dict[int, int] = {}
    if thermo_ids:
        for thermo_id, entry_id in session.execute(
            select(Thermo.id, Thermo.species_entry_id).where(Thermo.id.in_(thermo_ids)).order_by(Thermo.id)
        ):
            lowest.setdefault(entry_id, thermo_id)
    targets = [("thermo", str(lowest[entry_id])) for entry_id in sorted(lowest)]
    if entry_ids:
        existing = set(session.scalars(select(SpeciesEntry.id).where(SpeciesEntry.id.in_(entry_ids))))
        targets.extend(("species_entry", str(entry_id)) for entry_id in sorted(existing - lowest.keys()))
    return tuple(targets)


def _setting(settings_obj: Any, name: str) -> str:
    return (getattr(settings_obj, name, None) or "").strip()


def reference_enthalpy_configured(settings_obj: Any) -> bool:
    """Whether the operator set both the table path and the source label.

    The reviewer is offered the ``reference_enthalpy`` tool only then. Whether the file can be read is checked per call.
    """
    return bool(_setting(settings_obj, "reference_enthalpy_table_path")) and bool(
        _setting(settings_obj, "reference_enthalpy_table_source")
    )


def make_reference_enthalpy_provider(
    session_factory: Callable[[], Session],
    settings_obj: Any,
    offered: frozenset[tuple[str, str]],
) -> Callable[[str, str], tuple[str, dict[str, Any]]]:
    """The provider a :class:`~app.services.machine_review.agent.tools.ToolRegistry` calls for ``reference_enthalpy``.

    Each call reads the configured table (parsed once per file version), opens one short read session and rolls it back
    before returning, so no session is held across a model call. With the file unreadable, or the path or the source
    label unset, the result is ``not_available`` with a fixed reason; the worker offers the tool only when
    :func:`reference_enthalpy_configured` holds.
    """

    def provide(record_type: str, record_ref: str) -> tuple[str, dict[str, Any]]:
        source = _setting(settings_obj, "reference_enthalpy_table_source")
        uncertainty_kind = _setting(settings_obj, "reference_enthalpy_uncertainty_kind") or None
        table, reason = load_reference_table(getattr(settings_obj, "reference_enthalpy_table_path", None))
        if table is None:
            return _unavailable(reason or REASON_NOT_CONFIGURED)
        if not source:
            return _unavailable(REASON_NOT_CONFIGURED)
        try:
            record_id = int(record_ref)
        except ValueError:
            return _unavailable("record_not_found")
        with session_factory() as session:
            try:
                return reference_enthalpy_payload(
                    session,
                    record_type=record_type,
                    record_id=record_id,
                    offered=offered,
                    table=table,
                    source_label=source,
                    uncertainty_kind=uncertainty_kind,
                )
            finally:
                session.rollback()

    return provide


__all__ = [
    "MAX_SIBLINGS",
    "STATUS_NOT_AVAILABLE",
    "STATUS_OK",
    "make_reference_enthalpy_provider",
    "reference_enthalpy_configured",
    "reference_enthalpy_payload",
    "reference_enthalpy_targets",
]
