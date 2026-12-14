"""The kinetics candidate loader: a consistent, normalised snapshot of one reaction entry's population.

Two steps, so a population that is too large is refused before anything heavy is loaded:

1. :func:`scan_population` reads only ids and review states, applies the effective review floor
   and the rejected/deprecated exclusion, and counts what is left. Over the cap it raises the
   coded 422 ``kinetics_selection_population_too_large``; it never returns a prefix.
2. :func:`load_population` loads that population with the eager-load graph the evidence
   evaluation needs and normalises each record.

The never-borrow rule governs what is read. A rate's facts are what it links: its own columns and
declarations, its own determination, its own children and efficiencies. Nothing is taken from a
sibling record of the same reaction entry.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from tckdb_schemas.kinetics_declarations import (
    StoredKineticsApplicabilityDeclaration,
    StoredKineticsProtocolDeclaration,
)

from app.api.error_contract import CodedValueError
from app.api.errors import not_found
from app.db.models.calculation import Calculation
from app.db.models.common import (
    KineticsCalculationRole,
    KineticsModelKind,
    ReactionRole,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics, KineticsDetermination, KineticsSourceCalculation
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.network import Network
from app.db.models.network_pdep import NetworkChannel, NetworkKinetics
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionStateEntry
from app.services.kinetics_plog_terms import plog_term_spans
from app.services.kinetics_selection.models import (
    DeterminationFacts,
    KineticsFilters,
    KineticsRequest,
    KineticsSubject,
    NormalizedKinetics,
    SpeciesFact,
)
from app.services.reaction_orientation import entry_sides, stoichiometries
from app.services.scientific_read.common import fetch_review_badges, visible_statuses, withdrawn_under_profile
from app.services.scientific_read.handles import canonical_level_of_theory_id
from app.services.scientific_read.kinetics import KINETICS_TRUST_EAGER_LOADS
from app.services.scientific_read.ref_guard import unavailable_refs
from app.services.scientific_read.reference_tier import selection_reference_count, split_reference
from app.services.selection_filters import filter_by_provenance, resolve_level_of_theory_ref
from app.services.selection_kernel.requested import review_default

CODE_POPULATION_TOO_LARGE = "kinetics_selection_population_too_large"
#: The exclusion listing is bounded: under a strict floor nearly every row of a large population can be excluded,
#: and naming them all would make the response as big as the population. The total is always reported.
MAX_EXCLUDED_LISTED = 100
REASON_TERMINAL = "terminal_review_status"
REASON_BELOW_FLOOR = "below_review_floor"
REASON_SOURCE_WITHDRAWN = "required_source_withdrawn"

_TERMINAL = frozenset({RecordReviewStatus.rejected, RecordReviewStatus.deprecated})

_LOAD_OPTIONS = (
    *KINETICS_TRUST_EAGER_LOADS,
    selectinload(Kinetics.plog_entries),
    selectinload(Kinetics.arrhenius_entries),
    selectinload(Kinetics.chebyshev),
    selectinload(Kinetics.falloff),
    selectinload(Kinetics.third_body_efficiencies),
)


@dataclass(frozen=True)
class PopulationScan:
    """Ids and review states of one reaction entry's kinetics rows, partitioned before anything is loaded.

    ``considered`` counts the rows the read profile shows; ``removed_by_filters`` those the caller's filters (and own
    review floor) removed; ``terminal_excluded`` those a not-lifted review default removed, by default name.
    ``reference_not_shown`` counts the reference-tier rows the selection left out; they are in no other count.
    """

    reaction_entry_id: int
    effective_statuses: frozenset[RecordReviewStatus]
    population_ids: tuple[int, ...]
    review_status: dict[int, RecordReviewStatus]
    excluded: tuple[tuple[int, RecordReviewStatus, str], ...]
    total_rows: int
    cap: int
    considered: int = 0
    removed_by_filters: int = 0
    removed_by_floor: int = 0
    terminal_excluded: dict[str, int] = field(default_factory=dict)
    reference_not_shown: int = 0


@dataclass
class LoadedPopulation:
    """The loaded, normalised population, in id order."""

    entry: ReactionEntry
    subject: KineticsSubject
    rows: list[Kinetics]
    candidates: dict[int, NormalizedKinetics] = field(default_factory=dict)
    #: Calculation and network-solve refs the profile hides (or that name no row): evidence that reads as unavailable.
    unavailable: frozenset[str] = frozenset()

    @property
    def candidates_by_ref(self) -> dict[str, NormalizedKinetics]:
        return {c.kinetics_ref: c for c in self.candidates.values()}


def apply_filters(session: Session, ids: list[int], filters: KineticsFilters) -> list[int]:
    """The ids the caller's filters keep: the per-entry kinetics browse's matching, applied to the profile-visible rows."""
    if not ids or not filters.active:
        return ids
    keep = set(ids)
    if filters.model_kind is not None:
        keep = set(
            session.scalars(
                select(Kinetics.id).where(Kinetics.id.in_(keep), Kinetics.model_kind == KineticsModelKind(filters.model_kind))
            )
        )
    if keep and filters.scientific_origin is not None:
        keep = set(
            session.scalars(
                select(Kinetics.id).where(
                    Kinetics.id.in_(keep), Kinetics.scientific_origin == ScientificOriginKind(filters.scientific_origin)
                )
            )
        )
    if keep and filters.has_source_constraint:
        lot_id = None
        if filters.level_of_theory_ref is not None:
            lot_id = resolve_level_of_theory_ref(session, filters.level_of_theory_ref)
            if lot_id is None:
                return []  # an unknown level of theory keeps nothing
        links: dict[int, set[int]] = {i: set() for i in keep}
        for record_id, calculation_id in session.execute(
            select(KineticsSourceCalculation.kinetics_id, KineticsSourceCalculation.calculation_id).where(KineticsSourceCalculation.kinetics_id.in_(keep))
        ):
            links[record_id].add(calculation_id)
        keep = filter_by_provenance(session, links, level_of_theory_id=lot_id, **filters.provenance())
    return [i for i in ids if i in keep]


def scan_population(session: Session, *, reaction_entry_id: int, request: KineticsRequest) -> PopulationScan:
    """Partition the entry's kinetics rows by the caller's filters and review state; load nothing else.

    In order: rows the read profile hides are not part of this request's world (never counted, never listed, never
    named in a refusal); the caller's filters narrow the rest; a rejected or deprecated row is kept out unless the
    request lifted that default; a row below the caller's own review floor is kept out; the remainder is the
    population. Rows kept out by review are listed with why. A reference-tier row is never part of the population and
    never listed: it is only counted.

    :raises NotFoundError: if the reaction entry does not exist.
    :raises CodedValueError: ``kinetics_selection_population_too_large`` when the population exceeds
        ``request.max_candidates``. Nothing is assessed, nothing is chosen from a prefix, and the count named is of
        rows that passed the filters and the review defaults.
    """
    if session.get(ReactionEntry, reaction_entry_id) is None:
        raise not_found("reaction_entry", row_id=reaction_entry_id)
    elig = request.eligibility
    effective = frozenset(
        visible_statuses(
            min_review_status=request.min_review_status,
            include_rejected=elig.include_rejected,
            include_deprecated=elig.include_deprecated,
        )
    )
    all_ids = list(
        session.scalars(select(Kinetics.id).where(Kinetics.reaction_entry_id == reaction_entry_id).order_by(Kinetics.id))
    )
    badges = fetch_review_badges(session, record_type=SubmissionRecordType.kinetics, record_ids=all_ids)
    # Rows the read profile itself hides (under ``curated``: everything below ``approved``) are not part of
    # this request's world at all: never counted, never listed, never named in a refusal.
    profile_visible = frozenset(
        visible_statuses(min_review_status=None, include_rejected=True, include_deprecated=True)
    )
    scientific, reference = split_reference(badges, all_ids)
    ids = [i for i in scientific if badges[i].status in profile_visible]
    withdrawn = withdrawn_under_profile(session, SubmissionRecordType.kinetics, ids)
    ids = [i for i in ids if i not in withdrawn]
    status = {i: badges[i].status for i in ids}
    kept = apply_filters(session, ids, request.filters)
    population: list[int] = []
    excluded: list[tuple[int, RecordReviewStatus, str]] = [
        (i, badges[i].status, REASON_SOURCE_WITHDRAWN) for i in sorted(withdrawn)
    ]
    terminal_excluded: dict[str, int] = {}
    below_floor = 0
    for i in kept:
        default = review_default(status[i])
        if default is not None and not elig.lifts(default):
            excluded.append((i, status[i], REASON_TERMINAL))
            terminal_excluded[default] = terminal_excluded.get(default, 0) + 1
        elif status[i] not in effective:
            excluded.append((i, status[i], REASON_BELOW_FLOOR))
            below_floor += 1
        else:
            population.append(i)
    if len(population) > request.max_candidates:
        raise CodedValueError(
            CODE_POPULATION_TOO_LARGE,
            f"{len(population)} visible kinetics records exceed the selection limit of {request.max_candidates}; "
            "nothing was assessed and no record was chosen from a subset.",
            context={"visible_candidates": len(population), "limit": request.max_candidates},
            message_prefix=False,
        )
    return PopulationScan(
        reaction_entry_id=reaction_entry_id,
        effective_statuses=effective,
        population_ids=tuple(population),
        review_status=status,
        excluded=tuple(excluded),
        total_rows=len(ids),
        cap=request.max_candidates,
        considered=len(ids),
        removed_by_filters=len(ids) - len(kept),
        removed_by_floor=below_floor,
        terminal_excluded=terminal_excluded,
        reference_not_shown=selection_reference_count(
            badges,
            reference,
            keep=lambda ref_ids: apply_filters(session, ref_ids, request.filters),
            include_rejected=elig.include_rejected,
            include_deprecated=elig.include_deprecated,
            min_review_status=request.min_review_status,
        ),
    )


def load_population(session: Session, scan: PopulationScan) -> LoadedPopulation:
    """Load and normalise the scanned population."""
    entry = session.get(ReactionEntry, scan.reaction_entry_id)
    if entry is None:
        raise not_found("reaction_entry", row_id=scan.reaction_entry_id)
    subject = load_subject(session, entry)
    if not scan.population_ids:
        return LoadedPopulation(entry=entry, subject=subject, rows=[])
    rows = list(
        session.scalars(
            select(Kinetics).where(Kinetics.id.in_(scan.population_ids)).options(*_LOAD_OPTIONS).order_by(Kinetics.id)
        ).all()
    )
    unavailable = unavailable_evidence(session, rows)
    return LoadedPopulation(
        entry=entry,
        subject=subject,
        rows=rows,
        candidates=normalize_rows(session, entry, rows, scan.review_status, unavailable),
        unavailable=unavailable,
    )


def load_subject(session: Session, entry: ReactionEntry) -> KineticsSubject:
    """The reaction entry's participants in its stored orientation, as public refs and identity facts."""
    rows = session.execute(
        select(ReactionEntryStructureParticipant.role, SpeciesEntry, Species)
        .join(SpeciesEntry, SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id)
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(ReactionEntryStructureParticipant.reaction_entry_id == entry.id)
        .order_by(ReactionEntryStructureParticipant.role, ReactionEntryStructureParticipant.participant_index)
    ).all()

    def fact(species_entry: SpeciesEntry, species: Species) -> SpeciesFact:
        return SpeciesFact(
            species_entry_ref=species_entry.public_ref,
            inchi_key=species.inchi_key,
            charge=species.charge,
            multiplicity=species.multiplicity,
            isotope_key=species_entry.isotope_key,
            electronic_state_kind=species_entry.electronic_state_kind.value,
            entry_kind=species_entry.kind.value,
        )

    return KineticsSubject(
        reaction_entry_ref=entry.public_ref,
        reactants=tuple(fact(e, s) for role, e, s in rows if role is ReactionRole.reactant),
        products=tuple(fact(e, s) for role, e, s in rows if role is ReactionRole.product),
    )


_ENERGY_ROLES = frozenset(
    {KineticsCalculationRole.ts_energy, KineticsCalculationRole.reactant_energy, KineticsCalculationRole.product_energy}
)


def _declared_levels(session: Session, protocols: dict[str, dict | None]) -> dict[str, list[dict]]:
    """The levels of theory of each record's own protocol-declared electronic-energy calculations."""
    wanted = {
        support["calculation_ref"]
        for protocol in protocols.values()
        if protocol
        for support in protocol.get("supporting_calculations") or ()
        if support["purpose"] == "electronic_energy"
    }
    by_ref: dict[str, tuple[str | None, str | None]] = {}
    if wanted:
        for ref, method, basis in session.execute(
            select(Calculation.public_ref, LevelOfTheory.method, LevelOfTheory.basis)
            .outerjoin(LevelOfTheory, LevelOfTheory.id == Calculation.lot_id)
            .where(Calculation.public_ref.in_(wanted))
        ):
            by_ref[ref] = (method, basis)
    levels: dict[str, list[dict]] = {}
    for kinetics_ref, protocol in protocols.items():
        for support in (protocol or {}).get("supporting_calculations") or ():
            if support["purpose"] != "electronic_energy":
                continue
            method, basis = by_ref.get(support["calculation_ref"], (None, None))
            levels.setdefault(kinetics_ref, []).append(
                {
                    "source": "protocol_declared",
                    "role": "electronic_energy",
                    "calculation_ref": support["calculation_ref"],
                    "method": method,
                    "basis": basis,
                }
            )
    return levels


def _record_declared_levels(session: Session, rows: list[Kinetics]) -> dict[str, dict]:
    """The level of theory each record itself declared for its energies (``kinetics.energy_level_of_theory_id``).

    The depositor's claim about the whole record, stated without any calculation being uploaded. A level merged
    into another is read as the row it was merged into, as every other level-of-theory read does. A record that
    declared none is absent from the result; nothing is taken from a calculation or a sibling.
    """
    stored = {k.public_ref: k.energy_level_of_theory_id for k in rows if k.energy_level_of_theory_id is not None}
    if not stored:
        return {}
    canonical = {lot_id: canonical_level_of_theory_id(session, lot_id) for lot_id in set(stored.values())}
    lots = {
        lot.id: lot
        for lot in session.scalars(select(LevelOfTheory).where(LevelOfTheory.id.in_(set(canonical.values()))))
    }
    return {
        ref: {
            "source": "record_declared",
            "role": "electronic_energy",
            "level_of_theory_ref": lots[canonical[lot_id]].public_ref,
            "method": lots[canonical[lot_id]].method,
            "basis": lots[canonical[lot_id]].basis,
        }
        for ref, lot_id in stored.items()
        if canonical[lot_id] in lots
    }


def _declaration(model, raw) -> tuple[str, dict | None]:
    if raw is None:
        return "absent", None
    try:
        return "valid", model.model_validate(raw).model_dump(mode="json")
    except ValueError:
        return "unreadable", None


def _determination_facts(session: Session, ids: set[int]) -> dict[int, DeterminationFacts]:
    if not ids:
        return {}
    rows = session.execute(
        select(
            KineticsDetermination,
            TransitionStateEntry.public_ref,
            Network.public_ref,
            NetworkChannel.channel_key,
        )
        .outerjoin(
            TransitionStateEntry, TransitionStateEntry.id == KineticsDetermination.target_transition_state_entry_id
        )
        .outerjoin(NetworkChannel, NetworkChannel.id == KineticsDetermination.target_network_channel_id)
        .outerjoin(Network, Network.id == NetworkChannel.network_id)
        .where(KineticsDetermination.id.in_(ids))
    ).all()
    return {
        det.id: DeterminationFacts(
            determination_ref=det.public_ref,
            direction=det.direction.value,
            target_kind=det.target_kind.value,
            transition_state_entry_ref=ts_ref,
            network_ref=network_ref,
            channel_key=channel_key,
        )
        for det, ts_ref, network_ref, channel_key in rows
    }


def _network_context(session: Session, ids: set[int]) -> dict[int, tuple[str, str | None]]:
    """``network_kinetics.id`` -> (``network_ref/channel_key``, solve public ref) for network-linked fits."""
    if not ids:
        return {}
    from app.db.models.network_pdep import NetworkSolve

    rows = session.execute(
        select(NetworkKinetics.id, Network.public_ref, NetworkChannel.channel_key, NetworkSolve.public_ref)
        .join(NetworkChannel, NetworkChannel.id == NetworkKinetics.channel_id)
        .join(Network, Network.id == NetworkChannel.network_id)
        .join(NetworkSolve, NetworkSolve.id == NetworkKinetics.solve_id)
        .where(NetworkKinetics.id.in_(ids))
    ).all()
    return {i: (f"{net}/{key}", solve) for i, net, key, solve in rows}


def unavailable_evidence(session: Session, rows: list[Kinetics]) -> frozenset[str]:
    """The calculations (sources and the parents they rest on) and network solves these records cite that the reader cannot open: withheld, or naming no row.

    Withheld == unknown: such evidence is treated exactly like a reference to nothing, so a withheld supporting
    calculation
    (a source link, a protocol citation) or a withheld network solve does not count under ``curated``. Empty, with no
    statement, without a review floor: an exploratory selection is unchanged.
    """
    refs: set[str] = set()
    for k in rows:
        for link in k.source_calculations:
            if link.calculation is not None:
                refs.add(link.calculation.public_ref)
                refs.update(dep.parent_calculation.public_ref for dep in link.calculation.child_dependencies)
        for support in (k.protocol_declaration or {}).get("supporting_calculations") or ():
            if isinstance(support, dict) and support.get("calculation_ref"):
                refs.add(support["calculation_ref"])
    network = _network_context(session, {k.network_kinetics_id for k in rows if k.network_kinetics_id})
    refs.update(solve for _, solve in network.values() if solve)
    return frozenset(unavailable_refs(session, refs))


def _without_unavailable(protocol: dict | None, unavailable: frozenset[str]) -> dict | None:
    """The protocol without the supporting calculations the reader cannot open."""
    if not unavailable or not protocol or not protocol.get("supporting_calculations"):
        return protocol
    return {
        **protocol,
        "supporting_calculations": [
            s for s in protocol["supporting_calculations"] if s.get("calculation_ref") not in unavailable
        ],
    }


def normalize_rows(
    session: Session,
    entry: ReactionEntry,
    rows: list[Kinetics],
    review_status: dict[int, RecordReviewStatus],
    unavailable: frozenset[str] = frozenset(),
) -> dict[int, NormalizedKinetics]:
    """Normalise loaded rows (children eager-loaded) into assessor inputs; ``id_rank`` follows the given order.

    The rows must be ordered by id for ``id_rank`` to be an id ordinal.
    """
    determinations = _determination_facts(session, {k.determination_id for k in rows if k.determination_id})
    network = _network_context(session, {k.network_kinetics_id for k in rows if k.network_kinetics_id})
    collider_refs: dict[int, str] = {}
    collider_ids = {e.collider_species_id for k in rows for e in k.third_body_efficiencies}
    if collider_ids:
        for species_id, ref in session.execute(
            select(Species.id, Species.public_ref).where(Species.id.in_(collider_ids))
        ):
            collider_refs[species_id] = ref
    # The entry's own participants: its orientation and its species entries, not the graph reaction's.
    sides = entry_sides(entry)
    reactant_stoichiometries = stoichiometries(sides.consumes)
    product_stoichiometries = stoichiometries(sides.produces)
    protocols: dict[str, dict | None] = {}
    for k in rows:
        protocols[k.public_ref] = _without_unavailable(
            _declaration(StoredKineticsProtocolDeclaration, k.protocol_declaration)[1], unavailable
        )
    declared_levels = _declared_levels(session, protocols)
    record_levels = _record_declared_levels(session, rows)
    candidates: dict[int, NormalizedKinetics] = {}
    for rank, k in enumerate(rows, start=1):
        linked_levels = [
            {
                "source": "source_link",
                "role": link.role.value,
                "calculation_ref": link.calculation.public_ref,
                "method": link.calculation.lot.method if link.calculation.lot is not None else None,
                "basis": link.calculation.lot.basis if link.calculation.lot is not None else None,
            }
            for link in sorted(k.source_calculations, key=lambda x: (x.role.value, x.calculation.public_ref))
            if link.role in _ENERGY_ROLES
            and link.calculation is not None
            and link.calculation.public_ref not in unavailable
        ]
        applicability_state, applicability = _declaration(
            StoredKineticsApplicabilityDeclaration, k.applicability_declaration
        )
        protocol_state, protocol = _declaration(StoredKineticsProtocolDeclaration, k.protocol_declaration)
        protocol = _without_unavailable(protocol, unavailable)
        chebyshev = None
        if k.chebyshev is not None:
            c = k.chebyshev
            chebyshev = {
                "tmin_k": c.tmin_k, "tmax_k": c.tmax_k, "pmin_bar": c.pmin_bar, "pmax_bar": c.pmax_bar,
                "n_temperature": c.n_temperature, "n_pressure": c.n_pressure,
                "has_coefficients": bool(c.coefficients),
            }
        net_ref, solve_ref = network.get(k.network_kinetics_id, (None, None)) if k.network_kinetics_id else (None, None)
        if solve_ref in unavailable:
            # A fit is gated through its solve: with the solve unavailable the record's link to the fit reads as absent.
            net_ref, solve_ref = None, None
        candidates[k.id] = NormalizedKinetics(
            kinetics_ref=k.public_ref,
            review_status=review_status[k.id],
            created_at=k.created_at,
            id_rank=rank,
            scientific_origin=k.scientific_origin.value,
            model_kind=k.model_kind.value,
            direction=k.direction.value if k.direction is not None else None,
            is_third_body=k.is_third_body,
            tmin_k=k.tmin_k,
            tmax_k=k.tmax_k,
            pressure_context=k.pressure_context.value if k.pressure_context is not None else None,
            pressure_bar=k.pressure_bar,
            a=k.a,
            a_units=k.a_units.value if k.a_units is not None else None,
            degeneracy=k.degeneracy,
            degeneracy_convention=k.degeneracy_convention.value,
            representation_role=k.representation_role.value if k.representation_role is not None else None,
            determination=determinations.get(k.determination_id) if k.determination_id else None,
            applicability_state=applicability_state,
            applicability=applicability,
            protocol_state=protocol_state,
            protocol=protocol,
            arrhenius_terms=len(k.arrhenius_entries),
            plog_pressures_bar=tuple(sorted(p.pressure_bar for p in k.plog_entries)),
            plog_term_spans_bar=tuple(plog_term_spans(k.plog_entries)) if k.model_kind.value == "multi_plog" else (),
            chebyshev=chebyshev,
            has_falloff=k.falloff is not None,
            efficiencies={collider_refs[e.collider_species_id]: e.efficiency for e in k.third_body_efficiencies},
            network_channel_ref=net_ref,
            network_solve_ref=solve_ref,
            reactant_stoichiometries=reactant_stoichiometries,
            product_stoichiometries=product_stoichiometries,
            t0_k=k.t0_k,
            arrhenius_units=tuple(
                (e.a_units.value if e.a_units is not None else None)
                for e in sorted(k.arrhenius_entries, key=lambda e: e.entry_index)
            ),
            plog_units=tuple(
                (e.a_units.value if e.a_units is not None else None)
                for e in sorted(k.plog_entries, key=lambda e: (e.term_index, e.pressure_bar, e.entry_index))
            ),
            falloff=(
                {
                    "low_a_units": k.falloff.low_a_units.value if k.falloff.low_a_units is not None else None,
                    "low_a": k.falloff.low_a,
                    "troe_alpha": k.falloff.troe_alpha,
                    "troe_t3": k.falloff.troe_t3,
                    "troe_t1": k.falloff.troe_t1,
                    "troe_t2": k.falloff.troe_t2,
                    "sri_a": k.falloff.sri_a,
                    "sri_b": k.falloff.sri_b,
                    "sri_c": k.falloff.sri_c,
                    "sri_d": k.falloff.sri_d,
                    "sri_e": k.falloff.sri_e,
                }
                if k.falloff is not None
                else None
            ),
            energy_levels=(
                *([record_levels[k.public_ref]] if k.public_ref in record_levels else []),
                *declared_levels.get(k.public_ref, []),
                *linked_levels,
            ),
        )
    return candidates
