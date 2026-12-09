"""A record is ORCA-derived when any calculation in its cited evidence ran in ORCA.

Every case plants one calculation at one place of the evidence graph and reads the record's licence twice: with ORCA
(the record is CC-BY-NC-4.0 and cites the notice) and with another program (it reads the default). The second half
is what stops a rule that answers "non-commercial" for everything from passing.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, select, text

from app.db.models.common import KineticsCalculationRole, NetworkChannelRateTreatment
from app.db.models.kinetics import Kinetics, KineticsSourceCalculation
from app.db.models.network_pdep import NetworkChannelMicroReaction, NetworkKinetics, NetworkSolveChannelTreatment
from app.db.models.thermo import Thermo
from app.services.data_license import (
    DEFAULT_DATA_LICENSE,
    NC_LICENSE,
    NOTICES,
    ORCA_NOTICE_KEY,
    ORCA_NOTICE_TEXT,
    notices_for,
    record_licenses,
    record_licenses_by_ref,
)
from tests.services._orca_world import PLANTERS, Root, make_world
from tests.services.scientific_read._factories import make_calculation, make_software_release

#: Clause 7 of the ORCA EULA (Version: June 2025), typed from the licence text and not from the code under test.
EULA_CLAUSE_7 = (
    "There is no warranty for SOFTWARE, to the extent permitted by applicable law. Except when otherwise stated in "
    "writing, the copyright holders and/or other parties provide SOFTWARE \u201cas is\u201d without warranty of any "
    "kind, either expressed or implied, including, but not limited to, the implied warranties of merchantability and "
    "fitness for a particular purpose. The entire risk as to the quality and performance of SOFTWARE is with LICENSEE. "
    "Should SOFTWARE prove defective, LICENSEE assumes the cost of all necessary servicing, repair or correction."
)

#: A planter per place the walk must reach. The own-calculation cases are the control: a rule that reads only a
#: record's own calculations passes them and fails every other row.
CITED_ELSEWHERE = sorted(name for name in PLANTERS if name not in {"thermo_own", "statmech_own", "transport_own", "kinetics_own", "calculation_itself"})


def _licence(session, root: Root):
    return record_licenses(session, [root])[root]


@pytest.mark.parametrize("planter", sorted(PLANTERS))
def test_orca_evidence_makes_the_record_non_commercial(db_session, planter):
    root = PLANTERS[planter](make_world(db_session, "ORCA"))
    got = _licence(db_session, root)
    assert got.identifier == NC_LICENSE
    assert got.notice_key == ORCA_NOTICE_KEY
    assert got.derived_from_programs == ("ORCA",)


@pytest.mark.parametrize("planter", sorted(PLANTERS))
def test_the_same_evidence_in_another_program_reads_the_default(db_session, planter):
    root = PLANTERS[planter](make_world(db_session, "Gaussian"))
    got = _licence(db_session, root)
    assert got.identifier == DEFAULT_DATA_LICENSE
    assert got.notice_key is None
    assert got.derived_from_programs == ()


def test_the_cited_elsewhere_set_is_not_empty():
    assert len(CITED_ELSEWHERE) > 15


def test_a_record_with_no_orca_anywhere_reads_the_house_default(db_session):
    world = make_world(db_session, "Gaussian")
    root = PLANTERS["thermo_via_statmech"](world)
    mixed = make_calculation(
        db_session, species_entry_id=world.species_entry.id,
        software_release_id=make_software_release(db_session, name="Molpro", version="2024").id,
    )
    assert mixed.id
    assert _licence(db_session, root).identifier == DEFAULT_DATA_LICENSE


def test_one_orca_calculation_among_others_is_enough(db_session):
    world = make_world(db_session, "Gaussian")
    root = PLANTERS["kinetics_own"](world)
    orca = make_calculation(
        db_session,
        species_entry_id=world.species_entry.id,
        software_release_id=make_software_release(db_session, name="ORCA", version="6.0").id,
    )
    db_session.add(KineticsSourceCalculation(kinetics_id=root[1], calculation_id=orca.id, role=KineticsCalculationRole.ts_energy))
    db_session.flush()
    got = _licence(db_session, root)
    assert got.identifier == NC_LICENSE and got.derived_from_programs == ("ORCA",)


@pytest.mark.parametrize("name", ["ORCAFlex", "Porcamol", "ORCA-like", "xorca"])
def test_a_program_whose_name_contains_orca_is_not_orca(db_session, name):
    root = PLANTERS["thermo_own"](make_world(db_session, name))
    assert _licence(db_session, root).identifier == DEFAULT_DATA_LICENSE


@pytest.mark.parametrize("name", ["ORCA 6.1.0", "ORCA-5", "orca_v6", "Orca  6", "ORCA.5.0.4"])
def test_a_name_carrying_a_version_is_still_orca(db_session, name):
    root = PLANTERS["thermo_own"](make_world(db_session, name))
    got = _licence(db_session, root)
    assert got.identifier == NC_LICENSE and got.derived_from_programs == ("ORCA",)


@pytest.mark.parametrize("name", ["ORCAFlex 6.1", "Porcamol-2", "ORCA-like 2", "orca beta"])
def test_a_version_does_not_make_another_name_orca(db_session, name):
    root = PLANTERS["thermo_own"](make_world(db_session, name))
    assert _licence(db_session, root).identifier == DEFAULT_DATA_LICENSE


@pytest.mark.parametrize(
    "name", ["ORCA", " orca ", "ORCA 6.1.0", "ORCA-5", "orca_v6", "RMG-Py 3.2.0", "ARC 1.1.0", "ORCAFlex", "a___b", "Orca  6"]
)
def test_the_sql_name_key_is_the_python_name_key(db_session, name):
    from app.services.data_license import _SOFTWARE_NAME_KEY
    from app.services.software_resolution import _workflow_tool_key

    got = db_session.scalar(text(f"SELECT {_SOFTWARE_NAME_KEY} FROM (SELECT CAST(:n AS text) AS name) s"), {"n": name})
    assert got == _workflow_tool_key(name)


def test_a_lowercase_deposit_is_the_same_program(db_session):
    root = PLANTERS["thermo_own"](make_world(db_session, "orca"))
    assert _licence(db_session, root).identifier == NC_LICENSE


def test_a_cycle_through_network_kinetics_terminates(db_session):
    """kinetics -> network kinetics -> solve -> high-pressure kinetics -> network kinetics, round again."""
    world = make_world(db_session, "Gaussian")
    root = PLANTERS["kinetics_via_network_kinetics"](world)
    kinetics = db_session.get(Kinetics, root[1])
    nk = db_session.get(NetworkKinetics, kinetics.network_kinetics_id)
    db_session.add(
        NetworkSolveChannelTreatment(
            solve_id=nk.solve_id,
            channel_microreaction_id=db_session.scalar(select(NetworkChannelMicroReaction.id)),
            treatment=NetworkChannelRateTreatment.inverse_laplace_transform,
            high_pressure_kinetics_id=kinetics.id,
        )
    )
    db_session.flush()
    assert _licence(db_session, root).identifier == DEFAULT_DATA_LICENSE


def test_a_mixed_batch_costs_one_statement(db_session):
    roots = []
    for program in ("ORCA", "Gaussian"):
        world = make_world(db_session, program)
        roots += [PLANTERS[name](world) for name in ("thermo_via_statmech", "kinetics_tunneling_ts_entry", "solve_barrier_calculation", "calculation_itself")]
    seen: list[str] = []

    def count(conn, cursor, statement, *_):
        seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", count)
    try:
        got = record_licenses(db_session, roots)
    finally:
        event.remove(bind, "before_cursor_execute", count)
    assert len(seen) == 1, seen
    assert [got[root].identifier for root in roots] == [NC_LICENSE] * 4 + [DEFAULT_DATA_LICENSE] * 4


def test_roots_named_by_ref_are_answered_by_one_statement(db_session):
    world = make_world(db_session, "ORCA")
    _, thermo_id = PLANTERS["thermo_own"](world)
    ref = db_session.get(Thermo, thermo_id).public_ref
    seen: list[str] = []
    bind = db_session.get_bind()
    listener = lambda conn, cursor, statement, *_: seen.append(statement)  # noqa: E731
    event.listen(bind, "before_cursor_execute", listener)
    try:
        got = record_licenses_by_ref(db_session, {"thermo": [ref], "kinetics": ["kin_nothere"]})
    finally:
        event.remove(bind, "before_cursor_execute", listener)
    assert len(seen) == 1
    assert got[ref].identifier == NC_LICENSE
    assert "kin_nothere" not in got


def test_no_roots_costs_no_statement(db_session):
    seen: list[str] = []
    bind = db_session.get_bind()
    listener = lambda conn, cursor, statement, *_: seen.append(statement)  # noqa: E731
    event.listen(bind, "before_cursor_execute", listener)
    try:
        assert record_licenses(db_session, []) == {}
        assert record_licenses_by_ref(db_session, {}) == {}
    finally:
        event.remove(bind, "before_cursor_execute", listener)
    assert seen == []


def test_the_default_can_be_the_release_licence(db_session):
    root = PLANTERS["thermo_own"](make_world(db_session, "Gaussian"))
    assert record_licenses(db_session, [root], default="CC-BY-SA-4.0")[root].identifier == "CC-BY-SA-4.0"


def test_notices_are_listed_once_for_the_licences_that_cite_them(db_session):
    roots = [PLANTERS["thermo_own"](make_world(db_session, "ORCA")) for _ in range(3)]
    licences = record_licenses(db_session, roots).values()
    assert notices_for(licences) == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    assert notices_for([]) == {}


def test_the_notice_is_the_eula_wording():
    assert NOTICES == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    assert "Max-Planck-Institute für Kohlenforschung (MPI)" in ORCA_NOTICE_TEXT
    assert "clause 3(d)" in ORCA_NOTICE_TEXT and "clause 3(g)" in ORCA_NOTICE_TEXT
    assert ORCA_NOTICE_KEY == "orca-eula-2025-06"


def test_clause_seven_is_verbatim_from_the_eula():
    assert ORCA_NOTICE_TEXT.split("Disclaimer of warranty (ORCA EULA clause 7): ", 1)[1] == EULA_CLAUSE_7
