"""Bulk-export selection + closure core.

This module is the shared engine behind both export targets (native
NDJSON and CHEMKIN). It is deliberately HTTP-free so it can be unit
tested directly against a ``Session``.

Responsibilities:

1. **Seed resolution** — turn a :class:`SeedSelection` (explicit reaction
   refs, explicit species refs, a ``reaction_family`` filter, or the
   ``all`` escape hatch) into a set of ``reaction_entry`` ids and
   standalone ``species_entry`` ids.
2. **Closure** — pull in every participant ``species_entry`` of every
   selected reaction entry, so a mechanism is never emitted with a
   dangling species.
3. **No silent pick** — for each record kind (thermo, transport,
   kinetics) every qualifying record is exported, in display order (review
   status, newest deposition, id). A format that holds exactly one record per
   species or reaction (CHEMKIN) never picks on its own: :func:`resolve_single_records`
   takes the records the request names, and refuses with a structured 422 when
   more than one candidate remains. A request may name a stored ordering for
   thermo; it then orders the thermo candidates of each species that has several
   and none named (a tie in the first tier is still refused). Kinetics and
   transport are only ever named.
4. **Trust filter + gaps** — drop records below ``min_review_status``
   (default: approved-class). A species/reaction left with no qualifying
   value is recorded as a *gap*, never silently dropped, so a consumer
   knows the mechanism is incomplete.

The result is an in-memory :class:`ExportRecordSet` (used by the CHEMKIN
serializer, which needs the whole mechanism at once) plus a streaming
generator, :func:`iter_export_ndjson`, that yields one JSON object per
line without materializing the full mechanism.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session, selectinload

from app.api.error_contract import CodedValueError
from app.db.models.calculation import (
    Calculation,
    CalculationInputGeometry,
    CalculationOutputGeometry,
)
from app.db.models.common import (
    CalculationGeometryRole,
    CalculationType,
    KineticsModelKind,
    KineticsRepresentationRole,
    ReactionRole,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoModelKind,
)
from app.db.models.geometry import Geometry
from app.db.models.kinetics import Kinetics, KineticsBathGas, KineticsThirdBodyEfficiency
from app.db.models.literature import Literature
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
    ReactionFamily,
)
from app.db.models.record_review import RecordReview
from app.db.models.species import Species, SpeciesEntry
from app.db.models.statmech import Statmech, StatmechSourceCalculation
from app.db.models.thermo import (
    Thermo,
    ThermoNASA,
    ThermoNASA9Interval,
    ThermoPoint,
    ThermoWilhoit,
)
from app.db.models.transport import Transport, TransportSourceCalculation
from app.schemas.reads.scientific_common import REVIEW_RANK, RecordReviewBadge, verified_doi
from app.services.data_license import KINETICS, THERMO, TRANSPORT, RecordLicense, notices_for, record_licenses
from app.services.document_formats import ARCHIVE, DATASET_RELEASE, EXPORT, current_header
from app.services.export_license import LicenseTally
from app.services.frequency_geometry_linearity import (
    GeometryLinearity,
    classify_xyz_linearity,
)
from app.services.kinetics_plog_terms import plog_terms_of
from app.services.reaction_orientation import Sides, rate_orientation
from app.services.scientific_read.common import (
    fetch_review_badges,
    linked_evidence_predicate,
    visible_statuses,
    where_visible,
    withdrawn_flag,
    withdrawn_under_profile,
)
from app.services.scientific_read.export_withhold import WithheldBatcher
from app.services.scientific_read.handles import status_hidden_under_profile
from app.services.scientific_read.profile import (
    ResolvedReadProfile,
    current_read_profile,
)
from app.services.scientific_read.reference_tier import (
    INCLUDE_WITH,
    count_statuses,
    is_reference_tier,
    scientific_exists,
    selection_reference_block,
)
from app.services.selection_kernel import OrderingSpec
from app.services.thermo_selection.models import Decision

logger = logging.getLogger(__name__)

#: Schema tag for the selected scientific projection.  This is intentionally
#: distinct from the future ``tckdb.archive`` lossless archive contract.
EXPORT_FORMAT = current_header(EXPORT)

#: The ``reason_code`` of a gap whose every qualifying record is reference tier.
REASON_ONLY_REFERENCE_TIER = "only_reference_tier"

#: The ``reason_code`` of a gap whose every qualifying kinetics record is an additive component, one term of a sum.
REASON_ADDITIVE_COMPONENT = "additive_component_not_total_rate"

#: Hard cap on ``all`` exports (guards the "no silent bulk scan" posture).
DEFAULT_ALL_CAP = 50_000

#: Default trust floor, "approved-class": only records whose
#: review status is at or above ``approved`` are eligible; a lower value is
#: reported as a gap, not exported.
DEFAULT_MIN_REVIEW_STATUS = RecordReviewStatus.approved


def _projection_contract() -> dict:
    """Describe what the v0 export does and, critically, does not preserve."""
    return {
        "kind": "selected_scientific_projection",
        "lossless": False,
        "reingestible": False,
        "archive_schema": None,
        # Neither a citable release nor a recovery archive. Stated here so the
        # three formats can never be confused by a consumer holding only one
        # of them.
        "citable_release": False,
        "distinct_from": {
            "citable_release": current_header(DATASET_RELEASE),
            "recovery_archive": current_header(ARCHIVE),
        },
        "omits": [
            "unselected_candidates",
            "calculation_provenance",
            "raw_artifact_bytes",
            "review_event_history",
            "submission_and_actor_metadata",
            "record_families_outside_species_thermo_transport_reaction_kinetics",
        ],
    }


# ---------------------------------------------------------------------------
# Seed + result value objects
# ---------------------------------------------------------------------------


@dataclass
class SeedSelection:
    """A bulk-export seed. At least one field must be truthy.

    ``reaction_refs``   explicit ``reaction_entry`` or ``chem_reaction``
                        public refs (a chem-reaction ref expands to all of
                        its entries).
    ``species_refs``    explicit ``species_entry`` public refs, for a
                        species-only export.
    ``reaction_family`` a canonical reaction-family name filter.
    ``all_reactions``   export every reaction entry (curator-gated, capped).
    """

    reaction_refs: list[str] | None = None
    species_refs: list[str] | None = None
    reaction_family: str | None = None
    all_reactions: bool = False

    def is_empty(self) -> bool:
        return not (
            self.reaction_refs
            or self.species_refs
            or self.reaction_family
            or self.all_reactions
        )

    def to_manifest(self) -> dict:
        return {
            "reaction_refs": list(self.reaction_refs or []),
            "species_refs": list(self.species_refs or []),
            "reaction_family": self.reaction_family,
            "all_reactions": bool(self.all_reactions),
        }


@dataclass
class ExportGap:
    """A value the export could not state from a qualifying record.

    Either a record dropped for lack of a qualifying value, or a line that was
    written with a value assumed in place of one no record states (``kind`` and
    ``detail`` say which).
    """

    # thermo | transport | kinetics | kinetics_direction | kinetics_reversible | kinetics_units_assumed
    # | kinetics_additive_left_out | thermo_nasa | composition
    kind: str
    ref: str  # public ref of the species_entry / reaction_entry
    detail: str
    #: Why a record was left out, as a code: set with ``thermo_ref`` on a thermo record a mechanism file cannot hold,
    #: ``only_reference_tier`` on a subject whose every qualifying record is reference tier, and
    #: ``additive_component_not_total_rate`` for a term of a summed rate.
    reason_code: str | None = None
    thermo_ref: str | None = None  # public ref of the thermo record left out

    def to_dict(self) -> dict:
        out = {"kind": self.kind, "ref": self.ref, "detail": self.detail}
        if self.thermo_ref is not None:
            out["thermo_ref"] = self.thermo_ref
        if self.reason_code is not None:
            out["reason_code"] = self.reason_code
        return out


@dataclass
class ReferenceTally:
    """The reference-tier records an export left out, as distinct ``(record type, id)`` pairs.

    A record is counted once however many places it would have been written (a species' thermo copied onto every
    geometry row, a thermo reused across reactions).
    """

    seen: set[tuple[SubmissionRecordType, int]] = field(default_factory=set)

    def add(self, record_type: SubmissionRecordType, record_id: int) -> None:
        self.seen.add((record_type, record_id))

    def update(self, other: ReferenceTally) -> None:
        self.seen |= other.seen

    def discard(self, record_type: SubmissionRecordType, record_ids: Collection[int]) -> None:
        self.seen = {item for item in self.seen if item[0] is not record_type or item[1] not in record_ids}

    def discard_type(self, record_type: SubmissionRecordType) -> None:
        self.seen = {item for item in self.seen if item[0] is not record_type}

    def __len__(self) -> int:
        return len(self.seen)

    def block(self, include_reference: str) -> dict:
        """The ``reference_tier`` block of a manifest or summary (the shape of a selection's own block)."""
        return {**selection_reference_block(len(self.seen)), "include_reference": include_reference}


#: ``include_reference`` of the block: an export that cannot name a record, and one that can (CHEMKIN, Cantera).
NOT_APPLICABLE = "not_applicable"
NAMED_RECORDS = "named_records"


def keep_scientific(
    badges: Mapping[int, RecordReviewBadge],
    ids: Iterable[int],
    *,
    record_type: SubmissionRecordType,
    min_review_status: RecordReviewStatus | None,
    admit: Collection[int] = (),
    left_out: ReferenceTally | None = None,
) -> list[int]:
    """``ids`` without the reference-tier records (those in ``admit`` stay), in the given order.

    An export reads the whole population itself, so the wall's helpers are off on it; the stored basis on the badge
    decides. A record left out is counted in ``left_out`` when its status passes the request's own review options (the
    read profile's floor is not applied, as for every other count of the wall).
    """
    counted = count_statuses(
        include_rejected=False, include_deprecated=False, min_review_status=min_review_status
    )
    kept: list[int] = []
    for record_id in ids:
        badge = badges[record_id]
        if not badge.reference_tier or record_id in admit:
            kept.append(record_id)
        elif left_out is not None and badge.status in counted:
            left_out.add(record_type, record_id)
    return kept


@dataclass
class ReferenceFacts:
    """What a record that is reference tier states about itself, for a file that includes one named by the caller."""

    evidence_basis: str | None = None
    literature_ref: str | None = None
    literature_doi: str | None = None


@dataclass
class SelectedThermo:
    thermo: Thermo
    nasa: ThermoNASA | None
    points: list[ThermoPoint]
    model_kind: str  # nasa | nasa9 | wilhoit | points | scalar
    review_status: RecordReviewStatus
    nasa9_intervals: list[ThermoNASA9Interval] = field(default_factory=list)
    wilhoit: ThermoWilhoit | None = None
    #: Set by :func:`attach_licenses` once the record is selected; an export writes no record without it.
    license: RecordLicense | None = None
    #: Set by :func:`mark_reference_records` on a reference-tier record the caller named.
    reference: ReferenceFacts | None = None

    def to_dict(self) -> dict:
        d: dict = {
            "thermo_ref": self.thermo.public_ref,
            "review_status": self.review_status.value,
            "license": _license_block(self.license),
            "scientific_origin": self.thermo.scientific_origin.value,
            "model_kind": self.model_kind,
            "phase": self.thermo.phase.value if self.thermo.phase is not None else None,
            "reference_pressure_bar": self.thermo.reference_pressure_bar,
            "enthalpy_formation_0k_kj_mol": self.thermo.enthalpy_formation_0k_kj_mol,
            "enthalpy_formation_0k_uncertainty_kj_mol": self.thermo.enthalpy_formation_0k_uncertainty_kj_mol,
            "h298_uncertainty_kj_mol": self.thermo.h298_uncertainty_kj_mol,
            "s298_uncertainty_j_mol_k": self.thermo.s298_uncertainty_j_mol_k,
            "h298_kj_mol": self.thermo.h298_kj_mol,
            "s298_j_mol_k": self.thermo.s298_j_mol_k,
            "nasa": None,
            "nasa9": None,
            "wilhoit": None,
            "points": None,
        }
        if self.nasa is not None:
            d["nasa"] = {
                "t_low": self.nasa.t_low,
                "t_mid": self.nasa.t_mid,
                "t_high": self.nasa.t_high,
                # TCKDB convention (tckdb_schemas.thermo + read serialization):
                # a1..a7 = LOW-temperature coefficients, b1..b7 = HIGH.
                "high_coefficients": [
                    self.nasa.b1, self.nasa.b2, self.nasa.b3, self.nasa.b4,
                    self.nasa.b5, self.nasa.b6, self.nasa.b7,
                ],
                "low_coefficients": [
                    self.nasa.a1, self.nasa.a2, self.nasa.a3, self.nasa.a4,
                    self.nasa.a5, self.nasa.a6, self.nasa.a7,
                ],
            }
        if self.nasa9_intervals:
            d["nasa9"] = [
                {
                    "interval_index": iv.interval_index,
                    "t_min_k": iv.t_min_k,
                    "t_max_k": iv.t_max_k,
                    "a1": iv.a1, "a2": iv.a2, "a3": iv.a3,
                    "a4": iv.a4, "a5": iv.a5, "a6": iv.a6,
                    "a7": iv.a7, "a8": iv.a8, "a9": iv.a9,
                }
                for iv in self.nasa9_intervals
            ]
        if self.wilhoit is not None:
            w = self.wilhoit
            d["wilhoit"] = {
                "cp0_j_mol_k": w.cp0_j_mol_k,
                "cp_inf_j_mol_k": w.cp_inf_j_mol_k,
                "b_k": w.b_k,
                "a0": w.a0,
                "a1": w.a1,
                "a2": w.a2,
                "a3": w.a3,
                "h0_kj_mol": w.h0_kj_mol,
                "s0_j_mol_k": w.s0_j_mol_k,
            }
        if self.points:
            d["points"] = [
                {
                    "temperature_k": p.temperature_k,
                    "cp_j_mol_k": p.cp_j_mol_k,
                    "h_kj_mol": p.h_kj_mol,
                    "s_j_mol_k": p.s_j_mol_k,
                    "g_kj_mol": p.g_kj_mol,
                }
                for p in self.points
            ]
        return d


@dataclass
class SelectedTransport:
    transport: Transport
    review_status: RecordReviewStatus
    license: RecordLicense | None = None
    reference: ReferenceFacts | None = None

    def to_dict(self) -> dict:
        t = self.transport
        return {
            "transport_ref": t.public_ref,
            "review_status": self.review_status.value,
            "license": _license_block(self.license),
            "scientific_origin": t.scientific_origin.value,
            "sigma_angstrom": t.sigma_angstrom,
            "epsilon_over_k_k": t.epsilon_over_k_k,
            "dipole_debye": t.dipole_debye,
            "polarizability_angstrom3": t.polarizability_angstrom3,
            "rotational_relaxation": t.rotational_relaxation,
        }


def _license_block(lic: RecordLicense | None) -> dict | None:
    return None if lic is None else lic.as_block()


def _enum_value(x):
    """Return ``x.value`` for an enum, or ``None`` (several columns are nullable)."""
    return x.value if x is not None else None


@dataclass
class SelectedKinetics:
    kinetics: Kinetics
    review_status: RecordReviewStatus
    license: RecordLicense | None = None
    reference: ReferenceFacts | None = None

    def to_dict(self) -> dict:
        # Field names and block shapes mirror the reaction-kinetics read
        # surface EXACTLY: ``KineticsRecord`` +
        # ``PlogEntryBlock``/``ChebyshevBlock``/``FalloffBlock``/
        # ``ThirdBodyEfficiencyBlock`` in app/schemas/reads/scientific_kinetics.py
        # and the block builders in scientific_read/kinetics.py
        # (``_plog_blocks`` / ``_chebyshev_block`` / ``_falloff_block`` /
        # ``_third_body_blocks``). Keep the two surfaces in sync when either
        # changes so the export never silently drops a kinetics form.
        #
        # The relationships read below (``arrhenius_entries``, ``plog_entries``,
        # ``chebyshev``, ``falloff``, ``third_body_efficiencies`` +
        # ``collider_species``) are eager-loaded in ``_build_reaction_record``;
        # this method is session-less, so it must never trigger a lazy load.
        k = self.kinetics
        return {
            "kinetics_ref": k.public_ref,
            "review_status": self.review_status.value,
            "license": _license_block(self.license),
            "scientific_origin": k.scientific_origin.value,
            "model_kind": k.model_kind.value,
            "representation_role": _enum_value(k.representation_role),
            "direction": _enum_value(k.direction),
            "reversible": k.reversible,
            # Scalar modified-Arrhenius params. Null for multi_arrhenius /
            # chebyshev rows (their rate lives entirely in the children).
            "a": k.a,
            "a_units": _enum_value(k.a_units),
            "n": k.n,
            "t0_k": k.t0_k,
            "ea_kj_mol": k.ea_kj_mol,
            "tmin_k": k.tmin_k,
            "tmax_k": k.tmax_k,
            "degeneracy": k.degeneracy,
            "degeneracy_convention": k.degeneracy_convention.value,
            "tunneling_model": _enum_value(k.tunneling_model),
            "a_uncertainty": k.a_uncertainty,
            "a_uncertainty_kind": _enum_value(k.a_uncertainty_kind),
            "n_uncertainty": k.n_uncertainty,
            "ea_uncertainty_kj_mol": k.ea_uncertainty_kj_mol,
            # Third-body / pressure-dependent scalars + child blocks. Each is
            # empty/None for a plain scalar-Arrhenius record.
            "is_third_body": k.is_third_body,
            "pressure_context": _enum_value(k.pressure_context),
            "pressure_bar": k.pressure_bar,
            "multi_arrhenius": self._multi_arrhenius(),
            "plog_entries": self._plog_entries(),
            "plog_terms": self._plog_terms(),
            "chebyshev": self._chebyshev(),
            "falloff": self._falloff(),
            "third_body_efficiencies": self._third_body_efficiencies(),
            "bath_gas": self._bath_gas(),
        }

    def _multi_arrhenius(self) -> list[dict] | None:
        """Sum-of-Arrhenius terms (mirrors read ``MultiArrheniusTerm``)."""
        entries = self.kinetics.arrhenius_entries  # ORM order_by entry_index
        if not entries:
            return None
        return [
            {
                "entry_index": e.entry_index,
                "A": e.a,
                "A_units": _enum_value(e.a_units),
                "n": e.n,
                "Ea_kj_mol": e.ea_kj_mol,
            }
            for e in entries
        ]

    def _plog_entries(self) -> list[dict] | None:
        """PLOG pressure entries (mirrors read ``PlogEntryBlock``)."""
        entries = self.kinetics.plog_entries  # ORM order_by term_index, entry_index
        if not entries or self.kinetics.model_kind == KineticsModelKind.multi_plog:
            return None
        return [self._plog_entry(pe) for pe in entries]

    @staticmethod
    def _plog_entry(pe) -> dict:
        return {
            "entry_index": pe.entry_index,
            "pressure_bar": pe.pressure_bar,
            "A": pe.a,
            "A_units": _enum_value(pe.a_units),
            "n": pe.n,
            "Ea_kj_mol": pe.ea_kj_mol,
        }

    def _plog_terms(self) -> list[dict] | None:
        """The terms of a ``multi_plog`` record (mirrors read ``PlogTermBlock``)."""
        if self.kinetics.model_kind != KineticsModelKind.multi_plog or not self.kinetics.plog_entries:
            return None
        return [
            {"term_index": term_index, "entries": [self._plog_entry(pe) for pe in entries]}
            for term_index, entries in plog_terms_of(self.kinetics.plog_entries)
        ]

    def _chebyshev(self) -> dict | None:
        """Chebyshev k(T,P) surface (mirrors read ``ChebyshevBlock``)."""
        cb = self.kinetics.chebyshev
        if cb is None:
            return None
        return {
            "n_temperature": cb.n_temperature,
            "n_pressure": cb.n_pressure,
            "tmin_k": cb.tmin_k,
            "tmax_k": cb.tmax_k,
            "pmin_bar": cb.pmin_bar,
            "pmax_bar": cb.pmax_bar,
            "coefficients": cb.coefficients,
        }

    def _falloff(self) -> dict | None:
        """Falloff low-P Arrhenius + broadening (mirrors read ``FalloffBlock``)."""
        fo = self.kinetics.falloff
        if fo is None:
            return None
        return {
            "kind": self.kinetics.model_kind.value,
            "low_A": fo.low_a,
            "low_A_units": _enum_value(fo.low_a_units),
            "low_n": fo.low_n,
            "low_Ea_kj_mol": fo.low_ea_kj_mol,
            "troe_alpha": fo.troe_alpha,
            "troe_t3": fo.troe_t3,
            "troe_t1": fo.troe_t1,
            "troe_t2": fo.troe_t2,
            "sri_a": fo.sri_a,
            "sri_b": fo.sri_b,
            "sri_c": fo.sri_c,
            "sri_d": fo.sri_d,
            "sri_e": fo.sri_e,
        }

    def _third_body_efficiencies(self) -> list[dict] | None:
        """Per-collider efficiencies (mirrors read ``ThirdBodyEfficiencyBlock``).

        The collider is exposed as its species ``public_ref``, never the raw
        PK. Sorted by ``collider_ref`` for a deterministic order, matching the
        read builder ``_third_body_blocks``.
        """
        tbes = self.kinetics.third_body_efficiencies
        if not tbes:
            return None
        blocks = [
            {
                "collider_ref": tb.collider_species.public_ref,
                "efficiency": tb.efficiency,
            }
            for tb in tbes
        ]
        blocks.sort(key=lambda b: b["collider_ref"])
        return blocks

    def _bath_gas(self) -> list[dict] | None:
        """The stated bath gas (mirrors read ``KineticsBathGasBlock``), sorted by entry ref."""
        components = self.kinetics.bath_gases
        if not components:
            return None
        blocks = [
            {"species_entry_ref": bg.species_entry.public_ref, "mole_fraction": bg.mole_fraction}
            for bg in components
        ]
        blocks.sort(key=lambda b: b["species_entry_ref"])
        return blocks


@dataclass
class LinearityWitness:
    """A stated linearity and the record that states it.

    ``source_kind`` is ``calculation_geometry`` (``source_ref`` is the ``calc_``
    ref of a calculation the transport cites, whose own geometry is collinear
    or not) or ``statmech`` (``source_ref`` is the ref of a linked statmech
    record).
    """

    is_linear: bool
    source_kind: str
    source_ref: str

    def to_dict(self) -> dict:
        return {"kind": self.source_kind, "ref": self.source_ref}


@dataclass
class LinearityConflict:
    """Linked records that state opposite linearity for one transport.

    ``source_kind`` is as on :class:`LinearityWitness`; ``refs`` names the
    disagreeing records (``calc_`` refs or statmech refs), sorted. A conflict
    is not settled by a later source: the export writes the assumed value and
    says so.
    """

    source_kind: str
    refs: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"kind": self.source_kind, "refs": list(self.refs)}


@dataclass
class SpeciesExportRecord:
    species_entry: SpeciesEntry
    species: Species
    linearity: LinearityWitness | None
    thermos: list[SelectedThermo] = field(default_factory=list)
    transports: list[SelectedTransport] = field(default_factory=list)
    linearity_conflict: LinearityConflict | None = None

    @property
    def is_linear(self) -> bool | None:
        """Linearity from the transport's own witness; ``None`` when unstated."""
        return None if self.linearity is None else self.linearity.is_linear

    def to_ndjson(self) -> dict:
        se = self.species_entry
        sp = self.species
        return {
            "record_type": "species",
            "species_ref": sp.public_ref,
            "species_entry_ref": se.public_ref,
            "smiles": sp.smiles,
            "inchi_key": sp.inchi_key,
            "charge": sp.charge,
            "multiplicity": sp.multiplicity,
            "is_linear": self.is_linear,
            "is_linear_source": (
                None if self.linearity is None else self.linearity.to_dict()
            ),
            "is_linear_conflict": (
                None if self.linearity_conflict is None else self.linearity_conflict.to_dict()
            ),
            "thermos": [t.to_dict() for t in self.thermos],
            "transports": [t.to_dict() for t in self.transports],
        }


@dataclass
class ReactionExportRecord:
    reaction_entry: ReactionEntry
    reaction: ChemReaction
    reaction_family: str | None
    reactant_refs: list[str]
    product_refs: list[str]
    kinetics: list[SelectedKinetics] = field(default_factory=list)

    def to_ndjson(self) -> dict:
        sides = Sides(tuple(self.reactant_refs), tuple(self.product_refs))
        return {
            "record_type": "reaction",
            "reaction_ref": self.reaction.public_ref,
            "reaction_entry_ref": self.reaction_entry.public_ref,
            "reaction_family": self.reaction_family,
            "reactants": list(self.reactant_refs),
            "products": list(self.product_refs),
            "kinetics": [
                {
                    **k.to_dict(),
                    "rate_orientation": rate_orientation(
                        sides, k.kinetics.direction, reaction_entry_ref=self.reaction_entry.public_ref
                    ).model_dump(mode="json"),
                }
                for k in self.kinetics
            ],
        }


def licenses_for_seed(
    session: Session, *, species_entry_ids: Collection[int], reaction_entry_ids: Collection[int]
) -> dict[tuple[str, int], RecordLicense]:
    """The licence of every thermo and transport record of the species entries and every kinetics record of the
    reaction entries, in one pass: a superset of what an export selects from them."""
    roots: list[tuple[str, int]] = []
    if species_entry_ids:
        ids = list(species_entry_ids)
        roots += [(THERMO, i) for i in session.scalars(select(Thermo.id).where(Thermo.species_entry_id.in_(ids)))]
        roots += [(TRANSPORT, i) for i in session.scalars(select(Transport.id).where(Transport.species_entry_id.in_(ids)))]
    if reaction_entry_ids:
        ids = list(reaction_entry_ids)
        roots += [(KINETICS, i) for i in session.scalars(select(Kinetics.id).where(Kinetics.reaction_entry_id.in_(ids)))]
    return record_licenses(session, roots)


def streamed_roots(
    session: Session,
    roots: Collection[tuple[str, int]],
    *,
    min_review_status: RecordReviewStatus | None,
    profile: ResolvedReadProfile | None,
    left_out: ReferenceTally | None = None,
) -> list[tuple[str, int]]:
    """The ``roots`` an export writes: those whose review status passes :func:`select_candidate_ids`' rule and that
    are not reference tier (:func:`keep_scientific`; the ones it leaves out are counted in ``left_out``).

    Reads the badges of each record type in one query.
    """
    visible = _export_visible_statuses(min_review_status, profile)
    by_type: dict[str, list[int]] = {}
    for kind, record_id in roots:
        by_type.setdefault(kind, []).append(record_id)
    kept: list[tuple[str, int]] = []
    for kind, ids in by_type.items():
        record_type = SubmissionRecordType(kind)
        badges = fetch_review_badges(session, record_type=record_type, record_ids=ids)
        scientific = keep_scientific(
            badges, ids, record_type=record_type, min_review_status=min_review_status, left_out=left_out
        )
        shown = [i for i in scientific if badges[i].status in visible]
        withdrawn = withdrawn_under_profile(session, record_type, shown, profile=profile)
        kept += [(kind, i) for i in shown if i not in withdrawn]
    return kept


def attach_licenses(
    lookup: dict[tuple[str, int], RecordLicense],
    species_records: Collection[SpeciesExportRecord],
    reaction_records: Collection[ReactionExportRecord],
) -> None:
    """Give every selected record its licence. A record the lookup does not hold is an error, never a default."""
    for sr in species_records:
        for t in sr.thermos:
            t.license = lookup[(THERMO, t.thermo.id)]
        for tr in sr.transports:
            tr.license = lookup[(TRANSPORT, tr.transport.id)]
    for rr in reaction_records:
        for k in rr.kinetics:
            k.license = lookup[(KINETICS, k.kinetics.id)]


def tally_licenses(
    species_records: Collection[SpeciesExportRecord], reaction_records: Collection[ReactionExportRecord]
) -> LicenseTally:
    """The licences of every record the two lists hold."""
    tally = LicenseTally()
    for sr in species_records:
        for record in (*sr.thermos, *sr.transports):
            tally.add(record.license)
    for rr in reaction_records:
        for k in rr.kinetics:
            tally.add(k.license)
    return tally


@dataclass(frozen=True)
class ThermoOrderingDecision:
    """What a stored ordering decided over one species' thermo candidates, and the candidates it did not rank."""

    decision: Decision
    #: One entry per candidate left out before ranking: its ref and the reasons (the format cannot write it, or the
    #: named record-level eligibility default that excludes it).
    not_ranked: list[dict] = field(default_factory=list)


@dataclass
class ExportRecordSet:
    seed: SeedSelection
    min_review_status: RecordReviewStatus | None
    generated_at: datetime
    read_profile: ResolvedReadProfile | None = None
    species_records: list[SpeciesExportRecord] = field(default_factory=list)
    reaction_records: list[ReactionExportRecord] = field(default_factory=list)
    gaps: list[ExportGap] = field(default_factory=list)
    #: ``all_matching`` (every qualifying record is present) or ``named`` (a single-record format: the request named them,
    #: or, for thermo, named a stored ordering that decided them).
    records_mode: str = "all_matching"
    #: The reference-tier records left out, and what ``include_reference`` means to this export.
    reference_tally: ReferenceTally = field(default_factory=ReferenceTally)
    include_reference: str = NOT_APPLICABLE
    #: The stored ordering the request named for thermo (a mechanism format only); ``None`` when it named none.
    thermo_ordering: OrderingSpec | None = None
    #: One entry per species whose thermo the named ordering decided, in the order the species are written.
    thermo_ordering_decisions: list[dict] = field(default_factory=list)

    def manifest(self) -> dict:
        # The resolved read profile is captured eagerly at build time rather
        # than read lazily here: this manifest can be emitted from inside a
        # streaming generator that outlives the request-scoped context the
        # profile lives in.
        resolved = self.read_profile or current_read_profile()
        tally = tally_licenses(self.species_records, self.reaction_records)
        manifest = {
            "record_type": "manifest",
            "format": EXPORT_FORMAT,
            "license_counts": tally.counts,
            "license_notices": tally.notices,
            "contract": _projection_contract(),
            # Echoed in every dataset manifest, exactly as in every scientific
            # response, so a consumer never has to guess which contract the
            # bytes were produced under.
            "profile": resolved.profile.value,
            "profile_recommendation": resolved.recommendation.value,
            "profile_release_ref": resolved.release_ref,
            "generated_at": self.generated_at.isoformat(),
            "seed": self.seed.to_manifest(),
            "records": self.records_mode,
            "min_review_status": (
                self.min_review_status.value
                if self.min_review_status is not None
                else None
            ),
            "reference_tier": self.reference_tally.block(self.include_reference),
            "counts": {
                "species": len(self.species_records),
                "reactions": len(self.reaction_records),
                "gaps": len(self.gaps),
            },
            "gaps": [g.to_dict() for g in self.gaps],
        }
        if self.thermo_ordering is not None:
            # A list of dicts, not a dict keyed by ref: the curated document withhold cannot place a ref used as a key.
            manifest["thermo_ordering"] = {
                "ordering_ref": self.thermo_ordering.ref,
                "name": self.thermo_ordering.name,
                "version": self.thermo_ordering.version,
                "rules_digest": self.thermo_ordering.rules_digest,
                "decisions": list(self.thermo_ordering_decisions),
            }
        return manifest

    def iter_ndjson_lines(self) -> Iterator[str]:
        """Yield JSON strings (no trailing newline) for a materialized set.

        Order: manifest, then species, then reactions. Deterministic for a
        fixed snapshot (records are ordered by id at build time).
        """
        yield _dumps(self.manifest())
        for sr in self.species_records:
            yield _dumps(sr.to_ndjson())
        for rr in self.reaction_records:
            yield _dumps(rr.to_ndjson())


def tally_records(tally: LicenseTally, record: SpeciesExportRecord | ReactionExportRecord) -> None:
    """Add the licence of every record one export record holds."""
    if isinstance(record, SpeciesExportRecord):
        for held in (*record.thermos, *record.transports):
            tally.add(held.license)
    else:
        for k in record.kinetics:
            tally.add(k.license)


def _dumps(obj: dict) -> str:
    # ``sort_keys`` gives byte-stable output for the same data snapshot.
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Seed resolution + closure
# ---------------------------------------------------------------------------


def resolve_seed(
    session: Session, seed: SeedSelection, *, all_cap: int
) -> tuple[list[int], list[int]]:
    """Resolve a seed to ``(reaction_entry_ids, standalone_species_entry_ids)``.

    :raises ValueError: 422 when a ref does not resolve or the ``all`` cap
        is exceeded.
    """
    if seed.is_empty():
        raise ValueError(
            "export_seed_empty: supply reaction_refs, species_refs, "
            "reaction_family, or all_reactions"
        )

    reaction_entry_ids: set[int] = set()
    species_entry_ids: set[int] = set()

    for ref in seed.reaction_refs or []:
        re_id = session.scalar(
            select(ReactionEntry.id).where(ReactionEntry.public_ref == ref)
        )
        if re_id is not None:
            reaction_entry_ids.add(re_id)
            continue
        cr_id = session.scalar(
            select(func.coalesce(ChemReaction.merged_into_chem_reaction_id, ChemReaction.id)).where(
                ChemReaction.public_ref == ref  # a merged-away reaction stands for the one it was merged into
            )
        )
        if cr_id is not None:
            entry_ids = session.scalars(
                select(ReactionEntry.id).where(ReactionEntry.reaction_id == cr_id)
            ).all()
            reaction_entry_ids.update(entry_ids)
            continue
        raise ValueError(f"export_seed_unresolved: reaction ref not found: {ref!r}")

    if seed.reaction_family:
        family_entry_ids = session.scalars(
            select(ReactionEntry.id)
            .join(ChemReaction, ChemReaction.id == ReactionEntry.reaction_id)
            .join(
                ReactionFamily,
                ReactionFamily.id == ReactionEntry.reaction_family_id,
            )
            .where(ReactionFamily.name == seed.reaction_family, ChemReaction.merged_into_chem_reaction_id.is_(None))
        ).all()
        reaction_entry_ids.update(family_entry_ids)

    if seed.all_reactions:
        all_ids = session.scalars(
            select(ReactionEntry.id)
            .join(ChemReaction, ChemReaction.id == ReactionEntry.reaction_id)
            .where(ChemReaction.merged_into_chem_reaction_id.is_(None))
        ).all()
        if len(all_ids) > all_cap:
            # A relationship code, published cap-only.
            #
            # ``len(all_ids)`` is an unfiltered ``SELECT`` over
            # ``reaction_entry``: it is the total number of reaction
            # entries TCKDB holds. That is the enumeration signal that
            # rules out sequential integer primary keys as public
            # identifiers -- the total count of objects, and, polled over
            # time, roughly the upload schedule. ``all=true`` is by
            # construction the one request whose size the caller did not
            # state, so echoing the count back is not echoing their own
            # request: it is answering a census question nothing else
            # answers.
            #
            # The cap is TCKDB's own configuration and is published, so
            # a client still learns what would have to change. The count
            # is logged and appears in neither ``context`` nor
            # ``detail`` -- ``detail`` is published too, and leaving it
            # there would make the ``context`` omission decorative.
            logger.info(
                "export refused as export_all_cap_exceeded; %d reaction "
                "entries against a cap of %d",
                len(all_ids),
                all_cap,
            )
            raise CodedValueError(
                "export_all_cap_exceeded",
                "refusing to export every reaction entry: the corpus is "
                f"larger than the export cap of {all_cap}",
                context={"cap": all_cap, "record_type": "reaction_entry"},
            )
        reaction_entry_ids.update(all_ids)

    for ref in seed.species_refs or []:
        se_id = session.scalar(
            select(func.coalesce(SpeciesEntry.merged_into_species_entry_id, SpeciesEntry.id)).where(
                SpeciesEntry.public_ref == ref  # a merged-away entry stands for the one it was merged into
            )
        )
        if se_id is None:
            raise ValueError(
                f"export_seed_unresolved: species ref not found: {ref!r}"
            )
        species_entry_ids.add(se_id)

    return sorted(reaction_entry_ids), sorted(species_entry_ids)


def _closure_species_entry_ids(
    session: Session, reaction_entry_ids: list[int]
) -> dict[int, list[ReactionEntryStructureParticipant]]:
    """Return ``{reaction_entry_id: [structure participants]}``.

    The set of participant ``species_entry`` ids across all values is the
    closure that must accompany the exported reactions.
    """
    if not reaction_entry_ids:
        return {}
    rows = session.scalars(
        select(ReactionEntryStructureParticipant)
        .where(
            ReactionEntryStructureParticipant.reaction_entry_id.in_(
                reaction_entry_ids
            )
        )
        .order_by(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            ReactionEntryStructureParticipant.participant_index,
        )
    ).all()
    grouped: dict[int, list[ReactionEntryStructureParticipant]] = {
        re_id: [] for re_id in reaction_entry_ids
    }
    for row in rows:
        grouped[row.reaction_entry_id].append(row)
    return grouped


# ---------------------------------------------------------------------------
# Per-record selection helpers (reuse the read-time policy)
# ---------------------------------------------------------------------------


def _export_visible_statuses(
    min_review_status: RecordReviewStatus | None, profile: ResolvedReadProfile | None
) -> set[RecordReviewStatus]:
    """The review statuses an export writes: the request's floor, narrowed by the read profile.

    The floor is applied from the explicit ``profile`` as well, so a stream consumed after the request context is gone
    still selects only what the profile shows (``visible_statuses`` reads the context variable).
    """
    visible = visible_statuses(
        min_review_status=min_review_status,
        include_rejected=False,
        include_deprecated=False,
    )
    floor_profile = profile if profile is not None else current_read_profile()
    return {s for s in visible if not status_hidden_under_profile(s, profile=floor_profile)}


def select_candidate_ids(
    session: Session,
    *,
    model,
    parent_column,
    parent_id: int,
    record_type: SubmissionRecordType,
    min_review_status: RecordReviewStatus | None,
    profile: ResolvedReadProfile | None = None,
    left_out: ReferenceTally | None = None,
    admit: Collection[int] = (),
) -> tuple[list[int], dict[int, RecordReviewStatus]]:
    """Return every trust-filtered candidate id for one parent, in display order.

    A reference-tier record is never a candidate (:func:`keep_scientific`), under either profile and whether or not the
    request's context applies the wall: ``left_out`` counts the ones it dropped, and ``admit`` lists the ids of
    reference-tier records the caller named, which stay.

    ``profile`` is the read profile whose review floor applies. Callers that run inside a streaming generator pass
    the one they captured while the request was alive: the context variable cannot be trusted there. ``None`` reads
    the request's profile (fine for eager callers).

    Mirrors ``species_transport.get_species_transport``: fetch candidate
    ids + created_at, filter by visibility, order by review rank, newest
    deposition, id. Nothing is picked here. The default trust posture never
    surfaces rejected/deprecated here — export is a clean-by-default artifact.
    """
    withdrawn_column = withdrawn_flag(model.id, record_type, profile=profile)
    columns = [model.id, model.created_at] + ([withdrawn_column] if withdrawn_column is not None else [])
    rows = session.execute(select(*columns).where(parent_column == parent_id)).all()
    if not rows:
        return [], {}
    created_at = {r.id: r.created_at for r in rows}
    withdrawn = {r.id for r in rows if withdrawn_column is not None and r.withdrawn_source}
    ids = [r.id for r in rows]
    badges = fetch_review_badges(
        session, record_type=record_type, record_ids=ids
    )
    visible = _export_visible_statuses(min_review_status, profile)
    scientific = keep_scientific(
        badges, ids, record_type=record_type, min_review_status=min_review_status, admit=admit, left_out=left_out
    )
    visible_ids = [i for i in scientific if badges[i].status in visible]
    visible_ids = [i for i in visible_ids if i not in withdrawn]
    if not visible_ids:
        return [], {}
    review_by = {i: badges[i].status for i in visible_ids}
    ranked = sorted(
        visible_ids,
        key=lambda i: (REVIEW_RANK[review_by[i]], -created_at[i].timestamp(), -i),
    )
    return ranked, {i: badges[i].status for i in ranked}


#: Stored ``thermo.model_kind`` → export ``model_kind`` vocab. Like the read
#: service (``scientific_read/thermo.py``) the stored column wins when present;
#: the legacy-NULL fallback in ``_classify_export_kind`` is a local fit-first
#: order that differs cosmetically from the read service's derivation but is
#: equivalent under the one-fit-per-record upload invariant. The export vocab
#: keeps the legacy "nasa"/"points"/"scalar" tokens and adds "nasa9"/"wilhoit".
_STORED_KIND_TO_EXPORT: dict[ThermoModelKind, str] = {
    ThermoModelKind.nasa7: "nasa",
    ThermoModelKind.nasa9: "nasa9",
    ThermoModelKind.wilhoit: "wilhoit",
    ThermoModelKind.tabulated: "points",
    ThermoModelKind.scalar: "scalar",
}


def _classify_export_kind(
    thermo: Thermo,
    *,
    has_nasa: bool,
    has_nasa9: bool,
    has_wilhoit: bool,
    has_points: bool,
) -> str:
    """Classify the export ``model_kind`` for one thermo record.

    Prefer the stored ``thermo.model_kind`` column when non-NULL (mapped to
    the export vocab). When it is NULL (legacy rows the backfill could not
    classify), derive with fit-precedence so a real fit is never lost:
    nasa9 → wilhoit → nasa → points → scalar.
    """
    if thermo.model_kind is not None:
        return _STORED_KIND_TO_EXPORT[thermo.model_kind]
    if has_nasa9:
        return "nasa9"
    if has_wilhoit:
        return "wilhoit"
    if has_nasa:
        return "nasa"
    if has_points:
        return "points"
    return "scalar"


def _load_selected_thermos(
    session: Session,
    chosen: list[int],
    status_by_id: dict[int, RecordReviewStatus],
) -> list[SelectedThermo]:
    out: list[SelectedThermo] = []
    for tid in chosen:
        thermo = session.get(Thermo, tid)
        if thermo is None:  # pragma: no cover - race with delete
            continue
        nasa = session.get(ThermoNASA, tid)
        nasa9_intervals = list(
            session.scalars(
                select(ThermoNASA9Interval)
                .where(ThermoNASA9Interval.thermo_id == tid)
                .order_by(ThermoNASA9Interval.interval_index)
            ).all()
        )
        wilhoit = session.get(ThermoWilhoit, tid)
        points = list(
            session.scalars(
                select(ThermoPoint).where(ThermoPoint.thermo_id == tid)
            ).all()
        )
        kind = _classify_export_kind(
            thermo,
            has_nasa=nasa is not None,
            has_nasa9=bool(nasa9_intervals),
            has_wilhoit=wilhoit is not None,
            has_points=bool(points),
        )
        out.append(
            SelectedThermo(
                thermo=thermo,
                nasa=nasa,
                points=points,
                nasa9_intervals=nasa9_intervals,
                wilhoit=wilhoit,
                model_kind=kind,
                review_status=status_by_id[tid],
            )
        )
    return out


#: Statmech source-calculation roles that fix the geometry the record's rigid
#: rotor is built on. A scan or composite calculation moves the geometry and an
#: ``sp`` calculation only evaluates one, so none of those states what the
#: equilibrium structure is.
_STATMECH_GEOMETRY_ROLES = (StatmechCalculationRole.opt, StatmechCalculationRole.freq)


def _calculation_geometry_texts(
    session: Session, calculation_id: int, calculation_type: CalculationType
) -> list[str]:
    """The XYZ text that states the molecule's own structure, by calculation type.

    * ``opt``: its *final output* geometry. Its input is only a guess (a linear
      starting structure says nothing about where the optimisation ended).
    * ``freq`` and ``sp``: the *input* geometry, the structure the calculation
      was run on.
    * anything else (``scan``, ``irc``, ``path_search``, ``composite``,
      ``conf``): no text. Those calculations move the geometry or evaluate a
      composite, so none of their geometries is the equilibrium structure.
    """
    if calculation_type is CalculationType.opt:
        return list(
            session.scalars(
                select(Geometry.xyz_text)
                .join(
                    CalculationOutputGeometry,
                    CalculationOutputGeometry.geometry_id == Geometry.id,
                )
                .where(
                    CalculationOutputGeometry.calculation_id == calculation_id,
                    CalculationOutputGeometry.role == CalculationGeometryRole.final,
                    Geometry.xyz_text.is_not(None),
                )
                .order_by(CalculationOutputGeometry.output_order)
            ).all()
        )
    if calculation_type in (CalculationType.freq, CalculationType.sp):
        return list(
            session.scalars(
                select(Geometry.xyz_text)
                .join(
                    CalculationInputGeometry,
                    CalculationInputGeometry.geometry_id == Geometry.id,
                )
                .where(
                    CalculationInputGeometry.calculation_id == calculation_id,
                    Geometry.xyz_text.is_not(None),
                )
                .order_by(CalculationInputGeometry.input_order)
            ).all()
        )
    return []


def _transport_linearity_witness(
    session: Session,
    species_entry_id: int,
    transport_id: int,
    *,
    profile: ResolvedReadProfile | None = None,
) -> tuple[LinearityWitness | None, LinearityConflict | None]:
    """The attributed statement of the selected transport's linearity, if any.

    Used for the CHEMKIN transport geometry index. A value is only ever taken
    from a record the transport itself links to, and the answer names that
    record, so the export is the same whatever order records were deposited in.
    Sources, in order:

    1. A calculation the transport cites (``transport_source_calculation``, any
       role) whose own structure :func:`classify_xyz_linearity` sorts as linear
       or bent (see :func:`_calculation_geometry_texts` for which geometry of
       which calculation type counts). Near-linear (undetermined) geometries say
       nothing.
    2. A scientific statmech record of the same species entry that cites one of
       those calculations as an ``opt`` or ``freq`` source and states
       ``is_linear``. A reference-tier statmech is never a witness, under any
       profile.

    Within a source, records that disagree are a *conflict*, returned as such
    and not settled by the next source: a statmech value must not decide a
    disagreement between the transport's own geometries. Never a sibling
    statmech record the transport does not link to. Returns ``(None, None)``
    when neither source states it.

    **Withheld records are not witnesses.** The answer names its source, and the
    source can be a calculation or statmech record the evidence rule withholds
    (rejected or deprecated under ``curated``). Such a record is left
    out before anything is derived from it, so neither its ref nor the linearity
    it states reaches the export. A source that is merely unreviewed is linked
    evidence of the transport and is a witness. ``profile`` is the read profile
    whose rule applies (a streaming caller passes the one it captured); ``None``
    reads the request's. Under the exploratory profile nothing is left out.
    """
    floor_profile = profile if profile is not None else current_read_profile()
    # The rule is a subquery of the statements that read the sources, never a statement of its own (a lookup per
    # transport would be one visibility statement per record, outside the batch). No floor: ``None``, nothing added.
    calc_shown = linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation, profile=floor_profile)
    statmech_shown = linked_evidence_predicate(Statmech.id, SubmissionRecordType.statmech, profile=floor_profile)
    calc_rows = session.execute(
        where_visible(
            select(Calculation.id, Calculation.public_ref, Calculation.type)
            .join(
                TransportSourceCalculation,
                TransportSourceCalculation.calculation_id == Calculation.id,
            )
            .where(TransportSourceCalculation.transport_id == transport_id),
            calc_shown,
        ).order_by(Calculation.id)
    ).all()

    verdicts: dict[str, set[bool]] = {}
    for calc_id, calc_ref, calc_type in calc_rows:
        for text in _calculation_geometry_texts(session, calc_id, calc_type):
            verdict = classify_xyz_linearity(text).verdict
            if verdict is GeometryLinearity.linear:
                verdicts.setdefault(calc_ref, set()).add(True)
            elif verdict is GeometryLinearity.bent:
                verdicts.setdefault(calc_ref, set()).add(False)
    if verdicts:
        stated = set().union(*verdicts.values())
        if len(stated) == 1:
            ref = sorted(verdicts)[0]
            return (
                LinearityWitness(
                    is_linear=stated.pop(),
                    source_kind="calculation_geometry",
                    source_ref=ref,
                ),
                None,
            )
        return None, LinearityConflict("calculation_geometry", tuple(sorted(verdicts)))

    # A statmech record is a witness only if it and the calculation that links it to this transport are both shown,
    # and only if its stored basis is scientific: a reference-tier statmech is never a witness, on any profile.
    stat_query = (
        select(Statmech.public_ref, Statmech.is_linear)
        .select_from(Statmech)
        .join(
            StatmechSourceCalculation,
            StatmechSourceCalculation.statmech_id == Statmech.id,
        )
        .join(
            TransportSourceCalculation,
            TransportSourceCalculation.calculation_id
            == StatmechSourceCalculation.calculation_id,
        )
        .join(Calculation, Calculation.id == StatmechSourceCalculation.calculation_id)
        .where(
            Statmech.species_entry_id == species_entry_id,
            TransportSourceCalculation.transport_id == transport_id,
            StatmechSourceCalculation.role.in_(_STATMECH_GEOMETRY_ROLES),
            Statmech.is_linear.is_not(None),
            scientific_exists(Statmech.id, SubmissionRecordType.statmech),
        )
    )
    stat_rows = session.execute(
        where_visible(where_visible(stat_query, statmech_shown), calc_shown).distinct().order_by(Statmech.public_ref)
    ).all()
    if stat_rows:
        if len({is_linear for _ref, is_linear in stat_rows}) == 1:
            ref, is_linear = stat_rows[0]
            return (
                LinearityWitness(
                    is_linear=is_linear, source_kind="statmech", source_ref=ref
                ),
                None,
            )
        return None, LinearityConflict("statmech", tuple(ref for ref, _ in stat_rows))
    return None, None


def _only_reference_gap(kind: str, ref: str, left_out: ReferenceTally, *, can_name: bool) -> ExportGap:
    """The gap of a subject whose every qualifying record of ``kind`` is reference tier, and so left out."""
    n = len(left_out)
    detail = (
        f"no qualifying {kind} record is scientific: {n} reference-tier record{'s' if n != 1 else ''} at or above "
        "min_review_status "
        f"{'was' if n == 1 else 'were'} left out. "
    )
    detail += (
        f"To include one, name it in {kind}_refs and set {INCLUDE_WITH}."
        if can_name
        else "This export never includes a reference-tier record."
    )
    return ExportGap(kind, ref, detail, REASON_ONLY_REFERENCE_TIER)


def _build_species_record(
    session: Session,
    species_entry_id: int,
    *,
    min_review_status: RecordReviewStatus | None,
    profile: ResolvedReadProfile,
    tally: ReferenceTally,
    admit: Mapping[SubmissionRecordType, Collection[int]] | None = None,
    can_name: bool = False,
) -> tuple[SpeciesExportRecord | None, list[ExportGap]]:
    entry = session.get(SpeciesEntry, species_entry_id)
    if entry is None:  # pragma: no cover - race with delete
        return None, []
    species = session.get(Species, entry.species_id)
    if species is None:  # pragma: no cover - FK guarantees presence
        return None, []

    gaps: list[ExportGap] = []
    admit = admit or {}

    thermo_left = ReferenceTally()
    thermo_ids, thermo_status = select_candidate_ids(
        session,
        model=Thermo,
        parent_column=Thermo.species_entry_id,
        parent_id=species_entry_id,
        record_type=SubmissionRecordType.thermo,
        min_review_status=min_review_status,
        profile=profile,
        left_out=thermo_left,
        admit=admit.get(SubmissionRecordType.thermo, ()),
    )
    tally.update(thermo_left)
    thermos = _load_selected_thermos(session, thermo_ids, thermo_status)
    if not thermos:
        gaps.append(
            _only_reference_gap("thermo", entry.public_ref, thermo_left, can_name=can_name)
            if thermo_left
            else ExportGap(
                kind="thermo",
                ref=entry.public_ref,
                detail="no qualifying thermo record at or above min_review_status",
            )
        )

    transport_ids, transport_status = select_candidate_ids(
        session,
        model=Transport,
        parent_column=Transport.species_entry_id,
        parent_id=species_entry_id,
        record_type=SubmissionRecordType.transport,
        min_review_status=min_review_status,
        profile=profile,
        left_out=tally,
        admit=admit.get(SubmissionRecordType.transport, ()),
    )
    transports = [
        SelectedTransport(
            transport=session.get(Transport, tid),
            review_status=transport_status[tid],
        )
        for tid in transport_ids
        if session.get(Transport, tid) is not None
    ]

    linearity: LinearityWitness | None = None
    linearity_conflict: LinearityConflict | None = None
    if transports:
        linearity, linearity_conflict = _transport_linearity_witness(
            session, species_entry_id, transports[0].transport.id, profile=profile
        )

    record = SpeciesExportRecord(
        species_entry=entry,
        species=species,
        linearity=linearity,
        thermos=thermos,
        transports=transports,
        linearity_conflict=linearity_conflict,
    )
    return record, gaps


def leave_out_additive_components(
    session: Session, kin_ids: Sequence[int], left: ReferenceTally
) -> tuple[list[int], int, int]:
    """Split additive components from the selected kinetics ids, which are not a rate alone.

    Returns ``(kept ids, components left out among the selected, components among the reference-tier records)``.
    A component is no rate, so it is dropped from ``left`` and never offered as nameable.
    """
    left_ids = {kid for _, kid in left.seen}
    component_ids = set(
        session.scalars(
            select(Kinetics.id).where(
                Kinetics.id.in_(left_ids.union(kin_ids)),
                Kinetics.representation_role == KineticsRepresentationRole.additive_component,
            )
        )
    )
    reference_components = len(left_ids & component_ids)
    left.discard(SubmissionRecordType.kinetics, component_ids)
    return (
        [kid for kid in kin_ids if kid not in component_ids],
        len(component_ids.intersection(kin_ids)),
        reference_components,
    )


def _build_reaction_record(
    session: Session,
    reaction_entry_id: int,
    participants: list[ReactionEntryStructureParticipant],
    *,
    min_review_status: RecordReviewStatus | None,
    species_entry_ref_by_id: dict[int, str],
    profile: ResolvedReadProfile,
    tally: ReferenceTally,
    admit: Mapping[SubmissionRecordType, Collection[int]] | None = None,
    can_name: bool = False,
    total_rates_only: bool = False,
) -> tuple[ReactionExportRecord | None, list[ExportGap]]:
    """One reaction's export record. ``total_rates_only`` leaves out additive components, which are not a rate alone."""
    entry = session.get(ReactionEntry, reaction_entry_id)
    if entry is None:  # pragma: no cover - race with delete
        return None, []
    reaction = session.get(ChemReaction, entry.reaction_id)
    family = None
    if entry.reaction_family_id is not None:
        family = session.scalar(
            select(ReactionFamily.name).where(
                ReactionFamily.id == entry.reaction_family_id
            )
        )

    reactant_refs: list[str] = []
    product_refs: list[str] = []
    for p in participants:
        ref = species_entry_ref_by_id.get(p.species_entry_id)
        if ref is None:
            continue
        if p.role is ReactionRole.reactant:
            reactant_refs.append(ref)
        else:
            product_refs.append(ref)

    gaps: list[ExportGap] = []
    kin_left = ReferenceTally()
    kin_ids, kin_status = select_candidate_ids(
        session,
        model=Kinetics,
        parent_column=Kinetics.reaction_entry_id,
        parent_id=reaction_entry_id,
        record_type=SubmissionRecordType.kinetics,
        min_review_status=min_review_status,
        profile=profile,
        left_out=kin_left,
        admit=(admit or {}).get(SubmissionRecordType.kinetics, ()),
    )
    components_left_out = 0
    reference_components = 0
    if total_rates_only:
        kin_ids, components_left_out, reference_components = leave_out_additive_components(session, kin_ids, kin_left)
    tally.update(kin_left)
    # Batch-load the chosen kinetics rows WITH their pressure-dependent /
    # third-body children (and collider species) eager-loaded, so the
    # session-less ``SelectedKinetics.to_dict`` never triggers a lazy load
    # (DetachedInstanceError) or an N+1. Re-map by id into the ``kin_ids``
    # sequence to preserve the display order.
    kinetics: list[SelectedKinetics] = []
    if kin_ids:
        loaded = session.scalars(
            select(Kinetics)
            .where(Kinetics.id.in_(kin_ids))
            .options(
                selectinload(Kinetics.arrhenius_entries),
                selectinload(Kinetics.plog_entries),
                selectinload(Kinetics.chebyshev),
                selectinload(Kinetics.falloff),
                selectinload(Kinetics.third_body_efficiencies).selectinload(
                    KineticsThirdBodyEfficiency.collider_species
                ),
                selectinload(Kinetics.bath_gases).selectinload(KineticsBathGas.species_entry),
            )
        ).all()
        by_id = {k.id: k for k in loaded}
        for kid in kin_ids:
            k = by_id.get(kid)
            if k is None:  # pragma: no cover - race with delete
                continue
            kinetics.append(
                SelectedKinetics(kinetics=k, review_status=kin_status[kid])
            )
    terms = f"{components_left_out} additive component{'s' if components_left_out != 1 else ''}"
    verb = "was" if components_left_out == 1 else "were"
    if not kinetics:
        if kin_left:
            gap = _only_reference_gap("kinetics", entry.public_ref, kin_left, can_name=can_name)
            if components_left_out:
                gap.detail += f" {terms.capitalize()}, one term of a summed rate, {verb} also left out."
        elif components_left_out or reference_components:
            gap = ExportGap(
                "kinetics",
                entry.public_ref,
                "every qualifying kinetics record is an additive component, one term of a summed rate, not the "
                "reaction's rate: none is written",
                REASON_ADDITIVE_COMPONENT,
            )
        else:
            gap = ExportGap(
                kind="kinetics",
                ref=entry.public_ref,
                detail="no qualifying kinetics record at or above min_review_status",
            )
        gaps.append(gap)
    elif components_left_out:
        gaps.append(
            ExportGap(
                "kinetics_additive_left_out",
                entry.public_ref,
                f"{terms}, terms of a summed rate, {verb} left out: the "
                "written rate is the complete record, and the sum is not written",
                REASON_ADDITIVE_COMPONENT,
            )
        )

    record = ReactionExportRecord(
        reaction_entry=entry,
        reaction=reaction,
        reaction_family=family,
        reactant_refs=reactant_refs,
        product_refs=product_refs,
        kinetics=kinetics,
    )
    return record, gaps


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def build_export_record_set(
    session: Session,
    *,
    seed: SeedSelection,
    min_review_status: RecordReviewStatus | None = DEFAULT_MIN_REVIEW_STATUS,
    all_cap: int = DEFAULT_ALL_CAP,
    admit_reference: Mapping[SubmissionRecordType, Collection[int]] | None = None,
) -> ExportRecordSet:
    """Build the full in-memory export record set.

    Resolves the seed, computes the species closure, and runs read-time
    selection per record. Used by the CHEMKIN serializer (which needs the
    whole mechanism) and directly by unit tests.

    A reference-tier record is left out and counted (``record_set.reference_tally``), except the ones ``admit_reference``
    lists by id per record type: records the caller named, for a format that can be told which to hold.

    An additive kinetics component is one term of a summed rate, so it is not a candidate for a reaction's rate: it is
    left out, and a reaction with only components is an ``additive_component_not_total_rate`` gap.

    :raises ValueError: 422 for an empty/unresolvable seed or an ``all``
        request over the cap.
    """
    # Captured now, while the request context is still live, and passed down explicitly.
    profile = current_read_profile()
    reaction_entry_ids, standalone_species_ids = resolve_seed(
        session, seed, all_cap=all_cap
    )
    participants_by_entry = _closure_species_entry_ids(session, reaction_entry_ids)

    species_entry_ids: set[int] = set(standalone_species_ids)
    for parts in participants_by_entry.values():
        for p in parts:
            species_entry_ids.add(p.species_entry_id)

    ordered_species_ids = sorted(species_entry_ids)
    species_entry_ref_by_id = {
        row.id: row.public_ref
        for row in session.execute(
            select(SpeciesEntry.id, SpeciesEntry.public_ref).where(
                SpeciesEntry.id.in_(ordered_species_ids)
            )
        ).all()
    } if ordered_species_ids else {}

    record_set = ExportRecordSet(
        seed=seed,
        min_review_status=min_review_status,
        generated_at=datetime.now(timezone.utc),
        read_profile=profile,
        include_reference=NAMED_RECORDS,
    )
    lookup = licenses_for_seed(
        session, species_entry_ids=ordered_species_ids, reaction_entry_ids=reaction_entry_ids
    )

    for se_id in ordered_species_ids:
        record, gaps = _build_species_record(
            session,
            se_id,
            min_review_status=min_review_status,
            profile=profile,
            tally=record_set.reference_tally,
            admit=admit_reference,
            can_name=True,
        )
        if record is not None:
            record_set.species_records.append(record)
        record_set.gaps.extend(gaps)

    for re_id in reaction_entry_ids:
        record, gaps = _build_reaction_record(
            session,
            re_id,
            participants_by_entry.get(re_id, []),
            min_review_status=min_review_status,
            species_entry_ref_by_id=species_entry_ref_by_id,
            profile=profile,
            tally=record_set.reference_tally,
            admit=admit_reference,
            can_name=True,
            total_rates_only=True,
        )
        if record is not None:
            record_set.reaction_records.append(record)
        record_set.gaps.extend(gaps)

    attach_licenses(lookup, record_set.species_records, record_set.reaction_records)
    return record_set


_SELECT_ENDPOINTS: dict[str, str | None] = {
    "thermo": "POST /api/v1/scientific/species-entries/{species_entry_ref}/thermo/select",
    "transport": None,  # there is no transport select endpoint yet
    "kinetics": "POST /api/v1/scientific/reaction-entries/{reaction_entry_ref}/kinetics/select",
}


def resolve_single_records(
    record_set: ExportRecordSet,
    *,
    thermo_refs: list[str] | None = None,
    transport_refs: list[str] | None = None,
    kinetics_refs: list[str] | None = None,
    include_transport: bool = True,
    left_out_thermo_refs: Collection[str] = (),
    reference_subjects: Mapping[str, tuple[str, int]] | None = None,
    thermo_decisions: Mapping[str, ThermoOrderingDecision] | None = None,
) -> None:
    """Reduce a record set to at most one thermo, transport and kinetics record per subject, WITHOUT picking.

    For a format that holds exactly one record per species or reaction (CHEMKIN). A subject with one candidate keeps
    it. A subject with several keeps the one the request names in ``*_refs``; if none (or more than one) of its
    candidates is named, the subject is ambiguous. Every ambiguous subject, and every named ref that is a candidate of
    nothing in the set, is collected and refused together in ONE structured 422, so the caller can resolve all of it in
    one round trip. A named ref that matches nothing is refused because a typo must not look like a successful pick.

    An additive kinetics component is never in the set (see :func:`build_export_record_set`), so naming one is an
    unmatched ref.

    ``left_out_thermo_refs`` are thermo records already removed from the set. They are not candidates, and naming one
    is not an unmatched ref.

    ``reference_subjects`` maps each named reference-tier ref (admitted by the caller) to its subject. One of them whose
    subject is in the set and that is still not a candidate fell below the review floor, which applies to it like any
    record; the refusal says so.

    ``thermo_decisions`` maps a species entry's ref to the decision a stored ordering reached over its thermo
    candidates (see :func:`app.services.scientific_read.export_thermo_ordering.decide_unnamed_thermo`); it holds only
    species whose request named none of the candidates. A decision that selects a record keeps that record and is
    recorded on the set for the manifest; one that ties leaves the species ambiguous, and its refusal names the
    ordering and the tied records. Kinetics and transport have no decisions: they are only ever named.

    ``include_transport=False`` leaves transport out entirely: the transport file is not written, so transport
    candidates are neither resolved nor can they make the export refuse (and named transport refs are not checked).

    :raises CodedValueError: 422 ``export_selection_ambiguous`` (also carries any unmatched refs) or, when nothing is
        ambiguous, ``export_ref_unmatched``.
    """
    named = {
        "thermo": set(thermo_refs or []),
        "transport": set(transport_refs or []) if include_transport else set(),
        "kinetics": set(kinetics_refs or []),
    }
    used: dict[str, set[str]] = {"thermo": set(left_out_thermo_refs), "transport": set(), "kinetics": set()}
    ambiguous: list[dict] = []
    ordering = record_set.thermo_ordering
    decisions = thermo_decisions or {}
    record_set.thermo_ordering_decisions = []

    def reduce(kind: str, subject_ref: str, subject_kind: str, items: list, ref_of) -> list:
        if not items:
            return items
        refs = [ref_of(i) for i in items]
        picked = [i for i, r in zip(items, refs, strict=True) if r in named[kind]]
        used[kind].update(r for r in refs if r in named[kind])
        if len(items) == 1:
            return items
        if len(picked) == 1:
            return picked
        entry: dict = {
            "subject_kind": subject_kind,
            "subject_ref": subject_ref,
            "record_kind": kind,
            "candidate_refs": refs,
            "named_refs": [r for r in refs if r in named[kind]],
            "select_endpoint": _SELECT_ENDPOINTS[kind],
        }
        decided = decisions.get(subject_ref) if kind == "thermo" and not picked else None
        if decided is not None and ordering is not None:
            decision = decided.decision
            if decision.selected_ref is not None:
                record_set.thermo_ordering_decisions.append(
                    {
                        "species_entry_ref": subject_ref,
                        "thermo_ref": decision.selected_ref,
                        "outcome": decision.outcome.value,
                        "decided_by": dict(decision.decided_by) if decision.decided_by is not None else None,
                        "basis": decision.basis,
                        "not_ranked": decided.not_ranked,
                    }
                )
                return [i for i, r in zip(items, refs, strict=True) if r == decision.selected_ref]
            entry["ordering"] = {"ordering_ref": ordering.ref, "name": ordering.name, "version": ordering.version}
            entry["tied_refs"] = list(decision.fronts[0])
        ambiguous.append(entry)
        return items

    for sr in record_set.species_records:
        ref = sr.species_entry.public_ref
        sr.thermos = reduce("thermo", ref, "species_entry", sr.thermos, lambda t: t.thermo.public_ref)
        if include_transport:
            sr.transports = reduce(
                "transport", ref, "species_entry", sr.transports, lambda t: t.transport.public_ref
            )
    for rr in record_set.reaction_records:
        rr.kinetics = reduce(
            "kinetics", rr.reaction_entry.public_ref, "reaction_entry", rr.kinetics, lambda k: k.kinetics.public_ref
        )

    unmatched = sorted(
        (kind, ref) for kind, refs in named.items() for ref in refs if ref not in used[kind]
    )
    unmatched_context = [{"record_kind": k, "ref": r} for k, r in unmatched]
    unmatched_sentence = (
        "Named record ref(s) are not candidates of any species or reaction in this export: "
        + ", ".join(f"{kind} {ref}" for kind, ref in unmatched)
        + ". "
        if unmatched
        else ""
    )
    floor_context: dict = {}
    floor = record_set.min_review_status
    in_set = {("species_entry", sr.species_entry.id) for sr in record_set.species_records} | {
        ("reaction_entry", rr.reaction_entry.id) for rr in record_set.reaction_records
    }
    if floor is not None and any(
        (subject := (reference_subjects or {}).get(ref)) is not None and subject in in_set for _, ref in unmatched
    ):
        floor_context["min_review_status"] = floor.value
        unmatched_sentence += (
            f"A named reference-tier record is a candidate only if its status passes min_review_status "
            f"'{floor.value}', and a reference-tier record is never approved: lower min_review_status to include it. "
        )
    tied = [a for a in ambiguous if "tied_refs" in a]
    tie_sentence = (
        f"Under ordering {ordering.name} v{ordering.version}, {len(tied)} species tie on every rule; name the "
        "record in thermo_refs for each. "
        if tied and ordering is not None
        else ""
    )
    if ambiguous:
        raise CodedValueError(
            "export_selection_ambiguous",
            f"{len(ambiguous)} species/reaction record kind(s) have more than one candidate and this format holds "
            "one. Resolve each by calling its select endpoint (thermo and kinetics have one; the context names it "
            "per subject) or by naming the record in thermo_refs / transport_refs / kinetics_refs. Transport has no "
            "select endpoint: name transport records in transport_refs. The exporter does not pick one. "
            + tie_sentence
            + unmatched_sentence.strip(),
            context={
                "ambiguous": ambiguous,
                "unmatched": unmatched_context,
                "resolve_with": ["select_endpoint", "explicit_refs"],
                **floor_context,
            },
        )
    if unmatched:
        raise CodedValueError(
            "export_ref_unmatched",
            unmatched_sentence.strip(),
            context={"ambiguous": [], "unmatched": unmatched_context, **floor_context},
        )
    record_set.records_mode = "named"


@dataclass(frozen=True)
class NamedReferenceRecords:
    """The reference-tier records among the refs a request names."""

    #: Their ids by record type, to admit to the record set.
    ids: Mapping[SubmissionRecordType, frozenset[int]]
    #: ``{"record_kind", "ref"}`` of each, sorted.
    refs: list[dict]
    #: Each one's ref -> (``"species_entry"`` or ``"reaction_entry"``, that subject's id).
    subjects: Mapping[str, tuple[str, int]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.refs)


_NAMEABLE = (
    ("thermo", Thermo, SubmissionRecordType.thermo),
    ("transport", Transport, SubmissionRecordType.transport),
    ("kinetics", Kinetics, SubmissionRecordType.kinetics),
)


def named_reference_records(
    session: Session,
    *,
    thermo_refs: Collection[str] = (),
    transport_refs: Collection[str] = (),
    kinetics_refs: Collection[str] = (),
    include_transport: bool = True,
) -> NamedReferenceRecords:
    """Which of the named refs are reference-tier records, judged by their stored basis. One statement for all the kinds.

    A ref that names no record is not here (a typo is ``export_ref_unmatched``), and named transport refs are not read
    when transport is not written.
    """
    named = {"thermo": thermo_refs, "transport": transport_refs if include_transport else (), "kinetics": kinetics_refs}
    parts = []
    for kind, model, record_type in _NAMEABLE:
        wanted = set(named[kind])
        if wanted:
            parts.append(
                select(
                    literal(kind).label("kind"),
                    model.id,
                    model.public_ref,
                    RecordReview.evidence_basis,
                    (Kinetics.reaction_entry_id if model is Kinetics else model.species_entry_id).label("subject_id"),
                )
                .select_from(model)
                .outerjoin(
                    RecordReview, (RecordReview.record_type == record_type) & (RecordReview.record_id == model.id)
                )
                .where(model.public_ref.in_(wanted))
            )
    ids: dict[SubmissionRecordType, frozenset[int]] = {}
    refs: list[dict] = []
    subjects: dict[str, tuple[str, int]] = {}
    if parts:
        rows = session.execute(parts[0] if len(parts) == 1 else union_all(*parts)).all()
        record_types = {kind: record_type for kind, _model, record_type in _NAMEABLE}
        for kind in named:
            reference = [
                (record_id, ref, subject_id)
                for k, record_id, ref, basis, subject_id in rows
                if k == kind and is_reference_tier(basis)
            ]
            if reference:
                ids[record_types[kind]] = frozenset(record_id for record_id, _, _ in reference)
                refs += [{"record_kind": kind, "ref": ref} for _, ref, _ in sorted(reference, key=lambda r: r[1])]
                subject_kind = "reaction_entry" if kind == "kinetics" else "species_entry"
                subjects.update({ref: (subject_kind, subject_id) for _, ref, subject_id in reference})
    return NamedReferenceRecords(ids, refs, subjects)


def _selected_by_type(record_set: ExportRecordSet) -> dict[SubmissionRecordType, list]:
    return {
        SubmissionRecordType.thermo: [t for sr in record_set.species_records for t in sr.thermos],
        SubmissionRecordType.transport: [t for sr in record_set.species_records for t in sr.transports],
        SubmissionRecordType.kinetics: [k for rr in record_set.reaction_records for k in rr.kinetics],
    }


def _row_of(selected: SelectedThermo | SelectedTransport | SelectedKinetics) -> Thermo | Transport | Kinetics:
    return (
        selected.thermo if isinstance(selected, SelectedThermo)
        else selected.transport if isinstance(selected, SelectedTransport)
        else selected.kinetics
    )


def mark_reference_records(session: Session, record_set: ExportRecordSet) -> None:
    """State on every selected record that is reference tier what it is: its stored basis and its literature.

    Only a record the caller named can be one (:func:`select_candidate_ids` leaves out the rest), so a set with none
    reads nothing. The writers mark each such record in the file.
    """
    by_type = _selected_by_type(record_set)
    flagged: list[tuple[SelectedThermo | SelectedTransport | SelectedKinetics, str | None]] = []
    for record_type, selected in by_type.items():
        if not selected:
            continue
        basis_by_id = dict(
            session.execute(
                select(RecordReview.record_id, RecordReview.evidence_basis).where(
                    RecordReview.record_type == record_type,
                    RecordReview.record_id.in_([_row_of(x).id for x in selected]),
                )
            ).all()
        )
        for x in selected:
            basis = basis_by_id.get(_row_of(x).id)
            if is_reference_tier(basis):
                flagged.append((x, None if basis is None else basis.value))
    if not flagged:
        return
    literature_ids = {lid for x, _ in flagged if (lid := _row_of(x).literature_id) is not None}
    literature = (
        {
            row.id: row
            for row in session.execute(
                select(Literature.id, Literature.public_ref, Literature.title_source, Literature.doi).where(
                    Literature.id.in_(literature_ids)
                )
            ).all()
        }
        if literature_ids
        else {}
    )
    for x, basis in flagged:
        lit = literature.get(_row_of(x).literature_id)
        x.reference = ReferenceFacts(
            evidence_basis=basis,
            literature_ref=None if lit is None else lit.public_ref,
            literature_doi=None if lit is None else verified_doi(lit.title_source, lit.doi),
        )


def reference_record_entries(record_set: ExportRecordSet, held: Collection[str]) -> list[dict]:
    """The manifest's ``reference_records``: one entry per marked reference-tier record whose ref is in ``held``.

    ``held`` is the refs the files hold (a record the format could not write is not a record of the export).
    """
    entries: list[dict] = []

    def entry(kind: str, selected, ref: str, subject_ref: str, origin) -> None:
        facts = selected.reference
        if facts is None or ref not in held:
            return
        entries.append(
            {
                "tier": "reference",
                "record_kind": kind,
                "ref": ref,
                "subject_ref": subject_ref,
                "reported_as": origin.value,
                "evidence_basis": facts.evidence_basis,
                "literature_ref": facts.literature_ref,
                "literature_doi": facts.literature_doi,
            }
        )

    for sr in record_set.species_records:
        subject = sr.species_entry.public_ref
        for t in sr.thermos:
            entry("thermo", t, t.thermo.public_ref, subject, t.thermo.scientific_origin)
        for tr in sr.transports:
            entry("transport", tr, tr.transport.public_ref, subject, tr.transport.scientific_origin)
    for rr in record_set.reaction_records:
        for k in rr.kinetics:
            entry("kinetics", k, k.kinetics.public_ref, rr.reaction_entry.public_ref, k.kinetics.scientific_origin)
    return sorted(entries, key=lambda e: (e["record_kind"], e["ref"]))


def iter_export_ndjson(
    session: Session,
    *,
    seed: SeedSelection,
    min_review_status: RecordReviewStatus | None = DEFAULT_MIN_REVIEW_STATUS,
    all_cap: int = DEFAULT_ALL_CAP,
) -> Iterator[str]:
    """Stream an NDJSON export without materializing the whole set.

    Emits a header ``manifest`` line (seed + policy, no gaps yet), then one
    ``species`` line and one ``reaction`` line per record computed lazily,
    then a trailing ``export_summary`` line carrying the accumulated gaps
    and counts. Each yielded string ends in a newline.

    Seed resolution (and its :class:`ValueError` for an empty/unresolvable
    seed or an over-cap ``all`` request) happens **eagerly**, before the
    generator is returned, so the route can surface a 422 before the
    streaming response has started.
    """
    reaction_entry_ids, standalone_species_ids = resolve_seed(
        session, seed, all_cap=all_cap
    )
    participants_by_entry = _closure_species_entry_ids(session, reaction_entry_ids)

    species_entry_ids: set[int] = set(standalone_species_ids)
    for parts in participants_by_entry.values():
        for p in parts:
            species_entry_ids.add(p.species_entry_id)
    ordered_species_ids = sorted(species_entry_ids)
    species_entry_ref_by_id = {
        row.id: row.public_ref
        for row in session.execute(
            select(SpeciesEntry.id, SpeciesEntry.public_ref).where(
                SpeciesEntry.id.in_(ordered_species_ids)
            )
        ).all()
    } if ordered_species_ids else {}

    return _stream_ndjson(
        session,
        # Resolved now, before the generator is returned: once streaming
        # starts, the request-scoped context that carries the profile may
        # already have been torn down.
        read_profile=current_read_profile(),
        reaction_entry_ids=reaction_entry_ids,
        ordered_species_ids=ordered_species_ids,
        participants_by_entry=participants_by_entry,
        species_entry_ref_by_id=species_entry_ref_by_id,
        seed=seed,
        min_review_status=min_review_status,
    )


def _stream_ndjson(
    session: Session,
    *,
    read_profile: ResolvedReadProfile,
    reaction_entry_ids: list[int],
    ordered_species_ids: list[int],
    participants_by_entry: dict[int, list[ReactionEntryStructureParticipant]],
    species_entry_ref_by_id: dict[int, str],
    seed: SeedSelection,
    min_review_status: RecordReviewStatus | None,
) -> Iterator[str]:
    generated_at = datetime.now(timezone.utc)
    # One pass over the seed answers every record the stream selects from it. The header names the notices of the
    # records the stream writes: those of the seed that pass the review rule the selection applies.
    lookup = licenses_for_seed(
        session, species_entry_ids=ordered_species_ids, reaction_entry_ids=reaction_entry_ids
    )
    header_left_out = ReferenceTally()
    streamed = streamed_roots(
        session, list(lookup), min_review_status=min_review_status, profile=read_profile, left_out=header_left_out
    )
    tally = LicenseTally()
    left_out = ReferenceTally()
    header = {
        "record_type": "manifest",
        "format": EXPORT_FORMAT,
        "license_notices": notices_for(lookup[root] for root in streamed),
        "contract": _projection_contract(),
        # Echoed in every dataset manifest, exactly as in every enveloped
        # scientific response.
        "profile": read_profile.profile.value,
        "profile_recommendation": read_profile.recommendation.value,
        "profile_release_ref": read_profile.release_ref,
        "generated_at": generated_at.isoformat(),
        "seed": seed.to_manifest(),
        "records": "all_matching",
        "min_review_status": (
            min_review_status.value if min_review_status is not None else None
        ),
        "reference_tier": header_left_out.block(NOT_APPLICABLE),
    }
    yield _dumps(header) + "\n"

    gaps: list[ExportGap] = []
    n_species = 0
    n_reactions = 0
    # ``read_profile`` was captured before the generator was returned; the context variable is not read in here.
    batcher = WithheldBatcher(session, read_profile)

    for se_id in ordered_species_ids:
        record, rec_gaps = _build_species_record(
            session,
            se_id,
            min_review_status=min_review_status,
            profile=read_profile,
            tally=left_out,
        )
        gaps.extend(rec_gaps)
        if record is not None:
            n_species += 1
            attach_licenses(lookup, [record], [])
            tally_records(tally, record)
            yield from batcher.add(record.to_ndjson())

    for re_id in reaction_entry_ids:
        record, rec_gaps = _build_reaction_record(
            session,
            re_id,
            participants_by_entry.get(re_id, []),
            min_review_status=min_review_status,
            species_entry_ref_by_id=species_entry_ref_by_id,
            profile=read_profile,
            tally=left_out,
        )
        gaps.extend(rec_gaps)
        if record is not None:
            n_reactions += 1
            attach_licenses(lookup, [], [record])
            tally_records(tally, record)
            yield from batcher.add(record.to_ndjson())

    yield from batcher.flush()

    summary = {
        "record_type": "export_summary",
        "format": EXPORT_FORMAT,
        "generated_at": generated_at.isoformat(),
        "license_counts": tally.counts,
        "license_notices": tally.notices,
        "reference_tier": left_out.block(NOT_APPLICABLE),
        "counts": {
            "species": n_species,
            "reactions": n_reactions,
            "gaps": len(gaps),
        },
        "gaps": [g.to_dict() for g in gaps],
    }
    yield _dumps(summary) + "\n"


__all__ = [
    "DEFAULT_ALL_CAP",
    "DEFAULT_MIN_REVIEW_STATUS",
    "EXPORT_FORMAT",
    "NAMED_RECORDS",
    "NOT_APPLICABLE",
    "REASON_ADDITIVE_COMPONENT",
    "REASON_ONLY_REFERENCE_TIER",
    "ExportGap",
    "ExportRecordSet",
    "NamedReferenceRecords",
    "ReactionExportRecord",
    "ReferenceFacts",
    "ReferenceTally",
    "SeedSelection",
    "SelectedKinetics",
    "SelectedThermo",
    "SelectedTransport",
    "SpeciesExportRecord",
    "ThermoOrderingDecision",
    "attach_licenses",
    "build_export_record_set",
    "iter_export_ndjson",
    "keep_scientific",
    "licenses_for_seed",
    "mark_reference_records",
    "named_reference_records",
    "reference_record_entries",
    "resolve_seed",
    "resolve_single_records",
    "select_candidate_ids",
    "tally_licenses",
]
