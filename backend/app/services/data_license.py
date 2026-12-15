"""The data licence of one record, and the notice some licences carry.

A record is **derived from a program** when it, or any calculation in its cited evidence, ran in that program. A program that
sets terms on the data it produces is listed in :data:`PROGRAM_TERMS`; a record derived from one carries that program's
licence and notice, every other record carries the default. The answer is computed from stored software provenance at
the moment it is asked and is never stored.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import ARRAY, BigInteger, Text, bindparam, text
from sqlalchemy.orm import Session

from app.services.software_resolution import _workflow_tool_key

#: House default for the **data** license of a release: the scientific corpus
#: is published under CC BY 4.0, which permits any reuse and obliges the reuser
#: to attribute. Attribution is the whole point — a dataset release is the
#: depositor's citable credential, and a license that did not require the
#: citation would quietly discard it. See ``LICENSE-DATA`` at the repository
#: root for what this covers and, importantly, what it does not.
#:
#: The default expresses what the *operator is entitled to license*. It is not
#: consent on a third party's behalf: before a deployment takes deposits from
#: a second contributor, the license has to be agreed at deposit time. See the
#: "Who may license what" section of ``LICENSE-DATA``.
DEFAULT_DATA_LICENSE = "CC-BY-4.0"

#: The licence a record carries when it is derived from ORCA output.
NC_LICENSE = "CC-BY-NC-4.0"

ORCA_NOTICE_KEY = "orca-eula-2025-06"

#: Clause 7 of the ORCA EULA must be repeated word for word; do not reflow or retype the quoted paragraph.
ORCA_NOTICE_TEXT = (
    "Contains data generated with the ORCA quantum chemistry program, copyright Max-Planck-Institute für "
    "Kohlenforschung (MPI), acting through its Studiengesellschaft Kohle mbH (SGK). Shared for non-commercial "
    "purposes under the ORCA End User License Agreement (Version: June 2025), clause 3(d), and licensed under CC BY-NC "
    "4.0. Use for machine learning is permitted for academic purposes only (EULA clause 3(g)).\n"
    "\n"
    "Disclaimer of warranty (ORCA EULA clause 7): There is no warranty for SOFTWARE, to the extent permitted by "
    "applicable law. Except when otherwise stated in writing, the copyright holders and/or other parties provide "
    "SOFTWARE “as is” without warranty of any kind, either expressed or implied, including, but not limited to, the "
    "implied warranties of merchantability and fitness for a particular purpose. The entire risk as to the quality and "
    "performance of SOFTWARE is with LICENSEE. Should SOFTWARE prove defective, LICENSEE assumes the cost of all "
    "necessary servicing, repair or correction."
)

#: Notice key -> notice text. The only place a notice text is held.
NOTICES: dict[str, str] = {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}


@dataclass(frozen=True)
class ProgramTerms:
    """The terms a program sets on the data derived from it.

    A software row is the program when its name folds to the program's key: case, separators and a trailing
    version token are ignored, so ``orca``, ``ORCA`` and ``ORCA 6.1.0`` are one program and ``ORCAFlex`` is another.
    """

    program: str
    license: str
    notice_key: str

    @property
    def name_key(self) -> str:
        return _workflow_tool_key(self.program)


#: The software-name folding of :func:`_workflow_tool_key`, as a Postgres expression over ``s.name``.
_SOFTWARE_NAME_KEY = (
    r"regexp_replace(regexp_replace(lower(btrim(s.name)), '[\s._-]+v?[0-9][\w.+-]*$', ''), '[\s._-]+', '', 'g')"
)


PROGRAM_TERMS: tuple[ProgramTerms, ...] = (ProgramTerms("ORCA", NC_LICENSE, ORCA_NOTICE_KEY),)


@dataclass(frozen=True)
class RecordLicense:
    """The licence one record is shared under, and why."""

    identifier: str
    notice_key: str | None = None
    derived_from_programs: tuple[str, ...] = ()

    def as_block(self) -> dict[str, object]:
        return {
            "identifier": self.identifier,
            "notice_key": self.notice_key,
            "derived_from_programs": list(self.derived_from_programs),
        }


def default_license(identifier: str = DEFAULT_DATA_LICENSE) -> RecordLicense:
    return RecordLicense(identifier=identifier)


# ---------------------------------------------------------------------------
# The evidence walk
# ---------------------------------------------------------------------------

#: Record kinds the walk starts from or passes through. A kind is the record's ``SubmissionRecordType`` value, so a
#: release pair is a root as it stands.
THERMO = "thermo"
STATMECH = "statmech"
TRANSPORT = "transport"
KINETICS = "kinetics"
TS_ENTRY = "transition_state_entry"
NETWORK_SOLVE = "network_solve"
NETWORK_KINETICS = "network_kinetics"
CALCULATION = "calculation"
GEOMETRY = "geometry"
CONFORMER_GROUP = "conformer_group"
CONFORMER_OBSERVATION = "conformer_observation"
#: A program a node ran in; reached through a node's own ``software_release_id`` and never a root.
SOFTWARE_RELEASE = "software_release"

#: The kinds a record read by public ref may be, with the table that holds the ref.
REF_TABLES: dict[str, str] = {
    THERMO: "thermo",
    STATMECH: "statmech",
    TRANSPORT: "transport",
    KINETICS: "kinetics",
    TS_ENTRY: "transition_state_entry",
    NETWORK_SOLVE: "network_solve",
    NETWORK_KINETICS: "network_kinetics",
    CALCULATION: "calculation",
    GEOMETRY: "geometry",
    CONFORMER_GROUP: "conformer_group",
    CONFORMER_OBSERVATION: "conformer_observation",
}


@dataclass(frozen=True)
class _Edge:
    """One way evidence is cited: from a node of kind ``src`` to the node ``column`` of ``source`` names."""

    src: str
    dst: str
    column: str
    source: str
    where: str


#: Every citation the walk follows. ``w.id`` is the id of the node being expanded. Review status is not read: a
#: withheld calculation is still evidence the record rests on. A node's own software release is followed. The inputs
#: of an assembled composite are followed because the composite's energy is arithmetic over theirs; a geometry is
#: followed to the calculations that output it or wrote it as a scan, IRC or path-search point, a conformer group to
#: its observations and an observation to the calculations it holds. Calculation dependency edges, the subject of a
#: transition state statmech, a channel's microreactions and applied energy corrections are not cited evidence and
#: are not followed.
_EDGES: tuple[_Edge, ...] = (
    *(
        _Edge(kind, SOFTWARE_RELEASE, "software_release_id", table, "id = w.id")
        for kind, table in (
            (CALCULATION, "calculation"),
            (THERMO, "thermo"),
            (STATMECH, "statmech"),
            (KINETICS, "kinetics"),
            (TRANSPORT, "transport"),
            (NETWORK_SOLVE, "network_solve"),
        )
    ),
    *(
        _Edge(GEOMETRY, CALCULATION, "calculation_id", table, "geometry_id = w.id")
        for table in ("calculation_output_geometry", "calc_scan_point", "calc_irc_point", "calc_path_search_point")
    ),
    _Edge(CONFORMER_GROUP, CONFORMER_OBSERVATION, "id", "conformer_observation", "conformer_group_id = w.id"),
    _Edge(CONFORMER_OBSERVATION, CALCULATION, "id", "calculation", "conformer_observation_id = w.id"),
    _Edge(THERMO, CALCULATION, "calculation_id", "thermo_source_calculation", "thermo_id = w.id"),
    _Edge(THERMO, STATMECH, "statmech_id", "thermo", "id = w.id"),
    _Edge(STATMECH, CALCULATION, "calculation_id", "statmech_source_calculation", "statmech_id = w.id"),
    _Edge(STATMECH, CALCULATION, "source_scan_calculation_id", "statmech_torsion", "statmech_id = w.id"),
    _Edge(
        STATMECH,
        CALCULATION,
        "s.calculation_id",
        "statmech_model_declaration d JOIN statmech_model_source s ON s.declaration_id = d.id",
        "d.statmech_id = w.id",
    ),
    _Edge(
        STATMECH,
        STATMECH,
        "m.member_statmech_id",
        "statmech_model_declaration d JOIN statmech_model_member m ON m.declaration_id = d.id",
        "d.statmech_id = w.id",
    ),
    _Edge(
        STATMECH,
        CALCULATION,
        "ds.calculation_id",
        "statmech_model_declaration d JOIN structure_determination_source ds "
        "ON ds.determination_id = d.structure_determination_id",
        "d.statmech_id = w.id",
    ),
    _Edge(CALCULATION, CALCULATION, "input_calculation_id", "calc_composite_input", "calculation_id = w.id"),
    _Edge(TRANSPORT, CALCULATION, "calculation_id", "transport_source_calculation", "transport_id = w.id"),
    _Edge(KINETICS, CALCULATION, "calculation_id", "kinetics_source_calculation", "kinetics_id = w.id"),
    _Edge(KINETICS, CALCULATION, "source_calculation_id", "kinetics_tunneling_application", "kinetics_id = w.id"),
    _Edge(KINETICS, TS_ENTRY, "transition_state_entry_id", "kinetics_tunneling_application", "kinetics_id = w.id"),
    _Edge(KINETICS, STATMECH, "statmech_id", "kinetics_interpretation_assignment", "kinetics_id = w.id"),
    _Edge(KINETICS, TS_ENTRY, "transition_state_entry_id", "kinetics_interpretation_assignment", "kinetics_id = w.id"),
    _Edge(
        KINETICS,
        TS_ENTRY,
        "d.target_transition_state_entry_id",
        "kinetics k JOIN kinetics_determination d ON d.id = k.determination_id",
        "k.id = w.id",
    ),
    _Edge(KINETICS, NETWORK_KINETICS, "network_kinetics_id", "kinetics", "id = w.id"),
    _Edge(KINETICS, KINETICS, "high_pressure_kinetics_id", "kinetics_barrierless_treatment", "kinetics_id = w.id"),
    _Edge(TS_ENTRY, CALCULATION, "id", "calculation", "transition_state_entry_id = w.id"),
    _Edge(NETWORK_KINETICS, NETWORK_SOLVE, "solve_id", "network_kinetics", "id = w.id"),
    _Edge(NETWORK_SOLVE, CALCULATION, "calculation_id", "network_solve_source_calculation", "solve_id = w.id"),
    _Edge(NETWORK_SOLVE, CALCULATION, "source_calculation_id", "network_solve_state_energy", "solve_id = w.id"),
    _Edge(NETWORK_SOLVE, CALCULATION, "calculation_id", "network_solve_state_energy_source", "solve_id = w.id"),
    _Edge(NETWORK_SOLVE, CALCULATION, "zpe_calculation_id", "network_solve_state_energy_source", "solve_id = w.id"),
    _Edge(NETWORK_SOLVE, CALCULATION, "source_calculation_id", "network_solve_channel_barrier", "solve_id = w.id"),
    _Edge(NETWORK_SOLVE, TS_ENTRY, "transition_state_entry_id", "network_solve_channel_barrier", "solve_id = w.id"),
    _Edge(
        NETWORK_SOLVE, KINETICS, "high_pressure_kinetics_id", "network_solve_channel_treatment", "solve_id = w.id"
    ),
    _Edge(NETWORK_SOLVE, TRANSPORT, "transport_id", "network_solve_transport", "solve_id = w.id"),
)


def _lateral_edges() -> str:
    """The ``LATERAL`` body: one guarded lookup per edge.

    The recursive term may name the recursive CTE once, so the branches live in a subquery that sees the node
    being expanded as ``w``. A branch whose ``src`` is another kind is skipped by its constant guard.
    """
    return "\n      UNION ALL\n".join(
        f"      SELECT '{e.dst}'::text AS kind, {e.column}::bigint AS id FROM {e.source} "
        f"WHERE w.kind = '{e.src}' AND {e.where} AND {e.column} IS NOT NULL"
        for e in _EDGES
    )


def _statement() -> str:
    ref_roots = "\n    UNION\n".join(
        f"    SELECT public_ref::text, '{kind}'::text, id::bigint FROM {table} "
        f"WHERE public_ref = ANY(:{kind}_refs)"
        for kind, table in REF_TABLES.items()
    )
    return f"""
WITH RECURSIVE roots(root_key, kind, id) AS (
    SELECT u.k::text, u.kd::text, u.i::bigint
    FROM unnest(:id_keys, :id_kinds, :id_ids) AS u(k, kd, i)
    UNION
{ref_roots}
),
walk(root_key, kind, id) AS (
    SELECT root_key, kind, id FROM roots
    UNION
    SELECT w.root_key, e.kind, e.id
    FROM walk w
    CROSS JOIN LATERAL (
{_lateral_edges()}
    ) e
),
hits AS (
    SELECT DISTINCT w.root_key, {_SOFTWARE_NAME_KEY} AS name_key
    FROM walk w
    JOIN software_release sr ON sr.id = w.id
    JOIN software s ON s.id = sr.software_id
    WHERE w.kind = '{SOFTWARE_RELEASE}' AND {_SOFTWARE_NAME_KEY} = ANY(:program_keys)
)
SELECT r.root_key, h.name_key
FROM roots r
LEFT JOIN hits h ON h.root_key = r.root_key
"""


def _restricted(
    session: Session,
    id_roots: Collection[tuple[str, int]],
    ref_roots: Mapping[str, Collection[str]],
) -> dict[str, set[str]]:
    """Root key -> the name keys of the restricted programs its evidence ran in, in one statement.

    Every root that exists is a key, with an empty set when none of its evidence ran in a restricted program.
    """
    unknown = ({kind for kind, _ in id_roots} | set(ref_roots)) - set(REF_TABLES)
    if unknown:
        raise ValueError(f"no licence walk for record kind {sorted(unknown)[0]!r}")
    params: dict[str, object] = {
        "id_keys": [_id_key(kind, rid) for kind, rid in id_roots],
        "id_kinds": [kind for kind, _ in id_roots],
        "id_ids": [rid for _, rid in id_roots],
        "program_keys": [terms.name_key for terms in PROGRAM_TERMS],
    }
    for kind in REF_TABLES:
        params[f"{kind}_refs"] = sorted(set(ref_roots.get(kind, ())))
    statement = text(_statement()).bindparams(
        bindparam("id_keys", type_=ARRAY(Text)),
        bindparam("id_kinds", type_=ARRAY(Text)),
        bindparam("id_ids", type_=ARRAY(BigInteger)),
        bindparam("program_keys", type_=ARRAY(Text)),
        *(bindparam(f"{kind}_refs", type_=ARRAY(Text)) for kind in REF_TABLES),
    )
    found: dict[str, set[str]] = {}
    for root_key, name_key in session.execute(statement, params):
        found.setdefault(root_key, set())
        if name_key is not None:
            found[root_key].add(name_key)
    return found


def _id_key(kind: str, record_id: int) -> str:
    return f"{kind}:{record_id}"


def _license_from(name_keys: Collection[str], default: str) -> RecordLicense:
    """The licence of a record whose evidence ran in the restricted programs keyed ``name_keys``."""
    hit = [terms for terms in PROGRAM_TERMS if terms.name_key in name_keys]
    if not hit:
        return default_license(default)
    # One program today. With several, the stricter terms win by listing order, and every program is named.
    first = hit[0]
    return RecordLicense(
        identifier=first.license,
        notice_key=first.notice_key,
        derived_from_programs=tuple(terms.program for terms in hit),
    )


def record_licenses(
    session: Session,
    roots: Iterable[tuple[str, int]],
    *,
    default: str = DEFAULT_DATA_LICENSE,
) -> dict[tuple[str, int], RecordLicense]:
    """The licence of each ``(kind, id)`` root, by one statement for any number of roots of any kind.

    ``default`` is what a record with no restricted program in its evidence carries (a release's ``data_license``).
    """
    wanted = sorted(set(roots))
    if not wanted:
        return {}
    found = _restricted(session, wanted, {})
    return {root: _license_from(found[_id_key(*root)], default) for root in wanted}


def record_licenses_by_ref(
    session: Session,
    refs: Mapping[str, Collection[str]],
    *,
    default: str = DEFAULT_DATA_LICENSE,
) -> dict[str, RecordLicense]:
    """The licence of each record named by public ref, ``{kind: refs}``, by one statement.

    A ref that names no record is absent from the answer.
    """
    if not any(refs.values()):
        return {}
    found = _restricted(session, [], refs)
    return {ref: _license_from(programs, default) for ref, programs in found.items()}


def notices_for(licenses: Iterable[RecordLicense]) -> dict[str, str]:
    """The notice text of every notice the licences cite, once each, by notice key."""
    ids = sorted({lic.notice_key for lic in licenses if lic.notice_key is not None})
    return {notice_key: NOTICES[notice_key] for notice_key in ids}


def license_counts(licenses: Iterable[RecordLicense]) -> dict[str, int]:
    """How many of ``licenses`` carry each identifier, in identifier order."""
    counts: dict[str, int] = {}
    for lic in licenses:
        counts[lic.identifier] = counts.get(lic.identifier, 0) + 1
    return dict(sorted(counts.items()))


def merge_licenses(licenses: Iterable[RecordLicense], *, default: str = DEFAULT_DATA_LICENSE) -> RecordLicense:
    """The licence of a document that draws on every one of ``licenses``: the terms of any program in any of them.

    With none restricted (or none given) it is the ``default``.
    """
    restricted = [lic for lic in licenses if lic.notice_key is not None]
    if not restricted:
        return default_license(default)
    programs = {name for lic in restricted for name in lic.derived_from_programs}
    ordered = tuple(terms.program for terms in PROGRAM_TERMS if terms.program in programs)
    first = restricted[0]
    return RecordLicense(identifier=first.identifier, notice_key=first.notice_key, derived_from_programs=ordered)
