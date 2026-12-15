"""Derive and store how far deposited calculations back a product record.

The basis is a function of stored rows only. A calculation is counted for a
role when its type fits the role and it is owned by the subject it is counted
for; nothing here relies on what an upload route checked.

Required roles
--------------
statmech
    An energy (role ``sp`` or ``composite``, calculation type ``sp``, ``opt``
    or ``composite``) and a ``freq`` of type ``freq``, each owned by the
    record's own species or transition-state entry. A single atom needs the
    energy only. The ``imported`` role never counts.
thermo
    As statmech. A role is met by the thermo's own links or by the links of
    the statmech named in ``thermo.statmech_id`` when that statmech is of the
    same species entry, and by no other statmech.
kinetics
    ``ts_energy`` and ``freq`` owned by one and the same transition-state
    entry, a ``reactant_energy`` owned by every reactant entry and a
    ``product_energy`` owned by every product entry of the reaction entry.
    Energies are of type ``sp`` or ``composite``. A transition state belongs to
    the record when its reaction entry is the record's own or names the same
    species entries, each as often, on the same or exchanged sides. A record
    whose ``network_kinetics_id`` names a fit of a channel of its own reaction
    takes the basis of that fit's solve when it is the stronger one.
    A record with a barrierless treatment (a rate with no saddle point) needs no transition state: it is complete
    when every reactant and product entry is covered and its method's requirements hold. ``vrc_tst``: a ``mess_input``
    file, a ``vrc_flux`` file, a sampling level, the dynamical correction factor and a correction level (a level of
    theory, or ``none``). The other file kinds are optional and never change the basis. ``variational_tst_scan``: the
    coordinate the path is along and at least two ``reaction_path_point`` links, each a frequency calculation of the
    adduct (the one species entry alone on its side of the reaction entry) with its own ordinal; a relaxed scan linked
    in ``reaction_path_scan`` is an optional extra. ``phase_space_theory``: the prefactor and the exponent of the
    potential. ``capture``: the model and the properties it needs (the polarizability, and the dipole moment for the
    ion-dipole models). ``inverse_laplace_transform``: a cited high-pressure-limit rate that is itself approvable. The
    path points count toward the output logs like any other link.
transport
    At least one ``full_transport`` link owned by the record's species entry,
    of any calculation type.
network solve
    ``computed`` kind, an energy for every state of the solve's network and a
    barrier for every micro-reaction of its channels that names a transition
    state. Every state energy is sourced: a state of one species by a direct
    source owned by that species entry, any state by a source for every
    participant, each owned by that participant. Every barrier is sourced by a
    calculation of its transition-state entry. An energy source is of a type
    the upload route accepts for the row's correction convention. Every well
    has a ``well_freq`` of its species entry and every barrier a
    ``barrier_freq`` of its transition-state entry, of type ``freq``. A
    ``reported`` solve is ``none``.

Output logs
-----------
The top value needs an ``output_log`` artifact on every counted calculation.
An assembled composite is logged when its level of theory is bound to a composite
scheme, every slot of that scheme has an input calculation, and every input is logged and owned by the entry
that owns the composite.

Energies
--------
A calculation counts as an energy only when it stores one: ``calc_sp_result.electronic_energy_hartree``,
``calc_opt_result.final_energy_hartree``, or a composite's ``electronic_energy_hartree`` or ``e0_hartree``.

A network fit has no review row of its own and reads its solve's basis.

Named gaps
----------
:func:`derive_evidence` also names what a record's stored columns leave unstated: a thermo record without a
thermodynamic target (``thermo_target_not_stated``) or with enthalpy values and no enthalpy reference
(``thermo_enthalpy_reference_not_stated``), and a barrierless kinetics record that leaves out what its method needs
(``kinetics_barrierless_*``). Gaps are read from stored columns and child rows, never from warnings, and are
stored beside the basis. A statmech, transport, network solve or other kinetics record has none.

Keeping the stored value current
--------------------------------
The value is stamped at deposit and derived again by
:mod:`app.services.evidence_basis_recheck` whenever a row this module reads
changes under an existing record. A stored value replaced by a different one
leaves a ``basis_change`` review event; the review status is never touched.

Approval
--------
Only a record whose basis is in :data:`APPROVABLE_BASES` and that has no gap can be approved, and
an approved record keeps such a basis: a derivation that would take it away is
refused (``approved_record_basis_lost``) and nothing is written.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.db.models.common import (
    ArtifactKind,
    CalculationType,
    EnergyCorrectionConvention,
    EvidenceBasis,
    EvidenceGap,
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.services.energy_source_types import STATIONARY_POINT_ENERGY_TYPES
from app.services.monatomic import single_atom_element
from app.services.network_energy_sources import accepted_energy_source_types
from app.services.record_refs import resolve_record_public_refs

__all__ = [
    "APPROVABLE_BASES",
    "BASIS_ARTIFACT_KINDS",
    "MIN_PATH_POINTS",
    "PRODUCT_RECORD_TYPES",
    "SCIENTIFIC_RECORD_BASES",
    "ApprovedBasisLoss",
    "Evidence",
    "derive_basis",
    "derive_evidence",
    "stamp_evidence_basis",
    "stronger_basis",
]

_RANK: dict[EvidenceBasis, int] = {
    EvidenceBasis.none: 0,
    EvidenceBasis.partial_calculations: 1,
    EvidenceBasis.calculations: 2,
    EvidenceBasis.calculations_with_outputs: 3,
}

#: The bases a product record can be approved on.
APPROVABLE_BASES: frozenset[EvidenceBasis] = frozenset({EvidenceBasis.calculations_with_outputs})


#: The bases of a scientific record. A product record with any other basis, or with no review row, is reference tier:
#: the read surfaces leave it out unless the request asks for it.
SCIENTIFIC_RECORD_BASES: frozenset[EvidenceBasis] = APPROVABLE_BASES


#: The artifact kinds a derivation reads; an artifact of any other kind changes no basis.
BASIS_ARTIFACT_KINDS: frozenset[ArtifactKind] = frozenset({ArtifactKind.output_log})


def _has_log(calc: str) -> str:
    # The text comparison keeps the lookup on the calculation index, not the kind index.
    kinds = ", ".join(sorted(repr(kind.value) for kind in BASIS_ARTIFACT_KINDS))
    return (
        "EXISTS (SELECT 1 FROM calculation_artifact la "
        f"WHERE la.calculation_id = {calc} AND la.kind::text IN ({kinds}))"
    )


def _logged(calc: str) -> str:
    """SQL: the calculation has its output; an assembled composite is read through its inputs.

    An assembled composite is logged when its level of theory is bound to a scheme, every slot of
    that scheme has an input, and every input is of the composite's own entry and logged.
    """
    return f"""(CASE WHEN EXISTS (SELECT 1 FROM calc_composite_result lr
                       WHERE lr.calculation_id = {calc} AND lr.assembly = 'assembled')
            THEN EXISTS (SELECT 1 FROM calc_composite_input li WHERE li.calculation_id = {calc})
                 AND EXISTS (SELECT 1 FROM calculation bc
                             JOIN level_of_theory_composite lb ON lb.level_of_theory_id = bc.lot_id
                             WHERE bc.id = {calc}
                               AND NOT EXISTS (
                                   SELECT 1 FROM composite_scheme_term st
                                   JOIN composite_scheme_term_input si ON si.term_id = st.id
                                   WHERE st.scheme_id = lb.scheme_id
                                     AND NOT EXISTS (
                                         SELECT 1 FROM calc_composite_input fi
                                         WHERE fi.calculation_id = {calc}
                                           AND fi.term_position = st.position
                                           AND fi.slot = si.slot
                                           AND (si.slot <> 'cardinal'
                                                OR fi.cardinal_number IS NOT DISTINCT FROM si.cardinal_number))))
                 AND NOT EXISTS (SELECT 1 FROM calc_composite_input li
                                 JOIN calculation lc ON lc.id = li.calculation_id
                                 JOIN calculation ic ON ic.id = li.input_calculation_id
                                 WHERE li.calculation_id = {calc}
                                   AND NOT (ic.species_entry_id IS NOT DISTINCT FROM lc.species_entry_id
                                            AND ic.transition_state_entry_id
                                                IS NOT DISTINCT FROM lc.transition_state_entry_id
                                            AND {_has_log("li.input_calculation_id")}))
            ELSE {_has_log(calc)} END)"""


def _type_in(calc_type: str, types: frozenset[CalculationType]) -> str:
    return f"{calc_type}::text IN ({', '.join(sorted(repr(t.value) for t in types))})"


def _has_energy(calc: str, calc_type: str, convention: str | None = None) -> str:
    """SQL: the calculation stores the energy its type is read for; a type that stores none is not asked.

    A composite states two energies and either one counts, except under ``electronic_only``, which needs the
    electronic energy; every other convention builds on the zero-point-folded ``e0_hartree``.
    """
    either = "(er.electronic_energy_hartree IS NOT NULL OR er.e0_hartree IS NOT NULL)"
    composite = either
    if convention is not None:
        composite = (
            f"CASE {convention}::text WHEN 'electronic_only' THEN er.electronic_energy_hartree IS NOT NULL "
            f"ELSE {either} END"
        )
    return f"""(CASE {calc_type}::text
        WHEN 'sp' THEN EXISTS (SELECT 1 FROM calc_sp_result er WHERE er.calculation_id = {calc}
                               AND er.electronic_energy_hartree IS NOT NULL)
        WHEN 'opt' THEN EXISTS (SELECT 1 FROM calc_opt_result er WHERE er.calculation_id = {calc}
                                AND er.final_energy_hartree IS NOT NULL)
        WHEN 'composite' THEN EXISTS (SELECT 1 FROM calc_composite_result er WHERE er.calculation_id = {calc}
                                      AND {composite})
        ELSE true END)"""


def _sources_energy(calc_type: str, convention: str) -> str:
    """SQL: a calculation of ``calc_type`` may source an energy stated under ``convention``."""
    floor = STATIONARY_POINT_ENERGY_TYPES
    arms = "".join(
        f" WHEN '{member.value}' THEN {_type_in(calc_type, accepted_energy_source_types(member))}"
        for member in EnergyCorrectionConvention
        if accepted_energy_source_types(member) != floor
    )
    if not arms:
        return f"({_type_in(calc_type, floor)})"
    return f"(CASE {convention}::text{arms} ELSE {_type_in(calc_type, floor)} END)"


# One row per (record, role, calculation); ``{links}`` is the record type's link source
# and ``{owned}`` holds a link's calculation ``c`` against the record ``r``.
_SPECIES_PRODUCT_SQL = """
WITH links AS MATERIALIZED ({links})
SELECT r.id AS id,
       sp.smiles AS smiles,
       COALESCE(bool_or(l.role <> 'imported'), false) AS any_link,
       COALESCE(bool_or(q.energy), false) AS energy,
       COALESCE(bool_or(q.freq), false) AS freq,
       COALESCE(bool_and(lg.logged) FILTER (WHERE q.energy), true) AS energy_logged,
       COALESCE(bool_and(lg.logged) FILTER (WHERE q.freq), true) AS freq_logged,
       array_agg(DISTINCT co.conformer_group_id) FILTER (WHERE (q.energy OR q.freq) AND co.id IS NOT NULL) AS basins,
       array_agg(DISTINCT co.conformer_group_id) FILTER (WHERE q.energy AND co.id IS NOT NULL) AS energy_basins,
       array_agg(DISTINCT co.conformer_group_id) FILTER (WHERE q.freq AND co.id IS NOT NULL) AS freq_basins
FROM {table} r
LEFT JOIN links l ON l.rid = r.id
LEFT JOIN calculation c ON c.id = l.calculation_id
LEFT JOIN conformer_observation co ON co.id = c.conformer_observation_id
LEFT JOIN LATERAL (
    SELECT COALESCE({owned} AND l.role IN ('sp', 'composite')
                    AND c.type IN ('sp', 'opt', 'composite') AND {has_energy}, false) AS energy,
           COALESCE({owned} AND l.role = 'freq' AND c.type = 'freq', false) AS freq
) q ON true
LEFT JOIN LATERAL (SELECT {logged} AS logged) lg ON true
LEFT JOIN species_entry se ON se.id = r.species_entry_id
LEFT JOIN species sp ON sp.id = se.species_id
WHERE r.id IN :ids
GROUP BY r.id, sp.smiles
"""

_STATMECH_LINKS = """
SELECT l.statmech_id AS rid, l.role::text AS role, l.calculation_id
FROM statmech_source_calculation l
WHERE l.statmech_id IN :ids
"""

_STATMECH_OWNED = (
    "(c.species_entry_id = r.species_entry_id OR c.transition_state_entry_id = r.transition_state_entry_id)"
)

# The second arm reads the one statmech the thermo row names, never a sibling of the same entry.
_THERMO_LINKS = """
SELECT l.thermo_id AS rid, l.role::text AS role, l.calculation_id
FROM thermo_source_calculation l
WHERE l.thermo_id IN :ids
UNION ALL
SELECT t.id AS rid, l.role::text AS role, l.calculation_id
FROM thermo t
JOIN statmech s ON s.id = t.statmech_id AND s.species_entry_id = t.species_entry_id
JOIN statmech_source_calculation l ON l.statmech_id = s.id
WHERE t.id IN :ids
"""

_THERMO_OWNED = "(c.species_entry_id = r.species_entry_id)"

_EXCHANGED = "CASE p.role WHEN 'reactant' THEN 'product' ELSE 'reactant' END"


def _sides(entry: str, side: str) -> str:
    return (
        f"SELECT p.species_entry_id, {side} AS side, count(*) AS times "
        f"FROM reaction_entry_structure_participant p WHERE p.reaction_entry_id = {entry} GROUP BY 1, 2"
    )


def _same_sides(entry: str, other: str, side: str) -> str:
    """SQL: ``entry`` read with ``side`` names the species entries of ``other``, each as often."""
    first, second = _sides(entry, side), _sides(other, "p.role::text")
    return f"(NOT EXISTS (({first}) EXCEPT ({second})) AND NOT EXISTS (({second}) EXCEPT ({first})))"


# One row per link of the batch, with the reaction entry of the transition state that owns its calculation.
_KINETICS_LINKS = """
SELECT l.kinetics_id, l.role::text AS role, l.calculation_id, c.type::text AS type,
       c.species_entry_id, c.transition_state_entry_id AS ts_entry_id,
       ts.reaction_entry_id AS ts_reaction_entry_id
FROM kinetics_source_calculation l
JOIN calculation c ON c.id = l.calculation_id
LEFT JOIN transition_state_entry tse ON tse.id = c.transition_state_entry_id
LEFT JOIN transition_state ts ON ts.id = tse.transition_state_id
WHERE l.kinetics_id IN :ids
"""

# Link ``l`` is of a species entry on the ``{side}`` side of the record's reaction entry.
_KINETICS_SIDE_OWNED = """
EXISTS (SELECT 1 FROM reaction_entry_structure_participant p
        WHERE p.reaction_entry_id = k.reaction_entry_id AND p.role = '{side}'
          AND p.species_entry_id = l.species_entry_id)
"""

_KINETICS_SIDE = """
(SELECT count(DISTINCT p.species_entry_id) FROM reaction_entry_structure_participant p
 WHERE p.reaction_entry_id = k.reaction_entry_id AND p.role = '{side}')
"""

# Species entry ``{entry}`` is the adduct of the record ``{record}``: alone on its side of the reaction entry, against a
# separated pair. Whether the scanned bond is the forming one is not checked.
_ADDUCT_OWNED = """EXISTS (SELECT 1 FROM reaction_entry_structure_participant p
                    WHERE p.reaction_entry_id = {record}.reaction_entry_id AND p.species_entry_id = {entry}
                      AND (SELECT count(*) FROM reaction_entry_structure_participant q
                           WHERE q.reaction_entry_id = p.reaction_entry_id AND q.role = p.role) = 1
                      AND (SELECT count(*) FROM reaction_entry_structure_participant q
                           WHERE q.reaction_entry_id = p.reaction_entry_id AND q.role <> p.role) > 1)"""

# Link ``l`` of the kinetics record ``{record}`` is a point of the path: a frequency calculation of the adduct species
# entry of its reaction entry.
_REACTION_PATH_POINT = (
    """(l.role = 'reaction_path_point' AND l.type = 'freq' AND l.species_entry_id IS NOT NULL
        AND """
    + _ADDUCT_OWNED.replace("{entry}", "l.species_entry_id")
    + ")"
)

# ``solve_id`` is the fit's solve only when the fit's channel has a micro-reaction of the record's reaction.
# ``o.ts_owned``: the link's calculation is of a transition state between the record's own species entries.
_KINETICS_SQL = """
WITH links AS MATERIALIZED ({links})
SELECT k.id AS id,
       (SELECT nk.solve_id FROM network_kinetics nk
        WHERE nk.id = k.network_kinetics_id
          AND EXISTS (SELECT 1 FROM network_channel_microreaction m
                      JOIN reaction_entry mre ON mre.id = m.reaction_entry_id
                      WHERE m.channel_id = nk.channel_id AND mre.reaction_id = re.reaction_id)) AS solve_id,
       count(l.calculation_id) > 0 AS any_link,
       array_agg(DISTINCT l.ts_entry_id) FILTER (WHERE q.ts_energy) AS ts_energy_entries,
       array_agg(DISTINCT l.ts_entry_id) FILTER (WHERE q.ts_freq) AS ts_freq_entries,
       {reactants} AS reactants,
       count(DISTINCT l.species_entry_id) FILTER (WHERE q.reactant) AS reactants_covered,
       {products} AS products,
       count(DISTINCT l.species_entry_id) FILTER (WHERE q.product) AS products_covered,
       COALESCE(bool_and(lg.logged) FILTER (WHERE q.counted), true) AS logged
FROM kinetics k
JOIN reaction_entry re ON re.id = k.reaction_entry_id
LEFT JOIN links l ON l.kinetics_id = k.id
LEFT JOIN LATERAL (
    SELECT CASE WHEN l.ts_reaction_entry_id IS NULL THEN false
                WHEN l.ts_reaction_entry_id = k.reaction_entry_id THEN true
                ELSE ({as_written} OR {exchanged}) END AS ts_owned
) o ON true
LEFT JOIN LATERAL (
    SELECT COALESCE(l.role = 'ts_energy' AND l.type IN ('sp', 'composite') AND o.ts_owned AND {has_energy},
                    false) AS ts_energy,
           COALESCE(l.role = 'freq' AND l.type = 'freq' AND o.ts_owned, false) AS ts_freq,
           COALESCE(l.role = 'reactant_energy' AND l.type IN ('sp', 'composite')
                    AND {reactant_owned} AND {has_energy}, false) AS reactant,
           COALESCE(l.role = 'product_energy' AND l.type IN ('sp', 'composite')
                    AND {product_owned} AND {has_energy}, false) AS product,
           COALESCE({path_point}, false) AS path_point
) r ON true
LEFT JOIN LATERAL (
    SELECT r.ts_energy, r.ts_freq, r.reactant, r.product, r.path_point,
           (r.ts_energy OR r.ts_freq OR r.reactant OR r.product OR r.path_point) AS counted
) q ON true
LEFT JOIN LATERAL (SELECT CASE WHEN q.counted THEN {logged} END AS logged) lg ON true
WHERE k.id IN :ids
GROUP BY k.id, k.reaction_entry_id, k.network_kinetics_id, re.reaction_id
""".format(
    links=_KINETICS_LINKS,
    as_written=_same_sides("l.ts_reaction_entry_id", "k.reaction_entry_id", "p.role::text"),
    exchanged=_same_sides("l.ts_reaction_entry_id", "k.reaction_entry_id", _EXCHANGED),
    reactants=_KINETICS_SIDE.format(side="reactant"),
    products=_KINETICS_SIDE.format(side="product"),
    reactant_owned=_KINETICS_SIDE_OWNED.format(side="reactant"),
    product_owned=_KINETICS_SIDE_OWNED.format(side="product"),
    logged=_logged("l.calculation_id"),
    has_energy=_has_energy("l.calculation_id", "l.type"),
    path_point=_REACTION_PATH_POINT.format(record="k"),
)

# What a barrierless record states, one row per record with a treatment. ``path_points``: the distinct ordinals of the
# links of the record that are points of the path (as ``_REACTION_PATH_POINT``, over the link tables).
_BARRIERLESS_SQL = """
SELECT t.kinetics_id AS id,
       t.method::text AS method,
       EXISTS (SELECT 1 FROM kinetics_artifact a
               WHERE a.kinetics_id = t.kinetics_id AND a.kind::text = 'mess_input') AS mess_input,
       EXISTS (SELECT 1 FROM kinetics_artifact a
               WHERE a.kinetics_id = t.kinetics_id AND a.kind::text = 'vrc_flux') AS vrc_flux,
       t.sampling_level_of_theory_id IS NOT NULL AS sampling_level,
       (t.correction_level_of_theory_id IS NOT NULL OR t.correction_none IS TRUE) AS correction_level,
       t.dynamical_correction_factor IS NOT NULL AS correction_factor,
       (SELECT count(DISTINCT l.path_ordinal) FROM kinetics_source_calculation l
        JOIN calculation c ON c.id = l.calculation_id
        WHERE l.kinetics_id = t.kinetics_id AND l.role::text = 'reaction_path_point' AND c.type::text = 'freq'
          AND {adduct_owned}) AS path_points,
       t.path_coordinate_atom_1 IS NOT NULL AS path_coordinate,
       (t.pst_potential_prefactor_au IS NOT NULL AND t.pst_potential_exponent IS NOT NULL) AS pst_parameters,
       t.capture_model::text AS capture_model,
       t.capture_polarizability_angstrom3 IS NOT NULL AS polarizability,
       t.capture_dipole_debye IS NOT NULL AS dipole,
       t.high_pressure_kinetics_id AS high_pressure_id
FROM kinetics_barrierless_treatment t
JOIN kinetics k ON k.id = t.kinetics_id
WHERE t.kinetics_id IN :ids
""".format(
    adduct_owned=_ADDUCT_OWNED.format(record="k", entry="c.species_entry_id")
)

#: The path of a variational rate needs at least this many distinct points.
MIN_PATH_POINTS = 2

_TRANSPORT_SQL = """
SELECT t.id AS id,
       EXISTS (SELECT 1 FROM transport_source_calculation l WHERE l.transport_id = t.id) AS any_link,
       EXISTS (SELECT 1 FROM transport_source_calculation l
               JOIN calculation c ON c.id = l.calculation_id
               WHERE l.transport_id = t.id AND l.role = 'full_transport'
                 AND c.species_entry_id = t.species_entry_id) AS complete,
       NOT EXISTS (
           SELECT 1 FROM transport_source_calculation l
           JOIN calculation c ON c.id = l.calculation_id
           WHERE l.transport_id = t.id AND l.role = 'full_transport'
             AND c.species_entry_id = t.species_entry_id AND NOT {logged}
       ) AS logged
FROM transport t
WHERE t.id IN :ids
""".format(logged=_logged("l.calculation_id"))

def _energy_source(convention: str) -> str:
    """SQL: calculation ``c`` is of a type the convention accepts and stores the energy that convention reads."""
    return f"({_sources_energy('c.type', convention)} AND {_has_energy('c.id', 'c.type', convention)})"


# What a thermo record leaves unstated, from its own columns and child rows. Enthalpy content is any of the
# values ``tckdb_schemas.enthalpy_reference`` lists: a scalar H298, a NASA or NASA-9 fit, a Wilhoit H0, a tabulated H or G.
_THERMO_GAPS_SQL = """
SELECT t.id AS id,
       t.thermodynamic_target_kind IS NULL AS target_missing,
       (t.enthalpy_reference_kind IS NULL AND (
            t.h298_kj_mol IS NOT NULL
            OR EXISTS (SELECT 1 FROM thermo_nasa g WHERE g.thermo_id = t.id)
            OR EXISTS (SELECT 1 FROM thermo_nasa9_interval g WHERE g.thermo_id = t.id)
            OR EXISTS (SELECT 1 FROM thermo_wilhoit g WHERE g.thermo_id = t.id AND g.h0_kj_mol IS NOT NULL)
            OR EXISTS (SELECT 1 FROM thermo_point g WHERE g.thermo_id = t.id
                       AND (g.h_kj_mol IS NOT NULL OR g.g_kj_mol IS NOT NULL))
       )) AS reference_missing
FROM thermo t
WHERE t.id IN :ids
"""


# State energy ``e`` is sourced: one species and a direct source of it, or a source of every participant.
_STATE_SOURCED = """
(((SELECT count(DISTINCT p.species_entry_id) FROM network_state_participant p WHERE p.state_id = e.state_id) = 1
  AND EXISTS (SELECT 1 FROM calculation c
              JOIN network_state_participant p
                ON p.state_id = e.state_id AND p.species_entry_id = c.species_entry_id
              WHERE c.id = e.source_calculation_id AND {typed}))
 OR (EXISTS (SELECT 1 FROM network_state_participant p WHERE p.state_id = e.state_id)
     AND NOT EXISTS (
         SELECT 1 FROM network_state_participant p
         WHERE p.state_id = e.state_id
           AND NOT EXISTS (
               SELECT 1 FROM network_solve_state_energy_source x
               JOIN calculation c ON c.id = x.calculation_id
               WHERE x.solve_id = e.solve_id AND x.state_id = e.state_id
                 AND x.species_entry_id = p.species_entry_id
                 AND c.species_entry_id = p.species_entry_id AND {typed}))))
""".format(typed=_energy_source("e.correction_convention"))

# Link ``l`` with its calculation ``c`` is the frequency job of well state energy ``e``.
_WELL_FREQ_OF = """
(l.role = 'well_freq' AND c.type = 'freq'
 AND EXISTS (SELECT 1 FROM network_state_participant p
             WHERE p.state_id = e.state_id AND p.species_entry_id = c.species_entry_id))
"""

# Link ``l`` with its calculation ``c`` is the frequency job of barrier ``b``.
_BARRIER_FREQ_OF = (
    "(l.role = 'barrier_freq' AND c.type = 'freq' AND c.transition_state_entry_id = b.transition_state_entry_id)"
)

_SOLVE_SQL = """
SELECT s.id AS id,
       s.kind::text AS kind,
       (SELECT count(*) FROM network_state st WHERE st.network_id = s.network_id) AS network_states,
       (SELECT count(*) FROM network_state st
        WHERE st.network_id = s.network_id
          AND EXISTS (SELECT 1 FROM network_solve_state_energy e
                      WHERE e.solve_id = s.id AND e.state_id = st.id)) AS network_states_with_energy,
       (SELECT count(*) FROM network_channel ch
        JOIN network_channel_microreaction m ON m.channel_id = ch.id
        WHERE ch.network_id = s.network_id AND m.transition_state_entry_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM network_solve_channel_barrier b
                          WHERE b.solve_id = s.id AND b.channel_id = m.channel_id
                            AND b.reaction_entry_id = m.reaction_entry_id
                            AND b.transition_state_entry_id = m.transition_state_entry_id)) AS paths_without_barrier,
       (SELECT count(*) FROM network_solve_state_energy e WHERE e.solve_id = s.id) AS states,
       (SELECT count(*) FROM network_solve_state_energy e
        WHERE e.solve_id = s.id AND {state_sourced}) AS states_sourced,
       (SELECT count(*) FROM network_solve_state_energy e
        JOIN network_state st ON st.id = e.state_id
        WHERE e.solve_id = s.id AND st.kind = 'well') AS wells,
       (SELECT count(*) FROM network_solve_state_energy e
        JOIN network_state st ON st.id = e.state_id
        WHERE e.solve_id = s.id AND st.kind = 'well'
          AND EXISTS (SELECT 1 FROM network_solve_source_calculation l
                      JOIN calculation c ON c.id = l.calculation_id
                      WHERE l.solve_id = s.id AND {well_freq_of})) AS wells_with_freq,
       (SELECT count(*) FROM network_solve_channel_barrier b WHERE b.solve_id = s.id) AS barriers,
       (SELECT count(*) FROM network_solve_channel_barrier b
        JOIN calculation c ON c.id = b.source_calculation_id
        WHERE b.solve_id = s.id
          AND c.transition_state_entry_id = b.transition_state_entry_id
          AND {barrier_typed}) AS barriers_sourced,
       (SELECT count(*) FROM network_solve_channel_barrier b
        WHERE b.solve_id = s.id
          AND EXISTS (SELECT 1 FROM network_solve_source_calculation l
                      JOIN calculation c ON c.id = l.calculation_id
                      WHERE l.solve_id = s.id AND {barrier_freq_of})) AS barriers_with_freq,
       (EXISTS (SELECT 1 FROM network_solve_source_calculation l WHERE l.solve_id = s.id)
        OR EXISTS (SELECT 1 FROM network_solve_state_energy e
                   WHERE e.solve_id = s.id AND e.source_calculation_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM network_solve_state_energy_source x WHERE x.solve_id = s.id)
        OR EXISTS (SELECT 1 FROM network_solve_channel_barrier b
                   WHERE b.solve_id = s.id AND b.source_calculation_id IS NOT NULL)) AS any_link,
       NOT EXISTS (
           SELECT 1 FROM (
               SELECT e.source_calculation_id AS calculation_id FROM network_solve_state_energy e
               WHERE e.solve_id = s.id AND e.source_calculation_id IS NOT NULL
               UNION ALL
               SELECT x.calculation_id FROM network_solve_state_energy_source x WHERE x.solve_id = s.id
               UNION ALL
               SELECT b.source_calculation_id FROM network_solve_channel_barrier b
               WHERE b.solve_id = s.id AND b.source_calculation_id IS NOT NULL
               UNION ALL
               SELECT l.calculation_id FROM network_solve_source_calculation l
               JOIN calculation c ON c.id = l.calculation_id
               WHERE l.solve_id = s.id
                 AND (EXISTS (SELECT 1 FROM network_solve_state_energy e
                              JOIN network_state st ON st.id = e.state_id
                              WHERE e.solve_id = s.id AND st.kind = 'well' AND {well_freq_of})
                      OR EXISTS (SELECT 1 FROM network_solve_channel_barrier b
                                 WHERE b.solve_id = s.id AND {barrier_freq_of}))
           ) u
           WHERE NOT {logged}
       ) AS logged
FROM network_solve s
WHERE s.id IN :ids
""".format(
    state_sourced=_STATE_SOURCED,
    well_freq_of=_WELL_FREQ_OF,
    barrier_freq_of=_BARRIER_FREQ_OF,
    barrier_typed=_energy_source("b.correction_convention"),
    logged=_logged("u.calculation_id"),
)


def stronger_basis(first: EvidenceBasis, second: EvidenceBasis) -> EvidenceBasis:
    """The better backed of two bases."""
    return first if _RANK[first] >= _RANK[second] else second


def _grade(*, any_link: bool, complete: bool, logged: bool) -> EvidenceBasis:
    if complete:
        return EvidenceBasis.calculations_with_outputs if logged else EvidenceBasis.calculations
    return EvidenceBasis.partial_calculations if any_link else EvidenceBasis.none


@lru_cache(maxsize=4096)
def _is_single_atom(smiles: str) -> bool:
    # A single atom is written as one bracket atom; anything else is not parsed.
    if not (smiles.startswith("[") and smiles.endswith("]") and smiles.count("[") == 1):
        return False
    # ``*`` is a placeholder, not an element.
    return single_atom_element(smiles=smiles) not in (None, "*")


def _rows(session: Session, sql: str, ids: list[int]) -> list[Mapping]:
    statement = text(sql).bindparams(bindparam("ids", expanding=True))
    return list(session.execute(statement, {"ids": ids}).mappings())


def _species_product_basis(
    session: Session, table: str, links: str, owned: str, ids: list[int]
) -> dict[int, EvidenceBasis]:
    sql = _SPECIES_PRODUCT_SQL.format(
        table=table,
        links=links,
        owned=owned,
        logged=_logged("l.calculation_id"),
        has_energy=_has_energy("c.id", "c.type"),
    )
    out: dict[int, EvidenceBasis] = {}
    for row in _rows(session, sql, ids):
        monatomic = row["smiles"] is not None and _is_single_atom(row["smiles"])
        complete = row["energy"] and (row["freq"] or monatomic)
        # Several conformers: each one the record names has its own energy and its own frequencies.
        basins = set(row["basins"] or ())
        if len(basins) > 1:
            complete = complete and basins <= set(row["energy_basins"] or ())
            complete = complete and (monatomic or basins <= set(row["freq_basins"] or ()))
        out[row["id"]] = _grade(
            any_link=row["any_link"],
            complete=complete,
            logged=row["energy_logged"] and (monatomic or row["freq_logged"]),
        )
    return out


def _statmech_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return _species_product_basis(session, "statmech", _STATMECH_LINKS, _STATMECH_OWNED, ids)


def _thermo_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return _species_product_basis(session, "thermo", _THERMO_LINKS, _THERMO_OWNED, ids)


def _transport_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return {
        row["id"]: _grade(any_link=row["any_link"], complete=row["complete"], logged=row["logged"])
        for row in _rows(session, _TRANSPORT_SQL, ids)
    }


def _solve_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    out: dict[int, EvidenceBasis] = {}
    for row in _rows(session, _SOLVE_SQL, ids):
        if row["kind"] != "computed":
            out[row["id"]] = EvidenceBasis.none
            continue
        complete = (
            row["network_states"] > 0
            and row["network_states_with_energy"] == row["network_states"]
            and row["paths_without_barrier"] == 0
            and row["states_sourced"] == row["states"]
            and row["barriers_sourced"] == row["barriers"]
            and row["wells_with_freq"] == row["wells"]
            and row["barriers_with_freq"] == row["barriers"]
        )
        out[row["id"]] = _grade(any_link=row["any_link"], complete=complete, logged=row["logged"])
    return out


def _barrierless_gaps(
    session: Session, ids: list[int], *, depth: int = 0
) -> dict[int, tuple[EvidenceGap, ...]]:
    """What each barrierless record among ``ids`` leaves out of what its method needs; an empty tuple: nothing.

    A record with no treatment is absent. The high-pressure-limit rate an inverse Laplace transform cites is judged
    one level down: a cited rate that is itself an inverse Laplace transform is not backed.
    """
    rows = _rows(session, _BARRIERLESS_SQL, ids)
    cited_ids = sorted(
        {row["high_pressure_id"] for row in rows if row["method"] == "inverse_laplace_transform"} - {None}
    )
    cited = _kinetics_basis(session, cited_ids, depth=depth + 1) if cited_ids and depth == 0 else {}
    out: dict[int, tuple[EvidenceGap, ...]] = {}
    for row in rows:
        missing: set[EvidenceGap] = set()
        method = row["method"]
        if method == "vrc_tst":
            for gap, present in (
                (EvidenceGap.kinetics_barrierless_mess_input_missing, row["mess_input"]),
                (EvidenceGap.kinetics_barrierless_flux_file_missing, row["vrc_flux"]),
                (EvidenceGap.kinetics_barrierless_sampling_level_not_stated, row["sampling_level"]),
                (EvidenceGap.kinetics_barrierless_correction_level_not_stated, row["correction_level"]),
                (EvidenceGap.kinetics_barrierless_correction_factor_not_stated, row["correction_factor"]),
            ):
                if not present:
                    missing.add(gap)
        elif method == "variational_tst_scan":
            if row["path_points"] < MIN_PATH_POINTS:
                missing.add(EvidenceGap.kinetics_barrierless_path_points_not_linked)
            if not row["path_coordinate"]:
                missing.add(EvidenceGap.kinetics_barrierless_path_coordinate_not_stated)
        elif method == "phase_space_theory":
            if not row["pst_parameters"]:
                missing.add(EvidenceGap.kinetics_barrierless_model_parameters_not_stated)
        elif method == "capture":
            model = row["capture_model"]
            if model is None or not row["polarizability"] or (model != "langevin" and not row["dipole"]):
                missing.add(EvidenceGap.kinetics_barrierless_model_parameters_not_stated)
        elif method == "inverse_laplace_transform":
            if row["high_pressure_id"] is None:
                missing.add(EvidenceGap.kinetics_barrierless_high_pressure_rate_not_cited)
            elif cited.get(row["high_pressure_id"]) not in APPROVABLE_BASES:
                missing.add(EvidenceGap.kinetics_barrierless_high_pressure_rate_not_backed)
        out[row["id"]] = tuple(gap for gap in EvidenceGap if gap in missing)
    return out


def _kinetics_basis(session: Session, ids: list[int], *, depth: int = 0) -> dict[int, EvidenceBasis]:
    rows = _rows(session, _KINETICS_SQL, ids)
    solve_ids = sorted({row["solve_id"] for row in rows if row["solve_id"] is not None})
    solves = _solve_basis(session, solve_ids) if solve_ids else {}
    barrierless = _barrierless_gaps(session, ids, depth=depth)
    out: dict[int, EvidenceBasis] = {}
    for row in rows:
        participants = (
            row["reactants"] > 0
            and row["reactants_covered"] == row["reactants"]
            and row["products"] > 0
            and row["products_covered"] == row["products"]
        )
        if row["id"] in barrierless:
            # No saddle point: what the method needs stands in for the transition state.
            complete = participants and not barrierless[row["id"]]
        else:
            # The energy and the frequencies are of one transition-state entry.
            complete = participants and bool(set(row["ts_energy_entries"] or ()) & set(row["ts_freq_entries"] or ()))
        basis = _grade(any_link=row["any_link"], complete=complete, logged=row["logged"])
        if row["solve_id"] is not None:
            basis = stronger_basis(basis, solves[row["solve_id"]])
        out[row["id"]] = basis
    return out


_DERIVERS: dict[SubmissionRecordType, Callable[[Session, list[int]], dict[int, EvidenceBasis]]] = {
    SubmissionRecordType.statmech: _statmech_basis,
    SubmissionRecordType.thermo: _thermo_basis,
    SubmissionRecordType.kinetics: _kinetics_basis,
    SubmissionRecordType.transport: _transport_basis,
    SubmissionRecordType.network_solve: _solve_basis,
}

#: Record types that carry an evidence basis.
PRODUCT_RECORD_TYPES: frozenset[SubmissionRecordType] = frozenset(_DERIVERS)


def derive_basis(
    session: Session, record_type: SubmissionRecordType, ids: Iterable[int]
) -> dict[int, EvidenceBasis]:
    """The evidence basis of each existing record among ``ids``.

    One statement per record type; a kinetics batch adds one for the solves
    its records take a basis from. An id with no row is absent from the result.

    :raises ValueError: ``record_type`` carries no evidence basis.
    """
    try:
        deriver = _DERIVERS[record_type]
    except KeyError:
        raise ValueError(f"{record_type.value} records carry no evidence basis") from None
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    return deriver(session, wanted)


@dataclass(frozen=True)
class Evidence:
    """A record's evidence basis and the named gaps its stored columns leave open, in declaration order."""

    basis: EvidenceBasis
    gaps: tuple[EvidenceGap, ...] = ()


def _thermo_gaps(session: Session, ids: list[int]) -> dict[int, tuple[EvidenceGap, ...]]:
    out: dict[int, tuple[EvidenceGap, ...]] = {}
    for row in _rows(session, _THERMO_GAPS_SQL, ids):
        found = {
            EvidenceGap.thermo_target_not_stated: row["target_missing"],
            EvidenceGap.thermo_enthalpy_reference_not_stated: row["reference_missing"],
        }
        out[row["id"]] = tuple(gap for gap in EvidenceGap if found.get(gap))
    return out


def _kinetics_gaps(session: Session, ids: list[int]) -> dict[int, tuple[EvidenceGap, ...]]:
    return _barrierless_gaps(session, ids)


#: Per record type, how the gaps of a batch are derived; a type absent from it has none.
_GAP_DERIVERS: dict[SubmissionRecordType, Callable[[Session, list[int]], dict[int, tuple[EvidenceGap, ...]]]] = {
    SubmissionRecordType.thermo: _thermo_gaps,
    SubmissionRecordType.kinetics: _kinetics_gaps,
}


def derive_evidence(
    session: Session, record_type: SubmissionRecordType, ids: Iterable[int]
) -> dict[int, Evidence]:
    """The evidence basis and the named gaps of each existing record among ``ids``.

    The basis is :func:`derive_basis`; the gaps are read from the record's stored columns and child rows, never
    from a deposit warning. One more statement than :func:`derive_basis` for a record type that has gaps.

    :raises ValueError: ``record_type`` carries no evidence basis.
    """
    bases = derive_basis(session, record_type, ids)
    deriver = _GAP_DERIVERS.get(record_type)
    gaps = deriver(session, sorted(bases)) if deriver is not None and bases else {}
    return {record_id: Evidence(basis, gaps.get(record_id, ())) for record_id, basis in bases.items()}


@dataclass(frozen=True)
class ApprovedBasisLoss:
    """An approved review row whose derived basis is no longer approvable; nothing was written to it."""

    review: RecordReview
    derived: EvidenceBasis


def _refuse_basis_loss(session: Session, losses: list[ApprovedBasisLoss]) -> None:
    # ``app.api.errors`` imports services that import this module.
    from app.api.errors import RecordReviewConflict

    keys = [(loss.review.record_type, loss.review.record_id) for loss in losses]
    refs = resolve_record_public_refs(session, keys)
    records = []
    for loss, key in zip(losses, keys, strict=True):
        entry = {"record_type": key[0].value}
        if key in refs:
            entry["record_ref"] = refs[key]
        entry["evidence_basis"] = loss.derived.value
        records.append(entry)
    raise RecordReviewConflict(
        "approved_record_basis_lost: this change would leave an approved record without calculations and "
        "output files for every required role; move the record out of approved first.",
        context={"records": records},
    )


def stamp_evidence_basis(
    session: Session,
    reviews: Iterable[RecordReview],
    *,
    losses: list[ApprovedBasisLoss] | None = None,
) -> list[RecordReview]:
    """Write the derived basis and gaps onto the review rows of product records.

    The only writer of ``record_review.evidence_basis`` and ``evidence_gaps``.
    ``basis_checked_at`` moves on every derivation, whether or not the value
    changed. A stored basis replaced by a different one appends a
    ``basis_change`` event with both values; a first stamp appends none. A gap
    list is replaced without an event, and an approved row's list is replaced
    like any other: a gap never revokes an approval. ``gaps_changed_at`` moves only when the gap list differs from the
    stored one. The status is not written.

    An ``approved`` row that holds an approvable basis and whose derived basis
    is not approvable is left exactly as it is. Given ``losses`` it is appended
    there; otherwise the call writes nothing at all and raises.

    :returns: the review rows whose stored value was replaced by a different one.
    :raises RecordReviewConflict: ``approved_record_basis_lost`` (409).
    """
    by_type: dict[SubmissionRecordType, list[RecordReview]] = defaultdict(list)
    for review in reviews:
        if review.record_type in PRODUCT_RECORD_TYPES:
            by_type[review.record_type].append(review)
    changed: list[RecordReview] = []
    if not by_type:
        return changed
    # Pending link rows must be visible to the statements below.
    session.flush()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stamps: list[tuple[RecordReview, Evidence]] = []
    lost: list[ApprovedBasisLoss] = []
    for record_type, rows in by_type.items():
        derived = derive_evidence(session, record_type, (row.record_id for row in rows))
        for row in rows:
            evidence = derived.get(row.record_id)
            if evidence is None:
                continue
            basis = evidence.basis
            if (
                row.status is RecordReviewStatus.approved
                and row.evidence_basis in APPROVABLE_BASES
                and basis not in APPROVABLE_BASES
            ):
                lost.append(ApprovedBasisLoss(row, basis))
                continue
            stamps.append((row, evidence))
    if lost:
        if losses is None:
            _refuse_basis_loss(session, lost)
        losses.extend(lost)
    for row, evidence in stamps:
        basis = evidence.basis
        stored = row.evidence_basis
        if stored is not None and stored is not basis:
            session.add(
                RecordReviewEvent(
                    record_review_id=row.id,
                    event_kind=RecordReviewEventKind.basis_change,
                    details_json={"from_basis": stored.value, "to_basis": basis.value},
                )
            )
            changed.append(row)
        row.evidence_basis = basis
        gaps = [gap.value for gap in evidence.gaps]
        if sorted(gaps) != sorted(row.evidence_gaps or []):
            row.gaps_changed_at = now
        row.evidence_gaps = gaps
        row.basis_checked_at = now
    session.flush()
    return changed
