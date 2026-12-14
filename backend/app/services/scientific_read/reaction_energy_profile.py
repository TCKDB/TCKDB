"""Reaction energy profiles, and the energy lookups behind the ML export's electronic barrier.

Two separate definitions live here. The ML barrier lookups (:func:`species_entry_energy_at_lot`,
:func:`ts_calculation_energies`, :func:`ts_entries`, :func:`ml_energy_row_floor`) pick the lowest energy at a level
across every program, under the ML export's approved-only calculation floor, and are unchanged. The profile read
(:func:`build_energy_profiles`) picks per level (up to spin treatment) AND program, treats calculations as evidence
(rejected and deprecated never used, the rest badged), skips optimisations recorded as not converged, and lists a
transition-state entry with no complete profile under ``unavailable`` with a code. The two share only the ranking idea
(single points before optimisation energies, lowest wins, ties by calculation ref).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

from sqlalchemy import literal, select
from sqlalchemy.orm import Session

from app.chemistry.units import HARTREE_TO_KJ_MOL
from app.db.models.calculation import Calculation, CalculationOptResult, CalculationSPResult
from app.db.models.common import KineticsCalculationRole, ReactionRole, RecordReviewStatus, SubmissionRecordType
from app.db.models.kinetics import Kinetics, KineticsSourceCalculation
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.reaction import ReactionEntryStructureParticipant
from app.db.models.record_review import RecordReview
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import SpeciesEntry
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.schemas.reads.scientific_common import REVIEW_RANK, LevelOfTheorySummary
from app.schemas.reads.scientific_reaction_energy_profile import (
    CitedCalculation,
    EnergyProfileMolecule,
    EnergyProfileRequestEcho,
    EnergyProfileSameEnergies,
    EnergyProfileSameEnergiesCalculation,
    EnergyProfileSoftware,
    EnergyProfileTransitionState,
    EnergyProfileUnavailable,
    EnergyProfileUnavailableCode,
    EnergyProfileValues,
    KineticsCitedEnergies,
    ReactionEnergyProfile,
    ReactionEnergyProfileResponse,
)
from app.services.calculation_levels import (
    declared_scheme_level_ids,
    kinetics_closed_shell_exempt,
    kinetics_level_fields_match,
    kinetics_spin_facts,
    level_spin_value,
)
from app.services.scientific_read import reference_tier
from app.services.scientific_read.common import (
    evidence_usable_statuses,
    fetch_review_badges,
    review_floor_predicate,
    visible_statuses,
    where_visible,
)
from app.services.scientific_read.hidden_by_default import (
    hidden_by_default_from_statuses,
    record_hidden_by_default,
)
from app.services.scientific_read.profile import ResolvedReadProfile
from app.services.scientific_read.transport import _bulk_lot_summaries


def ml_energy_row_floor(profile: ResolvedReadProfile) -> Any:
    """The review floor on the ML export's ENERGY ROWS: a named exception to the evidence rule.

    The ML export's rows are calculations (a geometry with the energies, frequencies and Hessian computed at it), so a
    calculation is a RECORD of the dataset, not linked evidence of another record, and it keeps the ``approved`` floor under
    ``curated``: a row is left out whatever its review state below it, and the barrier and reactant sums read only those rows.
    Everything else nested in an ML record follows the evidence rule (conformer observations and groups:
    :func:`_conformer_refs`; the listed thermo, kinetics and transition-state records keep the record floor as in every list).
    Dataset releases are unchanged. ``None`` without a review floor (exploratory), so nothing is added to the statement.
    """
    return review_floor_predicate(Calculation.id, SubmissionRecordType.calculation, profile=profile)


def species_entry_energy_at_lot(
    session: Session, species_entry_id: int, lot_id: int, profile: ResolvedReadProfile
) -> tuple[float, str, str] | None:
    """Lowest electronic energy for a species entry at ONE level of theory, with where it came from.

    Returns ``(energy_hartree, energy_type, calculation_ref)`` or ``None``. Single-point energies are used before
    optimisation final energies, and the lowest value wins (the lowest-conformer convention, inside one level). Used to
    assemble a same-level reactant energy sum for the electronic barrier; the barrier record carries the calculation
    each reactant energy came from.
    """
    shown = ml_energy_row_floor(profile)
    sp_rows = session.execute(
        where_visible(
            select(CalculationSPResult.electronic_energy_hartree, Calculation.public_ref)
            .join(Calculation, Calculation.id == CalculationSPResult.calculation_id)
            .where(
                Calculation.species_entry_id == species_entry_id,
                Calculation.lot_id == lot_id,
                CalculationSPResult.electronic_energy_hartree.is_not(None),
            ),
            shown,
        )
    ).all()
    if sp_rows:
        energy, ref = min(sp_rows, key=lambda r: (r[0], r[1]))
        return energy, "single_point", ref
    opt_rows = session.execute(
        where_visible(
            select(CalculationOptResult.final_energy_hartree, Calculation.public_ref)
            .join(Calculation, Calculation.id == CalculationOptResult.calculation_id)
            .where(
                Calculation.species_entry_id == species_entry_id,
                Calculation.lot_id == lot_id,
                CalculationOptResult.final_energy_hartree.is_not(None),
            ),
            shown,
        )
    ).all()
    if opt_rows:
        energy, ref = min(opt_rows, key=lambda r: (r[0], r[1]))
        return energy, "optimization", ref
    return None


def ts_calculation_energies(
    session: Session, ts_entry_id: int, profile: ResolvedReadProfile
) -> list[tuple[float, str, Calculation]]:
    """EVERY electronic energy of EVERY shown calculation of one TS entry: ``(energy_hartree, energy_type, calculation)``.

    Nothing is dropped and nothing is chosen: two single points at one level are two entries, and an optimisation final
    energy is an entry beside them (as the species-side ``energies`` list is). Callers group by level of theory; the
    lowest-within-a-level convention is applied only to compute a barrier, and each barrier names the calculation it
    used.
    """
    # Hidden calculations are not candidates: their energies would otherwise set the barrier.
    shown = ml_energy_row_floor(profile)
    sp_rows = session.execute(
        where_visible(
            select(CalculationSPResult.electronic_energy_hartree, Calculation)
            .join(Calculation, Calculation.id == CalculationSPResult.calculation_id)
            .where(
                Calculation.transition_state_entry_id == ts_entry_id,
                CalculationSPResult.electronic_energy_hartree.is_not(None),
            ),
            shown,
        )
    ).all()
    opt_rows = session.execute(
        where_visible(
            select(CalculationOptResult.final_energy_hartree, Calculation)
            .join(Calculation, Calculation.id == CalculationOptResult.calculation_id)
            .where(
                Calculation.transition_state_entry_id == ts_entry_id,
                CalculationOptResult.final_energy_hartree.is_not(None),
            ),
            shown,
        )
    ).all()
    return [(e, "single_point", c) for e, c in sp_rows] + [(e, "optimization", c) for e, c in opt_rows]


def ts_entries(session: Session, reaction_entry_id: int, profile: ResolvedReadProfile) -> list[TransitionStateEntry]:
    """EVERY transition-state entry of a reaction entry that the profile shows, in DISPLAY order.

    Review rank, then deposition time newest first, then id descending: a listing
    order, never a pick; all entries are returned. A hidden entry is not in the population, so it is neither listed nor
    named.
    """
    entries = list(
        session.scalars(
            where_visible(
                select(TransitionStateEntry)
                .join(
                    TransitionState,
                    TransitionState.id == TransitionStateEntry.transition_state_id,
                )
                .where(TransitionState.reaction_entry_id == reaction_entry_id),
                review_floor_predicate(
                    TransitionStateEntry.id, SubmissionRecordType.transition_state_entry, profile=profile
                ),
            )
        ).all()
    )
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.transition_state_entry,
        record_ids=[e.id for e in entries],
    )
    entries.sort(key=lambda e: (REVIEW_RANK[badges[e.id].status], -e.created_at.timestamp(), -e.id))
    return entries


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Point:
    calculation_id: int
    energy: float
    energy_type: str
    calculation_ref: str
    lot_id: int
    #: ``None`` when the calculation has no software release.
    software: EnergyProfileSoftware | None
    review_status: RecordReviewStatus
    convergence_unrecorded: bool

    @property
    def program(self) -> str | None:
        return self.software.program if self.software is not None else None


def _lowest(points: list[_Point]) -> _Point:
    """Single points first; else optimisation energies, explicitly converged ones before unrecorded ones.

    Within the chosen group the lowest energy wins, ties by calculation ref.
    """
    single_points = [p for p in points if p.energy_type == "single_point"]
    optimisations = [p for p in points if p.energy_type != "single_point"]
    converged = [p for p in optimisations if not p.convergence_unrecorded]
    return min(single_points or converged or optimisations, key=lambda p: (p.energy, p.calculation_ref))


def _owner_points(
    session: Session,
    *,
    species_entry_ids: list[int],
    ts_entry_ids: list[int],
    min_review_status: RecordReviewStatus | None,
) -> tuple[dict[int, list[_Point]], dict[int, list[_Point]]]:
    """Every usable electronic energy with a level, for all owners at once (one statement per energy table).

    The calculations are evidence of the profile: rejected and deprecated ones are never used, and
    ``min_review_status`` narrows further; each point carries its calculation's badge. An optimisation recorded as not
    converged is left out; one with no convergence record is used and marked.
    """
    usable = evidence_usable_statuses(min_review_status)
    owner = Calculation.species_entry_id.in_(species_entry_ids) | Calculation.transition_state_entry_id.in_(
        ts_entry_ids
    )
    raw: list[tuple] = []
    for energy_type, result_model, energy_column in (
        ("single_point", CalculationSPResult, CalculationSPResult.electronic_energy_hartree),
        ("optimization", CalculationOptResult, CalculationOptResult.final_energy_hartree),
    ):
        converged = CalculationOptResult.converged if energy_type == "optimization" else literal(True)
        stmt = (
            select(
                Calculation.id,
                Calculation.species_entry_id,
                Calculation.transition_state_entry_id,
                energy_column,
                Calculation.public_ref,
                Calculation.lot_id,
                Software.name,
                SoftwareRelease.version,
                SoftwareRelease.revision,
                SoftwareRelease.build,
                converged,
            )
            .join(Calculation, Calculation.id == result_model.calculation_id)
            .outerjoin(SoftwareRelease, SoftwareRelease.id == Calculation.software_release_id)
            .outerjoin(Software, Software.id == SoftwareRelease.software_id)
            .where(owner, Calculation.lot_id.is_not(None), energy_column.is_not(None))
        )
        if energy_type == "optimization":
            stmt = stmt.where(CalculationOptResult.converged.is_not(False))
        raw.extend((energy_type, *row) for row in session.execute(stmt).all())
    badges = fetch_review_badges(
        session, record_type=SubmissionRecordType.calculation, record_ids={row[1] for row in raw}
    )
    by_species: dict[int, list[_Point]] = defaultdict(list)
    by_ts: dict[int, list[_Point]] = defaultdict(list)
    for energy_type, calc_id, se_id, ts_id, energy, ref, lot_id, name, version, revision, build, converged in raw:
        status = badges[calc_id].status
        if status not in usable:
            continue
        point = _Point(
            calc_id,
            energy,
            energy_type,
            ref,
            lot_id,
            EnergyProfileSoftware(program=name, version=version, revision=revision, build=build)
            if name is not None
            else None,
            status,
            energy_type == "optimization" and converged is None,
        )
        if se_id is not None:
            by_species[se_id].append(point)
        if ts_id is not None:
            by_ts[ts_id].append(point)
    return by_species, by_ts


def _participants(session: Session, reaction_entry_id: int) -> dict[ReactionRole, list[tuple[int, str, int]]]:
    """``(species_entry_id, ref, count)`` per side, in slot order; a species listed twice is one row with count 2."""
    rows = session.execute(
        select(ReactionEntryStructureParticipant.role, SpeciesEntry.id, SpeciesEntry.public_ref)
        .join(SpeciesEntry, SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id)
        .where(ReactionEntryStructureParticipant.reaction_entry_id == reaction_entry_id)
        .order_by(ReactionEntryStructureParticipant.role, ReactionEntryStructureParticipant.participant_index)
    ).all()
    sides: dict[ReactionRole, dict[int, list]] = {ReactionRole.reactant: {}, ReactionRole.product: {}}
    for role, se_id, ref in rows:
        if role in sides:
            sides[role].setdefault(se_id, [ref, 0])[1] += 1
    return {role: [(se_id, ref, n) for se_id, (ref, n) in side.items()] for role, side in sides.items()}


def _visible_ts_entries(
    session: Session,
    reaction_entry_id: int,
    *,
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None,
    hidden_by_scope: dict[str, dict[str, int]],
) -> list[tuple[TransitionStateEntry, RecordReviewStatus]]:
    """The reaction entry's own transition-state entries the request shows, in display order, with their badges.

    Display order is review rank, then deposition time newest first, then id descending: a listing order, never a pick.
    Hidden ones are counted in ``request.hidden_by_default``.
    """
    entries = list(
        session.scalars(
            select(TransitionStateEntry)
            .join(TransitionState, TransitionState.id == TransitionStateEntry.transition_state_id)
            .where(TransitionState.reaction_entry_id == reaction_entry_id)
        ).all()
    )
    badges = fetch_review_badges(
        session, record_type=SubmissionRecordType.transition_state_entry, record_ids=[e.id for e in entries]
    )
    visible = visible_statuses(
        min_review_status=min_review_status, include_rejected=include_rejected, include_deprecated=include_deprecated
    )
    block = hidden_by_default_from_statuses(
        [badges[e.id].status for e in entries],
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        min_review_status=min_review_status,
    )
    record_hidden_by_default(block, scope=("energy_profile_ts", reaction_entry_id))
    if block is not None:
        hidden_by_scope["transition_state_entries"] = dict(block.counts)
    shown = [(e, badges[e.id].status) for e in entries if badges[e.id].status in visible]
    shown.sort(key=lambda pair: (REVIEW_RANK[pair[1]], -pair[0].created_at.timestamp(), -pair[0].id))
    return shown


#: Largest per-point difference, in hartree, at which two profiles count as giving the same energies.
SAME_ENERGY_TOLERANCE_HARTREE = 1e-6


class _ProfilePoint(NamedTuple):
    role: Literal["reactant", "transition_state", "product"]
    species_entry_ref: str | None
    count: int
    level_ref: str
    energy_type: Literal["single_point", "optimization"]
    energy: float
    review_status: RecordReviewStatus
    calculation_ref: str


def _profile_points(profile: ReactionEnergyProfile) -> list[_ProfilePoint]:
    """A profile's points: reactants, then the transition state, then products."""

    def side(role: Literal["reactant", "product"], molecules: list[EnergyProfileMolecule]) -> list[_ProfilePoint]:
        return [
            _ProfilePoint(
                role,
                m.species_entry_ref,
                m.count,
                m.level_of_theory.level_of_theory_ref,
                m.energy_type,
                m.electronic_energy_hartree,
                m.review_status,
                m.calculation_ref,
            )
            for m in molecules
        ]

    ts = profile.transition_state
    ts_point = _ProfilePoint(
        "transition_state",
        None,
        1,
        ts.level_of_theory.level_of_theory_ref,
        ts.energy_type,
        ts.electronic_energy_hartree,
        ts.review_status,
        ts.calculation_ref,
    )
    return [*side("reactant", profile.reactants), ts_point, *side("product", profile.products)]


def _absorb_unstated_spin(
    entry_profiles: list[tuple[str, ReactionEnergyProfile]],
    lot_rows: dict[str, LevelOfTheory],
    scheme_ids: set[int],
) -> list[tuple[str, ReactionEnergyProfile]]:
    """List a profile whose points state no spin treatment under the profile that states it, when the energies agree.

    ``lot_rows`` maps a level's public ref to its row. The two profiles must share the program, agree on every level
    field but spin, list the same participants with the same counts, and agree on every point's energy within
    :data:`SAME_ENERGY_TOLERANCE_HARTREE`. Nothing is copied between them; the first matching profile in order takes it.
    """

    def stated(profile: ReactionEnergyProfile) -> bool | None:
        spins = {level_spin_value(lot_rows[p.level_ref]) is not None for p in _profile_points(profile)}
        return spins.pop() if len(spins) == 1 else None

    def agree(kept: ReactionEnergyProfile, other: ReactionEnergyProfile) -> bool:
        if kept.program != other.program:
            return False
        ts_kept = lot_rows[kept.level_of_theory.level_of_theory_ref]
        ts_other = lot_rows[other.level_of_theory.level_of_theory_ref]
        if not kinetics_level_fields_match(ts_kept, ts_other, scheme_ids=scheme_ids):
            return False
        a, b = _profile_points(kept), _profile_points(other)
        return len(a) == len(b) and all(
            pa[:3] == pb[:3] and abs(pa.energy - pb.energy) <= SAME_ENERGY_TOLERANCE_HARTREE
            for pa, pb in zip(a, b, strict=True)
        )

    absorbed: set[int] = set()
    for i, (_reference, other) in enumerate(entry_profiles):
        if stated(other) is not False:
            continue
        for _kept_reference, kept in entry_profiles:
            if stated(kept) is True and agree(kept, other):
                kept.same_energies_from.append(
                    EnergyProfileSameEnergies(
                        level_of_theory=other.level_of_theory,
                        energy_types=list(other.energy_types),
                        versions=list(other.versions),
                        largest_difference_hartree=max(
                            abs(pa.energy - pb.energy)
                            for pa, pb in zip(_profile_points(kept), _profile_points(other), strict=True)
                        ),
                        calculations=[
                            EnergyProfileSameEnergiesCalculation(
                                role=p.role,
                                species_entry_ref=p.species_entry_ref,
                                calculation_ref=p.calculation_ref,
                                energy_type=p.energy_type,
                                electronic_energy_hartree=p.energy,
                                review_status=p.review_status,
                            )
                            for p in _profile_points(other)
                        ],
                    )
                )
                absorbed.add(i)
                break
    return [rp for i, rp in enumerate(entry_profiles) if i not in absorbed]


def _label(lot: LevelOfTheorySummary) -> tuple[str, str, str]:
    return (lot.method, lot.basis or "", lot.level_of_theory_ref)


def _missing_kind(
    side: list[tuple[int, str, int]],
    by_species: dict[int, list[_Point]],
    at_level_of: Callable[[_Point], bool],
    program: str,
) -> str:
    """Why a side has no complete set at a level and ``program``: ``none``, ``no_program``, ``other_program``, ``complete``.

    ``at_level_of`` says whether a point is at the level (up to spin treatment, open-shell reference respected).
    """
    kinds: set[str] = set()
    for se_id, _ref, _n in side:
        at_level = [p for p in by_species.get(se_id, []) if at_level_of(p)]
        if any(p.program == program for p in at_level):
            continue
        if not at_level:
            kinds.add("none")
        elif all(p.program is None for p in at_level):
            kinds.add("no_program")
        else:
            kinds.add("other_program")
    for kind in ("none", "no_program", "other_program"):
        if kind in kinds:
            return kind
    return "complete"


def build_energy_profiles(
    session: Session,
    reaction_entry_id: int,
    *,
    include_rejected: bool = False,
    include_deprecated: bool = False,
    min_review_status: RecordReviewStatus | None = None,
    hidden_by_scope: dict[str, dict[str, int]] | None = None,
) -> tuple[list[ReactionEnergyProfile], list[EnergyProfileUnavailable]]:
    """Profiles and unavailable entries for one reaction entry's own participants and transition-state entries."""
    sides = _participants(session, reaction_entry_id)
    reactants, products = sides[ReactionRole.reactant], sides[ReactionRole.product]
    entries = _visible_ts_entries(
        session,
        reaction_entry_id,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        min_review_status=min_review_status,
        hidden_by_scope=hidden_by_scope if hidden_by_scope is not None else {},
    )
    by_species, by_ts = _owner_points(
        session,
        species_entry_ids=[se_id for se_id, _r, _n in reactants + products],
        ts_entry_ids=[e.id for e, _s in entries],
        min_review_status=min_review_status,
    )
    levels = _bulk_lot_summaries(
        session,
        {p.lot_id for points in (*by_species.values(), *by_ts.values()) for p in points},
    )

    lot_rows = {
        row.id: row
        for row in session.scalars(
            select(LevelOfTheory).where(
                LevelOfTheory.id.in_({p.lot_id for points in (*by_species.values(), *by_ts.values()) for p in points})
            )
        )
    }
    scheme_ids = declared_scheme_level_ids(session, lot_rows)
    lot_by_ref = {levels[lot_id].level_of_theory_ref: row for lot_id, row in lot_rows.items()}
    facts = kinetics_spin_facts(
        session, [p.calculation_id for points in (*by_species.values(), *by_ts.values()) for p in points]
    )
    all_participants = [se_id for se_id, _r, _n in reactants + products]

    def open_shell_spin(p: _Point) -> str | None:
        """The point's spin treatment when it constrains the open-shell reference, else ``None``."""
        spin = level_spin_value(lot_rows[p.lot_id])
        multiplicity, s_squared = facts.get(p.calculation_id, (None, None))
        if spin is None or multiplicity is None or kinetics_closed_shell_exempt(multiplicity, spin, s_squared):
            return None
        return spin

    def level_filters(ts_best: _Point, program: str) -> list[tuple[str | None, Callable[[_Point], bool]]]:
        """``(open-shell reference, point filter)`` per feasible reference, at the transition-state point's level.

        Every identity field but spin must agree (:func:`kinetics_level_fields_match`); open-shell points must share
        one spin reference, the transition state's when it is open-shell, else each spin among the candidates.
        """
        ts_lot = lot_rows[ts_best.lot_id]

        def fields_ok(p: _Point) -> bool:
            return kinetics_level_fields_match(ts_lot, lot_rows[p.lot_id], scheme_ids=scheme_ids)

        def with_reference(reference: str | None) -> Callable[[_Point], bool]:
            def at_level(p: _Point) -> bool:
                if not fields_ok(p):
                    return False
                spin = open_shell_spin(p)
                return spin is None or reference is None or spin == reference

            return at_level

        ts_reference = open_shell_spin(ts_best)
        if ts_reference is not None:
            return [(ts_reference, with_reference(ts_reference))]
        spins = sorted(
            {
                spin
                for se_id in all_participants
                for p in by_species.get(se_id, [])
                if p.program == program and fields_ok(p)
                for spin in [open_shell_spin(p)]
                if spin is not None
            }
        )
        return [(spin, with_reference(spin)) for spin in spins] or [(None, with_reference(None))]

    def molecule(
        se_id: int, ref: str, count: int, lot_id: int, program: str, at_level: Callable[[_Point], bool]
    ) -> EnergyProfileMolecule | None:
        at_key = [p for p in by_species.get(se_id, []) if p.program == program and at_level(p)]
        if not at_key:
            return None
        best = _lowest([p for p in at_key if p.lot_id == lot_id] or at_key)
        assert best.software is not None  # a program was matched
        return EnergyProfileMolecule(
            species_entry_ref=ref,
            count=count,
            calculation_ref=best.calculation_ref,
            level_of_theory=levels[best.lot_id],
            energy_type=best.energy_type,
            electronic_energy_hartree=best.energy,
            software=best.software,
            review_status=best.review_status,
            convergence_unrecorded=best.convergence_unrecorded,
        )

    profiles: list[ReactionEnergyProfile] = []
    unavailable: list[EnergyProfileUnavailable] = []
    for entry, entry_status in entries:
        ts_points = by_ts.get(entry.id, [])
        programmed = [p for p in ts_points if p.program is not None]
        entry_profiles: list[tuple[str, ReactionEnergyProfile]] = []
        entry_unavailable: list[EnergyProfileUnavailable] = []

        def refuse(
            code: EnergyProfileUnavailableCode,
            lot_id: int | None = None,
            program: str | None = None,
            *,
            entry=entry,
            entry_status=entry_status,
            bucket=entry_unavailable,
        ) -> None:
            lot = levels.get(lot_id) if lot_id is not None else None
            bucket.append(
                EnergyProfileUnavailable(
                    transition_state_entry_ref=entry.public_ref,
                    transition_state_entry_review_status=entry_status,
                    code=code,
                    level_of_theory=lot,
                    program=program,
                )
            )

        if not ts_points:
            refuse(EnergyProfileUnavailableCode.no_ts_energy)
        for lot_id in sorted({p.lot_id for p in ts_points} - {p.lot_id for p in programmed}):
            refuse(EnergyProfileUnavailableCode.no_program_recorded, lot_id)
        for lot_id, program in sorted({(p.lot_id, p.program) for p in programmed}):
            ts_best = _lowest([p for p in programmed if p.lot_id == lot_id and p.program == program])
            assert ts_best.software is not None  # programmed points only
            filters = level_filters(ts_best, program)
            # Keyed by the chosen calculations: references that pick the same points give one profile.
            complete: dict[tuple[str, ...], tuple[str, list[EnergyProfileMolecule], list[EnergyProfileMolecule]]] = {}
            for reference, at_level in filters:
                reactant_parts = [molecule(s, r, n, lot_id, program, at_level) for s, r, n in reactants]
                product_parts = [molecule(s, r, n, lot_id, program, at_level) for s, r, n in products]
                if reactants and products and None not in reactant_parts and None not in product_parts:
                    found_r = [m for m in reactant_parts if m is not None]
                    found_p = [m for m in product_parts if m is not None]
                    chosen = tuple(m.calculation_ref for m in (*found_r, *found_p))
                    complete.setdefault(chosen, (reference or "", found_r, found_p))
            for reference, found_reactants, found_products in complete.values():
                e_react = sum(m.electronic_energy_hartree * m.count for m in found_reactants)
                e_prod = sum(m.electronic_energy_hartree * m.count for m in found_products)
                used = [*found_reactants, *found_products, ts_best]
                profile = ReactionEnergyProfile(
                    transition_state_entry_ref=entry.public_ref,
                    transition_state_entry_review_status=entry_status,
                    level_of_theory=levels[lot_id],
                    program=program,
                    spin_treatments=sorted(
                        {
                            lot.spin_treatment
                            for lot in (
                                levels[lot_id],
                                *(m.level_of_theory for m in (*found_reactants, *found_products)),
                            )
                        },
                        key=lambda v: (v is None, v.value if v is not None else ""),
                    ),
                    energy_types=sorted({u.energy_type for u in used}),
                    versions=sorted(
                        {u.software.version for u in used if u.software}, key=lambda v: (v is None, v or "")
                    ),
                    reactants=found_reactants,
                    transition_state=EnergyProfileTransitionState(
                        transition_state_entry_ref=entry.public_ref,
                        calculation_ref=ts_best.calculation_ref,
                        level_of_theory=levels[ts_best.lot_id],
                        energy_type=ts_best.energy_type,
                        electronic_energy_hartree=ts_best.energy,
                        software=ts_best.software,
                        review_status=ts_best.review_status,
                        convergence_unrecorded=ts_best.convergence_unrecorded,
                    ),
                    products=found_products,
                    energy_hartree=EnergyProfileValues(
                        reactants=e_react, transition_state=ts_best.energy, products=e_prod
                    ),
                    relative_kj_mol=EnergyProfileValues(
                        reactants=0.0,
                        transition_state=(ts_best.energy - e_react) * HARTREE_TO_KJ_MOL,
                        products=(e_prod - e_react) * HARTREE_TO_KJ_MOL,
                    ),
                )
                entry_profiles.append((reference, profile))
            if complete:
                continue
            kinds = [
                (
                    "none" if not reactants else _missing_kind(reactants, by_species, f, program),
                    "none" if not products else _missing_kind(products, by_species, f, program),
                )
                for _reference, f in filters
            ]
            reactant_kind, product_kind = min(kinds, key=lambda k: (k[0] == "none", k[1] == "none"))
            if reactant_kind == "none":
                code = EnergyProfileUnavailableCode.no_reactant_energy_at_level
            elif product_kind == "none":
                code = EnergyProfileUnavailableCode.no_product_energy_at_level
            elif "no_program" in (reactant_kind, product_kind):
                code = EnergyProfileUnavailableCode.no_program_recorded
            else:
                code = EnergyProfileUnavailableCode.points_from_different_programs
            refuse(code, lot_id, program)
        # The open-shell reference breaks ties between profiles at one level and program.
        entry_profiles.sort(key=lambda rp: (_label(rp[1].level_of_theory), rp[1].program, rp[0]))
        entry_unavailable.sort(
            key=lambda u: (_label(u.level_of_theory) if u.level_of_theory else ("", "", ""), u.program or "")
        )
        entry_profiles = _absorb_unstated_spin(entry_profiles, lot_by_ref, scheme_ids)
        profiles.extend(profile for _reference, profile in entry_profiles)
        unavailable.extend(entry_unavailable)
    return profiles, unavailable


# ---------------------------------------------------------------------------
# Energies cited by kinetics
# ---------------------------------------------------------------------------

_CITED_ROLES = (
    KineticsCalculationRole.reactant_energy,
    KineticsCalculationRole.product_energy,
    KineticsCalculationRole.ts_energy,
)


def build_cited_energies(
    session: Session,
    reaction_entry_id: int,
    *,
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None,
    hidden_by_scope: dict[str, dict[str, int]],
) -> list[KineticsCitedEnergies]:
    """The energy calculations each visible kinetics record of the entry cites, with their energies (bulk statements)."""
    visible = visible_statuses(
        min_review_status=min_review_status, include_rejected=include_rejected, include_deprecated=include_deprecated
    )
    kinetics = session.execute(
        select(Kinetics.id, Kinetics.public_ref, RecordReview.status, RecordReview.evidence_basis)
        .outerjoin(
            RecordReview,
            (RecordReview.record_type == SubmissionRecordType.kinetics) & (RecordReview.record_id == Kinetics.id),
        )
        .where(Kinetics.reaction_entry_id == reaction_entry_id)
    ).all()
    statuses = {kid: (status or RecordReviewStatus.not_reviewed) for kid, _ref, status, _basis in kinetics}
    wall = reference_tier.wall_active(SubmissionRecordType.kinetics)
    reference = {kid for kid, _ref, _status, basis in kinetics if wall and reference_tier.is_reference_tier(basis)}
    block = hidden_by_default_from_statuses(
        (status for kid, status in statuses.items() if kid not in reference),
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        min_review_status=min_review_status,
    )
    record_hidden_by_default(block, scope=("energy_profile", reaction_entry_id))
    if block is not None:
        hidden_by_scope["kinetics_records"] = dict(block.counts)
    if wall:
        counted = reference_tier.count_statuses(
            include_rejected=include_rejected, include_deprecated=include_deprecated, min_review_status=min_review_status
        )
        reference_tier.record_reference_count(
            sum(1 for kid in reference if statuses[kid] in counted), scope=("energy_profile", reaction_entry_id)
        )
    shown = {kid: ref for kid, ref, _s, _b in kinetics if statuses[kid] in visible and kid not in reference}
    if not shown:
        return []
    cites = session.execute(
        select(
            KineticsSourceCalculation.kinetics_id,
            KineticsSourceCalculation.role,
            Calculation.id,
            Calculation.public_ref,
            LevelOfTheory.public_ref,
            Calculation.lot_id,
            SpeciesEntry.public_ref,
            TransitionStateEntry.public_ref,
            Software.name,
            SoftwareRelease.version,
            SoftwareRelease.revision,
            SoftwareRelease.build,
        )
        .join(Calculation, Calculation.id == KineticsSourceCalculation.calculation_id)
        .outerjoin(LevelOfTheory, LevelOfTheory.id == Calculation.lot_id)
        .outerjoin(SpeciesEntry, SpeciesEntry.id == Calculation.species_entry_id)
        .outerjoin(TransitionStateEntry, TransitionStateEntry.id == Calculation.transition_state_entry_id)
        .outerjoin(SoftwareRelease, SoftwareRelease.id == Calculation.software_release_id)
        .outerjoin(Software, Software.id == SoftwareRelease.software_id)
        .where(KineticsSourceCalculation.kinetics_id.in_(list(shown)), KineticsSourceCalculation.role.in_(_CITED_ROLES))
    ).all()
    calc_ids = {row[2] for row in cites}
    badges = fetch_review_badges(session, record_type=SubmissionRecordType.calculation, record_ids=calc_ids)
    energies: dict[int, tuple[str, float]] = {}
    if calc_ids:
        # Optimisation energies first, so a calculation that has a single point reads as that.
        for energy_type, result_model, column in (
            ("optimization", CalculationOptResult, CalculationOptResult.final_energy_hartree),
            ("single_point", CalculationSPResult, CalculationSPResult.electronic_energy_hartree),
        ):
            for cid, energy in session.execute(
                select(result_model.calculation_id, column).where(
                    result_model.calculation_id.in_(calc_ids), column.is_not(None)
                )
            ).all():
                energies[cid] = (energy_type, energy)
    lot_summaries = _bulk_lot_summaries(session, {row[5] for row in cites if row[5] is not None})
    out: dict[int, list[CitedCalculation]] = defaultdict(list)
    for kid, role, cid, ref, lot_ref, lot_id, se_ref, ts_ref, name, version, revision, build in cites:
        energy_type, energy = energies.get(cid, (None, None))
        out[kid].append(
            CitedCalculation(
                role=role.value,
                calculation_ref=ref,
                review_status=badges[cid].status,
                species_entry_ref=se_ref,
                transition_state_entry_ref=ts_ref,
                level_of_theory_ref=lot_ref,
                level_of_theory=lot_summaries.get(lot_id),
                software=(
                    EnergyProfileSoftware(program=name, version=version, revision=revision, build=build)
                    if name is not None
                    else None
                ),
                energy_type=energy_type,
                electronic_energy_hartree=energy,
            )
        )
    return [
        KineticsCitedEnergies(
            kinetics_ref=shown[kid], calculations=sorted(out[kid], key=lambda c: (c.role, c.calculation_ref))
        )
        for kid in sorted(out, key=lambda k: shown[k])
    ]


def get_reaction_energy_profile(
    session: Session,
    *,
    reaction_entry_id: int,
    reaction_entry_ref: str,
    include_rejected: bool = False,
    include_deprecated: bool = False,
    min_review_status: RecordReviewStatus | None = None,
) -> ReactionEnergyProfileResponse:
    hidden_by_scope: dict[str, dict[str, int]] = {}
    profiles, unavailable = build_energy_profiles(
        session,
        reaction_entry_id,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        min_review_status=min_review_status,
        hidden_by_scope=hidden_by_scope,
    )
    cited = build_cited_energies(
        session,
        reaction_entry_id,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        min_review_status=min_review_status,
        hidden_by_scope=hidden_by_scope,
    )
    return ReactionEnergyProfileResponse(
        request=EnergyProfileRequestEcho(
            reaction_entry_ref=reaction_entry_ref,
            include_rejected=include_rejected,
            include_deprecated=include_deprecated,
            min_review_status=min_review_status,
            hidden_by_default_by_scope=hidden_by_scope,
        ),
        reaction_entry_ref=reaction_entry_ref,
        profiles=profiles,
        unavailable=unavailable,
        cited_by_kinetics=cited,
    )
